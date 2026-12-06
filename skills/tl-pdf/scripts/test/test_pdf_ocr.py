"""Focused tests for bounded offline OCR rendering and invocation."""

from __future__ import annotations

import errno
import hashlib
from io import BytesIO
from pathlib import Path
import subprocess
from subprocess import Popen as NativePopen
import sys
import unittest
from unittest import mock

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import pdf_ocr
from pdf_render import MAX_RENDER_PIXELS

_CHILD_SCRIPT = """
import hashlib
import sys
import time
mode = sys.argv[1]
data = sys.stdin.buffer.read()
if mode == 'sleep':
    time.sleep(30)
elif mode == 'digest':
    sys.stdout.write(hashlib.sha256(data).hexdigest())
elif mode == 'repeat':
    sys.stdout.buffer.write(b'x' * int(sys.argv[2]))
else:
    sys.stdout.buffer.write(bytes.fromhex(sys.argv[2]))
    sys.stderr.buffer.write(bytes.fromhex(sys.argv[3]))
    sys.exit(int(sys.argv[4]))
"""


def _text_stream(text: bytes) -> bytes:
    return b"BT /F1 24 Tf 72 720 Td (" + text + b") Tj ET\n"


def _pdf_fixture(
    pages: tuple[bytes, ...], width: float = 612, height: float = 792
) -> bytes:
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(pages)} /Kids [{kids}] >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for index, stream in enumerate(pages):
        page = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>"
        ).encode()
        objects.extend([page, b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)])

    output = BytesIO()
    output.write(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, 1):
        offsets.append(output.tell())
        output.write(f"{index} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = output.tell()
    output.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(offsets) + 1))
    for offset in offsets:
        output.write(b"%010d 00000 n \n" % offset)
    output.write(
        b"trailer\n<< /Root 1 0 R /Size %d >>\nstartxref\n%d\n%%%%EOF\n"
        % (len(offsets) + 1, xref)
    )
    return output.getvalue()


class PDFOCRTests(unittest.TestCase):
    """Tests for local OCR rendering, process limits, and output validation."""

    def setUp(self) -> None:
        self.pdf = _pdf_fixture((_text_stream(b"FIRST PAGE"), _text_stream(b"SECOND PAGE")))
        self.profiles: list[tuple[str, bytes, bytes, int]] = []
        self.calls: list[tuple[list[str], dict]] = []
        self.which = mock.patch.object(pdf_ocr.shutil, "which", return_value="/usr/bin/tesseract")
        self.which.start()
        self.addCleanup(self.which.stop)
        self.popen = mock.patch.object(pdf_ocr.subprocess, "Popen", side_effect=self._launch_child)
        self.popen.start()
        self.addCleanup(self.popen.stop)

    def _launch_child(self, argv: list[str], **kwargs):
        self.calls.append((argv, kwargs))
        mode, stdout, stderr, returncode = self.profiles.pop(0)
        if mode == "repeat":
            args = [sys.executable, "-I", "-B", "-c", _CHILD_SCRIPT, mode, str(len(stdout))]
        else:
            args = [
                sys.executable,
                "-I",
                "-B",
                "-c",
                _CHILD_SCRIPT,
                mode,
                stdout.hex(),
                stderr.hex(),
                str(returncode),
            ]
        return NativePopen(args, **kwargs)

    def _mock_process(
        self,
        stdout: bytes = b"recognized\n",
        stderr: bytes = b"",
        returncode: int = 0,
        mode: str = "literal",
    ) -> None:
        self.profiles.append((mode, stdout, stderr, returncode))

    def test_language_preflight_reports_only_verified_availability(self) -> None:
        """Verify OCR preflight reports language availability only when it can confirm it."""
        langs = b'List of available languages (2):\neng\nchi_sim\n'
        for request, expected in (('chi_sim+eng', None), ('chi_tra+eng', 'ocr_language_unavailable')):
            self._mock_process(stdout=langs)
            self.assertEqual(pdf_ocr.check_ocr_languages(request), expected)
            self.assertEqual(self.calls[-1][0], ['/usr/bin/tesseract', '--list-langs'])

    def test_renders_selected_page_png_and_uses_fixed_local_argv(self) -> None:
        """Verify OCR renders the requested page and invokes Tesseract with fixed local arguments."""
        first_png, _, issue = pdf_ocr._render_page_png(self.pdf, 1)
        self.assertIsNone(issue)
        self.assertIsNotNone(first_png)
        self.assertTrue(first_png.startswith(b"\x89PNG\r\n\x1a\n"))
        self._mock_process(mode="digest")
        first, issue = pdf_ocr.read_ocr(self.pdf, 1, "chi_sim+eng")
        self.assertIsNone(issue)
        second_png, _, issue = pdf_ocr._render_page_png(self.pdf, 2)
        self.assertIsNone(issue)
        self.assertIsNotNone(second_png)
        self._mock_process(mode="digest")
        second, issue = pdf_ocr.read_ocr(self.pdf, 2, "chi_sim+eng")
        self.assertIsNone(issue)
        self.assertRegex(first, r"^[0-9a-f]{64}$")
        self.assertRegex(second, r"^[0-9a-f]{64}$")
        self.assertEqual(first, hashlib.sha256(first_png).hexdigest())
        self.assertEqual(second, hashlib.sha256(second_png).hexdigest())
        self.assertNotEqual(first, second)
        argv, kwargs = self.calls[0]
        self.assertEqual(
            argv[:6],
            ["/usr/bin/tesseract", "stdin", "stdout", "-l", "chi_sim+eng", "--dpi"],
        )
        self.assertEqual(argv[6], "220")
        self.assertEqual(kwargs["stdin"], subprocess.PIPE)
        self.assertEqual(kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], subprocess.PIPE)
        self.assertEqual(kwargs["env"]["OMP_THREAD_LIMIT"], "1")
        self.assertEqual(len(self.calls), 2)

    def test_render_scale_adapts_within_pixel_caps(self) -> None:
        """Verify OCR rendering adapts scale to stay within pixel limits."""
        data = _pdf_fixture((_text_stream(b'WIDE'),), 3_000, 3_000)
        png, dpi, problem = pdf_ocr._render_page_png(data, 1)
        self.assertIsNone(problem)
        self.assertGreaterEqual(dpi, 72)
        self.assertLess(dpi, pdf_ocr.OCR_RENDER_DPI)
        with Image.open(BytesIO(png)) as image:
            self.assertLessEqual(image.width * image.height, MAX_RENDER_PIXELS)

    def test_unrenderable_or_extreme_pages_report_limit_without_tesseract(self) -> None:
        """Verify that unrenderable or extreme pages report limit without Tesseract."""
        with mock.patch.object(pdf_ocr.subprocess, "Popen") as popen:
            for label, page in (
                ("too-wide-at-scale-one", _pdf_fixture((_text_stream(b"WIDE"),), 5_001, 1_000)),
                ("over-twenty-thousand-points", _pdf_fixture((_text_stream(b"EXTREME"),), 20_001, 1_000)),
                ("too-tiny", _pdf_fixture((_text_stream(b"TINY"),), 0.5, 1_000)),
            ):
                with self.subTest(label=label):
                    self.assertEqual(pdf_ocr.read_ocr(page, 1, "eng"), ("", "ocr_limit"))
            self.assertEqual(popen.call_count, 0)

    def test_invalid_pdf_and_page_number_fail_as_render_errors(self) -> None:
        """Verify that invalid PDF and page number fail as render errors."""
        self.assertEqual(pdf_ocr.read_ocr(b"not a pdf", 1, "eng"), ("", "ocr_render_failed"))
        self.assertEqual(pdf_ocr.read_ocr(self.pdf, 0, "eng"), ("", "ocr_render_failed"))
        self.assertEqual(pdf_ocr.read_ocr(self.pdf, 3, "eng"), ("", "ocr_render_failed"))

    def test_missing_tesseract_and_invalid_language_are_bounded(self) -> None:
        """Verify that missing Tesseract and invalid language are bounded."""
        with mock.patch.object(pdf_ocr.shutil, "which", return_value=None):
            self.assertEqual(pdf_ocr.read_ocr(self.pdf, 1, "eng"), ("", "ocr_unavailable"))
        with mock.patch.object(pdf_ocr.shutil, "which", return_value="/usr/bin/tesseract"):
            for languages in ("", "eng;sh", "éng", "eng+", "eng " + "a" * 130):
                with self.subTest(languages=languages):
                    self.assertEqual(
                        pdf_ocr.read_ocr(self.pdf, 1, languages),
                        ("", "ocr_language_unavailable"),
                    )
        self.assertTrue(pdf_ocr.valid_languages("chi_sim+eng"))
        self.assertFalse(pdf_ocr.valid_languages("eng;sh"))
        self.assertEqual(pdf_ocr.MAX_LANGUAGE_SPEC_LENGTH, 64)

    def test_forbidden_tesseract_spawn_is_distinct_from_unavailable(self) -> None:
        """Report forbidden subprocess creation separately from launch failures."""
        cases = (
            (PermissionError(errno.EPERM, "private detail"), "ocr_subprocess_forbidden"),
            (OSError(errno.EACCES, "private detail"), "ocr_subprocess_forbidden"),
            (FileNotFoundError(errno.ENOENT, "private detail"), "ocr_unavailable"),
            (OSError(errno.EIO, "private detail"), "ocr_unavailable"),
        )
        for error, expected in cases:
            with self.subTest(error=error.errno):
                with mock.patch.object(pdf_ocr.subprocess, "Popen", side_effect=error):
                    self.assertEqual(pdf_ocr._capture_tesseract(["tesseract"], b""),
                                     (None, b"", b"", expected))

    def test_tesseract_language_failure_timeout_and_nonzero_status(self) -> None:
        """Verify language failures, timeouts, and nonzero Tesseract exits return fixed OCR issues."""
        self._mock_process(stderr=b"Failed loading language 'chi_sim'", returncode=1)
        self.assertEqual(pdf_ocr.read_ocr(self.pdf, 1, "chi_sim+eng"),
                         ("", "ocr_language_unavailable"))
        self._mock_process(stdout=b"Partial English", stderr=b"Failed loading language 'chi_sim'")
        self.assertEqual(pdf_ocr.read_ocr(self.pdf, 1, "chi_sim+eng"),
                         ("Partial English", "ocr_language_unavailable"))
        self._mock_process(stderr=b"unexpected failure", returncode=2)
        self.assertEqual(pdf_ocr.read_ocr(self.pdf, 1, "eng"), ("", "ocr_failed"))

        self._mock_process(mode="sleep")
        with mock.patch.object(pdf_ocr, "OCR_TIMEOUT_SECONDS", 0.02):
            self.assertEqual(pdf_ocr.read_ocr(self.pdf, 1, "eng"), ("", "ocr_timeout"))

    def test_empty_oversized_and_invalid_utf8_output(self) -> None:
        """Verify empty, oversized, and invalid UTF-8 OCR output is rejected."""
        self._mock_process(stdout=b"\n \r\n")
        self.assertEqual(pdf_ocr.read_ocr(self.pdf, 1, "eng"), ("", "ocr_empty"))
        self._mock_process(stdout=b"x" * (pdf_ocr.MAX_OCR_OUTPUT_CHARACTERS + 1), mode="repeat")
        self.assertEqual(pdf_ocr.read_ocr(self.pdf, 1, "eng"), ("", "ocr_limit"))
        self._mock_process(stdout=b"\xff")
        self.assertEqual(pdf_ocr.read_ocr(self.pdf, 1, "eng"), ("", "ocr_failed"))
        self._mock_process(stdout=b"x" * (pdf_ocr.MAX_OCR_OUTPUT_BYTES + 1), mode="repeat")
        self.assertEqual(pdf_ocr.read_ocr(self.pdf, 1, "eng"), ("", "ocr_limit"))

    def test_output_is_nfc_and_strips_controls_and_bidi_markers(self) -> None:
        """Verify OCR output is NFC-normalized and strips controls and bidirectional markers."""
        raw = "A\u030a\r\nB\x00\u202eC\u200cD\u200d".encode("utf-8")
        self._mock_process(stdout=raw)
        self.assertEqual(pdf_ocr.read_ocr(self.pdf, 1, "eng"), ("Å\nBC\u200cD\u200d", None))

    def test_layout_keeps_tesseract_line_bbox_confidence_and_crop_scope(self):
        """Verify OCR layout retains line bounding boxes, confidence, and the requested crop scope."""
        raw = ('level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'
               '5\t1\t1\t1\t1\t1\t100\t120\t40\t20\t95.28\tAmount\n'
               '5\t1\t1\t1\t1\t2\t160\t120\t30\t20\t61.12\t1250\n').encode()
        self._mock_process(stdout=raw)
        crop = (0.25, 0.25, 0.75, 0.75)
        records, issue = pdf_ocr.read_ocr_layout(self.pdf, 1, 'eng', crop=crop)
        self.assertIsNone(issue)
        record, = records
        detail = record['ocr_line']
        self.assertEqual((detail['text'], detail['min_word_confidence']), ('Amount 1250', 61.1))
        self.assertTrue(all(0.25 < coordinate < 0.75 for coordinate in detail['bbox']))
        self.assertEqual(self.calls[0][0][-2:], ['-c', 'tessedit_create_tsv=1'])


if __name__ == "__main__":
    unittest.main()
