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
        results = []
        for standard in (True, False):
            seen = []
            if standard:
                with patch('wps_ooxml_lxml.optional_etree', return_value=None):
                    worksheet_rows(source, lambda row: seen.append(row.get('r')))
            else:
                worksheet_rows(source, lambda row: seen.append(row.get('r')))
            results.append(seen)
        fallback, accelerated = results
        self.assertEqual(fallback, accelerated)
        self.assertEqual(len(results[0]), 5001)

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
        self.assertEqual(strict, 1, output)
        recovered, output = self.invoke('--recover-xml')
        self.assertEqual(recovered, 3, output)
        self.assertEqual(output['by_key']['["001"]']['values']['合计']['raw'], '0.2')
        self.assertIn('worksheet_xml_recovered_partial', json.dumps(output))
        self.write_book(source + b'<!DOCTYPE worksheet [<!ENTITY unsafe "text">]>')
        rejected, output = self.invoke('--recover-xml')
        self.assertEqual(rejected, 1, output)


if __name__ == '__main__':
    unittest.main()
