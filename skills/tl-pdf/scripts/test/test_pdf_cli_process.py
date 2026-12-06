"""CLI regressions for protected same-process PDF execution."""

import ast
from contextlib import ExitStack
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

TEST_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = TEST_DIR.parent
ENTRY = SCRIPTS_DIR / 'tl_pdf.py'
sys.path.insert(0, str(TEST_DIR))
from test_tl_pdf_cli import pdf_fixture, stream_text


class PDFCLIProcessTests(unittest.TestCase):
    """Exercise default CLI routing, process guards, and result isolation."""

    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        work_dir = resources.enter_context(tempfile.TemporaryDirectory(prefix='tl-pdf-cli-process-'))
        self.work = Path(work_dir)

    def run_cli(self, *args, timeout=20):
        """Run the public entry point in a disposable isolated interpreter."""
        return subprocess.run([sys.executable, '-I', '-B', str(ENTRY), *args], cwd=self.work,
                              env={**os.environ, 'PATH': ''}, capture_output=True,
                              timeout=timeout, check=False)

    def run_instrumented_cli(self, setup, *args, timeout=20):
        """Install process-wide guards before executing the real __main__ branch."""
        runner = self.work / 'instrumented.py'
        runner.write_text(
            f'import runpy\nimport sys\nsys.path.insert(0, {str(SCRIPTS_DIR)!r})\n{setup}\n'
            f'sys.argv = [{str(ENTRY)!r}, *{list(args)!r}]\n'
            f'runpy.run_path({str(ENTRY)!r}, run_name="__main__")\n', encoding='utf-8')
        return subprocess.run([sys.executable, '-I', '-B', str(runner)], cwd=self.work,
                              env={**os.environ, 'PATH': ''}, capture_output=True,
                              timeout=timeout, check=False)

    def write_page(self, name, text=b'PDF content'):
        """Write a one-page text PDF in the isolated test directory."""
        (self.work / name).write_bytes(pdf_fixture([stream_text(text, 720)]))

    def test_capabilities_keep_compatibility_and_advertise_protected_cli(self):
        """Retain the historical membership token while declaring current routing."""
        result = self.run_cli('--capabilities')
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        features = json.loads(result.stdout)['features']
        self.assertIn('bounded_cli_fallback', features)
        self.assertIn('protected_in_process_cli', features)
        self.assertIn('no_worker', features)

    def test_default_and_no_worker_alias_match_for_local_operations(self):
        """The compatibility flag produces the same results for checks, reads, and render."""
        self.write_page('sheet.pdf', b'Confirmed text')
        operations = (
            ('--check',),
            ('--summary', 'sheet.pdf'),
            ('sheet.pdf',),
            ('--render', '--pages', '1', 'sheet.pdf'),
            ('--check-render',),
        )
        for args in operations:
            with self.subTest(args=args):
                ordinary = self.run_cli(*args)
                alias = self.run_cli('--no-worker', *args)
                self.assertEqual((ordinary.returncode, ordinary.stdout, ordinary.stderr),
                                 (alias.returncode, alias.stdout, alias.stderr))
                self.assertIn(ordinary.returncode, (0, 1, 3))

    def test_default_operations_never_attempt_process_creation_or_uname(self):
        """Caught spawn denials and uname probes leave no marker in normal CLI modes."""
        self.write_page('sheet.pdf', b'Confirmed text')
        markers = self.work / 'forbidden-calls.txt'
        setup = f'''import errno
import os
import subprocess
from pathlib import Path
marker = Path({str(markers)!r})
def record(kind):
    with marker.open('a', encoding='ascii') as output:
        output.write(kind + "\\\\n")
def forbidden_spawn(*_args, **_kwargs):
    record("Popen")
    raise PermissionError(errno.EPERM, "private spawn detail")
def forbidden_uname():
    record("uname")
    raise AssertionError("platform probe is forbidden")
subprocess.Popen = forbidden_spawn
os.uname = forbidden_uname
'''
        operations = (
            ('--check',),
            ('--summary', 'sheet.pdf'),
            ('sheet.pdf',),
            ('--render', '--pages', '1', 'sheet.pdf'),
            ('--check-render',),
        )
        for args in operations:
            with self.subTest(args=args):
                result = self.run_instrumented_cli(setup, *args)
                self.assertEqual(result.returncode, 0, (result.stdout[:500], result.stderr))
                self.assertFalse(markers.exists(), markers.read_text() if markers.exists() else '')
        self.assertFalse(markers.exists())

    @unittest.skipUnless(sys.platform == 'linux', 'Linux address-space guard is required')
    def test_linux_limits_and_fd_muting_are_active_before_dependency_check(self):
        """Keep the hard Linux address cap, kernel alarm, and native output muting."""
        state_file = self.work / 'guards.txt'
        self.write_page('sheet.pdf')
        setup = f'''import os
import resource
import signal
from pathlib import Path
import pdf_input
soft, hard = resource.getrlimit(resource.RLIMIT_AS)
expected = min((value for value in (soft, hard, 1024 * 1024 * 1024)
                if value != resource.RLIM_INFINITY), default=1024 * 1024 * 1024)
real_check = pdf_input.supports_safe_open
def observe_guards():
    state = (resource.getrlimit(resource.RLIMIT_AS), expected,
             int(signal.getsignal(signal.SIGALRM)), signal.getitimer(signal.ITIMER_REAL))
    Path({str(state_file)!r}).write_text(repr(state), encoding='ascii')
    os.write(1, b'private native stdout')
    os.write(2, b'private native stderr')
    return real_check()
pdf_input.supports_safe_open = observe_guards
'''
        result = self.run_instrumented_cli(setup, '--check')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'environment-ok\n', b''))
        limits, expected, alarm_handler, alarm_timer = ast.literal_eval(state_file.read_text(encoding='ascii'))
        self.assertEqual(limits, (expected, expected))
        self.assertGreater(expected, 0)
        self.assertLessEqual(expected, 1024 * 1024 * 1024)
        self.assertEqual(alarm_handler, int(signal.SIG_DFL))
        self.assertGreater(alarm_timer[0], 0)
        self.assertEqual(alarm_timer[1], 0)
    @unittest.skipUnless(os.name == 'posix', 'RLIMIT_AS API is POSIX-only')
    def test_linux_guard_sets_soft_and_hard_address_limits(self):
        """Exercise the Linux configuration branch against a controlled resource API."""
        script = self.work / 'linux_guard.py'
        script.write_text(f'''import sys
sys.path.insert(0, {str(SCRIPTS_DIR)!r})
import resource
import tl_pdf
state = {{"limits": (resource.RLIM_INFINITY, resource.RLIM_INFINITY), "sets": []}}
def getrlimit(kind):
    assert kind == resource.RLIMIT_AS
    return state["limits"]
def setrlimit(kind, limits):
    assert kind == resource.RLIMIT_AS
    state["sets"].append(limits)
    state["limits"] = limits
resource.getrlimit = getrlimit
resource.setrlimit = setrlimit
tl_pdf.sys.platform = "linux"
assert tl_pdf.local_guard_issue() is None
assert state["limits"] == (tl_pdf.LINUX_MEMORY_BYTES, tl_pdf.LINUX_MEMORY_BYTES)
assert state["sets"] == [(tl_pdf.LINUX_MEMORY_BYTES, tl_pdf.LINUX_MEMORY_BYTES)]
print("linux-guard-ok")
''', encoding='utf-8')
        result = subprocess.run([sys.executable, '-I', '-B', str(script)], cwd=self.work,
                                env={**os.environ, 'PATH': ''}, capture_output=True, timeout=5, check=False)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'linux-guard-ok\n', b''))

    @unittest.skipUnless(os.name == 'posix', 'POSIX hard timeout is required')
    def test_non_linux_posix_guard_does_not_install_a_memory_cap(self):
        """The POSIX timeout path does not call RLIMIT_AS on non-Linux platforms."""
        script = self.work / 'posix_guard.py'
        script.write_text(f'''import sys
sys.path.insert(0, {str(SCRIPTS_DIR)!r})
import resource
import tl_pdf
def forbidden_limit(*_args):
    raise AssertionError("unexpected address-space cap")
resource.getrlimit = forbidden_limit
tl_pdf.sys.platform = "darwin"
assert tl_pdf.local_guard_issue() is None
print("posix-guard-ok")
''', encoding='utf-8')
        result = subprocess.run([sys.executable, '-I', '-B', str(script)], cwd=self.work,
                                env={**os.environ, 'PATH': ''}, capture_output=True, timeout=5, check=False)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'posix-guard-ok\n', b''))

    def test_embedded_main_refuses_before_mutating_process_state(self):
        """An imported CLI call refuses even when asked to act as standalone."""
        marker = self.work / 'embedded-mutation.txt'
        script = self.work / 'embedded.py'
        script.write_text(f'''import sys
sys.path.insert(0, {str(SCRIPTS_DIR)!r})
import os
import resource
import signal
import subprocess
import tl_pdf
marker = {str(marker)!r}
def forbidden(*_args, **_kwargs):
    open(marker, "w", encoding="ascii").write("mutated")
    raise AssertionError("embedded mutation")
resource.setrlimit = forbidden
signal.setitimer = forbidden
os.dup2 = forbidden
subprocess.Popen = forbidden
raise SystemExit(tl_pdf.main(["--check"], standalone=True))
''', encoding='utf-8')
        result = subprocess.run([sys.executable, '-I', '-B', str(script)], cwd=self.work,
                                env={**os.environ, 'PATH': ''}, capture_output=True, timeout=5, check=False)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b'', b'pdf_worker_limits_unavailable\nlocal_cli_unsupported\n'))
        self.assertFalse(marker.exists())

    def test_sanitized_stderr_and_native_fd_output_are_preserved(self):
        """Discard native output and expose only a fixed parser diagnostic."""
        script = self.work / 'sanitized.py'
        script.write_text(f'''import sys
sys.path.insert(0, {str(SCRIPTS_DIR)!r})
import os
import tl_pdf
args = tl_pdf.options(["private.pdf"])
def noisy_failure(_args):
    os.write(1, b"private parser stdout")
    os.write(2, b"private parser stderr")
    return b"secret traceback with private.pdf", 2
tl_pdf.execute_request = noisy_failure
raise SystemExit(tl_pdf.run_protected_cli(args))
''', encoding='utf-8')
        result = subprocess.run([sys.executable, '-I', '-B', str(script)], cwd=self.work,
                                env={**os.environ, 'PATH': ''}, capture_output=True, timeout=5, check=False)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (2, b'', b'pdf_worker_failed\n'))

    @unittest.skipUnless(os.name == 'posix', 'kernel alarm protection is POSIX-only')
    def test_kernel_alarm_terminates_stuck_cli_without_final_output(self):
        """A hard alarm can kill stuck work before a disposable CLI emits a checkpoint."""
        script = self.work / 'hang.py'
        script.write_text(f'''import sys
sys.path.insert(0, {str(SCRIPTS_DIR)!r})
import tl_pdf
import time
tl_pdf.TIMEOUT_SECONDS = 1
assert tl_pdf.local_guard_issue() is None
time.sleep(30)
print("must not be emitted")
''', encoding='utf-8')
        started = time.monotonic()
        result = subprocess.run([sys.executable, '-I', '-B', str(script)], cwd=self.work,
                                env={**os.environ, 'PATH': ''}, capture_output=True, timeout=8, check=False)
        self.assertEqual(result.returncode, -signal.SIGALRM)
        self.assertEqual((result.stdout, result.stderr), (b'', b''))
        self.assertLess(time.monotonic() - started, 6)


if __name__ == '__main__':
    unittest.main()
