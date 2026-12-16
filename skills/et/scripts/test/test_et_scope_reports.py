# SPDX-License-Identifier: MIT
"""Large, interleaved gap indexes and independent business notes in the public read path."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from et_content_page import project
from et_value_integrity import check_selection, ValueGaps
from read_et import read_bytes, transfer_selected_values
from test_et_visible_content import A, D
from test_wps_ooxml_sheet import P, R, package


def notes_book(text):
    """Build a referenced DrawingML text box without chart parts or active content."""
    drawing = (f'<x:wsDr xmlns:x="{D}" xmlns:a="{A}"><x:oneCellAnchor>'
               '<x:from><x:col>1</x:col><x:colOff>0</x:colOff><x:row>2</x:row><x:rowOff>0</x:rowOff></x:from>'
               '<x:ext cx="50000" cy="40000"/><x:sp><x:nvSpPr><x:cNvPr id="5" name="说明"/><x:cNvSpPr txBox="1"/></x:nvSpPr>'
               f'<x:spPr/><x:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{text}</a:t></a:r></a:p></x:txBody></x:sp><x:clientData/></x:oneCellAnchor></x:wsDr>')
    return package(sheet_extra='<drawing r:id="d1"/>', extra_parts={
        'xl/worksheets/_rels/sheet1.xml.rels': f'<Relationships xmlns="{P}"><Relationship Id="d1" Type="{R}/drawing" Target="../drawings/drawing1.xml"/></Relationships>',
        'xl/drawings/drawing1.xml': drawing})


class ScopeTests(unittest.TestCase):
    """Exercise exact row and column scope without using the four-example summary."""

    def test_large_interleaved_columns_and_far_sparse_cell(self):
        gaps = ValueGaps()
        for row in range(2, 30002):
            gaps.mark('明细', 'missing_formula_cache', f'C{row}')
            gaps.mark('明细', 'duplicate_cell_ignored', f'D{row}')
            if row % 2:
                gaps.mark('明细', 'unresolved_shared_string', f'E{row}')
        report = dict(gaps.report(), omissions_affect_cell_values=True)
        self.assertEqual(report['value_integrity']['interval_count'], 15002)
        self.assertFalse(report['value_integrity']['location_limit_reached'])
        self.assertEqual(len(report['value_integrity']['examples']), 4)
        self.assertEqual(report['value_integrity']['missing_formula_caches'], 30000)
        sheet = {'name': '明细'}
        area = (1, 1, 30001, 5)
        self.assertEqual(check_selection(report, sheet, area, {'A', 'B'})['status'], 'complete')
        self.assertEqual(check_selection(report, sheet, (29999, 5, 29999, 5))['affected_cell_examples'], ['E29999'])
        self.assertEqual(check_selection(report, sheet, (30000, 5, 30000, 5))['status'], 'complete')
        self.assertIn('无法定位', gaps.report(True)['recovery_summary']['message'])

    def test_unknown_row_presence_and_selected_header_must_stop_transfer(self):
        labels = '<c r="A1" t="str"><v>编号</v></c><c r="B1" t="str"><v>金额</v></c>'
        request = [{'sheet': 'Data', 'headers': ['编号']}]
        for damage in ('<c r="B1"><f>2</f></c>', '</row><row r="2"><c r="B2"><f>2</f></c>'):
            with self.assertRaises(ValueError):
                transfer_selected_values(package(cells=labels + damage), 'source.et', 1048576, request)

    def test_cli_box_search_and_anchor_filter(self):
        note = '填报口径含 999 万元，编号 ABC'
        with tempfile.TemporaryDirectory() as task:
            src = Path(task) / '测试.et'
            src.write_bytes(notes_book(note))
            for args, count in (([], 1), (['--search', 'abc'], 1), (['--sheet', 'Data', '--range', 'A1:A9'], 0),
                                (['--sheet', 'Data', '--range', 'B3'], 1), (['--search', '不存在'], 0)):
                response = subprocess.run([sys.executable, '-I', '-B', str(Path(__file__).resolve().parents[1] / 'et_cli.py'),
                                           'run', src.name, *args], cwd=task, capture_output=True, check=False, timeout=15)
                self.assertIn(response.returncode, (0, 3), response.stderr)
                page = json.loads(response.stdout)
                boxes = [item for item in page['items'] if item['kind'] == 'text_box']
                self.assertEqual(len(boxes), count, page)
                if boxes:
                    self.assertEqual(boxes[0]['data']['text'], note)
                    self.assertEqual(boxes[0]['data']['anchor_cell'], 'B3')
                    self.assertEqual(page['recovery_summary']['actions']['drawing_text_extracted'], 1)
                if not args:
                    self.assertEqual(page['cell_count'], 1)
                if '--search' in args:
                    self.assertFalse(any(item['kind'] == 'row' for item in page['items']))

    def test_long_text_box_fragments_reassemble_without_cell_changes(self):
        note = '单位为万元。' * 2300
        data = notes_book(note)
        result = read_bytes(data, profile='content')
        sheet = result['sheets'][0]
        self.assertEqual(set(sheet['cells']), {'A1'})
        self.assertEqual(result['value_read_summary']['text_boxes'], 1)
        fragments = []
        cursor = None
        for _ in range(25):
            page = project(result, data, {}, max_bytes=8192, cursor=cursor)
            fragments.extend(item for item in page['items'] if item.get('record_kind') == 'text_box')
            cursor = page['next_cursor']
            if cursor is None:
                break
        self.assertIsNone(cursor)
        self.assertGreater(len(fragments), 1)
        stored = json.loads(''.join(item['text'] for item in fragments))
        self.assertEqual(stored['data']['text'], note)
