"""Public CLI regressions for scoped recovery. Expectations do not use the reader."""
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]


class ScopeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'data.xlsx'
        self.book = Workbook()
        self.sheet = self.book.active
        self.sheet.append(['编号', '金额', '备注'])
        self.sheet.append(['001', 10, '=1+1'])
        self.sheet.append(['002', 20, None])
        self.book.create_sheet('Other')['A1'] = 42
        self.spec = {'file': self.path.name, 'sheet': 'Sheet', 'range': 'A1:C3', 'header_rows': 1}
        self.query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'sources': {'f': self.spec},
                      'aggregates': {'总额': {'op': 'sum', 'column': '金额'}}}

    def save(self, edits=None):
        stream = BytesIO()
        self.book.save(stream)
        with ZipFile(stream) as source, ZipFile(self.path, 'w', ZIP_DEFLATED) as target:
            for name in source.namelist():
                data = source.read(name)
                if edits and name in edits:
                    old, new = edits[name]
                    if old == b'</f><v></v>':
                        # ElementTree and lxml serialize the same empty cache differently.
                        data = data.replace(b'</f><v />', old).replace(b'</f><v/>', old)
                    self.assertIn(old, data)
                    data = data.replace(old, new, 1)
                target.writestr(name, data)

    def invoke(self, code=0, read=False):
        original = self.path.read_bytes()
        cmd = [str(ROOT/'xlsx_cli.py'), 'run', 'read', self.path.name, '--sheet', 'Sheet', '--range', 'A1:C3'] if read else [str(ROOT/'run_xlsx_task.py'), 'compute']
        proc = subprocess.run([sys.executable, '-I', '-B', *cmd], cwd=self.path.parent, input=json.dumps(self.query), capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, code, proc.stdout[:1300]+proc.stderr[:700])
        self.assertEqual(original, self.path.read_bytes())
        return json.loads(proc.stdout)

    def test_unrelated_formula_and_unknown_filter(self):
        self.save()
        result = self.invoke()
        self.assertEqual(result['groups'][0]['values']['总额']['raw'], '30')
        self.assertEqual(result['sources']['f']['recovery_summary']['gaps']['count'], 1)
        self.query['where'] = {'column': '备注', 'op': 'is_blank'}
        result = self.invoke(3)
        self.assertEqual(result['groups'][0]['values']['总额']['raw'], '20')
        self.assertEqual(result['business_quality']['filter_unknown_rows'], 1)
        self.assertEqual(result['matched_rows'], 1)
        self.assertEqual(result['business_quality']['matched_row_examples'], [3])
        self.assertEqual(result['business_quality']['filter_unknown_row_examples'], [2])
        self.assertEqual(result['sources']['f']['recovery_summary']['gap_examples'][0]['field'], '备注')

    def test_conflict_partial_only_for_amount(self):
        self.save({'xl/worksheets/sheet1.xml': (b'r="B2"', b'r="B7"')})
        self.query['aggregates']['行数'] = {'op': 'count'}
        result = self.invoke(3)
        self.assertEqual(result['metric_integrity']['行数']['status'], 'complete')
        self.assertEqual(result['metric_integrity']['总额']['affected_cell_examples'], ['B2'])
        self.assertEqual(result['groups'][0]['values']['总额']['raw'], '20')
        self.assertTrue(self.invoke(3, read=True)['partial'])

    def test_unselected_sheet_and_range_read(self):
        for replacement in (b'</bad>', b'<c r="A1"><v>42</v></c></row>', b'<c r="C1" t="s"><v>99</v></c></row>'):
            self.save({'xl/worksheets/sheet2.xml': (b'</row>', replacement)})
            self.assertEqual(self.invoke()['groups'][0]['values']['总额']['raw'], '30')
            self.assertEqual(self.invoke(3, read=True)['cell_value_coverage'], 'selected_cells_only')

    def test_convert_hide_totals_merge(self):
        self.sheet['B2'] = '1.2万元'
        self.sheet['B3'] = '（1,000.00）'
        self.sheet.merge_cells('A2:A3')
        self.sheet.append(['合计', 11000])
        self.sheet.append(['003', 90])
        self.sheet.row_dimensions[5].hidden = True
        self.save()
        self.spec.update(range='A1:C5', business_types={'金额': 'yuan'}, visible_only=True, exclude_totals='编号', fill_merged=['编号'])
        self.query.update(group_by=['编号'], quality={'business_key': ['编号']})
        result = self.invoke()
        self.assertEqual(result['business_quality']['key_valid_rows'], 2)
        self.assertEqual(result['group_count'], 1)
        self.assertEqual(result['groups'][0]['values']['总额']['raw'], '11000.00')

    def test_recalculation_is_closed(self):
        self.spec.update(formulas='calculate')
        self.sheet['B2'] = '=B3+2'
        self.save()
        self.assertEqual(self.invoke()['groups'][0]['values']['总额']['raw'], '42')
        self.sheet['B2'] = '=B4+2'
        self.save()
        self.assertIn('recalculation_failed', self.invoke(3)['metric_integrity']['总额']['reasons'])

    def test_invalid_control_and_styles(self):
        self.sheet['C3'] = 'badtext'
        self.save({'xl/worksheets/sheet1.xml': (b'badtext', b'bad\x01text'), 'xl/styles.xml': (b'</styleSheet>', b'</bad>')})
        summary = self.invoke()['sources']['f']['recovery_summary']
        self.assertEqual(summary['warnings']['styles_unreadable'], 1)
        self.assertEqual(summary['gaps']['count'], 2)

    def test_dtd_stays_rejected(self):
        self.save({'xl/worksheets/sheet1.xml': (b'<worksheet ', b'<!DOCTYPE worksheet><worksheet ')})
        self.assertIn('DTD', self.invoke(1)['error'])

    def test_large_unused_sheet(self):
        records = b''.join(('<row r="%d"><c r="A%d"><v>1</v></c></row>' % (i, i)).encode() for i in range(2, 200002))
        self.save({'xl/worksheets/sheet2.xml': (b'</sheetData>', records+b'</sheetData>')})
        self.assertEqual(self.invoke()['groups'][0]['values']['总额']['raw'], '30')

    def test_unrelated_saved_cache(self):
        self.save({'xl/worksheets/sheet1.xml': (b'</f><v></v>', b'</f><v>2</v>')})
        self.assertEqual(self.invoke()['sources']['f']['formula_caches_used'], 0)
        self.spec['formulas'] = 'reject'
        self.assertEqual(self.invoke()['matched_rows'], 2)

    def test_unrelated_drawings_and_broken_style(self):
        self.save({'xl/styles.xml': (b'</styleSheet>', b'</bad>')})
        with ZipFile(self.path, 'a') as archive:
            archive.writestr('xl/drawings/drawing1.xml', b'<drawing>')
            archive.writestr('xl/charts/chart1.xml', b'<chart>')
        self.assertEqual(self.invoke()['matched_rows'], 2)
        self.assertEqual(self.invoke(3, read=True)['cell_value_coverage'], 'selected_cells_only')

    def test_merge_headers_and_disjoint_blocks(self):
        self.sheet.insert_rows(1)
        self.sheet.merge_cells('A1:B1')
        self.sheet['A1'] = '贷款'
        self.sheet['B6'] = 5
        self.spec.update(header_rows='1:2', range='A1:C6')
        self.query['aggregates']['总额']['column'] = '贷款 / 金额'
        self.save()
        result = self.invoke()
        self.assertEqual(result['groups'][0]['values']['总额']['raw'], '35')
        self.assertEqual(result['sources']['f']['recovery_summary']['rows']['nonempty_row_blocks'], [[3, 4], [6, 6]])

    def test_selected_sheet_missing_only_final_tag(self):
        self.save()
        stream = BytesIO(self.path.read_bytes())
        with ZipFile(stream) as source, ZipFile(self.path, 'w') as target:
            for name in source.namelist():
                data = source.read(name)
                if name.endswith('sheet1.xml'):
                    data = data.split(b'</sheetData>')[0]+b'</sheetData>'
                target.writestr(name, data)
        self.assertEqual(self.invoke()['sources']['f']['recovery_summary']['warnings']['missing_final_xml_tag'], 1)

    def test_cached_amount_excluded_by_predicate(self):
        self.sheet['B2'] = '=3+4'
        self.save({'xl/worksheets/sheet1.xml': (b'</f><v></v>', b'</f><v>7</v>')})
        self.query['where'] = {'column': '编号', 'op': 'eq', 'value': '002'}
        result = self.invoke()
        self.assertEqual(result['sources']['f']['formula_caches_used'], 0)
        self.assertEqual(result['groups'][0]['values']['总额']['raw'], '20')

    def test_condition_unknown_does_not_match_local_blank(self):
        self.query['aggregates']['备注空白'] = {'op': 'count', 'where': {'column': '备注', 'op': 'is_blank'}}
        self.save()
        result = self.invoke(3)
        self.assertEqual(result['metric_integrity']['总额']['status'], 'complete')
        self.assertEqual(result['groups'][0]['values']['备注空白']['raw'], 1)
        self.assertEqual(result['metric_integrity']['备注空白']['filter_unknown_rows'], 1)

    def test_directory_survives_bad_extra_sheet(self):
        self.save({'xl/worksheets/sheet2.xml': (b'</row>', b'</bad>')})
        cmd = [sys.executable, '-I', '-B', str(ROOT/'xlsx_cli.py'), 'run', 'read', self.path.name, '--summary']
        proc = subprocess.run(cmd, cwd=self.path.parent, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 3, proc.stdout+proc.stderr)
        summary = json.loads(proc.stdout)
        self.assertEqual([item['name'] for item in summary['sheets']], ['Sheet', 'Other'])
        self.assertNotIn('stored_cells', summary['sheets'][0])
        self.spec['sheet'] = 'wrong'
        self.assertIn('Sheet', self.invoke(1)['error'])

    def test_damaged_sst_slots_do_not_shift_later_labels(self):
        self.save()
        stream = BytesIO(self.path.read_bytes())
        with ZipFile(stream) as source, ZipFile(self.path, 'w') as target:
            for name in source.namelist():
                data = source.read(name)
                if name == 'xl/_rels/workbook.xml.rels':
                    link = b'<Relationship Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml" Id="rId99"/>'
                    data = data.replace(b'</Relationships>', link+b'</Relationships>')
                if name.endswith('sheet1.xml'):
                    data = data.replace(b'<c r="A2" t="inlineStr"><is><t>001</t></is></c>', b'<c r="A2" t="s"><v>1</v></c>')
                    data = data.replace(b'<c r="A3" t="inlineStr"><is><t>002</t></is></c>', b'<c r="A3" t="s"><v>3</v></c>')
                target.writestr(name, data)
            target.writestr('xl/sharedStrings.xml', b'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                            b'<si><t>a\x01</t></si><si><t>first</t></si><si><t>x\x0b</t></si><si><t>second</t></si></sst>')
        self.query['group_by'] = ['编号']
        result = self.invoke()
        self.assertEqual([item['key']['编号'] for item in result['groups']], ['first', 'second'])
        self.assertEqual(result['sources']['f']['recovery_summary']['warnings']['xml_scalar_quarantined'], 2)

    def test_single_source_business_options_and_ambiguous_sources(self):
        self.sheet.append(['合计', 30])
        self.sheet.row_dimensions[3].hidden = True
        self.spec['range'] = 'A1:C4'
        self.save()
        self.query.update(visible_only=True, exclude_totals='编号')
        self.assertEqual(self.invoke()['groups'][0]['values']['总额']['raw'], '10')
        self.spec['visible_only'] = True
        self.assertIn('Duplicate business option', self.invoke(1)['error'])
        self.query['sources']['second'] = self.spec.copy()
        self.assertIn('multiple sources', self.invoke(1)['error'])

    def test_visible_only_rejects_hidden_metric(self):
        self.sheet.column_dimensions['B'].hidden = True
        self.save()
        self.spec['visible_only'] = True
        self.assertIn('hidden', self.invoke(1)['error'])
