"""Read saved chart metadata and caches from a validated chart root."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Callable, Iterable, Optional
import re


A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
C = "http://schemas.openxmlformats.org/drawingml/2006/chart"

_NS = {"a": A, "c": C}
_MAX_CHART_POINTS = 10000
_MAX_CHART_SERIES = 1000
_MAX_CHART_INDEX = 1000000
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")
_SERIES_DATA = {f"{{{C}}}{tag}" for tag in ("strRef", "numRef", "numLit", "strLit")}

Resolver = Callable[[str, str, str], Optional[tuple[str, ET.Element]]]
ChartText = Callable[[Optional[ET.Element], list[dict], Optional[str]], Optional[str]]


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


def _issue(issues: list[dict], code: str, object_name: Optional[str]) -> None:
    item = {"code": code}
    if object_name:
        item["object"] = object_name
    issues.append(item)


def _parse_bounded_int(
    raw: Optional[str],
    limit: int,
    issues: list[dict],
    code_invalid: str,
    code_limit: str,
    object_name: Optional[str],
) -> Optional[int]:
    if raw is None or not raw or not raw.isascii() or not raw.isdecimal():
        _issue(issues, code_invalid, object_name)
        return None
    if len(raw) > 9:
        _issue(issues, code_limit, object_name)
        return None
    value = int(raw)
    if value > limit:
        _issue(issues, code_limit, object_name)
        return None
    return value


def _point_values(
    container: Optional[ET.Element],
    cache_tags: tuple[str, ...],
    literal_tags: tuple[str, ...],
    issues: list[dict],
    object_name: Optional[str],
) -> tuple[list[dict], Optional[str], Optional[int], bool, str]:
    """Read sparse values without expanding indices or evaluating formulas."""
    if container is None:
        return [], None, None, False, "absent"
    data = None
    source = None
    formula_present = False
    status = "empty" if len(container) == 0 else "malformed"
    children = [child for child in container if child.tag in _SERIES_DATA]
    if len(children) > 1:
        return [], None, None, False, "malformed"
    for child in children:
        if child.tag in (_q(C, "strRef"), _q(C, "numRef")):
            expected_cache = "strCache" if child.tag == _q(C, "strRef") else "numCache"
            formula_present = child.find("./c:f", _NS) is not None
            if expected_cache in cache_tags:
                data = child.find("./c:%s" % expected_cache, _NS)
            if data is not None:
                source = "saved_cache"
                status = "ok"
            elif any(
                child.find("./c:%s" % tag, _NS) is not None
                for tag in ("strCache", "numCache")
            ):
                status = "malformed"
            else:
                status = "missing_cache"
            break
        if child.tag in (_q(C, "strLit"), _q(C, "numLit")):
            if _local_name(child) in literal_tags:
                data = child
                source = "saved_literal"
                status = "ok"
            else:
                status = "malformed"
            break
    if data is None:
        missing = "missing_cache" if status == "missing_cache" else None
        return [], missing, None, formula_present, status

    count_node = data.find("./c:ptCount", _NS)
    declared_count = None
    if count_node is not None:
        declared_count = _parse_bounded_int(
            count_node.get("val"),
            _MAX_CHART_INDEX,
            issues,
            "chart_point_count_invalid",
            "chart_point_count_limit",
            object_name,
        )
        if declared_count is None:
            status = "partial"
    points_by_index: dict[int, dict] = {}
    seen_indexes: set[int] = set()
    duplicate_indexes: set[int] = set()
    point_records = 0
    for point in _children(data, _q(C, "pt")):
        if point_records >= _MAX_CHART_POINTS:
            _issue(issues, "chart_points_truncated", object_name)
            status = "partial"
            break
        point_records += 1
        index = _parse_bounded_int(
            point.get("idx"),
            _MAX_CHART_INDEX,
            issues,
            "chart_point_index_invalid",
            "chart_point_index_limit",
            object_name,
        )
        if index is None:
            status = "partial"
            continue
        if declared_count is not None and index >= declared_count:
            _issue(issues, "chart_point_out_of_range", object_name)
            status = "partial"
            continue
        if index in duplicate_indexes:
            continue
        if index in seen_indexes:
            duplicate_indexes.add(index)
            points_by_index.pop(index, None)
            _issue(issues, "chart_point_index_duplicate", object_name)
            status = "partial"
            continue
        seen_indexes.add(index)
        values = point.findall("./c:v", _NS)
        if len(values) != 1:
            _issue(issues, "chart_point_value_missing", object_name)
            status = "partial"
            continue
        raw = values[0].text or ""
        item = {"index": index, "value": raw}
        if data.tag in (_q(C, "numCache"), _q(C, "numLit")) and _NUMBER.fullmatch(raw) is None:
            item["state"] = "non_numeric_saved_text"
            _issue(issues, "chart_value_not_numeric", object_name)
            status = "partial"
        points_by_index[index] = item
    points = [points_by_index[index] for index in sorted(points_by_index)]
    if not points and status == "ok":
        status = "empty"
    return points, source, declared_count, formula_present, status


def _hole_ranges(points: list[dict], declared_count: Optional[int]) -> list[list[int]]:
    indexes = sorted({point["index"] for point in points})
    end = declared_count if declared_count is not None else (indexes[-1] + 1 if indexes else 0)
    ranges: list[list[int]] = []
    cursor = 0
    for index in indexes:
        if index >= end:
            break
        if index > cursor:
            ranges.append([cursor, index - 1])
        cursor = max(cursor, index + 1)
    if cursor < end:
        ranges.append([cursor, end - 1])
    return ranges


def _data_collection(
    container: Optional[ET.Element],
    cache_tags: tuple[str, ...],
    literal_tags: tuple[str, ...],
    issues: list[dict],
    object_name: Optional[str],
) -> tuple[list[dict], Optional[str], list[list[int]], bool, str]:
    points, source, count, formula_present, status = _point_values(
        container, cache_tags, literal_tags, issues, object_name
    )
    if source == "missing_cache":
        _issue(issues, "chart_cache_missing", object_name)
    elif status == "empty":
        _issue(issues, "chart_data_container_empty", object_name)
    elif status in ("malformed", "partial"):
        _issue(issues, "chart_data_container_malformed", object_name)
    return points, source, _hole_ranges(points, count), formula_present, status


def _series_name(
    series: ET.Element,
    issues: list[dict],
    object_name: Optional[str],
) -> tuple[Optional[str], str]:
    tx = series.find("./c:tx", _NS)
    if tx is None:
        return None, "missing"
    if tx.find("./c:strRef", _NS) is not None or tx.find("./c:strLit", _NS) is not None:
        points, source, _, _, status = _point_values(
            tx, ("strCache",), ("strLit",), issues, object_name
        )
        if source == "missing_cache":
            _issue(issues, "chart_series_name_cache_missing", object_name)
            return None, source
        if status in ("empty", "malformed", "partial"):
            _issue(issues, "chart_series_name_cache_partial", object_name)
        first = next((point for point in points if point["index"] == 0), None)
        return (first["value"] if first is not None else None), source or "missing"
    value = tx.find("./c:v", _NS)
    if value is not None:
        return value.text, "saved_literal"
    return None, "missing"


def _multi_level_categories(
    node: ET.Element,
    issues: list[dict],
    object_name: Optional[str],
) -> tuple[list[dict], list[list[int]], str, bool, str]:
    formula_present = node.find("./c:f", _NS) is not None
    cache = node.find("./c:multiLvlStrCache", _NS)
    if cache is None:
        _issue(issues, "chart_cache_missing", object_name)
        return [], [], "missing_cache", formula_present, "missing_cache"
    count_node = cache.find("./c:ptCount", _NS)
    count = None
    status = "ok"
    if count_node is not None:
        count = _parse_bounded_int(
            count_node.get("val"),
            _MAX_CHART_INDEX,
            issues,
            "chart_point_count_invalid",
            "chart_point_count_limit",
            object_name,
        )
        if count is None:
            status = "partial"
    points_by_key: dict[tuple[int, int], dict] = {}
    seen: set[tuple[int, int]] = set()
    duplicates: set[tuple[int, int]] = set()
    point_records = 0
    for level_index, level in enumerate(_children(cache, _q(C, "lvl")), 1):
        for point in _children(level, _q(C, "pt")):
            if point_records >= _MAX_CHART_POINTS:
                _issue(issues, "chart_points_truncated", object_name)
                status = "partial"
                break
            point_records += 1
            index = _parse_bounded_int(
                point.get("idx"),
                _MAX_CHART_INDEX,
                issues,
                "chart_point_index_invalid",
                "chart_point_index_limit",
                object_name,
            )
            value = point.find("./c:v", _NS)
            if index is None:
                status = "partial"
                continue
            if count is not None and index >= count:
                _issue(issues, "chart_point_out_of_range", object_name)
                status = "partial"
                continue
            key = (level_index, index)
            if key in duplicates:
                continue
            if key in seen:
                duplicates.add(key)
                points_by_key.pop(key, None)
                _issue(issues, "chart_point_index_duplicate", object_name)
                status = "partial"
                continue
            seen.add(key)
            if value is None:
                _issue(issues, "chart_point_value_missing", object_name)
                status = "partial"
                continue
            points_by_key[key] = {
                "index": index,
                "value": value.text or "",
                "level": level_index,
            }
        if point_records >= _MAX_CHART_POINTS:
            break
    points = [points_by_key[key] for key in sorted(points_by_key)]
    indexes = {point["index"] for point in points}
    hole_points = [{"index": index} for index in sorted(indexes)]
    if not points and status == "ok":
        status = "empty"
    return points, _hole_ranges(hole_points, count), "saved_cache", formula_present, status


def _extract_series(
    series: ET.Element,
    issues: list[dict],
    object_name: Optional[str],
    chart_type: str,
) -> dict:
    name, name_source = _series_name(series, issues, object_name)
    coordinate_chart = chart_type in ("scatterChart", "bubbleChart")
    category_parent = series.find("./c:xVal" if coordinate_chart else "./c:cat", _NS)
    multi_ref = (
        category_parent.find("./c:multiLvlStrRef", _NS)
        if category_parent is not None
        else None
    )
    if multi_ref is not None:
        categories, category_holes, category_source, category_formula, category_status = (
            _multi_level_categories(multi_ref, issues, object_name)
        )
        if category_status == "empty":
            _issue(issues, "chart_category_container_empty", object_name)
        elif category_status in ("malformed", "partial"):
            _issue(issues, "chart_category_container_malformed", object_name)
    else:
        categories, category_source, category_holes, category_formula, _ = _data_collection(
            category_parent,
            ("strCache", "numCache"),
            ("strLit", "numLit"),
            issues,
            object_name,
        )
    value_parent = series.find("./c:yVal" if coordinate_chart else "./c:val", _NS)
    values, value_source, value_holes, value_formula, value_status = _data_collection(
        value_parent,
        ("numCache",),
        ("numLit",),
        issues,
        object_name,
    )
    if value_status == "absent":
        _issue(issues, "chart_value_container_absent", object_name)
    elif value_status == "empty":
        _issue(issues, "chart_value_container_empty", object_name)
    elif value_status in ("malformed", "partial"):
        _issue(issues, "chart_value_container_malformed", object_name)
    item = {}
    if name:
        item["name"] = name
    if name_source != "missing":
        item["name_source"] = name_source
    if categories:
        item["categories"] = categories
    if category_source:
        item["category_source"] = category_source
    if category_holes:
        item["category_holes"] = category_holes
    if category_formula:
        item["category_formula_present"] = True
    if values:
        item["values"] = values
    if value_source:
        item["value_source"] = value_source
    if value_holes:
        item["value_holes"] = value_holes
    if value_formula:
        item["value_formula_present"] = True
    if coordinate_chart:
        if category_parent is not None:
            item["category_role"] = "x_coordinate"
        else:
            _issue(issues, "chart_x_values_unavailable", object_name)
        if value_parent is not None:
            item["value_role"] = "y_coordinate"
    if chart_type == "bubbleChart":
        sizes, source, holes, formula, status = _data_collection(
            series.find("./c:bubbleSize", _NS), ("numCache",), ("numLit",), issues, object_name
        )
        if sizes:
            item["bubble_sizes"] = sizes
        if source:
            item["bubble_size_source"] = source
        if holes:
            item["bubble_size_holes"] = holes
        if formula:
            item["bubble_size_formula_present"] = True
        if status == "absent":
            _issue(issues, "chart_bubble_sizes_unavailable", object_name)
    return item


_CHART_TYPES = frozenset(
    _q(C, name)
    for name in (
        "area3DChart",
        "areaChart",
        "bar3DChart",
        "barChart",
        "bubbleChart",
        "doughnutChart",
        "line3DChart",
        "lineChart",
        "ofPieChart",
        "pie3DChart",
        "pieChart",
        "radarChart",
        "scatterChart",
        "stockChart",
        "surface3DChart",
        "surfaceChart",
    )
)
_PLOT_AREA_PROPERTIES = frozenset(
    _q(C, name)
    for name in (
        "catAx",
        "dateAx",
        "dTable",
        "extLst",
        "layout",
        "serAx",
        "spPr",
        "valAx",
    )
)


def _chart_series(
    plot_area: ET.Element,
    issues: list[dict],
    object_name: Optional[str],
) -> list[dict]:
    result: list[dict] = []
    recognized_types = 0
    series_count = 0
    for chart_type in plot_area:
        if chart_type.tag in _CHART_TYPES:
            recognized_types += 1
            type_series = _children(chart_type, _q(C, "ser"))
            found = False
            for series in type_series:
                found = True
                if series_count >= _MAX_CHART_SERIES:
                    _issue(issues, "chart_series_truncated", object_name)
                    break
                extracted = _extract_series(series, issues, object_name, _local_name(chart_type))
                if extracted:
                    result.append(extracted)
                series_count += 1
            if not found:
                _issue(issues, "chart_type_series_missing", object_name)
        elif chart_type.tag in _PLOT_AREA_PROPERTIES:
            continue
        elif chart_type.tag.startswith("{%s}" % C):
            _issue(issues, "chart_type_unsupported", object_name)
        else:
            _issue(issues, "chart_plot_content_unsupported", object_name)
    if recognized_types == 0:
        _issue(issues, "chart_type_missing", object_name)
    if not result:
        _issue(issues, "chart_series_missing", object_name)
    return result


def _chart_axes(
    plot_area: ET.Element,
    issues: list[dict],
    object_name: Optional[str],
    chart_text: ChartText,
) -> list[dict]:
    axes: list[dict] = []
    for axis in plot_area:
        if axis.tag not in (
            _q(C, "catAx"),
            _q(C, "dateAx"),
            _q(C, "valAx"),
            _q(C, "serAx"),
        ):
            continue
        item = {"kind": _local_name(axis)}
        title = chart_text(axis.find("./c:title", _NS), issues, object_name)
        if title:
            item["title"] = title
        number_format = axis.find("./c:numFmt", _NS)
        if number_format is not None and number_format.get("formatCode") is not None:
            item["number_format"] = number_format.get("formatCode")
        display_units = axis.find("./c:dispUnits", _NS)
        if display_units is not None:
            units = [child.get("val") for child in display_units if child.tag in (_q(C, "builtInUnit"), _q(C, "custUnit"))]
            if len(units) == 1 and units[0]:
                item["display_unit"] = units[0]
            else:
                _issue(issues, "chart_display_unit_unavailable", object_name)
        major_unit = axis.find("./c:majorUnit", _NS)
        if major_unit is not None:
            raw_unit = major_unit.get("val")
            if raw_unit is None:
                value = major_unit.find("./c:v", _NS)
                raw_unit = value.text if value is not None else None
            if raw_unit is not None:
                item["major_unit"] = raw_unit
        axes.append(item)
    return axes


def chart_block(
    relationship: ET.Element,
    part: str,
    resolve: Resolver,
    issues: list[dict],
    frame_name: Optional[str],
    chart_text: ChartText,
) -> dict:
    """Build a chart block; resolver errors propagate except its None result."""
    rid = relationship.get(_q(R, "id"))
    if not rid:
        _issue(issues, "chart_relationship_missing", frame_name)
        return {"kind": "chart", "source": "unavailable"}
    resolved = resolve(part, rid, "chart")
    if resolved is None:
        _issue(issues, "chart_unavailable", frame_name or "chart")
        return {"kind": "chart", "source": "unavailable"}
    _, chart_root = resolved
    chart_name = frame_name or "chart"
    chart = chart_root.find("./c:chart", _NS)
    title = chart_text(
        chart.find("./c:title", _NS) if chart is not None else None,
        issues,
        chart_name,
    )
    plot_area = chart.find("./c:plotArea", _NS) if chart is not None else None
    series = []
    axes = []
    if plot_area is None:
        _issue(issues, "chart_plot_area_missing", chart_name)
    else:
        series = _chart_series(plot_area, issues, chart_name)
        axes = _chart_axes(plot_area, issues, chart_name, chart_text)
    sources = {item.get(key) for item in series for key in ("category_source", "value_source", "bubble_size_source")}
    saved = sources & {"saved_cache", "saved_literal"}
    if len(saved) == 2:
        source = "saved_cache_and_literal"
    else:
        source = next(iter(saved), "missing_cache")
    block = {"kind": "chart", "source": source}
    if title:
        block["title"] = title
    if series:
        block["series"] = series
    if axes:
        block["axes"] = axes
    return block
