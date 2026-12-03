"""Verify semantic objects through full OPC packages and presentation-only CFB handling."""
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from dps_cfb import CompoundFile
from dps_fixtures import A, P_TYPE, R, compound, packed, presentation_streams, rels, xml_parts
from dps_page import content_page
from dps_records import ReadError
from read_dps import read_bytes

C = "http://schemas.openxmlformats.org/drawingml/2006/chart"


def object_parts():
    """Build PresentationML parts with a typed chart and native table."""
    parts = xml_parts()
    chart_path, note_path = "objects/plot.xml", "objects/note.xml"
    chart_type = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"
    types = (f'<Override PartName="/{chart_path}" ContentType="{chart_type}"/>'
             f'<Override PartName="/{note_path}" ContentType="{P_TYPE}notesSlide+xml"/>')
    parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace("</Types>", types + "</Types>")
    parts["slides/_rels/front.xml.rels"] = rels(("internal-cache", "chart", "../" + chart_path, ""),
                                               ("internal-note", "notesSlide", "../" + note_path, ""))
    parts["objects/_rels/note.xml.rels"] = rels(("internal-owner", "slide", "../slides/front.xml", ""))
    parts[note_path] = parts["slides/front.xml"].replace("p:sld", "p:notes").replace('type="title"', 'type="body"').replace("中文内容", "演讲备注")

    def frame(identifier, uri, content):
        return (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{identifier}" name=""/>'
                '<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm/><a:graphic>'
                f'<a:graphicData uri="{uri}">{content}</a:graphicData></a:graphic></p:graphicFrame>')

    def cell(properties, value):
        return (f'<a:tc {properties}><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{value}</a:t></a:r></a:p>'
                '</a:txBody><a:tcPr/></a:tc>')

    table = ('<a:tbl><a:tblPr/><a:tblGrid><a:gridCol w="100"/><a:gridCol w="100"/></a:tblGrid><a:tr h="100">'
             + cell('gridSpan="2"', "合并单元格") + cell('hMerge="1"', "") + '</a:tr></a:tbl>')
    chart = f'<c:chart xmlns:c="{C}" xmlns:r="{R}" r:id="internal-cache"/>'
    objects = frame(3, A + "/table", table) + frame(4, C, chart)
    parts["slides/front.xml"] = parts["slides/front.xml"].replace("</p:spTree>", objects + "</p:spTree>")
    parts[chart_path] = (f'<c:chartSpace xmlns:c="{C}"><c:chart><c:plotArea><c:barChart><c:ser><c:idx val="0"/><c:order val="0"/>'
                         '<c:tx><c:v>预算</c:v></c:tx><c:cat><c:strLit><c:ptCount val="3"/>'
                         '<c:pt idx="2"><c:v>三月</c:v></c:pt></c:strLit></c:cat>'
                         '<c:val><c:numRef><c:f>HiddenSheet!A1:A3</c:f><c:numCache><c:ptCount val="3"/>'
                         '<c:pt idx="2"><c:v>01.2500</c:v></c:pt></c:numCache></c:numRef></c:val>'
                         '</c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>')
    return parts


class ObjectIntegration(unittest.TestCase):
    """Exercise chart, notes, table and paragraph extraction end to end."""

    def test_typed_chart_notes_and_native_table_through_public_reader(self):
        """Read a related chart, reciprocal notes and native table through the API."""
        parts = object_parts()
        source = packed(parts)
        doc = read_bytes(source)
        self.assertEqual(doc["status"], "ok")
        slide = doc["slides"][0]
        table, chart = slide["blocks"]
        self.assertEqual(table, {"kind": "table", "rows": [["合并单元格", ""]],
                                 "merges": [{"row": 1, "column": 1, "row_span": 1, "column_span": 2}]})
        series = chart["series"][0]
        self.assertEqual((series["name"], series["values"], series["value_source"], series["value_holes"]),
                         ("预算", [{"index": 2, "value": "01.2500"}], "saved_cache", [[0, 1]]))
        self.assertEqual(series["categories"], [{"index": 2, "value": "三月"}])
        self.assertEqual(slide["notes"], [{"kind": "paragraph", "text": "演讲备注"}])
        overview = content_page(doc, "file", overview=True)["slides"][0]
        self.assertEqual((overview["tables"], overview["charts"], overview["notes_blocks"]), (1, 1, 1))
        for value in ("三月", "01.2500", "合并单元格", "演讲备注"):
            self.assertEqual([s["slide_number"] for s in content_page(doc, "file", query=value)["slides"]], [1])
        for metadata in ("internal-cache", "objects/plot.xml", "HiddenSheet", "saved_cache"):
            self.assertEqual(content_page(doc, "file", query=metadata)["slides"], [])
        omitted = read_bytes(source, notes=False)
        self.assertNotIn("演讲备注", json.dumps(omitted, ensure_ascii=False))
        self.assertNotIn("notes_blocks", content_page(omitted, "file", notes="omit", overview=True)["slides"][0])

    def test_cache_absence_is_partial_and_shared_notes_are_rejected(self):
        """Mark missing chart caches partial and reject notes shared by two slides."""
        parts = object_parts()
        chart = parts["objects/plot.xml"]
        start, end = chart.index("<c:numCache>"), chart.index("</c:numRef>")
        parts["objects/plot.xml"] = chart[:start] + chart[end:]
        doc = read_bytes(packed(parts))
        series = doc["slides"][0]["blocks"][1]["series"][0]
        self.assertNotIn("values", series)
        self.assertEqual(series["value_source"], "missing_cache")
        self.assertEqual(content_page(doc, "file", query="no such value")["status"], "partial")
        del parts["objects/_rels/note.xml.rels"]
        parts["slides/_rels/back.xml.rels"] = rels(("second-owner", "notesSlide", "../objects/note.xml", ""))
        with self.assertRaises(ReadError) as error:
            read_bytes(packed(parts))
        self.assertEqual(error.exception.code, "invalid_structure")

    def test_source_specific_legacy_header(self):
        """Accept the observed legacy presentation header and reject other CLSIDs."""
        clsid = bytes.fromhex("108d81649b4fcf1186ea00aa00b929e8")

        def replace_header(payload, header):
            return payload[:8] + header + payload[24:]

        raw = compound(presentation_streams())
        observed = replace_header(raw, clsid)
        result = read_bytes(observed)
        self.assertEqual(result["issues"], [{"code": "cfb_nonstandard_presentation_clsid"}])
        self.assertEqual((result["status"], len(result["slides"])), ("partial", 2))
        with self.assertRaises(ValueError):
            CompoundFile(observed)
        for payload in (replace_header(raw, bytes([1])*16), replace_header(compound({"Other": b"x"}), clsid)):
            with self.assertRaises(ReadError):
                read_bytes(payload)

    def test_bubble_coordinates_and_units_use_only_saved_values(self):
        """Return bubble coordinates and units from saved chart values only."""
        parts = object_parts()
        src = parts["objects/plot.xml"].replace("barChart", "bubbleChart").replace("c:cat", "c:xVal").replace("c:val", "c:yVal")
        sizes = '<c:bubbleSize><c:numLit><c:ptCount val="1"/><c:pt idx="0"><c:v>3.750</c:v></c:pt></c:numLit></c:bubbleSize>'
        axis = '<c:valAx><c:dispUnits><c:builtInUnit val="millions"/></c:dispUnits></c:valAx>'
        parts["objects/plot.xml"] = src.replace("</c:ser>", sizes + "</c:ser>").replace("</c:plotArea>", axis + "</c:plotArea>")
        chart = read_bytes(packed(parts))["slides"][0]["blocks"][1]
        series = chart["series"][0]
        self.assertEqual((series["category_role"], series["value_role"]), ("x_coordinate", "y_coordinate"))
        self.assertEqual((series["bubble_sizes"], series["bubble_size_source"]), ([{"index": 0, "value": "3.750"}], "saved_literal"))
        self.assertEqual(chart["axes"][0]["display_unit"], "millions")
        self.assertEqual(chart["source"], "saved_cache_and_literal")

    def test_saved_paragraph_levels_and_preview_without_title(self):
        """Preserve saved paragraph levels and summarize the first body text."""
        parts = xml_parts("外层")
        front = parts["slides/front.xml"].replace('type="title"', 'type="body"')
        child = '<a:p><a:pPr lvl="2"/><a:r><a:t>内层</a:t></a:r></a:p>'
        parts["slides/front.xml"] = front.replace("</p:txBody>", child + "</p:txBody>")
        doc = read_bytes(packed(parts))
        self.assertEqual(doc["slides"][0]["blocks"], [{"kind": "paragraph", "text": "外层\n内层", "paragraph_levels": [0, 2]}])
        outline = content_page(doc, "source", overview=True)["slides"][0]
        self.assertNotIn("title_preview", outline)
        self.assertEqual(outline["first_text_preview"], "外层\n内层")
