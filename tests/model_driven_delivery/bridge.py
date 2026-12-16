"""Expose installed documentation and the case's allowlisted public Skill commands."""

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess

TOOL_SPECS = [
    {"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": {field: {"type": "string"}},
        "required": [field], "additionalProperties": False,
    }}
    for name, field, description in (
        ("read_file", "file_path", "Read an installed Skill's SKILL.md or a referenced text document."),
        ("execute", "command", "Run one documented public Skill CLI in the task directory or exact `ls -la` "
         "for top-level attachment discovery. Use the required interpreter, flags, and a quoted heredoc for JSON stdin."),
    )
]
SCRIPTS = {
    "tl-docx": {"tl_docx.py"},
    "wps": {"run_wps_task.py", "read_wps.py", "archive_delivery.py"},
    "tll-xlsx": {"xlsx_cli.py", "run_xlsx_task.py"},
    "tl-pptx": {"tl_pptx.py"},
}
WRITES = {
    ("tl_docx.py", "create"), ("run_wps_task.py", "create"),
    ("run_xlsx_task.py", "--create"), ("tl_pptx.py", "quick"),
}
CHECKS = {
    ("tl_docx.py", "check", "--write"), ("run_wps_task.py", "check"),
    ("xlsx_cli.py", "run", "check", "--write"), ("tl_pptx.py", "check", "--write"),
}
HEREDOC = re.compile(r"(.*?)\s+<<[ \t]*(['\"])([a-zA-Z_][a-zA-Z0-9_]*)\2\s*")


def invocation(command):
    if not isinstance(command, str) or len(command.encode()) > 32_768:
        raise ValueError("Expected one bounded command string")
    line, newline, tail = command.strip().partition("\n")
    if not newline:
        return shlex.split(line), None
    match = HEREDOC.fullmatch(line)
    body, _, delimiter = tail.rpartition("\n")
    if not match or delimiter != match[3] or delimiter in body.splitlines():
        raise ValueError("Use a single complete quoted heredoc for stdin")
    if not isinstance(json.loads(body), dict):
        raise ValueError("Expected a JSON object in stdin")
    return shlex.split(match[1]), body + "\n"


def json_object(data):
    try:
        value = json.loads(data)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def check_passed(skill, result):
    if result["exit_code"] != 0:
        return False
    stdout = result["stdout"]
    receipt = json_object(stdout)
    if skill == "wps":
        return "environment-ok" in stdout.splitlines()
    if skill == "tll-xlsx":
        return receipt.get("status") == "ready" and receipt.get("task_write_check") == "passed"
    return (receipt.get("status") == "environment-ok" and receipt.get("task_write_check") == "passed"
            and (skill != "tl-docx" or receipt.get("xml_resource_budget_available") is True))


def workbook_read_options(args):
    """Allow bounded, read-only workbook views; let the public CLI check combinations."""
    values = {"--sheet", "--range", "--preview-rows", "--max-output-bytes", "--max-output-chars", "--page-size"}
    remaining = iter(args)
    for token in remaining:
        if token in {"--summary", "--visible-only", "--cell-items"}:
            continue
        flag, equal, inline = token.partition("=")
        if flag not in values:
            return False
        value = inline if equal else next(remaining, "")
        if not value or value.startswith("-"):
            return False
        if flag == "--range" and not re.fullmatch(r"[A-Z]+\d+:[A-Z]+\d+", value):
            return False
        if flag == "--preview-rows" and value not in {"1", "2", "3", "4", "5"}:
            return False
        if flag not in {"--sheet", "--range", "--preview-rows"} and not re.fullmatch(r"[1-9]\d{0,4}", value):
            return False
    return True


def classify(entry, args, stdin, names):
    if stdin is None and args == ["--help"]:
        return "read", None
    if (entry, *args) in CHECKS and stdin is None:
        return "check", None
    clean = [arg for arg in args if arg not in {"--verbose", "--exact-name", "--ai-notice"}]
    if (len(clean) == 2 and (entry, clean[0]) in WRITES and clean[1] in names and stdin is not None
            and args.count("--ai-notice") <= 1
            and ("--exact-name" not in args or entry == "tl_docx.py")):
        return "write", clean[1]
    if stdin is not None:
        raise ValueError("Only the case's create command accepts stdin")
    if entry == "xlsx_cli.py" and args == ["run", "check"]:
        return "read", None
    if entry == "read_wps.py" and args == ["--check"]:
        return "read", None
    if len(args) == 3 and entry == "archive_delivery.py" and args[0] in names and args[1] == "--sha256" \
            and re.fullmatch(r"[a-fA-F0-9]{64}", args[2]):
        return "archive", args[0]
    if len(args) >= 2 and args[1] in names:
        if entry == "tl_docx.py" and args[0] in {"read", "validate"} and args[2:] in ([], ["--summary"]):
            return "read", args[1]
        if entry == "tl_pptx.py" and args[0] == "inspect" and args[2:] in ([], ["--summary"]):
            return "read", args[1]
    if entry == "read_wps.py" and args and args[0] in names and (
            len(args) == 1 or (len(args) == 3 and args[1] == "--paragraph-range"
                               and re.fullmatch(r"\d+:\d+", args[2]))):
        return "read", args[0]
    if entry == "xlsx_cli.py" and len(args) >= 3 and args[:2] == ["run", "read"] and args[2] in names:
        if workbook_read_options(args[3:]):
            return "read", args[2]
    raise ValueError("Invocation is outside this case's public CLI and file allowlist")


class DeliveryBridge:
    classify = staticmethod(classify)

    def __init__(self, install, task, evidence, question_id, files):
        self.install, self.task, self.evidence = install, task, evidence
        self.events = []
        self.read_entries = set()
        self.ready = set()
        self.names = {}
        for item in files:
            self.names.setdefault(item["skill"], set()).add(item["name"])
        self.scripts = {str(install / skill / "scripts" / name): (skill, name)
                        for skill in self.names for name in SCRIPTS[skill]}
        self.env = dict(os.environ, ROUTER_CONFIG_VARIABLES=json.dumps({"commonParam": [
            {"name": "questionId", "value": question_id},
        ]}), DOCX_DEBUG_ROUTER_CONFIG="0")

    def record(self, data):
        record = {"sequence": len(self.events) + 1, **data}
        self.events.append(record)
        with (self.evidence / "tools.jsonl").open("a", encoding="utf-8") as log:
            print(json.dumps(record, ensure_ascii=False), file=log)

    def read_file(self, file_path):
        path = Path(file_path.split("#", 1)[0])
        for skill in self.names:
            root = self.install / skill
            if not path.is_relative_to(root) or not path.resolve().is_relative_to(root):
                continue
            relative = path.relative_to(root)
            entry = relative == Path("SKILL.md")
            reference = relative.parts[:1] == ("references",) and path.suffix in {".md", ".json", ".txt"}
            if not entry and (not reference or skill not in self.read_entries):
                break
            data = path.read_bytes()
            if len(data) > 96_000:
                raise ValueError("Requested reference exceeds the test's read budget")
            if entry:
                self.read_entries.add(skill)
            self.record({"tool": "read_file", "skill": skill, "file": str(relative),
                         "sha256": hashlib.sha256(data).hexdigest()})
            return f"file_path: {path}\n\n{data.decode('utf-8')}"
        entries = [str(self.install / skill / "SKILL.md") for skill in self.names]
        raise ValueError("Copy the exact installed SKILL.md path from this case, then read only its references: "
                         + ", ".join(entries))

    def execute(self, command):
        argv, stdin = invocation(command)
        if argv == ["ls", "-la"] and stdin is None:
            skill, entry, args = None, "ls", ["-la"]
            kind, name = "read", None
        else:
            if len(argv) < 4:
                raise ValueError("Use the documented interpreter and public CLI")
            index = next((i for i, item in enumerate(argv[1:], 1) if not item.startswith("-")), 0)
            if not index or argv[index] not in self.scripts:
                entries = [str(self.install / skill / "SKILL.md") for skill in self.names]
                if index and "wps" in self.names and Path(argv[index]).name == "run_wps_edit.py":
                    edit = self.install / "wps" / "scripts" / "run_wps_edit.py"
                    if str(edit) in self.scripts:
                        raise ValueError(f"Unknown WPS edit path. Copy the registered script path exactly: {edit}")
                raise ValueError("Unknown CLI path. Copy the exact skill root from the listed entries: "
                                 + ", ".join(entries))
            skill, entry = self.scripts[argv[index]]
            flags = ["-I", "-B"] + (["-S"] if skill == "wps" else [])
            interpreter = self.install / skill / "scripts/.venv/bin/python"
            if skill not in self.read_entries or argv[0] != str(interpreter) or sorted(argv[1:index]) != sorted(flags):
                raise ValueError("Read the installed SKILL.md and use its interpreter path and isolation flags")
            args = argv[index + 1:]
            kind, name = self.classify(entry, args, stdin, self.names[skill])
        if kind in {"write", "archive"} and skill not in self.ready:
            raise ValueError("The documented write self-check must pass first")
        try:
            process = subprocess.run(argv, cwd=self.task, env=self.env, input=(stdin or "").encode(),
                                     capture_output=True, timeout=60, check=False)
            result = {"exit_code": process.returncode,
                      "stdout": process.stdout.decode("utf-8", "replace"),
                      "stderr": process.stderr.decode("utf-8", "replace"), "truncated": False}
        except subprocess.TimeoutExpired as exc:
            result = {"exit_code": None, "stdout": (exc.stdout or b"").decode("utf-8", "replace"),
                      "stderr": "Skill CLI timed out", "truncated": True}
        if kind == "check" and check_passed(skill, result):
            self.ready.add(skill)
        self.record({"tool": "execute", "skill": skill, "entry": entry, "kind": kind, "name": name,
                     "arguments": args, "stdin": stdin, **result})
        packet = json.dumps(result, ensure_ascii=False)
        if len(packet.encode()) > 40_960:
            return json.dumps({"exit_code": result["exit_code"], "truncated": True,
                               "detail": "Test tool output exceeds 40 KiB. Narrow the read."})
        return packet

    def call(self, tool, arguments):
        try:
            if len(self.events) >= 50:
                raise ValueError("Case tool-call limit reached")
            if tool == "read_file":
                return self.read_file(arguments["file_path"]), True
            if tool == "execute":
                return self.execute(arguments["command"]), True
            raise ValueError("Unknown test tool")
        except (ValueError, OSError, KeyError, TypeError) as exc:
            self.record({"tool": "rejected", "name": tool, "error": str(exc)})
            return str(exc), False
