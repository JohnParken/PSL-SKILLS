"""Tests for --view compact, native title placeholders, and --search filtering."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

import test_workflow
from pptx_core.package import ConvertedSlide, build_presentation
from test_package import SHAPE, read_parts, slide_xml
from test_validation import zipped
from test_v680_inspection import alternate, choice
from test_structured_content import cell, chart_xml, frame, series, table
from test_workflow import SKILL_ROOT


class ReadingErgonomicsTests(unittest.TestCase):
    """Verify reading optimizations preserve semantic accuracy, precision and security."""

    root: Path
    setUp = test_workflow.WorkflowTests.setUp
    tearDown = test_workflow.WorkflowTests.tearDown
    invoke = test_workflow.WorkflowTests.invoke
    assert_failure = test_workflow.WorkflowTests.assert_failure

    def test_compact_view_deduplicates_tables_hoists_charts_and_keeps_diagnostics(self):
        payload = json.loads((SKILL_ROOT / "assets" / "example.json").read_text(encoding="utf-8"))
        self.invoke("create", "-", "example.pptx", payload=payload)
        std_proc, standard = self.invoke("inspect", "example.pptx", "--view", "standard", "--full")
        cmp_proc, compact = self.invoke("inspect", "example.pptx", "--full")
        self.assertEqual(std_proc.returncode, 0, standard)
        self.assertEqual(cmp_proc.returncode, 0, compact)
        self.assertNotIn("view", standard["coverage"])
        self.assertLess(len(cmp_proc.stdout.encode("utf-8")), len(std_proc.stdout.encode("utf-8")) * 0.65)
        self.assertEqual(compact["coverage"]["view"], "compact")

        chart_slide = compact["slides"][1]
        chart = chart_slide["charts"][0]
        self.assertEqual(chart["data_policy"], "saved_xml_only_not_recalculated")
        self.assertEqual(chart["categories"], ["Q1", "Q2", "Q3", "Q4"])
        self.assertEqual(chart["categories_source"], "saved_cache")
        self.assertNotIn("categories", chart["series"][0])
        self.assertEqual(chart["series"][0]["name"], "产品 A")
        self.assertEqual(chart["series"][0]["values"], {"source": "saved_cache", "values": ["18", "24", "29", "36"], "number_format": "General"})

        table_slide = compact["slides"][2]
        self.assertEqual(table_slide["text"], ["实现能力：原生表格", "结构校验与实际视觉验收分别报告。"])
        self.assertEqual(table_slide["tables"][0]["rows"][0], ["能力", "输出", "边界"])
        self.assertNotIn("merges", table_slide["tables"][0])
        self.assertEqual(compact["slides"][3]["text_assessment"], standard["slides"][3]["text_assessment"])

        # Pagination + cursor isolation between default compact and explicit --view standard.
        p1_proc, p1 = self.invoke("inspect", "example.pptx", "--max-output-bytes", "1500")
        self.assertEqual(p1_proc.returncode, 0, p1)
        cursor = p1["pagination"]["next_cursor"]
        self.assertIsNotNone(cursor)
        self.assertEqual(self.assert_failure("inspect", "example.pptx", "--view", "standard", "--max-output-bytes", "1500", "--cursor", cursor)["error"]["code"], "invalid_cursor")
        collected = list(p1["slides"])
        while cursor is not None:
            _, nxt = self.invoke("inspect", "example.pptx", "--max-output-bytes", "1500", "--cursor", cursor)
            collected.extend(nxt["slides"])
            cursor = nxt["pagination"]["next_cursor"]
        self.assertEqual(collected, compact["slides"])

    def test_compact_preserves_merges_sparse_charts_raw_numbers_image_only_and_partial(self):
        # Slide 1: merged table + sparse/raw-string chart + broken-cache chart (content partial).
        merged = table([
            [cell("区域", 'gridSpan="2"'), cell("", 'hMerge="1"'), cell("Q1")],
            [cell("华东"), cell("10"), cell("20")],
        ], columns=3)
        sparse = (
            '<c:barChart><c:grouping val="clustered"/>'
            + '<c:ser><c:idx val="0"/><c:order val="0"/><c:tx><c:v>精确系列</c:v></c:tx>'
            + '<c:cat><c:strRef><c:strCache><c:ptCount val="2"/><c:pt idx="0"><c:v>A</c:v></c:pt><c:pt idx="2"><c:v>C</c:v></c:pt></c:strCache></c:strRef></c:cat>'
            + '<c:val><c:numRef><c:numCache><c:ptCount val="2"/><c:pt idx="0"><c:v>001.250</c:v></c:pt><c:pt idx="2"><c:v>3.50</c:v></c:pt></c:numCache></c:numRef></c:val>'
            + '</c:ser></c:barChart>'
        )
        # Slide 2: image-only slide (no text, no notes) with <p:pic/>.
        pic = (
            '<p:pic><p:nvPicPr><p:cNvPr id="7" name="Img"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
            '<p:blipFill><a:blip r:embed="rImg"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
            '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
        )
        raw_bytes = build_presentation([
            ConvertedSlide(slide_xml(SHAPE)),
            ConvertedSlide(slide_xml(SHAPE)),
        ])
        parts = read_parts(raw_bytes)
        slide1 = slide_xml(
            SHAPE.replace("季度收入 &amp; Growth", "补充正文").replace('id="2"', 'id="5"')
            + frame(merged, 6)
            + '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="8" name="Chart"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
            + '<p:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></p:xfrm>'
            + '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
            + '<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rChart"/>'
            + '</a:graphicData></a:graphic></p:graphicFrame>'
        )
        parts["ppt/slides/slide1.xml"] = slide1.encode("utf-8")
        parts["ppt/slides/slide2.xml"] = slide_xml(pic).encode("utf-8")
        parts["ppt/charts/chart1.xml"] = chart_xml(sparse)
        parts["ppt/media/img1.png"] = test_workflow.image_png()
        rel1 = ET.fromstring(parts["ppt/slides/_rels/slide1.xml.rels"])
        ET.SubElement(rel1, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rChart", "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart", "Target": "../charts/chart1.xml"})
        parts["ppt/slides/_rels/slide1.xml.rels"] = ET.tostring(rel1)
        rel2 = ET.fromstring(parts["ppt/slides/_rels/slide2.xml.rels"])
        ET.SubElement(rel2, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rImg", "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", "Target": "../media/img1.png"})
        parts["ppt/slides/_rels/slide2.xml.rels"] = ET.tostring(rel2)
        types = ET.fromstring(parts["[Content_Types].xml"])
        ET.SubElement(types, "{http://schemas.openxmlformats.org/package/2006/content-types}Override",
                      {"PartName": "/ppt/charts/chart1.xml", "ContentType": "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"})
        ET.SubElement(types, "{http://schemas.openxmlformats.org/package/2006/content-types}Default",
                      {"Extension": "png", "ContentType": "image/png"})
        parts["[Content_Types].xml"] = ET.tostring(types)
        # Re-fix the broken-table topology diagnostic test (invalid hMerge on row 1 col 3 -> no gridSpan gap vs col 2)
        (self.root / "rich.pptx").write_bytes(zipped(parts))

        proc, compact = self.invoke("inspect", "rich.pptx", "--view", "compact")
        self.assertEqual(proc.returncode, 0, compact)
        s1, s2 = compact["slides"]
        self.assertEqual(s1["text"], ["补充正文"])
        self.assertIn("merges", s1["tables"][0])
        self.assertEqual(s1["content_assessment"]["status"], "partial")
        c_ser = s1["charts"][0]["series"][0]
        self.assertEqual(c_ser["name"], "精确系列")
        self.assertNotIn("categories", s1["charts"][0])
        self.assertEqual(c_ser["categories"]["values"], [{"index": 0, "value": "A"}, {"index": 2, "value": "C"}])
        self.assertEqual(c_ser["values"]["values"], [{"index": 0, "value": "001.250"}, {"index": 2, "value": "3.50"}])
        self.assertNotIn("text", s2)
        self.assertNotIn("notes", s2)
        self.assertEqual(s2["objects"], {"images": 1})

    def test_native_title_placeholder_priority_in_summary_and_compact(self):
        decor = SHAPE.replace("季度收入 &amp; Growth", "内部机密 · 页眉")
        title_shape = SHAPE.replace("季度收入 &amp; Growth", "第三季度经营复盘").replace('id="2"', 'id="3"').replace(
            "<p:nvPr/>", '<p:nvPr><p:ph type="title"/></p:nvPr>'
        )
        ctr_shape = SHAPE.replace("季度收入 &amp; Growth", "年度战略总览").replace('id="4"', 'id="5"').replace(
            "<p:nvPr/>", '<p:nvPr><p:ph type="ctrTitle"/></p:nvPr>'
        )
        raw = build_presentation([
            ConvertedSlide(slide_xml(decor + title_shape)),
            ConvertedSlide(slide_xml(decor.replace('id="2"', 'id="6"') + ctr_shape)),
        ])
        (self.root / "titled.pptx").write_bytes(raw)
        _, summary = self.invoke("inspect", "titled.pptx", "--summary")
        self.assertEqual([s["heading_preview"] for s in summary["slides"]], ["第三季度经营复盘", "年度战略总览"])
        _, compact = self.invoke("inspect", "titled.pptx", "--view", "compact")
        self.assertEqual([s["title"] for s in compact["slides"]], ["第三季度经营复盘", "年度战略总览"])

    def test_search_across_text_tables_charts_and_notes_respects_security_and_omission(self):
        payload = json.loads((SKILL_ROOT / "assets" / "example.json").read_text(encoding="utf-8"))
        payload["slides"][0]["notes"] = "仅备注关键词 SECRET_NOTE_99 " + ("补充背景" * 35)
        self.invoke("create", "-", "searchable.pptx", payload=payload)

        # Match chart series value/name (slide 2), table cell (slide 3), and body text (slide 4).
        for term, expected_slides, expected_source in (
            ("产品 a", [2], "chart"),
            ("可继续编辑单元格", [3], "notes"),
            ("原生公式", [4], "text"),
            ("可编辑形状", [3], "table"),
        ):
            _, hit = self.invoke("inspect", "searchable.pptx", "--search", term, "--view", "compact")
            self.assertEqual(hit["coverage"]["matched_slides"], expected_slides)
            self.assertEqual([s["number"] for s in hit["slides"]], expected_slides)
            _, hit_sum = self.invoke("inspect", "searchable.pptx", "--search", term, "--summary")
            self.assertEqual(hit_sum["slides"][0]["match_source"], expected_source)
            self.assertIn("match_preview", hit_sum["slides"][0])

        # Long matched notes snippet is explicitly marked as truncated.
        _, long_sum = self.invoke("inspect", "searchable.pptx", "--search", "secret_note_99", "--summary")
        self.assertEqual(long_sum["slides"][0]["match_source"], "notes")
        self.assertTrue(long_sum["slides"][0]["match_preview_truncated"])
        self.assertIn("SECRET_NOTE_99", long_sum["slides"][0]["match_preview"])

        # Omitted notes cannot be matched or leaked by --search.
        _, omitted = self.invoke("inspect", "searchable.pptx", "--search", "SECRET_NOTE_99", "--notes", "omit")
        self.assertEqual(omitted["coverage"]["matched_slides"], [])
        self.assertEqual(omitted["slides"], [])
        self.assertTrue(omitted["pagination"]["complete"])
        self.assertIsNone(omitted["pagination"]["next_cursor"])

        # Zero-match also works cleanly under --within-slide.
        _, empty_frag = self.invoke("inspect", "searchable.pptx", "--search", "不存在的词", "--within-slide")
        self.assertEqual(empty_frag["fragments"], [])
        self.assertTrue(empty_frag["pagination"]["complete"])

        # Invalid search arguments fail cleanly.
        for bad in ("   ", "a" * 501):
            self.assertEqual(self.assert_failure("inspect", "searchable.pptx", "--search", bad)["error"]["code"], "invalid_arguments")

        # Pagination + cursor binding on search ("。" matches multiple slides).
        p1_proc, p1 = self.invoke("inspect", "searchable.pptx", "--search", "。", "--view", "compact", "--max-output-bytes", "1800")
        self.assertEqual(p1_proc.returncode, 0, p1)
        c1 = p1["pagination"]["next_cursor"]
        self.assertIsNotNone(c1)
        self.assertEqual(self.assert_failure("inspect", "searchable.pptx", "--search", "公式", "--view", "compact", "--max-output-bytes", "1800", "--cursor", c1)["error"]["code"], "invalid_cursor")

        # Full-package security invariant: broken relationship on unmatched slide still fails.
        members = read_parts((self.root / "searchable.pptx").read_bytes())
        members["ppt/slides/_rels/slide4.xml.rels"] = members["ppt/slides/_rels/slide4.xml.rels"].replace(
            b"../slideLayouts/slideLayout1.xml", b"../slideLayouts/missing.xml"
        )
        (self.root / "broken-search.pptx").write_bytes(zipped(members))
        self.assert_failure("inspect", "broken-search.pptx", "--search", "产品 A", "--summary")

    def test_hidden_slides_image_alt_text_links_and_smartart_extraction(self):
        raw = build_presentation([ConvertedSlide(slide_xml(SHAPE)), ConvertedSlide(slide_xml(SHAPE))])
        members = read_parts(raw)
        ns_r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        ns_p = "http://schemas.openxmlformats.org/presentationml/2006/main"
        ns_dgm = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
        pic = (
            f'<p:pic xmlns:r="{ns_r}"><p:nvPicPr><p:cNvPr id="9" name="Pic" title="架构总图" descr="双活集群拓扑说明">'
            '<a:hlinkClick r:id="rExt"/></p:cNvPr><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
            '<p:blipFill><a:blip r:embed="rImg"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
            '<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
        )
        members["ppt/slides/slide1.xml"] = slide_xml(
            SHAPE + pic.replace('name="Pic"', 'name="Pic"')
        ).replace("<p:sld ", '<p:sld show="0" ', 1).encode("utf-8")
        def smartart_frame(relationship_id: str, shape_id: int) -> str:
            return (
                '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="%d" name="SmartArt"/>'
                '<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
                '<p:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></p:xfrm>'
                '<a:graphic><a:graphicData uri="%s"><dgm:relIds xmlns:dgm="%s" r:dm="%s"/>'
                '</a:graphicData></a:graphic></p:graphicFrame>'
            ) % (shape_id, ns_dgm, ns_dgm, relationship_id)

        # Wire image + external hyperlink on slide 1, and an effective SmartArt object on slide 2.
        members["ppt/media/img1.png"] = test_workflow.image_png()
        members["ppt/diagrams/data1.xml"] = (
            f'<dgm:dataModel xmlns:dgm="{ns_dgm}" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            '<dgm:ptLst><dgm:pt modelId="1"><dgm:t><a:p><a:r><a:t>节点一：需求分析</a:t></a:r></a:p></dgm:t></dgm:pt>'
            '<dgm:pt modelId="2"><dgm:t>节点二：系统交付</dgm:t></dgm:pt></dgm:ptLst></dgm:dataModel>'
        ).encode("utf-8")
        members["ppt/diagrams/data2.xml"] = (
            f'<dgm:dataModel xmlns:dgm="{ns_dgm}"><dgm:ptLst><dgm:pt modelId="3">'
            '<dgm:t>先出现的 SmartArt 节点</dgm:t></dgm:pt></dgm:ptLst></dgm:dataModel>'
        ).encode("utf-8")
        members["ppt/diagrams/data3.xml"] = (
            f'<dgm:dataModel xmlns:dgm="{ns_dgm}"><dgm:ptLst><dgm:pt modelId="4">'
            '<dgm:t>备用分支 SmartArt 文字</dgm:t></dgm:pt></dgm:ptLst></dgm:dataModel>'
        ).encode("utf-8")
        members["ppt/slides/slide2.xml"] = slide_xml(
            SHAPE + '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
            + f'<mc:Choice Requires="a">{smartart_frame("rDgm", 10)}</mc:Choice>'
            + f'<mc:Fallback>{smartart_frame("rFallback", 11)}</mc:Fallback>'
            + '</mc:AlternateContent>' + smartart_frame("rAfter", 12)
        ).encode("utf-8")
        rel1 = ET.fromstring(members["ppt/slides/_rels/slide1.xml.rels"])
        ET.SubElement(rel1, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rImg", "Type": f"{ns_r}/image", "Target": "../media/img1.png"})
        ET.SubElement(rel1, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rExt", "Type": f"{ns_r}/hyperlink", "Target": "https://example.org/docs", "TargetMode": "External"})
        members["ppt/slides/_rels/slide1.xml.rels"] = ET.tostring(rel1)
        rel2 = ET.fromstring(members["ppt/slides/_rels/slide2.xml.rels"])
        ET.SubElement(rel2, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rDgm", "Type": f"{ns_r}/diagramData", "Target": "../diagrams/data2.xml"})
        ET.SubElement(rel2, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rAfter", "Type": f"{ns_r}/diagramData", "Target": "../diagrams/data1.xml"})
        ET.SubElement(rel2, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rFallback", "Type": f"{ns_r}/diagramData", "Target": "../diagrams/data3.xml"})
        members["ppt/slides/_rels/slide2.xml.rels"] = ET.tostring(rel2)
        types = ET.fromstring(members["[Content_Types].xml"])
        ET.SubElement(types, "{http://schemas.openxmlformats.org/package/2006/content-types}Default",
                      {"Extension": "png", "ContentType": "image/png"})
        ET.SubElement(types, "{http://schemas.openxmlformats.org/package/2006/content-types}Override",
                      {"PartName": "/ppt/diagrams/data1.xml",
                       "ContentType": "application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml"})
        ET.SubElement(types, "{http://schemas.openxmlformats.org/package/2006/content-types}Override",
                      {"PartName": "/ppt/diagrams/data2.xml",
                       "ContentType": "application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml"})
        ET.SubElement(types, "{http://schemas.openxmlformats.org/package/2006/content-types}Override",
                      {"PartName": "/ppt/diagrams/data3.xml",
                       "ContentType": "application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml"})
        members["[Content_Types].xml"] = ET.tostring(types)
        (self.root / "blindspots.pptx").write_bytes(zipped(members))

        _, summary = self.invoke("inspect", "blindspots.pptx", "--summary")
        self.assertTrue(summary["slides"][0]["hidden"])
        self.assertNotIn("hidden", summary["slides"][1])
        self.assertEqual(summary["slides"][1]["smartart_count"], 2)

        _, compact = self.invoke("inspect", "blindspots.pptx")
        s1, s2 = compact["slides"]
        self.assertTrue(s1["hidden"])
        self.assertEqual(s1["image_descriptions"], [{"title": "架构总图", "description": "双活集群拓扑说明"}])
        self.assertEqual(s1["links"], [{"url": "https://example.org/docs"}])
        self.assertEqual(s2["smartart"], [
            {"texts": ["先出现的 SmartArt 节点"]},
            {"texts": ["节点一：需求分析", "节点二：系统交付"]},
        ])
        self.assertEqual(s2["content_assessment"]["status"], "partial")
        self.assertEqual(s2["content_assessment"]["diagnostics"][0]["code"], "smartart_structure_flattened")

        _, smart_hit = self.invoke("inspect", "blindspots.pptx", "--search", "节点二", "--summary")
        self.assertEqual(smart_hit["slides"][0]["match_source"], "smartart")
        _, fallback_hit = self.invoke("inspect", "blindspots.pptx", "--search", "备用分支", "--summary")
        self.assertEqual(fallback_hit["coverage"]["matched_slides"], [])
        _, img_hit = self.invoke("inspect", "blindspots.pptx", "--search", "双活集群", "--summary")
        self.assertEqual(img_hit["slides"][0]["match_source"], "image")
        _, link_hit = self.invoke("inspect", "blindspots.pptx", "--search", "example.org/docs", "--summary")
        self.assertEqual(link_hit["slides"][0]["match_source"], "link")

        unreferenced = dict(members)
        unreferenced["ppt/slides/slide2.xml"] = slide_xml(SHAPE).encode("utf-8")
        (self.root / "unreferenced-diagram.pptx").write_bytes(zipped(unreferenced))
        _, no_object = self.invoke("inspect", "unreferenced-diagram.pptx")
        self.assertNotIn("smartart", no_object["slides"][1])
        for orphan_text in ("节点二", "先出现", "备用分支"):
            _, no_relationship_hit = self.invoke(
                "inspect", "unreferenced-diagram.pptx", "--search", orphan_text, "--summary"
            )
            self.assertEqual(no_relationship_hit["coverage"]["matched_slides"], [])

    def test_allow_office_compat_partial_and_strict_security_boundaries(self):
        raw = build_presentation([ConvertedSlide(slide_xml(SHAPE)), ConvertedSlide(slide_xml(SHAPE))])
        members = read_parts(raw)
        ns_r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        members["ppt/media/icon.svg"] = b'<svg xmlns="http://www.w3.org/2000/svg"/>'
        members["ppt/fonts/font1.fntdata"] = b"dummy-embedded-font"
        members["ppt/slides/slide1.xml"] = slide_xml(SHAPE.replace(
            '<p:cNvPr id="2" name="Text"/>',
            '<p:cNvPr id="2" name="Text"><a:hlinkClick r:id="rJump" action="ppaction://hlinksldjump"/></p:cNvPr>',
        )).encode("utf-8")
        rel1 = ET.fromstring(members["ppt/slides/_rels/slide1.xml.rels"])
        ET.SubElement(rel1, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rIcon", "Type": f"{ns_r}/image", "Target": "../media/icon.svg"})
        ET.SubElement(rel1, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rJump", "Type": f"{ns_r}/hyperlink", "Target": "../slides/slide2.xml"})
        members["ppt/slides/_rels/slide1.xml.rels"] = ET.tostring(rel1)
        types = ET.fromstring(members["[Content_Types].xml"])
        ET.SubElement(types, "{http://schemas.openxmlformats.org/package/2006/content-types}Default",
                      {"Extension": "svg", "ContentType": "image/svg+xml"})
        ET.SubElement(types, "{http://schemas.openxmlformats.org/package/2006/content-types}Default",
                      {"Extension": "fntdata", "ContentType": "application/x-fontdata"})
        members["[Content_Types].xml"] = ET.tostring(types)
        (self.root / "office.pptx").write_bytes(zipped(members))

        strict_fail = self.assert_failure("inspect", "office.pptx", "--strict")
        self.assertIn("--allow-office-compat", strict_fail["error"]["message"])
        self.assert_failure("validate", "office.pptx")

        proc, compat = self.invoke("inspect", "office.pptx", "--allow-office-compat")
        self.assertEqual(proc.returncode, 3, compat)
        self.assertEqual(compat["structural_validation"], "partial")
        codes = {d["code"] for d in compat["diagnostics"]}
        self.assertEqual(codes, {"unsupported_media_skipped", "embedded_font_skipped", "office_action_link_skipped"})
        self.assertEqual(compat["slides"][0]["text"], ["季度收入 & Growth"])

        # Cursor must bind allow_office_compat across multiple slides.
        three = build_presentation([ConvertedSlide(slide_xml(SHAPE)), ConvertedSlide(slide_xml(SHAPE)), ConvertedSlide(slide_xml(SHAPE))])
        m3 = read_parts(three)
        m3["ppt/media/icon.svg"] = members["ppt/media/icon.svg"]
        m3["ppt/fonts/font1.fntdata"] = members["ppt/fonts/font1.fntdata"]
        m3["ppt/slides/slide1.xml"] = members["ppt/slides/slide1.xml"]
        m3["ppt/slides/_rels/slide1.xml.rels"] = members["ppt/slides/_rels/slide1.xml.rels"]
        t3 = ET.fromstring(m3["[Content_Types].xml"])
        ET.SubElement(t3, "{http://schemas.openxmlformats.org/package/2006/content-types}Default",
                      {"Extension": "svg", "ContentType": "image/svg+xml"})
        ET.SubElement(t3, "{http://schemas.openxmlformats.org/package/2006/content-types}Default",
                      {"Extension": "fntdata", "ContentType": "application/x-fontdata"})
        m3["[Content_Types].xml"] = ET.tostring(t3)
        (self.root / "office-paged.pptx").write_bytes(zipped(m3))
        paged_proc, paged = self.invoke("inspect", "office-paged.pptx", "--allow-office-compat", "--max-output-bytes", "1150")
        self.assertEqual(paged_proc.returncode, 3, paged)
        c1 = paged["pagination"]["next_cursor"]
        self.assertIsNotNone(c1)
        p2_proc, p2 = self.invoke("inspect", "office-paged.pptx", "--allow-office-compat", "--max-output-bytes", "1150", "--cursor", c1)
        self.assertEqual(p2_proc.returncode, 3, p2)
        self.assertTrue(p2["pagination"]["complete"])

        # Cursor binds allow_office_compat on an otherwise clean multi-slide deck.
        clean_six = build_presentation([ConvertedSlide(slide_xml(SHAPE))] * 6)
        (self.root / "clean-six.pptx").write_bytes(clean_six)
        c_proc, c_p1 = self.invoke("inspect", "clean-six.pptx", "--allow-office-compat", "--max-output-bytes", "900")
        self.assertEqual(c_proc.returncode, 0, c_p1)
        clean_cursor = c_p1["pagination"]["next_cursor"]
        self.assertIsNotNone(clean_cursor)
        self.assertEqual(
            self.assert_failure("inspect", "clean-six.pptx", "--strict", "--max-output-bytes", "900", "--cursor", clean_cursor)["error"]["code"],
            "invalid_cursor",
        )

        # Security gates remain strict even when --allow-office-compat is set.
        unsafe_rel = dict(members)
        rel2 = ET.fromstring(unsafe_rel["ppt/slides/_rels/slide2.xml.rels"])
        ET.SubElement(rel2, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rEvil", "Type": f"{ns_r}/hyperlink", "Target": "ppaction://program", "TargetMode": "External"})
        unsafe_rel["ppt/slides/_rels/slide2.xml.rels"] = ET.tostring(rel2)
        (self.root / "evil-action.pptx").write_bytes(zipped(unsafe_rel))
        self.assert_failure("inspect", "evil-action.pptx", "--allow-office-compat")

        non_xlsx = dict(members)
        non_xlsx["ppt/embeddings/payload.bin"] = b"binary-ole"
        t2 = ET.fromstring(non_xlsx["[Content_Types].xml"])
        ET.SubElement(t2, "{http://schemas.openxmlformats.org/package/2006/content-types}Default",
                      {"Extension": "bin", "ContentType": "application/octet-stream"})
        non_xlsx["[Content_Types].xml"] = ET.tostring(t2)
        (self.root / "ole-embed.pptx").write_bytes(zipped(non_xlsx))
        self.assert_failure("inspect", "ole-embed.pptx", "--strict")
        ole_proc, ole_compat = self.invoke("inspect", "ole-embed.pptx", "--allow-office-compat")
        self.assertEqual(ole_proc.returncode, 3, ole_compat)
        self.assertTrue(any(d["code"] == "embedded_object_skipped" for d in ole_compat["diagnostics"]))

    def test_office_compat_omits_local_link_targets_but_keeps_text(self):
        shape = SHAPE.replace(
            '<p:cNvPr id="2" name="Text"/>',
            '<p:cNvPr id="2" name="Text"><a:hlinkClick r:id="" action="ppaction://noaction"/></p:cNvPr>',
        )
        parts = read_parts(build_presentation([ConvertedSlide(slide_xml(SHAPE))]))
        parts["ppt/slides/slide1.xml"] = slide_xml(shape).encode("utf-8")
        rel_path = "ppt/slides/_rels/slide1.xml.rels"
        rels = ET.fromstring(parts[rel_path])
        relationship = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
        base = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
        targets = ("attachments/sample.pdf", "file:///C:\\reports\\sample.doc")
        for i, target in enumerate(targets):
            ET.SubElement(rels, relationship, Id=f"rLocal{i}", Type=base + "hyperlink",
                          Target=target, TargetMode="External")
        parts[rel_path] = ET.tostring(rels)
        source_data = zipped(parts)
        path = self.root / "local-links.pptx"
        path.write_bytes(source_data)

        self.assert_failure("inspect", path.name, "--strict")
        self.assert_failure("validate", path.name)
        proc, result = self.invoke("inspect", path.name, "--allow-office-compat")
        self.assertEqual(proc.returncode, 3, result)
        self.assertEqual(result["slides"][0]["text"], ["季度收入 & Growth"])
        self.assertEqual(result["diagnostics"], [
            {"code": "local_hyperlink_target_omitted", "scope": "presentation", "count": 2},
        ])
        self.assertEqual(path.read_bytes(), source_data)
        self.assertNotIn("sample.pdf", proc.stdout)
        self.assertNotIn("sample.doc", proc.stdout)

        for kind, target in (("hyperlink", "//example.invalid/share.pdf"), ("image", "attachments/local.png")):
            with self.subTest(kind=kind, target=target):
                ET.SubElement(rels, relationship, Id="rRejected", Type=base + kind,
                              Target=target, TargetMode="External")
                parts[rel_path] = ET.tostring(rels)
                path.write_bytes(zipped(parts))
                self.assert_failure("inspect", path.name, "--allow-office-compat")
                rels.remove(rels[-1])

if __name__ == "__main__":
    unittest.main()
