"""Bounded in-memory rendering of one visible PDF page to PNG."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import math

import pdfium_native


MAX_RENDER_PIXELS = 12_000_000
MAX_RENDER_DIMENSION = 5_000
MAX_PAGE_DIMENSION_POINTS = 20_000
MAX_PREVIEW_BYTES = 13_000_000
_MAX_C_INT = 2**31 - 1

__all__ = ["RenderedPage", "check_renderer", "render_page"]


@dataclass(frozen=True)
class RenderedPage:
    """PNG bytes and their rendered pixel geometry."""

    png: bytes
    dpi: int
    width: int
    height: int


class _PngOutputLimit(Exception):
    """Raised when PNG encoding would exceed the response byte limit."""


class _CappedBytesIO(BytesIO):
    def write(self, data: bytes) -> int:
        if self.tell() + len(data) > MAX_PREVIEW_BYTES:
            raise _PngOutputLimit
        return super().write(data)


def _normalized_crop(crop: object) -> tuple[float, float, float, float] | None:
    if not isinstance(crop, tuple) or len(crop) != 4:
        return None

    values: list[float] = []
    for value in crop:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            number = float(value)
        except (OverflowError, TypeError, ValueError):
            return None
        if not math.isfinite(number) or number < 0 or number > 1:
            return None
        values.append(number)

    if len(values) != 4 or values[0] >= values[2] or values[1] >= values[3]:
        return None
    return values[0], values[1], values[2], values[3]


def _pixel_geometry(
    width: float,
    height: float,
    scale: float,
    crop_amounts: tuple[float, float, float, float],
) -> tuple[int, int, int, int, int, int] | None:
    try:
        source_width = math.ceil(width * scale)
        source_height = math.ceil(height * scale)
        crop_pixels = tuple(math.ceil(value * scale) for value in crop_amounts)
    except (OverflowError, ValueError):
        return None

    crop_left, crop_bottom, crop_right, crop_top = crop_pixels
    pixel_width = source_width - crop_left - crop_right
    pixel_height = source_height - crop_bottom - crop_top
    if (
        source_width < 1
        or source_height < 1
        or source_width > _MAX_C_INT
        or source_height > _MAX_C_INT
        or any(value > _MAX_C_INT for value in crop_pixels)
        or pixel_width < 1
        or pixel_height < 1
        or pixel_width > MAX_RENDER_DIMENSION
        or pixel_height > MAX_RENDER_DIMENSION
        or pixel_width * pixel_height > MAX_RENDER_PIXELS
    ):
        return None
    return (
        pixel_width,
        pixel_height,
        source_width,
        source_height,
        crop_left,
        crop_top,
    )


def _pixel_size(
    width: float,
    height: float,
    scale: float,
    crop_amounts: tuple[float, float, float, float],
) -> tuple[int, int] | None:
    geometry = _pixel_geometry(width, height, scale, crop_amounts)
    if geometry is None:
        return None
    return geometry[0], geometry[1]


def _fit_dpi(width, height, crop, dpi, adaptive):
    if _pixel_size(width, height, dpi / 72, crop) is not None:
        return dpi
    if not adaptive or dpi <= 72 or _pixel_size(width, height, 1, crop) is None:
        return None
    low, high = 72, dpi - 1
    while low < high:
        middle = (low + high + 1) // 2
        if _pixel_size(width, height, middle / 72, crop) is not None:
            low = middle
        else:
            high = middle - 1
    return low


def check_renderer() -> None:
    """Raise when the pinned PDFium library or Pillow renderer is unavailable."""
    pdfium_native.check_renderer()
    from PIL import Image

    if not callable(getattr(Image, "frombuffer", None)):
        raise ImportError("Pillow is missing Image.frombuffer")


def render_page(
    data: bytes,
    page_number: int,
    crop: tuple[float, float, float, float] | None = None,
    *,
    dpi: int = 144,
    grayscale: bool = False,
    adaptive: bool = False,
) -> tuple[RenderedPage | None, str | None]:
    """Render one 1-based page from PDF bytes without writing files."""
    normalized_crop = None
    if crop is not None:
        normalized_crop = _normalized_crop(crop)
        if normalized_crop is None:
            return None, "render_invalid_crop"

    if (
        not isinstance(data, bytes)
        or isinstance(page_number, bool)
        or not isinstance(page_number, int)
        or page_number < 1
        or isinstance(dpi, bool)
        or not isinstance(dpi, int)
        or dpi < 1
        or not isinstance(grayscale, bool)
    ):
        return None, "render_failed"

    try:
        scale = float(dpi) / 72
    except (OverflowError, TypeError, ValueError):
        return None, "render_limit"
    if not math.isfinite(scale):
        return None, "render_limit"

    try:
        check_renderer()
    except MemoryError:
        raise
    except Exception:
        return None, "render_failed"

    from PIL import Image
    if len(data) > _MAX_C_INT:
        return None, "render_limit"

    try:
        with pdfium_native.renderer_session() as api:
            data_buffer = api.ffi.new("char[]", data)
            document = None
            page = None
            bitmap = None
            image = None
            try:
                document = api.FPDF_LoadMemDocument(
                    data_buffer, len(data), api.ffi.NULL
                )
                if (
                    document == api.ffi.NULL
                    or page_number > api.FPDF_GetPageCount(document)
                ):
                    return None, "render_failed"
                page = api.FPDF_LoadPage(document, page_number - 1)
                if page == api.ffi.NULL:
                    return None, "render_failed"

                try:
                    width = float(api.FPDF_GetPageWidthF(page))
                    height = float(api.FPDF_GetPageHeightF(page))
                except (OverflowError, TypeError, ValueError):
                    return None, "render_limit"
                if (
                    not math.isfinite(width)
                    or not math.isfinite(height)
                    or width < 1
                    or height < 1
                    or width > MAX_PAGE_DIMENSION_POINTS
                    or height > MAX_PAGE_DIMENSION_POINTS
                ):
                    return None, "render_limit"

                crop_amounts = (0.0, 0.0, 0.0, 0.0)
                if normalized_crop is not None:
                    left, top, right, bottom = normalized_crop
                    crop_amounts = (
                        left * width,
                        (1 - bottom) * height,
                        (1 - right) * width,
                        top * height,
                    )

                effective_dpi = _fit_dpi(width, height, crop_amounts, dpi, adaptive)
                if effective_dpi is None:
                    return None, "render_limit"
                scale = effective_dpi / 72
                geometry = _pixel_geometry(width, height, scale, crop_amounts)
                if geometry is None:
                    return None, "render_limit"
                (
                    pixel_width,
                    pixel_height,
                    source_width,
                    source_height,
                    crop_left,
                    crop_top,
                ) = geometry

                channels = 1 if grayscale else 3
                stride = pixel_width * channels
                buffer_size = stride * pixel_height
                pixel_buffer = api.ffi.new("unsigned char[]", buffer_size)
                bitmap_format = 1 if grayscale else 2
                bitmap = api.FPDFBitmap_CreateEx(
                    pixel_width,
                    pixel_height,
                    bitmap_format,
                    pixel_buffer,
                    stride,
                )
                if bitmap == api.ffi.NULL:
                    return None, "render_failed"

                actual_stride = api.FPDFBitmap_GetStride(bitmap)
                buffer_pointer = api.FPDFBitmap_GetBuffer(bitmap)
                expected_pointer = api.ffi.cast("void *", pixel_buffer)
                if actual_stride != stride or buffer_pointer != expected_pointer:
                    return None, "render_failed"
                if not api.FPDFBitmap_FillRect(
                    bitmap,
                    0,
                    0,
                    pixel_width,
                    pixel_height,
                    0xFFFFFFFF,
                ):
                    return None, "render_failed"

                # Zero flags omit annotations; widget forms have no form renderer.
                api.FPDF_RenderPageBitmap(
                    bitmap,
                    page,
                    -crop_left,
                    -crop_top,
                    source_width,
                    source_height,
                    0,
                    0,
                )
                mode, raw_mode = ("L", "L") if grayscale else ("RGB", "BGR")
                image = Image.frombuffer(
                    mode,
                    (pixel_width, pixel_height),
                    api.ffi.buffer(pixel_buffer, buffer_size),
                    "raw",
                    raw_mode,
                    stride,
                    1,
                )
                encoded = _CappedBytesIO()
                try:
                    image.save(encoded, format="PNG", optimize=False)
                except _PngOutputLimit:
                    return None, "render_limit"
                png = encoded.getvalue()
                if len(png) > MAX_PREVIEW_BYTES:
                    return None, "render_limit"
                return RenderedPage(png, effective_dpi, pixel_width, pixel_height), None
            finally:
                memory_error = None
                for resource, close in (
                    (image, None),
                    (bitmap, api.FPDFBitmap_Destroy),
                    (page, api.FPDF_ClosePage),
                    (document, api.FPDF_CloseDocument),
                ):
                    try:
                        if resource and close is not None:
                            close(resource)
                        elif resource and close is None:
                            resource.close()
                    except MemoryError as error:
                        if memory_error is None:
                            memory_error = error
                    except Exception:
                        pass
                if memory_error is not None:
                    raise memory_error
    except MemoryError:
        raise
    except Exception:
        return None, "render_failed"
