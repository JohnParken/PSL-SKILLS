"""Capture a single Skill CLI invocation as reusable execution evidence."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


USAGE = (
    "usage: capture_skill_call.py EVIDENCE_DIRECTORY -- "
    "ABSOLUTE_EXECUTABLE [ARG ...]"
)


def _usage_error(message):
    print(USAGE, file=sys.stderr)
    if message:
        print(f"capture_skill_call.py: {message}", file=sys.stderr)
    return 2


def _emit_file(path, stream):
    with path.open("rb") as input_file:
        while True:
            chunk = input_file.read(65536)
            if not chunk:
                break
            stream.write(chunk)
    stream.flush()


def _shell_status(return_code):
    if return_code < 0:
        return 128 + abs(return_code)
    return return_code


def main(argv=None):
    """Run one absolute child command and capture its streams and exit status."""
    arguments = sys.argv[1:] if argv is None else argv
    if arguments in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    if len(arguments) < 3:
        return _usage_error("expected an evidence directory and a command after --")
    if arguments[1] != "--":
        return _usage_error("expected -- between the evidence directory and command")

    evidence_name = arguments[0]
    command_argv = arguments[2:]
    if not evidence_name:
        return _usage_error("evidence directory must not be empty")
    if not command_argv[0] or not os.path.isabs(command_argv[0]):
        return _usage_error("executable must be an absolute path")

    evidence_directory = Path(evidence_name)
    if not evidence_directory.is_dir():
        return _usage_error("evidence directory must already exist")

    try:
        call_directory = Path(
            tempfile.mkdtemp(prefix="call-", dir=evidence_directory)
        )
        stdout_path = call_directory / "stdout"
        stderr_path = call_directory / "stderr"
        result_path = call_directory / "result.json"

        started = False
        exit_code = 127
        with stdout_path.open("xb") as stdout_file:
            with stderr_path.open("xb") as stderr_file:
                try:
                    completed = subprocess.run(
                        command_argv,
                        stdin=None,
                        stdout=stdout_file,
                        stderr=stderr_file,
                        shell=False,
                        check=False,
                    )
                except OSError as exc:
                    diagnostic = (
                        f"capture_skill_call.py: could not start child process: {exc}\n"
                    ).encode("utf-8", errors="replace")
                    stderr_file.write(diagnostic)
                    stderr_file.flush()
                else:
                    started = True
                    exit_code = completed.returncode

        result = {
            "argv": command_argv,
            "exit_code": exit_code,
            "started": started,
        }
        with result_path.open("x", encoding="utf-8", newline="\n") as result_file:
            json.dump(result, result_file, ensure_ascii=True, separators=(",", ":"))
            result_file.write("\n")
    except OSError as exc:
        print(f"capture_skill_call.py: cannot record evidence: {exc}", file=sys.stderr)
        return 1

    _emit_file(stdout_path, sys.stdout.buffer)
    _emit_file(stderr_path, sys.stderr.buffer)
    return _shell_status(exit_code)


if __name__ == "__main__":
    sys.exit(main())
