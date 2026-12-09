"""Regression tests for the in-memory selectable PPTX AI notice."""

from __future__ import annotations

import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from xml.etree import ElementTree as ET

TEST_ROOT = Path(__file__).resolve().parent
SCRIPTS_ROOT = TEST_ROOT.parent
sys.path[:0] = [str(TEST_ROOT), str(SCRIPTS_ROOT)]

import pptx
from pptx_ai_notice import NOTICE_TEXT, add_ai_notice
from pptx_core import runtime


P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
NAMESPACES = {"p": P_NS, "a": A_NS, "r": R_NS, "rel": REL_NS}
SLIDE_WIDTH = 12192000
SLIDE_HEIGHT = 6858000


def _shape(identifier: int, name: str, x: int, y: int, width: int, height: int,
           text: str) -> str:
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{identifier}" name="{name}"/>'
        '<p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{width}" cy="{height}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="zh-CN" sz="900"/>'
        f'<a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>'
    )


def _slide_xml(shapes: str = "") -> bytes:
    return (
        f'<p:sld xmlns:p="{P_NS}" xmlns:a="{A_NS}" xmlns:r="{R_NS}">'
        '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/>'
        '<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
        f'{shapes}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
    ).encode("utf-8")


def _package(slides: list[bytes]) -> bytes:
    parts = {
        "[Content_Types].xml": b"<Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'/>",
        "_rels/.rels": b"<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'/>",
        "ppt/presentation.xml": (
            f'<p:presentation xmlns:p="{P_NS}" xmlns:r="{R_NS}">'
            '<p:sldIdLst>' + "".join(
                f'<p:sldId id="{256 + index}" r:id="rId{index + 1}"/>'
                for index in range(len(slides))
            ) + f'</p:sldIdLst><p:sldSz cx="{SLIDE_WIDTH}" cy="{SLIDE_HEIGHT}"/></p:presentation>'
        ).encode("utf-8"),
        "ppt/_rels/presentation.xml.rels": (
            f'<Relationships xmlns="{REL_NS}">' + "".join(
                f'<Relationship Id="rId{index + 1}" Type="{R_NS}/slide" '
                f'Target="slides/slide{index + 1}.xml"/>'
                for index in range(len(slides))
            ) + '</Relationships>'
        ).encode("utf-8"),
        "ppt/notesSlides/notesSlide1.xml": b"<notes>preserve this part</notes>",
        "ppt/slides/_rels/slide1.xml.rels": b"<Relationships>preserve this relationship</Relationships>",
    }
    parts.update({f"ppt/slides/slide{index}.xml": slide for index, slide in enumerate(slides, 1)})
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in parts.items():
            archive.writestr(name, payload)
    return stream.getvalue()


def _parts(payload: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(payload), "r") as archive:
        return {info.filename: archive.read(info) for info in archive.infolist()}


def _notice_shapes(payload: bytes, slide_number: int) -> list[ET.Element]:
    slide = ET.fromstring(_parts(payload)[f"ppt/slides/slide{slide_number}.xml"])
    return [shape for shape in slide.findall("p:cSld/p:spTree/p:sp", NAMESPACES)
            if _notice_text(shape) == NOTICE_TEXT]


def _notice_text(shape: ET.Element) -> str:
    return "".join(item.text or "" for item in shape.findall(".//a:t", NAMESPACES))


class AiNoticeTests(unittest.TestCase):
    def test_alternate_prefix_and_direct_extension_list_keep_schema_order(self) -> None:
        source_slide = _slide_xml().replace(
            b"</p:spTree>", b"<p:extLst><p:ext uri='urn:test'/></p:extLst></p:spTree>", 1
        )
        source_slide = (source_slide.replace(b"xmlns:p=", b"xmlns:q=")
                        .replace(b"xmlns:a=", b"xmlns:d=")
                        .replace(b"<p:", b"<q:").replace(b"</p:", b"</q:")
                        .replace(b"<a:", b"<d:").replace(b"</a:", b"</d:"))
        marked, result = add_ai_notice(_package([source_slide]))
        slide = ET.fromstring(_parts(marked)["ppt/slides/slide1.xml"])
        tree = slide.find("q:cSld/q:spTree", {"q": P_NS})
        children = list(tree)
        notice_index = next(index for index, shape in enumerate(children)
                            if shape.tag == f"{{{P_NS}}}sp" and _notice_text(shape) == NOTICE_TEXT)
        extension_index = next(index for index, shape in enumerate(children)
                               if shape.tag == f"{{{P_NS}}}extLst")
        self.assertLess(notice_index, extension_index)
        self.assertEqual(result["added"], 1)
        self.assertEqual(len(_notice_shapes(marked, 1)), 1)

    def test_two_slides_use_free_corner_and_preserve_other_parts(self) -> None:
        occupied = _shape(2, "Page Number", SLIDE_WIDTH - 300000,
                          SLIDE_HEIGHT - 250000, 180000, 100000, "1")
        source = _package([_slide_xml(occupied), _slide_xml()])
        original_parts = _parts(source)

        marked, result = add_ai_notice(source)

        self.assertEqual(result, {"status": "passed", "text": NOTICE_TEXT,
                                  "slide_count": 2, "added": 2, "already_present": 0})
        marked_parts = _parts(marked)
        for name, payload in original_parts.items():
            if not name.startswith("ppt/slides/slide") or not name.endswith(".xml"):
                self.assertEqual(marked_parts[name], payload, name)
        first, = _notice_shapes(marked, 1)
        second, = _notice_shapes(marked, 2)
        first_x = int(first.find("p:spPr/a:xfrm/a:off", NAMESPACES).get("x"))
        second_x = int(second.find("p:spPr/a:xfrm/a:off", NAMESPACES).get("x"))
        self.assertLess(first_x, SLIDE_WIDTH // 2)
        self.assertGreater(second_x, SLIDE_WIDTH // 2)
        self.assertEqual(first.find("p:nvSpPr/p:cNvSpPr", NAMESPACES).get("txBox"), "1")
        self.assertEqual(first.find("p:spPr/a:solidFill/a:srgbClr", NAMESPACES).get("val"), "17365D")
        self.assertEqual(first.find(".//a:rPr/a:solidFill/a:srgbClr", NAMESPACES).get("val"), "FFFFFF")

    def test_exact_existing_notice_is_recognized_and_application_is_idempotent(self) -> None:
        existing = _shape(2, "Authored Notice", 100000, 100000, 3000000, 350000, NOTICE_TEXT)
        source = _package([_slide_xml(existing), _slide_xml()])

        marked, first = add_ai_notice(source)
        repeated, second = add_ai_notice(marked)

        self.assertEqual(first["already_present"], 1)
        self.assertEqual(first["added"], 1)
        self.assertEqual(second["already_present"], 2)
        self.assertEqual(second["added"], 0)
        self.assertEqual(repeated, marked)
        self.assertEqual(len(_notice_shapes(marked, 1)), 1)
        self.assertEqual(len(_notice_shapes(marked, 2)), 1)

    def test_legacy_create_flag_marks_dry_run_and_absent_flag_keeps_candidate_bytes(self) -> None:
        candidate = _package([_slide_xml(), _slide_xml()])
        deck = type("Deck", (), {"sanitize_control_chars": False,
                                 "layout_warnings": [], "sanitized_control_chars": 0})()
        previous = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            os.chdir(directory)
            try:
                with patch.object(runtime, "load_deck", return_value=deck), \
                        patch.object(runtime, "render_deck", return_value=candidate), \
                        patch.object(runtime, "validate_presentation", return_value={
                            "slide_count": 2, "structural_validation": "passed"}):
                    flagged = runtime.create("-", "preview.pptx", dry_run=True, ai_notice=True)
                    plain = runtime.create("-", "preview.pptx", dry_run=True)
            finally:
                os.chdir(previous)
        self.assertEqual(flagged["ai_notice"]["slide_count"], 2)
        self.assertEqual(flagged["ai_notice"]["added"], 2)
        self.assertEqual(plain["sha256"], __import__("hashlib").sha256(candidate).hexdigest())
        self.assertNotIn("ai_notice", plain)

    def test_generated_layout_content_avoids_ai_notice_across_canvas_sizes(self):
        from diagram_cases import diagram_slides
        from test_workflow import WorkflowTests, image_png
        from pptx_ai_notice import _bounds, _overlap_area

        canvas = [
            {"layout": "cover", "title": "封面", "meta": "范围"},
            {"layout": "section", "title": "分节", "subtitle": "实施"},
            {"layout": "bullets", "title": "要点", "bullets": ["执行"], "summary": "总结"},
            {"layout": "two_column", "title": "比较", "left": {"bullets": ["甲"]}, "right": {"bullets": ["乙"]}},
            {"layout": "cards", "title": "卡片", "cards": [{"heading": "甲"}, {"heading": "乙"}]},
            {"layout": "timeline", "title": "时间线", "steps": [{"title": "前"}, {"title": "后"}]},
            {"layout": "metrics", "title": "指标", "metrics": [{"label": "覆盖率", "value": "50%", "progress": 0.5}]},
            {"layout": "table", "title": "表格", "rows": [["甲", "乙"]]},
            {"layout": "chart", "title": "图表", "chart": {"type": "column", "categories": ["甲"],
                "series": [{"name": "数量", "values": [3]}]}},
            {"layout": "image", "title": "图片", "image_path": "sample.png", "caption": "说明"},
            *diagram_slides(),
        ]
        cli = WorkflowTests()
        cli.setUp()
        self.addCleanup(cli.tearDown)
        (cli.root / "sample.png").write_bytes(image_png())
        for width, height in ((1280, 720), (480, 360), (480, 180)):
            name = f"safe-{width}x{height}.pptx"
            process, result = cli.invoke("create", "-", name, "--ai-notice", "--readback", payload={
                "schema": "psl.pptx.v1", "width": width, "height": height, "theme": "slate_dark", "slides": canvas})
            self.assertEqual(process.returncode, 0, result)
            self.assertTrue(result["readback"]["verified"])
            payload = (cli.root / name).read_bytes()
            repeated, notice_result = add_ai_notice(payload)
            self.assertEqual(repeated, payload)
            self.assertEqual(notice_result["already_present"], len(canvas))
            for idx, source in enumerate(canvas, 1):
                with self.subTest(width=width, height=height, layout=source["layout"]):
                    slide = ET.fromstring(_parts(payload)[f"ppt/slides/slide{idx}.xml"])
                    tree = slide.find("p:cSld/p:spTree", NAMESPACES)
                    [notice] = _notice_shapes(payload, idx)
                    bounds = _bounds(notice)
                    self.assertGreater(bounds[0], 50000)
                    overlaps = []
                    for shape in tree:
                        if _notice_text(shape) == _notice_text(notice):
                            continue
                        rect = _bounds(shape)
                        if rect == (0, 0, width * 9525, height * 9525):
                            continue  # full-slide background
                        if _overlap_area(rect, bounds):
                            overlaps.append((_notice_text(shape), rect))
                    self.assertEqual(overlaps, [])

    def test_cli_forwards_ai_notice_for_create(self) -> None:
        with patch.object(pptx, "environment"), patch.object(
                pptx, "create", return_value={"dry_run": True, "written": False}) as create_call:
            with patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(pptx.main(["create", "-", "preview.pptx", "--dry-run", "--ai-notice"]), 0)
        self.assertTrue(create_call.call_args.kwargs["ai_notice"])


if __name__ == "__main__":
    unittest.main()
