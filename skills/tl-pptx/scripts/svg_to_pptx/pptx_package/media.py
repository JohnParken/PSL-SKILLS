"""Bounded in-process SVG rasterization for the internal legacy builder.

Only a standalone SVG root with nested groups and opaque, solid-color rects is
accepted. Geometry is axis-aligned and unitless (or px); CSS, text, images,
references, strokes, transforms, foreign namespaces, and other SVG elements are
rejected. Native DrawingML builds do not use this compatibility renderer.
"""

from __future__ import annotations

import io
import math
import os
import re
import stat
from decimal import Decimal, InvalidOperation
from pathlib import Path

from tl_guard import ContractError, MAX_INPUT_BYTES, validate_svg


PNG_RENDERER: str | None = "pymupdf"
SVG_NS = "http://www.w3.org/2000/svg"
MAX_SIMPLE_SVG_NODES = 2_048
MAX_SIMPLE_SVG_DEPTH = 32
MAX_SIMPLE_SVG_COORDINATE = Decimal("1000000")
MAX_RENDER_DIMENSION = 8_192
MAX_RENDER_PIXELS = 16_000_000
MAX_RENDER_PNG_BYTES = 64 * 1024 * 1024
_NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:px)?$", re.ASCII)
_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$", re.ASCII)
_ROOT_ATTRIBUTES = frozenset({"viewBox", "width", "height"})
_RECT_ATTRIBUTES = frozenset({"x", "y", "width", "height", "fill"})


def get_png_renderer_info() -> tuple[str | None, str, str | None]:
    """Describe the restricted internal renderer, not general SVG support."""
    return (
        PNG_RENDERER,
        "(in-process; standalone solid-rect/group SVG subset only)",
        "Unsupported SVG features are rejected; native DrawingML mode is unaffected.",
    )


def _read_svg_source(svg_path: Path) -> bytes:
    """Read a bounded regular source without following links or special files."""
    path = Path(svg_path)
    no_follow = getattr(os, "O_NOFOLLOW", None)
    if no_follow is None:
        raise PermissionError("SVG rasterization requires no-follow file opens")
    descriptor = os.open(
        path,
        os.O_RDONLY | no_follow | os.O_NONBLOCK,
    )
    try:
        before = os.fstat(descriptor)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_INPUT_BYTES:
            raise ContractError("SVG source must be a bounded regular file")
        with os.fdopen(descriptor, "rb", closefd=False) as source:
            data = source.read(MAX_INPUT_BYTES + 1)
        after = os.fstat(descriptor)
        if (
            len(data) > MAX_INPUT_BYTES
            or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
            or len(data) != after.st_size
        ):
            raise ContractError("SVG source changed while reading or exceeds its byte limit")
        return data
    finally:
        os.close(descriptor)


def _number(raw: str, label: str, *, positive: bool = False) -> Decimal:
    """Parse one finite, bounded SVG number with optional px units."""
    if not isinstance(raw, str) or not _NUMBER_RE.fullmatch(raw):
        raise ContractError(f"Unsupported {label}; use a unitless number or px")
    value_text = raw[:-2] if raw.endswith("px") else raw
    try:
        value = Decimal(value_text)
    except InvalidOperation as exc:
        raise ContractError(f"Invalid {label}") from exc
    if (
        not value.is_finite()
        or abs(value) > MAX_SIMPLE_SVG_COORDINATE
        or (positive and value <= 0)
    ):
        raise ContractError(f"{label} is outside the supported range")
    return value


def _view_box(root) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Parse the required four-number SVG viewBox."""
    raw = root.get("viewBox")
    if not isinstance(raw, str):
        raise ContractError("SVG compatibility input requires viewBox")
    parts = re.split(r"[\s,]+", raw.strip())
    if len(parts) != 4:
        raise ContractError("SVG viewBox must contain four numbers")
    if any(part.endswith("px") for part in parts):
        raise ContractError("SVG viewBox components must be unitless numbers")
    values = tuple(_number(part, "viewBox coordinate") for part in parts)
    x, y, width, height = values
    if width <= 0 or height <= 0:
        raise ContractError("SVG viewBox width and height must be positive")
    if abs(x + width) > MAX_SIMPLE_SVG_COORDINATE or abs(y + height) > MAX_SIMPLE_SVG_COORDINATE:
        raise ContractError("SVG viewBox bounds exceed the supported coordinate range")
    return values


def _root_size(root, box: tuple[Decimal, Decimal, Decimal, Decimal]) -> tuple[int, int]:
    """Derive the SVG's intrinsic output size and reject physical-unit ambiguity."""
    if (root.get("width") is None) != (root.get("height") is None):
        raise ContractError("SVG root must provide both width and height, or neither")
    if root.get("width") is None:
        width, height = box[2], box[3]
    else:
        width = _number(root.get("width"), "SVG width", positive=True)
        height = _number(root.get("height"), "SVG height", positive=True)
        if width * box[3] != height * box[2]:
            raise ContractError("SVG root dimensions must preserve the viewBox aspect ratio")
    return max(1, math.ceil(width)), max(1, math.ceil(height))


def _validate_rect_fill(raw: str | None) -> None:
    """Allow opaque RGB hex colors only; reject CSS names and alpha paints."""
    if not isinstance(raw, str) or not _COLOR_RE.fullmatch(raw):
        raise ContractError("Rect fill must be an opaque #RGB or #RRGGBB color")


def _validate_simple_svg(data: bytes) -> tuple[int, int]:
    """Apply shared source guards and the stricter renderer allowlist."""
    guarded = validate_svg(data)
    if guarded["nodes"] > MAX_SIMPLE_SVG_NODES:
        raise ContractError("SVG renderer node limit exceeded")

    from lxml import etree

    parser = etree.XMLParser(
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        huge_tree=False,
        remove_comments=False,
    )
    try:
        root = etree.fromstring(data, parser)
    except etree.XMLSyntaxError as exc:
        raise ContractError("Invalid SVG XML") from exc
    if root.getroottree().docinfo.doctype:
        raise ContractError("DTD and entity declarations are forbidden")
    if root.tag != f"{{{SVG_NS}}}svg":
        raise ContractError("SVG compatibility input requires an SVG namespace root")

    for attribute in root.attrib:
        if not isinstance(attribute, str) or attribute.startswith("{"):
            raise ContractError("Foreign SVG root attributes are unsupported")
        if attribute not in _ROOT_ATTRIBUTES:
            raise ContractError(f"Unsupported SVG root attribute: {attribute}")

    box = _view_box(root)
    intrinsic_size = _root_size(root, box)
    left, top, box_width, box_height = box
    right, bottom = left + box_width, top + box_height
    nodes = 0
    rectangles = 0
    stack = [(root, 1)]
    while stack:
        element, depth = stack.pop()
        nodes += 1
        if nodes > MAX_SIMPLE_SVG_NODES or depth > MAX_SIMPLE_SVG_DEPTH:
            raise ContractError("SVG renderer node or depth limit exceeded")
        if not isinstance(element.tag, str):
            raise ContractError("SVG comments and non-element nodes are unsupported")
        qualified = etree.QName(element)
        if qualified.namespace != SVG_NS:
            raise ContractError("Foreign SVG namespaces are unsupported")
        local = qualified.localname
        if local == "svg":
            if element is not root:
                raise ContractError("Nested SVG roots are unsupported")
            allowed = _ROOT_ATTRIBUTES
        elif local == "g":
            allowed = frozenset()
        elif local == "rect":
            allowed = _RECT_ATTRIBUTES
            rectangles += 1
            if len(element):
                raise ContractError("Rect children are unsupported")
            rect_x = _number(element.get("x", "0"), "rect x")
            rect_y = _number(element.get("y", "0"), "rect y")
            rect_width = _number(
                element.get("width", ""), "rect width", positive=True,
            )
            rect_height = _number(
                element.get("height", ""), "rect height", positive=True,
            )
            if (
                rect_x < left
                or rect_y < top
                or rect_x + rect_width > right
                or rect_y + rect_height > bottom
            ):
                raise ContractError("Rect geometry must remain inside the SVG viewBox")
            _validate_rect_fill(element.get("fill"))
        else:
            raise ContractError(f"Unsupported SVG compatibility element: {local}")

        for attribute in element.attrib:
            if not isinstance(attribute, str) or attribute.startswith("{"):
                raise ContractError("Foreign SVG attributes are unsupported")
            if attribute not in allowed:
                raise ContractError(f"Unsupported SVG {local} attribute: {attribute}")
        if element.text and element.text.strip():
            raise ContractError("SVG text content is unsupported")
        for child in element:
            if child.tail and child.tail.strip():
                raise ContractError("SVG text content is unsupported")
        stack.extend((child, depth + 1) for child in element)

    if rectangles == 0:
        raise ContractError("SVG compatibility input must contain at least one rect")
    return intrinsic_size


def validate_simple_svg(svg_path: Path) -> tuple[int, int]:
    """Validate a bounded source before the internal legacy build starts."""
    data = _read_svg_source(svg_path)
    return _validate_simple_svg(data)


def _render_dimensions(
    width: int | None,
    height: int | None,
    intrinsic_size: tuple[int, int],
) -> tuple[int, int]:
    """Resolve and bound the exact target pixel dimensions."""
    if (width is None) != (height is None):
        raise ContractError("Both render width and height must be provided together")
    if width is None:
        width, height = intrinsic_size
    if isinstance(width, float) and math.isfinite(width) and width.is_integer():
        width = int(width)
    if isinstance(height, float) and math.isfinite(height) and height.is_integer():
        height = int(height)
    if (
        isinstance(width, bool)
        or isinstance(height, bool)
        or not isinstance(width, int)
        or not isinstance(height, int)
        or width <= 0
        or height <= 0
    ):
        raise ContractError("Render width and height must be positive integers")
    if (
        width > MAX_RENDER_DIMENSION
        or height > MAX_RENDER_DIMENSION
        or width * height > MAX_RENDER_PIXELS
    ):
        raise ContractError("SVG render dimensions exceed the pixel limit")
    return width, height


def _open_renderer():
    """Load only the pinned in-process renderer used by this distribution."""
    import fitz

    if fitz.VersionBind != "1.24.2":
        raise RuntimeError("Restricted SVG rasterization requires PyMuPDF 1.24.2")
    return fitz


def _png_bytes_valid(data: bytes, size: tuple[int, int]) -> bool:
    """Verify PNG type, exact dimensions, and visible alpha before use."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) > MAX_RENDER_PNG_BYTES:
        return False
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG" or image.size != size:
                return False
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            if "A" in image.getbands() and image.getchannel("A").getbbox() is None:
                return False
    except (OSError, ValueError):
        return False
    return True


def _render_svg_data(
    data: bytes,
    png_path: Path,
    size: tuple[int, int],
    intrinsic_size: tuple[int, int],
) -> bool:
    """Rasterize one already-validated standalone SVG and verify its PNG."""
    fitz = _open_renderer()
    document = fitz.open(stream=data, filetype="svg")
    try:
        if document.page_count != 1:
            raise ContractError("An SVG raster source must produce exactly one page")
        page = document[0]
        page_width, page_height = float(page.rect.width), float(page.rect.height)
        if (
            not math.isfinite(page_width)
            or not math.isfinite(page_height)
            or page_width <= 0
            or page_height <= 0
            or math.ceil(page_width) != intrinsic_size[0]
            or math.ceil(page_height) != intrinsic_size[1]
        ):
            raise ContractError("PyMuPDF SVG page size differs from the validated root size")
        matrix = fitz.Matrix(size[0] / page_width, size[1] / page_height)
        pixmap = page.get_pixmap(
            matrix=matrix,
            colorspace=fitz.csRGB,
            alpha=True,
            annots=False,
        )
        if (pixmap.width, pixmap.height) != size:
            raise ContractError("PyMuPDF did not honor the requested PNG dimensions")
        payload = pixmap.tobytes("png")
    finally:
        document.close()

    if not _png_bytes_valid(payload, size):
        raise ContractError("PyMuPDF produced an invalid or fully transparent PNG")
    png_path = Path(png_path)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(
        png_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    identity = os.fstat(descriptor)
    try:
        with os.fdopen(descriptor, "wb", closefd=False) as target:
            target.write(payload)
            target.flush()
            os.fsync(descriptor)
        current = os.stat(png_path, follow_symlinks=False)
        if (
            (current.st_dev, current.st_ino) != (identity.st_dev, identity.st_ino)
            or current.st_size != len(payload)
        ):
            raise OSError("Rendered PNG path changed during publication")
    except BaseException:
        try:
            current = os.stat(png_path, follow_symlinks=False)
            if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                os.unlink(png_path)
        except OSError:
            pass
        raise
    finally:
        os.close(descriptor)
    return True


def convert_svg_to_png(
    svg_path: Path,
    png_path: Path,
    width: int | None = None,
    height: int | None = None,
) -> bool:
    """Rasterize only the validated simple SVG subset with PyMuPDF 1.24.2."""
    data = _read_svg_source(svg_path)
    intrinsic_size = _validate_simple_svg(data)
    size = _render_dimensions(width, height, intrinsic_size)
    return _render_svg_data(data, png_path, size, intrinsic_size)


def convert_svg_to_png_cached(
    svg_path: Path,
    png_path: Path,
    width: int | None = None,
    height: int | None = None,
    cache_dir: Path | None = None,
) -> bool:
    """Render from the validated source; keep the old cache argument compatible.

    This restricted renderer intentionally does not trust or read cache files.
    """
    del cache_dir
    return convert_svg_to_png(svg_path, png_path, width, height)
