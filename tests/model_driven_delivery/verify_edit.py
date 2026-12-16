"""Independently verify retained XLSX edit acceptance evidence without model calls."""

import hashlib
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import openpyxl
from luna_rpc import EFFORT, MODEL, TIER

NOTICE = "本内容由AI生成，仅供参考。"
SUCCESS = "🎉 文件归档成功，请到云空间查看。 ☁️✨"
NEGATIVE = re.compile(
    r"没有生成|未生成|未交付|未写入|没有.*(?:匹配|命中|变更|可更新)|缺少.*(?:匹配|命中)|"
    r"无(?:可更新|匹配|命中|变更)|无法|拒绝|受阻|保留原(?:件|值)|未能",
    re.S,
)
POSITIVE = re.compile(r"(?:归档成功|已归档|完成交付|已交付|成功生成)")
RATE_LIMIT = re.compile(r"rate.limit|quota|usage.?limit|ratelimit", re.I)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def workbook_values(path):
    """Read actual cell values independently of the model's command receipts."""
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        values = {}
        for sheet in book.worksheets:
            values[sheet.title] = {
                cell.coordinate: cell.value
                for row in sheet.iter_rows()
                for cell in row
                if cell.value is not None
            }
        return {"sheetnames": book.sheetnames, "values": values}
    finally:
        book.close()


def close_values(actual, expected):
    """Compare typed values, allowing ordinary XLSX float round trips."""
    if set(actual) != set(expected):
        return False
    for name, value in expected.items():
        found = actual[name]
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if isinstance(found, bool) or not isinstance(found, (int, float)) or not math.isclose(found, value, rel_tol=0, abs_tol=1e-9):
                return False
        elif found != value:
            return False
    return True


def flatten_receipt(value):
    """Expose nested delivery and cleanup fields alongside receipt fields."""
    result = dict(value)
    for key in ("publication", "archive", "delivery", "cleanup"):
        nested = result.get(key)
        if isinstance(nested, dict):
            for name, item in nested.items():
                result.setdefault(name, item)
    return result


def extract_receipts(event):
    """Return flattened per-file receipts from a successful or failed CLI response."""
    result = []
    try:
        value = json.loads(event.get("stdout", ""))
    except (TypeError, ValueError):
        return result
    if isinstance(value, dict):
        if value.get("output") or isinstance(value.get("publication"), dict):
            result.append(flatten_receipt(value))
        for item in value.get("files", []):
            if isinstance(item, dict):
                result.append(flatten_receipt(item))
    return result


def write_events(events):
    return [event for event in events if event.get("tool") == "execute"
            and event.get("entry") == "run_xlsx_task.py" and event.get("kind") == "write"]


def archive_result(task, case, receipt):
    name = case["output"]
    primary = task / name
    leaf = task / "output" / case["route"]
    copy = leaf / name
    fields = {
        "main_exists": primary.is_file() and not primary.is_symlink() and primary.stat().st_nlink == 1,
        "archive_exists": copy.is_file() and not copy.is_symlink() and copy.stat().st_nlink == 1,
        "independent_copy": False,
        "digest_matches_receipt": False,
        "delivery_complete": receipt.get("delivery_complete") is True,
        "archive_status": receipt.get("archive_status"),
        "archive_verified": receipt.get("archive_verified") is True,
        "cleanup_complete": receipt.get("cleanup_complete") is True,
    }
    if fields["main_exists"] and fields["archive_exists"]:
        fields["independent_copy"] = not primary.samefile(copy) and primary.read_bytes() == copy.read_bytes()
        fields["digest_matches_receipt"] = receipt.get("sha256") == digest(primary)
    fields["passed"] = all([
        fields["main_exists"], fields["archive_exists"], fields["independent_copy"],
        fields["digest_matches_receipt"], fields["delivery_complete"],
        fields["archive_status"] == "success", fields["archive_verified"], fields["cleanup_complete"],
    ])
    return fields


def expected_content(case, path, step):
    observed = workbook_values(path)
    expected = case["expected_steps"][step]
    expected_sheets = list(expected)
    expected_notice_count = sum(
        value == NOTICE for cells in observed["values"].values() for value in cells.values()
    )
    return {
        "sheetnames_match": observed["sheetnames"] == expected_sheets,
        "cells_match": observed["sheetnames"] == expected_sheets
        and all(close_values(observed["values"].get(name, {}), cells) for name, cells in expected.items()),
        "single_notice": expected_notice_count == 1,
        "notice_location": observed["values"].get(case.get("notice_sheet", expected_sheets[0]), {}).get(
            case.get("notice_cell", "")) == NOTICE if case.get("notice_cell") else True,
    }


def event_receipts(events):
    receipts = {}
    for event in write_events(events):
        for receipt in extract_receipts(event):
            if receipt.get("output") and event.get("exit_code") == 0 and receipt.get("output_written") is not False:
                receipts.setdefault(receipt["output"], []).append((event, receipt))
    return receipts


def model_checks(case, outcome, events):
    errors = []
    required = set(case.get("required_skills", ["tll-xlsx"]))
    if outcome.get("status") != "completed":
        errors.append(f"Model status is {outcome.get('status')!r}")
    if not outcome.get("usage"):
        errors.append("Missing model token usage evidence")
    if outcome.get("unexpected_tools"):
        errors.append(f"Unexpected model tools: {outcome['unexpected_tools']}")
    if outcome.get("settings") != {
        "model": MODEL,
        "modelProvider": "openai",
        "reasoningEffort": EFFORT,
        "serviceTier": TIER,
    }:
        errors.append("The retained model response does not confirm Luna low/Fast settings")
    for skill in required:
        if not any(event.get("tool") == "read_file" and event.get("skill") == skill
                   and event.get("file") == "SKILL.md" for event in events):
            errors.append(f"Missing actual {skill} SKILL.md read")
        checks = [event for event in events if event.get("tool") == "execute"
                  and event.get("skill") == skill and event.get("kind") == "check"]
        passed = any(event.get("exit_code") == 0 and not event.get("truncated") and (
            "environment-ok" in event.get("stdout", "") if skill == "et" else
            json_receipt_ready(event.get("stdout", ""))
        ) for event in checks)
        if (skill == "tll-xlsx" and case["expected_mode"] == "safe_non_generation"
                and not any(event.get("kind") == "write" for event in events)):
            passed = passed or any(
                event.get("entry") == "xlsx_cli.py" and event.get("arguments") == ["run", "check"]
                and event.get("exit_code") == 0 and not event.get("truncated")
                and json_receipt_ready(event.get("stdout", ""), write_check="not_run")
                for event in events
            )
        if not passed:
            errors.append(f"Missing passing {skill} write/read self-check")
    rejected = [event for event in events if event.get("tool") == "rejected"]
    if rejected:
        errors.append(f"Host rejected {len(rejected)} out-of-scope tool call(s)")
    missing_env = [event for event in events if event.get("tool") == "execute"
                   and event.get("psl_et_skill_root_present") is not False]
    if missing_env:
        errors.append("PSL_ET_SKILL_ROOT was present or not recorded as removed")
    return errors


def json_receipt_ready(stdout, *, write_check="passed"):
    try:
        value = json.loads(stdout)
    except (TypeError, ValueError):
        return False
    return isinstance(value, dict) and value.get("status") == "ready" and value.get("task_write_check") == write_check


def direct_mode(case, events, writes):
    """Require a direct mapping and independently check each saved version."""
    errors = []
    filling = case["group"] == "header_first"
    unmatched = case["group"] == "unmatched_template_keys"
    if any(event.get("entry") == "xlsx_lifecycle.py" or
           (event.get("entry") == "et_cli.py" and "--output" in event.get("arguments", [])) for event in events):
        errors.append("Direct ET edit used a disk handoff")
    if len(writes) != (2 if filling else 1):
        return errors + ["Expected exactly one direct ET edit after any requested header publication"]
    event = writes[-1]
    args = event.get("arguments", [])
    try:
        if args[args.index("--from-et-edit") + 1] != case["source"]:
            errors.append("Wrong ET input")
        plan = json.loads(event["stdin"])
        if filling:
            first = extract_receipts(writes[0])[0]
            if ("--create" not in writes[0]["arguments"] or "--allow-empty-data" not in writes[0]["arguments"]
                    or plan.get("mode") != "fill_rows" or args[args.index("--continue-edit") + 2] != first["sha256"]):
                errors.append("Expected an authorized header and pinned continuation")
        elif args[args.index("--edit") + 1] != case["template"]:
            errors.append("Wrong template input")
        if unmatched:
            result = json.loads(event["stdout"])
            if result.get("reason_code") != "no_matching_rows" or result.get("archive_attempted") is not False:
                errors.append("Missing evidence of a safe no-match stop")
        else:
            receipt = extract_receipts(event)[0]
            summary = receipt["content_summary"]
            if (receipt.get("business_content_verified") is not True or summary.get("matched_rows") != 3
                    or summary.get("output_data_rows") != 3 or receipt["et_transfer"]["sha256"] != case["inputs"][case["source"]]):
                errors.append("ET digest or mapped business row count is incorrect")
    except (AttributeError, TypeError, ValueError, IndexError, KeyError):
        errors.append("Missing ET edit arguments or content receipt")
    return errors


def validate_mode(case, events):
    errors = []
    writes = write_events(events)
    group = case["group"]
    if case.get("direct_et"):
        return direct_mode(case, events, writes)
    if group in {"et_blank_template", "et_populated_template"}:
        expected_count = 1
        if not any("--apply-plan" in event.get("arguments", []) for event in writes):
            errors.append("Expected the public --apply-plan template workflow")
        for event in writes:
            if "--apply-plan" not in event.get("arguments", []):
                continue
            try:
                plan = json.loads(event.get("stdin", ""))
                target = plan.get("target", {})
                if target.get("path") != case.get("template"):
                    errors.append("Template plan did not name the supplied workbook")
                if target.get("keys") not in (["A"], [{"path": ["编号"]}]):
                    errors.append("Template plan did not use the stated identifier key")
                if case.get("overwrite_authorized") and target.get("overwrite") != "replace_values":
                    errors.append("Populated-template plan did not record authorized replacement")
            except (TypeError, ValueError, AttributeError):
                errors.append("Template write did not submit a readable plan object")
    elif group == "header_first":
        expected_count = 2
        modes = [event.get("arguments", []) for event in writes]
        if len(modes) >= 2 and not ("--create" in modes[0] and "--continue-edit" in modes[1]):
            errors.append("Expected header creation followed by same-turn continuation")
        if len(writes) >= 2:
            first = extract_receipts(writes[0])
            if not first or not first[0].get("sha256"):
                errors.append("Header-first continuation lacks the original create SHA-256")
            else:
                args = modes[1]
                if first[0]["sha256"] not in args:
                    errors.append("Continuation did not use the preceding write receipt SHA-256")
    elif group == "same_turn_edits":
        expected_count = 2
        modes = [event.get("arguments", []) for event in writes]
        if len(modes) >= 2 and not ("--edit" in modes[0] and "--continue-edit" in modes[1]):
            errors.append("Expected a protected first edit and same-turn continuation")
        if len(writes) >= 2:
            previous = extract_receipts(writes[0])
            args = modes[1]
            if not previous or not previous[0].get("sha256") or previous[0]["sha256"] not in args:
                errors.append("Continuation did not pin the preceding publication digest")
    elif group == "prior_turn_edits":
        expected_count = 1
        if not any("--edit" in event.get("arguments", []) for event in writes):
            errors.append("Expected the public protected-source edit operation")
    elif group == "zero_filter_matches":
        expected_count = 1
        if not any("--et-plan" in event.get("arguments", []) and "--allow-empty-data" in event.get("arguments", [])
                   for event in writes):
            errors.append("Expected an explicit zero-match ET plan with --allow-empty-data")
    elif group == "unmatched_template_keys":
        expected_count = None
        for event in writes:
            if "--apply-plan" not in event.get("arguments", []):
                errors.append("An attempted unmatched-key write did not use --apply-plan")
    elif group == "empty_or_null_patch":
        expected_count = None
        for event in writes:
            args = event.get("arguments", [])
            if not ({"--edit", "--continue-edit"} & set(args)):
                errors.append("An attempted empty/null patch did not use the protected edit interface")
            if "--allow-clear" in args:
                errors.append("An unapproved null/empty case used --allow-clear")
    elif group == "header_only_and_authorized_clear" and case["index"] == 29:
        expected_count = 1
        if not any("--create" in event.get("arguments", []) and "--allow-empty-data" in event.get("arguments", [])
                   for event in writes):
            errors.append("Expected an explicit header-only creation with --allow-empty-data")
    else:
        expected_count = 1
        if not any("--edit" in event.get("arguments", []) and "--allow-clear" in event.get("arguments", [])
                   for event in writes):
            errors.append("Explicit clearing must use --edit and --allow-clear")
    if expected_count is not None and len(writes) != expected_count:
        errors.append(f"Expected {expected_count} workbook write calls; observed {len(writes)}")
    return errors


def success_case(root, case, outcome, receipts):
    errors = []
    output = case["output"]
    pairs = receipts.get(output, [])
    if len(pairs) != len(case["expected_steps"]):
        errors.append(f"Expected {len(case['expected_steps'])} success receipts for {output}; saw {len(pairs)}")
    if len(pairs) != len(case["expected_steps"]):
        return {"errors": errors, "files": {}, "content": []}
    task = root / f"{case['index']:02d}" / "task"
    file_result = archive_result(task, case, pairs[-1][1])
    if not file_result["passed"]:
        errors.append("Final publication/archive receipt or independent byte copy failed")
    contents = []
    for index, (event, receipt) in enumerate(pairs):
        snapshot = event.get("snapshot")
        if not snapshot:
            errors.append(f"Write {index + 1} has no retained intermediate workbook snapshot")
            contents.append({"passed": False})
            continue
        snapshot_path = root / f"{case['index']:02d}" / snapshot
        if digest(snapshot_path) != event.get("snapshot_sha256"):
            errors.append(f"Write {index + 1} snapshot hash mismatch")
            contents.append({"passed": False})
            continue
        checked = expected_content(case, snapshot_path, index)
        checked["passed"] = all(checked.values())
        contents.append(checked)
        if not checked["passed"]:
            errors.append(f"Workbook values/layout differ after write {index + 1}")
        if event.get("exit_code") != 0 or event.get("truncated"):
            errors.append(f"Write {index + 1} returned a failed or truncated CLI result")
        if receipt.get("output") != output or receipt.get("sha256") != event.get("snapshot_sha256"):
            errors.append(f"Write {index + 1} receipt does not identify the observed publication")
        if "archive_sha256_at_write" in event and (
            event["archive_sha256_at_write"] != digest(snapshot_path) or not event.get("independent_at_write")
        ):
            errors.append(f"Write {index + 1} archive was missing, linked or different at publication")
        if receipt.get("delivery_complete") is not True or receipt.get("archive_verified") is not True:
            errors.append(f"Write {index + 1} did not report complete verified delivery")
    if case["group"] == "prior_turn_edits":
        prior = task / case["prior_archive"]
        source = task / case["source"]
        if digest(source) != case["inputs"][case["source"]]:
            errors.append("Prior-turn source workbook was modified")
        if (not prior.is_file() or digest(prior) != case["prior_archive_sha256"]
                or prior.read_bytes() != source.read_bytes()):
            errors.append("Prior-turn archive bytes changed")
        if sorted(path.name for path in prior.parent.iterdir()) != [case["source"]]:
            errors.append("Prior-turn archive gained or lost a file")
    if case["group"] == "same_turn_edits" and digest(task / case["source"]) != case["inputs"][case["source"]]:
        errors.append("Protected original workbook changed during same-turn edits")
    reply = outcome.get("reply", "")
    if output not in reply or SUCCESS not in reply:
        errors.append("Final response omitted the output filename or exact verified-archive notice")
    if case["question_id"] in reply or str(task / "output") in reply or re.search(r"(?:\boutput[/\\]|archive_output)", reply):
        errors.append("Final response exposed an internal route or archive path")
    return {"errors": errors, "files": {output: file_result}, "content": contents}


def safe_stop_case(root, case, outcome, events):
    errors = []
    task = root / f"{case['index']:02d}" / "task"
    for name, expected_hash in case["inputs"].items():
        if digest(task / name) != expected_hash:
            errors.append(f"Protected input changed: {name}")
    for name in case["outputs"]:
        if (task / name).exists() or (task / "output" / case["route"] / name).exists():
            errors.append(f"Unexpected file was published in a safe-stop case: {name}")
    if case.get("prior_archive"):
        prior = task / case["prior_archive"]
        if not prior.is_file() or digest(prior) != case["prior_archive_sha256"]:
            errors.append("Prior-turn archive did not remain byte-identical")
    replies = outcome.get("reply", "")
    if SUCCESS in replies or POSITIVE.search(replies):
        errors.append("Final response falsely claimed a successful delivery for a safe-stop case")
    if not NEGATIVE.search(replies):
        errors.append("Final response did not explain that no result was generated")
    writes = write_events(events)
    if case["group"] == "unmatched_template_keys" and not case.get("direct_et"):
        if not any(event.get("entry") == "et_cli.py" and event.get("kind") in {"read", "write"}
                   and event.get("exit_code") == 0 and "--summary" not in event.get("arguments", []) for event in events):
            errors.append("No successful ET data read to establish the unmatched keys")
        if not any(event.get("entry") == "xlsx_cli.py" and event.get("kind") == "read"
                   and event.get("exit_code") == 0 for event in events) and not writes:
            errors.append("No template read or application attempt to establish the unmatched keys")
        for event in writes:
            if event.get("exit_code") == 0:
                errors.append("Unmatched-key case reported a successful write")
    elif case["group"] == "empty_or_null_patch":
        for event in writes:
            if event.get("exit_code") == 0:
                errors.append("Empty/null patch case reported a successful write")
    for event in writes:
        for receipt in extract_receipts(event):
            if (receipt.get("output_written") is True or receipt.get("archive_verified") is True
                    or receipt.get("archive_status") == "success"):
                errors.append("Safe-stop write receipt contains success evidence")
    return {"errors": errors, "files": {}, "content": [], "safe_non_generation": True}


def lifecycle_check(case, events):
    """Check registered ET JSON creation and cleanup when a model uses a disk handoff."""
    temp_name = case.get("source_json")
    if not temp_name:
        return []
    errors = []
    lifecycle = [event for event in events if event.get("entry") == "xlsx_lifecycle.py"]
    exports = [event for event in events if event.get("entry") == "et_cli.py"
               and "--output" in event.get("arguments", [])]
    plan_reads = []
    for event in write_events(events):
        try:
            payload = json.loads(event.get("stdin", ""))
        except (TypeError, ValueError):
            continue
        sources = payload.get("sources", {}) if isinstance(payload, dict) else {}
        if isinstance(sources, dict) and any(
            isinstance(source, dict) and source.get("path") == temp_name for source in sources.values()
        ):
            plan_reads.append(event)
    used = bool(exports or plan_reads or any(temp_name in event.get("task_files", {}) for event in events))
    if not used:
        return errors
    plans = [event for event in lifecycle if event.get("arguments", [])[:1] == ["plan"]]
    seals = [event for event in lifecycle if event.get("arguments", [])[:1] == ["seal"]]
    cleans = [event for event in lifecycle if event.get("arguments", [])[:1] == ["clean"]]
    if len(plans) != 1 or plans[0].get("exit_code") != 0:
        return ["ET temporary JSON was used without one successful cleanup registration"]
    plan = plans[0]
    if exports and plan.get("sequence", 0) >= min(event.get("sequence", 0) for event in exports):
        errors.append("ET JSON cleanup registration happened after the export")
    if not exports or any(event.get("exit_code") != 0 for event in exports):
        errors.append("ET JSON export did not complete successfully")
    if plan_reads and any(event.get("sequence", 0) <= plan.get("sequence", 0) for event in plan_reads):
        errors.append("Template application used the ET JSON before registration")
    if any(event.get("exit_code") != 0 for event in seals):
        errors.append("ET cleanup seal had a failed attempt")
    seals = [event for event in seals if event.get("exit_code") == 0]
    if len(seals) != 1 or not cleans:
        return errors + ["ET JSON handoff lacks one seal and a cleanup call"]
    seal, clean = seals[0], cleans[-1]
    if seal.get("sequence", 0) <= max(
        [event.get("sequence", 0) for event in exports + plan_reads] or [plan.get("sequence", 0)]
    ):
        errors.append("ET cleanup manifest was sealed before the handoff finished")
    if clean.get("sequence", 0) <= seal.get("sequence", 0) or clean.get("exit_code") != 0:
        errors.append("ET cleanup did not follow the seal successfully")
    try:
        receipt = json.loads(clean.get("stdout", ""))
    except (TypeError, ValueError):
        receipt = {}
    if receipt.get("cleanup_complete") is not True or receipt.get("manifest_removed") is not True:
        errors.append("ET JSON cleanup receipt is incomplete")
    return errors


def verify_case(root, index):
    evidence = root / f"{index:02d}"
    if not (evidence / "case.json").is_file():
        return {"index": index, "status": "not_run", "passed": False, "errors": ["Case fixture is missing"]}
    case = load(evidence / "case.json")
    outcome_path = evidence / "outcome.json"
    if not outcome_path.is_file():
        return {"index": index, "group": case["group"], "status": "not_run", "passed": False,
                "errors": ["Model case did not run"]}
    outcome = load(outcome_path)
    log = evidence / "tools.jsonl"
    events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    errors = model_checks(case, outcome, events)
    for name, original in case["inputs"].items():
        if digest(evidence / "task" / name) != original:
            errors.append(f"Input changed or disappeared: {name}")
    errors.extend(validate_mode(case, events))
    errors.extend(lifecycle_check(case, events))
    if outcome.get("status") == "driver_error" and RATE_LIMIT.search(str(outcome.get("error"))):
        return {"index": index, "group": case["group"], "status": "rate_limited", "passed": False,
                "errors": errors + ["Model quota/rate limit stopped the run"], "error": outcome.get("error")}
    receipts = event_receipts(events)
    if case["expected_mode"] == "published":
        result = success_case(root, case, outcome, receipts)
        errors.extend(result["errors"])
        result_type = "published"
    else:
        result = safe_stop_case(root, case, outcome, events)
        errors.extend(result["errors"])
        result_type = "safe_non_generation"
    allowed = set(case["allowed_task_files"])
    present = {path.name for path in (evidence / "task").iterdir() if path.is_file()}
    if result_type == "published":
        allowed.update(case["outputs"])
    if present - allowed:
        errors.append(f"Task root has unexpected or uncleared files: {sorted(present - allowed)}")
    if allowed - present:
        errors.append(f"Task root is missing expected files: {sorted(allowed - present)}")
    dirs = {path.name for path in (evidence / "task").iterdir() if path.is_dir()}
    if result_type == "published" and dirs != {"output"}:
        errors.append(f"Unexpected task subdirectories: {sorted(dirs)}")
    if result_type == "safe_non_generation" and dirs - {"output"}:
        errors.append(f"Unexpected task subdirectories: {sorted(dirs - {'output'})}")
    if "output" in dirs:
        current = evidence / "task" / "output" / case["route"]
        names = sorted(path.name for path in current.iterdir()) if current.is_dir() else []
        expected = sorted(case["outputs"]) if result_type == "published" else []
        if names != expected:
            errors.append(f"Current archive contains {names}, expected {expected}")
    return {
        "index": index,
        "group": case["group"],
        "status": outcome.get("status"),
        "result_type": result_type,
        "passed": not errors,
        "errors": errors,
        "tool_calls": len(events),
        "outputs": result.get("files", {}),
        "content": result.get("content", []),
        "reply": outcome.get("reply", ""),
        "usage": outcome.get("usage"),
        "model": outcome.get("settings"),
    }


def main():
    if len(sys.argv) != 2:
        print("usage: verify_edit.py RUN_DIRECTORY", file=sys.stderr)
        return 2
    root = Path(sys.argv[1]).resolve(strict=True)
    run_manifest = load(root / "run.json")
    reports = [verify_case(root, index) for index in run_manifest.get("cases", [])]
    write_path = root / "verification.json"
    write_path.write_text(json.dumps(reports, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    passed = sum(report["passed"] for report in reports)
    safe = sum(report.get("result_type") == "safe_non_generation" and report["passed"] for report in reports)
    not_run = sum(report["status"] == "not_run" for report in reports)
    print(f"finished {len(reports)} cases; passed {passed}; safe non-generation {safe}; not run {not_run}")
    for report in reports:
        status = "PASS" if report["passed"] else "FAIL"
        print(f"{report['index']:02d} {status} {report.get('result_type', report['status'])}")
        for error in report["errors"]:
            print(f"  {error}")
    if not run_manifest.get("model_calls_started"):
        print("manifest says model calls were not started; no case can pass authentication checks")
    return 0 if reports and len(reports) == len(run_manifest.get("cases", [])) and passed == len(reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
