"""Extract bounded, visible PDF form values and stored textual comments."""

from __future__ import annotations

import json
import math
import unicodedata
from typing import Any

from pdfminer.pdftypes import PDFObjRef
from pdfminer.psparser import PSLiteral
from pdfminer.utils import decode_text


MAX_PAGE_ANNOTATIONS = 128
MAX_OBJECT_RESOLUTIONS = 1_024
MAX_FIELD_DEPTH = 32
MAX_CHOICE_VALUES = 64
MAX_DETAIL_CHOICES = 16
MAX_TEXT_BYTES = 8_192
MAX_TEXT_CHARACTERS = 4_096
MAX_RECORD_UTF8_BYTES = 1_800

_HIDDEN_FLAGS = 1 | 2 | 32
_PASSWORD_FLAG = 1 << 12
_RADIO_FLAG = 1 << 15
_PUSHBUTTON_FLAG = 1 << 16
_FILE_SELECT_FLAG = 1 << 20
_COMBO_FLAG = 1 << 17
_COMMENT_TYPES = {
    "Text": "note",
    "FreeText": "free_text",
    "Highlight": "highlight",
    "Underline": "underline",
    "StrikeOut": "strikeout",
    "Squiggly": "squiggly",
    "Stamp": "stamp",
}
_MISSING = object()


class _MalformedAnnotation(Exception):
    """A relevant object cannot be safely interpreted."""


class _AnnotationLimit(Exception):
    """A configured annotation extraction bound was reached."""


class _ResolutionBudget:
    def __init__(self) -> None:
        self.used = 0


def project_annotations(page: Any, *, details: bool = False) -> tuple[list[dict[str, Any]], set[str]]:
    """Project visible widgets and supported stored comments from one page.

    Form values are the PDF's saved ``/V`` values; appearance streams are not
    consulted. Only annotation dictionaries and the AcroForm XFA marker are
    inspected. Action, appearance, attachment, and unrelated catalog objects
    are never followed. Invalid relevant objects add ``annotations_unread``
    while independent valid records remain available.
    """
    blocks: list[dict[str, Any]] = []
    issues: set[str] = set()
    budget = _ResolutionBudget()
    seen_forms: set[str] = set()

    if _has_xfa(page, budget, issues):
        issues.add("forms_unread")

    raw_annots = getattr(getattr(page, "page_obj", None), "annots", None)
    if raw_annots is None:
        return blocks, issues

    try:
        annots = _resolve(raw_annots, budget)
        if not isinstance(annots, (list, tuple)):
            raise _MalformedAnnotation
        if len(annots) > MAX_PAGE_ANNOTATIONS:
            issues.add("annotation_limit")
        annots = annots[:MAX_PAGE_ANNOTATIONS]
    except _AnnotationLimit:
        issues.add("annotation_limit")
        return blocks, issues
    except MemoryError:
        raise
    except Exception:
        issues.add("annotations_unread")
        return blocks, issues

    for raw_annot in annots:
        try:
            annot = _resolve(raw_annot, budget)
            if not isinstance(annot, dict):
                raise _MalformedAnnotation
            subtype = _name(annot.get("Subtype", _MISSING), budget)
            if subtype == "Link":
                continue
            if subtype != "Widget" and subtype not in _COMMENT_TYPES:
                continue

            flags = _integer(annot.get("F", 0), budget)
            if flags & _HIDDEN_FLAGS:
                continue

            visible_bbox = _visible_raw_page_bbox(page)
            annot_bbox = _annotation_bbox(annot, budget)
            if not _intersects(visible_bbox, annot_bbox):
                continue

            if subtype == "Widget":
                record, form_issue = _project_widget(annot, budget, details=details, issues=issues)
                if form_issue:
                    issues.add("forms_unread")
                if record is not None:
                    if details:
                        record = _with_position(record, visible_bbox, annot_bbox, page.rotation, issues)
                    _append_record(record, blocks, issues, seen_forms)
                continue

            contents = annot.get("Contents", _MISSING)
            if contents is _MISSING or contents is None:
                continue
            text = _text(contents, budget)
            if not text or not text.strip():
                continue
            record = {"annotation": {"type": _COMMENT_TYPES[subtype], "text": text}}
            if details:
                record = _with_position(record, visible_bbox, annot_bbox, page.rotation, issues)
            _append_record(record, blocks, issues)
        except _AnnotationLimit:
            issues.add("annotation_limit")
            if budget.used > MAX_OBJECT_RESOLUTIONS:
                break
        except MemoryError:
            raise
        except Exception:
            issues.add("annotations_unread")

    return blocks, issues


def _has_xfa(page: Any, budget: _ResolutionBudget, issues: set[str]) -> bool:
    """Detect only the catalog AcroForm XFA marker, without reading its data."""
    document = getattr(getattr(page, "page_obj", None), "doc", None)
    catalog = getattr(document, "catalog", None)
    if not isinstance(catalog, dict) or "AcroForm" not in catalog:
        return False
    try:
        acroform = _resolve(catalog["AcroForm"], budget)
        if not isinstance(acroform, dict):
            raise _MalformedAnnotation
        return "XFA" in acroform and acroform["XFA"] is not None
    except _AnnotationLimit:
        issues.add("annotation_limit")
    except MemoryError:
        raise
    except Exception:
        issues.add("annotations_unread")
    return False


def _resolve(value: Any, budget: _ResolutionBudget) -> Any:
    """Resolve one indirect chain explicitly with cycle and work bounds."""
    seen: set[tuple[int, int]] = set()
    while isinstance(value, PDFObjRef):
        identity = (id(value.doc), value.objid)
        if identity in seen:
            raise _MalformedAnnotation
        seen.add(identity)
        budget.used += 1
        if budget.used > MAX_OBJECT_RESOLUTIONS:
            raise _AnnotationLimit
        value = value.resolve()
    return value


def _name(value: Any, budget: _ResolutionBudget) -> str:
    value = _resolve(value, budget)
    if isinstance(value, PSLiteral):
        return value.name
    if isinstance(value, str):
        return value[1:] if value.startswith("/") else value
    raise _MalformedAnnotation


def _integer(value: Any, budget: _ResolutionBudget) -> int:
    value = _resolve(value, budget)
    if type(value) is not int:
        raise _MalformedAnnotation
    return value


def _text(value: Any, budget: _ResolutionBudget, *, allow_name: bool = False) -> str:
    value = _resolve(value, budget)
    if isinstance(value, bytes):
        if len(value) > MAX_TEXT_BYTES:
            raise _AnnotationLimit
        if value.startswith(b"\xef\xbb\xbf"):
            result = value.decode("utf-8-sig")
        elif value.startswith(b"\xfe\xff"):
            result = value[2:].decode("utf-16-be")
        else:
            result = decode_text(value)
    elif isinstance(value, str):
        if len(value) > MAX_TEXT_CHARACTERS:
            raise _AnnotationLimit
        result = value
    elif allow_name and isinstance(value, PSLiteral):
        result = value.name
    else:
        raise _MalformedAnnotation
    if len(result) > MAX_TEXT_CHARACTERS:
        raise _AnnotationLimit
    result = unicodedata.normalize("NFC", result.replace("\r\n", "\n").replace("\r", "\n"))
    return "".join(
        char
        for char in result
        if char in "\n\t\u200c\u200d" or unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
    )


def _visible_raw_page_bbox(page: Any) -> tuple[float, float, float, float]:
    """Return visible bounds in the PDF user-space used by annotation Rect."""
    page_obj = getattr(page, "page_obj", None)
    media_bbox = _bbox(getattr(page_obj, "mediabox", None))
    crop_bbox = _bbox(getattr(page_obj, "cropbox", None))
    rotation = getattr(page, "rotation", None)
    if type(rotation) is not int or rotation not in {0, 90, 180, 270}:
        raise _MalformedAnnotation
    visible = _intersection(media_bbox, crop_bbox)
    if visible is None:
        raise _MalformedAnnotation
    return visible


def _annotation_bbox(
    annot: dict[str, Any], budget: _ResolutionBudget
) -> tuple[float, float, float, float]:
    raw_rect = _resolve(annot.get("Rect", _MISSING), budget)
    if not isinstance(raw_rect, (list, tuple)) or len(raw_rect) != 4:
        raise _MalformedAnnotation
    coords = tuple(_number(_resolve(part, budget)) for part in raw_rect)
    rx0, rx1 = sorted((coords[0], coords[2]))
    ry0, ry1 = sorted((coords[1], coords[3]))
    if rx0 == rx1 or ry0 == ry1:
        raise _MalformedAnnotation

    return rx0, ry0, rx1, ry1


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _MalformedAnnotation
    number = float(value)
    if not math.isfinite(number):
        raise _MalformedAnnotation
    return number


def _bbox(value: Any) -> tuple[float, float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise _MalformedAnnotation
    coords = tuple(_number(part) for part in value)
    x0, x1 = sorted((coords[0], coords[2]))
    y0, y1 = sorted((coords[1], coords[3]))
    if x0 == x1 or y0 == y1:
        raise _MalformedAnnotation
    return x0, y0, x1, y1


def _intersection(
    first: tuple[float, float, float, float], second: tuple[float, float, float, float]
) -> tuple[float, float, float, float] | None:
    x0 = max(first[0], second[0])
    top = max(first[1], second[1])
    x1 = min(first[2], second[2])
    bottom = min(first[3], second[3])
    if x0 >= x1 or top >= bottom:
        return None
    return x0, top, x1, bottom


def _intersects(
    page_bbox: tuple[float, float, float, float],
    annot_bbox: tuple[float, float, float, float],
) -> bool:
    return _intersection(page_bbox, annot_bbox) is not None


def _project_widget(
    widget: dict[str, Any], budget: _ResolutionBudget, *, details: bool, issues: set[str]
) -> tuple[dict[str, Any] | None, bool]:
    name_parts: list[str] = []
    values: dict[str, Any] = {}
    seen_nodes: set[int] = set()
    current: Any = widget
    for _ in range(MAX_FIELD_DEPTH):
        node = _resolve(current, budget)
        if not isinstance(node, dict) or id(node) in seen_nodes:
            raise _MalformedAnnotation
        seen_nodes.add(id(node))
        for key in (("FT", "Ff", "V", "TU", "Opt") if details else ("FT", "Ff", "V")):
            if key not in values and key in node:
                values[key] = node[key]
        partial_name = node.get("T", _MISSING)
        if partial_name is not _MISSING and partial_name is not None:
            part = _text(partial_name, budget)
            if part:
                name_parts.append(part)
        parent = node.get("Parent", _MISSING)
        if parent is _MISSING or parent is None:
            break
        current = parent
    else:
        raise _AnnotationLimit

    name = ".".join(reversed(name_parts))
    if not name or "FT" not in values:
        raise _MalformedAnnotation
    field_type = _name(values["FT"], budget)
    field_flags = _integer(values.get("Ff", 0), budget)
    form_type: str
    if field_type == "Tx":
        if field_flags & (_PASSWORD_FLAG | _FILE_SELECT_FLAG):
            return None, False
        form_type = "text"
    elif field_type == "Btn":
        if field_flags & _PUSHBUTTON_FLAG:
            return None, True
        form_type = "radio" if field_flags & _RADIO_FLAG else "checkbox"
    elif field_type == "Ch":
        form_type = "choice"
    else:
        return None, True

    raw_value = values.get("V", None)
    if form_type == "choice":
        value = _choice_value(raw_value, budget)
    else:
        value = None if raw_value is None else _text(raw_value, budget, allow_name=True)
    form = {"name": name, "type": form_type, "value": value}
    if details:
        try:
            evidence = _widget_details(form_type, field_flags, widget, values, budget, issues)
        except _AnnotationLimit:
            issues.add("form_detail_limit")
        except MemoryError:
            raise
        except Exception:
            issues.add("form_details_unread")
        else:
            form.update(evidence)
    return {"form": form}, False


def _widget_details(form_type, flags, widget, values, budget, issues):
    detail = {}
    if values.get("TU") is not None:
        label = _text(values["TU"], budget)
        if label:
            detail["label"] = label
    if form_type == "choice":
        detail["kind"] = "dropdown" if flags & _COMBO_FLAG else "listbox"
        options = _resolve(values.get("Opt"), budget)
        if options is not None:
            if not isinstance(options, (list, tuple)):
                raise _MalformedAnnotation
            if len(options) > MAX_DETAIL_CHOICES:
                issues.add("form_detail_limit")
            detail["options"] = [_option_details(option, budget) for option in options[:MAX_DETAIL_CHOICES]]
    if form_type in {"checkbox", "radio"}:
        appearance = _resolve(widget.get("AP"), budget)
        states = _resolve(appearance.get("N"), budget) if isinstance(appearance, dict) else None
        if isinstance(states, dict):
            if len(states) > MAX_DETAIL_CHOICES:
                issues.add("form_detail_limit")
            detail["states"] = [_text(state, budget) for state in list(states)[:MAX_DETAIL_CHOICES]]
        if widget.get("AS") is not None:
            detail["appearance_state"] = _text(widget["AS"], budget, allow_name=True)
    return detail


def _option_details(option, budget):
    option = _resolve(option, budget)
    if isinstance(option, (tuple, list)):
        if len(option) != 2:
            raise _MalformedAnnotation
        value, label = (_text(part, budget, allow_name=True) for part in option)
    else:
        value = label = _text(option, budget, allow_name=True)
    return {"value": value, "label": label}


def _with_position(record, boundary, bbox, rotation, issues):
    # Annotation Rect and boundaries are in unrotated PDF coordinates.
    clipped = _intersection(boundary, bbox)
    left, bottom, right, top = boundary
    x0 = (clipped[0] - left) / (right - left)
    x1 = (clipped[2] - left) / (right - left)
    y0 = (top - clipped[3]) / (top - bottom)
    y1 = (top - clipped[1]) / (top - bottom)
    corners = {0: (x0, y0, x1, y1), 90: (1-y1, x0, 1-y0, x1),
               180: (1-x1, 1-y1, 1-x0, 1-y0), 270: (y0, 1-x1, y1, 1-x0)}
    key, = record
    result = {key: {**record[key], "bbox": [round(value, 6) for value in corners[rotation]]}}
    if len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= MAX_RECORD_UTF8_BYTES:
        return result
    issues.add("form_detail_limit" if key == "form" else "annotation_limit")
    fields = ("name", "type", "value") if key == "form" else ("type", "text")
    return {key: {field: record[key][field] for field in fields}}


def _choice_value(value: Any, budget: _ResolutionBudget) -> str | list[str] | None:
    if value is None:
        return None
    value = _resolve(value, budget)
    if isinstance(value, (list, tuple)):
        if len(value) > MAX_CHOICE_VALUES:
            raise _AnnotationLimit
        return [_text(item, budget, allow_name=True) for item in value]
    return _text(value, budget, allow_name=True)


def _append_record(
    record: dict[str, Any], blocks: list[dict[str, Any]], issues: set[str], seen: set[str] | None = None
) -> None:
    serialized = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    if len(serialized.encode("utf-8")) > MAX_RECORD_UTF8_BYTES:
        issues.add("annotation_limit")
        return
    if seen is not None:
        if serialized in seen:
            return
        seen.add(serialized)
    blocks.append(record)
