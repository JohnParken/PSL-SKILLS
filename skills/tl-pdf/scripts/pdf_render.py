"""Bounded in-memory rendering of one visible PDF page to PNG."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import math


MAX_RENDER_PIXELS = 12_000_000
MAX_RENDER_DIMENSION = 5_000
MAX_PAGE_DIMENSION_POINTS = 20_000
MAX_PREVIEW_BYTES = 13_000_000

__all__ = ["RenderedPage", "render_page"]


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

    left, top, right, bottom = values
    if left >= right or top >= bottom:
        return None
    return left, top, right, bottom


def _pixel_size(
    width: float,
    height: float,
    scale: float,
    crop_amounts: tuple[float, float, float, float],
) -> tuple[int, int] | None:
    try:
        source_width = math.ceil(width * scale)
        source_height = math.ceil(height * scale)
        crop_pixels = tuple(math.ceil(value * scale) for value in crop_amounts)
    except (OverflowError, ValueError):
        return None

    pixel_width = source_width - crop_pixels[0] - crop_pixels[2]
    pixel_height = source_height - crop_pixels[1] - crop_pixels[3]
    if (
        pixel_width < 1
        or pixel_height < 1
        or pixel_width > MAX_RENDER_DIMENSION
        or pixel_height > MAX_RENDER_DIMENSION
        or pixel_width * pixel_height > MAX_RENDER_PIXELS
    ):
        return None
    return pixel_width, pixel_height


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
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(data)
    except MemoryError:
        raise
    except Exception:
        return None, "render_failed"

    page = None
    bitmap = None
    image = None
    try:
        if page_number > len(document):
            return None, "render_failed"
        page = document[page_number - 1]
        try:
            width, height = (float(value) for value in page.get_size())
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

        bitmap = page.render(
            scale=effective_dpi / 72,
            crop=crop_amounts,
            draw_annots=False,
            may_draw_forms=False,
            fill_color=(255, 255, 255, 255),
            grayscale=grayscale,
        )
        pixel_width = int(bitmap.width)
        pixel_height = int(bitmap.height)
        if (
            pixel_width < 1
            or pixel_height < 1
            or pixel_width > MAX_RENDER_DIMENSION
            or pixel_height > MAX_RENDER_DIMENSION
            or pixel_width * pixel_height > MAX_RENDER_PIXELS
        ):
            return None, "render_limit"

        image = bitmap.to_pil()
        encoded = _CappedBytesIO()
        try:
            image.save(encoded, format="PNG", optimize=False)
        except _PngOutputLimit:
            return None, "render_limit"
        png = encoded.getvalue()
        if len(png) > MAX_PREVIEW_BYTES:
            return None, "render_limit"
        return RenderedPage(png, effective_dpi, pixel_width, pixel_height), None
    except MemoryError:
        raise
    except Exception:
        return None, "render_failed"
    finally:
        for resource in (image, bitmap, page, document):
            close = getattr(resource, "close", None)
            if close is not None:
                try:
                    close()
                except MemoryError:
                    raise
                except Exception:
                    pass
