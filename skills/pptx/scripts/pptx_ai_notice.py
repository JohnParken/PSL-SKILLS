"""Memory-only PPTX AI notice injection shared with the standalone TL-PPTX copy."""

from __future__ import annotations

import copy
import io
import posixpath
import re
import zipfile
from xml.parsers import expat
from xml.etree import ElementTree as ET


# Provenance: `skills/pptx/scripts/pptx_ai_notice.py` is canonical; TL-PPTX ships a byte-identical copy.
NOTICE_TEXT = "本内容由AI生成，仅供参考。"
NOTICE_SHAPE_NAME = "PSL AI Notice"
PRESENTATION_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
DRAWING_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
RELATIONSHIP_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_RELATIONSHIP_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
EMU_PER_INCH = 914400
MAX_PACKAGE_BYTES = 256 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_PART_BYTES = 128 * 1024 * 1024
MAX_SLIDE_XML_BYTES = 32 * 1024 * 1024
MAX_PARTS = 10000
MAX_SLIDES = 200
MAX_XML_DEPTH = 512
MAX_XML_NODES = 500000
SLIDE_PART_RE = re.compile(r"ppt/slides/slide[0-9]+\.xml\Z")

P = f"{{{PRESENTATION_NS}}}"
A = f"{{{DRAWING_NS}}}"
R = f"{{{RELATIONSHIP_NS}}}"
PKG_REL = f"{{{PACKAGE_RELATIONSHIP_NS}}}"
EXPAT_P = PRESENTATION_NS + "}"


class AiNoticeError(ValueError):
    """A generated PPTX cannot safely receive the requested visible notice."""


def _parse_xml(payload: bytes, label: str) -> ET.Element:
    """Parse bounded generator XML after rejecting DTD and entity declarations."""
    if (len(payload) > MAX_SLIDE_XML_BYTES or b"\x00" in payload
            or b"<!DOCTYPE" in payload.upper() or b"<!ENTITY" in payload.upper()):
        raise AiNoticeError(f"Unsafe or oversized XML part: {label}")
    try:
        return ET.fromstring(payload)
    except ET.ParseError as exc:
        raise AiNoticeError(f"Invalid XML part: {label}") from exc


def _slide_order(parts: dict[str, bytes]) -> tuple[list[str], int, int]:
    """Read the presentation's declared slide order and canvas dimensions."""
    presentation = _parse_xml(parts.get("ppt/presentation.xml", b""), "ppt/presentation.xml")
    if presentation.tag != P + "presentation":
        raise AiNoticeError("PPTX presentation root is invalid")
    size = presentation.find(P + "sldSz")
    try:
        width = int(size.get("cx", "")) if size is not None else 0
        height = int(size.get("cy", "")) if size is not None else 0
    except ValueError as exc:
        raise AiNoticeError("PPTX slide dimensions are invalid") from exc
    if width <= 0 or height <= 0:
        raise AiNoticeError("PPTX slide dimensions are missing or invalid")

    slide_ids = presentation.findall(P + "sldIdLst/" + P + "sldId")
    if not 1 <= len(slide_ids) <= MAX_SLIDES:
        raise AiNoticeError("PPTX must contain one to two hundred presentation slides")
    relationships = _parse_xml(parts.get("ppt/_rels/presentation.xml.rels", b""),
                               "ppt/_rels/presentation.xml.rels")
    if relationships.tag != PKG_REL + "Relationships":
        raise AiNoticeError("PPTX presentation relationships are invalid")
    targets = {}
    for relation in relationships.findall(PKG_REL + "Relationship"):
        identifier = relation.get("Id")
        relation_type = relation.get("Type", "")
        target = relation.get("Target", "")
        if not identifier or identifier in targets:
            raise AiNoticeError("PPTX contains missing or duplicate presentation relationship IDs")
        if relation_type == RELATIONSHIP_NS + "/slide":
            if not target or target.startswith("/") or "\\" in target:
                raise AiNoticeError("PPTX slide relationship target is invalid")
            resolved = posixpath.normpath(posixpath.join("ppt", target))
            if not resolved.startswith("ppt/slides/") or resolved.startswith("ppt/slides/../"):
                raise AiNoticeError("PPTX slide relationship target leaves the slides directory")
            targets[identifier] = resolved
        else:
            targets[identifier] = None

    ordered = []
    for slide_id in slide_ids:
        identifier = slide_id.get(R + "id")
        target = targets.get(identifier)
        if target is None or target not in parts or not SLIDE_PART_RE.fullmatch(target):
            raise AiNoticeError("PPTX presentation references a missing slide part")
        if target in ordered:
            raise AiNoticeError("PPTX presentation references the same slide more than once")
        ordered.append(target)
    return ordered, width, height


def _shape_text(shape: ET.Element) -> str:
    return "".join(node.text or "" for node in shape.iter(A + "t"))


def _shape_tree_insertion_offset(payload: bytes, label: str) -> int:
    """Locate the byte offset before a direct extLst or the shape-tree close."""
    parser = expat.ParserCreate(namespace_separator="}")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    stack = []
    tree_depth = None
    extension_offset = None
    closing_offset = None
    node_count = 0

    def start(name, _attributes):
        nonlocal tree_depth, extension_offset, node_count
        node_count += 1
        if node_count > MAX_XML_NODES or len(stack) >= MAX_XML_DEPTH:
            raise AiNoticeError(f"Slide XML exceeds the bounded insertion parse limits: {label}")
        if (tree_depth is None and name == EXPAT_P + "spTree" and len(stack) == 2
                and stack == [EXPAT_P + "sld", EXPAT_P + "cSld"]):
            tree_depth = len(stack) + 1
        elif (tree_depth is not None and len(stack) == tree_depth
              and name == EXPAT_P + "extLst" and extension_offset is None):
            extension_offset = parser.CurrentByteIndex
        stack.append(name)

    def end(name):
        nonlocal tree_depth, closing_offset
        if not stack or stack[-1] != name:
            raise AiNoticeError(f"Slide XML element nesting is invalid: {label}")
        if tree_depth is not None and len(stack) == tree_depth and name == EXPAT_P + "spTree":
            closing_offset = parser.CurrentByteIndex
            tree_depth = None
        stack.pop()

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    try:
        parser.Parse(payload, True)
    except AiNoticeError:
        raise
    except expat.ExpatError as exc:
        raise AiNoticeError(f"Slide XML byte-offset parse failed: {label}") from exc
    offset = extension_offset if extension_offset is not None else closing_offset
    if offset is None or offset < 0 or offset > len(payload):
        raise AiNoticeError(f"Slide shape-tree insertion point was not found: {label}")
    return offset


def _shape_name(shape: ET.Element) -> str:
    properties = shape.find(P + "nvSpPr/" + P + "cNvPr")
    return properties.get("name", "") if properties is not None else ""


def _visible_text_shape(shape: ET.Element) -> bool:
    properties = shape.find(P + "nvSpPr/" + P + "cNvPr")
    if properties is None or properties.get("hidden", "").lower() in ("1", "true"):
        return False
    alpha_values = [item.get("val") for item in shape.iter(A + "alpha")]
    return not alpha_values or any(value != "0" for value in alpha_values)


def _shape_ids(shape_tree: ET.Element) -> set[int]:
    identifiers = set()
    for properties in shape_tree.iter(P + "cNvPr"):
        value = properties.get("id", "")
        try:
            identifier = int(value)
        except ValueError as exc:
            raise AiNoticeError("Slide contains an invalid non-visual shape ID") from exc
        if not 1 <= identifier <= 4294967295 or identifier in identifiers:
            raise AiNoticeError("Slide contains duplicate or out-of-range shape IDs")
        identifiers.add(identifier)
    if not identifiers:
        raise AiNoticeError("Slide shape tree has no non-visual group ID")
    return identifiers


def _bounds(shape: ET.Element) -> tuple[int, int, int, int] | None:
    """Return shape bounds when directly available, without expanding groups."""
    if shape.tag == P + "graphicFrame":
        transform = shape.find(P + "xfrm")
    elif shape.tag in (P + "sp", P + "pic", P + "cxnSp"):
        properties = shape.find(P + "spPr")
        transform = properties.find(A + "xfrm") if properties is not None else None
    else:
        transform = None
    if transform is None:
        return None
    offset, extent = transform.find(A + "off"), transform.find(A + "ext")
    if offset is None or extent is None:
        return None
    try:
        left, top = int(offset.get("x", "")), int(offset.get("y", ""))
        width, height = int(extent.get("cx", "")), int(extent.get("cy", ""))
    except ValueError:
        return None
    if width <= 0 or height <= 0:
        return None
    return left, top, width, height


def _overlap_area(bounds: tuple[int, int, int, int] | None,
                  candidate: tuple[int, int, int, int]) -> int:
    if bounds is None:
        return 0
    left, top, width, height = bounds
    other_left, other_top, other_width, other_height = candidate
    overlap_width = max(0, min(left + width, other_left + other_width) - max(left, other_left))
    overlap_height = max(0, min(top + height, other_top + other_height) - max(top, other_top))
    return overlap_width * overlap_height


def _notice_fragment(identifier: int, x: int, y: int, width: int, height: int) -> bytes:
    """Build one independently styled, selectable DrawingML textbox."""
    margin = min(91440, max(25400, width // 50))
    font_size = 1050
    return (
        f'<p:sp xmlns:p="{PRESENTATION_NS}" xmlns:a="{DRAWING_NS}">'
        f'<p:nvSpPr><p:cNvPr id="{identifier}" name="{NOTICE_SHAPE_NAME}" '
        'descr="AI generation notice"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr>'
        '<p:spPr><a:xfrm><a:off x="' + str(x) + '" y="' + str(y) + '"/>'
        '<a:ext cx="' + str(width) + '" cy="' + str(height) + '"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom>'
        '<a:solidFill><a:srgbClr val="17365D"/></a:solidFill>'
        '<a:ln w="6350"><a:solidFill><a:srgbClr val="17365D"/></a:solidFill></a:ln></p:spPr>'
        '<p:txBody><a:bodyPr wrap="none" anchor="ctr" lIns="' + str(margin)
        + '" rIns="' + str(margin) + '" tIns="0" bIns="0"/><a:lstStyle/>'
        '<a:p><a:pPr algn="ctr"/><a:r><a:rPr lang="zh-CN" sz="' + str(font_size)
        + '" b="1"><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill>'
        '<a:latin typeface="Arial"/><a:ea typeface="Microsoft YaHei"/>'
        '<a:cs typeface="Arial"/></a:rPr><a:t>' + NOTICE_TEXT + '</a:t></a:r>'
        '<a:endParaRPr lang="zh-CN" sz="' + str(font_size) + '"/></a:p></p:txBody></p:sp>'
    ).encode("utf-8")


def _slide_notice(payload: bytes, label: str, slide_width: int, slide_height: int) -> tuple[bytes, bool]:
    """Add or recognize one notice and verify its exact visible text shape."""
    root = _parse_xml(payload, label)
    if root.tag != P + "sld":
        raise AiNoticeError(f"Invalid PresentationML slide part: {label}")
    shape_tree = root.find(P + "cSld/" + P + "spTree")
    if shape_tree is None:
        raise AiNoticeError(f"Slide has no PresentationML shape tree: {label}")
    identifiers = _shape_ids(shape_tree)
    shapes = list(shape_tree)
    exact = [shape for shape in shapes
             if shape.tag == P + "sp" and _shape_text(shape) == NOTICE_TEXT
             and _visible_text_shape(shape)]
    if len(exact) > 1:
        raise AiNoticeError(f"Slide already contains more than one visible AI notice: {label}")
    owned = [shape for shape in shapes if shape.tag == P + "sp" and _shape_name(shape) == NOTICE_SHAPE_NAME]
    if exact:
        if len(owned) > 1 or any(_shape_text(shape) != NOTICE_TEXT for shape in owned):
            raise AiNoticeError(f"Slide contains conflicting AI notice shapes: {label}")
        return payload, False
    if owned:
        raise AiNoticeError(f"Slide contains an incomplete or hidden AI notice shape: {label}")

    margin = min(114300, max(45720, min(slide_width, slide_height) // 50))
    height = min(342900, slide_height - 2 * margin)
    width = min(3200400, slide_width - 2 * margin)
    if width <= 0 or height <= 0:
        raise AiNoticeError(f"Slide canvas is too small for a visible AI notice: {label}")
    text_units = sum(0.55 if character.isascii() else 1.0 for character in NOTICE_TEXT)
    padding = min(91440, width // 20)
    available_points = (width - 2 * padding) / EMU_PER_INCH * 72
    font_size = min(10.5, available_points / text_units)
    if font_size < 6.5:
        raise AiNoticeError(f"Slide canvas is too narrow for a legible AI notice: {label}")
    # The helper currently uses a fixed 10.5-point textbox; reject only canvases too small
    # to hold its intended short line rather than silently shrinking it to unreadable text.
    if font_size < 10.5:
        raise AiNoticeError(f"Slide canvas is too narrow for the fixed-size AI notice: {label}")

    y = slide_height - height - margin
    right_x = slide_width - width - margin
    left_x = margin
    right = (right_x, y, width, height)
    left = (left_x, y, width, height)
    bounds = [_bounds(shape) for shape in shapes]
    right_overlap = sum(_overlap_area(item, right) for item in bounds)
    left_overlap = sum(_overlap_area(item, left) for item in bounds)
    x = right_x if right_overlap == 0 or right_overlap <= left_overlap else left_x

    identifier = max(identifiers) + 1
    if identifier > 4294967295:
        raise AiNoticeError(f"Slide has no available non-visual shape ID: {label}")
    fragment = _notice_fragment(identifier, x, y, width, height)
    insertion_offset = _shape_tree_insertion_offset(payload, label)
    candidate = payload[:insertion_offset] + fragment + payload[insertion_offset:]
    checked = _parse_xml(candidate, label)
    checked_tree = checked.find(P + "cSld/" + P + "spTree")
    if checked_tree is None or len(_shape_ids(checked_tree)) != len(identifiers) + 1:
        raise AiNoticeError(f"AI notice shape failed structural verification: {label}")
    verified = [shape for shape in list(checked_tree)
                if shape.tag == P + "sp" and _shape_text(shape) == NOTICE_TEXT
                and _visible_text_shape(shape)]
    if len(verified) != 1 or _shape_name(verified[0]) != NOTICE_SHAPE_NAME:
        raise AiNoticeError(f"AI notice text failed semantic verification: {label}")
    return candidate, True


def add_ai_notice(payload: bytes) -> tuple[bytes, dict[str, object]]:
    """Add a selectable notice to every declared slide, then verify before returning."""
    if not isinstance(payload, bytes) or not payload or len(payload) > MAX_PACKAGE_BYTES:
        raise AiNoticeError("PPTX candidate is empty or exceeds the bounded package size")
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as source:
            infos = source.infolist()
            if not 1 <= len(infos) <= MAX_PARTS:
                raise AiNoticeError("PPTX candidate has an invalid package part count")
            names = [info.filename for info in infos]
            if len(names) != len(set(names)):
                raise AiNoticeError("PPTX candidate contains duplicate package part names")
            total_uncompressed = 0
            parts = {}
            for info in infos:
                name = info.filename
                segments = name.rstrip("/").split("/")
                if (not name or name.startswith("/") or "\\" in name or "\x00" in name
                        or any(part in ("", ".", "..") for part in segments)):
                    raise AiNoticeError("PPTX candidate contains an unsafe package part name")
                if info.file_size < 0 or info.file_size > MAX_PART_BYTES:
                    raise AiNoticeError(f"PPTX package part exceeds the size limit: {name}")
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_TOTAL_UNCOMPRESSED_BYTES:
                    raise AiNoticeError("PPTX candidate exceeds the total uncompressed size limit")
                part = source.read(info)
                if len(part) != info.file_size:
                    raise AiNoticeError(f"PPTX package part size changed while reading: {name}")
                parts[name] = part
            comment = source.comment
    except AiNoticeError:
        raise
    except (OSError, RuntimeError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise AiNoticeError("PPTX candidate is not a readable ZIP package") from exc

    slide_parts, slide_width, slide_height = _slide_order(parts)
    changes = {}
    added = 0
    existing = 0
    for name in slide_parts:
        candidate, changed = _slide_notice(parts[name], name, slide_width, slide_height)
        if changed:
            changes[name] = candidate
            added += 1
        else:
            existing += 1

    if not changes:
        result = {"status": "passed", "text": NOTICE_TEXT, "slide_count": len(slide_parts),
                  "added": added, "already_present": existing}
        return payload, result

    output = io.BytesIO()
    try:
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.comment = comment
            for info in infos:
                archive.writestr(copy.copy(info), changes.get(info.filename, parts[info.filename]))
        candidate_payload = output.getvalue()
        with zipfile.ZipFile(io.BytesIO(candidate_payload), "r") as verified:
            if [item.filename for item in verified.infolist()] != names:
                raise AiNoticeError("Rebuilt PPTX package failed structural verification")
            for name, original in parts.items():
                if name not in changes and verified.read(name) != original:
                    raise AiNoticeError(f"Unchanged PPTX package part differs after notice insertion: {name}")
            for name in slide_parts:
                slide = _parse_xml(verified.read(name), name)
                tree = slide.find(P + "cSld/" + P + "spTree")
                matching = [shape for shape in list(tree or ())
                            if shape.tag == P + "sp" and _shape_text(shape) == NOTICE_TEXT
                            and _visible_text_shape(shape)]
                if len(matching) != 1:
                    raise AiNoticeError(f"PPTX slide notice verification failed after ZIP rebuild: {name}")
    except AiNoticeError:
        raise
    except (OSError, RuntimeError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise AiNoticeError("In-memory PPTX package rebuild failed") from exc

    result = {"status": "passed", "text": NOTICE_TEXT, "slide_count": len(slide_parts),
              "added": added, "already_present": existing}
    return candidate_payload, result
