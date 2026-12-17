"""Exercise the ET CLI on bounded synthetic worksheet packages."""
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape
from zipfile import ZipFile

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
