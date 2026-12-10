#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Focused regressions for worksheet and drawing read fidelity."""
from io import BytesIO
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from tl_content import MAX_DV_PER_SHEET, _extract_xml_data_validations, extract_workbook_content
from tl_ooxml_charts import _DrawingExtractor
from xlsx_xml import parse_xml

MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
DRAWING = 'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing'
TEXT = 'http://schemas.openxmlformats.org/drawingml/2006/main'
MC = 'http://schemas.openxmlformats.org/markup-compatibility/2006'
A14 = 'http://schemas.microsoft.com/office/drawing/2010/main'


def _workbook_with_validations(rules):
    import openpyxl

    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = 'Inputs'
    worksheet['A1'] = 'value'
    source = BytesIO()
    workbook.save(source)
    workbook.close()

    output = BytesIO()
    with ZipFile(BytesIO(source.getvalue())) as original, ZipFile(output, 'w', ZIP_DEFLATED) as updated:
        for info in original.infolist():
            raw = original.read(info.filename)
            if info.filename == 'xl/worksheets/sheet1.xml':
                root = ET.fromstring(raw)
                container = ET.Element(f'{{{MAIN}}}dataValidations', {'count': str(len(rules))})
                for rule in rules:
                    attrs = {key: value for key, value in rule.items() if key not in ('formula1', 'formula2')}
                    validation = ET.SubElement(container, f'{{{MAIN}}}dataValidation', attrs)
                    for formula_name in ('formula1', 'formula2'):
                        if formula_name in rule:
                            formula = ET.SubElement(validation, f'{{{MAIN}}}{formula_name}')
                            formula.text = rule[formula_name]
                root.append(container)
                raw = ET.tostring(root, encoding='utf-8', xml_declaration=True)
            updated.writestr(info, raw)
    return output.getvalue()


def _shape_anchor(text, name='Textbox'):
    return (
        f'<xdr:twoCellAnchor>'
        f'<xdr:from><xdr:col>0</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>4</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>'
        f'<xdr:to><xdr:col>2</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>6</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:to>'
        f'<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="1" name="{name}"/><xdr:cNvSpPr txBox="1"/></xdr:nvSpPr>'
        f'<xdr:spPr/><xdr:txBody><a:bodyPr/><a:p><a:r><a:t>{text}</a:t></a:r></a:p></xdr:txBody></xdr:sp>'
        f'<xdr:clientData/></xdr:twoCellAnchor>'
    )


def _extract_drawing_fragment(content):
    parts = {
        'xl/worksheets/sheet1.xml': (
            f'<worksheet xmlns="{MAIN}" xmlns:r="{REL}"><drawing r:id="rId1"/></worksheet>'
        ).encode(),
        'xl/worksheets/_rels/sheet1.xml.rels': (
            f'<Relationships xmlns="{PKG_REL}"><Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing" '
            'Target="../drawings/drawing1.xml"/></Relationships>'
        ).encode(),
        'xl/drawings/drawing1.xml': (
            f'<xdr:wsDr xmlns:xdr="{DRAWING}" xmlns:a="{TEXT}" xmlns:mc="{MC}" xmlns:a14="{A14}">'
            f'{content}</xdr:wsDr>'
        ).encode(),
    }
    issues = []
    extractor = _DrawingExtractor(parts, issues)
    charts, textboxes, images = extractor.extract_sheet('Inputs', 'xl/worksheets/sheet1.xml')
    return charts, textboxes, images, issues


def _cached_node(value, *, declared=1):
    return parse_xml((
        f'<c:numRef xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart">'
        f'<c:f>Inputs!$A$1:$A${declared}</c:f><c:numCache><c:ptCount val="{declared}"/>'
        f'<c:pt idx="0"><c:v>{value}</c:v></c:pt></c:numCache></c:numRef>'
    ).encode())


class TlXlsxReadFidelityTests(unittest.TestCase):
    def test_data_validations_use_original_xml_and_allow_blank_values(self):
        data = _workbook_with_validations([
            {'sqref': 'B2 A1', 'type': 'list', 'allowBlank': '0', 'formula1': '"Y,N"'},
            {'sqref': 'C1', 'type': 'whole', 'allowBlank': '1', 'operator': 'between',
             'formula1': '1', 'formula2': '5'},
            {'sqref': 'D1', 'type': 'list', 'allowBlank': 'false'},
            {'sqref': 'E1', 'type': 'list', 'allowBlank': 'true'},
            {'sqref': 'F1', 'type': 'list'},
            {'sqref': 'G1', 'type': 'list', 'allowBlank': 'invalid'},
        ])

        result = extract_workbook_content(data, 'validations.xlsx')
        validations = result['sheets'][0]['data_validations']

        self.assertEqual([item['sqref'] for item in validations], ['A1 B2', 'C1', 'D1', 'E1', 'F1', 'G1'])
        self.assertEqual([item.get('allow_blank') for item in validations], [False, True, False, True, False, None])
        self.assertEqual(validations[0]['formula1'], '"Y,N"')
        self.assertEqual(validations[1]['formula2'], '5')
        self.assertEqual(result['status'], 'partial')
        issue = next(item for item in result['issues'] if item['code'] == 'data_validation_allow_blank_invalid')
        self.assertEqual(issue['count'], 1)

    def test_data_validation_count_is_bounded(self):
        rules = [f'<dataValidation sqref="A{index}" type="whole"/>' for index in range(1, MAX_DV_PER_SHEET + 2)]
        worksheet = (
            f'<worksheet xmlns="{MAIN}"><dataValidations>{"".join(rules)}</dataValidations></worksheet>'
        ).encode()
        issues = []
        output = _extract_xml_data_validations(
            SimpleNamespace(parts={'xl/worksheets/sheet1.xml': worksheet},
                            sheets={'Inputs': 'xl/worksheets/sheet1.xml'}),
            ['Inputs'], issues,
        )
        self.assertEqual(len(output['Inputs']), MAX_DV_PER_SHEET)
        self.assertEqual([item['sqref'] for item in output['Inputs'][:2]], ['A1', 'A2'])
        self.assertEqual([item['code'] for item in issues], ['data_validation_limit_reached'])

    def test_alternate_content_selects_one_supported_choice_and_reuses_anchor_handling(self):
        content = (
            '<mc:AlternateContent>'
            f'<mc:Choice Requires="a14">{_shape_anchor("Chosen", "Choice")}</mc:Choice>'
            f'<mc:Fallback>{_shape_anchor("Fallback", "Fallback")}</mc:Fallback>'
            '</mc:AlternateContent>'
        )
        charts, textboxes, images, issues = _extract_drawing_fragment(content)
        self.assertEqual(charts, [])
        self.assertEqual(images, [])
        self.assertEqual([item['text'] for item in textboxes], ['Chosen'])
        self.assertEqual(textboxes[0]['name'], 'Choice')
        self.assertEqual(textboxes[0]['anchor_cell'], 'A5')
        self.assertEqual(issues, [])

        aliased = (
            '<mc:AlternateContent>'
            f'<mc:Choice Requires="drawing2010" xmlns:drawing2010="{A14}">'
            f'{_shape_anchor("Aliased choice")}</mc:Choice>'
            '<mc:Fallback/>'
            '</mc:AlternateContent>'
        )
        _, textboxes, _, issues = _extract_drawing_fragment(aliased)
        self.assertEqual([item['text'] for item in textboxes], ['Aliased choice'])
        self.assertEqual(issues, [])

    def test_unknown_or_malformed_alternate_content_remains_partial(self):
        unknown = (
            '<mc:AlternateContent>'
            f'<mc:Choice Requires="x15">{_shape_anchor("Unknown")}</mc:Choice>'
            f'<mc:Fallback>{_shape_anchor("Readable fallback")}</mc:Fallback>'
            '</mc:AlternateContent>'
        )
        _, textboxes, _, issues = _extract_drawing_fragment(unknown)
        self.assertEqual([item['text'] for item in textboxes], ['Readable fallback'])
        self.assertEqual([item['code'] for item in issues], ['chart_alternate_content_not_read'])

        fake_binding = (
            '<mc:AlternateContent>'
            f'<mc:Choice Requires="a14" xmlns:a14="urn:not-drawingml">'
            f'{_shape_anchor("Wrong namespace")}</mc:Choice>'
            f'<mc:Fallback>{_shape_anchor("Namespace fallback")}</mc:Fallback>'
            '</mc:AlternateContent>'
        )
        _, textboxes, _, issues = _extract_drawing_fragment(fake_binding)
        self.assertEqual([item['text'] for item in textboxes], ['Namespace fallback'])
        self.assertEqual([item['code'] for item in issues], ['chart_alternate_content_not_read'])

        malformed = (
            '<mc:AlternateContent><mc:Choice>'
            f'{_shape_anchor("Unselected")}</mc:Choice><mc:Fallback/></mc:AlternateContent>'
        )
        _, textboxes, _, issues = _extract_drawing_fragment(malformed)
        self.assertEqual(textboxes, [])
        self.assertEqual([item['code'] for item in issues], ['chart_alternate_content_not_read'])

    def test_numeric_cache_recognizes_saved_errors_and_keeps_other_failures_partial(self):
        issues = []
        extractor = _DrawingExtractor({}, issues)
        saved_error = extractor._cached(_cached_node('#N/A'), 'Inputs')
        self.assertEqual(saved_error['points'][0], {
            'index': 0, 'value': '#N/A', 'numeric_status': 'saved_error',
        })
        self.assertEqual(saved_error['cache_status'], 'unverified_saved_cache')
        self.assertEqual(issues, [])

        invalid = extractor._cached(_cached_node('not-a-number'), 'Inputs')
        self.assertEqual(invalid['points'][0]['numeric_status'], 'invalid_saved_number')
        self.assertEqual(invalid['cache_status'], 'incomplete')
        self.assertTrue(any(issue['code'] == 'chart_numeric_point_invalid' for issue in issues))

        incomplete_issues = []
        incomplete = _DrawingExtractor({}, incomplete_issues)._cached(
            _cached_node('1', declared=2), 'Inputs'
        )
        self.assertEqual(incomplete['cache_status'], 'incomplete')
        self.assertTrue(any(issue['code'] == 'chart_cache_incomplete' for issue in incomplete_issues))


if __name__ == '__main__':
    unittest.main()
