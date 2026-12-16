"""Synthetic DrawingML shape-text coverage for referenced ET workbook drawings."""
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from et_ooxml_charts import ChartContent
from read_et import read_bytes
from test_et_visible_content import CHART
from test_wps_ooxml_sheet import P, R, package
from wps_ooxml import IssueLog, XmlBudget, fromstring, relationships

D = 'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
C = 'http://schemas.openxmlformats.org/drawingml/2006/chart'


def shape(text, object_id=7, name='说明框', hidden=False, extra=''):
    hidden_attr = ' hidden="1"' if hidden else ''
    return (
        f'<x:sp><x:nvSpPr><x:cNvPr id="{object_id}" name="{name}"{hidden_attr}/>'
        '<x:cNvSpPr/><x:nvPr/></x:nvSpPr><x:spPr/>'
        f'<x:txBody><a:bodyPr/><a:lstStyle/>{text}</x:txBody>{extra}</x:sp>'
    )


def anchor(content, row=4, column=2, kind='twoCellAnchor'):
    return (
        f'<x:{kind}><x:from><x:col>{column}</x:col><x:row>{row}</x:row></x:from>'
        f'{content}</x:{kind}>'
    )


def drawing_package(drawing, drawing_relationships='', chart=False):
    extras = {
        'xl/worksheets/_rels/sheet1.xml.rels': (
            f'<Relationships xmlns="{P}"><Relationship Id="d1" '
            f'Type="{R}/drawing" Target="../drawings/drawing1.xml"/></Relationships>'),
        'xl/drawings/drawing1.xml': drawing,
        'xl/drawings/_rels/drawing1.xml.rels': (
            f'<Relationships xmlns="{P}">{drawing_relationships}</Relationships>'),
    }
    if chart:
        extras['xl/charts/chart1.xml'] = CHART
    return package(sheet_extra='<drawing r:id="d1"/>', extra_parts=extras)


def workbook_result(raw):
    return read_bytes(raw, profile='content')


def drawing_xml(anchors):
    return f'<x:wsDr xmlns:x="{D}" xmlns:a="{A}" xmlns:c="{C}" xmlns:r="{R}">{anchors}</x:wsDr>'


class OoxmlShapeTextTests(unittest.TestCase):
    def test_chinese_rich_runs_breaks_paragraphs_and_anchor(self):
        body = (
            '<a:p><a:r><a:rPr lang="zh-CN"/><a:t>经营</a:t></a:r>'
            '<a:br/><a:r><a:t>成果</a:t></a:r></a:p>'
            '<a:p><a:r><a:t>已归档</a:t></a:r></a:p>'
        )
        raw = drawing_package(drawing_xml(anchor(shape(body))))
        result = workbook_result(raw)
        self.assertIn(result['status'], ('ok', 'partial'))
        box = result['sheets'][0]['text_boxes'][0]
        self.assertEqual(box['text'], '经营\n成果\n已归档')
        self.assertEqual(box['anchor_cell'], 'C5')
        self.assertEqual(box['source'], {
            'part': 'xl/drawings/drawing1.xml', 'object_id': 7})
        self.assertEqual(box['name'], '说明框')

    def test_hidden_shapes_and_hidden_group_children_are_omitted(self):
        text = '<a:p><a:r><a:t>保密</a:t></a:r></a:p>'
        hidden_shape = shape(text, object_id=8, hidden=True)
        group = (
            '<x:grpSp><x:nvGrpSpPr><x:cNvPr id="9" name="隐藏组" hidden="true"/>'
            '<x:cNvGrpSpPr/><x:nvPr/></x:nvGrpSpPr><x:grpSpPr/>'
            f'{shape(text, object_id=10)}</x:grpSp>'
        )
        visible = shape('<a:p><a:r><a:t>公开</a:t></a:r></a:p>', object_id=11)
        raw = drawing_package(drawing_xml(anchor(hidden_shape + group + visible)))
        result = workbook_result(raw)
        self.assertEqual([box['text'] for box in result['sheets'][0]['text_boxes']], ['公开'])
        self.assertIn('hidden_drawing_text_omitted', {item['code'] for item in result['issues']})

    def test_shape_text_does_not_read_chart_title_or_emit_chart_gap(self):
        text = '<a:p><a:r><a:t>说明文字</a:t></a:r></a:p>'
        shape_anchor = anchor(shape(text))
        chart_anchor = (
            '<x:absoluteAnchor><x:pos x="0" y="0"/><x:ext cx="1" cy="1"/>'
            '<x:graphicFrame><x:nvGraphicFramePr><x:cNvPr id="1" name="Chart 1"/>'
            f'</x:nvGraphicFramePr><x:xfrm/><c:chart r:id="c1"/></x:graphicFrame>'
            '</x:absoluteAnchor>')
        rel = f'<Relationship Id="c1" Type="{R}/chart" Target="../charts/chart1.xml"/>'
        raw = drawing_package(drawing_xml(shape_anchor + chart_anchor), rel, chart=True)
        result = workbook_result(raw)
        self.assertEqual(len(result['sheets'][0]['charts']), 1)
        self.assertEqual(len(result['sheets'][0]['text_boxes']), 1)
        self.assertEqual(result['sheets'][0]['text_boxes'][0]['text'], '说明文字')
        self.assertNotIn('收入', result['sheets'][0]['text_boxes'][0]['text'])
        self.assertNotIn('chart_relationship_not_followed',
                         {item['code'] for item in result['issues']})
        self.assertNotIn('drawing_text_anchor_not_resolved',
                         {item['code'] for item in result['issues']})

    def test_shape_level_formula_link_and_drawing_fields_are_not_extracted(self):
        linked = shape(
            '<a:p><a:r><a:t>链接缓存</a:t></a:r></a:p>',
            object_id=13, extra='<x:extLst><x:ext formula="Data!A1"/></x:extLst>')
        field = shape(
            '<a:p><a:fld id="f1" type="sheet"><a:rPr/><a:t>字段缓存</a:t></a:fld></a:p>',
            object_id=14)
        raw = drawing_package(drawing_xml(anchor(linked + field)))
        result = workbook_result(raw)
        self.assertNotIn('text_boxes', result['sheets'][0])
        codes = {item['code'] for item in result['issues']}
        self.assertIn('drawing_text_formula_link_not_read', codes)
        self.assertIn('drawing_text_field_not_read', codes)
        self.assertNotIn('链接缓存', str(result['sheets'][0]))
        self.assertNotIn('字段缓存', str(result['sheets'][0]))

    def test_empty_boxes_are_skipped_and_invalid_anchor_is_not_inferred(self):
        empty = shape('<a:p><a:pPr algn="ctr"/></a:p>', object_id=15)
        whitespace = shape('<a:p><a:r><a:t>   </a:t></a:r></a:p>', object_id=16)
        raw = drawing_package(drawing_xml(anchor(empty + whitespace)))
        result = workbook_result(raw)
        self.assertNotIn('text_boxes', result['sheets'][0])
        self.assertNotIn('drawing_text_anchor_not_resolved',
                         {item['code'] for item in result['issues']})

        visible = shape('<a:p><a:r><a:t>公开</a:t></a:r></a:p>', object_id=18)
        raw = drawing_package(drawing_xml(anchor(empty + whitespace + visible)))
        with patch('et_ooxml_shapes.MAX_TOTAL_TEXT_CHARS', 2):
            result = workbook_result(raw)
        self.assertEqual([box['text'] for box in result['sheets'][0]['text_boxes']], ['公开'])

        visible = shape('<a:p><a:r><a:t>需定位</a:t></a:r></a:p>', object_id=17)
        raw = drawing_package(drawing_xml(anchor(visible, row=1048576, column=1)))
        result = workbook_result(raw)
        self.assertEqual(result['sheets'][0]['text_boxes'][0]['text'], '需定位')
        self.assertNotIn('anchor_cell', result['sheets'][0]['text_boxes'][0])
        self.assertIn('drawing_text_anchor_not_resolved',
                      {item['code'] for item in result['issues']})

    def test_malformed_drawing_is_reported_without_relaxing_xml_safety(self):
        malformed = drawing_package('<x:wsDr><x:sp><x:txBody>文本')
        result = workbook_result(malformed)
        self.assertEqual(result['status'], 'partial')
        self.assertIn('chart_content_not_read', {item['code'] for item in result['issues']})
        unsafe = drawing_package(
            f'<!DOCTYPE x [<!ENTITY e "blocked">]><x:wsDr xmlns:x="{D}"/>')
        self.assertNotIn(workbook_result(unsafe)['status'], ('ok', 'partial'))

    def test_text_and_object_budgets_report_truncation_or_omission(self):
        text = '<a:p><a:r><a:t>abcdef</a:t></a:r></a:p>'
        raw = drawing_package(drawing_xml(anchor(shape(text))))
        with patch('et_ooxml_shapes.MAX_TEXT_BOX_CHARS', 3):
            result = workbook_result(raw)
        self.assertEqual(result['sheets'][0]['text_boxes'][0]['text'], 'abc')
        self.assertTrue(result['sheets'][0]['text_boxes'][0]['text_truncated'])
        self.assertIn('drawing_text_box_length_limit_reached',
                      {item['code'] for item in result['issues']})

        two_shapes = drawing_package(drawing_xml(anchor(shape(text) + shape(text, 8))))
        with patch('et_ooxml_shapes.MAX_TEXT_BOXES', 1):
            result = workbook_result(two_shapes)
        self.assertEqual(len(result['sheets'][0]['text_boxes']), 1)
        self.assertIn('drawing_text_object_limit_reached',
                      {item['code'] for item in result['issues']})

        with patch('et_ooxml_shapes.MAX_TOTAL_TEXT_CHARS', 3):
            result = workbook_result(raw)
        self.assertEqual(result['sheets'][0]['text_boxes'][0]['text'], 'abc')
        self.assertTrue(result['sheets'][0]['text_boxes'][0]['text_truncated'])
        self.assertIn('drawing_text_total_limit_reached',
                      {item['code'] for item in result['issues']})

    def test_drawing_part_is_read_once_by_chart_and_shape_traversal(self):
        raw = drawing_package(drawing_xml(anchor(shape(
            '<a:p><a:r><a:t>一次</a:t></a:r></a:p>'))))
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            worksheet = fromstring(archive.read('xl/worksheets/sheet1.xml'))
            with patch('et_ooxml_charts.read_part', wraps=__import__(
                    'wps_ooxml', fromlist=['read_part']).read_part) as read_member:
                reader = ChartContent(archive, XmlBudget(), IssueLog(), set())
                sheet_relations = relationships(
                    archive, 'xl/worksheets/sheet1.xml', reader.budget,
                    report=reader.report, sheet='Data')
                charts = reader.worksheet(worksheet, sheet_relations, 'Data')
                drawing_reads = [call for call in read_member.call_args_list
                                 if call.args[1] == 'xl/drawings/drawing1.xml']
        self.assertEqual(charts, [])
        self.assertEqual(len(drawing_reads), 1)


if __name__ == '__main__':
    unittest.main()
