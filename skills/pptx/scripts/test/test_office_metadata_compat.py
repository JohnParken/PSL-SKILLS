"""Exercise narrow metadata compatibility through the real CLI."""

from __future__ import annotations

import sys
import unittest
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from pptx_core.package import ConvertedSlide, build_presentation
from test_images import JPEG_BASELINE
from test_package import NAMESPACES, SHAPE, read_parts, slide_xml
from test_validation import REL_BASE, REL_NS, add_default, replace_xml, workbook_parts, zipped
import test_workflow


PRINTER_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.printerSettings"
THUMBNAIL_REL = REL_NS + "/metadata/thumbnail"
THUMBNAIL = "docProps/thumbnail.jpeg"
PRINTER = "ppt/printerSettings/printerSettings1.bin"
CUSTOM_XML = "customXml/item2.xml"


def add_relation(parts, rels_path, identifier, kind, target, **attrs):
    root = ET.fromstring(parts[rels_path])
    ET.SubElement(root, f"{{{REL_NS}}}Relationship", Id=identifier, Type=kind, Target=target, **attrs)
    replace_xml(parts, rels_path, root)


def decorate_thumbnail(parts, padding=b"\x00\x01\x00"):
    parts[THUMBNAIL] = JPEG_BASELINE + padding
    add_default(parts, "jpeg", "image/jpeg")
    add_relation(parts, "_rels/.rels", "rThumb", THUMBNAIL_REL, THUMBNAIL)


class OfficeMetadataCompatTests(unittest.TestCase):
    root: Path

    setUp = test_workflow.WorkflowTests.setUp
    tearDown = test_workflow.WorkflowTests.tearDown
    invoke = test_workflow.WorkflowTests.invoke
    assert_failure = test_workflow.WorkflowTests.assert_failure

    def save(self, members, name="metadata.pptx"):
        (self.root / name).write_bytes(zipped(members))
        return name

    @staticmethod
    def deck():
        return read_parts(build_presentation([ConvertedSlide(slide_xml(SHAPE))] * 6))

    def test_printer_counts_body_and_cursor(self):
        members = self.deck()
        baseline = self.save(members, "baseline.pptx")
        add_default(members, "bin", PRINTER_TYPE)
        for number in range(1, 26):
            part = f"printerSettings/printerSettings{number}.bin"
            members[f"ppt/{part}"] = b"Printer preference bytes"
            add_relation(members, "ppt/_rels/presentation.xml.rels", f"rPrinter{number}", REL_BASE + "printerSettings", part)
        name = self.save(members)
        digest = sha256((self.root / name).read_bytes()).hexdigest()
        self.assert_failure("inspect", name, "--strict")
        self.assert_failure("validate", name)
        proc, result = self.invoke("inspect", name, "--allow-office-compat", "--max-output-bytes", "1100")
        self.assertEqual(proc.returncode, 3, result)
        self.assertEqual(result["structural_validation"], "partial")
        expected = [{"code": "printer_settings_skipped", "scope": "presentation", "count": 25}]
        self.assertEqual(result["diagnostics"], expected)
        slides = list(result["slides"])
        cursor = result["pagination"]["next_cursor"]
        self.assertIsNotNone(cursor)
        while cursor is not None:
            proc, result = self.invoke("inspect", name, "--allow-office-compat", "--max-output-bytes", "1100", "--cursor", cursor)
            self.assertEqual(proc.returncode, 3, result)
            self.assertEqual(result["diagnostics"], expected)
            self.assertEqual(result["sha256"], digest)
            slides.extend(result["slides"])
            cursor = result["pagination"]["next_cursor"]
        self.assertTrue(result["pagination"]["complete"])
        self.assertEqual(slides, self.invoke("inspect", baseline, "--full")[1]["slides"])
        self.assertEqual(sha256((self.root / name).read_bytes()).hexdigest(), digest)

    def test_missing_notes_roster_uses_one_checked_presentation_relationship(self):
        members = read_parts(build_presentation([ConvertedSlide(slide_xml(SHAPE), notes="原备注")]))
        presentation = ET.fromstring(members["ppt/presentation.xml"])
        roster = presentation.find("p:notesMasterIdLst", NAMESPACES)
        presentation.remove(roster)
        replace_xml(members, "ppt/presentation.xml", presentation)
        name = self.save(members)
        self.assert_failure("inspect", name, "--notes", "include", "--strict")
        self.assert_failure("validate", name)
        proc, result = self.invoke("inspect", name, "--notes", "include", "--allow-office-compat")
        self.assertEqual(proc.returncode, 3, result)
        self.assertEqual(result["slides"][0]["notes"], ["原备注"])
        self.assertEqual(result["diagnostics"], [
            {"code": "notes_master_roster_missing", "scope": "presentation", "count": 1},
        ])

        # A duplicate relationship or a present but empty roster is still rejected.
        duplicate = dict(members)
        add_relation(duplicate, "ppt/_rels/presentation.xml.rels", "rExtraNotes",
                     REL_BASE + "notesMaster", "notesMasters/notesMaster1.xml")
        self.assert_failure("inspect", self.save(duplicate), "--allow-office-compat")
        roster.clear()
        presentation.insert(1, roster)
        replace_xml(members, "ppt/presentation.xml", presentation)
        proc, empty_roster = self.invoke("inspect", self.save(members), "--allow-office-compat")
        self.assertEqual(proc.returncode, 3, empty_roster)
        self.assertTrue(any(d["code"] == "notes_unavailable" for d in empty_roster["diagnostics"]))
        self.assertEqual(empty_roster["slides"][0].get("notes", []), [])

    def test_package_thumbnail_and_embedded_workbook_thumbnail(self):
        members = self.deck()
        decorate_thumbnail(members)
        add_default(members, "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        workbook = workbook_parts()
        decorate_thumbnail(workbook)
        for number in range(2):
            members[f"ppt/embeddings/workbook{number}.xlsx"] = zipped(workbook)
        name = self.save(members)
        self.assert_failure("inspect", name, "--strict", "--allow-png-zero-padding")
        proc, result = self.invoke("inspect", name, "--allow-office-compat")
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(result["slides"][0]["text"], ["季度收入 & Growth"])
        self.assertEqual(result["diagnostics"], [
            {"code": "thumbnail_jpeg_padding_skipped", "scope": "embedded_xlsx", "count": 2},
            {"code": "thumbnail_jpeg_padding_skipped", "scope": "presentation", "count": 1},
        ])
        workbook["xl/worksheets/sheet1.xml"] = b"<not-a-worksheet/>"
        members["ppt/embeddings/workbook0.xlsx"] = zipped(workbook)
        proc, skipped_wb = self.invoke("inspect", self.save(members), "--allow-office-compat")
        self.assertEqual(proc.returncode, 3, skipped_wb)
        self.assertTrue(any(d["code"] == "embedded_workbook_skipped" for d in skipped_wb["diagnostics"]))

    def test_custom_xml_ignores_inert_instructions_not_the_xml_checks(self):
        members = self.deck()
        members[CUSTOM_XML] = b'<?xml version="1.0"?><?mso-contentType some-private-metadata?><metadata/>'
        add_relation(members, "ppt/_rels/presentation.xml.rels", "rMetadata", REL_BASE + "customXml", "../" + CUSTOM_XML)
        name = self.save(members)
        self.assert_failure("validate", name)
        self.assert_failure("inspect", name, "--strict")
        proc, result = self.invoke("inspect", name, "--allow-office-compat")
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(result["slides"][0]["text"], ["季度收入 & Growth"])
        self.assertEqual(result["diagnostics"], [{"code": "custom_xml_pi_skipped", "scope": "presentation", "count": 1}])
        self.assertNotIn("some-private-metadata", proc.stdout)
        for bad in (b"<?mso-contentType data?><metadata>", b"<!DOCTYPE metadata><metadata/>",
                    b'<?xml-stylesheet href="theme.xsl"?><metadata/>'):
            with self.subTest(bad=bad):
                members[CUSTOM_XML] = bad
                self.assert_failure("inspect", self.save(members), "--allow-office-compat")
        members[CUSTOM_XML] = b"<?mso-contentType something?><metadata/>"
        members["ppt/slides/slide1.xml"] = b"<?mso-contentType something?>" + members["ppt/slides/slide1.xml"]
        self.assert_failure("inspect", self.save(members), "--allow-office-compat")

    def test_padding_exception_is_not_a_slide_image_exception(self):
        members = self.deck()
        decorate_thumbnail(members, padding=b"\0" * 1024)
        proc, _ = self.invoke("inspect", self.save(members), "--allow-office-compat")
        self.assertEqual(proc.returncode, 3)
        for size in (1025, 5305, 32768):
            with self.subTest(allowed_zero_padding=size):
                members[THUMBNAIL] = JPEG_BASELINE + b"\0" * size
                self.assert_failure("inspect", self.save(members), "--strict")
                proc, result = self.invoke("inspect", self.save(members), "--allow-office-compat")
                self.assertEqual(proc.returncode, 3)
                self.assertEqual(result["diagnostics"], [
                    {"code": "thumbnail_jpeg_padding_skipped", "scope": "presentation", "count": 1},
                ])
        for bad in (b"not-jpeg", JPEG_BASELINE[:-2],
                    JPEG_BASELINE + b"\0" * 32769,
                    JPEG_BASELINE + b"x" + b"\0" * 5304,
                    JPEG_BASELINE + b"\0" * 5304 + b"x"):
            with self.subTest(size=len(bad)):
                invalid = dict(members, **{THUMBNAIL: bad})
                self.assert_failure("inspect", self.save(invalid), "--allow-office-compat")
        disguised = dict(members)
        add_relation(disguised, "ppt/slides/_rels/slide1.xml.rels", "rMedia", REL_BASE + "image", "../../" + THUMBNAIL)
        self.assert_failure("inspect", self.save(disguised), "--allow-office-compat")
        members["ppt/media/photo.jpeg"] = members[THUMBNAIL]
        proc, skipped_img = self.invoke("inspect", self.save(members), "--allow-office-compat")
        self.assertEqual(proc.returncode, 3, skipped_img)
        self.assertTrue(any(d["code"] == "invalid_media_skipped" and d["part"] == "ppt/media/photo.jpeg" for d in skipped_img["diagnostics"]))

    def test_opaque_metadata_does_not_allow_arbitrary_binary_or_external_data(self):
        members = self.deck()
        members[PRINTER] = b"Printer preference bytes"
        add_default(members, "bin", PRINTER_TYPE)
        invalid = dict(members)
        invalid["ppt/media/other.bin"] = invalid.pop(PRINTER)
        self.assert_failure("inspect", self.save(invalid), "--allow-office-compat")
        add_relation(members, "ppt/_rels/presentation.xml.rels", "rPrinter",
                     REL_BASE + "printerSettings", "https://example.invalid/print.bin", TargetMode="External")
        self.assert_failure("inspect", self.save(members), "--allow-office-compat")


if __name__ == "__main__":
    unittest.main()
