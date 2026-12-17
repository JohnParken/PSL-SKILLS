"""Focused coverage for bounded multi-scalar OOXML recovery."""
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zipfile
from xml.parsers import expat

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wps_ooxml_sheet import read_bytes


T = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
P = 'http://schemas.openxmlformats.org/package/2006/relationships'
C = 'http://schemas.openxmlformats.org/package/2006/content-types'
BOOK_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'
SHEET_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml'
SST_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml'


def package(sheet_xml, shared_strings=None):
    """Build a small isolated OOXML package in memory."""
    shared_override = ''
    shared_relationship = ''
    if shared_strings is not None:
        shared_override = (f'<Override PartName="/xl/sharedStrings.xml" '
                           f'ContentType="{SST_TYPE}"/>')
        shared_relationship = (f'<Relationship Id="strings" Type="{R}/sharedStrings" '
                              'Target="sharedStrings.xml"/>')
    parts = {
        '[Content_Types].xml': (
            f'<Types xmlns="{C}"><Override PartName="/xl/workbook.xml" '
            f'ContentType="{BOOK_TYPE}"/><Override PartName="/xl/worksheets/sheet1.xml" '
            f'ContentType="{SHEET_TYPE}"/>{shared_override}</Types>'),
        '_rels/.rels': (
            f'<Relationships xmlns="{P}"><Relationship Id="root" '
            f'Type="{R}/officeDocument" Target="xl/workbook.xml"/></Relationships>'),
        'xl/workbook.xml': (
            f'<workbook xmlns="{T}" xmlns:r="{R}"><sheets><sheet name="Data" '
            'sheetId="1" r:id="sheet"/></sheets></workbook>'),
        'xl/_rels/workbook.xml.rels': (
            f'<Relationships xmlns="{P}"><Relationship Id="sheet" Type="{R}/worksheet" '
            f'Target="worksheets/sheet1.xml"/>{shared_relationship}</Relationships>'),
        'xl/worksheets/sheet1.xml': sheet_xml,
    }
    if shared_strings is not None:
        parts['xl/sharedStrings.xml'] = shared_strings
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, value in parts.items():
            archive.writestr(name, value.encode('utf-8'))
    return output.getvalue()


def worksheet(rows):
    return f'<worksheet xmlns="{T}"><sheetData>{rows}</sheetData></worksheet>'


def cells(value):
    return value['sheets'][0]['cells']


def issue(value, code):
    return next(item for item in value.get('issues', []) if item['code'] == code)


@unittest.skipIf(expat.version_info < (2, 6, 0), 'OOXML requires Expat >=2.6')
class MultipleScalarRecoveryTests(unittest.TestCase):
    def test_multiple_bad_cells_keep_addresses_formula_and_later_row_values(self):
        rows = (
            '<row r="1"><c r="A1"><v>7</v></c><c r="B1"><v>x\x01</v></c></row>'
            '<row r="2"><c r="C2"><f>SUM(A1:A1)</f><v>x\x02</v></c>'
            '<c r="D2" t="str"><v>北京</v></c></row>')
        value = read_bytes(package(worksheet(rows)))
        found = cells(value)

        self.assertEqual(found['A1']['value'], 7)
        self.assertNotIn('B1', found)
        self.assertEqual(found['C2']['cache_status'], 'missing')
        self.assertIsNone(found['C2']['value'])
        self.assertEqual(found['C2']['formula']['text'], 'SUM(A1:A1)')
        self.assertEqual(found['D2']['value'], '北京')
        recovery = issue(value, 'worksheet_xml_recovered_partial')
        self.assertEqual(recovery['method'], 'xml_scalars_isolated')
        self.assertEqual(recovery['lost_cells'], 'B1,C2')
        self.assertEqual(value['recovery_summary']['actions'],
                         {'formula_without_cache': 1, 'xml_scalars_isolated': 1})
        self.assertTrue(value['omissions_affect_cell_values'])

    def test_multiple_bad_shared_strings_keep_original_indexes(self):
        shared = (f'<sst xmlns="{T}"><si><t>zero</t></si><si><t>x\x01</t></si>'
                  '<si><t>two</t></si><si><t>y\x02</t></si>'
                  '<si><t>four</t></si><si><t>five</t></si></sst>')
        row = ('<row r="1"><c r="A1" t="s"><v>0</v></c>'
               '<c r="B1" t="s"><f>1+1</f><v>1</v></c>'
               '<c r="C1" t="s"><v>2</v></c><c r="D1" t="s"><v>3</v></c>'
               '<c r="E1" t="s"><v>4</v></c><c r="F1" t="s"><v>5</v></c></row>')
        value = read_bytes(package(worksheet(row), shared))
        found = cells(value)

        self.assertEqual(found['A1']['value'], 'zero')
        self.assertEqual(found['B1']['cache_status'], 'missing')
        self.assertEqual(found['B1']['formula']['text'], '1+1')
        self.assertEqual(found['B1']['unresolved_sst_index'], 1)
        self.assertEqual(found['C1']['value'], 'two')
        self.assertEqual(found['C1']['sst_index'], 2)
        self.assertNotIn('D1', found)
        self.assertEqual(found['E1']['value'], 'four')
        self.assertEqual(found['E1']['sst_index'], 4)
        self.assertEqual(found['F1']['value'], 'five')
        self.assertEqual(found['F1']['sst_index'], 5)
        recovery = issue(value, 'shared_strings_recovered_partial')
        self.assertEqual(recovery['method'], 'xml_scalars_isolated')
        self.assertEqual(recovery['lost_sst_indexes'], '1,3')

    def test_first_bad_cell_and_sst_entry_can_recover_without_prefix(self):
        row = ('<row r="1"><c r="A1"><v>x\x01</v></c>'
               '<c r="B1"><f>1+1</f><v>y\x02</v></c>'
               '<c r="C1" t="str"><v>later</v></c></row>')
        value = read_bytes(package(worksheet(row)))
        found = cells(value)
        self.assertNotIn('A1', found)
        self.assertEqual(found['B1']['cache_status'], 'missing')
        self.assertEqual(found['B1']['formula']['text'], '1+1')
        self.assertEqual(found['C1']['value'], 'later')
        self.assertEqual(issue(value, 'worksheet_xml_recovered_partial')['lost_cells'],
                         'A1,B1')

        shared = (f'<sst xmlns="{T}"><si><t>x\x01</t></si>'
                  '<si><t>y\x02</t></si><si><t>later</t></si></sst>')
        row = ('<row r="1"><c r="A1" t="s"><v>0</v></c>'
               '<c r="B1" t="s"><f>1+1</f><v>1</v></c>'
               '<c r="C1" t="s"><v>2</v></c></row>')
        value = read_bytes(package(worksheet(row), shared))
        found = cells(value)
        self.assertNotIn('A1', found)
        self.assertEqual(found['B1']['cache_status'], 'missing')
        self.assertEqual(found['B1']['unresolved_sst_index'], 1)
        self.assertEqual(found['C1']['value'], 'later')
        self.assertEqual(found['C1']['sst_index'], 2)
        self.assertEqual(issue(value, 'shared_strings_recovered_partial')['lost_sst_indexes'],
                         '0,1')

    def test_more_than_eight_bad_scalars_falls_back_before_first_loss(self):
        cells_xml = '<c r="A1"><v>7</v></c>'
        for column in 'BCDEFGHIJ':
            cells_xml += f'<c r="{column}1"><v>x\x01</v></c>'
        cells_xml += '<c r="K1"><v>99</v></c>'
        value = read_bytes(package(worksheet(
            f'<row r="1">{cells_xml}</row>')))

        self.assertEqual(list(cells(value)), ['A1'])
        self.assertEqual(value['recovery_summary']['actions'],
                         {'xml_complete_prefix': 1})
        self.assertEqual(issue(value, 'worksheet_xml_recovered_partial')['method'],
                         'xml_complete_prefix')
        self.assertEqual(value['cell_value_coverage'],
                         'unverified_due_to_best_effort_salvage')

    def test_reparse_byte_limit_preserves_original_prefix_fallback(self):
        rows = ('<row r="1"><c r="A1"><v>7</v></c>'
                '<c r="B1"><v>x\x01</v></c><c r="C1"><v>y\x02</v></c>'
                '<c r="D1"><v>99</v></c></row>')
        raw = worksheet(rows).encode('utf-8')
        with patch('et_xml_recovery.MAX_REPARSE_BYTES', 3 * len(raw)):
            value = read_bytes(package(raw.decode('utf-8')))

        self.assertEqual(list(cells(value)), ['A1'])
        self.assertEqual(value['recovery_summary']['actions'],
                         {'xml_complete_prefix': 1})
        self.assertEqual(issue(value, 'worksheet_xml_recovered_partial')['method'],
                         'xml_complete_prefix')

    def test_single_bad_scalar_keeps_legacy_action(self):
        row = '<row r="1"><c r="A1"><v>x\x01</v></c><c r="B1"><v>2</v></c></row>'
        value = read_bytes(package(worksheet(row)))

        self.assertNotIn('A1', cells(value))
        self.assertEqual(cells(value)['B1']['value'], 2)
        self.assertEqual(value['recovery_summary']['actions'],
                         {'xml_scalar_isolated': 1})

    def test_invalid_attributes_formula_text_and_structure_are_not_isolated(self):
        bad_cells = (
            '<c r="B1\x01"><v>2</v></c>',
            '<c r="B1"><f>1+\x01</f><v>2</v></c>',
            '<c r="B1"><v><x>2\x01</v></c>',
        )
        for bad_cell in bad_cells:
            with self.subTest(bad_cell=bad_cell):
                row = ('<row r="1"><c r="A1"><v>7</v></c>' + bad_cell +
                       '<c r="C1"><v>9</v></c></row>')
                value = read_bytes(package(worksheet(row)))
                self.assertEqual(list(cells(value)), ['A1'])
                self.assertEqual(value['recovery_summary']['actions'],
                                 {'xml_complete_prefix': 1})
                self.assertEqual(issue(value, 'worksheet_xml_recovered_partial')['method'],
                                 'xml_complete_prefix')


if __name__ == '__main__':
    unittest.main()
