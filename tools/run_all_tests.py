"""Run repository regression suites in stratified separate processes; never package tests.

Stdlib skill and repository unit suites run with -I -S -B.
TL dependency-backed suites run with -I -B (site-packages visible)
when dependencies are present or --include-tl is specified.
Independent runtime/ZIP acceptance suites run when --include-runtime is specified.
"""
from __future__ import annotations

import argparse
from concurrent.futures import Future, ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from xml.parsers import expat

ROOT = Path(__file__).resolve().parents[1]
XLSX_SUITE = "skills/tll-xlsx/scripts/test"
XLSX_RUNTIME_REASON = "requires openpyxl==3.0.7 and pandas==2.3.3; use the tll-xlsx group or TLL_XLSX_TEST_PYTHON"
TL_REQUIREMENTS = {
    "skills/et/scripts/test": (),
    "skills/tl-docx/scripts/test": ("docx",),
    "skills/tl-pdf/scripts/test": ("pdfplumber", "pypdfium2"),
    "skills/tl-pptx/scripts/test": ("pptx", "fitz", "lxml", "PIL", "yaml", "xlsxwriter"),
    XLSX_SUITE: ("openpyxl", "pandas"),
}
RUNTIME_TESTS = ("test_skill_runtime_packages.py", "test_tl_pptx_runtime.py", "test_restricted_skill_runtime.py")
HANDOFF_TESTS = ("test_et_xlsx_workflow_handoff.py", "test_compute_document_handoff.py")
MODEL_DELIVERY_TEST = "test_model_driven_delivery_contract.py"
MODEL_DELIVERY_MODULES = ("docx", "openpyxl", "pptx")
MACHINE_RESULT_PREFIX = "PSL_SKILL_TEST_RESULT="


def _machine_result(stdout: str) -> dict | None:
    """Read the runner's final structured line, rejecting malformed summaries."""
    lines = stdout.splitlines()
    if not lines or not lines[-1].startswith(MACHINE_RESULT_PREFIX):
        return None
    try:
        item = json.loads(lines[-1][len(MACHINE_RESULT_PREFIX):])
    except json.JSONDecodeError:
        return None
    if not isinstance(item, dict):
        return None
    for name in ("tests", "tests_run", "tests_executed"):
        value = item.get(name)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return None
    skipped = item.get("skipped")
    if not isinstance(skipped, int) or isinstance(skipped, bool) or skipped < 0:
        return None
    if not 0 <= item["tests_executed"] <= item["tests_run"] <= item["tests"]:
        return None
    return item


def _without_machine_result(stdout: str) -> str:
    """Keep captured legacy logs free of the opt-in runner protocol line."""
    lines = stdout.splitlines(keepends=True)
    if lines and lines[-1].startswith(MACHINE_RESULT_PREFIX):
        return "".join(lines[:-1])
    return stdout


def _has_modules(python_exe: str, modules: tuple[str, ...]) -> bool:
    code = "import importlib.util, sys; sys.exit(0 if all(importlib.util.find_spec(m) for m in sys.argv[1:]) else 1)"
    res = subprocess.run([python_exe, "-I", "-B", "-c", code, *modules], capture_output=True, check=False)
    return res.returncode == 0


def _has_xlsx_runtime(python_exe: str) -> bool:
    code = ("import sys, openpyxl, pandas; "
            "sys.exit((openpyxl.__version__, pandas.__version__) != ('3.0.7', '2.3.3'))")
    try:
        result = subprocess.run([python_exe, "-I", "-B", "-c", code], capture_output=True, check=False)
    except OSError:
        return False
    return result.returncode == 0


def _run_suite(
    python_exe: str,
    isolated_stdlib: bool,
    directory: Path,
    *,
    pattern: str = "test_*.py",
    excludes: tuple[str, ...] = (),
    suite_name: str | None = None,
    layer: str = "stdlib",
    report_dir: Path | None = None,
    quiet: bool = False,
) -> dict:
    relative = suite_name or directory.relative_to(ROOT).as_posix()
    flags = ["-I", "-S", "-B"] if isolated_stdlib else ["-I", "-B"]
    command = [python_exe, *flags, str(ROOT / "tools/run_skill_tests.py"), str(directory), "-p", pattern,
               "--machine-result"]
    for item in excludes:
        command.extend(["--exclude", item])
    started = time.monotonic()
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    machine = _machine_result(result.stdout)
    stdout = _without_machine_result(result.stdout)
    collected = re.search(r"Collected ([0-9]+) tests", result.stdout)
    tests = machine["tests"] if machine is not None else int(collected[1]) if collected else 0
    tests_run = machine["tests_run"] if machine is not None else 0
    tests_executed = machine["tests_executed"] if machine is not None else 0
    skipped = machine["skipped"] if machine is not None else 0
    exit_code = result.returncode
    reason = None
    if result.returncode == 0 and machine is None:
        exit_code = 1
        reason = "test runner succeeded without a valid machine result"
    elif result.returncode == 0 and tests_executed == 0:
        exit_code = 1
        reason = "no test cases executed"
    item = {
        "suite": relative,
        "layer": layer,
        "status": "passed" if exit_code == 0 else "failed",
        "exit_code": exit_code,
        "tests": tests,
        "tests_run": tests_run,
        "tests_executed": tests_executed,
        "skipped": skipped,
        "seconds": round(time.monotonic() - started, 3),
    }
    if reason is not None:
        item["reason"] = reason
    if exit_code != result.returncode:
        item["raw_exit_code"] = result.returncode
    if report_dir is not None:
        name = relative.replace("/", "_")
        for channel in ("stdout", "stderr"):
            content = stdout if channel == "stdout" else result.stderr
            (report_dir / (name + "." + channel + ".txt")).write_text(content, encoding="utf-8")
    elif exit_code and quiet:
        item["_output"] = (stdout, result.stderr)
    elif exit_code:
        print(stdout, end="")
        print(result.stderr, end="", file=sys.stderr)
    if not quiet:
        print(json.dumps(item, ensure_ascii=False), flush=True)
    return item


def _not_run(suite_name: str, layer: str, reason: str, *, emit: bool = True) -> dict:
    item = {
        "suite": suite_name,
        "layer": layer,
        "status": "not_run",
        "exit_code": None,
        "tests": 0,
        "tests_run": 0,
        "tests_executed": 0,
        "skipped": 0,
        "seconds": 0.0,
        "reason": reason,
    }
    if emit:
        print(json.dumps(item, ensure_ascii=False), flush=True)
    return item


def _interpreter_inside_repo(python_exe: str, root: Path) -> Path | None:
    """Check the launch path, binary and active environment, including symlinked venvs."""
    repo_root = root.resolve()
    launch = Path(shutil.which(python_exe) or python_exe)
    # Resolving the final symlink alone loses the venv that owns bin/python.
    for path in (Path(os.path.abspath(launch)), launch.parent.resolve() / launch.name, launch.resolve()):
        if path.is_relative_to(repo_root):
            return path
    # Match the runtime driver's flags. On Python 3.12, -S would hide the venv prefix.
    probe = subprocess.run(
        [python_exe, "-I", "-B", "-c", "import json, sys; print(json.dumps([sys.executable, sys.prefix, *sys.path]))"],
        cwd=root, capture_output=True, text=True, check=True, timeout=20,
    )
    paths = json.loads(probe.stdout)
    if not isinstance(paths, list) or len(paths) < 2 or not all(isinstance(p, str) and p for p in paths):
        raise ValueError("invalid Python environment probe")
    for value in paths:
        path = Path(value).resolve()
        if path.is_relative_to(repo_root):
            return path
    return None


def main(argv=None):
    """Discover and run the repository's stdlib, dependency, and runtime test layers."""
    if sys.version_info < (3, 10):
        version = ".".join(map(str, sys.version_info[:3]))
        print(f"run_all_tests.py requires Python >=3.10 (current: {version}).", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-dir", type=Path)
    parser.add_argument("--jobs", "-j", type=int, default=1, help="Maximum concurrent suites (default: 1).")
    parser.add_argument("--tl-python", default=sys.executable, help="Python interpreter for TL dependency suites (-I -B).")
    parser.add_argument("--layer", choices=("all", "stdlib", "tl", "runtime"), default="all",
                        help="Select which test layer to execute (default: all).")
    parser.add_argument("--include-tl", action="store_true", help="Require TL suites selected for this run to have their dependencies.")
    parser.add_argument("--include-runtime", action="store_true", help="Include independent runtime/ZIP acceptance suites.")
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be a positive integer")
    run_stdlib = args.layer in ("all", "stdlib")
    run_tl = args.layer in ("all", "tl")
    run_runtime = args.layer in ("all", "runtime")
    include_tl = args.include_tl or args.layer == "tl"
    include_runtime = args.include_runtime or args.layer == "runtime"
    xlsx_python = os.environ.get("TLL_XLSX_TEST_PYTHON") or args.tl_python
    if run_runtime and include_runtime:
        for interpreter in dict.fromkeys((args.tl_python, xlsx_python)):
            try:
                inside = _interpreter_inside_repo(interpreter, ROOT)
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                parser.error(f"cannot verify runtime interpreter {interpreter}: {exc}")
            if inside is not None:
                print(
                    f"Runtime interpreter {interpreter} uses a path inside the repository ({inside}). "
                    "Use external environments for --tl-python and TLL_XLSX_TEST_PYTHON.",
                    file=sys.stderr,
                )
                return 2
    if args.report_dir is not None:
        args.report_dir.mkdir(parents=True, exist_ok=False)

    reports = []
    executor = ThreadPoolExecutor(max_workers=args.jobs) if args.jobs > 1 else None

    def run_suite(*positional, **keyword):
        if executor is None:
            return _run_suite(*positional, **keyword)
        return executor.submit(_run_suite, *positional, **keyword, quiet=True)

    def not_run(*positional):
        return _not_run(*positional, emit=executor is None)

    skill_dirs = sorted((ROOT / "skills").glob("*/scripts/test"))
    xlsx_ready = _has_xlsx_runtime(xlsx_python) if run_tl else False

    # 1. Stdlib unit suites (-I -S -B)
    if run_stdlib:
        for directory in skill_dirs:
            rel = directory.relative_to(ROOT).as_posix()
            if rel in TL_REQUIREMENTS:
                continue
            reports.append(run_suite(sys.executable, True, directory, layer="stdlib", report_dir=args.report_dir))

        reports.append(run_suite(sys.executable, True, ROOT / "tools/artifact_lifecycle/scripts/test",
                                  layer="stdlib", report_dir=args.report_dir))
        reports.append(
            run_suite(
                sys.executable,
                True,
                ROOT / "tests",
                excludes=(*RUNTIME_TESTS, *HANDOFF_TESTS, MODEL_DELIVERY_TEST),
                layer="stdlib",
                report_dir=args.report_dir,
            )
        )
        reports.append(run_suite(sys.executable, True, ROOT / "tests/pptx", layer="stdlib", report_dir=args.report_dir))

    # 2. TL dependency-backed suites (-I -B, site-packages visible)
    if run_tl:
        # Required runs must account for every declared suite, even if discovery missed it.
        for rel, modules in sorted(TL_REQUIREMENTS.items()):
            directory = ROOT / rel
            python_exe = args.tl_python
            if not directory.is_dir():
                if not include_tl:
                    continue
                ready = False
                reason = f"required TL test directory missing: {rel}"
            elif rel == XLSX_SUITE:
                python_exe, ready, reason = xlsx_python, xlsx_ready, XLSX_RUNTIME_REASON
            else:
                ready = _has_modules(python_exe, modules)
                reason = f"missing TL dependencies ({', '.join(modules)}); pass --tl-python or run via uv --group"
            if ready:
                reports.append(
                    run_suite(python_exe, False, directory, layer="tl", report_dir=args.report_dir)
                )
            elif include_tl:
                reports.append({
                    "suite": rel,
                    "layer": "tl",
                    "status": "failed",
                    "exit_code": 1,
                    "tests": 0,
                    "tests_run": 0,
                    "tests_executed": 0,
                    "skipped": 0,
                    "seconds": 0.0,
                    "reason": reason,
                })
                if executor is None:
                    print(json.dumps(reports[-1], ensure_ascii=False), flush=True)
            else:
                reports.append(not_run(rel, "tl", reason))

        handoff_suite = "tests/et-xlsx-handoff"
        if xlsx_ready:
            reports.append(run_suite(xlsx_python, False, ROOT / "tests", pattern="test_et_xlsx_workflow_handoff.py",
                                      suite_name=handoff_suite, layer="tl", report_dir=args.report_dir))
        elif include_tl:
            report = {"suite": handoff_suite, "layer": "tl", "status": "failed", "exit_code": 1,
                      "tests": 0, "tests_run": 0, "tests_executed": 0, "skipped": 0, "seconds": 0.0,
                      "reason": XLSX_RUNTIME_REASON}
            reports.append(report)
            if executor is None:
                print(json.dumps(report, ensure_ascii=False), flush=True)
        else:
            reports.append(not_run(handoff_suite, "tl", XLSX_RUNTIME_REASON))

        model_suite = "tests/model-driven-delivery"
        if xlsx_ready and _has_modules(xlsx_python, MODEL_DELIVERY_MODULES):
            reports.append(run_suite(xlsx_python, False, ROOT / "tests", pattern=MODEL_DELIVERY_TEST,
                                      suite_name=model_suite, layer="tl", report_dir=args.report_dir))
        else:
            reason = XLSX_RUNTIME_REASON + "; also requires python-docx and python-pptx in that interpreter"
            if include_tl:
                report = {"suite": model_suite, "layer": "tl", "status": "failed", "exit_code": 1,
                          "tests": 0, "tests_run": 0, "tests_executed": 0, "skipped": 0, "seconds": 0.0,
                          "reason": reason}
                reports.append(report)
                if executor is None:
                    print(json.dumps(report, ensure_ascii=False), flush=True)
            else:
                reports.append(not_run(model_suite, "tl", reason))

        documents_suite = "tests/compute-document-handoff"
        if xlsx_ready and _has_modules(xlsx_python, ("docx",)):
            reports.append(run_suite(xlsx_python, False, ROOT / "tests", pattern="test_compute_document_handoff.py",
                                      suite_name=documents_suite, layer="tl", report_dir=args.report_dir))
        elif include_tl:
            report = {"suite": documents_suite, "layer": "tl", "status": "failed", "exit_code": 1,
                      "tests": 0, "tests_run": 0, "tests_executed": 0, "skipped": 0, "seconds": 0.0,
                      "reason": XLSX_RUNTIME_REASON + "; also requires python-docx in that interpreter"}
            reports.append(report)
            if executor is None:
                print(json.dumps(report, ensure_ascii=False), flush=True)
        else:
            reports.append(not_run(documents_suite, "tl", XLSX_RUNTIME_REASON + "; also requires python-docx in that interpreter"))

    # 3. Runtime / ZIP acceptance suites
    if run_runtime:
        for pattern in RUNTIME_TESTS:
            suite_name = f"tests/{pattern}"
            if include_runtime:
                reports.append(
                    run_suite(
                        args.tl_python,
                        False,
                        ROOT / "tests",
                        pattern=pattern,
                        suite_name=suite_name,
                        layer="runtime",
                        report_dir=args.report_dir,
                    )
                )
            else:
                reports.append(not_run(suite_name, "runtime", "pass --include-runtime to run isolated ZIP/venv acceptance"))

    if executor is not None:
        resolved = []
        try:
            for pending in reports:
                item = pending.result() if isinstance(pending, Future) else pending
                output = item.pop("_output", None)
                if output is not None:
                    print(output[0], end="")
                    print(output[1], end="", file=sys.stderr)
                print(json.dumps(item, ensure_ascii=False), flush=True)
                resolved.append(item)
        finally:
            executor.shutdown(wait=True)
        reports = resolved

    executed = [item for item in reports if item["status"] != "not_run"]
    report = {
        "platform": sys.platform,
        "python": ".".join(map(str, sys.version_info[:3])),
        "expat": expat.EXPAT_VERSION,
        "suites": reports,
        "tests": sum(item["tests"] for item in reports),
        "tests_run": sum(item["tests_run"] for item in reports),
        "tests_executed": sum(item["tests_executed"] for item in reports),
        "skipped": sum(item["skipped"] for item in reports),
        "not_run": [item["suite"] for item in reports if item["status"] == "not_run"],
        "ok": bool(executed) and all(
            item["exit_code"] == 0 and item["tests"] > 0 and item["tests_executed"] > 0
            for item in executed
        ),
        "limitations": "Stratified regression results only; not all-platform, client visual or production host acceptance.",
    }
    if args.report_dir is not None:
        (args.report_dir / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
