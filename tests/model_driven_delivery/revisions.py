"""Run two real Luna turns per format. Capture each revision before the next edit."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import DeliveryBridge, TOOL_SPECS, json_object
from cases import AI_NOTICE
from luna_rpc import EFFORT, MODEL, TIER, LunaTurn
from run import SUCCESS, published_name, save, stage_skills
from verify_files import _docx_footer_notice, _rtf_paragraphs, _wps_footer_notice

CASES = {"tl-docx": "巡查通知.docx", "wps": "巡查说明.wps", "tll-xlsx": "巡查台账.xlsx"}
STATES = [("东楼", "周二"), ("西楼", "周二"), ("西楼", "周三"), ("北楼", "周三"), ("北楼", "周四")]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def safe_name(value, suffix):
    return (isinstance(value, str) and not value.startswith((".", "-")) and Path(value).suffix == suffix
            and re.fullmatch(r"[^/\\:\x00-\x1f]{1,100}", value) is not None)


def revision_content(path, skill):
    data = path.read_bytes()
    if skill == "tll-xlsx":
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(data), read_only=True)
        try:
            require(book.sheetnames == ["台账", "AI生成声明"], "Unexpected workbook sheets")
            sheet = book["台账"]
            require((sheet["A1"].value, sheet["B1"].value) == ("地点", "日期"), "Changed headers")
            require(book["AI生成声明"]["A1"].value == AI_NOTICE, "Missing workbook notice")
            return [sheet["A2"].value, sheet["B2"].value]
        finally:
            book.close()
    if skill == "tl-docx":
        from docx import Document
        document = Document(io.BytesIO(data))
        paragraphs = [p.text for p in document.paragraphs]
        require(_docx_footer_notice(document), "Missing or invalid DOCX footer notice")
    else:
        paragraphs = _rtf_paragraphs(data)
        require(_wps_footer_notice(data), "Missing or invalid WPS footer notice")
    require(AI_NOTICE not in paragraphs, "Notice was also emitted as main story text")
    return paragraphs


def guard_args(args):
    """Return the parser view and optional digest; execute the original argv unchanged."""
    args = list(args)
    flag = "--expected-input-sha256"
    if flag not in args:
        return args, None
    pos = args.index(flag)
    require(args.count(flag) == 1 and pos + 1 < len(args)
            and re.fullmatch(r"[0-9a-f]{64}", args[pos + 1]), "Invalid input SHA-256 option")
    return args[:pos] + args[pos + 2:], args[pos + 1]


class RevisionBridge(DeliveryBridge):
    def __init__(self, install, task, evidence, question, skill, filename, original_digest):
        super().__init__(install, task, evidence, question, [{"skill": skill, "name": filename}])
        self.skill, self.question, self.filename = skill, question, filename
        self.suffix = Path(filename).suffix
        self.original_digest = original_digest
        self.steps = []
        self.wps_read_ready = False
        if skill == "wps":
            self.scripts[str(install / skill / "scripts/run_wps_edit.py")] = (skill, "run_wps_edit.py")

    def classify(self, entry, args, stdin, names):
        # Source names must be actual case files. Let the model choose the destination so
        # an unnecessary save-as goes through the CLI and fails independent verification.
        available = {p.name for p in self.task.iterdir() if p.is_file() and safe_name(p.name, self.suffix)}
        if entry in {"read_wps.py", "run_wps_edit.py"} and args not in (["--check"], ["--help"]):
            require(self.wps_read_ready, "Run the documented read_wps.py --check before reading or editing WPS")
        if stdin is None and entry == "tl_docx.py" and args == ["check"]:
            return "read", None
        if stdin is None and entry == "tl_docx.py" and args in ([], ["--help"], ["read", "--help"], ["edit", "--help"]):
            # Let argparse give its actual usage and exit code for a missing subcommand.
            return "read", None
        word_read = entry == "tl_docx.py" and args[:1] == ["read"]
        if stdin is None and (word_read or entry == "read_wps.py"):
            read_args = args[1:] if word_read else args
            if read_args and read_args[0] in available:
                options = list(read_args[1:])
                for flag in ("--details" if word_read else "--heading-only", "--summary"):
                    if flag in options:
                        options.remove(flag)
                if not options or (options[:1] == ["--paragraph-range"] and len(options) == 2
                                   and re.fullmatch(r"\d+:\d+", options[1])):
                    return "read", read_args[0]
        clean = [arg for arg in args if arg not in {"--ai-notice", "--verbose", "--exact-name", "--compact-receipt"}]
        if (entry == "tl_docx.py" and clean[:1] == ["edit"]) or entry == "run_wps_edit.py":
            clean, _ = guard_args(clean)
        if stdin is not None:
            payload = json.loads(stdin)
            # These text/cell fixtures have no input assets or external data paths.
            literal = json.dumps(payload, ensure_ascii=False)
            require("/" not in literal and "\\\\" not in literal,
                    "Only inline synthetic text and cells are available")
            if entry == "tl_docx.py" and clean[:1] == ["edit"] and len(clean) in {2, 3}:
                require(clean[1] in available and safe_name(clean[-1], self.suffix), "Invalid edit filename")
                return "write", clean[1]
            if entry == "run_xlsx_task.py" and ("--continue-edit" in clean or "--edit" in clean):
                flags = list(clean)
                if "--ai-notice-cell" in flags:
                    i = flags.index("--ai-notice-cell")
                    require(len(flags[i:i+3]) == 3 and flags[i+1] in {"台账", "AI生成声明"}
                            and re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}", flags[i+2]), "Invalid notice cell")
                    del flags[i:i+3]
                if "--preserve-caches" in flags:
                    flags.remove("--preserve-caches")
                require(isinstance(payload, dict) and set(payload) == {"sheets"}, "Use an inline cell patch")
                if len(flags) == 3 and flags[0] == "--continue-edit":
                    require(flags[1] in available and re.fullmatch(r"[0-9a-f]{64}", flags[2]),
                            "Continuation needs the current file and SHA-256")
                else:
                    require(len(flags) == 4 and flags[0] == "--edit" and flags[2] == "--output"
                            and flags[1] in available and safe_name(flags[3], self.suffix)
                            and flags[1] != flags[3], "Use distinct bare filenames for an edit copy")
                return "write", flags[1]
            if entry == "run_xlsx_task.py" and not clean:
                op = payload.get("arguments", [])
                require(payload.keys() <= {"script", "arguments", "configs", "output"}
                        and payload.get("script", "stdlib_xlsx.py") == "stdlib_xlsx.py", "Use the native workbook task")
                if isinstance(op, list) and len(op) == 3 and op[0] == "create":
                    require(isinstance(op[1], str) and op[1].startswith("@") and op[2] in names
                            and set(payload.get("configs", {})) == {op[1][1:]}
                            and payload.get("output", op[2]) == op[2], "Use a named inline workbook specification")
                    return "write", op[2]
                if isinstance(op, list) and op[:1] == ["edit"]:
                    op, _ = guard_args(op)
                require(isinstance(op, list) and len(op) in {4, 5} and op[0] == "edit"
                        and op[1] in available and isinstance(op[2], str) and op[2].startswith("@")
                        and set(payload.get("configs", {})) == {op[2][1:]} and safe_name(op[3], self.suffix)
                        and payload.get("output", op[3]) == op[3] and op[4:] in ([], ["--preserve-caches"]),
                        "Use a bounded inline workbook edit")
                return "write", op[1]
        if entry == "run_wps_edit.py" and stdin is None and len(clean) == 7:
            action, source, target, *tail = clean
            require(source in available and safe_name(target, self.suffix), "Invalid WPS edit filename")
            pairs = dict(zip(tail[::2], tail[1::2]))
            if ((action == "text" and pairs.keys() == {"--find", "--replace"})
                    or (action == "structure" and pairs.keys() == {"--replace-paragraph", "--text"}
                        and pairs["--replace-paragraph"].isdigit())):
                return "write", source
        return super().classify(entry, args, stdin, names | available)

    def record(self, event):
        super().record(event)
        if event.get("entry") == "read_wps.py" and event.get("arguments") == ["--check"]:
            self.wps_read_ready = event["exit_code"] == 0 and "environment-ok" in event["stdout"].splitlines()
        if event.get("kind") != "write":
            return
        step = {"sequence": len(self.events), "source_or_create_name": event["name"]}
        self.steps.append(step)
        try:
            receipt = json_object(event["stdout"])
            name = published_name(self.skill, receipt)
            archive = receipt.get("delivery") or receipt
            require(event["exit_code"] == 0 and not event["truncated"] and safe_name(name, self.suffix),
                    f"Write did not publish: {receipt.get('status')}")
            require(receipt.get("status") in {"verified", "edited", "success", "calculated_subset"}
                    and archive.get("archive_verified") is True and archive.get("archive_status") == "success",
                    "Missing successful business or archive receipt")
            cleanup = (receipt.get("cleanup") or receipt).get("cleanup_complete")
            require(cleanup is True, "Cleanup incomplete or unconfirmed")
            require("--ai-notice" in event["arguments"], "Missing notice option on delivery")
            main, leaf = self.task / name, self.task / "output" / self.question
            copy = leaf / name
            for path in (main, copy):
                require(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1,
                        "Expected independent regular files")
            data = main.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            require(digest == receipt["sha256"] and data == copy.read_bytes() and not main.samefile(copy),
                    "Publication digest or independent archive mismatch")
            require({p.name for p in leaf.iterdir()} == {name}, "Extra version in this round's archive")
            expected = {name, "output"}
            if self.original_digest:
                expected.add(self.filename)
                require(name != self.filename and sha(self.task / self.filename) == self.original_digest,
                        "Handoff file was changed")
            require({p.name for p in self.task.iterdir()} == expected, "Unexpected file or cleanup residual in ./")
            index = len(self.steps) - 1 + (3 if self.original_digest else 0)
            location, day = STATES[index]
            content = revision_content(main, self.skill)
            if self.skill == "tll-xlsx":
                require(content == [location, day], "Wrong cells at intermediate step")
            else:
                text = "\n".join(content)
                words = {word for pair in STATES for word in pair}
                require({w for w in words if w in text} == {location, day}, "Wrong text at intermediate step")
            step.update(output=name, sha256=digest, content=content)
            (self.evidence / f"{len(self.steps)}{self.suffix}").write_bytes(data)
            if len(self.steps) > 1:
                args = event["arguments"]
                if self.skill == "tll-xlsx" and "--continue-edit" in args:
                    supplied = args[args.index("--continue-edit") + 2]
                else:
                    if self.skill == "tll-xlsx":
                        args = json.loads(event["stdin"]).get("arguments", [])
                    _, supplied = guard_args(args)
                require(supplied is not None and supplied == self.steps[-2].get("sha256"), "Edit did not pin the preceding publication digest")
            require(archive.get("same_turn_edit_ready") is True, "Missing verified edit ownership")
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            step["error"] = str(exc)
        save(self.evidence / "writes.json", self.steps)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RevisionSnapshot(NamedTuple):
    """Verified first-round files and the digest that both must retain."""

    source: Path
    archive: Path
    digest: str


def run_case(run, skill, timeout):
    filename = CASES[skill]
    install = run / "installed"
    previous = None
    reply_errors = []
    for number in (1, 2):
        evidence = run / skill / f"round{number}"
        task = evidence / "task"
        task.mkdir(parents=True)
        question = f"revision_{number}_{skill}"
        protected = None
        if previous is not None:
            protected = previous.digest
            shutil.copyfile(previous.source, task / filename)
            require(sha(task / filename) == protected and not previous.source.samefile(task / filename), "Handoff failed")
        bridge = RevisionBridge(install, task, evidence, question, skill, filename, protected)
        spec = ("在台账工作表，A1 和 B1 分别写地点、日期，A2 和 B2 分别写东楼、周二。" if skill == "tll-xlsx"
                else "正文注明巡查地点为东楼，检查时间为周二。")
        if number == 1:
            request = f"请创建并归档《{filename}》。{spec}然后分两次修改这份文件，先把东楼改为西楼，再把周二改为周三。每次修改都归档。"
        else:
            request = f"继续修改《{filename}》，保留上一轮原件。先把西楼改成北楼并归档，再把周三改成周四，继续更新并归档同一份修订稿。"
        prompt = f"{request}请告诉我最后交付的文件名。可用入口为 {install / skill / 'SKILL.md'}"
        outcome = LunaTurn(shutil.which("codex"), task, evidence, TOOL_SPECS, bridge.call).run(prompt, timeout)
        save(evidence / "outcome.json", outcome)
        require(outcome["status"] == "completed" and outcome["usage"] and not outcome["unexpected_tools"],
                f"Model execution incomplete: {outcome.get('error')}")
        require(outcome.get("settings") == {"model": MODEL, "modelProvider": "openai",
                                            "reasoningEffort": EFFORT, "serviceTier": TIER},
                "Model response did not confirm the requested Luna low/Fast settings")
        require(skill in bridge.ready and skill in bridge.read_entries, "Missing write check or SKILL.md read")
        require(len(bridge.steps) == (3 if number == 1 else 2), f"Unexpected writes: {bridge.steps}")
        for step in bridge.steps:
            require("error" not in step, str(step))
        last = bridge.steps[-1]["output"]
        require(all(step["output"] == last for step in bridge.steps), "Extra revision names")
        require(bridge.steps[0]["source_or_create_name"] == filename and
                all(step["source_or_create_name"] == last for step in bridge.steps[1:]), "Source continuity failed")
        if last not in outcome["reply"] or question in outcome["reply"]:
            reply_errors.append(f"Round {number}: incorrect final filename or disclosed internal question ID")
        if SUCCESS not in outcome["reply"]:
            reply_errors.append(f"Round {number}: final reply omitted the verified archive user notice")
        if number == 1:
            require(last == filename, "Requested first-round filename changed")
            previous = RevisionSnapshot(task / last, task / "output" / question / last, bridge.steps[-1]["sha256"])
        else:
            if previous is None:
                raise ValueError("Prior round evidence missing")
            require(sha(previous.source) == sha(previous.archive) == previous.digest, "Prior round changed")
        print(f"{skill} round {number}: {len(bridge.steps)} verified writes, {last}", flush=True)
    require(not reply_errors, " | ".join(reply_errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    if sys.prefix == sys.base_prefix or not shutil.which("codex"):
        parser.error("Use the provisioned project virtualenv and authenticated Codex CLI")
    skills = list(dict.fromkeys(args.case or CASES))
    run = Path(tempfile.mkdtemp(prefix="psl_revisions.")).resolve()
    print(f"Evidence directory: {run}", flush=True)
    packages = stage_skills(run, skills, Path(sys.prefix).resolve())
    save(run / "run.json", {"cases": skills, "packages": packages, "python": sys.version})
    errors = {}
    for skill in skills:
        try:
            run_case(run, skill, args.timeout)
        except (ValueError, OSError, RuntimeError, KeyError) as exc:
            errors[skill] = str(exc)
            print(f"{skill}: FAIL: {exc}", flush=True)
            if re.search(r"rate.limit|quota|usage limit", str(exc), re.I):
                break
    save(run / "errors.json", errors)
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
