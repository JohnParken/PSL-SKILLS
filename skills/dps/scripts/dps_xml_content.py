"""Extract readable content from an already validated PresentationML part."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Callable, Iterable, Optional

from dps_xml_charts import chart_block as _chart_block

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
M = "http://schemas.openxmlformats.org/officeDocument/2006/math"

_NS = {"p": P, "a": A, "r": R, "c": C, "mc": MC}
_UNDERSTOOD_MC_URIS = frozenset((P, A, R, C, MC))
_MAX_TABLE_CELLS = 20000
_MAX_TABLE_ROWS = 2000
_MAX_TABLE_SPAN = 1000
_MAX_MERGE_VALIDATION_CELLS = 20000

Resolver = Callable[[str, str, str], Optional[tuple[str, ET.Element]]]

def _q(namespace: str, local: str) -> str:
    return "{%s}%s" % (namespace, local)


def _children(parent: ET.Element, tag: str) -> Iterable[ET.Element]:
    for child in parent:
        if child.tag == tag:
            yield child


def _local_name(element: ET.Element) -> str:
    if not isinstance(element.tag, str):
        return ""
    return element.tag.rsplit("}", 1)[-1]


def _issue(issues: list[dict], code: str, object_name: Optional[str] = None) -> None:
    item = {"code": code}
    if object_name:
        item["object"] = object_name
    issues.append(item)


def _object_name(element: ET.Element) -> Optional[str]:
    for path in (
        "./p:nvSpPr/p:cNvPr",
        "./p:nvCxnSpPr/p:cNvPr",
        "./p:nvGraphicFramePr/p:cNvPr",
        "./p:nvPicPr/p:cNvPr",
        "./p:nvGrpSpPr/p:cNvPr",
    ):
        props = element.find(path, _NS)
        if props is None:
            continue
        name = props.get("name")
        if name:
            clean_name = "".join(character for character in name[:80] if character.isprintable())
            bounded = " ".join(clean_name.split())
            if bounded:
                return bounded
    return {
        _q(P, "sp"): "shape",
        _q(P, "cxnSp"): "connector",
        _q(P, "graphicFrame"): "graphic frame",
        _q(P, "pic"): "picture",
        _q(P, "grpSp"): "group",
    }.get(element.tag, "drawing object")


def _is_hidden(element: ET.Element) -> bool:
    for path in (
        "./p:nvSpPr/p:cNvPr",
        "./p:nvCxnSpPr/p:cNvPr",
        "./p:nvGraphicFramePr/p:cNvPr",
        "./p:nvPicPr/p:cNvPr",
        "./p:nvGrpSpPr/p:cNvPr",
    ):
        props = element.find(path, _NS)
        if props is not None and _truthy(props.get("hidden")):
            return True
    return False


def _selected_alternate(
    element: ET.Element,
    issues: list[dict],
    object_name: Optional[str],
) -> list[ET.Element]:
    choices = [child for child in list(element) if child.tag == _q(MC, "Choice")]
    fallback = next(
        (child for child in list(element) if child.tag == _q(MC, "Fallback")),
        None,
    )
    selected = None
    skipped_before = False
    for choice in choices:
        required = getattr(choice, "required_namespaces", None)
        supported = (
            isinstance(required, (tuple, list))
            and bool(required)
            and all(
                isinstance(uri, str) and uri in _UNDERSTOOD_MC_URIS
                for uri in required
            )
        )
        if supported:
            selected = choice
            break
        skipped_before = True
    if selected is not None:
        if skipped_before:
            _issue(issues, "alternate_content_branch_skipped", object_name)
        return list(selected)
    if fallback is not None:
        if choices:
            _issue(issues, "alternate_content_fallback_used", object_name)
        return list(fallback)
    _issue(issues, "alternate_content_branch_unhandled", object_name)
    return []


def _effective_children(
    parent: ET.Element,
    issues: list[dict],
    object_name: Optional[str],
) -> Iterable[ET.Element]:
    for child in list(parent):
        if child.tag == _q(MC, "AlternateContent"):
            yield from _selected_alternate(child, issues, object_name)
        else:
            yield child


def _find_placeholder(element: ET.Element) -> Optional[ET.Element]:
    for path in (
        "./p:nvSpPr/p:nvPr/p:ph",
        "./p:nvCxnSpPr/p:nvPr/p:ph",
        "./p:nvGraphicFramePr/p:nvPr/p:ph",
        "./p:nvPicPr/p:nvPr/p:ph",
        "./p:nvGrpSpPr/p:nvPr/p:ph",
    ):
        placeholder = element.find(path, _NS)
        if placeholder is not None:
            return placeholder
    return None


def _notes_shape_allowed(element: ET.Element) -> bool:
    placeholder = _find_placeholder(element)
    if placeholder is None:
        return True
    return placeholder.get("type") == "body"


def _is_notes_slide_image(element: ET.Element) -> bool:
    placeholder = _find_placeholder(element)
    return placeholder is not None and placeholder.get("type") == "sldImg"


def _paragraph_text(
    paragraph: ET.Element,
    issues: list[dict],
    object_name: Optional[str],
) -> str:
    pieces: list[str] = []

    def append_run(run: ET.Element) -> None:
        for child in _effective_children(run, issues, object_name):
            if child.tag == _q(A, "t"):
                pieces.append(child.text or "")
            elif child.tag == _q(A, "rPr"):
                continue
            elif child.tag == _q(A, "extLst"):
                _issue(issues, "unsupported_paragraph_extension", object_name)
            elif child.tag.startswith("{%s}" % M):
                _issue(issues, "unsupported_math_content", object_name)
            else:
                _issue(issues, "unsupported_paragraph_content", object_name)

    def visit(child: ET.Element) -> None:
        if child.tag == _q(MC, "AlternateContent"):
            for selected in _selected_alternate(child, issues, object_name):
                visit(selected)
            return
        if child.tag in (_q(A, "r"), _q(A, "fld")):
            append_run(child)
        elif child.tag == _q(A, "br"):
            pieces.append("\n")
        elif child.tag == _q(A, "tab"):
            pieces.append("\t")
        elif child.tag in (_q(A, "pPr"), _q(A, "endParaRPr")):
            return
        elif child.tag == _q(A, "extLst"):
            _issue(issues, "unsupported_paragraph_extension", object_name)
        elif child.tag.startswith("{%s}" % M):
            _issue(issues, "unsupported_math_content", object_name)
        else:
            _issue(issues, "unsupported_paragraph_content", object_name)

    for child in _effective_children(paragraph, issues, object_name):
        visit(child)
    return "".join(pieces)


def _paragraphs(
    element: ET.Element,
    issues: list[dict],
    object_name: Optional[str],
) -> list[ET.Element]:
    found: list[ET.Element] = []

    for child in _effective_children(element, issues, object_name):
        if child.tag == _q(A, "p"):
            found.append(child)
        elif child.tag in (_q(A, "bodyPr"), _q(A, "lstStyle")):
            continue
        elif child.tag == _q(A, "extLst"):
            _issue(issues, "unsupported_text_body_extension", object_name)
        elif child.tag.startswith("{%s}" % M):
            _issue(issues, "unsupported_math_content", object_name)
        else:
            _issue(issues, "unsupported_text_body_content", object_name)
    return found


def _text_body(
    tx_body: Optional[ET.Element],
    issues: list[dict],
    object_name: Optional[str],
) -> Optional[str]:
    if tx_body is None:
        return None
    paragraphs = _paragraphs(tx_body, issues, object_name)
    if not paragraphs:
        return None
    text = "\n".join(
        _paragraph_text(paragraph, issues, object_name) for paragraph in paragraphs
    )
    return text if text else None


def _shape_kind(element: ET.Element) -> str:
    placeholder = _find_placeholder(element)
    if placeholder is not None and placeholder.get("type") in ("title", "ctrTitle"):
        return "title"
    c_nv_sp_pr = element.find("./p:nvSpPr/p:cNvSpPr", _NS)
    if c_nv_sp_pr is not None and c_nv_sp_pr.get("txBox", "0") in ("1", "true"):
        return "textbox"
    return "paragraph"


def _append_shape_text(
    element: ET.Element,
    blocks: list[dict],
    issues: list[dict],
    notes: bool,
) -> None:
    if notes and not _notes_shape_allowed(element):
        return
    object_name = _object_name(element)
    if element.find("./p:spPr/a:blipFill", _NS) is not None:
        _issue(issues, "unsupported_picture", object_name)
    body = element.find("./p:txBody", _NS)
    if body is None:
        return
    paragraphs = _paragraphs(body, issues, object_name)
    text = "\n".join(_paragraph_text(paragraph, issues, object_name) for paragraph in paragraphs)
    if not text:
        return
    kind = _shape_kind(element)
    block = {"kind": kind, "text": text}
    if kind != "title":
        levels = []
        for paragraph in paragraphs:
            properties = paragraph.find("./a:pPr", _NS)
            level = properties.get("lvl", "0") if properties is not None else "0"
            if level not in ("0", "1", "2", "3", "4", "5", "6", "7", "8"):
                _issue(issues, "paragraph_levels_unavailable", object_name)
                break
            levels.append(int(level))
        else:
            if any(levels):
                block["paragraph_levels"] = levels
    blocks.append(block)


def _truthy(value: Optional[str]) -> bool:
    return value is not None and value.lower() in ("1", "true", "on")


def _positive_span(
    cell: ET.Element,
    attribute: str,
    issues: list[dict],
    object_name: Optional[str],
) -> Optional[int]:
    raw = cell.get(attribute)
    if raw is None:
        return 1
    if not raw.isascii() or not raw.isdecimal():
        _issue(issues, "table_merge_span_invalid", object_name)
        return None
    if len(raw) > 9:
        _issue(issues, "table_merge_span_limit", object_name)
        return None
    span = int(raw)
    if span < 1 or span > _MAX_TABLE_SPAN:
        _issue(issues, "table_merge_span_invalid", object_name)
        return None
    return span


def _merge_flags(
    cell: ET.Element,
    issues: list[dict],
    object_name: Optional[str],
) -> tuple[Optional[bool], Optional[bool]]:
    result = []
    for name in ("hMerge", "vMerge"):
        raw = cell.get(name)
        if raw is None:
            result.append(False)
        elif raw.lower() in ("1", "true", "on"):
            result.append(True)
        elif raw.lower() in ("0", "false", "off"):
            result.append(False)
        else:
            _issue(issues, "table_merge_marker_invalid", object_name)
            result.append(None)
    return result[0], result[1]


def _extract_table(
    table: ET.Element,
    blocks: list[dict],
    issues: list[dict],
    frame_name: Optional[str],
) -> None:
    rows: list[list[str]] = []
    cells_by_row: list[list[ET.Element]] = []
    markers_by_row: list[list[tuple[Optional[bool], Optional[bool]]]] = []
    cell_count = 0
    truncated = False
    for row in _children(table, _q(A, "tr")):
        if len(rows) >= _MAX_TABLE_ROWS:
            truncated = True
            break
        accepted: list[ET.Element] = []
        markers: list[tuple[Optional[bool], Optional[bool]]] = []
        values: list[str] = []
        for cell in _children(row, _q(A, "tc")):
            if cell_count >= _MAX_TABLE_CELLS:
                truncated = True
                break
            accepted.append(cell)
            markers.append(_merge_flags(cell, issues, frame_name))
            cell_count += 1
            value = _text_body(cell.find("./a:txBody", _NS), issues, frame_name)
            values.append(value or "")
        rows.append(values)
        cells_by_row.append(accepted)
        markers_by_row.append(markers)
        if truncated:
            break
    if truncated:
        _issue(issues, "table_content_truncated", frame_name)
    if not rows or not any(rows):
        _issue(issues, "table_content_empty", frame_name)
        return

    candidates: list[dict] = []
    covered_by: dict[tuple[int, int], int] = {}
    merge_checks = 0
    merge_limit_reached = False
    for row_index, cells in enumerate(cells_by_row):
        for cell_index, cell in enumerate(cells):
            h_merge, v_merge = markers_by_row[row_index][cell_index]
            if h_merge or v_merge:
                continue
            column_span = _positive_span(cell, "gridSpan", issues, frame_name)
            row_span = _positive_span(cell, "rowSpan", issues, frame_name)
            if column_span is None or row_span is None:
                continue
            if row_span == 1 and column_span == 1:
                continue
            if merge_limit_reached:
                continue
            end_row = row_index + row_span
            end_column = cell_index + column_span
            if end_row > len(cells_by_row) or any(
                end_column > len(cells_by_row[target_row])
                for target_row in range(row_index, end_row)
            ):
                _issue(issues, "table_merge_range_invalid", frame_name)
                continue
            area = row_span * column_span
            if merge_checks + area > _MAX_MERGE_VALIDATION_CELLS:
                _issue(issues, "table_merge_validation_limited", frame_name)
                merge_limit_reached = True
                continue
            merge_checks += area
            cells_in_merge = [
                (target_row, target_column)
                for target_row in range(row_index, end_row)
                for target_column in range(cell_index, end_column)
            ]
            valid = True
            for target_row, target_column in cells_in_merge:
                is_origin = target_row == row_index and target_column == cell_index
                expected_h = target_column > cell_index
                expected_v = target_row > row_index
                actual_h, actual_v = markers_by_row[target_row][target_column]
                if is_origin:
                    if actual_h or actual_v:
                        valid = False
                elif (actual_h, actual_v) != (expected_h, expected_v):
                    valid = False
            candidate_index = len(candidates)
            for coordinate in cells_in_merge:
                previous = covered_by.get(coordinate)
                if previous is not None:
                    candidates[previous]["valid"] = False
                    valid = False
            if not valid:
                _issue(issues, "table_merge_ambiguous", frame_name)
                candidates.append({"valid": False, "cells": cells_in_merge})
                continue
            candidates.append(
                {
                    "valid": True,
                    "cells": cells_in_merge,
                    "row": row_index + 1,
                    "column": cell_index + 1,
                    "row_span": row_span,
                    "column_span": column_span,
                }
            )
            for coordinate in cells_in_merge:
                covered_by[coordinate] = candidate_index

    orphan_reported = False
    for row_index, cells in enumerate(cells_by_row):
        for cell_index, cell in enumerate(cells):
            if not any(flag is True for flag in markers_by_row[row_index][cell_index]):
                continue
            owner = covered_by.get((row_index, cell_index))
            if owner is None or not candidates[owner]["valid"]:
                if not orphan_reported:
                    _issue(issues, "table_merge_orphan_continuation", frame_name)
                    orphan_reported = True
    merges = [
        {
            "row": item["row"],
            "column": item["column"],
            "row_span": item["row_span"],
            "column_span": item["column_span"],
        }
        for item in candidates
        if item["valid"]
    ]
    block = {"kind": "table", "rows": rows}
    if merges:
        block["merges"] = merges
    blocks.append(block)


def _iter_graphic_items(
    node: ET.Element,
    issues: list[dict],
    object_name: Optional[str],
) -> Iterable[ET.Element]:
    for child in _effective_children(node, issues, object_name):
        if child.tag in (_q(A, "tbl"), _q(C, "chart")):
            yield child
        elif child.tag in (_q(A, "graphic"), _q(A, "graphicData")):
            yield from _iter_graphic_items(child, issues, object_name)
        elif child.tag in (
            _q(A, "extLst"),
            _q(P, "extLst"),
            _q(P, "nvGraphicFramePr"),
            _q(P, "xfrm"),
        ):
            continue
        else:
            namespace = child.tag.split("}", 1)[0][1:] if "}" in child.tag else ""
            if namespace not in (R, MC):
                _issue(issues, "unsupported_graphic_content", object_name)


def _chart_text(
    element: Optional[ET.Element],
    issues: list[dict],
    object_name: Optional[str],
) -> Optional[str]:
    if element is None:
        return None
    rich = element.find("./c:tx/c:rich", _NS)
    if rich is not None:
        paragraphs = _paragraphs(rich, issues, object_name)
        text = "\n".join(
            _paragraph_text(paragraph, issues, object_name) for paragraph in paragraphs
        )
        if text:
            return text
    reference = element.find("./c:tx/c:strRef", _NS)
    if reference is not None:
        points = reference.findall("./c:strCache/c:pt", _NS)
        if len(points) == 1 and points[0].get("idx") == "0":
            value = points[0].find("./c:v", _NS)
            if value is not None and value.text:
                return value.text
        _issue(issues, "chart_title_cache_unavailable", object_name)
    else:
        value = element.find("./c:tx/c:v", _NS)
        if value is not None:
            return value.text
    return None


def _process_graphic_frame(
    frame: ET.Element,
    part: str,
    resolve: Resolver,
    blocks: list[dict],
    issues: list[dict],
    notes: bool,
) -> None:
    if notes and not _notes_shape_allowed(frame):
        return
    object_name = _object_name(frame)
    items = list(_iter_graphic_items(frame, issues, object_name))
    if not items:
        _issue(issues, "unsupported_graphic_frame", object_name)
        return
    for item in items:
        if item.tag == _q(A, "tbl"):
            _extract_table(item, blocks, issues, object_name)
        elif item.tag == _q(C, "chart"):
            blocks.append(
                _chart_block(item, part, resolve, issues, object_name, _chart_text)
            )


def _process_shape_tree(
    parent: ET.Element,
    part: str,
    resolve: Resolver,
    blocks: list[dict],
    issues: list[dict],
    notes: bool,
) -> None:
    for element in _effective_children(parent, issues, None):
        if _is_hidden(element):
            continue
        if element.tag == _q(P, "sp") or element.tag == _q(P, "cxnSp"):
            _append_shape_text(element, blocks, issues, notes)
        elif element.tag == _q(P, "grpSp"):
            if notes and not _notes_shape_allowed(element):
                continue
            _process_shape_tree(element, part, resolve, blocks, issues, notes)
        elif element.tag == _q(P, "graphicFrame"):
            _process_graphic_frame(element, part, resolve, blocks, issues, notes)
        elif element.tag == _q(P, "pic"):
            if notes and _is_notes_slide_image(element):
                continue
            _issue(issues, "unsupported_picture", _object_name(element))
        elif element.tag in (_q(P, "nvGrpSpPr"), _q(P, "grpSpPr"), _q(P, "extLst")):
            continue
        elif element.tag == _q(P, "oleObj"):
            _issue(issues, "unsupported_ole_object", _object_name(element))
        else:
            _issue(issues, "unsupported_visual_object", _object_name(element))


def xml_content(
    root: ET.Element,
    part: str,
    resolve: Resolver,
    *,
    notes: bool = False,
) -> tuple[list[dict], list[dict]]:
    """Extract slide or notes text and supported graphics from a validated XML root.

    ``resolve`` is called only for chart relationships as
    ``resolve(part, relationship_id, "chart")``. Missing chart parts are
    reported locally. A resolver ``ValueError`` is a fatal parent validation
    result and is deliberately allowed to propagate.
    """
    blocks: list[dict] = []
    issues: list[dict] = []
    shape_tree = root.find("./p:cSld/p:spTree", _NS)
    if shape_tree is None:
        _issue(issues, "shape_tree_missing")
        return blocks, issues
    _process_shape_tree(shape_tree, part, resolve, blocks, issues, notes)
    return blocks, issues
