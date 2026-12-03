"""Tests for safe extraction of page widgets and stored comments."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pdfplumber

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pdf_annotations import project_annotations


def _pdf_string(value: str) -> bytes:
    if value.isascii():
        escaped = value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        return f"({escaped})".encode("ascii")
    encoded = b"\xfe\xff" + value.encode("utf-16-be")
    return b"<" + encoded.hex().encode("ascii") + b">"


def _minimal_pdf(
    *,
    annots: tuple[int, ...] = (),
    extra_objects: tuple[bytes, ...] = (),
    media_box: tuple[int, int, int, int] = (0, 0, 400, 400),
    crop_box: tuple[int, int, int, int] | None = None,
    rotation: int = 0,
    catalog_extra: bytes = b"",
    version: bytes = b"1.4",
) -> bytes:
    boxes = f"/MediaBox [{media_box[0]} {media_box[1]} {media_box[2]} {media_box[3]}]"
    if crop_box is not None:
        boxes += f" /CropBox [{crop_box[0]} {crop_box[1]} {crop_box[2]} {crop_box[3]}]"
    boxes += f" /Rotate {rotation}"
    annots_part = "" if not annots else " /Annots [" + " ".join(f"{item} 0 R" for item in annots) + "]"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R " + catalog_extra + b" >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R {boxes}{annots_part} /Resources <<>> /Contents 4 0 R >>".encode(
            "ascii"
        ),
        b"<< /Length 0 >>\nstream\n\nendstream",
        *extra_objects,
    ]
    output = bytearray(b"%PDF-" + version + b"\n")
    offsets = [0]
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode("ascii"))
        output.extend(obj)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(output)


def _widget(rect: str, extra: str = "") -> bytes:
    return f"<< /Type /Annot /Subtype /Widget /Rect {rect} {extra} >>".encode("ascii")


def _comment(subtype: str, rect: str, contents: bytes | None = None, extra: str = "") -> bytes:
    value = b"" if contents is None else b" /Contents " + contents
    return f"<< /Type /Annot /Subtype /{subtype} /Rect {rect} {extra}".encode("ascii") + value + b" >>"


class AnnotationProjectionTests(unittest.TestCase):
    """Regression tests for PDF form values and saved-comment projection."""

    def _project(self, data: bytes):
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            return project_annotations(pdf.pages[0])

    def test_plain_pdf_with_no_annotations_has_no_issues(self):
        """Verify that plain PDF with no annotations has no issues."""
        self.assertEqual(self._project(_minimal_pdf()), ([], set()))

    def test_detail_preserves_saved_and_appearance_values_separately(self):
        """Verify that detail preserves saved and appearance values separately."""
        options = b'/Opt [[(S) (Savings account)] (Current)] /Ff 131072 /TU (Account category)'
        widgets = (
            _widget('[100 200 200 250]', '/FT /Ch /T (Category) /V (S) ' + options.decode()),
            _widget('[20 40 50 60]', '/FT /Btn /T (Confirm) /V /Yes /AS /Off /AP << /N << /Off 999 0 R /Yes 999 0 R >> >>'),
        )
        with pdfplumber.open(io.BytesIO(_minimal_pdf(annots=(5, 6), extra_objects=widgets))) as pdf:
            records, issues = project_annotations(pdf.pages[0], details=True)
        self.assertEqual(issues, set())
        selected, confirmed = (record['form'] for record in records)
        self.assertEqual((selected['kind'], selected['value'], selected['label']), ('dropdown', 'S', 'Account category'))
        self.assertEqual(selected['options'][0], {'value': 'S', 'label': 'Savings account'})
        self.assertEqual(selected['bbox'], [0.25, 0.375, 0.5, 0.5])
        self.assertEqual((confirmed['value'], confirmed['appearance_state']), ('Yes', 'Off'))
        self.assertEqual(confirmed['states'], ['Off', 'Yes'])

    def test_pdf2_utf8_comments_are_returned_atomically_through_cli(self):
        """Verify PDF 2.0 comments are returned atomically through CLI cursor pagination."""
        comments = [f"批注意见{number} " + "核对" * 200 for number in range(5)]
        objects = tuple(_comment("Text", "[10 20 30 40]", b"<" + (b"\xef\xbb\xbf" + comment.encode()).hex().encode() + b">")
                        for comment in comments)
        data = _minimal_pdf(annots=(5, 6, 7, 8, 9), extra_objects=objects, version=b"2.0")
        entry = Path(__file__).resolve().parents[1] / 'tl_pdf.py'
        recovered = []
        with tempfile.TemporaryDirectory(prefix='tl-pdf-annotation-test-') as task:
            Path(task, 'notes.pdf').write_bytes(data)
            command = [sys.executable, '-I', '-B', str(entry), '--max-output-bytes', '4096', 'notes.pdf']
            cursor = []
            for _ in range(len(comments)):
                run = subprocess.run([*command, *cursor], cwd=task, capture_output=True, check=False, timeout=36)
                self.assertEqual((run.returncode, run.stderr), (0, b''))
                self.assertLessEqual(len(run.stdout), 4096)
                result = json.loads(run.stdout)
                page, = result['items']
                self.assertEqual(page['page'], 1)
                recovered.extend(block['annotation']['text'] for block in page['content'])
                if not result['next_cursor']:
                    break
                cursor = ['--cursor', result['next_cursor']]
            self.assertTrue(cursor)
            self.assertIsNone(result['next_cursor'])
        self.assertEqual(recovered, comments)

    def test_inherited_text_value_and_hidden_or_cropped_widgets(self):
        """Verify inherited field values are read while hidden or cropped widgets are excluded."""
        saved = _pdf_string("saved value")
        objects = (
            b"<< /T " + _pdf_string("Customer") + b" /FT /Tx /Ff 0 /V " + saved + b" >>",
            _widget(
                "[100 200 200 250]",
                "/Parent 5 0 R /T " + _pdf_string("Name").decode() + " /AP 999 0 R",
            ),
            _widget("[100 200 200 250]", "/Parent 5 0 R /T (Hidden) /F 2"),
            _widget("[5 5 20 20]", "/Parent 5 0 R /T (Outside)"),
            _widget("[100 200 200 250]", "/FT /Tx /T (Password) /Ff 4096 /V (secret)"),
            _widget("[100 200 200 250]", "/FT /Tx /T (File) /Ff 1048576 /V (private)"),
            _widget("[100 200 200 250]", "/Parent 5 0 R /T " + _pdf_string("Name").decode()),
            _widget("[100 200 200 250]", "/Parent 5 0 R /T (Invisible) /F 1"),
            _widget("[100 200 200 250]", "/Parent 5 0 R /T (NoView) /F 32"),
        )
        data = _minimal_pdf(
            annots=tuple(range(6, 14)), extra_objects=objects, crop_box=(50, 50, 350, 350)
        )
        blocks, issues = self._project(data)
        self.assertEqual(blocks, [{"form": {"name": "Customer.Name", "type": "text", "value": "saved value"}}])
        self.assertEqual(issues, set())
        serialized = json.dumps(blocks, ensure_ascii=False)
        self.assertNotIn("secret", serialized)
        self.assertNotIn("private", serialized)

    def test_checkbox_radio_and_choice_values_use_saved_field_values(self):
        """Verify checkbox, radio, and choice widgets use saved field values."""
        objects = (
            b"<< /FT /Btn /T (Consent) /V /Yes >>",
            _widget("[60 200 100 240]", "/Parent 5 0 R"),
            b"<< /FT /Btn /Ff 32768 /T (Delivery) /V /Courier >>",
            _widget("[110 200 150 240]", "/Parent 7 0 R"),
            b"<< /FT /Ch /Ff 2097152 /T (Regions) /V [(North) (South)] >>",
            _widget("[160 200 220 240]", "/Parent 9 0 R"),
        )
        blocks, issues = self._project(_minimal_pdf(annots=(6, 8, 10), extra_objects=objects))
        self.assertEqual(
            blocks,
            [
                {"form": {"name": "Consent", "type": "checkbox", "value": "Yes"}},
                {"form": {"name": "Delivery", "type": "radio", "value": "Courier"}},
                {"form": {"name": "Regions", "type": "choice", "value": ["North", "South"]}},
            ],
        )
        self.assertEqual(issues, set())

    def test_supported_comments_are_read_and_link_actions_are_ignored(self):
        """Verify that supported comments are read and link actions are ignored."""
        objects = (
            _comment("Text", "[80 100 120 130]", _pdf_string("Reviewer note")),
            _comment("FreeText", "[130 100 200 140]", _pdf_string("核验完成")),
            _comment("Highlight", "[210 100 260 130]", _pdf_string("marked range")),
            _comment("Underline", "[50 150 100 180]", _pdf_string("underlined")),
            _comment("StrikeOut", "[110 150 160 180]", _pdf_string("struck")),
            _comment("Squiggly", "[170 150 220 180]", _pdf_string("spelling")),
            _comment("Stamp", "[230 150 280 180]", _pdf_string("Reviewed")),
            _comment("Text", "[270 100 300 130]", _pdf_string("   ")),
            _comment("Link", "[50 50 80 80]", extra="/A 999 0 R /AP 999 0 R"),
        )
        blocks, issues = self._project(
            _minimal_pdf(annots=tuple(range(5, 14)), extra_objects=objects)
        )
        self.assertEqual(
            blocks,
            [
                {"annotation": {"type": "note", "text": "Reviewer note"}},
                {"annotation": {"type": "free_text", "text": "核验完成"}},
                {"annotation": {"type": "highlight", "text": "marked range"}},
                {"annotation": {"type": "underline", "text": "underlined"}},
                {"annotation": {"type": "strikeout", "text": "struck"}},
                {"annotation": {"type": "squiggly", "text": "spelling"}},
                {"annotation": {"type": "stamp", "text": "Reviewed"}},
            ],
        )
        self.assertEqual(issues, set())
        serialized = json.dumps(blocks, ensure_ascii=False)
        self.assertNotIn("URI", serialized)
        self.assertNotIn("javascript", serialized.lower())

    def test_xfa_and_unsupported_or_signature_fields_are_reported_without_values(self):
        """Verify that XFA and unsupported or signature fields are reported without values."""
        xfa_blocks, xfa_issues = self._project(
            _minimal_pdf(catalog_extra=b"/AcroForm << /XFA 999 0 R >>")
        )
        self.assertEqual(xfa_blocks, [])
        self.assertEqual(xfa_issues, {"forms_unread"})

        objects = (
            b"<< /FT /Btn /Ff 65536 /T (Submit) /V /Pressed >>",
            _widget("[50 50 100 100]", "/Parent 5 0 R"),
            b"<< /FT /Sig /T (Approval) /V 999 0 R >>",
            _widget("[110 50 160 100]", "/Parent 7 0 R"),
        )
        blocks, issues = self._project(_minimal_pdf(annots=(6, 8), extra_objects=objects))
        self.assertEqual(blocks, [])
        self.assertEqual(issues, {"forms_unread"})

    def test_rotated_nonzero_origin_uses_raw_crop_and_media_boxes(self):
        """Verify that rotated nonzero origin uses raw crop and media boxes."""
        objects = (
            _comment("Text", "[50 100 100 120]", _pdf_string("inside")),
            _comment("Text", "[20 30 30 50]", _pdf_string("outside")),
        )
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                blocks, issues = self._project(
                    _minimal_pdf(
                        annots=(5, 6),
                        extra_objects=objects,
                        media_box=(10, 20, 310, 420),
                        crop_box=(40, 70, 250, 370),
                        rotation=rotation,
                    )
                )
                self.assertEqual(blocks, [{"annotation": {"type": "note", "text": "inside"}}])
                self.assertEqual(issues, set())

    def test_malformed_widget_keeps_independent_comment_and_reports_gap(self):
        """Verify that malformed widget keeps independent comment and reports gap."""
        objects = (
            _comment("Text", "[50 50 100 100]", _pdf_string("kept")),
            _widget("[10 10 20]", "/FT /Tx /T (Broken) /V (ignored)"),
            _widget("[60 60 100 100]", "/Parent 8 0 R"),
            b"<< /FT /Tx /T (Loop) /V (private) /Parent 8 0 R >>",
        )
        blocks, issues = self._project(_minimal_pdf(annots=(5, 6, 7), extra_objects=objects))
        self.assertEqual(blocks, [{"annotation": {"type": "note", "text": "kept"}}])
        self.assertEqual(issues, {"annotations_unread"})

    def test_oversized_records_and_annotation_count_are_bounded(self):
        """Verify that oversized records and annotation count are bounded."""
        oversized = _comment("Text", "[50 50 100 100]", _pdf_string("注" * 700))
        blocks, issues = self._project(_minimal_pdf(annots=(5,), extra_objects=(oversized,)))
        self.assertEqual(blocks, [])
        self.assertEqual(issues, {"annotation_limit"})

        objects = tuple(
            _comment("Text", "[50 50 100 100]", _pdf_string(f"note-{number}"))
            for number in range(129)
        )
        blocks, issues = self._project(
            _minimal_pdf(annots=tuple(range(5, 134)), extra_objects=objects)
        )
        self.assertEqual(len(blocks), 128)
        self.assertEqual(issues, {"annotation_limit"})


if __name__ == "__main__":
    unittest.main()
