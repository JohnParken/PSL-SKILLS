"""Synthetic, in-memory PDF tests for bounded page rendering."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
import sys
import unittest
from unittest import mock

from PIL import Image
import pypdfium2 as pdfium


SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import pdf_render


def _pdf_fixture(
    *,
    page_width: float = 100,
    page_height: float = 60,
    crop_box: tuple[float, float, float, float] | None = (10, 5, 90, 55),
    rotation: int = 0,
    stream: bytes | None = None,
) -> bytes:
    if stream is None:
        stream = (
            b"1 0 0 rg 10 5 40 25 re f\n"
            b"0 0 1 rg 50 30 40 25 re f\n"
            b"0 1 0 rg 50 5 40 25 re f\n"
            b"1 1 0 rg 10 30 40 25 re f\n"
        )
    crop = "" if crop_box is None else " /CropBox [" + " ".join(map(str, crop_box)) + "]"
    page = (
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_width} {page_height}]"
        f"{crop} /Rotate {rotation} /Contents 4 0 R >>"
    ).encode()
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        page,
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    )
    output = BytesIO()
    output.write(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, 1):
        offsets.append(output.tell())
        output.write(f"{index} 0 obj\n".encode() + body + b"\nendobj\n")
    xref_offset = output.tell()
    output.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        output.write(b"%010d 00000 n \n" % offset)
    output.write(
        b"trailer\n<< /Root 1 0 R /Size %d >>\nstartxref\n%d\n%%%%EOF\n"
        % (len(objects) + 1, xref_offset)
    )
    return output.getvalue()


def _png_image(rendered: pdf_render.RenderedPage) -> Image.Image:
    return Image.open(BytesIO(rendered.png))


class PDFRenderTests(unittest.TestCase):
    """Tests for bounded single-page rendering and crop geometry."""

    def test_color_png_and_normalized_crop_geometry(self) -> None:
        """Check color PNG output and normalized crop geometry."""
        data = _pdf_fixture()
        full, issue = pdf_render.render_page(data, 1, dpi=72)
        self.assertIsNone(issue)
        self.assertIsNotNone(full)
        assert full is not None
        self.assertEqual((full.width, full.height, full.dpi), (80, 50, 72))
        self.assertTrue(full.png.startswith(b"\x89PNG\r\n\x1a\n"))
        with _png_image(full) as image:
            self.assertEqual(image.mode, "RGB")
            self.assertEqual(image.size, (80, 50))
            self.assertEqual(image.getpixel((5, 5)), (255, 255, 0))
            self.assertEqual(image.getpixel((74, 5)), (0, 0, 255))
            self.assertEqual(image.getpixel((5, 44)), (255, 0, 0))
            self.assertEqual(image.getpixel((74, 44)), (0, 255, 0))

        cropped, issue = pdf_render.render_page(
            data, 1, (0.25, 0.2, 0.75, 0.8), dpi=72
        )
        self.assertIsNone(issue)
        self.assertIsNotNone(cropped)
        assert cropped is not None
        self.assertEqual((cropped.width, cropped.height), (40, 30))
        with _png_image(cropped) as image:
            self.assertEqual(image.size, (40, 30))
            self.assertEqual(image.getpixel((0, 0)), (255, 255, 0))
            self.assertEqual(image.getpixel((39, 0)), (0, 0, 255))
            self.assertEqual(image.getpixel((0, 29)), (255, 0, 0))
            self.assertEqual(image.getpixel((39, 29)), (0, 255, 0))

    def test_native_rotation_and_crop_use_displayed_top_left_coordinates(self) -> None:
        """Verify that native rotation and crop use displayed top left coordinates."""
        data = _pdf_fixture(rotation=90)
        full, issue = pdf_render.render_page(data, 1, dpi=72)
        self.assertIsNone(issue)
        self.assertIsNotNone(full)
        assert full is not None
        self.assertEqual((full.width, full.height), (50, 80))
        with _png_image(full) as image:
            self.assertEqual(image.getpixel((5, 5)), (255, 0, 0))
            self.assertEqual(image.getpixel((44, 5)), (255, 255, 0))
            self.assertEqual(image.getpixel((5, 74)), (0, 255, 0))
            self.assertEqual(image.getpixel((44, 74)), (0, 0, 255))

        cropped, issue = pdf_render.render_page(
            data, 1, (0.25, 0.2, 0.75, 0.8), dpi=72
        )
        self.assertIsNone(issue)
        self.assertIsNotNone(cropped)
        assert cropped is not None
        self.assertEqual((cropped.width, cropped.height), (24, 48))
        with _png_image(cropped) as image:
            self.assertEqual(image.getpixel((0, 0)), (255, 0, 0))
            self.assertEqual(image.getpixel((23, 0)), (255, 255, 0))
            self.assertEqual(image.getpixel((0, 47)), (0, 255, 0))
            self.assertEqual(image.getpixel((23, 47)), (0, 0, 255))

    def test_default_dpi_and_grayscale_mode(self) -> None:
        """Verify rendering uses the default DPI and grayscale mode."""
        rendered, issue = pdf_render.render_page(_pdf_fixture(), 1, grayscale=True)
        self.assertIsNone(issue)
        self.assertIsNotNone(rendered)
        assert rendered is not None
        self.assertEqual(rendered.dpi, 144)
        self.assertEqual((rendered.width, rendered.height), (160, 100))
        with _png_image(rendered) as image:
            self.assertEqual(image.mode, "L")
            self.assertEqual(image.size, (160, 100))

    def test_invalid_crops_have_a_stable_issue(self) -> None:
        """Verify that invalid crops have a stable issue."""
        for crop in (
            [],
            (0, 0, 1),
            (0, 0, 1, 1, 0),
            (False, 0, 1, 1),
            (0, float("nan"), 1, 1),
            (0, 0, float("inf"), 1),
            (-0.1, 0, 1, 1),
            (0, 0, 1.1, 1),
            (0.5, 0, 0.5, 1),
            (0, 0.7, 1, 0.6),
        ):
            with self.subTest(crop=crop):
                self.assertEqual(
                    pdf_render.render_page(b"ignored", 1, crop),
                    (None, "render_invalid_crop"),
                )

    def test_bad_pdf_page_and_options_return_render_failed(self) -> None:
        """Verify that bad PDF page and options return render failed."""
        valid = _pdf_fixture()
        for data, page, kwargs in (
            (b"not a pdf", 1, {}),
            (valid, 0, {}),
            (valid, True, {}),
            (valid, 2, {}),
            ("not bytes", 1, {}),
            (valid, 1, {"dpi": 0}),
            (valid, 1, {"dpi": True}),
            (valid, 1, {"dpi": 72.5}),
            (valid, 1, {"grayscale": 1}),
        ):
            with self.subTest(page=page, kwargs=kwargs):
                self.assertEqual(
                    pdf_render.render_page(data, page, **kwargs),
                    (None, "render_failed"),
                )

    def test_pixel_and_shape_bounds_are_checked_before_pdfium_render(self) -> None:
        """Verify that pixel and shape bounds are checked before PDFium render."""
        original_render = pdfium.PdfPage.render
        calls = []

        def spy(page, **kwargs):
            calls.append(kwargs)
            return original_render(page, **kwargs)

        with mock.patch.object(pdfium.PdfPage, "render", spy):
            pixel_overflow = _pdf_fixture(
                page_width=2_500, page_height=2_500, crop_box=None
            )
            self.assertEqual(
                pdf_render.render_page(pixel_overflow, 1),
                (None, "render_limit"),
            )
            dimension_overflow = _pdf_fixture(
                page_width=2_501, page_height=1_000, crop_box=None
            )
            self.assertEqual(
                pdf_render.render_page(dimension_overflow, 1),
                (None, "render_limit"),
            )
            unsafe_shape = _pdf_fixture(
                page_width=20_001, page_height=1_000, crop_box=None
            )
            self.assertEqual(
                pdf_render.render_page(unsafe_shape, 1, (0, 0, 0.1, 0.1)),
                (None, "render_limit"),
            )
        self.assertEqual(calls, [])

        crop_safe = _pdf_fixture(page_width=2_500, page_height=2_500, crop_box=None)
        rendered, issue = pdf_render.render_page(crop_safe, 1, (0, 0, 0.5, 0.5))
        self.assertIsNone(issue)
        self.assertIsNotNone(rendered)
        assert rendered is not None
        self.assertEqual((rendered.width, rendered.height), (2_500, 2_500))

    def test_render_disables_annotations_and_form_drawing(self) -> None:
        """Verify that render disables annotations and form drawing."""
        original_render = pdfium.PdfPage.render
        calls = []

        def spy(page, **kwargs):
            calls.append(kwargs)
            return original_render(page, **kwargs)

        with mock.patch.object(pdfium.PdfPage, "render", spy):
            rendered, issue = pdf_render.render_page(_pdf_fixture(), 1, dpi=72)
        self.assertIsNone(issue)
        self.assertIsNotNone(rendered)
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0]["draw_annots"], False)
        self.assertIs(calls[0]["may_draw_forms"], False)

    def test_png_byte_limit_and_memory_error_behavior(self) -> None:
        """Verify PNG byte limits and MemoryError handling."""
        def oversized_save(image, output, **kwargs):
            output.write(b"x" * (pdf_render.MAX_PREVIEW_BYTES + 1))

        with mock.patch.object(Image.Image, "save", oversized_save):
            self.assertEqual(
                pdf_render.render_page(_pdf_fixture(), 1, dpi=72),
                (None, "render_limit"),
            )

        with mock.patch.object(pdfium.PdfPage, "render", side_effect=MemoryError):
            with self.assertRaises(MemoryError):
                pdf_render.render_page(_pdf_fixture(), 1, dpi=72)


if __name__ == "__main__":
    unittest.main()
