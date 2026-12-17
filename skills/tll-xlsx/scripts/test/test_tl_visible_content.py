#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Comprehensive tests for tll-xlsx compact pagination, objects, preview, audit, and write enhancements."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from task_directory import TaskDirectory, read_fixture
from tl_content_page import encode_compact, expand_row_cells

SCRIPTS = Path(__file__).resolve().parents[1]


def _run_cli(cwd, script, *args, isolated_no_site=False):
    flags = ['-I', '-S', '-B'] if isolated_no_site else ['-I', '-B']
    return subprocess.run(
        [sys.executable, *flags, str(SCRIPTS / script), *args],
        cwd=cwd,
        env=dict(os.environ, ROUTER_CONFIG_VARIABLES=json.dumps({'commonParam': [{'name': 'questionId', 'value': 'test'}]})),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def _expand_page_cells(items):
    """Expand both compact `row` records and `cell` records into {(sheet, cell): dict}."""
    cells = {}
    for item in items:
        sheet = item.get('sheet')
        if item['kind'] == 'cell':
            cells[(sheet, item['cell'])] = item['data']
        elif item['kind'] == 'row':
            for ref, cell_data in expand_row_cells(item).items():
                cells[(sheet, ref)] = cell_data
    return cells


def _build_rich_workbook(path, *, include_hidden_chart=False, include_objects=False):
    """Create a rich XLSX with openpyxl: hidden sheet/row/col, merges, comments, hyperlinks, formats, formulas, charts, tables, names, textboxes."""
    import openpyxl
    from openpyxl.chart import BarChart, Reference
    from openpyxl.comments import Comment
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.table import Table

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Summary'
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = 'A1:D4'

    ws['A1'] = 'Code'
    ws['B1'] = 'Amount'
    ws['C1'] = 'Rate'
    ws['D1'] = 'Date'
    ws.merge_cells('E1:F1')
    ws['E1'] = 'Merged Title'

    ws['A2'] = '00123'
    ws['B2'] = 100.5
    ws['B2'].number_format = '#,##0.00'
    ws['C2'] = 0.125
    ws['C2'].number_format = '0.00%'
    ws['D2'] = 45292
    ws['D2'].number_format = 'yyyy-mm-dd'
    ws['A2'].comment = Comment('Primary account code', 'Auditor')
    ws['E1'].hyperlink = 'https://example.invalid/report'

    ws['A3'] = '00456'
    ws['B3'] = '=B2*2'
    ws['C3'] = 0.25
    ws['C3'].number_format = '0.00%'
    ws['D3'] = 60
    ws['D3'].number_format = 'yyyy-mm-dd'

    # Hidden row and hidden column
    ws['A4'] = 'HIDDEN_ROW'
    ws['B4'] = 999
    ws.row_dimensions[4].hidden = True
    ws['G1'] = 'HIDDEN_COL'
    ws.column_dimensions['G'].hidden = True

    if include_objects:
        wb.defined_names.append(DefinedName('TaxRate', attr_text='0.13'))
        wb.defined_names.append(DefinedName('SummaryNote', attr_text='"Audit"', localSheetId=0))
        ws.add_table(Table(displayName='RevTable', ref='A1:D3'))

    chart = BarChart()
    chart.title = 'Quarterly Revenue'
    chart.y_axis.title = 'CNY'
    data = Reference(ws, min_col=2, min_row=1, max_row=3)
    cats = Reference(ws, min_col=1, min_row=2, max_row=3)
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(cats)
    ws.add_chart(chart, 'H2')

    hidden_ws = wb.create_sheet('SecretSheet')
    hidden_ws.sheet_state = 'hidden'
    hidden_ws['A1'] = 'SecretValue'

    dash_ws = wb.create_sheet('--Dash')
    dash_ws['A1'] = 'LeadingDashSheet'

    buf = io.BytesIO()
    wb.save(buf)
    wb.close()

    chart_xml = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        b'<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
        b'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        b'<c:chart>'
        b'<c:title><c:tx><c:rich><a:p><a:r><a:t>Quarterly Revenue</a:t></a:r></a:p></c:rich></c:tx></c:title>'
        b'<c:plotArea><c:barChart>'
        b'<c:ser><c:tx><c:v>Amount</c:v></c:tx>'
        b'<c:cat><c:strRef><c:f>Summary!$A$2:$A$3</c:f>'
        b'<c:strCache><c:ptCount val="2"/><c:pt idx="0"><c:v>00123</c:v></c:pt>'
        b'<c:pt idx="1"><c:v>00456</c:v></c:pt></c:strCache></c:strRef></c:cat>'
        b'<c:val><c:numRef><c:f>Summary!$B$2:$B$3</c:f>'
        b'<c:numCache><c:formatCode>#,##0.00</c:formatCode><c:ptCount val="2"/>'
        b'<c:pt idx="0"><c:v>100.5</c:v></c:pt><c:pt idx="1"><c:v>201.0</c:v></c:pt>'
        b'</c:numCache></c:numRef></c:val>'
        b'</c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>'
    )
    textbox_anchor = (
        b'<xdr:twoCellAnchor>'
        b'<xdr:from><xdr:col>0</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>5</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>'
        b'<xdr:to><xdr:col>3</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>7</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>'
        b'<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="9" name="Callout1"/><xdr:cNvSpPr txBox="1"/></xdr:nvSpPr>'
        b'<xdr:spPr/><xdr:txBody><a:bodyPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"/>'
        b'<a:p xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:r><a:t>Key Finding</a:t></a:r></a:p>'
        b'</xdr:txBody></xdr:sp><xdr:clientData/>'
        b'</xdr:twoCellAnchor></xdr:wsDr>'
    )
    textbox_anchor_default = (
        b'<twoCellAnchor>'
        b'<from><col>0</col><colOff>0</colOff><row>5</row><rowOff>0</rowOff></from>'
        b'<to><col>3</col><colOff>0</colOff><row>7</row><rowOff>0</rowOff></to>'
        b'<sp><nvSpPr><cNvPr id="9" name="Callout1"/><cNvSpPr txBox="1"/></nvSpPr>'
        b'<spPr/><txBody><a:bodyPr xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"/>'
        b'<a:p xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:r><a:t>Key Finding</a:t></a:r></a:p>'
        b'</txBody></sp><clientData/>'
        b'</twoCellAnchor></wsDr>'
    )
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(buf.getvalue()), 'r') as zin, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            raw = zin.read(info.filename)
            if info.filename == 'xl/charts/chart1.xml':
                raw = chart_xml
            elif info.filename == 'xl/drawings/drawing1.xml':
                if include_hidden_chart:
                    raw = raw.replace(b'cNvPr ', b'cNvPr hidden="1" ', 1)
                if include_objects:
                    if b'</xdr:wsDr>' in raw:
                        raw = raw.replace(b'</xdr:wsDr>', textbox_anchor)
                    else:
                        raw = raw.replace(b'</wsDr>', textbox_anchor_default)
            zout.writestr(info, raw)
    path.write_bytes(out.getvalue())


def _reassemble_chart(fragments):
    """Reconstruct chart dict from chart_fragment records using their semantic paths."""
    root = {}

    def assign(container, path, val):
        if not path:
            return val
        head, *tail = path
        if isinstance(head, int):
            while len(container) <= head:
                container.append(None)
            if not tail:
                container[head] = val
            else:
                if container[head] is None:
                    container[head] = [] if isinstance(tail[0], int) else {}
                assign(container[head], tail, val)
        else:
            if not tail:
                container[head] = val
            else:
                if head not in container or container[head] is None:
                    container[head] = [] if isinstance(tail[0], int) else {}
                assign(container[head], tail, val)
        return container

    for frag in fragments:
        assign(root, frag['path'], frag['data'])
    return root


class TlXlsxVisibleContentTests(unittest.TestCase):
    def test_check_readonly_and_write_probe_and_missing_deps(self):
        with TaskDirectory() as tmp:
            res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'check')
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            payload = json.loads(res.stdout)
            self.assertEqual(payload['status'], 'ready')
            self.assertEqual(payload['task_write_check'], 'not_run')
            self.assertEqual(payload['content_pagination'], 'tl_xlsx_content_page_v1')
            self.assertIn('openpyxl', payload['dependencies'])
            self.assertIn('pandas', payload['dependencies'])
            self.assertEqual(list(Path(tmp).iterdir()), [])

            write_res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'check', '--write')
            self.assertEqual(write_res.returncode, 0, write_res.stdout + write_res.stderr)
            self.assertEqual(json.loads(write_res.stdout)['task_write_check'], 'passed')
            self.assertEqual(list(Path(tmp).iterdir()), [])

            # Without site-packages (-I -S -B), openpyxl/pandas are unavailable -> fails closed
            no_deps = _run_cli(tmp, 'xlsx_cli.py', 'run', 'check', isolated_no_site=True)
            self.assertEqual(no_deps.returncode, 1)
            self.assertEqual(json.loads(no_deps.stdout)['status'], 'failed')

    def test_check_version_flexibility(self):
        import tl_pandas_tabular
        with patch.object(tl_pandas_tabular, 'OPENPYXL_REQUIRED', '>=99.0.0'):
            with self.assertRaisesRegex(ValueError, 'openpyxl >='):
                tl_pandas_tabular.check_tl_dependencies()

    def test_many_defined_names_follow_content_without_loss_on_continuation(self):
        import base64
        from openpyxl import Workbook
        from openpyxl.workbook.defined_name import DefinedName

        with TaskDirectory() as tmp:
            book = Workbook()
            sheet = book.active
            sheet.title = 'Budget'
            sheet.append(['Budget Detail Worksheet', '1121-0329'])
            for index in range(105):
                name = f'BudgetRef_{index:03}'
                book.defined_names.append(DefinedName(name, attr_text='#REF!' if index < 104 else "'Budget'!$A$1"))
            book.save(Path(tmp) / 'budget.xlsx')
            cmd = ('xlsx_cli.py', 'run', 'read', 'budget.xlsx')
            first = _run_cli(tmp, *cmd)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertLessEqual(len(first.stdout.encode('utf-8')), 32768)
            page = json.loads(first.stdout)
            self.assertEqual(page['items'][0]['kind'], 'worksheet')
            self.assertEqual(page['items'][1]['cells'], {'A': 'Budget Detail Worksheet', 'B': '1121-0329'})
            self.assertTrue(page['has_more'])
            old = json.loads(base64.urlsafe_b64decode(page['next_arguments'][-1]))
            old['revision'] = 8
            stale = base64.urlsafe_b64encode(json.dumps(old).encode()).decode()
            reject = _run_cli(tmp, *cmd, '--cursor', stale)
            self.assertEqual(reject.returncode, 1)
            self.assertEqual(json.loads(reject.stdout)['error_code'], 'output_view_error')
            step = _run_cli(tmp, *cmd, *page['next_arguments'])
            self.assertEqual(step.returncode, 0, step.stderr)
            self.assertLessEqual(len(step.stdout.encode('utf-8')), 32768)
            tail = json.loads(step.stdout)
            self.assertEqual(tail['start'], page['returned_items'])
            self.assertFalse(tail['has_more'])
            names = page['items'][2:] + tail['items']
            self.assertEqual([entry['index'] for entry in names], list(range(105)))
            self.assertEqual([entry['data']['name'] for entry in names], [f'BudgetRef_{i:03}' for i in range(105)])
            self.assertEqual([entry['data']['value'] for entry in names[:-1]], ['#REF!'] * 104)
            self.assertEqual(names[-1]['data']['value'], "'Budget'!$A$1")

    def test_annotation_escapes_breaks_and_hidden_anchor(self):
        """Retain note boundaries while respecting hidden drawing anchors."""
        with TaskDirectory() as tmp:
            path = Path(tmp)/'口径.xlsx'
            _build_rich_workbook(path, include_objects=True)
            with zipfile.ZipFile(path) as src:
                parts = {key: src.read(key) for key in src.namelist()}
            with zipfile.ZipFile(path, 'w') as dest:
                for key, raw in parts.items():
                    if key == 'xl/drawings/drawing1.xml':
                        raw = raw.replace(b'Key Finding', '口径</a:t></a:r><a:br/><a:r><a:t>金额</a:t></a:r><a:tab/><a:r><a:t>万元'.encode())
                        raw = raw.replace(b'row>5<', b'row>3<')
                    if 'comments' in key and key.endswith('.xml'):
                        raw = raw.replace(b'Auditor', b'_x5F20_').replace(b'Primary account code', b'_x6838__x5BF9__x005F_x0041_')
                    dest.writestr(key, raw)
            for visible in (False, True):
                flags = ['--visible-only'] if visible else []
                proc = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', path.name, *flags)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                items = json.loads(proc.stdout)['items']
                boxes = [item['data']['text'] for item in items if item['kind'] == 'textbox']
                self.assertEqual(boxes, [] if visible else ['口径\n金额\t万元'])
                comments = [item['data'] for item in items if item['kind'] == 'comment']
                self.assertEqual([(note['author'], note['text']) for note in comments], [('张', '核对_x0041_')])

    def test_default_compact_row_read_and_continuation_and_objects(self):
        with TaskDirectory() as tmp:
            book_path = Path(tmp) / 'rich.xlsx'
            _build_rich_workbook(book_path, include_objects=True)
            first = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'rich.xlsx', '--page-size', '5')
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            page = json.loads(first.stdout)
            self.assertEqual(page['schema_version'], 'tl_xlsx_content_page_v1')
            self.assertEqual(page['projection_revision'], 16)
            self.assertEqual(page['scope']['cell_layout'], 'rows')
            self.assertTrue(page['has_more'])
            self.assertNotIn('content_scope', page)
            self.assertEqual([s['name'] for s in page['sheets']], ['Summary', 'SecretSheet', '--Dash'])
            self.assertEqual(page['sheets'][1]['hidden_state'], 'hidden')
            self.assertEqual(page['sheets'][0]['charts'], 1)
            self.assertEqual(page['sheets'][0]['textboxes'], 1)
            self.assertEqual(page['sheets'][0]['tables'], 1)
            self.assertEqual(page['sheets'][0]['merges'], 1)
            self.assertEqual(page['sheets'][0]['comments'], 1)
            self.assertEqual(page['sheets'][0]['hyperlinks'], 1)
            self.assertNotIn('continuation_entrypoint', page)

            all_items = list(page['items'])
            continuation_count = 0
            while page['has_more']:
                continuation_count += 1
                next_args = page['next_arguments']
                self.assertNotIn('next_cursor', page)
                self.assertNotIn('continuation_entrypoint', page)
                self.assertEqual(next_args.count('--cursor'), 1)
                self.assertNotIn('read', next_args)
                step = _run_cli(tmp, 'stdlib_xlsx.py', 'read', 'rich.xlsx', *next_args)
                self.assertEqual(step.returncode, 0, step.stdout + step.stderr)
                self.assertLessEqual(len(step.stdout.encode('utf-8')), 32768)
                page = json.loads(step.stdout)
                # Continuation pages compact static framing and zero overview counts
                self.assertNotIn('content_scope', page)
                self.assertNotIn('output_projection', page)
                all_items.extend(page['items'])
            self.assertGreaterEqual(continuation_count, 1)
            self.assertNotIn('next_cursor', page)
            self.assertNotIn('continuation_entrypoint', page)
            self.assertIsNone(page['next_arguments'])
            self.assertEqual(len(all_items), page['total_items'])

            kinds = {item['kind'] for item in all_items}
            self.assertTrue(
                {'defined_name', 'worksheet', 'table', 'textbox', 'chart', 'merge', 'comment', 'hyperlink', 'row'} <= kinds
            )
            self.assertNotIn('cell', kinds)

            # Verify newly extracted objects
            dns = {item['data']['name']: item['data'] for item in all_items if item['kind'] == 'defined_name'}
            self.assertEqual(dns['TaxRate']['scope'], 'workbook')
            self.assertEqual(dns['SummaryNote']['scope'], 'Summary')
            tbls = [item['data'] for item in all_items if item['kind'] == 'table' and item['sheet'] == 'Summary']
            self.assertEqual(tbls[0]['display_name'], 'RevTable')
            self.assertEqual(tbls[0]['ref'], 'A1:D3')
            boxes = [item['data'] for item in all_items if item['kind'] == 'textbox' and item['sheet'] == 'Summary']
            self.assertEqual(boxes[0]['text'], 'Key Finding')

            # Verify compact row encoding directly and lossless expansion
            row2 = next(i for i in all_items if i['kind'] == 'row' and i['sheet'] == 'Summary' and i['row'] == 2)
            self.assertEqual(row2['cells']['A'], '00123')
            self.assertEqual(row2['cells']['B']['fmt'], '#,##0.00')
            self.assertNotIn('cache', row2['cells']['B'])

            cells = _expand_page_cells(all_items)
            self.assertEqual(cells[('Summary', 'A2')]['value'], '00123')
            self.assertEqual(cells[('Summary', 'C2')]['numeric_interpretation']['kind'], 'percentage')
            self.assertEqual(cells[('Summary', 'D2')]['numeric_interpretation']['iso_date'], '2024-01-01')
            self.assertTrue(cells[('Summary', 'D3')]['numeric_interpretation']['excel_leap_day'])
            self.assertEqual(cells[('Summary', 'B3')]['formula']['text'], 'B2*2')
            self.assertTrue(cells[('Summary', 'A4')]['hidden'])
            self.assertTrue(cells[('Summary', 'G1')]['hidden'])

            chart = next(i['data'] for i in all_items if i['kind'] == 'chart' and i['sheet'] == 'Summary')
            self.assertEqual(chart['title']['text'], 'Quarterly Revenue')
            self.assertEqual(chart['series'][0]['val']['points'][0]['value'], '100.5')

            # Opt-in --cell-items preserves cell-per-record layout
            cell_mode = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'rich.xlsx', '--cell-items')
            self.assertEqual(cell_mode.returncode, 0, cell_mode.stderr)
            cm_data = json.loads(cell_mode.stdout)
            self.assertEqual(cm_data['scope']['cell_layout'], 'cells')
            self.assertTrue(any(i['kind'] == 'cell' for i in cm_data['items']))

    def test_compact_row_payload_density_single_page_for_50x10_table(self):
        from stdlib_xlsx import Workbook
        with TaskDirectory() as tmp:
            cells = {
                f'{chr(65 + col)}{row}': {'value': f'00{row}' if col == 0 else row * 10 + col}
                for row in range(1, 52) for col in range(10)
            }
            Workbook.create({'sheets': [{'name': 'T', 'cells': cells}]}).save('dense.xlsx')
            res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'dense.xlsx')
            self.assertEqual(res.returncode, 0, res.stderr)
            page = json.loads(res.stdout)
            self.assertFalse(page['has_more'])
            self.assertLess(len(res.stdout), 18000)
            expanded = _expand_page_cells(page['items'])
            self.assertEqual(len(expanded), 510)
            self.assertEqual(expanded[('T', 'A51')]['value'], '0051')

    def test_visible_only_and_leading_dash_sheet_and_summary(self):
        with TaskDirectory() as tmp:
            book_path = Path(tmp) / 'rich.xlsx'
            _build_rich_workbook(book_path)

            vis = _run_cli(tmp, 'stdlib_xlsx.py', 'read', 'rich.xlsx', '--visible-only', '--all-content')
            self.assertEqual(vis.returncode, 0, vis.stdout + vis.stderr)
            data = json.loads(vis.stdout)
            self.assertEqual(data['cell_value_coverage'], 'visible_only_filtered')
            self.assertEqual([s['name'] for s in data['sheets']], ['Summary', '--Dash'])
            self.assertEqual(data['omitted_hidden']['sheets'], 1)
            self.assertGreaterEqual(data['omitted_hidden']['cells'], 3)
            self.assertNotIn('A4', data['sheets'][0]['cells'])
            self.assertNotIn('G1', data['sheets'][0]['cells'])

            dash = _run_cli(tmp, 'stdlib_xlsx.py', 'read', 'rich.xlsx', '--content-page', '--sheet=--Dash')
            self.assertEqual(dash.returncode, 0, dash.stdout + dash.stderr)
            dash_page = json.loads(dash.stdout)
            self.assertEqual(dash_page['scope']['sheet'], '--Dash')
            dash_cells = _expand_page_cells(dash_page['items'])
            self.assertEqual(dash_cells[('--Dash', 'A1')]['value'], 'LeadingDashSheet')

            summary = _run_cli(tmp, 'stdlib_xlsx.py', 'read', 'rich.xlsx', '--summary')
            self.assertEqual(summary.returncode, 0, summary.stdout + summary.stderr)
            self.assertNotIn('00123', summary.stdout)
            self.assertEqual(json.loads(summary.stdout)['coverage'], 'overview_only_no_cell_values')

    def test_hidden_chart_omitted_returns_partial_exit_3(self):
        with TaskDirectory() as tmp:
            book_path = Path(tmp) / 'hidden_chart.xlsx'
            _build_rich_workbook(book_path, include_hidden_chart=True)
            res = _run_cli(tmp, 'stdlib_xlsx.py', 'read', 'hidden_chart.xlsx')
            self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
            payload = json.loads(res.stdout)
            self.assertEqual(payload['status'], 'partial')
            self.assertEqual(payload['sheets'][0].get('charts', 0), 0)
            self.assertIn('hidden_chart_omitted', {i['code'] for i in payload['issues']})

    def test_csv_pagination_and_pandas_profile_and_dtd_rejection(self):
        with TaskDirectory() as tmp:
            csv_path = Path(tmp) / 'items.csv'
            csv_path.write_text('code,amount\n001,10\n002,20\n', encoding='utf-8')

            paged = _run_cli(tmp, 'stdlib_xlsx.py', 'read', 'items.csv', '--page-size', '2')
            self.assertEqual(paged.returncode, 0, paged.stdout + paged.stderr)
            p1 = json.loads(paged.stdout)
            self.assertEqual(p1['schema_version'], 'tl_xlsx_content_page_v1')
            self.assertTrue(p1['has_more'])

            full_csv = _run_cli(tmp, 'stdlib_xlsx.py', 'read', 'items.csv', '--profile', 'full')
            self.assertEqual(full_csv.returncode, 0)
            self.assertEqual(json.loads(full_csv.stdout)['rows'][1][0], '001')

            prof = _run_cli(tmp, 'stdlib_xlsx.py', 'pandas-profile', 'items.csv')
            self.assertEqual(prof.returncode, 0, prof.stdout + prof.stderr)
            pp = json.loads(prof.stdout)
            self.assertEqual(pp['schema_version'], 'tl_xlsx_pandas_profile_v1')
            self.assertEqual(pp['sheets']['items']['shape']['rows'], 2)

            bad_path = Path(tmp) / 'dtd.xlsx'
            _build_rich_workbook(bad_path)
            raw_bytes = bad_path.read_bytes()
            patched = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(raw_bytes), 'r') as zin, zipfile.ZipFile(patched, 'w') as zout:
                for info in zin.infolist():
                    data = zin.read(info.filename)
                    if info.filename == 'xl/charts/chart1.xml':
                        data = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY x "y">]><c:chartSpace/>'
                    zout.writestr(info, data)
            bad_path.write_bytes(patched.getvalue())
            dtd_res = _run_cli(tmp, 'stdlib_xlsx.py', 'read', 'dtd.xlsx')
            self.assertEqual(dtd_res.returncode, 1)
            self.assertIn('DTD', dtd_res.stdout)

    def test_preview_and_audit_formulas(self):
        import openpyxl
        with TaskDirectory() as tmp:
            _build_rich_workbook(Path(tmp) / 'rich.xlsx', include_objects=True)
            prev = _run_cli(tmp, 'xlsx_cli.py', 'run', 'preview', 'rich.xlsx', '--sheet', 'Summary', '--range', 'A1:D3', '--max-rows', '2')
            self.assertEqual(prev.returncode, 0, prev.stdout + prev.stderr)
            pdata = json.loads(prev.stdout)
            self.assertEqual(pdata['schema_version'], 'tl_xlsx_table_preview_v1')
            self.assertEqual(pdata['window'], 'A1:D2')
            self.assertTrue(pdata['truncated_rows'])
            self.assertEqual(len(pdata['rows']), 2)
            self.assertEqual(pdata['tables'][0]['display_name'], 'RevTable')

            clean_audit = _run_cli(tmp, 'xlsx_cli.py', 'run', 'audit-formulas', 'rich.xlsx')
            self.assertEqual(clean_audit.returncode, 0, clean_audit.stdout + clean_audit.stderr)
            self.assertEqual(json.loads(clean_audit.stdout)['status'], 'ok')

            # Build workbook with #REF!, broken sheet ref, and orphan shared formula
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = 'S1'
            ws['A1'] = '=MissingSheet!B1'
            wb.save(Path(tmp) / 'broken.xlsx')
            wb.close()
            raw = (Path(tmp) / 'broken.xlsx').read_bytes()
            mod = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(raw), 'r') as zin, zipfile.ZipFile(mod, 'w') as zout:
                for info in zin.infolist():
                    data = zin.read(info.filename)
                    if info.filename == 'xl/worksheets/sheet1.xml':
                        inject = (
                            b'<c r="B1" t="e"><f>1/0</f><v>#DIV/0!</v></c>'
                            b'<c r="C1"><f t="shared" si="7"/></c>'
                        )
                        data = data.replace(b'</row></sheetData>', inject + b'</row></sheetData>')
                    zout.writestr(info, data)
            (Path(tmp) / 'broken.xlsx').write_bytes(mod.getvalue())

            aud = _run_cli(tmp, 'xlsx_cli.py', 'run', 'audit-formulas', 'broken.xlsx')
            self.assertEqual(aud.returncode, 1, aud.stdout + aud.stderr)
            adata = json.loads(aud.stdout)
            self.assertEqual(adata['schema_version'], 'tl_xlsx_formula_audit_v1')
            self.assertEqual(adata['status'], 'errors_found')
            etypes = {item['type'] for item in adata['errors']}
            self.assertTrue({'broken_sheet_ref', 'error_value', 'orphan_shared_formula'} <= etypes)

    def test_create_with_number_format_and_native_charts_and_readback(self):
        with TaskDirectory() as tmp:
            spec = {
                'sheets': [{
                    'name': 'Report',
                    'cells': {
                        'A1': {'value': 'Line'},
                        'B1': {'value': 'Amount'},
                        'C1': {'value': 'Share'},
                        'A2': {'value': 'Retail'},
                        'B2': {'value': 120.5, 'number_format': '#,##0.00'},
                        'C2': {'formula': 'B2/B4', 'style': 2, 'number_format': '0.00%'},
                        'A3': {'value': 'Corp'},
                        'B3': {'value': 279.5, 'number_format': '#,##0.00'},
                        'C3': {'formula': 'B3/B4', 'number_format': '0.00%'},
                        'A4': {'value': 'Total'},
                        'B4': {'formula': 'SUM(B2:B3)', 'number_format': '#,##0.00'},
                        'C4': {'formula': 'SUM(C2:C3)', 'number_format': '0.00%'},
                    },
                    'charts': [{
                        'type': 'column',
                        'title': 'Revenue Mix',
                        'y_title': 'CNY',
                        'anchor': 'E2',
                        'data': 'Report!B1:B3',
                        'categories': 'Report!A2:A3',
                        'titles_from_data': True,
                    }],
                }],
            }
            (Path(tmp) / 'spec.json').write_text(json.dumps(spec), encoding='utf-8')
            res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'create', 'spec.json', 'out.xlsx', '--ai-notice')
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            created = json.loads(res.stdout)
            self.assertEqual(created['status'], 'calculated_subset')

            read = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'out.xlsx')
            self.assertEqual(read.returncode, 0, read.stderr)
            rdata = json.loads(read.stdout)
            self.assertEqual(rdata['sheets'][0]['charts'], 1)
            cells = _expand_page_cells(rdata['items'])
            self.assertEqual(cells[('Report', 'B2')]['number_format'], '#,##0.00')
            self.assertEqual(cells[('Report', 'C2')]['number_format'], '0.00%')
            self.assertEqual(cells[('Report', 'C2')]['numeric_interpretation']['kind'], 'percentage')
            chart = next(i['data'] for i in rdata['items'] if i['kind'] == 'chart')
            self.assertEqual(chart['title']['text'], 'Revenue Mix')
            pts = chart['series'][0]['val']['points']
            self.assertEqual([p['value'] for p in pts], ['120.5', '279.5'])
            with zipfile.ZipFile(Path(tmp) / 'out.xlsx', 'r') as zf:
                sheet_xml = zf.read('xl/worksheets/sheet1.xml').decode('utf-8')
                self.assertIn('fitToPage="1"', sheet_xml)
                self.assertIn('fitToWidth="1"', sheet_xml)
                self.assertIn('orientation="landscape"', sheet_xml)

    def test_formatted_50x10_financial_table_fits_single_page(self):
        from stdlib_xlsx import Workbook
        with TaskDirectory() as tmp:
            rows50 = [['ID', 'Dept', 'Q1', 'Q2', 'Q3', 'Q4', 'Total', 'YoY', 'Date', 'Note']]
            for i in range(1, 51):
                rows50.append([
                    f'00{i:03d}', f'Dept{i % 5}',
                    {'value': 1000 + i * 10, 'number_format': '#,##0.00'},
                    {'value': 1100 + i * 10, 'number_format': '#,##0.00'},
                    {'value': 1200 + i * 10, 'number_format': '#,##0.00'},
                    {'value': 1300 + i * 10, 'number_format': '#,##0.00'},
                    {'formula': f'SUM(C{i + 1}:F{i + 1})', 'number_format': '#,##0.00'},
                    {'value': 0.125, 'number_format': '0.00%'},
                    {'value': 45292 + i, 'number_format': 'yyyy-mm-dd'},
                    'OK',
                ])
            b50 = Workbook.create({'sheets': [{'name': 'Fin', 'rows': rows50}]})
            b50.calculate()
            b50.save('fin50.xlsx')
            res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'fin50.xlsx')
            self.assertEqual(res.returncode, 0, res.stderr)
            page = json.loads(res.stdout)
            self.assertFalse(page['has_more'])
            self.assertLess(len(res.stdout), 25000)
            expanded = _expand_page_cells(page['items'])
            self.assertEqual(expanded[('Fin', 'H2')]['numeric_interpretation']['interpreted_value'], '12.50%')
            self.assertEqual(expanded[('Fin', 'I2')]['numeric_interpretation']['iso_date'], '2024-01-02')

    def test_rows_require_explicit_formula_intent_and_created_sheet_fits_width(self):
        from xml.etree import ElementTree as ET
        with TaskDirectory() as tmp:
            path = Path(tmp)
            spec = path / 'spec.json'
            spec.write_text(json.dumps({'sheets': [{'name': 'S1', 'rows': [[1, '=A1+1']]}]}), encoding='utf-8')
            failed = _run_cli(tmp, 'xlsx_cli.py', 'run', 'create', 'spec.json', 'refused.xlsx', '--ai-notice')
            self.assertEqual(failed.returncode, 1)
            self.assertIn('S1!B1', json.loads(failed.stdout)['message'])
            self.assertFalse((path / 'refused.xlsx').exists())
            rows = [[1, {'value': '=A1+1'}, {'formula': '=A1+1'}, {'formula': '=CEILING(481899,100)'}]]
            spec.write_text(json.dumps({'sheets': [{'name': 'S1', 'rows': rows}]}), encoding='utf-8')
            created = _run_cli(tmp, 'xlsx_cli.py', 'run', 'create', 'spec.json', 'built.xlsx', '--ai-notice')
            self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
            with zipfile.ZipFile(path / 'built.xlsx') as archive:
                sheet = ET.fromstring(archive.read('xl/worksheets/sheet1.xml'))
            cells = {cell.get('r'): cell for cell in sheet.findall('.//{*}c')}
            self.assertEqual(cells['B1'].findtext('{*}is/{*}t'), '=A1+1')
            self.assertIsNone(cells['B1'].find('{*}f'))
            self.assertEqual(cells['C1'].findtext('{*}f'), 'A1+1')
            self.assertEqual(cells['C1'].findtext('{*}v'), '2')
            self.assertEqual(cells['D1'].findtext('{*}v'), '481900')
            self.assertEqual(sheet.find('{*}sheetPr/{*}pageSetUpPr').get('fitToPage'), '1')
            self.assertEqual(sheet.find('{*}pageSetup').attrib, {
                'paperSize': '9', 'orientation': 'landscape', 'fitToWidth': '1', 'fitToHeight': '0',
            })
            read = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'built.xlsx')
            self.assertEqual(read.returncode, 0, read.stdout + read.stderr)
            page_cells = _expand_page_cells(json.loads(read.stdout)['items'])
            self.assertEqual(page_cells[('S1', 'D1')]['value'], '481900')

    def test_edit_number_format_and_allow_shared_formulas_opt_in(self):
        with TaskDirectory() as tmp:
            from stdlib_xlsx import Workbook
            book = Workbook.create({'sheets': [
                {'name': 'S1', 'cells': {'A1': {'value': 10}, 'B1': {'formula': 'A1*2'}, 'C1': {'value': 5}}},
                {'name': 'Instructions', 'cells': {'A1': {'value': 'Original'}, 'B1': {'formula': 'S1!B1+1'}}},
            ]})
            self.assertEqual(book.calculate()['calculated_count'], 2)
            book.save('base.xlsx')
            raw = (Path(tmp) / 'base.xlsx').read_bytes()
            mod = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(raw), 'r') as zin, zipfile.ZipFile(mod, 'w') as zout:
                for info in zin.infolist():
                    data = zin.read(info.filename)
                    if info.filename == 'xl/worksheets/sheet1.xml':
                        data = data.replace(b'<f>A1*2</f>', b'<f t="shared" ref="B1:B2" si="0">A1*2</f>')
                    zout.writestr(info, data)
            (Path(tmp) / 'shared.xlsx').write_bytes(mod.getvalue())

            # Plain cell edit without --allow-shared-formulas must fail
            (Path(tmp) / 'patch_ok.json').write_text(
                json.dumps({'sheets': [{'name': 'S1', 'cells': {'C1': {'value': 99, 'number_format': '#,##0.00'}}}]}),
                encoding='utf-8',
            )
            denied = _run_cli(tmp, 'xlsx_cli.py', 'run', 'edit', 'shared.xlsx', 'patch_ok.json', 'denied.xlsx', '--ai-notice')
            self.assertEqual(denied.returncode, 1)
            self.assertFalse((Path(tmp) / 'denied.xlsx').exists())

            # With --allow-shared-formulas: plain cell is written with partial/exit 3 and retained formula warning
            allowed = _run_cli(
                tmp, 'xlsx_cli.py', 'run', 'edit', 'shared.xlsx', 'patch_ok.json', 'allowed.xlsx', '--allow-shared-formulas', '--ai-notice'
            )
            self.assertEqual(allowed.returncode, 3, allowed.stdout + allowed.stderr)
            adata = json.loads(allowed.stdout)
            self.assertEqual(adata['status'], 'partial')
            self.assertTrue(adata['retained_special_formulas_unverified'])
            self.assertEqual(adata['retained_unverified_formula_cache_count'], 2)
            self.assertEqual(adata['calculated_count'], 0)
            self.assertTrue(adata['output_written'])
            self.assertEqual(adata['issues_summary'], [{'code': 'unsupported', 'count': 2}])
            self.assertEqual(adata['omitted_count'], 2)
            self.assertNotIn('issues', adata)
            verbose = _run_cli(tmp, 'xlsx_cli.py', 'run', 'edit', 'shared.xlsx', 'patch_ok.json', 'detail.xlsx',
                               '--allow-shared-formulas', '--ai-notice', '--verbose')
            self.assertEqual(verbose.returncode, 3, verbose.stdout + verbose.stderr)
            self.assertTrue(any('Shared/array/special' in i['message'] for i in json.loads(verbose.stdout)['issues']))

            read = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'allowed.xlsx')
            cells = _expand_page_cells(json.loads(read.stdout)['items'])
            self.assertEqual(cells[('S1', 'B1')]['value'], '20')
            dependent = Workbook.load('allowed.xlsx').cells['Instructions']['B1']
            self.assertEqual(str(dependent['value']), '21')
            self.assertEqual(dependent['cache_status'], 'unverified')
            self.assertEqual(cells[('S1', 'C1')]['value'], '99')
            self.assertEqual(cells[('S1', 'C1')]['number_format'], '#,##0.00')

            runner = str(SCRIPTS / 'run_xlsx_task.py')
            task_spec = {'script': 'stdlib_xlsx.py',
                         'arguments': ['edit', 'shared.xlsx', '@spec', 'wrapped.xlsx', '--allow-shared-formulas'],
                         'output': 'wrapped.xlsx', 'configs': {'spec': {
                             'sheets': [{'name': 'Instructions', 'cells': {'A1': {'value': 'Updated'}}}],
                         }}}
            wrapped = subprocess.run([sys.executable, '-I', '-B', runner, '--ai-notice'], cwd=tmp,
                                     input=json.dumps(task_spec), capture_output=True, text=True)
            self.assertEqual(wrapped.returncode, 3, wrapped.stdout + wrapped.stderr)
            wrapped_receipt = json.loads(wrapped.stdout)
            self.assertEqual(wrapped_receipt['task_status'], 'completed')
            self.assertTrue(wrapped_receipt['cleanup_complete'])
            self.assertNotIn('manifest', wrapped_receipt)
            self.assertEqual(wrapped_receipt['retained_unverified_formula_cache_count'], 2)
            with zipfile.ZipFile('shared.xlsx') as original, zipfile.ZipFile('wrapped.xlsx') as edited:
                part = 'xl/worksheets/sheet1.xml'
                self.assertEqual(edited.read(part), original.read(part))

            # Attempting to overwrite a shared formula cell is still rejected even with --allow-shared-formulas
            (Path(tmp) / 'patch_bad.json').write_text(
                json.dumps({'sheets': [{'name': 'S1', 'cells': {'B2': {'value': 0}}}]}),
                encoding='utf-8',
            )
            refused = _run_cli(
                tmp, 'xlsx_cli.py', 'run', 'edit', 'shared.xlsx', 'patch_bad.json', 'refused.xlsx', '--allow-shared-formulas', '--ai-notice'
            )
            self.assertEqual(refused.returncode, 1)
            self.assertFalse((Path(tmp) / 'refused.xlsx').exists())

    def test_large_chart_falls_back_to_chart_fragment(self):
        with TaskDirectory() as tmp:
            base_path = Path(tmp) / 'base_rich.xlsx'
            _build_rich_workbook(base_path, include_objects=True)
            pts_cat = ''.join(f'<c:pt idx="{i}"><c:v>Category_{i:03d}_{"C" * 20}</c:v></c:pt>' for i in range(120))
            pts_val = ''.join(f'<c:pt idx="{i}"><c:v>{(i + 1) * 100.5}</c:v></c:pt>' for i in range(120))
            large_chart_xml = (
                b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                b'<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
                b'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                b'<c:chart>'
                b'<c:title><c:tx><c:rich><a:p><a:r><a:t>Large Chart Exceeding 4096 Chars</a:t></a:r></a:p></c:rich></c:tx></c:title>'
                b'<c:plotArea><c:barChart>'
                b'<c:ser><c:tx><c:v>Revenue</c:v></c:tx>'
                b'<c:cat><c:strRef><c:f>Summary!$A$2:$A$121</c:f>'
                b'<c:strCache><c:ptCount val="120"/>' + pts_cat.encode('ascii') + b'</c:strCache></c:strRef></c:cat>'
                b'<c:val><c:numRef><c:f>Summary!$B$2:$B$121</c:f>'
                b'<c:numCache><c:formatCode>#,##0.00</c:formatCode><c:ptCount val="120"/>' + pts_val.encode('ascii') + b'</c:numCache></c:numRef></c:val>'
                b'</c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>'
            )
            out_path = Path(tmp) / 'large_chart_out.xlsx'
            with zipfile.ZipFile(base_path, 'r') as zin, zipfile.ZipFile(out_path, 'w') as zout:
                for info in zin.infolist():
                    payload = large_chart_xml if info.filename == 'xl/charts/chart1.xml' else zin.read(info.filename)
                    zout.writestr(info, payload)
            res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'large_chart_out.xlsx', '--page-size', '120')
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            page = json.loads(res.stdout)
            all_items = list(page['items'])
            while page['has_more']:
                nxt = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'large_chart_out.xlsx', *page['next_arguments'])
                self.assertEqual(nxt.returncode, 0, nxt.stdout + nxt.stderr)
                page = json.loads(nxt.stdout)
                all_items.extend(page['items'])
            fragments = [it for it in all_items if it.get('kind') == 'chart_fragment']
            inline_charts = [it for it in all_items if it.get('kind') == 'chart']
            self.assertGreater(len(fragments), 1)
            self.assertEqual(inline_charts, [])
            reassembled = _reassemble_chart(fragments)
            self.assertEqual(reassembled['title']['text'], 'Large Chart Exceeding 4096 Chars')
            self.assertEqual(len(reassembled['series'][0]['val']['points']), 120)

    def test_created_chart_includes_theme1_and_3_series_stays_inline(self):
        with TaskDirectory() as tmp:
            spec = {
                'sheets': [{
                    'name': 'Report',
                    'cells': {
                        'A1': {'value': 'Quarter'}, 'B1': {'value': 'Revenue'},
                        'C1': {'value': 'Cost'}, 'D1': {'value': 'Profit'},
                        'A2': {'value': 'Q1'}, 'B2': {'value': 100}, 'C2': {'value': 60}, 'D2': {'formula': 'B2-C2'},
                        'A3': {'value': 'Q2'}, 'B3': {'value': 120}, 'C3': {'value': 70}, 'D3': {'formula': 'B3-C3'},
                        'A4': {'value': 'Q3'}, 'B4': {'value': 140}, 'C4': {'value': 80}, 'D4': {'formula': 'B4-C4'},
                        'A5': {'value': 'Q4'}, 'B5': {'value': 160}, 'C5': {'value': 90}, 'D5': {'formula': 'B5-C5'},
                    },
                    'charts': [{
                        'type': 'column',
                        'title': '3-Series Revenue Breakdown',
                        'data': 'B1:D5',
                        'categories': 'A2:A5',
                        'titles_from_data': True,
                        'anchor': 'F2',
                    }],
                }]
            }
            (Path(tmp) / 'chart_spec.json').write_text(json.dumps(spec), encoding='utf-8')
            created = _run_cli(tmp, 'xlsx_cli.py', 'run', 'create', 'chart_spec.json', 'themed_chart.xlsx', '--ai-notice')
            self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
            with zipfile.ZipFile(Path(tmp) / 'themed_chart.xlsx') as zf:
                self.assertIn('xl/theme/theme1.xml', zf.namelist())
                self.assertIn('theme/theme1.xml', zf.read('xl/_rels/workbook.xml.rels').decode('utf-8'))
                self.assertIn('/xl/theme/theme1.xml', zf.read('[Content_Types].xml').decode('utf-8'))
            res = _run_cli(tmp, 'xlsx_cli.py', 'run', 'read', 'themed_chart.xlsx')
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            page = json.loads(res.stdout)
            charts = [it for it in page['items'] if it.get('kind') == 'chart']
            fragments = [it for it in page['items'] if it.get('kind') == 'chart_fragment']
            self.assertEqual(len(charts), 1)
            self.assertEqual(fragments, [])

    def test_nearby_native_charts_keep_origins_and_fit_left_lane(self):
        with TaskDirectory() as tmp:
            from openpyxl.drawing.spreadsheet_drawing import OneCellAnchor
            chart = {'type': 'line', 'data': 'B1:C4', 'categories': 'A2:A4'}
            spec = {'sheets': [{
                'name': 'Report',
                'rows': [['条线', '营业收入（万元）', '成本'],
                         ['业务一', 500, 90], ['业务二', 620, -95], ['业务三', 700, 110]],
                'charts': [
                    {**chart, 'anchor': 'A9'},
                    {**chart, 'anchor': 'F9', 'type': 'pie', 'data': 'B1:B4'},
                    {**chart, 'anchor': 'Q9'},
                    {**chart, 'anchor': 'A27'},
                ],
            }]}
            path = Path(tmp)
            (path / 'chart_spec.json').write_text(json.dumps(spec), encoding='utf-8')
            created = _run_cli(tmp, 'xlsx_cli.py', 'run', 'create', 'chart_spec.json', 'lanes.xlsx', '--ai-notice')
            self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
            with zipfile.ZipFile(path / 'lanes.xlsx') as zf:
                self.assertIn('numCache', zf.read('xl/charts/chart1.xml').decode('utf-8'))
            wb = read_fixture(self, path / 'lanes.xlsx')
            try:
                by_origin = {(c.anchor._from.row, c.anchor._from.col): c for c in wb['Report']._charts}
                self.assertEqual(set(by_origin), {(8, 0), (8, 5), (8, 16), (26, 0)})
                left, right = by_origin[8, 0], by_origin[8, 5]
                self.assertIsInstance(left.anchor, OneCellAnchor)
                self.assertLess(left.anchor.ext.cx, right.anchor.ext.cx)
                self.assertEqual(left.anchor.ext.cy, right.anchor.ext.cy)
                self.assertEqual([(c.anchor._from.row, c.anchor._from.col) for c in wb['Report']._charts],
                                 [(8, 0), (8, 5), (8, 16), (26, 0)])
                for member in (left, right):
                    self.assertEqual(member.legend.position, 'b')
                    self.assertEqual(member.legend.overlay, False)
                for position in ((8, 16), (26, 0)):
                    isolated = by_origin[position]
                    self.assertIsInstance(isolated.anchor, OneCellAnchor)
                    self.assertEqual(isolated.legend.position, 'r')
            finally:
                wb.close()

    def test_bar_invert_if_negative_false_and_scatter_markers(self):
        with TaskDirectory() as tmp:
            spec = {
                'sheets': [{
                    'name': 'Neg',
                    'rows': [
                        ['Period', 'Sales', 'Profit'],
                        ['Q1', 100, 40],
                        ['Q2', 80, -90],
                        ['Q3', 150, 80],
                    ],
                    'charts': [
                        {'type': 'column', 'title': 'Col', 'data': 'B1:C4', 'categories': 'A2:A4', 'titles_from_data': True, 'anchor': 'E2'},
                        {'type': 'bar', 'title': 'Bar', 'data': 'B1:C4', 'categories': 'A2:A4', 'titles_from_data': True, 'anchor': 'E18'},
                        {'type': 'scatter', 'title': 'Scat', 'data': 'C1:C4', 'categories': 'B2:B4', 'titles_from_data': True, 'anchor': 'M2'},
                    ],
                }]
            }
            (Path(tmp) / 'neg_spec.json').write_text(json.dumps(spec), encoding='utf-8')
            created = _run_cli(tmp, 'xlsx_cli.py', 'run', 'create', 'neg_spec.json', 'neg_charts.xlsx', '--ai-notice')
            self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
            with zipfile.ZipFile(Path(tmp) / 'neg_charts.xlsx') as zf:
                c1 = zf.read('xl/charts/chart1.xml').decode('utf-8')
                c2 = zf.read('xl/charts/chart2.xml').decode('utf-8')
                c3 = zf.read('xl/charts/chart3.xml').decode('utf-8')
            self.assertIn('invertIfNegative val="0"', c1)
            self.assertIn('invertIfNegative val="0"', c2)
            self.assertIn('scatterStyle val="marker"', c3)
            self.assertIn('symbol val="circle"', c3)
            self.assertNotIn('symbol val="none"', c3)


if __name__ == '__main__':
    unittest.main()
