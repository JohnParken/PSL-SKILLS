"""Exercise the ET CLI on bounded synthetic worksheet packages."""
from io import BytesIO
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import struct as formula_struct
import sys
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape
from zipfile import ZipFile

import test_wps_biff8 as biff_fixtures
import test_wps_cfb as cfb_fixtures
from test_wps_ooxml_sheet import T, package
from tabular_compute import operation_capabilities
from tabular_compute_query import TypeConversionDiagnosticError, prepare_frame
from wps_ooxml_lxml import optional_etree
from wps_ooxml_stream import worksheet_rows

SCRIPTS = Path(__file__).resolve().parents[1]


def sheet_bytes(count=2, *, suffix='</sheetData></worksheet>'):
    """Build a simple independent OOXML worksheet with exact stored decimal values."""
    header = ('<row r="1"><c r="A1" t="inlineStr"><is><t>编号</t></is></c>'
              '<c r="B1" t="inlineStr"><is><t>金额</t></is></c></row>')
    rows = [f'<row r="{idx}"><c r="A{idx}" t="inlineStr"><is><t>001</t></is></c>'
            f'<c r="B{idx}"><v>0.1</v></c></row>' for idx in range(2, count + 2)]
    return f'<worksheet xmlns="{T}"><sheetData>{header}{"".join(rows)}{suffix}'.encode()


class TestPhysicalTypeErrors(unittest.TestCase):
    def test_invalid_decimal_reports_physical_cell_and_column(self):
        schema = {'columns': [{'column': 'C', 'path': [{'value': '金额'}]},
                              {'column': 'AA', 'path': [{'value': '其他'}]}]}
        spec = {'sheet': '明细', 'types': {'金额': 'decimal', '其他': 'decimal'}}
        for cells, address in (([('bad', None), (1, None)], 'C5 (row 5, col C)'),
                               ([(1, None), ('bad', None)], 'AA5 (row 5, col AA)')):
            with self.subTest(address=address), self.assertRaises(TypeConversionDiagnosticError) as caught:
                prepare_frame(schema, [(5, cells)], spec, '1900')
            self.assertIn(f"Sheet '明细' at {address}: Invalid decimal value", str(caught.exception))
            self.assertFalse(caught.exception.diagnostics['sample_truncated'])


class TestEtCompute(unittest.TestCase):
    """Verify both XML backends, guarded recovery and readonly output."""

    def setUp(self):
        task = tempfile.TemporaryDirectory()
        self.addCleanup(task.cleanup)
        self.work = Path(task.name)
        self.command = [sys.executable, '-I', '-B', str(SCRIPTS / 'et_cli.py'), 'compute']

    def write_book(self, worksheet, name='source.et', *, retain_rich_string=False):
        """Replace only the sheet bytes in a synthetic OOXML ET fixture."""
        with ZipFile(BytesIO(package())) as original, ZipFile(self.work / name, 'w') as target:
            for name in original.namelist():
                if name == 'xl/worksheets/sheet1.xml':
                    data = worksheet
                elif name == 'xl/sharedStrings.xml' and not retain_rich_string:
                    data = f'<sst xmlns="{T}"><si><t>unused</t></si></sst>'.encode()
                else:
                    data = original.read(name)
                target.writestr(name, data)

    def invoke(self, *args, count=2, query=None):
        query = query or {'schema_version': 'tabular_compute_v1',
                 'sources': {'f': {'file': 'source.et', 'sheet': 'Data', 'range': f'A1:B{count + 1}',
                                   'header_rows': 1, 'types': {'编号': 'text', '金额': 'decimal'}}},
                 'from': 'f', 'group_by': ['编号'], 'aggregates': {'合计': {'op': 'sum', 'column': '金额'}},
                 'output': {'layout': 'keyed', 'key_by': ['编号']}}
        run = subprocess.run([*self.command, *args], cwd=self.work, input=json.dumps(query), check=False,
                             capture_output=True, text=True, timeout=35)
        return run.returncode, json.loads(run.stdout)

    def test_invalid_decimal_and_date_cells_are_batched_and_redacted(self):
        private_value = '/private/host/' + 'confidential' * 12
        rows = ['<row r="4"><c r="C4" t="inlineStr"><is><t>Amount</t></is></c>'
                '<c r="D4" t="inlineStr"><is><t>Date</t></is></c></row>']
        for number in range(5, 11):
            rows.append(f'<row r="{number}"><c r="C{number}" t="inlineStr"><is><t>{private_value}</t></is></c>'
                        f'<c r="D{number}" t="inlineStr"><is><t>2026-02-30</t></is></c></row>')
        self.write_book(f'<worksheet xmlns="{T}"><sheetData>{"".join(rows)}</sheetData></worksheet>'.encode())
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'aggregates': {'rows': {'op': 'count'}},
                 'sources': {'f': {'file': 'source.et', 'sheet': 'Data', 'range': 'C4:D10', 'header_rows': 4,
                                   'types': {'Amount': 'decimal', 'Date': 'date'}}}}
        code, error = self.invoke('--output-temp', 'result.json', query=query)
        self.assertEqual((code, error['status']), (1, 'error'))
        self.assertIn('C5', error['error'])
        details = error['diagnostics']
        self.assertEqual(details['sheet'], "'Data'")
        self.assertEqual(details['invalid_cell_count'], 12)
        self.assertTrue(details['sample_truncated'])
        self.assertEqual([item['cell'] for item in details['sample_invalid_cells']],
                         [f'{col}{row}' for row in range(5, 10) for col in 'CD'])
        self.assertEqual(details['sample_invalid_cells'][0], {'cell': 'C5', 'row': 5, 'column': 'C',
                                                              'column_name': "'Amount'", 'declared_type': 'decimal',
                                                              'reason': 'Invalid decimal value'})
        self.assertEqual(details['sample_invalid_cells'][1]['declared_type'], 'date')
        self.assertNotIn('/private/host', json.dumps(error))
        self.assertEqual({path.name for path in self.work.iterdir()}, {'source.et'})

    def test_cleaning_requires_opt_in_and_is_reported_per_source(self):
        query = self.lookup_query(['G01 '], ['G01'])
        types = {'Code': 'text', 'Value': 'decimal'}
        query['sources']['f']['types'] = types
        query['aggregates'] = {'total': {'op': 'sum', 'column': 'Value'}}
        code, strict = self.invoke(query=query)
        self.assertEqual(code, 1, strict)
        self.assertEqual(strict['diagnostics']['sample_unmatched_keys'], [['G01 ']])

        path = self.work / 'f.et'
        with ZipFile(path) as book:
            worksheet = book.read('xl/worksheets/sheet1.xml')
        marked = worksheet.replace(b'<c r="B6"><v>1</v></c>',
                                   '<c r="B6" t="inlineStr"><is><t>￥50,000.00</t></is></c>'.encode())
        self.write_book(marked, 'f.et')
        code, strict = self.invoke(query=query)
        self.assertEqual(code, 1, strict)
        self.assertEqual(strict['diagnostics']['sample_invalid_cells'][0]['cell'], 'B6')

        types.update(Code={'type': 'text', 'trim': True}, Value={'type': 'decimal', 'allow_thousands': True, 'strip_prefix': '￥'})
        query['where'] = {'column': 'Value', 'op': 'ge', 'value': '50000.00'}
        original = path.read_bytes()
        code, result = self.invoke(query=query)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['groups'][0]['values']['total']['raw'], '50000.00')
        self.assertEqual(result['sources']['f']['cleaning_applied'], {'trimmed_text_cells': 1, 'cleaned_decimal_cells': 1})
        self.assertNotIn('cleaning_applied', result['sources']['d'])
        self.assertEqual(path.read_bytes(), original)
        self.write_book(marked.replace('￥'.encode(), b'$'), 'f.et')
        code, error = self.invoke(query=query)
        self.assertEqual(code, 1, error)
        self.assertEqual(error['diagnostics']['sample_invalid_cells'][0]['cell'], 'B6')

    def test_formula_error_cache_stays_partial_with_cleaning_enabled(self):
        sheet = sheet_bytes(count=1).replace(b'<c r="B2"><v>0.1</v></c>',
                                             b'<c r="B2" t="e"><f>1/0</f><v>#DIV/0!</v></c>')
        self.write_book(sheet)
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                 'sources': {'f': {'file': 'source.et', 'sheet': 'Data', 'range': 'A1:B2', 'header_rows': 1,
                                   'types': {'金额': {'type': 'decimal', 'strip_prefix': '#', 'allow_thousands': True}}}},
                 'aggregates': {'total': {'op': 'sum', 'column': '金额'}}}
        code, result = self.invoke(query=query)
        self.assertEqual(code, 3, result)
        self.assertEqual(result['sources']['f']['unavailable'], {'error_cache': 1})
        self.assertNotIn('cleaning_applied', result['sources']['f'])
        self.assertIsNone(result['groups'][0]['values']['total']['raw'])

    def test_large_et_and_streaming_parity(self):
        source = sheet_bytes(5000)
        self.assertGreater(len(source), 256 * 1024)
        self.write_book(source)
        before = (self.work / 'source.et').read_bytes()
        start = monotonic()
        exit_code, output = self.invoke(count=5000)
        print(f'ET compute 5000 rows: {monotonic() - start:.3f}s')
        self.assertEqual(exit_code, 0, output)
        self.assertEqual(output['by_key']['["001"]']['values']['合计']['raw'], '500.0')
        self.assertEqual(output['matched_rows'], 5000)
        self.assertEqual((self.work / 'source.et').read_bytes(), before)

        def collect_rows():
            seen = []
            worksheet_rows(source, lambda row: seen.append(row.get('r')))
            return seen

        with patch('wps_ooxml_lxml.optional_etree', return_value=None):
            fallback = collect_rows()
        accelerated = collect_rows()
        self.assertEqual(fallback, accelerated)
        self.assertEqual(len(fallback), 5001)

    def test_binary_sparse_range_does_not_expand_a_full_table(self):
        """Read BIFF8 by sheet, then aggregate over a sparse 240000-position range."""
        import struct
        from test_wps_biff8 import cell, rec, workbook
        from test_wps_cfb import synthetic_cfb
        data = (rec(0x00FD, cell(0, 0) + struct.pack('<I', 0)) + rec(0x00FD, cell(0, 1) + struct.pack('<I', 1))
                + rec(0x0203, cell(1, 1) + struct.pack('<d', 42.5))
                + rec(0x0203, cell(59999, 1) + struct.pack('<d', 0.5)))
        stream = workbook([b'', data], names=['Other', 'Data'])
        (self.work / 'source.et').write_bytes(synthetic_cfb({'Workbook': stream}))
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                 'sources': {'f': {'file': 'source.et', 'sheet': 'Data', 'range': 'A1:D60000', 'header_rows': 1}},
                 'aggregates': {'sum': {'op': 'sum', 'column': '金额'}, 'valid': {'op': 'count', 'column': '金额'}}}
        code, result = self.invoke(query=query)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['sources']['f']['input_mode'], 'bounded_biff_index')
        self.assertEqual(result['business_quality']['physical_rows'], 59999)
        self.assertEqual(result['reconciliation']['control_totals'], {'sum': '43.0', 'valid': 2})

    def test_isolated_sst_slot_cannot_be_counted_as_blank(self):
        """Keep a later valid header and block a sum over an unreadable amount."""
        import struct
        from test_wps_biff8 import cell, rec, string, workbook
        from test_wps_cfb import synthetic_cfb
        refs = [(0, 0, 0), (0, 1, 2), (1, 0, 1)]
        records = b''.join(rec(0x00FD, cell(row, col) + struct.pack('<I', idx)) for row, col, idx in refs)
        records += rec(0x0203, cell(1, 1) + struct.pack('<d', 42))
        raw = workbook([records], names=['Data'], strings=['金额', '坏', '收入'])
        raw = raw.replace(string('坏'), string('坏')[:-2]+b'\x00\xd8')
        (self.work/'source.et').write_bytes(synthetic_cfb({'Workbook': raw}, major=4))
        for area, column in [('B1:B2', '收入'), ('A1:A2', '金额')]:
            spec = dict(file='source.et', sheet='Data', range=area, header_rows=1)
            query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'streaming': True, 'sources': {'f': spec},
                     'aggregates': {'total': {'op': 'sum', 'column': column}}}
            code, result = self.invoke(query=query)
            if area == 'B1:B2':
                self.assertEqual(code, 0, result)
                self.assertEqual(result['reconciliation']['control_totals']['total'], '42')
            else:
                self.assertNotEqual(code, 0, result)
                self.assertNotIn('reconciliation', result)

    def test_binary_large_record_count_and_projected_sst(self):
        """Read 120000 individual numeric records while keeping only the requested text."""
        import struct
        from test_wps_biff8 import cell, rec, workbook
        from test_wps_cfb import synthetic_cfb
        data = b''.join(rec(0x00FD, cell(0, col) + struct.pack('<I', col)) for col in range(3))
        data += b''.join(rec(0x0203, cell(row, col) + struct.pack('<d', row+col))
                         for row in range(1, 60001) for col in range(2))
        stream = workbook([data], names=['Data'], strings=['编号', '金额', '无关字段'])
        (self.work / 'source.et').write_bytes(synthetic_cfb({'Workbook': stream}, major=4))
        spec = {'file': 'source.et', 'sheet': 'Data', 'range': 'B1:B60001', 'header_rows': 1}
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'streaming': True, 'sources': {'f': spec},
                 'aggregates': {'total': {'op': 'sum', 'column': '金额'}}}
        code, result = self.invoke(query=query)
        self.assertEqual(code, 0, result)
        source = result['sources']['f']
        self.assertEqual(source['biff_fixed_records'], 120003)
        self.assertEqual(source['biff_skipped_records'], 60002)
        self.assertEqual(source['shared_strings_retained'], 1)
        self.assertEqual(result['reconciliation']['control_totals']['total'], str(sum(range(2, 60002))))

    def test_binary_large_simple_formula_run_and_reject_policy(self):
        """Defer 100000+ direct numeric formulas and preserve cached/reject policy."""
        data = (biff_fixtures.rec(
            0x00FD, biff_fixtures.cell(0, 0) + formula_struct.pack('<I', 0))
                + biff_fixtures.rec(
                    0x00FD, biff_fixtures.cell(0, 1) + formula_struct.pack('<I', 1)))
        data += b''.join(
            biff_fixtures.formula(
                row, col, formula_struct.pack('<d', 1.0), tokens=b'\x1e\x01\x00')
            for row in range(1, 50_001) for col in (0, 1))
        data += biff_fixtures.formula(
            50_001, 0, formula_struct.pack('<d', 1.0), tokens=b'\x1e\x01\x00')
        stream = biff_fixtures.workbook(
            [data], names=['Data'], strings=['金额一', '金额二'])
        source_path = self.work / 'source.et'
        source_path.write_bytes(
            cfb_fixtures.synthetic_cfb({'Workbook': stream}, major=4))
        spec = {'file': 'source.et', 'sheet': 'Data', 'range': 'A1:B50002',
                'header_rows': 1}
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                 'streaming': True, 'sources': {'f': spec},
                 'aggregates': {'total_a': {'op': 'sum', 'column': '金额一'},
                                'total_b': {'op': 'sum', 'column': '金额二'}}}
        code, result = self.invoke(query=query)
        self.assertEqual(code, 0, result)
        source = result['sources']['f']
        self.assertEqual(source['biff_deferred_formulas'], 100_001)
        self.assertEqual(source['formula_caches_used'], 100_001)
        controls = result['reconciliation']['control_totals']
        self.assertEqual(Decimal(controls['total_a']),
                         Decimal(50_001))
        self.assertEqual(Decimal(controls['total_b']), Decimal(50_000))

        spec['formulas'] = 'reject'
        code, rejected = self.invoke(query=query)
        self.assertEqual(code, 1, rejected)
        self.assertEqual(rejected['status'], 'error')
        self.assertIn('Formula rejected at A2', rejected['error'])

    def test_binary_string_and_complex_formula_caches_keep_associations(self):
        """Only direct numeric constants defer; STRING and complex formulas remain parsed."""
        data = biff_fixtures.rec(
            0x00FD, biff_fixtures.cell(0, 0) + formula_struct.pack('<I', 0))
        data += biff_fixtures.formula(
            1, 0, formula_struct.pack('<d', 1.0), tokens=b'\x1e\x01\x00')
        data += biff_fixtures.formula(
            2, 0, biff_fixtures.special(0), tokens=b'\x1e\x01\x00')
        data += biff_fixtures.rec(0x0207, biff_fixtures.string('2'))
        complex_tokens = b'\x1e\x01\x00\x1e\x02\x00\x03'
        data += biff_fixtures.formula(
            3, 0, formula_struct.pack('<d', 9.0), tokens=complex_tokens)
        stream = biff_fixtures.workbook([data], names=['Data'], strings=['金额'])
        source_path = self.work / 'source.et'
        source_path.write_bytes(
            cfb_fixtures.synthetic_cfb({'Workbook': stream}, major=4))
        spec = {'file': 'source.et', 'sheet': 'Data', 'range': 'A1:A4',
                'header_rows': 1}
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                 'streaming': True, 'sources': {'f': spec},
                 'aggregates': {'count': {'op': 'count', 'column': '金额'}}}
        code, result = self.invoke(query=query)
        self.assertEqual(code, 0, result)
        source = result['sources']['f']
        self.assertEqual(source['biff_deferred_formulas'], 1)
        self.assertEqual(source['formula_caches_used'], 3)
        self.assertEqual(result['groups'][0]['values']['count']['raw'], 3)

    def test_binary_missing_formula_cache_fails_closed(self):
        """An unpaired formula STRING cache remains an incomplete selection."""
        data = biff_fixtures.rec(
            0x00FD, biff_fixtures.cell(0, 0) + formula_struct.pack('<I', 0))
        data += biff_fixtures.formula(
            1, 0, biff_fixtures.special(0), tokens=b'\x1e\x01\x00')
        stream = biff_fixtures.workbook([data], names=['Data'], strings=['金额'])
        source_path = self.work / 'source.et'
        source_path.write_bytes(
            cfb_fixtures.synthetic_cfb({'Workbook': stream}, major=4))
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                 'streaming': True,
                 'sources': {'f': {'file': 'source.et', 'sheet': 'Data',
                                   'range': 'A1:A2', 'header_rows': 1}},
                 'aggregates': {'count': {'op': 'count', 'column': '金额'}}}
        code, error = self.invoke(query=query)
        self.assertEqual(code, 1, error)
        self.assertEqual(error['status'], 'error')
        self.assertIn('missing_formula_cache', error['error'])

    def test_binary_formula_duplicate_expression_conflict_is_preserved(self):
        """Equal caches with different deferred tokens remain an ambiguous duplicate."""
        data = biff_fixtures.rec(
            0x00FD, biff_fixtures.cell(0, 0) + formula_struct.pack('<I', 0))
        data += biff_fixtures.formula(
            1, 0, formula_struct.pack('<d', 1.0), tokens=b'\x1e\x01\x00')
        num_token = b'\x1f' + formula_struct.pack('<d', 1.0)
        data += biff_fixtures.formula(
            1, 0, formula_struct.pack('<d', 1.0), tokens=num_token)
        stream = biff_fixtures.workbook([data], names=['Data'], strings=['金额'])
        source_path = self.work / 'source.et'
        source_path.write_bytes(
            cfb_fixtures.synthetic_cfb({'Workbook': stream}, major=4))
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                 'streaming': True,
                 'sources': {'f': {'file': 'source.et', 'sheet': 'Data',
                                   'range': 'A1:A2', 'header_rows': 1}},
                 'aggregates': {'total': {'op': 'sum', 'column': '金额'}}}
        code, result = self.invoke(query=query)
        self.assertEqual(code, 3, result)
        source = result['sources']['f']
        self.assertEqual(source['biff_deferred_formulas'], 2)
        self.assertEqual(source['formula_caches_used'], 0)
        self.assertEqual(source['gap_examples'][0]['reason'],
                         'duplicate_cell_conflict')

    def test_binary_dense_projection(self):
        """A dense 210000-cell sheet must not consume the full-reader cell budget."""
        import struct
        from test_wps_biff8 import cell, rec, workbook
        from test_wps_cfb import synthetic_cfb
        data = b''.join(rec(0x00FD, cell(0, col) + struct.pack('<I', col)) for col in range(2))
        data += b''.join(rec(0x00BD, struct.pack('<HH', row, 0) + struct.pack('<HI', 0, (row%10 << 2)|2)*210 + struct.pack('<H', 209))
                         for row in range(1, 1001))
        data += rec(0x0203, cell(1200, 1) + struct.pack('<d', 999))
        stream = workbook([data], names=['Data'])
        (self.work / 'source.et').write_bytes(synthetic_cfb({'Workbook': stream}, major=4))
        spec = {'file': 'source.et', 'sheet': 'Data', 'range': 'A1:B1001', 'header_rows': 1}
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'streaming': True, 'sources': {'f': spec},
                 'aggregates': {'total': {'op': 'sum', 'column': '金额'}, 'unique': {'op': 'count_distinct', 'column': '金额'}}}
        code, ordinary = self.invoke(query=dict(query, streaming=False))
        self.assertEqual(code, 0, ordinary)
        for spec['range'] in ('A1:B1001', 'A1:HB1001'):
            code, result = self.invoke(query=query)
            self.assertEqual(code, 0, result)
            self.assertEqual(result['groups'], ordinary['groups'])
            self.assertEqual(result['sources']['f']['biff_materialized_cells'], 0)
            self.assertEqual(result['sources']['f']['biff_skipped_records'], 1)
            self.assertEqual({k: v['raw'] for k, v in result['groups'][0]['values'].items()}, {'total': '4500', 'unique': 10})

    def test_binary_merged_groups_and_saved_formula(self):
        """Use actual BIFF merge records and keep formula values on their original path."""
        import struct
        from test_wps_biff8 import cell, formula, rec, workbook
        from test_wps_cfb import synthetic_cfb
        data = b''.join(rec(0x00FD, cell(row, col) + struct.pack('<I', index))
                        for index, (row, col) in enumerate(((0, 0), (0, 1), (1, 1), (1, 2), (2, 0), (2, 2), (3, 2))))
        data += rec(0x0203, cell(2, 1)+struct.pack('<d', 5.5)) + formula(3, 1, struct.pack('<d', 4.5))
        data += rec(0x00E5, struct.pack('<H', 3)+b''.join(struct.pack('<4H', *span) for span in ((0, 1, 0, 0), (0, 0, 1, 2), (2, 3, 0, 0))))
        stream = workbook([data], names=['Data'], strings=['部门', '贷款', '金额', '客户', '甲', '001', '001'])
        (self.work / 'source.et').write_bytes(synthetic_cfb({'Workbook': stream}))
        spec = {'file': 'source.et', 'sheet': 'Data', 'range': 'A1:C4', 'header_rows': '1:2', 'fill_merged': ['部门']}
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'streaming': True, 'sources': {'f': spec}, 'group_by': ['部门'],
                 'aggregates': {'total': {'op': 'sum', 'column': '贷款 / 金额'}, 'unique': {'op': 'count_distinct', 'column': '贷款 / 客户'}}}
        code, result = self.invoke(query=query)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['sources']['f']['inherited_cells'], 1)
        self.assertEqual(result['sources']['f']['formula_caches_used'], 1)
        self.assertEqual(len(result['groups']), 1)
        self.assertEqual(result['groups'][0]['values']['unique']['raw'], 1)
        self.assertEqual(result['groups'][0]['values']['total']['raw'], '10.0')

    def test_capabilities_use_engine_enumerations(self):
        code, result = self.invoke('--capabilities')
        self.assertEqual(code, 0, result)
        self.assertEqual(result['interface_version'], 1)
        self.assertTrue(result['supports_xml_recovery'])
        self.assertEqual({name: result[name] for name in operation_capabilities()}, operation_capabilities())

    def test_lookup_from_another_et_workbook(self):
        self.write_book(sheet_bytes())
        dimensions = (f'<worksheet xmlns="{T}"><sheetData>'
                      '<row r="1"><c r="A1" t="inlineStr"><is><t>编号</t></is></c>'
                      '<c r="B1" t="inlineStr"><is><t>地区</t></is></c></row>'
                      '<row r="2"><c r="A2" t="inlineStr"><is><t>001</t></is></c>'
                      '<c r="B2" t="inlineStr"><is><t>华东</t></is></c></row>'
                      '</sheetData></worksheet>')
        self.write_book(dimensions.encode(), 'regions.et')
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                 'sources': {'f': {'file': 'source.et', 'sheet': 'Data', 'range': 'A1:B3', 'header_rows': 1},
                             'r': {'file': 'regions.et', 'sheet': 'Data', 'range': 'A1:B2', 'header_rows': 1}},
                 'lookups': [{'source': 'r', 'on': [{'left': '编号', 'right': '编号'}],
                              'cardinality': 'many_to_one', 'select': {'地区': '地区'}}],
                 'group_by': ['地区'], 'aggregates': {'合计': {'op': 'sum', 'column': '金额'}}}
        code, result = self.invoke(query=query)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['groups'][0]['key'], {'地区': '华东'})
        self.assertEqual(result['groups'][0]['values']['合计']['raw'], '0.2')
        self.assertEqual(result['lookups'][0]['unmatched_rows'], 0)
        self.write_book(dimensions.replace('<t>001</t>', '<t>999</t>').encode(), 'regions.et')
        code, result = self.invoke(query=query)
        self.assertEqual(code, 1, result)
        details = result['diagnostics']
        self.assertEqual(details['lookup_source'], 'r')
        self.assertEqual(details['unmatched_row_count'], 2)
        self.assertEqual(details['sample_unmatched_keys'], [['001']])
        self.assertEqual(details['sample_unmatched_row_numbers'], [2])
        self.assertFalse(details['sample_truncated'])

    def lookup_query(self, facts, dimensions, *, cardinality='many_to_one'):
        sources = {}
        for alias, header, codes in (('f', 5, facts), ('d', 8, dimensions)):
            height = header + len(codes)
            header_xml = (f'<row r="{header}"><c r="A{header}" t="inlineStr"><is><t>Code</t></is></c>'
                          f'<c r="B{header}" t="inlineStr"><is><t>Value</t></is></c></row>')
            rows = [header_xml]
            for number, value in enumerate(codes, header + 1):
                cell = f'<c r="A{number}" t="inlineStr"><is><t>{escape(value)}</t></is></c>' if value is not None else ''
                rows.append(f'<row r="{number}">{cell}<c r="B{number}"><v>1</v></c></row>')
            name = alias + '.et'
            self.write_book(f'<worksheet xmlns="{T}"><sheetData>{"".join(rows)}</sheetData></worksheet>'.encode(), name)
            sources[alias] = {'file': name, 'sheet': 'Data', 'range': f'A{header}:B{height}', 'header_rows': header}
        return {'schema_version': 'tabular_compute_v1', 'sources': sources, 'from': 'f',
                'aggregates': {'rows': {'op': 'count'}},
                'lookups': [{'source': 'd', 'on': [{'left': 'Code', 'right': 'Code'}],
                             'select': {'Group': 'Value'}, 'cardinality': cardinality}]}

    def test_duplicate_lookup_keys_report_truncated_physical_rows(self):
        secret = '/private/host/et-key'
        keys = [secret, secret] + [f'{number:04}' for number in range(1, 12) for _ in range(2)]
        code, error = self.invoke(query=self.lookup_query(['0001'], keys))
        self.assertEqual(code, 1, error)
        self.assertIn('Duplicate right-side lookup key', error['error'])
        self.assertNotIn(secret, json.dumps(error))
        self.assertEqual(error['diagnostics'], {
            'lookup_index': 0, 'lookup_source': 'd', 'side': 'right',
            'duplicate_key_count': 12, 'duplicate_row_count': 24,
            'sample_duplicate_keys': [['<redacted>'], *[[f'{n:04}'] for n in range(1, 10)]],
            'sample_duplicate_row_numbers': [[row, row + 1] for row in range(9, 29, 2)], 'sample_truncated': True,
        })
        query = self.lookup_query(['0001', '0002', '0001'], ['0001', '0002'], cardinality='one_to_one')
        code, error = self.invoke(query=query)
        self.assertEqual(code, 1, error)
        self.assertIn('cardinality="many_to_one"', error['error'])
        self.assertEqual(error['diagnostics'], {
            'lookup_index': 0, 'lookup_source': 'd', 'side': 'left',
            'duplicate_key_count': 1, 'duplicate_row_count': 2, 'sample_duplicate_keys': [['0001']],
            'sample_duplicate_row_numbers': [[6, 8]], 'sample_truncated': False,
        })

    def test_blank_lookup_keys_report_full_counts_and_bounded_physical_rows(self):
        blanks = [None, ''] * 6
        for side, first_row in (('left', 6), ('right', 9)):
            with self.subTest(side=side):
                query = self.lookup_query(blanks if side == 'left' else ['0001'],
                                          blanks if side == 'right' else ['0001'])
                code, error = self.invoke(query=query)
                self.assertEqual(code, 1, error)
                self.assertIn(f'Lookup keys may not be blank on the {side} side', error['error'])
                self.assertEqual(error['diagnostics'], {
                    'lookup_index': 0, 'lookup_source': 'd', 'side': side, 'blank_row_count': 12,
                    'sample_blank_row_numbers': list(range(first_row, first_row + 10)), 'sample_truncated': True,
                })

    def test_only_value_relevant_source_defects_block_handoff(self):
        sheet = sheet_bytes(count=1)
        self.write_book(sheet, retain_rich_string=True)
        code, result = self.invoke(count=1)
        self.assertEqual(code, 0, result)
        evidence = result['sources']['f']
        self.assertEqual(evidence['source_status'], 'partial')
        self.assertEqual(evidence['unavailable'], {})
        self.assertIn('rich_string_formatting_not_applied', json.dumps(evidence))
        for stored, expected, missing in ((b'<f>1/10</f><v>0.1</v>', 0, {}), (b'<f>1/10</f>', 3, {'missing_cache': 1})):
            with self.subTest(stored=stored):
                self.write_book(sheet.replace(b'<v>0.1</v>', stored))
                code, result = self.invoke(count=1)
                self.assertEqual(code, expected, result)
                evidence = result['sources']['f']
                self.assertEqual(evidence['unavailable'], missing)
                self.assertEqual(evidence['formula_caches_used'], int(not missing))

    @unittest.skipUnless(optional_etree(), 'Optional lxml is unavailable')
    def test_recovery_is_partial_and_dtd_remains_forbidden(self):
        source = sheet_bytes(suffix='</sheetData>')
        self.write_book(source)
        strict, output = self.invoke()
        self.assertEqual(strict, 0, output)
        evidence = output['sources']['f']
        self.assertTrue(evidence['source_partial'])
        self.assertFalse(evidence['omissions_affect_cell_values'])
        self.assertEqual(evidence['recovery_summary']['actions'], {'xml_root_closed': 1})
        self.assertEqual(output['by_key']['["001"]']['values']['合计']['raw'], '0.2')
        recovered, output = self.invoke('--recover-xml')
        self.assertEqual(recovered, 3, output)
        self.assertEqual(output['by_key']['["001"]']['values']['合计']['raw'], '0.2')
        self.assertIn('worksheet_xml_recovered_partial', json.dumps(output))
        self.write_book(source + b'<!DOCTYPE worksheet [<!ENTITY unsafe "text">]>')
        rejected, output = self.invoke('--recover-xml')
        self.assertEqual(rejected, 1, output)


if __name__ == '__main__':
    unittest.main()
