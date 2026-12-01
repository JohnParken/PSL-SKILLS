"""Tests for the repository-only one-shot CLI evidence wrapper."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CAPTURE_SCRIPT = REPOSITORY_ROOT / "tools" / "capture_skill_call.py"


class CaptureSkillCallTests(unittest.TestCase):
    """Exercise command capture without touching repository task files."""

    def _run_capture(self, evidence_directory, command_argv, cwd):
        capture_argv = [
            sys.executable,
            "-I",
            "-S",
            "-B",
            str(CAPTURE_SCRIPT),
            str(evidence_directory),
            "--",
            *command_argv,
        ]
        return subprocess.run(
            capture_argv,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def test_captures_exact_output_and_exit_once_in_evidence_directory(self):
        stdout_bytes = b"\x00skill-stdout\xff\n"
        stderr_bytes = b"\x80skill-stderr\x00\n"
        child_code = (
            "from pathlib import Path\n"
            "import sys\n"
            "counter = Path(sys.argv[1])\n"
            "counter.write_bytes(counter.read_bytes() + b'x' "
            "if counter.exists() else b'x')\n"
            "sys.stdout.buffer.write(b'\\x00skill-stdout\\xff\\n')\n"
            "sys.stderr.buffer.write(b'\\x80skill-stderr\\x00\\n')\n"
            "sys.exit(3)\n"
        )

        with tempfile.TemporaryDirectory(prefix="capture-skill-call-") as temp_root:
            root = Path(temp_root)
            evidence_directory = root / "evidence"
            working_directory = root / "task"
            evidence_directory.mkdir()
            working_directory.mkdir()
            sentinel = working_directory / "call-count"
            command_argv = [
                sys.executable,
                "-I",
                "-S",
                "-B",
                "-c",
                child_code,
                str(sentinel),
            ]

            completed = self._run_capture(
                evidence_directory, command_argv, working_directory
            )

            self.assertEqual(completed.returncode, 3)
            self.assertEqual(completed.stdout, stdout_bytes)
            self.assertEqual(completed.stderr, stderr_bytes)
            self.assertEqual(sentinel.read_bytes(), b"x")
            call_directories = list(evidence_directory.iterdir())
            self.assertEqual(len(call_directories), 1)
            call_directory = call_directories[0]
            self.assertTrue(call_directory.is_dir())
            self.assertTrue(call_directory.name.startswith("call-"))
            self.assertEqual(
                {path.name for path in call_directory.iterdir()},
                {"stdout", "stderr", "result.json"},
            )
            self.assertEqual((call_directory / "stdout").read_bytes(), stdout_bytes)
            self.assertEqual((call_directory / "stderr").read_bytes(), stderr_bytes)
            result = json.loads((call_directory / "result.json").read_text("utf-8"))
            self.assertEqual(
                result,
                {"argv": command_argv, "exit_code": 3, "started": True},
            )
            self.assertEqual(
                {path.name for path in working_directory.iterdir()}, {"call-count"}
            )

    def test_spawn_failure_is_recorded_and_emits_diagnostic(self):
        with tempfile.TemporaryDirectory(prefix="capture-skill-call-fail-") as temp_root:
            root = Path(temp_root)
            evidence_directory = root / "evidence"
            working_directory = root / "task"
            evidence_directory.mkdir()
            working_directory.mkdir()
            missing_executable = root / "missing-executable"
            command_argv = [str(missing_executable)]

            completed = self._run_capture(
                evidence_directory, command_argv, working_directory
            )

            self.assertEqual(completed.returncode, 127)
            self.assertEqual(completed.stdout, b"")
            self.assertIn(b"could not start child process", completed.stderr)
            call_directories = list(evidence_directory.iterdir())
            self.assertEqual(len(call_directories), 1)
            call_directory = call_directories[0]
            self.assertEqual((call_directory / "stdout").read_bytes(), b"")
            stderr_bytes = (call_directory / "stderr").read_bytes()
            self.assertEqual(stderr_bytes, completed.stderr)
            result = json.loads((call_directory / "result.json").read_text("utf-8"))
            self.assertEqual(
                result,
                {"argv": command_argv, "exit_code": 127, "started": False},
            )
            self.assertEqual(list(working_directory.iterdir()), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
