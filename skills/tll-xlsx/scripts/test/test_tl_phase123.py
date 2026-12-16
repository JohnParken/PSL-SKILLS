#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Tests for tll-xlsx Phase 1-3: streaming >200k-cell read, batch-summary, extra objects, rows syntax, and formula expansion."""
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from formula_engine import FormulaError, evaluate
from task_directory import TaskDirectory

SCRIPTS = Path(__file__).resolve().parents[1]


def _run_cli(cwd, script, *args):
    return subprocess.run(
        [sys.executable, '-I', '-B', str(SCRIPTS / script), *args],
        cwd=cwd,
        env=dict(os.environ, ROUTER_CONFIG_VARIABLES=json.dumps({'commonParam': [{'name': 'questionId', 'value': 'test'}]})),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


class TlXlsxPhase123Tests(unittest.TestCase):
    def test_streaming_cell_items_advance_within_a_wide_physical_row(self):
        import openpyxl
        from tl_content_page import expand_row_cells

        with TaskDirectory() as tmp:
            path = Path(tmp) / 'wide-stream.xlsx'
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = 'Wide'
            expected = {}
            for col in range(1, 65):
                value = '中' * 450
                ws.cell(1, col, value)
                letters, n = '', col
                while n:
                    n, digit = divmod(n - 1, 26)
                    letters = chr(65 + digit) + letters
                expected[letters + '1'] = value
            wb.save(path)
            wb.close()

            arguments = ['read', path.name, '--streaming', '--cell-items', '--page-size', '100']
            found = {}
            previous_cell = 0
            page_count = 0
            while True:
                child = _run_cli(tmp, 'stdlib_xlsx.py', *arguments)
                self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
                self.assertLessEqual(len(child.stdout.encode('utf-8')), 32768)
                page = json.loads(child.stdout)
                page_count += 1
                self.assertTrue(page['items'])
                for item in page['items']:
                    self.assertEqual(item['kind'], 'cell')
                    self.assertNotIn(item['cell'], found)
                    found[item['cell']] = item['data']['value']
                if not page['has_more']:
                    self.assertIsNone(page['next_arguments'])
                    break
                token = json.loads(__import__('base64').urlsafe_b64decode(page['next_arguments'][-1]))
                self.assertEqual(token['next_row'], 1)
                self.assertGreater(token['next_cell'], previous_cell)
                previous_cell = token['next_cell']
                arguments = ['read', path.name, *page['next_arguments']]
            self.assertGreater(page_count, 1)
            self.assertEqual(found, expected)

            arguments = ['read', path.name, '--streaming', '--page-size', '100']
            found_rows = {}
            previous_cell = 0
            page_count = 0
            while True:
                child = _run_cli(tmp, 'stdlib_xlsx.py', *arguments)
                self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
                self.assertLessEqual(len(child.stdout.encode('utf-8')), 32768)
                page = json.loads(child.stdout)
                page_count += 1
                for item in page['items']:
                    if item['kind'] == 'row':
                        for ref, cell in expand_row_cells(item).items():
                            self.assertNotIn(ref, found_rows)
                            found_rows[ref] = cell['value']
                if not page['has_more']:
                    self.assertIsNone(page['next_arguments'])
                    break
                token = json.loads(__import__('base64').urlsafe_b64decode(page['next_arguments'][-1]))
                self.assertEqual(token['next_row'], 1)
                self.assertGreater(token['next_cell'], previous_cell)
                previous_cell = token['next_cell']
                arguments = ['read', path.name, *page['next_arguments']]
            self.assertGreater(page_count, 1)
            self.assertEqual(found_rows, expected)

    def test_streaming_row_fragments_resume_first_and_middle_giant_cells(self):
        import openpyxl
        from tl_content_page import expand_row_cells

        giant = '中' * 30000
        with TaskDirectory() as tmp:
            path = Path(tmp) / 'giant-stream.xlsx'
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = 'Data'
            ws.append([giant, 'after first giant'])
            ws.append(['before middle giant', giant, 'after middle giant'])
            wb.save(path)
            wb.close()

            arguments = ['read', path.name, '--streaming', '--page-size', '10']
            found = {}
            fragments = {}
            pages = 0
            while True:
                child = _run_cli(tmp, 'stdlib_xlsx.py', *arguments)
                self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
                self.assertLessEqual(len(child.stdout.encode('utf-8')), 32768)
                page = json.loads(child.stdout)
                self.assertTrue(page['items'])
                pages += 1
                for item in page['items']:
                    if item['kind'] == 'row':
                        found.update({ref: cell['value'] for ref, cell in expand_row_cells(item).items()})
                    elif item['kind'] == 'record_fragment':
                        fragments.setdefault(item['record_id'], []).append(item)
                if not page['has_more']:
                    self.assertIsNone(page['next_arguments'])
                    break
                arguments = ['read', path.name, *page['next_arguments']]

            self.assertGreater(pages, 1)
            for pieces in fragments.values():
                pieces.sort(key=lambda item: item['offset'])
                self.assertEqual(pieces[0]['offset'], 0)
                self.assertEqual([item['offset'] for item in pieces],
                                 [sum(len(part['text']) for part in pieces[:index]) for index in range(len(pieces))])
                text = ''.join(item['text'] for item in pieces)
                self.assertEqual(len(text), pieces[0]['total_chars'])
                found.update({ref: cell['value'] for ref, cell in expand_row_cells(json.loads(text)).items()})
            self.assertEqual(found, {
                'A1': giant, 'B1': 'after first giant',
                'A2': 'before middle giant', 'B2': giant, 'C2': 'after middle giant',
            })

    def test_streaming_empty_sheet_compacts_large_utf8_sheet_inventory(self):
        import openpyxl

        with TaskDirectory() as tmp:
            path = Path(tmp) / 'inventory.xlsx'
            wb = openpyxl.Workbook()
            wb.active.title = '首页'
            for index in range(280):
                suffix = ('机构年度报表分支统计明细年终审计' * 2)[:27]
                wb.create_sheet(f'{index:03d}_' + suffix)
            wb.save(path)
            wb.close()

            child = _run_cli(tmp, 'stdlib_xlsx.py', 'read', path.name, '--streaming')
            self.assertEqual(child.returncode, 3, child.stdout + child.stderr)
            self.assertLessEqual(len(child.stdout.encode('utf-8')), 32768)
            page = json.loads(child.stdout)
            self.assertEqual(page['items'], [])
            self.assertEqual(len(page['sheets']), 1)
            self.assertEqual(page['sheets'][0]['name'], '首页')
            self.assertEqual(page['sheet_count'], 281)
            self.assertIn('other_sheet_metadata_omitted', page['sheet_coverage'])
            self.assertFalse(page['has_more'])
            self.assertIsNone(page['next_arguments'])

    def test_streaming_summary_preview_and_paged_read_over_200k_cells(self):
        import openpyxl
        with TaskDirectory() as tmp:
            big_path = Path(tmp) / 'big.xlsx'
            wb = openpyxl.Workbook(write_only=True)
            ws = wb.create_sheet('BigData')
            ws.append(['id', 'v1', 'v2', 'v3', 'v4'])
            for idx in range(1, 41001):
                ws.append([f'00{idx}', idx, idx * 2, idx * 3, idx * 4])
            ws2 = wb.create_sheet('Second')
            ws2.append(['note', 'hello'])
            wb.save(big_path)
            wb.close()

            # Total cells = 41,001 * 5 = 205,005 (> 200,000 MAX_CELLS) -> automatic streaming fallback
            summary = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'big.xlsx', '--summary')
            self.assertEqual(summary.returncode, 0, summary.stdout + summary.stderr)
            sdata = json.loads(summary.stdout)
            self.assertEqual(sdata['parse_mode'], 'streaming_readonly')
            self.assertEqual([s['name'] for s in sdata['sheets']], ['BigData', 'Second'])
            if sdata['sheets'][0]['max_row'] is not None:
                self.assertGreater(sdata['sheets'][0]['max_row'], 40000)

            preview = _run_cli(tmp, 'xlsx_cli.py', 'run', 'preview', 'big.xlsx', '--sheet', 'BigData', '--max-rows', '4')
            self.assertEqual(preview.returncode, 0, preview.stdout + preview.stderr)
            pdata = json.loads(preview.stdout)
            self.assertEqual(pdata['parse_mode'], 'streaming_readonly')
            self.assertEqual(len(pdata['rows']), 4)
            self.assertEqual(pdata['rows'][1]['cells']['A'], '001')

            p1 = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'big.xlsx', '--sheet', 'BigData', '--range', 'A1:E6', '--page-size', '3')
            self.assertEqual(p1.returncode, 0, p1.stdout + p1.stderr)
            d1 = json.loads(p1.stdout)
            self.assertEqual(d1['parse_mode'], 'streaming_sheet_slice')
            self.assertTrue(d1['has_more'])
            self.assertNotIn('next_cursor', d1)
            self.assertNotIn('continuation_entrypoint', d1)
            self.assertEqual(d1['next_arguments'].count('--cursor'), 1)
            self.assertEqual(len(d1['items']), 3)
            self.assertEqual(d1['items'][1]['cells']['A'], '001')

            self.assertEqual(d1['next_arguments'][0], '--content-page')
            self.assertNotIn('read', d1['next_arguments'])
            self.assertNotIn('big.xlsx', d1['next_arguments'])
            args2 = ['read', 'big.xlsx', *d1['next_arguments']]
            p2 = _run_cli(tmp, 'stdlib_xlsx.py', *args2)
            self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
            d2 = json.loads(p2.stdout)
            self.assertFalse(d2['has_more'])
            self.assertNotIn('next_cursor', d2)
            self.assertNotIn('continuation_entrypoint', d2)
            self.assertIsNone(d2['next_arguments'])
            self.assertEqual(len(d2['items']), 3)
            self.assertEqual(d2['items'][-1]['row'], 6)

            # --all-content on >200k-cell workbook must fail closed rather than silently truncating
            too_big = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'big.xlsx', '--all-content')
            self.assertEqual(too_big.returncode, 1)
            self.assertEqual(json.loads(too_big.stdout)['status'], 'failed')

    def test_batch_summary_ok_partial_and_failed(self):
        from stdlib_xlsx import Workbook
        with TaskDirectory() as tmp:
            Workbook.create({'sheets': [{'name': 'S1', 'rows': [['A', 'B'], ['001', 10]]}]}).save('one.xlsx')
            (Path(tmp) / 'two.csv').write_text('k,v\nx,1\ny,2\n', encoding='utf-8')
            (Path(tmp) / 'bad.wps').write_text('not xlsx', encoding='utf-8')

            ok_res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'batch-summary', 'one.xlsx', 'two.csv')
            self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)
            ok_data = json.loads(ok_res.stdout)
            self.assertEqual(ok_data['schema_version'], 'tl_xlsx_batch_summary_v1')
            self.assertEqual(ok_data['status'], 'ok')
            self.assertEqual(ok_data['succeeded'], 2)

            part_res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'batch-summary', 'one.xlsx', 'bad.wps')
            self.assertEqual(part_res.returncode, 3, part_res.stdout + part_res.stderr)
            part_data = json.loads(part_res.stdout)
            self.assertEqual(part_data['status'], 'partial')
            self.assertEqual(part_data['succeeded'], 1)
            self.assertEqual(part_data['failed'], 1)

            fail_res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'batch-summary', 'bad.wps')
            self.assertEqual(fail_res.returncode, 1)
            self.assertEqual(json.loads(fail_res.stdout)['status'], 'failed')

    def test_conditional_formats_data_validations_and_images_extracted(self):
        import openpyxl
        from openpyxl.formatting.rule import CellIsRule
        from openpyxl.worksheet.datavalidation import DataValidation
        with TaskDirectory() as tmp:
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = 'Meta'
            ws['A1'] = 'Score'
            ws['A2'] = 85
            ws.conditional_formatting.add('A2:A10', CellIsRule(operator='greaterThan', formula=['80']))
            dv = DataValidation(type='list', formula1='"Yes,No"', allow_blank=False)
            ws.add_data_validation(dv)
            dv.add('B2:B10')
            buf = io.BytesIO()
            wb.save(buf)
            wb.close()

            # Inject minimal drawing <pic> anchor to test image metadata extraction without binary image dependency
            drawing_xml = (
                b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                b'<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing">'
                b'<xdr:oneCellAnchor>'
                b'<xdr:from><xdr:col>2</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>1</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>'
                b'<xdr:ext cx="100000" cy="100000"/>'
                b'<xdr:pic><xdr:nvPicPr><xdr:cNvPr id="3" name="Logo" descr="Company Seal"/><xdr:cNvPicPr/></xdr:nvPicPr><xdr:blipFill/><xdr:spPr/></xdr:pic>'
                b'<xdr:clientData/>'
                b'</xdr:oneCellAnchor></xdr:wsDr>'
            )
            ws_rels = (
                b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                b'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing" Target="../drawings/drawing1.xml"/>'
                b'</Relationships>'
            )
            out = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(buf.getvalue()), 'r') as zin, zipfile.ZipFile(out, 'w') as zout:
                for info in zin.infolist():
                    raw = zin.read(info.filename)
                    if info.filename == 'xl/worksheets/sheet1.xml':
                        raw = raw.replace(
                            b'<worksheet ',
                            b'<worksheet xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" ',
                        ).replace(b'</worksheet>', b'<drawing r:id="rId1"/></worksheet>')
                    zout.writestr(info, raw)
                zout.writestr('xl/worksheets/_rels/sheet1.xml.rels', ws_rels)
                zout.writestr('xl/drawings/drawing1.xml', drawing_xml)
            (Path(tmp) / 'meta.xlsx').write_bytes(out.getvalue())

            res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'meta.xlsx')
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data['sheets'][0]['conditional_formats'], 1)
            self.assertEqual(data['sheets'][0]['data_validations'], 1)
            self.assertEqual(data['sheets'][0]['images'], 1)
            kinds = {item['kind'] for item in data['items']}
            self.assertTrue({'conditional_format', 'data_validation', 'image'} <= kinds)
            img = next(i['data'] for i in data['items'] if i['kind'] == 'image')
            self.assertEqual(img['name'], 'Logo')
            self.assertEqual(img['description'], 'Company Seal')
            self.assertEqual(img['anchor_cell'], 'C2')

    def test_rows_bulk_syntax_create_and_edit(self):
        with TaskDirectory() as tmp:
            spec = {
                'sheets': [{
                    'name': 'Sheet1',
                    'start_cell': 'B2',
                    'rows': [
                        ['Code', 'Qty', 'Double'],
                        ['001', 15, {'formula': 'C3*2', 'number_format': '#,##0'}],
                    ],
                }],
            }
            (Path(tmp) / 'spec.json').write_text(json.dumps(spec), encoding='utf-8')
            res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'create', 'spec.json', 'rows.xlsx', '--ai-notice')
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            created = json.loads(res.stdout)
            self.assertEqual(created['status'], 'calculated_subset')

            rd = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'rows.xlsx')
            self.assertEqual(rd.returncode, 0)
            rows = {i['row']: i['cells'] for i in json.loads(rd.stdout)['items'] if i['kind'] == 'row'}
            self.assertEqual(rows[3]['B'], '001')
            self.assertEqual(rows[3]['D']['v'], '30')
            self.assertEqual(rows[3]['D']['fmt'], '#,##0')

    def test_expanded_formula_engine_functions(self):
        cells = {
            'A1': 'Code', 'B1': 'Amount',
            'A2': '001', 'B2': Decimal('-12.7'),
            'A3': '002', 'B3': Decimal('25'),
            'A4': '003', 'B4': Decimal('0'),
        }
        resolve = lambda s, ref: cells.get(ref)
        self.assertEqual(evaluate('ABS(B2)', 'S1', resolve), Decimal('12.7'))
        self.assertEqual(evaluate('INT(B2)', 'S1', resolve), Decimal('-13'))
        self.assertIs(evaluate('AND(B3>0, NOT(B4>0))', 'S1', resolve), True)
        self.assertIs(evaluate('OR(B3<0, B4=0)', 'S1', resolve), True)
        self.assertEqual(evaluate('COUNTA(A2:B4)', 'S1', resolve), Decimal('6'))
        self.assertEqual(evaluate('IFERROR(1/B4, 999)', 'S1', resolve), Decimal('999'))
        self.assertEqual(evaluate('MATCH("002", A2:A4, 0)', 'S1', resolve), Decimal('2'))
        self.assertEqual(evaluate('INDEX(A2:B4, MATCH("002", A2:A4, 0), 2)', 'S1', resolve), Decimal('25'))
        self.assertEqual(evaluate('VLOOKUP("003", A2:B4, 2, FALSE)', 'S1', resolve), Decimal('0'))
        with self.assertRaisesRegex(FormulaError, 'FALSE/0 range_lookup'):
            evaluate('VLOOKUP("002", A2:B4, 2)', 'S1', resolve)
        with self.assertRaisesRegex(FormulaError, 'match_type=0'):
            evaluate('MATCH("002", A2:A4, 1)', 'S1', resolve)


if __name__ == '__main__':
    unittest.main()
