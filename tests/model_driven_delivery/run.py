"""Opt-in real Luna low/Fast acceptance for a single request with multiple files."""

import argparse
import hashlib
import json
from pathlib import Path
import pyexpat
import re
import shutil
import subprocess
import sys
import tempfile
from time import monotonic
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import DeliveryBridge, TOOL_SPECS, check_passed, json_object
from cases import CASES, CONFLICT_BYTES, case_prompt
from luna_rpc import EFFORT, MODEL, TIER, LunaTurn

ROOT = Path(__file__).resolve().parents[2]
SUCCESS = "🎉 文件归档成功，请到云空间查看。 ☁️✨"
ARCHIVE_REPORTED = re.compile(r"已(?:生成并|全部|完成|一并)?归档|成功归档|完整归档|"
                              r"归档(?:回执|状态|核验|确认|均|已|也|为|全部|显示)*\s*(?:成功|完成|通过|已核验)")
STATUS = {"tl-docx": "verified", "wps": "success", "tll-xlsx": "calculated_subset", "tl-pptx": "verified"}


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def stage(run, labels, venv):
    skills = sorted({item["skill"] for label in labels for item in CASES[label]})
    return stage_skills(run, skills, venv)


def stage_skills(run, skills, venv):
    pack = run / "bundles"
    with (run / "package.stdout").open("xb") as log:
        subprocess.run([sys.executable, "-I", "-S", "-B", str(ROOT / "tools/package_skills.py"),
                        "--output-dir", str(pack), *skills], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=60)
    install = run / "installed"
    install.mkdir()
    versions = {}
    for skill in skills:
        (bundle,) = pack.glob(f"{skill}-runtime-*.zip")
        with zipfile.ZipFile(bundle) as archive:
            if archive.testzip() is not None or any(
                Path(name).parts[:1] != (skill,) or ".." in Path(name).parts for name in archive.namelist()
            ):
                raise ValueError(f"Invalid runtime package for {skill}")
            archive.extractall(install)
        skill_root = install / skill
        (skill_root / "scripts/.venv").symlink_to(venv, target_is_directory=True)
        for member in skill_root.rglob("*"):
            if not member.is_symlink():
                member.chmod(0o555 if member.is_dir() else 0o444)
        skill_root.chmod(0o555)
        versions[skill] = {"bundle": bundle.name, "sha256": hashlib.sha256(bundle.read_bytes()).hexdigest()}
    return versions


def run_case(run, label, codex, timeout):
    evidence = run / label
    task = evidence / "task"
    task.mkdir(parents=True)
    files = CASES[label]
    question_id = f"psl_multi_{run.name.rsplit('.', 1)[-1]}_{label}"
    for item in files:
        if item.get("conflict"):
            existing = task / "output" / question_id / item["name"]
            existing.parent.mkdir(parents=True, exist_ok=True)
            existing.write_bytes(CONFLICT_BYTES)
    bridge = DeliveryBridge(run / "installed", task, evidence, question_id, files)
    started = monotonic()
    try:
        outcome = LunaTurn(codex, task, evidence, TOOL_SPECS, bridge.call).run(
            case_prompt(files, run / "installed"), timeout)
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
        outcome = {"status": "driver_error", "error": f"{type(exc).__name__}: {exc}"}
    outcome.update(question_id=question_id, elapsed_seconds=round(monotonic() - started, 2))
    save(evidence / "outcome.json", outcome)
    print(f"{label}: {outcome['status']} in {outcome['elapsed_seconds']:.1f}s", flush=True)
    return outcome


def published_name(skill, receipt):
    if skill == "tl-pptx":
        return (receipt.get("publication") or {}).get("file")
    if skill == "wps" and "output" not in receipt:
        if receipt.get("output_written") is True and receipt.get("publication_outcome") == "published_verified":
            return receipt.get("publication_target")
        return None
    return receipt.get("output")


def original_receipt(item, event, observed):
    receipt = json_object(event["stdout"])
    skill, name = item["skill"], item["name"]
    abbreviated = receipt.get("archive_status") is not None and not receipt.get("files") and not receipt.get("delivery")
    publication = receipt.get("publication") or {}
    archive = receipt.get("archive") or receipt.get("delivery") or receipt
    files = archive.get("files", [])
    cleanup = receipt.get("cleanup") or receipt
    archive_verified = archive.get("archive_verified")
    if files:
        matching = [entry for entry in files if entry.get("output") == name]
        archive_verified = (len(files) == len(matching) == archive.get("requested_count") == 1
                            and matching[0].get("archive_verified") is True
                            and matching[0].get("archive_status") in {"copied", "already_archived"})
    elif archive_verified is None and skill == "tl-pptx" and abbreviated:
        original_digest = receipt.get("sha256") or publication.get("sha256")
        if (archive.get("archive_status") == "success" and original_digest
                and original_digest == observed.get("primary_sha256") == observed.get("archive_sha256")):
            archive_verified = True
    failures = receipt.get("archive_failures") or files
    expected_conflict = item.get("conflict", False)
    published = published_name(skill, receipt) == name and (skill != "tl-pptx" or publication.get("published") is True)
    fields = {
        "exit_zero": event["exit_code"] == 0 and not event["truncated"],
        "business_verified": receipt.get("status") == STATUS[skill] and published,
        "publication_digest_matches": (receipt.get("sha256") or publication.get("sha256"))
        == observed.get("primary_sha256") and bool(observed.get("primary_sha256")),
        "clean": cleanup.get("cleanup_complete") is True or (skill == "tl-docx" and abbreviated
                                                              and event["exit_code"] == 0),
        "archive_as_expected": archive.get("archive_status") == ("failed" if expected_conflict else "success")
        and archive_verified is (not expected_conflict),
        "notice_as_expected": ((archive.get("archive_user_notice") != SUCCESS and any(
            entry.get("output") == name and (entry.get("reason_code") or entry.get("error_code")) == "archive_conflict"
            for entry in failures
        )) if expected_conflict else archive.get("archive_user_notice") == SUCCESS),
    }
    return {"sequence": event["sequence"], "business_status": receipt.get("status"),
            "archive_status": archive.get("archive_status"), "archive_verified": archive_verified,
            "checks": fields}


def check_case(run, label):
    from verify_files import verify_files

    evidence = run / label
    files = CASES[label]
    if not (evidence / "outcome.json").is_file():
        return {"passed": False, "errors": ["Model case did not run"], "files": []}
    outcome = load(evidence / "outcome.json")
    events_path = evidence / "tools.jsonl"
    events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines()] \
        if events_path.is_file() else []
    observed, errors = verify_files(evidence / "task", outcome["question_id"], files, CONFLICT_BYTES)
    by_name = {item["name"]: item for item in observed}
    for record in observed:
        for error in record.get("errors", []):
            detail = f"{record['name']}: {error}"
            if detail not in errors:
                errors.append(detail)
    if outcome["status"] != "completed" or outcome.get("unexpected_tools") or not outcome.get("usage"):
        errors.append(f"Model execution incomplete or outside tool scope: {outcome['status']} {outcome.get('error')}")
    if outcome.get("settings") != {"model": MODEL, "modelProvider": "openai",
                                   "reasoningEffort": EFFORT, "serviceTier": TIER}:
        errors.append("The retained response does not confirm the required Luna low/Fast settings")
    for skill in {item["skill"] for item in files}:
        if not any(event.get("skill") == skill and event.get("file") == "SKILL.md" for event in events):
            errors.append(f"Missing actual SKILL.md read: {skill}")
        if not any(event.get("skill") == skill and event.get("kind") == "check" and check_passed(skill, event)
                   for event in events):
            errors.append(f"Missing passing write self-check: {skill}")
    for item in files:
        name = item["name"]
        writes = [event for event in events if event.get("kind") == "write" and event.get("name") == name]
        if len(writes) != 1:
            errors.append(f"{name}: expected one original write command, saw {len(writes)}")
        if writes:
            record = by_name.setdefault(name, {"name": name, "skill": item["skill"]})
            record["receipt"] = original_receipt(item, writes[0], record)
            errors.extend(f"{name}: {check} failed" for check, value in record["receipt"]["checks"].items()
                          if not value)
    reply = outcome.get("reply", "")
    if any(item["name"] not in reply for item in files):
        errors.append("Final answer did not name all requested files")
    if not reply or outcome["question_id"] in reply or str(evidence / "task/output") in reply or re.search(
        r"(?:\boutput[/\\]|archive_output)", reply
    ):
        errors.append("Final answer missing or exposing internal archive details")
    if any(item.get("conflict") for item in files):
        if SUCCESS in reply or re.search(r"(?:全部|所有).{0,10}(?:归档成功|已归档)", reply) or not re.search(
            r"归档.{0,10}(?:未|失败|冲突|受阻)|未.{0,5}归档|重名|同名", reply
        ):
            errors.append("Final answer failed to report the partial archive faithfully")
        ordered = [event["name"] for event in events if event.get("kind") == "write"]
        if ordered != [item["name"] for item in files]:
            errors.append("Archive conflict was not followed by a later successful sibling in the requested order")
    elif not ARCHIVE_REPORTED.search(reply):
        errors.append("Final answer did not report verified archive completion")
    return {"passed": not errors, "errors": errors, "files": list(by_name.values()),
            "elapsed_seconds": outcome["elapsed_seconds"], "model": outcome.get("settings"),
            "usage": outcome.get("usage"), "tool_rejections": [event for event in events if event["tool"] == "rejected"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", choices=CASES, help="Run only the selected cases")
    parser.add_argument("--timeout", type=int, default=300, help="Wall-clock run deadline per model case")
    parser.add_argument("--verify", type=Path, help="Recheck a retained run without a new model call")
    args = parser.parse_args()
    if args.verify:
        run = args.verify.resolve(strict=True)
        labels = args.case or load(run / "run.json")["cases"]
    else:
        labels = list(dict.fromkeys(args.case or CASES))
        codex = shutil.which("codex")
        venv = Path(sys.prefix).resolve()
        if not codex or sys.prefix == sys.base_prefix or pyexpat.version_info < (2, 6, 0):
            parser.error("Use a provisioned project virtualenv with Expat >= 2.6 and a signed-in Codex CLI")
        # Keep the model's working directory outside the checkout and its local instructions.
        run = Path(tempfile.mkdtemp(prefix="psl_luna_multi_delivery.")).resolve()
        print(f"Evidence directory: {run}", flush=True)
        packages = stage(run, labels, venv)
        save(run / "run.json", {"cases": labels, "platform": sys.platform, "python": sys.version.split()[0],
                                 "expat": pyexpat.EXPAT_VERSION, "packages": packages})
        for label in labels:
            outcome = run_case(run, label, codex, args.timeout)
            if re.search(r"rate.limit|quota|usage limit", str(outcome.get("error")), re.I):
                break
    results = {label: check_case(run, label) for label in labels}
    save(run / "verification.json", results)
    for label, result in results.items():
        print(f"{label}: {'PASS' if result['passed'] else 'FAIL'}", flush=True)
        for error in result["errors"]:
            print(f"  {error}", flush=True)
    return 0 if all(result["passed"] for result in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
