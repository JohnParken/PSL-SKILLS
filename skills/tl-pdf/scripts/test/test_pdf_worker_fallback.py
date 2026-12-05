"""CLI regressions for automatic, bounded PDF worker fallback."""

import ast
from contextlib import ExitStack
import errno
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
from test_pdf_locator import _pdf_fixture as outline_pdf
from test_tl_pdf_cli import pdf_fixture, stream_text


class PDFWorkerFallbackTests(unittest.TestCase):
    """Exercise fallback behavior through isolated CLI processes."""

    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        work_dir = resources.enter_context(tempfile.TemporaryDirectory(prefix='tl-pdf-fallback-'))
        self.work = Path(work_dir)

    def run_cli(self, *args, timeout=20):
        """Run the production CLI with normal worker creation."""
        return subprocess.run([sys.executable, '-I', '-B', str(ENTRY), *args], cwd=self.work,
                              env={**os.environ, 'PATH': ''}, capture_output=True,
                              timeout=timeout, check=False)

    def run_instrumented(self, setup, *args, standalone=True, direct_entry=False, flags=('-I', '-B'), timeout=20):
        """Patch Popen inside a fresh Python process, then run the requested entry path."""
        runner = self.work / 'instrumented.py'
        source = (f'import sys\nsys.path.insert(0, {str(SCRIPTS_DIR)!r})\n'
                  f'import tl_pdf\n{setup}\n')
        if direct_entry:
            source += (f'import runpy\nsys.argv = [{str(ENTRY)!r}, *{list(args)!r}]\n'
                       f'runpy.run_path({str(ENTRY)!r}, run_name="__main__")\n')
        else:
            source += (f'raise SystemExit(tl_pdf.main({list(args)!r}, standalone={standalone!r}))\n')
        runner.write_text(source, encoding='utf-8')
        return subprocess.run([sys.executable, *flags, str(runner)], cwd=self.work,
                              env={**os.environ, 'PATH': ''}, capture_output=True,
                              timeout=timeout, check=False)

    @staticmethod
    def denied_spawn(error_number):
        """Return setup code that makes worker creation fail with one chosen errno."""
        return (f'def deny_worker(*args, **kwargs):\n'
                f'    raise OSError({error_number}, "private spawn detail")\n'
                f'tl_pdf.subprocess.Popen = deny_worker')

    def write_table_pdf(self):
        """Create a text page with an aligned financial table."""
        content = stream_text(b'Quarterly revenue', 720)
        content += stream_text(b'Item', 280) + stream_text(b'Balance', 280, x=240)
        for row, name, number in ((0, b'Fees', b'1,234'), (1, b'Refunds', b'-45'), (2, b'Net', b'1,189')):
            y = 266 - row * 16
            content += stream_text(name, y) + stream_text(number, y, x=240)
        (self.work / 'table.pdf').write_bytes(pdf_fixture([content]))

    def test_capabilities_advertise_bounded_fallback(self):
        """The public capability response declares the fallback contract."""
        result = self.run_cli('--capabilities')
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        self.assertIn('bounded_cli_fallback', json.loads(result.stdout)['features'])

    @unittest.skipUnless(sys.platform == 'linux', 'native fallback is Linux-only')
    def test_standalone_fallback_matches_text_table_and_summary_output(self):
        """Standalone fallback preserves normal read, table, and summary results."""
        self.write_table_pdf()
        (self.work / 'outline.pdf').write_bytes(outline_pdf(outlines=({'title': 'Fallback heading', 'page': 0},)))
        probe_marker = self.work / 'platform-probe-attempted'
        guard = f'''
import os
from pathlib import Path
def reject_probe():
    Path({str(probe_marker)!r}).touch()
    raise AssertionError('os.uname probe attempted')
os.uname = reject_probe
class RejectPdfiumWrapper:
    def find_spec(self, fullname, path=None, target=None):
        if fullname.partition('.')[0] in ('pypdfium2', 'pypdfium2_raw'):
            Path({str(probe_marker)!r}).touch()
            raise AssertionError('PDFium wrapper import attempted')
sys.meta_path.insert(0, RejectPdfiumWrapper())
'''
        denied = self.denied_spawn(errno.EPERM) + guard

        normal = self.run_cli('table.pdf')
        fallback = self.run_instrumented(denied, 'table.pdf')
        self.assertEqual((normal.returncode, normal.stderr), (0, b''))
        self.assertEqual((fallback.returncode, fallback.stderr), (normal.returncode, normal.stderr))
        self.assertEqual(fallback.stdout, normal.stdout)
        item, = json.loads(fallback.stdout)['items']
        self.assertIn('Quarterly revenue', item['content'])
        table, = [block for block in item['content'] if isinstance(block, dict)]
        self.assertEqual(table['rows'], [['Item', 'Balance'], ['Fees', '1,234'],
                                         ['Refunds', '-45'], ['Net', '1,189']])

        summary = self.run_instrumented(self.denied_spawn(errno.EACCES) + guard, '--summary', 'table.pdf')
        self.assertEqual((summary.returncode, summary.stderr), (0, b''))
        self.assertEqual(json.loads(summary.stdout), json.loads(self.run_cli('--summary', 'table.pdf').stdout))

        operations = (
            (('--check',), b'environment-ok\n'),
            (('--details', 'table.pdf'), None),
            (('--find', 'Quarterly', 'table.pdf'), None),
            (('--outline', 'outline.pdf'), None),
        )
        for args, expected_stdout in operations:
            with self.subTest(args=args):
                result = self.run_instrumented(denied, *args)
                self.assertEqual((result.returncode, result.stderr), (0, b''))
                if expected_stdout is not None:
                    self.assertEqual(result.stdout, expected_stdout)
                else:
                    self.assertTrue(json.loads(result.stdout)['items'])
        self.assertFalse(probe_marker.exists())

    @unittest.skipUnless(sys.platform == 'linux', 'native fallback is Linux-only')
    def test_fallback_output_budget_and_cursor_match_regular_worker(self):
        """Bounded fallback output and continuation cursors match the isolated worker."""
        lines = [stream_text(f'Line {index:02d} '.encode() + b'X' * 56, 757 - 10 * index)
                 for index in range(70)]
        (self.work / 'long.pdf').write_bytes(pdf_fixture(lines))
        base = ('--max-output-bytes', '4096', 'long.pdf')
        token = None
        seen = set()
        while True:
            args = (*base, *(('--cursor', token) if token else ()))
            regular = self.run_cli(*args)
            fallback = self.run_instrumented(self.denied_spawn(errno.EPERM), *args)
            self.assertEqual((regular.returncode, regular.stderr), (0, b''))
            self.assertEqual((fallback.returncode, fallback.stderr), (regular.returncode, regular.stderr))
            self.assertLessEqual(len(fallback.stdout), 4096)
            self.assertEqual(fallback.stdout, regular.stdout)
            data = json.loads(fallback.stdout)
            next_token = data['next_cursor']
            if next_token is None:
                break
            self.assertNotIn(next_token, seen)
            seen.add(next_token)
            token = next_token
        self.assertTrue(seen)

    @unittest.skipUnless(sys.platform == 'linux', 'native fallback is Linux-only')
    def test_fallback_caps_address_space_and_mutes_native_file_descriptors(self):
        """Fallback applies both RLIMIT_AS bounds before parsing and hides native fd output."""
        limits_file = self.work / 'limits.txt'
        setup = self.denied_spawn(errno.EPERM) + f'''
import os
import resource
soft_before, hard_before = resource.getrlimit(resource.RLIMIT_AS)
expected_cap = 768 * 1024 * 1024
if soft_before != resource.RLIM_INFINITY:
    expected_cap = min(expected_cap, soft_before)
if hard_before != resource.RLIM_INFINITY:
    expected_cap = min(expected_cap, hard_before)
resource.setrlimit(resource.RLIMIT_AS, (expected_cap, hard_before))
original_payload = tl_pdf.worker_payload
def observe_limits(args, checkpoint):
    limits_file = {str(limits_file)!r}
    limits = resource.getrlimit(resource.RLIMIT_AS)
    open(limits_file, 'w', encoding='ascii').write(repr((limits, expected_cap)))
    os.write(1, b'private-native-stdout')
    os.write(2, b'private-native-stderr')
    return original_payload(args, checkpoint)
tl_pdf.worker_payload = observe_limits
'''
        result = self.run_instrumented(setup, '--check')
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'environment-ok\n', b''))
        limits, expected_cap = ast.literal_eval(limits_file.read_text(encoding='ascii'))
        self.assertEqual(limits, (expected_cap, expected_cap))
        self.assertGreater(expected_cap, 0)
        self.assertLessEqual(expected_cap, 1024 * 1024 * 1024)

    @unittest.skipUnless(sys.platform == 'linux', 'native fallback is Linux-only')
    def test_direct_main_entrypoint_enables_linux_fallback(self):
        """A direct standalone base check completes without creating a worker."""
        setup = '''
def reject_worker(*args, **kwargs):
    raise AssertionError('plain --check attempted to create a worker')
tl_pdf.subprocess.Popen = reject_worker
'''
        result = self.run_instrumented(setup, '--check', direct_entry=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'environment-ok\n', b''))

    @unittest.skipUnless(sys.platform == 'linux', 'native local checks are Linux-only')
    def test_direct_check_reports_missing_base_dependency_without_spawning(self):
        """A missing base package is reported unchanged without creating a worker."""
        setup = '''
import importlib.metadata
real_version = importlib.metadata.version
def missing_pdfminer(package):
    if package == 'pdfminer.six':
        raise importlib.metadata.PackageNotFoundError(package)
    return real_version(package)
importlib.metadata.version = missing_pdfminer
def reject_worker(*args, **kwargs):
    raise AssertionError('plain --check attempted to create a worker')
tl_pdf.subprocess.Popen = reject_worker
'''
        result = self.run_instrumented(setup, '--check', direct_entry=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b'', b'pdfminer_missing\n'))

    @unittest.skipUnless(sys.platform == 'linux', 'native local checks are Linux-only')
    def test_failed_local_guard_uses_isolated_worker(self):
        """A failed local guard falls back to a working isolated base check."""
        worker_marker = self.work / 'isolated-worker-started'
        setup = f'''
tl_pdf.arm_local_worker_limits = lambda: False
real_popen = tl_pdf.subprocess.Popen
def observe_worker(*args, **kwargs):
    from pathlib import Path
    Path({str(worker_marker)!r}).touch()
    return real_popen(*args, **kwargs)
tl_pdf.subprocess.Popen = observe_worker
'''
        result = self.run_instrumented(setup, '--check')
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (0, b'environment-ok\n', b''))
        self.assertTrue(worker_marker.exists())

    @unittest.skipUnless(sys.platform == 'linux', 'native fallback is Linux-only')
    def test_fallback_requires_isolated_no_bytecode_interpreter(self):
        """A standalone call outside -I -B fails closed on worker creation denial."""
        result = self.run_instrumented(self.denied_spawn(errno.EPERM), '--check', flags=('-B',))
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b'', b'pdf_worker_unavailable\n'))

    def test_embedded_default_and_unknown_spawn_errors_fail_closed(self):
        """Embedded calls and non-permission spawn errors never enter fallback."""
        self.write_table_pdf()
        marker = self.work / 'fallback-called'
        observe_fallback = f"tl_pdf.fallback_worker = lambda args: open({str(marker)!r}, 'w').write('called')"
        cases = (
            (self.denied_spawn(errno.EPERM) + '\n' + observe_fallback, ('--check',), False),
            (self.denied_spawn(errno.ENOENT) + '\n' + observe_fallback, ('table.pdf',), True),
            (self.denied_spawn(errno.EIO) + '\n' + observe_fallback, ('table.pdf',), True),
        )
        for setup, args, standalone in cases:
            with self.subTest(error=setup.split('raise OSError(', 1)[1].split(',', 1)[0], standalone=standalone):
                marker.unlink(missing_ok=True)
                result = self.run_instrumented(setup, *args, standalone=standalone)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, b'', b'pdf_worker_unavailable\n'))
                self.assertFalse(marker.exists())

    @unittest.skipIf(sys.platform == 'linux', 'Linux standalone permits exact EACCES fallback')
    def test_nonlinux_standalone_permission_denial_fails_closed(self):
        """A non-Linux standalone CLI does not fall back for EACCES."""
        marker = self.work / 'fallback-called'
        setup = self.denied_spawn(errno.EACCES) + f"\ntl_pdf.fallback_worker = lambda args: open({str(marker)!r}, 'w').write('called')"
        result = self.run_instrumented(setup, '--check')
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b'', b'pdf_worker_unavailable\n'))
        self.assertFalse(marker.exists())

    def test_render_ocr_and_their_checks_refuse_fallback(self):
        """Render, OCR, and specialized preflights fail closed on spawn denial."""
        marker = self.work / 'fallback-called'
        setup = self.denied_spawn(errno.EPERM) + f"\ntl_pdf.fallback_worker = lambda args: open({str(marker)!r}, 'w').write('called')"
        cases = (
            ('--render', '--pages', '1', 'missing.pdf'),
            ('--ocr', 'eng', '--pages', '1', 'missing.pdf'),
            ('--check-render',),
            ('--check-ocr', 'eng'),
        )
        for args in cases:
            with self.subTest(args=args):
                marker.unlink(missing_ok=True)
                result = self.run_instrumented(setup, *args)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, b'', b'pdf_worker_unavailable\n'))
                self.assertFalse(marker.exists())

    @unittest.skipUnless(sys.platform == 'linux', 'SIGALRM fallback protections are Linux-only')
    def test_unavailable_alarm_protections_refuse_before_parsing(self):
        """A preexisting handler, timer, or blocked SIGALRM prevents fallback parsing."""
        marker = self.work / 'parser-called'
        cases = (
            'signal.signal(signal.SIGALRM, lambda *_args: None)',
            'signal.setitimer(signal.ITIMER_REAL, 60)',
            'signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})',
        )
        for alarm_setup in cases:
            with self.subTest(alarm_setup=alarm_setup):
                marker.unlink(missing_ok=True)
                setup = self.denied_spawn(errno.EPERM) + f'''
import signal
{alarm_setup}
tl_pdf.worker_payload = lambda *args: open({str(marker)!r}, 'w').write('parsed')
'''
                result = self.run_instrumented(setup, '--check')
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, b'', b'pdf_worker_limits_unavailable\n'))
                self.assertFalse(marker.exists())

    def test_communication_failure_after_spawn_never_falls_back(self):
        """A child that exists but fails during communicate does not trigger fallback."""
        self.write_table_pdf()
        marker = self.work / 'fallback-called'
        setup = f'''
class ExistingChild:
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def communicate(self, timeout=None):
        raise OSError({errno.EACCES}, 'private communicate detail')
tl_pdf.subprocess.Popen = lambda *args, **kwargs: ExistingChild()
tl_pdf.fallback_worker = lambda args: open({str(marker)!r}, 'w').write('called')
'''
        result = self.run_instrumented(setup, 'table.pdf')
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b'', b'pdf_worker_unavailable\n'))
        self.assertFalse(marker.exists())

    @unittest.skipUnless(sys.platform == 'linux', 'SIGALRM timeout is Linux-only')
    def test_kernel_alarm_terminates_hung_fallback_without_json(self):
        """A real ITIMER_REAL signal terminates a hung fallback before any result is emitted."""
        setup = self.denied_spawn(errno.EPERM) + '''
import time
tl_pdf.TIMEOUT_SECONDS = 1
tl_pdf.worker_payload = lambda *args: time.sleep(30)
'''
        started = time.monotonic()
        result = self.run_instrumented(setup, '--check', timeout=8)
        elapsed = time.monotonic() - started
        self.assertEqual(result.returncode, -signal.SIGALRM)
        self.assertEqual(result.stdout, b'')
        self.assertLess(elapsed, 6)

    @unittest.skipUnless(sys.platform == 'linux', 'protected no-worker CLI is Linux-only')
    def test_no_worker_direct_check_arms_limits_mutes_fds_and_never_spawns(self):
        """The explicit standalone check arms its guards and preserves clean output."""
        protections_file = self.work / 'no-worker-protections.txt'
        setup = f'''
import os
import resource
import signal
from pathlib import Path
soft_before, _hard_before = resource.getrlimit(resource.RLIMIT_AS)
expected_cap = tl_pdf.LINUX_MEMORY_BYTES if soft_before == resource.RLIM_INFINITY else min(
    soft_before, tl_pdf.LINUX_MEMORY_BYTES)
original_payload = tl_pdf.worker_payload
def observe_protections(args, checkpoint):
    state = (resource.getrlimit(resource.RLIMIT_AS), expected_cap,
             int(signal.getsignal(signal.SIGALRM)), signal.getitimer(signal.ITIMER_REAL),
             tl_pdf.TIMEOUT_SECONDS)
    Path({str(protections_file)!r}).write_text(repr(state), encoding='ascii')
    os.write(1, b'private-native-stdout')
    os.write(2, b'private-native-stderr')
    return original_payload(args, checkpoint)
tl_pdf.worker_payload = observe_protections
def reject_worker(*args, **kwargs):
    raise AssertionError('explicit --no-worker check attempted to create a worker')
tl_pdf.subprocess.Popen = reject_worker
'''
        result = self.run_instrumented(setup, '--no-worker', '--check')
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (0, b'environment-ok\n', b''))
        limits, expected_cap, alarm_handler, alarm_timer, timeout = ast.literal_eval(
            protections_file.read_text(encoding='ascii'))
        self.assertEqual(limits, (expected_cap, expected_cap))
        self.assertEqual(alarm_handler, int(signal.SIG_DFL))
        self.assertGreater(alarm_timer[0], 0)
        self.assertLessEqual(alarm_timer[0], timeout)
        self.assertEqual(alarm_timer[1], 0)

    @unittest.skipUnless(sys.platform == 'linux', 'protected no-worker CLI is Linux-only')
    def test_no_worker_direct_table_read_matches_regular_cli_without_spawning(self):
        """An explicit local PDF read preserves fixture table rows without Popen."""
        self.write_table_pdf()
        setup = '''
def reject_worker(*args, **kwargs):
    raise AssertionError('explicit --no-worker read attempted to create a worker')
tl_pdf.subprocess.Popen = reject_worker
'''
        regular = self.run_cli('table.pdf')
        no_worker = self.run_instrumented(setup, '--no-worker', 'table.pdf', direct_entry=True)
        self.assertEqual((regular.returncode, regular.stderr), (0, b''))
        self.assertEqual((no_worker.returncode, no_worker.stderr), (regular.returncode, regular.stderr))
        self.assertEqual(no_worker.stdout, regular.stdout)
        item, = json.loads(no_worker.stdout)['items']
        table, = [block for block in item['content'] if isinstance(block, dict)]
        self.assertEqual(table['rows'], [['Item', 'Balance'], ['Fees', '1,234'],
                                         ['Refunds', '-45'], ['Net', '1,189']])

    @unittest.skipUnless(sys.platform == 'linux', 'Linux address-space guard is required')
    def test_no_worker_memory_limit_api_refusal_has_fixed_detail_without_spawning(self):
        """An actual RLIMIT_AS refusal becomes the fixed memory detail and never spawns."""
        setup = '''
import resource
real_getrlimit = resource.getrlimit
def report_unbounded_address_space(which):
    if which == resource.RLIMIT_AS:
        return resource.RLIM_INFINITY, resource.RLIM_INFINITY
    return real_getrlimit(which)
resource.getrlimit = report_unbounded_address_space
def reject_memory_limit(*args, **kwargs):
    raise OSError(1, 'private setrlimit detail')
resource.setrlimit = reject_memory_limit
def reject_worker(*args, **kwargs):
    raise AssertionError('guard refusal attempted to create a worker')
tl_pdf.subprocess.Popen = reject_worker
'''
        result = self.run_instrumented(setup, '--no-worker', '--check', direct_entry=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b'', b'pdf_worker_limits_unavailable\nmemory_limit_unavailable\n'))

    @unittest.skipUnless(sys.platform == 'linux', 'Linux SIGALRM guard is required')
    def test_no_worker_alarm_guard_refusal_has_fixed_detail_without_spawning(self):
        """An existing SIGALRM handler blocks local processing and never spawns."""
        setup = '''
import signal
signal.signal(signal.SIGALRM, lambda *_args: None)
def reject_worker(*args, **kwargs):
    raise AssertionError('guard refusal attempted to create a worker')
tl_pdf.subprocess.Popen = reject_worker
'''
        result = self.run_instrumented(setup, '--no-worker', '--check', direct_entry=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b'', b'pdf_worker_limits_unavailable\nhard_timeout_unavailable\n'))

    @unittest.skipUnless(sys.platform == 'linux', 'Linux fd isolation guard is required')
    def test_no_worker_fd_isolation_refusal_has_fixed_detail_without_spawning(self):
        """An fd isolation API refusal becomes the fixed output detail and never spawns."""
        setup = '''
import os
def reject_fd_isolation(*args, **kwargs):
    raise OSError(1, 'private dup2 detail')
os.dup2 = reject_fd_isolation
def reject_worker(*args, **kwargs):
    raise AssertionError('guard refusal attempted to create a worker')
tl_pdf.subprocess.Popen = reject_worker
'''
        result = self.run_instrumented(setup, '--no-worker', '--check', direct_entry=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b'', b'pdf_worker_limits_unavailable\noutput_isolation_unavailable\n'))

    def test_no_worker_embedded_context_reports_unsupported_without_spawning(self):
        """An embedded no-worker call is rejected with the fixed unsupported detail."""
        setup = '''
def reject_worker(*args, **kwargs):
    raise AssertionError('unsupported no-worker call attempted to create a worker')
tl_pdf.subprocess.Popen = reject_worker
'''
        result = self.run_instrumented(setup, '--no-worker', '--check', standalone=False)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (2, b'', b'pdf_worker_limits_unavailable\nlocal_cli_unsupported\n'))

    def test_no_worker_renderer_operations_are_rejected_before_spawning(self):
        """Render, OCR, and their preflights reject no-worker mode portably."""
        setup = '''
def reject_worker(*args, **kwargs):
    raise AssertionError('renderer conflict attempted to create a worker')
tl_pdf.subprocess.Popen = reject_worker
'''
        cases = (
            ('--no-worker', '--render', '--pages', '1', 'missing.pdf'),
            ('--no-worker', '--ocr', 'eng', '--pages', '1', 'missing.pdf'),
            ('--no-worker', '--check-render'),
            ('--no-worker', '--check-ocr', 'eng'),
        )
        for args in cases:
            with self.subTest(args=args):
                result = self.run_instrumented(setup, *args, standalone=False)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, b'', b'pdf_worker_required\n'))

if __name__ == '__main__':
    unittest.main()
