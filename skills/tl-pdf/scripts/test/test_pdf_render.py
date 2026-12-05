"""Synthetic, in-memory PDF tests for bounded page rendering."""

from __future__ import annotations

import base64
from importlib import metadata
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest
from unittest import mock

from PIL import Image


SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import pdf_render
import pdfium_native

_UNCACHED_API_LOADER = pdfium_native._load_api.__wrapped__


def _pdf_fixture(
    *,
    page_width: float = 100,
    page_height: float = 60,
    crop_box: tuple[float, float, float, float] | None = (10, 5, 90, 55),
    rotation: int = 0,
    stream: bytes | None = None,
    annotations: bool = False,
) -> bytes:
    if stream is None:
        stream = (
            b"1 0 0 rg 10 5 40 25 re f\n"
            b"0 0 1 rg 50 30 40 25 re f\n"
            b"0 1 0 rg 50 5 40 25 re f\n"
            b"1 1 0 rg 10 30 40 25 re f\n"
        )
    crop = "" if crop_box is None else " /CropBox [" + " ".join(map(str, crop_box)) + "]"
    annots = " /Annots [5 0 R 7 0 R]" if annotations else ""
    page = (
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {page_width} {page_height}]"
        f"{crop} /Rotate {rotation} /Contents 4 0 R{annots} >>"
    ).encode()
    catalog = (
        b"<< /Type /Catalog /Pages 2 0 R /AcroForm "
        b"<< /Fields [7 0 R] /NeedAppearances false >> >>"
        if annotations
        else b"<< /Type /Catalog /Pages 2 0 R >>"
    )
    objects = [
        catalog,
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        page,
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    ]
    if annotations:
        square_content = b"1 0 0 rg 0 0 20 20 re f\n"
        widget_content = b"0 0 1 rg 0 0 20 20 re f\n"
        objects.extend(
            (
                b"<< /Type /Annot /Subtype /Square /Rect [20 15 40 35] "
                b"/C [1 0 0] /IC [1 0 0] /AP << /N 6 0 R >> >>",
                b"<< /Type /XObject /Subtype /Form /BBox [0 0 20 20] "
                b"/Resources << >> /Length %d >>\nstream\n%s\nendstream"
                % (len(square_content), square_content),
                b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (field) "
                b"/V (form value) /Rect [60 15 80 35] /AP << /N 8 0 R >> >>",
                b"<< /Type /XObject /Subtype /Form /BBox [0 0 20 20] "
                b"/Resources << >> /Length %d >>\nstream\n%s\nendstream"
                % (len(widget_content), widget_content),
            )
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


class RendererCheckTests(unittest.TestCase):
    """Check renderer preflight reports missing and mismatched packages."""

    def test_missing_distribution_keeps_package_not_found_error(self) -> None:
        """Preserve the package-not-found error from renderer preflight."""
        missing = metadata.PackageNotFoundError("pypdfium2")
        with mock.patch.object(pdfium_native, "_load_api", side_effect=_UNCACHED_API_LOADER):
            with mock.patch.object(
                pdfium_native.metadata, "distribution", side_effect=missing
            ):
                with self.assertRaises(metadata.PackageNotFoundError):
                    pdf_render.check_renderer()

    def test_version_mismatch_uses_pdfium_version_error(self) -> None:
        """Map a mismatched distribution version to the renderer version error."""
        distribution = mock.Mock(version="5.6.0")
        with mock.patch.object(pdfium_native, "_load_api", side_effect=_UNCACHED_API_LOADER):
            with mock.patch.object(
                pdfium_native.metadata, "distribution", return_value=distribution
            ):
                with self.assertRaises(pdfium_native.PdfiumVersionError):
                    pdf_render.check_renderer()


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

    def test_single_pixel_rgb_and_grayscale_buffers_round_trip(self) -> None:
        """Check RGB/BGR conversion and grayscale for a one-row buffer."""
        data = _pdf_fixture(
            page_width=1,
            page_height=1,
            crop_box=None,
            stream=b"0 1 0 rg 0 0 1 1 re f\n",
        )
        rgb, issue = pdf_render.render_page(data, 1, dpi=72)
        self.assertIsNone(issue)
        self.assertIsNotNone(rgb)
        assert rgb is not None
        self.assertEqual((rgb.width, rgb.height), (1, 1))
        with _png_image(rgb) as image:
            self.assertEqual(image.mode, "RGB")
            self.assertEqual(image.getpixel((0, 0)), (0, 255, 0))

        gray, issue = pdf_render.render_page(data, 1, dpi=72, grayscale=True)
        self.assertIsNone(issue)
        self.assertIsNotNone(gray)
        assert gray is not None
        self.assertEqual((gray.width, gray.height), (1, 1))
        with _png_image(gray) as image:
            self.assertEqual(image.mode, "L")
            self.assertEqual(image.size, (1, 1))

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
        calls = []

        with pdfium_native.renderer_session() as api:
            original_render = api.FPDF_RenderPageBitmap

            def spy(*arguments):
                calls.append(arguments)
                return original_render(*arguments)

            with mock.patch.object(api, "FPDF_RenderPageBitmap", spy):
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
                tiny_center = _pdf_fixture(crop_box=None)
                self.assertEqual(
                    pdf_render.render_page(
                        tiny_center,
                        1,
                        (0.5, 0.5, 0.5000001, 0.5000001),
                        dpi=2**31,
                    ),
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
        calls = []

        with pdfium_native.renderer_session() as api:
            original_render = api.FPDF_RenderPageBitmap

            def spy(*arguments):
                calls.append(arguments)
                return original_render(*arguments)

            with mock.patch.object(api, "FPDF_RenderPageBitmap", spy):
                plain, plain_issue = pdf_render.render_page(
                    _pdf_fixture(), 1, dpi=72
                )
                rendered, issue = pdf_render.render_page(
                    _pdf_fixture(annotations=True), 1, dpi=72
                )
            self.assertFalse(hasattr(api, "FPDF_FFLDraw"))
        self.assertIsNone(plain_issue)
        self.assertIsNone(issue)
        self.assertIsNotNone(plain)
        self.assertIsNotNone(rendered)
        assert plain is not None
        assert rendered is not None
        self.assertEqual(len(calls), 2)
        self.assertEqual([arguments[-1] for arguments in calls], [0, 0])
        self.assertIn(b"/Subtype /Square", _pdf_fixture(annotations=True))
        self.assertIn(b"/Subtype /Widget", _pdf_fixture(annotations=True))
        self.assertEqual(rendered.png, plain.png)

    def test_png_byte_limit_and_memory_error_behavior(self) -> None:
        """Verify PNG byte limits and MemoryError handling."""
        def oversized_save(_image, output, **_kwargs):
            output.write(b"x" * (pdf_render.MAX_PREVIEW_BYTES + 1))

        with mock.patch.object(Image.Image, "save", oversized_save):
            self.assertEqual(
                pdf_render.render_page(_pdf_fixture(), 1, dpi=72),
                (None, "render_limit"),
            )

        with pdfium_native.renderer_session() as api:
            with mock.patch.object(api, "FPDF_RenderPageBitmap", side_effect=MemoryError):
                with self.assertRaises(MemoryError):
                    pdf_render.render_page(_pdf_fixture(), 1, dpi=72)

    def test_fresh_child_forbids_platform_probe_and_pypdfium_imports(self) -> None:
        """Verify rendering avoids os.uname and pypdfium2 imports."""
        child_code = textwrap.dedent(
            """
            import base64
            import os
            import sys

            class ImportGuard:
                def find_spec(self, fullname, path=None, target=None):
                    if fullname == "pypdfium2" or fullname.startswith("pypdfium2."):
                        raise AssertionError(f"forbidden import: {fullname}")
                    if fullname == "pypdfium2_raw" or fullname.startswith("pypdfium2_raw."):
                        raise AssertionError(f"forbidden import: {fullname}")
                    return None

            def forbidden_uname():
                raise AssertionError("os.uname was called")

            os.uname = forbidden_uname
            sys.meta_path.insert(0, ImportGuard())
            sys.path.insert(0, sys.argv[2])

            import pdf_render

            pdf_render.check_renderer()
            rendered, issue = pdf_render.render_page(
                base64.b64decode(sys.argv[1]), 1, dpi=72
            )
            assert rendered is not None and issue is None, issue
            assert not any(
                name == "pypdfium2"
                or name.startswith("pypdfium2.")
                or name == "pypdfium2_raw"
                or name.startswith("pypdfium2_raw.")
                for name in sys.modules
            )
            print("guarded-render-ok")
            """
        )
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                child_code,
                base64.b64encode(_pdf_fixture()).decode("ascii"),
                str(SCRIPTS),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("guarded-render-ok", result.stdout)


if __name__ == "__main__":
    unittest.main()
