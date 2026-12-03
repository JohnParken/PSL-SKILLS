"""Resilience tests: single-object/slide failures degrade to partial without aborting valid slides."""
from io import BytesIO
from pathlib import Path
import struct
import sys
import unittest
import zipfile

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from dps_fixtures import compound, container, presentation_streams, rec
from dps_cfb import CompoundFile
from dps_page import content_page
from dps_records import ReadError
from read_dps import read_bytes


def _binary_deck_with_chart_blob(blob, *, instance=1):
    def persist(pid, page_id):
        return rec(1011, struct.pack("<5I", pid, 0, 0, page_id, 0))

    def drawing(*shapes):
        root_shape = container(0xF004, rec(0xF009, bytes(16), version=1),
                               rec(0xF00A, struct.pack("<II", 1024, 5), version=2))
        return container(1036, container(0xF002, rec(0xF008, struct.pack("<II", len(shapes) + 1, 1026), instance=1),
                                         container(0xF003, root_shape, *shapes)))

    def text_shape(sid, text):
        shape = rec(0xF00A, struct.pack("<II", sid, 0xA00), version=2, instance=75)
        return container(0xF004, shape, rec(0xF00D, rec(3999, struct.pack("<I", 1))
                                            + rec(4000, text.encode("utf-16le"))))

    storage = rec(4113, blob, instance=instance)
    descriptor = rec(4035, struct.pack("<6I", 1, 0, 11, 14, 4, 0), version=1)
    document = container(1000, rec(1001, bytes(40)),
                         container(4080, persist(2, 256), persist(3, 257)),
                         container(1033, container(4044, descriptor)))
    chart_sp = rec(0xF00A, struct.pack("<II", 1026, 0xA10), version=2, instance=75)
    chart = container(0xF004, chart_sp, rec(0xF011, rec(3009, struct.pack("<I", 11))))
    slide1 = container(1006, rec(1007, bytes(24), version=2), drawing(text_shape(1027, "第一页正文"), chart))
    slide2 = container(1006, rec(1007, bytes(24), version=2), drawing(text_shape(1028, "第二页保留")))
    chunks = [document, slide1, slide2, storage]
    offsets = [sum(map(len, chunks[:i])) for i in range(4)]
    directory_pos = sum(map(len, chunks))
    directory = rec(6002, struct.pack("<5I", (4 << 20) | 1, *offsets))
    edit_pos = directory_pos + len(directory)
    edit = rec(4085, struct.pack("<6IHH", 256, 0x03000000, 0, directory_pos, 1, 5, 1, 0))
    current = rec(4086, struct.pack("<IIIHHBBHI", 20, 0xE391C05F, edit_pos, 0, 0x03F4, 3, 0, 0, 8))
    return compound({"Current User": current, "PowerPoint Document": b"".join([*chunks, directory, edit])})


def _zip_ooxml(members):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _base_ooxml(*, slide1_xml=None, notes1_xml=None):
    p_ns = "http://schemas.openxmlformats.org/presentationml/2006/main"
    a_ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
    r_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    ct_ns = "http://schemas.openxmlformats.org/package/2006/content-types"

    def make_slide(text):
        return (
            f'<p:sld xmlns:p="{p_ns}" xmlns:a="{a_ns}"><p:cSld><p:spTree>'
            f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
            f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="T"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>'
            f'</p:spTree></p:cSld></p:sld>'
        ).encode("utf-8")

    members = {
        "[Content_Types].xml": (
            f'<Types xmlns="{ct_ns}">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
            '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            '<Override PartName="/ppt/slides/slide2.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            + ('<Override PartName="/ppt/notesSlides/notesSlide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>' if notes1_xml is not None else '')
            + '</Types>'
        ).encode("utf-8"),
        "_rels/.rels": (
            f'<Relationships xmlns="{pkg_ns}">'
            f'<Relationship Id="rId1" Type="{r_ns}/officeDocument" Target="ppt/presentation.xml"/>'
            '</Relationships>'
        ).encode("utf-8"),
        "ppt/presentation.xml": (
            f'<p:presentation xmlns:p="{p_ns}" xmlns:r="{r_ns}"><p:sldIdLst>'
            '<p:sldId id="256" r:id="rId1"/><p:sldId id="257" r:id="rId2"/>'
            '</p:sldIdLst></p:presentation>'
        ).encode("utf-8"),
        "ppt/_rels/presentation.xml.rels": (
            f'<Relationships xmlns="{pkg_ns}">'
            f'<Relationship Id="rId1" Type="{r_ns}/slide" Target="slides/slide1.xml"/>'
            f'<Relationship Id="rId2" Type="{r_ns}/slide" Target="slides/slide2.xml"/>'
            '</Relationships>'
        ).encode("utf-8"),
        "ppt/slides/slide1.xml": slide1_xml if slide1_xml is not None else make_slide("首页正常正文"),
        "ppt/slides/slide2.xml": make_slide("第二页完整保留"),
    }
    if notes1_xml is not None:
        members["ppt/slides/_rels/slide1.xml.rels"] = (
            f'<Relationships xmlns="{pkg_ns}">'
            f'<Relationship Id="rNote1" Type="{r_ns}/notesSlide" Target="../notesSlides/notesSlide1.xml"/>'
            '</Relationships>'
        ).encode("utf-8")
        members["ppt/notesSlides/notesSlide1.xml"] = notes1_xml
    return _zip_ooxml(members)


class DpsResilienceTests(unittest.TestCase):
    """Exercise bounded partial recovery and fail-closed parser conditions."""

    def test_corrupt_embedded_chart_degrades_to_partial_without_blocking_slides(self):
        """Report a corrupt chart as partial while preserving slide text."""
        bad_blob = struct.pack("<I", 8) + b"not-valid-zlib"
        doc = read_bytes(_binary_deck_with_chart_blob(bad_blob, instance=1))
        self.assertEqual(doc["status"], "partial")
        self.assertEqual(len(doc["slides"]), 2)
        s1_texts = [b["text"] for b in doc["slides"][0].get("blocks", []) if b["kind"] == "paragraph"]
        self.assertIn("第一页正文", s1_texts)
        self.assertTrue(any(i["code"] == "chart_parse_failed" for i in doc["slides"][0].get("issues", [])))
        s2_texts = [b["text"] for b in doc["slides"][1].get("blocks", []) if b["kind"] == "paragraph"]
        self.assertEqual(s2_texts, ["第二页保留"])

    def test_encrypted_embedded_chart_still_fails_closed(self):
        """Reject an encrypted embedded chart without returning slide content."""
        enc_book = compound({"EncryptedPackage": b"protected"})
        with self.assertRaises(ReadError) as exc:
            read_bytes(_binary_deck_with_chart_blob(enc_book, instance=0))
        self.assertEqual(exc.exception.code, "encrypted_unsupported")

    def test_cfb_nonfatal_header_quirks_read_as_partial(self):
        """Preserve readable CFB content and report tolerated header quirks."""
        raw = bytearray(compound(presentation_streams()))
        raw[34:40] = b"\x02" * 6       # Nonzero reserved header bytes
        raw.extend(b"\x00" * 17)       # Trailing unaligned padding bytes
        doc = read_bytes(bytes(raw))
        self.assertEqual(doc["status"], "partial")
        codes = {i["code"] for i in doc["issues"]}
        self.assertEqual(codes, {
            "cfb_nonzero_reserved_header_bytes",
            "cfb_trailing_unaligned_bytes",
        })
        self.assertEqual(len(doc["slides"]), 2)

    def test_cfb_unreachable_empty_directory_entry_is_partial_for_presentations(self):
        """Keep live presentation streams when an empty CFB directory entry is unreachable."""
        raw = bytearray(compound({**presentation_streams(), "Unused": b""}))
        sector_size = 512
        directory_entry_size = 128
        directory_entry_index = 2
        right_sibling_offset = 72
        free_sector = 0xFFFFFFFF
        first_directory_sector = struct.unpack_from("<I", raw, 48)[0]
        directory_offset = (first_directory_sector + 1) * sector_size
        struct.pack_into("<I", raw,
                         directory_offset + directory_entry_index * directory_entry_size + right_sibling_offset,
                         free_sector)
        raw = bytes(raw)

        doc = read_bytes(raw)
        self.assertEqual(doc["status"], "partial")
        self.assertTrue(any(issue["code"] == "cfb_unreachable_directory_entries" for issue in doc["issues"]))
        self.assertEqual([slide["title"] for slide in doc["slides"]], ["首先显示", "保留的中文标题"])
        with self.assertRaisesRegex(ValueError, "Unreachable nonempty directory entries"):
            CompoundFile(raw)

    def test_ooxml_core_slide_relationship_decodes_space_target(self):
        """Resolve a percent-encoded space in a referenced core slide target."""
        with zipfile.ZipFile(BytesIO(_base_ooxml())) as zf:
            members = {name: zf.read(name) for name in zf.namelist()}
        members["ppt/slides/slide 1.xml"] = members.pop("ppt/slides/slide1.xml")
        members["[Content_Types].xml"] = members["[Content_Types].xml"].replace(
            b"/ppt/slides/slide1.xml", b"/ppt/slides/slide%201.xml")
        members["ppt/_rels/presentation.xml.rels"] = members["ppt/_rels/presentation.xml.rels"].replace(
            b'Target="slides/slide1.xml"', b'Target="slides/slide%201.xml"')

        doc = read_bytes(_zip_ooxml(members))
        self.assertEqual(doc["status"], "ok")
        self.assertEqual(doc["slides"][0]["blocks"][0]["text"], "首页正常正文")

    def test_ooxml_single_bad_slide_does_not_abort_remaining_slides(self):
        """Keep valid OOXML slides when one slide part has malformed XML."""
        doc = read_bytes(_base_ooxml(slide1_xml=b"<broken_xml"))
        self.assertEqual(doc["status"], "partial")
        self.assertEqual(len(doc["slides"]), 2)
        self.assertEqual(doc["slides"][0]["issues"], [{"code": "slide_parse_failed"}])
        self.assertEqual(doc["slides"][1]["blocks"][0]["text"], "第二页完整保留")

    def test_ooxml_single_bad_notes_preserves_slide_body(self):
        """Keep slide text when its related notes part is malformed."""
        doc = read_bytes(_base_ooxml(notes1_xml=b"<bad_notes"))
        self.assertEqual(doc["status"], "partial")
        self.assertEqual(doc["slides"][0]["blocks"][0]["text"], "首页正常正文")
        self.assertEqual(doc["slides"][0]["issues"], [{"code": "notes_unavailable"}])

    def test_high_frequency_slide_issues_are_aggregated_into_issues_summary(self):
        """Aggregate high-frequency visual-content gaps into bounded issue samples."""
        slides = [
            {"slide_number": i, "blocks": [{"kind": "paragraph", "text": f"页{i}"}],
             "issues": [{"code": "chart_parse_failed", "object": "chart"}]}
            for i in range(1, 16)
        ]
        doc = {"schema_version": "dps_document_v1", "format": "ms_ppt", "slides": slides,
               "issues": [], "status": "partial"}
        page = content_page(doc, "a" * 64)
        self.assertEqual(page["status"], "partial")
        self.assertEqual(page["issue_count"], 15)
        summary = page["issues_summary"]["chart_parse_failed"]
        self.assertEqual(summary["count"], 15)
        self.assertEqual(len(summary["samples"]), 3)
        self.assertEqual(summary["omitted_count"], 12)
        self.assertTrue(all("issues" not in s for s in page["slides"]))

    def test_cfb_orphan_sectors_and_unbacked_tail_fat_degrade_to_partial(self):
        """Tolerate unreferenced physical sectors and unbacked tail FAT slots on outer presentations."""
        raw = bytearray(compound(presentation_streams()))
        sector_count = len(raw) // 512 - 1
        fat_offset = 512 + sector_count * 4
        if fat_offset + 4 <= 1024:
            struct.pack_into("<I", raw, fat_offset, 0xFFFFFFFE)
        doc = read_bytes(bytes(raw))
        self.assertEqual(doc["status"], "partial")
        self.assertTrue(any(i["code"] == "cfb_unbacked_fat_entries" for i in doc["issues"]))
        self.assertEqual(len(doc["slides"]), 2)

    def test_ooxml_percent_encoded_media_and_duplicate_override_and_dirty_noncore_rel(self):
        """Accept safe %20 targets, skip non-core dirty rels and duplicate overrides, while blocking traversal."""
        p_ns = "http://schemas.openxmlformats.org/presentationml/2006/main"
        a_ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
        r_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        pkg_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
        ct_ns = "http://schemas.openxmlformats.org/package/2006/content-types"

        slide_xml = (
            f'<p:sld xmlns:p="{p_ns}" xmlns:a="{a_ns}"><p:cSld><p:spTree>'
            f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
            f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="T"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>兼容正文</a:t></a:r></a:p></p:txBody></p:sp>'
            f'</p:spTree></p:cSld></p:sld>'
        ).encode("utf-8")
        members = {
            "[Content_Types].xml": (
                f'<Types xmlns="{ct_ns}">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="png" ContentType="image/png"/>'
                '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
                '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
                '<Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
                '</Types>'
            ).encode("utf-8"),
            "_rels/.rels": (
                f'<Relationships xmlns="{pkg_ns}">'
                f'<Relationship Id="rId1" Type="{r_ns}/officeDocument" Target="ppt/presentation.xml"/>'
                '</Relationships>'
            ).encode("utf-8"),
            "ppt/presentation.xml": (
                f'<p:presentation xmlns:p="{p_ns}" xmlns:r="{r_ns}"><p:sldIdLst>'
                '<p:sldId id="256" r:id="rId1"/>'
                '</p:sldIdLst></p:presentation>'
            ).encode("utf-8"),
            "ppt/_rels/presentation.xml.rels": (
                f'<Relationships xmlns="{pkg_ns}">'
                f'<Relationship Id="rId1" Type="{r_ns}/slide" Target="slides/slide1.xml"/>'
                '</Relationships>'
            ).encode("utf-8"),
            "ppt/slides/slide1.xml": slide_xml,
            "ppt/media/image 1.png": b"fake-png",
            "ppt/slides/_rels/slide1.xml.rels": (
                f'<Relationships xmlns="{pkg_ns}">'
                f'<Relationship Id="rImg" Type="{r_ns}/image" Target="../media/image%201.png"/>'
                f'<Relationship Id="rDirty" Type="{r_ns}/hyperlink" Target=""/>'
                '</Relationships>'
            ).encode("utf-8"),
        }
        doc = read_bytes(_zip_ooxml(members))
        self.assertEqual(doc["status"], "partial")
        codes = {i["code"] for i in doc["issues"]}
        self.assertIn("content_type_quirk", codes)
        self.assertIn("relationship_skipped", codes)
        self.assertEqual(doc["slides"][0]["blocks"][0]["text"], "兼容正文")

        bad = dict(members)
        bad["ppt/_rels/presentation.xml.rels"] = (
            f'<Relationships xmlns="{pkg_ns}">'
            f'<Relationship Id="rId1" Type="{r_ns}/slide" Target="slides%2fslide1.xml"/>'
            '</Relationships>'
        ).encode("utf-8")
        with self.assertRaises(ReadError):
            read_bytes(_zip_ooxml(bad))

    def test_ooxml_ambiguous_notes_degrades_to_notes_unavailable(self):
        """Keep slide text when a slide has duplicate notesSlide relationships."""
        pkg_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
        r_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        raw = _base_ooxml(notes1_xml=b"<notes/>")
        with zipfile.ZipFile(BytesIO(raw)) as zf:
            members = {name: zf.read(name) for name in zf.namelist()}
        members["ppt/slides/_rels/slide1.xml.rels"] = (
            f'<Relationships xmlns="{pkg_ns}">'
            f'<Relationship Id="rNote1" Type="{r_ns}/notesSlide" Target="../notesSlides/notesSlide1.xml"/>'
            f'<Relationship Id="rNote2" Type="{r_ns}/notesSlide" Target="../notesSlides/notesSlide1.xml"/>'
            '</Relationships>'
        ).encode("utf-8")
        doc = read_bytes(_zip_ooxml(members))
        self.assertEqual(doc["status"], "partial")
        self.assertEqual(doc["slides"][0]["blocks"][0]["text"], "首页正常正文")
        self.assertEqual(doc["slides"][0]["issues"], [{"code": "notes_unavailable"}])

    def test_cfb_nonstandard_root_entry_name_reads_as_partial(self):
        """Normalize a corrupted Root Entry directory name on outer presentations."""
        raw = bytearray(compound(presentation_streams()))
        first_dir = struct.unpack_from("<I", raw, 48)[0]
        dir_off = (first_dir + 1) * 512
        raw[dir_off:dir_off + 2] = b"\x00R"
        struct.pack_into("<H", raw, dir_off + 64, 2)
        doc = read_bytes(bytes(raw))
        self.assertEqual(doc["status"], "partial")
        self.assertTrue(any(i["code"] == "cfb_nonstandard_root_entry_name" for i in doc["issues"]))
        self.assertEqual(len(doc["slides"]), 2)

    def test_ppt_zero_padding_between_top_level_records_is_skipped(self):
        """Skip non-8-byte zero alignment padding between top-level records in PowerPoint Document."""
        def persist(pid, page_id):
            return rec(1011, struct.pack("<5I", pid, 0, 0, page_id, 0))

        def drawing(text):
            root_shape = container(0xF004, rec(0xF009, bytes(16), version=1),
                                   rec(0xF00A, struct.pack("<II", 1024, 5), version=2))
            shape = rec(0xF00A, struct.pack("<II", 1027, 0xA00), version=2, instance=75)
            sp = container(0xF004, shape, rec(0xF00D, rec(3999, struct.pack("<I", 1))
                                              + rec(4000, text.encode("utf-16le"))))
            return container(1036, container(0xF002, rec(0xF008, struct.pack("<II", 2, 1027), instance=1),
                                             container(0xF003, root_shape, sp)))

        document = container(1000, rec(1001, bytes(40)), container(4080, persist(2, 256)))
        slide1 = container(1006, rec(1007, bytes(24), version=2), drawing("零填充后正文"))
        pad = 7  # Mirrors POI 38256: 7 zero bytes before Document (0x0f...) triggers bogus huge length
        doc_off = pad
        slide_off = doc_off + len(document)
        dir_pos = slide_off + len(slide1)
        directory = rec(6002, struct.pack("<3I", (2 << 20) | 1, doc_off, slide_off))
        edit_pos = dir_pos + len(directory)
        edit = rec(4085, struct.pack("<6IHH", 256, 0x03000000, 0, dir_pos, 1, 3, 1, 0))
        current = rec(4086, struct.pack("<IIIHHBBHI", 20, 0xE391C05F, edit_pos, 0, 0x03F4, 3, 0, 0, 8))
        stream = bytes(pad) + document + slide1 + directory + edit
        doc = read_bytes(compound({"Current User": current, "PowerPoint Document": stream}))
        self.assertEqual(doc["status"], "partial")
        self.assertTrue(any(i["code"] == "ppt_zero_padding_skipped" for i in doc["issues"]))
        self.assertEqual(len(doc["slides"]), 1)
        self.assertEqual(doc["slides"][0]["blocks"][0]["text"], "零填充后正文")

    def test_truncated_slide_list_tail_keeps_parsed_slides(self):
        """Keep slides parsed before a corrupted trailing record inside SlideListWithText."""
        def persist(pid, page_id):
            return rec(1011, struct.pack("<5I", pid, 0, 0, page_id, 0))

        def drawing(text):
            root_shape = container(0xF004, rec(0xF009, bytes(16), version=1),
                                   rec(0xF00A, struct.pack("<II", 1024, 5), version=2))
            shape = rec(0xF00A, struct.pack("<II", 1027, 0xA00), version=2, instance=75)
            sp = container(0xF004, shape, rec(0xF00D, rec(3999, struct.pack("<I", 1))
                                              + rec(4000, text.encode("utf-16le"))))
            return container(1036, container(0xF002, rec(0xF008, struct.pack("<II", 2, 1027), instance=1),
                                             container(0xF003, root_shape, sp)))

        bad_tail = struct.pack("<HHI", 0, 13824, 999_999) + b"\x00\x00"
        slwt = container(4080, persist(2, 256), bad_tail)
        document = container(1000, rec(1001, bytes(40)), slwt)
        slide1 = container(1006, rec(1007, bytes(24), version=2), drawing("截断前有效页"))
        chunks = [document, slide1]
        offsets = [0, len(document)]
        dir_pos = sum(map(len, chunks))
        directory = rec(6002, struct.pack("<3I", (2 << 20) | 1, *offsets))
        edit_pos = dir_pos + len(directory)
        edit = rec(4085, struct.pack("<6IHH", 256, 0x03000000, 0, dir_pos, 1, 3, 1, 0))
        current = rec(4086, struct.pack("<IIIHHBBHI", 20, 0xE391C05F, edit_pos, 0, 0x03F4, 3, 0, 0, 8))
        doc = read_bytes(compound({"Current User": current, "PowerPoint Document": b"".join([*chunks, directory, edit])}))
        self.assertEqual(doc["status"], "partial")
        self.assertTrue(any(i["code"] == "slide_list_truncated" for i in doc["issues"]))
        self.assertEqual(len(doc["slides"]), 1)
        self.assertEqual(doc["slides"][0]["blocks"][0]["text"], "截断前有效页")


if __name__ == "__main__":
    unittest.main()
