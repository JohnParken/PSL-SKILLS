# SPDX-License-Identifier: MIT
"""End-to-end regression tests for value coverage, independent of the displayed issue sample."""
from io import BytesIO
import json
from pathlib import Path
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import test_compute_et as compute
from test_wps_biff8 import cell, formula, rec, special, workbook
from test_wps_cfb import synthetic_cfb
from test_wps_ooxml_sheet import T, build_package, package
from et_content import project_content, summarize_source_context
from et_content_page import project
from et_value_integrity import MAX_INTERVALS, ValueGaps, check_selection
from read_et import read_bytes


class RangeIntegrityTests(unittest.TestCase):
    """A query may narrow the source scope only with evidence from the original parser."""

    work: Path
    setUp = compute.TestEtCompute.setUp
    invoke = compute.TestEtCompute.invoke
    write_book = compute.TestEtCompute.write_book

    def read_cli(self, *args):
        """Check the public command output and its original partial exit."""
        run = subprocess.run([sys.executable, '-I', '-B', str(compute.SCRIPTS / 'et_cli.py'),
                              'run', 'source.et', *args], cwd=self.work, capture_output=True, check=False, timeout=20)
        self.assertEqual(run.stderr, b'')
        self.assertEqual(run.returncode, 3, run.stdout[:600])
        return json.loads(run.stdout)

    def test_missing_cache_on_right_keeps_workbook_warning_but_allows_sum(self):
        """Exercise summary, range reads and the saved-value sum on the same file."""
        sheet = compute.sheet_bytes(1).replace(b'<v>0.1</v></c>', b'<v>0.1</v></c><c r="C2"><f>2</f></c>')
        self.write_book(sheet)
        before = (self.work / 'source.et').read_bytes()
        for args in [(), ('--summary',), ('--sheet', 'Data', '--range', 'A1:B2'), ('--sheet', 'Data', '--range', 'C2')]:
            with self.subTest(args=args):
                page = self.read_cli(*args)
                self.assertTrue(page['omissions_affect_cell_values'])
                self.assertEqual(page['value_integrity']['examples'][0]['range'], 'C2')
                self.assertNotIn('value_gap_index', page)
                if '--range' in args:
                    expected = 'unverified' if args[-1] == 'C2' else 'complete'
                    self.assertEqual(page['range_integrity']['status'], expected)
        code, result = self.invoke(count=1)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['by_key']['["001"]']['values']['合计']['raw'], '0.1')
        evidence = result['sources']['f']
        self.assertEqual(evidence['source_status'], 'partial')
        self.assertTrue(evidence['omissions_affect_cell_values'])
        self.assertTrue(evidence['source_partial'])
        self.assertFalse(evidence['partial'])
        self.assertEqual(evidence['range_integrity']['status'], 'complete')
        self.assertEqual((self.work / 'source.et').read_bytes(), before)

    def test_omitted_and_conflicting_cells_inside_and_below_selected_rows(self):
        """Verify row boundaries for absent values, conflicts and uncached formulas."""
        for payload in (b'<v>NaN</v>', b'<v>0.1</v></c><c r="B3"><v>700</v>', b'<f>2</f>'):
            with self.subTest(payload=payload):
                self.write_book(compute.sheet_bytes().replace(b'r="B3"><v>0.1</v>', b'r="B3">' + payload))
                good_code, good = self.invoke(count=1)
                self.assertEqual(good_code, 0, good)
                self.assertEqual(good['by_key']['["001"]']['values']['合计']['raw'], '0.1')
                code, incomplete = self.invoke()
                self.assertEqual(code, 3, incomplete)
                scope = incomplete['sources']['f']['range_integrity']
                self.assertEqual(scope['status'], 'unverified')
                self.assertEqual(scope['affected_cell_examples'], ['B3'])

    def test_unread_sibling_sheet_isolated_and_still_reported(self):
        """Keep an unread sheet visible without invalidating the independent data sheet."""
        self.write_book(compute.sheet_bytes())
        path = self.work / 'source.et'
        with ZipFile(BytesIO(path.read_bytes())) as archive:
            parts = {name: archive.read(name) for name in archive.namelist()}
        parts['xl/workbook.xml'] = parts['xl/workbook.xml'].replace(
            b'</sheets>', b'<sheet name="Broken" sheetId="8" r:id="absent"/></sheets>')
        path.write_bytes(build_package(parts))
        code, result = self.invoke()
        self.assertEqual(code, 0, result)
        self.assertEqual(result['sources']['f']['value_integrity']['affected_sheets'], ['Broken'])
        self.assertEqual(result['by_key']['["001"]']['values']['合计']['raw'], '0.2')
        broken = self.read_cli('--sheet', 'Broken', '--range', 'A1:B3')
        self.assertIn('worksheet_not_read', broken['range_integrity']['reasons'])

    def test_biff_style_fallback_keeps_real_numbers_and_unknown_globals_stay_blocking(self):
        """Distinguish a missing number format from an unknown workbook record."""
        def text(row, col, index):
            return rec(0x00FD, cell(row, col) + struct.pack('<I', index))

        base = text(0, 0, 0) + text(0, 1, 1) + text(1, 0, 2) + rec(0x0203, cell(1, 1, 999) + struct.pack('<d', 42))
        for extra, global_record, expected in [(b'', b'', 0), (text(1, 2, 999), b'', 0),
                                                (formula(1, 2, special(0)), b'', 0),
                                                (text(1, 1, 999), b'', 3), (b'', rec(0x7777, b'x'), 3)]:
            with self.subTest(extra=extra, global_record=global_record):
                data = synthetic_cfb({'Workbook': workbook([base + extra], strings=['编号', '金额', '001'],
                                                           names=['Data'], extra_global=global_record)})
                (self.work / 'source.et').write_bytes(data)
                raw = read_bytes(data)
                self.assertEqual(raw['omissions_affect_cell_values'], bool(extra or global_record))
                stored = raw['sheets'][0]['cells']['B2']
                self.assertEqual(stored['value'], 42)
                self.assertIsNone(stored['custom_format_raw'])
                self.assertNotIn('numeric_interpretation', stored)
                code, result = self.invoke(count=1)
                self.assertEqual(code, expected, result)
                self.assertEqual(result['sources']['f']['source_status'], 'partial')
                if not expected:
                    self.assertEqual(float(result['by_key']['["001"]']['values']['合计']['raw']), 42)
                if global_record:
                    self.assertTrue(result['sources']['f']['value_integrity']['workbook_risk'])

    def test_unreferenced_bad_shared_text_and_truncated_issue_list(self):
        """Verify loss follows shared text references even without a diagnostic sample."""
        shared = f'<sst xmlns="{T}"><si><t>valid</t></si><si><t>lost<t>x</t></t></si></sst>'
        cells = '<c r="A1" t="s"><v>0</v></c>'
        overrides = {'xl/sharedStrings.xml': shared}
        unused = read_bytes(package(cells=cells, overrides=overrides))
        self.assertEqual(unused['status'], 'partial')
        self.assertFalse(unused['omissions_affect_cell_values'])
        with patch('wps_ooxml.MAX_ISSUE_CODES', 1):
            used = read_bytes(package(cells=cells + '<c r="B1" t="s"><v>1</v></c><c r="C1"><f>3</f></c>', overrides=overrides))
        sheet = used['sheets'][0]
        self.assertTrue(used['issues_truncated'])
        self.assertTrue(used['omissions_affect_cell_values'])
        self.assertEqual(check_selection(used, sheet, (1, 1, 1, 1))['status'], 'complete')
        self.assertEqual(check_selection(used, sheet, (1, 2, 1, 3))['affected_cell_examples'], ['B1', 'C1'])

    def test_many_metadata_messages_leave_space_for_cells_and_keep_all_codes(self):
        """Check that large diagnostic samples never displace the stored values."""
        source = read_bytes(package())
        source['issues'] = [{'code': f'optional_{i}', 'message': '格式' * 100,
                             'cell_value_impact': 'none_within_stored_values'} for i in range(100)]
        source['status'] = 'partial'
        source['partial'] = True
        page = project(project_content(source), b'fixture', {})
        self.assertTrue(page['items'])
        for output in (page, summarize_source_context(source)):
            self.assertTrue(output['issue_details_omitted'])
            self.assertEqual(output['status'], 'partial')
            self.assertEqual([item['code'] for item in output['issues']], [item['code'] for item in source['issues']])
            self.assertTrue(all(item['cell_value_impact'] == 'none_within_stored_values' for item in output['issues']))
        self.assertIn('message', source['issues'][0])

    def test_index_budget_and_missing_evidence_never_clear_omissions(self):
        """Fail closed if the location index is unavailable or its interval budget is spent."""
        gaps = ValueGaps()
        for i in range(MAX_INTERVALS + 1):
            gaps.mark('Data', 'missing_formula_cache', 'C' + str(2 * i + 1))
        source = dict(gaps.report(), omissions_affect_cell_values=True)
        sheet = {'name': 'Data'}
        bounds = (1, 1, 3, 2)
        self.assertIn('location_budget_exceeded', check_selection(source, sheet, bounds)['reasons'])
        self.assertEqual(check_selection(source, {'name': 'Other'}, bounds)['status'], 'complete')
        del source['value_gap_index']
        self.assertEqual(check_selection(source, {'name': 'Other'}, bounds)['status'], 'unverified')
