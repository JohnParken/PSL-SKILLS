"""Resilience tests for PPTX read-only inspection under --allow-office-compat."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

import test_workflow
from pptx_core.package import ConvertedSlide, build_presentation
from test_package import SHAPE, read_parts, slide_xml
from test_validation import zipped


class PptxResilienceTests(unittest.TestCase):
    root: Path
    setUp = test_workflow.WorkflowTests.setUp
    tearDown = test_workflow.WorkflowTests.tearDown
    invoke = test_workflow.WorkflowTests.invoke
    assert_failure = test_workflow.WorkflowTests.assert_failure

    def test_passive_webp_media_degrades_to_partial_with_retry_hint(self):
        raw = build_presentation([ConvertedSlide(slide_xml(SHAPE))])
        members = read_parts(raw)
        ns_r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        members["ppt/media/photo.webp"] = b"RIFF\x00\x00\x00\x00WEBP"
        rel1 = ET.fromstring(members["ppt/slides/_rels/slide1.xml.rels"])
        ET.SubElement(rel1, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rWebp", "Type": f"{ns_r}/image", "Target": "../media/photo.webp"})
        members["ppt/slides/_rels/slide1.xml.rels"] = ET.tostring(rel1)
        types = ET.fromstring(members["[Content_Types].xml"])
        ET.SubElement(types, "{http://schemas.openxmlformats.org/package/2006/content-types}Default",
                      {"Extension": "webp", "ContentType": "image/webp"})
        members["[Content_Types].xml"] = ET.tostring(types)
        (self.root / "webp-media.pptx").write_bytes(zipped(members))

        strict = self.assert_failure("inspect", "webp-media.pptx", "--strict")
        self.assertEqual(strict["error"].get("retry_with"), "--allow-office-compat")
        self.assert_failure("validate", "webp-media.pptx")

        proc, compat = self.invoke("inspect", "webp-media.pptx", "--allow-office-compat")
        self.assertEqual(proc.returncode, 3, compat)
        self.assertEqual(compat["structural_validation"], "partial")
        self.assertEqual(compat["diagnostics"], [{
            "code": "unsupported_media_skipped",
            "part": "ppt/media/photo.webp",
            "content_type": "image/webp",
        }])
        self.assertEqual(compat["slides"][0]["text"], ["季度收入 & Growth"])

    def test_unsupported_alternate_content_without_fallback_degrades_in_compat_mode(self):
        mce = (
            '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
            'xmlns:ext="http://example.invalid/custom">'
            '<mc:Choice Requires="ext"><ext:widget/></mc:Choice>'
            '</mc:AlternateContent>'
        )
        raw = build_presentation([ConvertedSlide(slide_xml(SHAPE + mce))])
        (self.root / "mce-no-fallback.pptx").write_bytes(raw)

        strict = self.assert_failure("inspect", "mce-no-fallback.pptx", "--strict")
        self.assertEqual(strict["error"].get("retry_with"), "--allow-office-compat")
        proc, compat = self.invoke("inspect", "mce-no-fallback.pptx", "--allow-office-compat")
        self.assertEqual(proc.returncode, 3, compat)
        self.assertEqual(compat["structural_validation"], "partial")
        self.assertTrue(any(d["code"] == "unsupported_alternate_content_skipped" for d in compat["diagnostics"]))
        self.assertEqual(compat["slides"][0]["text"], ["季度收入 & Growth"])

    def test_broken_smartart_relationship_degrades_in_compat_mode(self):
        ns_dgm = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
        ns_r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        broken_smartart = (
            '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="15" name="SmartArt"/>'
            '<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
            '<p:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></p:xfrm>'
            f'<a:graphic><a:graphicData uri="{ns_dgm}">'
            f'<dgm:relIds xmlns:dgm="{ns_dgm}" xmlns:r="{ns_r}" r:dm="rMissingDgm"/>'
            '</a:graphicData></a:graphic></p:graphicFrame>'
        )
        raw = build_presentation([ConvertedSlide(slide_xml(SHAPE))])
        members = read_parts(raw)
        members["ppt/slides/slide1.xml"] = slide_xml(SHAPE + broken_smartart).encode("utf-8")
        # Point rMissingDgm to theme1.xml with diagramData rel so XML rel check passes, while SmartArt type check fails.
        rel1 = ET.fromstring(members["ppt/slides/_rels/slide1.xml.rels"])
        ET.SubElement(rel1, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                      {"Id": "rMissingDgm", "Type": f"{ns_r}/diagramData", "Target": "../theme/theme1.xml"})
        members["ppt/slides/_rels/slide1.xml.rels"] = ET.tostring(rel1)
        (self.root / "bad-smartart.pptx").write_bytes(zipped(members))

        strict = self.assert_failure("inspect", "bad-smartart.pptx", "--strict")
        self.assertEqual(strict["error"].get("retry_with"), "--allow-office-compat")
        proc, compat = self.invoke("inspect", "bad-smartart.pptx", "--allow-office-compat")
        self.assertEqual(proc.returncode, 0, compat)
        self.assertEqual(compat["slides"][0]["text"], ["季度收入 & Growth"])
        self.assertEqual(compat["slides"][0]["content_assessment"]["status"], "partial")
        self.assertEqual(compat["slides"][0]["content_assessment"]["diagnostics"][0]["code"], "smartart_unavailable")

    def test_office_metadata_compat_errors_emit_retry_with_hint(self):
        """Advertise recovery for compatible metadata and keep forbidden instructions blocked."""
        from test_images import JPEG_BASELINE
        from test_validation import REL_BASE, REL_NS, add_default, replace_xml

        base = read_parts(build_presentation([ConvertedSlide(slide_xml(SHAPE))]))

        # 1. printerSettings binary part
        printer = dict(base)
        printer["ppt/printerSettings/printerSettings1.bin"] = b"printer-prefs"
        add_default(printer, "bin", "application/vnd.openxmlformats-officedocument.presentationml.printerSettings")
        (self.root / "printer-hint.pptx").write_bytes(zipped(printer))
        strict_p = self.assert_failure("inspect", "printer-hint.pptx", "--strict")
        self.assertEqual(strict_p["error"].get("retry_with"), "--allow-office-compat")

        # 2. thumbnail.jpeg with bounded trailing padding
        thumb = dict(base)
        thumb["docProps/thumbnail.jpeg"] = JPEG_BASELINE + b"\x00\x01\x00"
        add_default(thumb, "jpeg", "image/jpeg")
        rels = ET.fromstring(thumb["_rels/.rels"])
        ET.SubElement(rels, f"{{{REL_NS}}}Relationship", Id="rThumb",
                      Type=REL_NS + "/metadata/thumbnail", Target="docProps/thumbnail.jpeg")
        replace_xml(thumb, "_rels/.rels", rels)
        (self.root / "thumb-hint.pptx").write_bytes(zipped(thumb))
        strict_t = self.assert_failure("inspect", "thumb-hint.pptx", "--strict")
        self.assertEqual(strict_t["error"].get("retry_with"), "--allow-office-compat")

        # 3. customXml processing instruction
        cxml = dict(base)
        cxml["customXml/item1.xml"] = b'<?xml version="1.0"?><?mso-contentType meta?><metadata/>'
        prels = ET.fromstring(cxml["ppt/_rels/presentation.xml.rels"])
        ET.SubElement(prels, f"{{{REL_NS}}}Relationship", Id="rMeta",
                      Type=REL_BASE + "customXml", Target="../customXml/item1.xml")
        replace_xml(cxml, "ppt/_rels/presentation.xml.rels", prels)
        (self.root / "cxml-hint.pptx").write_bytes(zipped(cxml))
        strict_c = self.assert_failure("inspect", "cxml-hint.pptx", "--strict")
        self.assertEqual(strict_c["error"].get("retry_with"), "--allow-office-compat")
        proc, compat = self.invoke("inspect", "cxml-hint.pptx", "--allow-office-compat")
        self.assertEqual(proc.returncode, 3, compat)
        self.assertTrue(any(item["code"] == "custom_xml_pi_skipped" for item in compat["diagnostics"]))

        # Check a stylesheet alone and after a permitted instruction in the same part.
        for instructions in (b"<?xml-stylesheet?>", b"<?mso-contentType meta?><?xml-stylesheet?>"):
            with self.subTest(instructions=instructions):
                cxml["customXml/item1.xml"] = instructions + b"<metadata/>"
                (self.root / "cxml-no-retry.pptx").write_bytes(zipped(cxml))
                for options in ((), ("--allow-office-compat",)):
                    rejected = self.assert_failure("inspect", "cxml-no-retry.pptx", *options)
                    self.assertNotIn("retry_with", rejected["error"])
                    self.assertIn("reserved instructions", rejected["error"]["message"])


class IndustrialCompatTests(unittest.TestCase):
    """Verify the 9 industrial-grade read-only compat relaxations and fail-closed security red lines."""

    @staticmethod
    def _two_slide_parts() -> dict[str, bytes]:
        s1 = ConvertedSlide(slide_xml(SHAPE.replace("季度收入 &amp; Growth", "第一页正文")))
        s2 = ConvertedSlide(slide_xml(SHAPE.replace("季度收入 &amp; Growth", "第二页正文")), notes="第二页备注")
        return read_parts(build_presentation([s1, s2]))

    @staticmethod
    def _add_rel(parts: dict[str, bytes], rels_path: str, ident: str, kind: str, target: str, **attrs: str) -> None:
        from test_validation import REL_NS, replace_xml

        root = ET.fromstring(parts[rels_path])
        ET.SubElement(root, f"{{{REL_NS}}}Relationship", Id=ident, Type=kind, Target=target, **attrs)
        replace_xml(parts, rels_path, root)

    def _assert_strict_hints_compat_and_validate_rejects(self, raw: bytes) -> None:
        from pptx_core.validation import ValidationError, inspect_presentation, validate_presentation

        with self.assertRaises(ValidationError) as strict_err:
            inspect_presentation(raw)
        self.assertIn("--allow-office-compat", str(strict_err.exception))
        with self.assertRaises(ValidationError):
            validate_presentation(raw)

    def test_1_audio_and_video_media_skipped_in_compat_mode(self):
        from pptx_core.validation import inspect_presentation
        from test_validation import add_default

        parts = self._two_slide_parts()
        parts["ppt/media/intro.mp4"] = b"sample-video-bytes"
        parts["ppt/media/voice.mp3"] = b"sample-audio-bytes"
        add_default(parts, "mp4", "video/mp4")
        add_default(parts, "mp3", "audio/mpeg")
        raw = zipped(parts)

        self._assert_strict_hints_compat_and_validate_rejects(raw)
        res = inspect_presentation(raw, allow_office_compat=True)
        self.assertEqual(res["structural_validation"], "partial")
        codes = {(d["code"], d.get("part")) for d in res["diagnostics"]}
        self.assertIn(("unsupported_media_skipped", "ppt/media/intro.mp4"), codes)
        self.assertIn(("unsupported_media_skipped", "ppt/media/voice.mp3"), codes)
        self.assertEqual(res["slides"][0]["text"], ["第一页正文"])

    def test_2_corrupt_body_image_skipped_preserving_text(self):
        from pptx_core.validation import inspect_presentation
        from test_images import JPEG_BASELINE
        from test_validation import REL_BASE, add_default

        parts = self._two_slide_parts()
        parts["ppt/media/broken.jpg"] = JPEG_BASELINE[:-5] + b"GARBAGE"
        add_default(parts, "jpg", "image/jpeg")
        self._add_rel(parts, "ppt/slides/_rels/slide1.xml.rels", "rBrokenImg", REL_BASE + "image", "../media/broken.jpg")
        raw = zipped(parts)

        self._assert_strict_hints_compat_and_validate_rejects(raw)
        res = inspect_presentation(raw, allow_office_compat=True)
        self.assertEqual(res["structural_validation"], "partial")
        self.assertTrue(any(d["code"] == "invalid_media_skipped" and d["part"] == "ppt/media/broken.jpg" for d in res["diagnostics"]))
        self.assertEqual(res["slides"][0]["text"], ["第一页正文"])

    def test_3_malformed_external_link_and_external_media_skipped(self):
        from pptx_core.validation import inspect_presentation
        from test_validation import REL_BASE

        parts = self._two_slide_parts()
        self._add_rel(parts, "ppt/slides/_rels/slide1.xml.rels", "rBadUrl", REL_BASE + "hyperlink",
                      "https://example.invalid/文档 名称.pdf", TargetMode="External")
        self._add_rel(parts, "ppt/slides/_rels/slide1.xml.rels", "rExtVid", REL_BASE + "video",
                      "https://example.invalid/demo.mp4", TargetMode="External")
        raw = zipped(parts)

        self._assert_strict_hints_compat_and_validate_rejects(raw)
        res = inspect_presentation(raw, allow_office_compat=True)
        self.assertEqual(res["structural_validation"], "partial")
        codes = {d["code"] for d in res["diagnostics"]}
        self.assertIn("malformed_external_link_skipped", codes)
        self.assertIn("external_media_skipped", codes)
        self.assertEqual(res["slides"][0]["text"], ["第一页正文"])

    def test_4_dangling_content_type_override_ignored(self):
        from pptx_core.validation import inspect_presentation
        from test_validation import replace_xml

        parts = self._two_slide_parts()
        ct = ET.fromstring(parts["[Content_Types].xml"])
        ET.SubElement(ct, "{http://schemas.openxmlformats.org/package/2006/content-types}Override",
                      PartName="/ppt/slides/slide99.xml",
                      ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml")
        replace_xml(parts, "[Content_Types].xml", ct)
        raw = zipped(parts)

        self._assert_strict_hints_compat_and_validate_rejects(raw)
        res = inspect_presentation(raw, allow_office_compat=True)
        self.assertEqual(res["structural_validation"], "partial")
        self.assertTrue(any(d["code"] == "dangling_content_type_override" and d["part"] == "ppt/slides/slide99.xml"
                            for d in res["diagnostics"]))
        self.assertEqual(res["slide_count"], 2)

    def test_5_duplicate_shape_id_degraded_in_compat_mode(self):
        from pptx_core.validation import inspect_presentation

        parts = self._two_slide_parts()
        dup_shape = SHAPE + SHAPE.replace("季度收入 &amp; Growth", "重复ID形状文本")
        parts["ppt/slides/slide1.xml"] = slide_xml(dup_shape).encode("utf-8")
        raw = zipped(parts)

        self._assert_strict_hints_compat_and_validate_rejects(raw)
        res = inspect_presentation(raw, allow_office_compat=True)
        self.assertEqual(res["structural_validation"], "partial")
        self.assertTrue(any(d["code"] == "duplicate_shape_id" for d in res["diagnostics"]))
        self.assertIn("重复ID形状文本", res["slides"][0]["text"])

    def test_6_unresolved_non_core_rid_skipped_while_core_rid_stays_blocked(self):
        from pptx_core.validation import ValidationError, inspect_presentation
        from test_package import NAMESPACES
        from test_validation import replace_xml

        parts = self._two_slide_parts()
        ns_a = "http://schemas.openxmlformats.org/drawingml/2006/main"
        ns_r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        s1 = ET.fromstring(parts["ppt/slides/slide1.xml"])
        cnv = s1.find(".//p:sp/p:nvSpPr/p:cNvPr", NAMESPACES)
        ET.SubElement(cnv, f"{{{ns_a}}}hlinkClick", {f"{{{ns_r}}}id": "rMissingLink"})
        replace_xml(parts, "ppt/slides/slide1.xml", s1)
        raw = zipped(parts)

        self._assert_strict_hints_compat_and_validate_rejects(raw)
        res = inspect_presentation(raw, allow_office_compat=True)
        self.assertEqual(res["structural_validation"], "partial")
        self.assertTrue(any(d["code"] == "unresolved_relationship_skipped" and d["id"] == "rMissingLink"
                            for d in res["diagnostics"]))
        self.assertEqual(res["slides"][0]["text"], ["第一页正文"])

        bad_core = self._two_slide_parts()
        pres = ET.fromstring(bad_core["ppt/presentation.xml"])
        first_sld = pres.find("p:sldIdLst/p:sldId", NAMESPACES)
        first_sld.set(f"{{{ns_r}}}id", "rMissingSlide")
        replace_xml(bad_core, "ppt/presentation.xml", pres)
        with self.assertRaises(ValidationError):
            inspect_presentation(zipped(bad_core), allow_office_compat=True)

    def test_7_notes_defect_and_empty_presentation_degrade_cleanly(self):
        from pptx_core.validation import inspect_presentation
        from test_package import NAMESPACES
        from test_validation import replace_xml

        parts = self._two_slide_parts()
        notes_rel_path = next(p for p in parts if p.startswith("ppt/notesSlides/_rels/") and p.endswith(".rels"))
        nrels = ET.fromstring(parts[notes_rel_path])
        for rel in list(nrels):
            if rel.get("Type", "").endswith("/notesMaster"):
                nrels.remove(rel)
        replace_xml(parts, notes_rel_path, nrels)
        raw_notes = zipped(parts)

        self._assert_strict_hints_compat_and_validate_rejects(raw_notes)
        res_notes = inspect_presentation(raw_notes, allow_office_compat=True)
        self.assertEqual(res_notes["structural_validation"], "partial")
        self.assertTrue(any(d["code"] == "notes_unavailable" and d["slide"] == 2 for d in res_notes["diagnostics"]))
        self.assertEqual(res_notes["slides"][1]["text"], ["第二页正文"])
        self.assertEqual(res_notes["slides"][1]["notes"], [])

        empty_parts = self._two_slide_parts()
        pres = ET.fromstring(empty_parts["ppt/presentation.xml"])
        roster = pres.find("p:sldIdLst", NAMESPACES)
        roster.clear()
        replace_xml(empty_parts, "ppt/presentation.xml", pres)
        raw_empty = zipped(empty_parts)

        self._assert_strict_hints_compat_and_validate_rejects(raw_empty)
        res_empty = inspect_presentation(raw_empty, allow_office_compat=True)
        self.assertEqual(res_empty["structural_validation"], "partial")
        self.assertEqual(res_empty["slide_count"], 0)
        self.assertEqual(res_empty["slides"], [])
        self.assertTrue(any(d["code"] == "empty_presentation" for d in res_empty["diagnostics"]))

    def test_8_non_xlsx_embedding_and_corrupt_workbook_skipped(self):
        from pptx_core.validation import inspect_presentation
        from test_validation import REL_BASE, add_default, workbook_parts

        parts = self._two_slide_parts()
        parts["ppt/embeddings/oleObject1.bin"] = b"embedded-ole-payload"
        add_default(parts, "bin", "application/vnd.openxmlformats-officedocument.oleObject")
        self._add_rel(parts, "ppt/slides/_rels/slide1.xml.rels", "rOle1", REL_BASE + "oleObject", "../embeddings/oleObject1.bin")
        raw_ole = zipped(parts)

        self._assert_strict_hints_compat_and_validate_rejects(raw_ole)
        res_ole = inspect_presentation(raw_ole, allow_office_compat=True)
        self.assertEqual(res_ole["structural_validation"], "partial")
        self.assertTrue(any(d["code"] == "embedded_object_skipped" and d["part"] == "ppt/embeddings/oleObject1.bin"
                            for d in res_ole["diagnostics"]))
        self.assertEqual(res_ole["slides"][0]["text"], ["第一页正文"])

        wb_parts = self._two_slide_parts()
        wb = workbook_parts()
        wb["xl/worksheets/sheet1.xml"] = b"<not-a-worksheet/>"
        wb_parts["ppt/embeddings/chart1.xlsx"] = zipped(wb)
        add_default(wb_parts, "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        raw_wb = zipped(wb_parts)

        self._assert_strict_hints_compat_and_validate_rejects(raw_wb)
        res_wb = inspect_presentation(raw_wb, allow_office_compat=True)
        self.assertEqual(res_wb["structural_validation"], "partial")
        self.assertTrue(any(d["code"] == "embedded_workbook_skipped" and d["part"] == "ppt/embeddings/chart1.xlsx"
                            for d in res_wb["diagnostics"]))
        self.assertEqual(res_wb["slides"][0]["text"], ["第一页正文"])

    def test_9_single_slide_and_auxiliary_xml_parse_error_isolated(self):
        from pptx_core.validation import inspect_presentation

        parts = self._two_slide_parts()
        parts["ppt/slides/slide1.xml"] = b"<p:sld><unclosed>"
        parts["docProps/app.xml"] = b"<Properties><broken"
        raw = zipped(parts)

        self._assert_strict_hints_compat_and_validate_rejects(raw)
        res = inspect_presentation(raw, allow_office_compat=True)
        self.assertEqual(res["structural_validation"], "partial")
        codes = {d["code"] for d in res["diagnostics"]}
        self.assertIn("slide_parse_failed", codes)
        self.assertIn("auxiliary_xml_parse_failed", codes)
        self.assertEqual(res["slides"][0]["text"], [])
        self.assertEqual(res["slides"][0]["content_assessment"]["diagnostics"][0]["code"], "slide_parse_failed")
        self.assertEqual(res["slides"][1]["text"], ["第二页正文"])
        self.assertEqual(res["slides"][1]["notes"], ["第二页备注"])

    def test_security_red_lines_remain_fail_closed_under_compat(self):
        from pptx_core.validation import ValidationError, inspect_presentation
        from test_validation import REL_BASE, add_default, workbook_parts

        macro = self._two_slide_parts()
        macro["ppt/vbaProject.bin"] = b"vba"
        add_default(macro, "bin", "application/vnd.ms-office.vbaProject")
        with self.assertRaises(ValidationError) as err:
            inspect_presentation(zipped(macro), allow_office_compat=True)
        self.assertNotIn("--allow-office-compat", str(err.exception))

        ax = self._two_slide_parts()
        ax["ppt/activeX/activeX1.xml"] = b"<ax/>"
        add_default(ax, "xml", "application/xml")
        self._add_rel(ax, "ppt/slides/_rels/slide1.xml.rels", "rAx", REL_BASE + "activeXControl", "../activeX/activeX1.xml")
        with self.assertRaises(ValidationError):
            inspect_presentation(zipped(ax), allow_office_compat=True)

        dtd_payload = b"<!DOCTYPE sld><sld/>"
        xxe = self._two_slide_parts()
        xxe["ppt/slides/slide1.xml"] = dtd_payload
        with self.assertRaises(ValidationError):
            inspect_presentation(zipped(xxe), allow_office_compat=True)

        wb_xxe = self._two_slide_parts()
        wb = workbook_parts()
        wb["xl/worksheets/sheet1.xml"] = dtd_payload
        wb_xxe["ppt/embeddings/bad.xlsx"] = zipped(wb)
        add_default(wb_xxe, "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        with self.assertRaises(ValidationError):
            inspect_presentation(zipped(wb_xxe), allow_office_compat=True)


if __name__ == "__main__":
    unittest.main()
