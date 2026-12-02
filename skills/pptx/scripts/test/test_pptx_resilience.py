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

        strict = self.assert_failure("inspect", "webp-media.pptx")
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

        strict = self.assert_failure("inspect", "mce-no-fallback.pptx")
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

        strict = self.assert_failure("inspect", "bad-smartart.pptx")
        self.assertEqual(strict["error"].get("retry_with"), "--allow-office-compat")
        proc, compat = self.invoke("inspect", "bad-smartart.pptx", "--allow-office-compat")
        self.assertEqual(proc.returncode, 0, compat)
        self.assertEqual(compat["slides"][0]["text"], ["季度收入 & Growth"])
        self.assertEqual(compat["slides"][0]["content_assessment"]["status"], "partial")
        self.assertEqual(compat["slides"][0]["content_assessment"]["diagnostics"][0]["code"], "smartart_unavailable")


if __name__ == "__main__":
    unittest.main()
