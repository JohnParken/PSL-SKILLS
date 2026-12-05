"""Regression tests for the in-memory selectable PPTX AI notice."""

from __future__ import annotations

import hashlib
import io
import json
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

import tl_pptx
from pptx_ai_notice import NOTICE_TEXT, add_ai_notice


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

    def test_tl_quick_marks_candidate_before_publication_and_digest(self) -> None:
        candidate = _package([_slide_xml(), _slide_xml()])
        spec = {"schema": "tl-pptx.quick.v1", "slides": [
            {"layout": "cover", "title": "两页速览"},
            {"layout": "table", "title": "核验范围", "columns": ["项目"],
             "rows": [["每页均有可编辑提示"]]},
        ]}
        previous = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            os.chdir(directory)
            try:
                with patch.object(tl_pptx, "_assemble_conversion_sources",
                                  return_value=(candidate, {"structural_validation": "passed"})):
                    result, code = tl_pptx.quick(
                        "marked.pptx", io.BytesIO(json.dumps(spec, ensure_ascii=False).encode("utf-8")),
                        ai_notice=True,
                    )
                artifact = Path("marked.pptx")
                marked = artifact.read_bytes()
            finally:
                os.chdir(previous)
        self.assertIn(code, (0, 3), result)
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["publication"]["published"])
        self.assertEqual(result["validation"]["ai_notice"]["slide_count"], 2)
        self.assertEqual(result["validation"]["ai_notice"]["added"], 2)
        self.assertEqual(result["sha256"], hashlib.sha256(marked).hexdigest())
        self.assertEqual(len(_notice_shapes(marked, 1)), 1)
        self.assertEqual(len(_notice_shapes(marked, 2)), 1)

    def test_cli_forwards_ai_notice_for_each_pptx_write_command(self) -> None:
        cases = (
            ("convert", ["result.pptx", "source.svg"]),
            ("build", ["result.pptx", "manifest.json"]),
            ("quick", ["result.pptx"]),
            ("rebuild", ["result.pptx", "manifest.json"]),
        )
        for command, arguments in cases:
            with self.subTest(command=command):
                with patch.object(tl_pptx, "environment_check"), patch.object(
                        tl_pptx, command, return_value=({"status": "error"}, 1)) as operation:
                    with patch("sys.stdout", new_callable=io.StringIO), patch(
                            "sys.stdin", new=io.TextIOWrapper(io.BytesIO(b""), encoding="utf-8")):
                        self.assertEqual(tl_pptx.main([command, *arguments, "--ai-notice"]), 1)
                self.assertTrue(operation.call_args.kwargs["ai_notice"])


if __name__ == "__main__":
    unittest.main()
