"""Exercise both standalone readers in one interpreter, including lazy imports."""
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
CHECK_READERS = r"""
import importlib.util
from pathlib import Path
import sys

root = Path(sys.argv[1])
readers = {}
preloaded = sys.argv[2] == 'preloaded'
if preloaded:
    sys.path[:0] = [str(root / 'skills' / name / 'scripts') for name in ('wps', 'et')]
    for entry in ('et_cli', 'analyze_et', 'et_parse_page', 'wps_biff8'):
        importlib.import_module(entry)
for skill in sys.argv[3:]:
    scripts = root / 'skills' / skill / 'scripts'
    if not preloaded:
        sys.path.insert(0, str(scripts))
    if skill == 'wps':
        for legacy_name in ('read_wps', 'wps_cfb'):
            assert Path(importlib.util.find_spec(legacy_name).origin).parent == scripts, legacy_name
    reader = importlib.import_module('read_' + skill)
    readers[skill] = reader
    assert Path(reader.__file__).parent == scripts
    for suffix in ('access', 'cfb', 'diagnostics', 'ooxml', 'result', 'read_view'):
        name = 'et_page_view' if (skill, suffix) == ('et', 'read_view') else skill + '_' + suffix
        module = importlib.import_module(name)
        assert Path(module.__file__).parent == scripts, module.__file__
    if skill == 'et' and len(readers) == 1:
        assert 'read_wps' not in sys.modules and 'wps_cfb' not in sys.modules

import et_access, et_cfb, et_page_view, wps_access, wps_cfb, wps_read_view
assert et_access.CompoundFile is et_cfb.CompoundFile
assert wps_access.CompoundFile is wps_cfb.CompoundFile
assert et_access.ParseError is et_page_view.ParseError is readers['et'].ParseError
assert wps_access.ParseError is wps_read_view.ParseError is readers['wps'].ParseError
assert et_access.ParseError is not wps_access.ParseError
assert (et_cfb.MAX_STREAM_BYTES, wps_cfb.MAX_STREAM_BYTES) == (32 * 1024**2, 8 * 1024**2)
assert (et_page_view.PROJECTION_REVISION, wps_read_view.PROJECTION_REVISION) == (3, 2)
assert 'Shared reader' in str(readers['wps'].read_bytes(br'{\rtf1\ansi Shared reader}'))
sys.path.insert(0, str(root / 'skills/et/scripts/test'))
from test_wps_cfb import synthetic_cfb
from test_wps_biff8 import workbook
assert readers['et'].read_bytes(synthetic_cfb({'Workbook': workbook()}))['sheets']
"""


class ReaderIsolationTests(unittest.TestCase):
    """Neither provider may replace the other one's cached Python modules."""

    def test_both_reader_orders_with_wps_priority_on_first_wps_import(self):
        """Exercise reader order while resolving WPS names from WPS first."""
        # ET retains read_wps.py and wps_cfb.py for CLI compatibility. If both
        # directories are present, WPS must lead when those names first resolve.
        for order in (('sequential', 'et', 'wps'), ('sequential', 'wps', 'et'),
                      ('preloaded', 'et', 'wps'), ('preloaded', 'wps', 'et')):
            with self.subTest(order=order):
                result = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', CHECK_READERS, str(ROOT), *order],
                                        capture_output=True, text=True, check=False, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
