"""Read-only, bounded checks for selected native XLSX layout properties."""

import re

from stdlib_xlsx import NS, address, xml


_CELL_RE = re.compile(r"[A-Za-z]{1,3}[1-9][0-9]{0,6}\Z")
_RANGE_RE = re.compile(r"([^:]+):([^:]+)\Z")
_SIDES = ("left", "right", "top", "bottom")
_BLACK_RGB = {"ff000000", "000000", "00000000"}
_EXPECTATION_KEYS = {"merges", "wrap_cells", "black_grid", "orientation", "paper_size"}
_MAX_REFERENCES = 64
_MAX_GRID_POSITIONS = 20000
_MAX_SAMPLES = 10


def _cell_ref(value, label):
    if not isinstance(value, str) or not _CELL_RE.fullmatch(value):
        raise ValueError(label + " must contain canonical A1 cell references")
    try:
        address(value)
    except ValueError as exc:
        raise ValueError(label + " contains a cell outside XLSX bounds") from exc
    return value.upper()


def _range_ref(value, label, *, allow_single):
    if not isinstance(value, str):
        raise ValueError(label + " must be an A1 range")
    match = _RANGE_RE.fullmatch(value)
    if match is None:
        raise ValueError(label + " must be an A1 range")
    first = _cell_ref(match.group(1), label)
    last = _cell_ref(match.group(2), label)
    first_row, first_col = address(first)
    last_row, last_col = address(last)
    if first_row > last_row or first_col > last_col:
        raise ValueError(label + " range endpoints must be top-left to bottom-right")
    if not allow_single and first_row == last_row and first_col == last_col:
        raise ValueError(label + " merge range must cover more than one cell")
    return first + ":" + last, (first_row, first_col, last_row, last_col)


def _normalize_expectations(expectations):
    if not isinstance(expectations, dict) or not expectations:
        raise ValueError("expectations must be a nonempty dictionary")
    if any(key not in _EXPECTATION_KEYS for key in expectations):
        raise ValueError("expectations contains an unsupported check")

    normalized = {}
    for key in ("merges", "wrap_cells", "black_grid", "orientation", "paper_size"):
        if key not in expectations:
            continue
        value = expectations[key]
        if key in ("merges", "wrap_cells"):
            if not isinstance(value, list) or not 1 <= len(value) <= _MAX_REFERENCES:
                raise ValueError(key + " must contain 1 to 64 references")
            refs = []
            seen = set()
            for item in value:
                if key == "merges":
                    ref, _ = _range_ref(item, key, allow_single=False)
                else:
                    ref = _cell_ref(item, key)
                if ref in seen:
                    raise ValueError(key + " references must be distinct")
                seen.add(ref)
                refs.append(ref)
            normalized[key] = refs
        elif key == "black_grid":
            ref, rect = _range_ref(value, key, allow_single=True)
            row_count = rect[2] - rect[0] + 1
            col_count = rect[3] - rect[1] + 1
            if row_count * col_count > _MAX_GRID_POSITIONS:
                raise ValueError("black_grid may contain at most 20000 positions")
            normalized[key] = (ref, rect)
        elif key == "orientation":
            if value not in ("portrait", "landscape"):
                raise ValueError("orientation must be portrait or landscape")
            normalized[key] = value
        else:
            if value not in ("A4", "Letter"):
                raise ValueError("paper_size must be A4 or Letter")
            normalized[key] = value
    return normalized


def _actual_range(value):
    try:
        return _range_ref(value, "worksheet merge", allow_single=True)
    except ValueError:
        return None


def _column_name(number):
    result = []
    while number:
        number, remainder = divmod(number - 1, 26)
        result.append(chr(65 + remainder))
    return "".join(reversed(result))


def _cell_name(row, column):
    return _column_name(column) + str(row)


def _style_readers(book, sheet):
    """Return bounded style lookups backed only by this workbook's styles part."""
    style_data = book.parts.get("xl/styles.xml")
    if style_data is None:
        cell_xfs = borders = None
    else:
        styles = xml(style_data)
        cell_xfs = styles.find(NS + "cellXfs")
        borders = styles.find(NS + "borders")
    cells = book.cells.get(sheet, {})
    edge_cache = {}
    wrap_cache = {}

    def xf_for(ref):
        cell = cells.get(ref)
        if cell is None:
            return None
        try:
            index = int(cell.get("style", "0"))
        except (TypeError, ValueError):
            return None
        if cell_xfs is None or not 0 <= index < len(cell_xfs):
            return None
        return cell_xfs[index]

    def wraps(ref):
        xf = xf_for(ref)
        if xf is None:
            return False
        cell = cells.get(ref)
        try:
            style_index = int(cell.get("style", "0"))
        except (TypeError, ValueError):
            return False
        if style_index not in wrap_cache:
            alignment = xf.find(NS + "alignment")
            wrap_cache[style_index] = (
                alignment is not None and alignment.get("wrapText") in ("1", "true")
            )
        return wrap_cache[style_index]

    def edges(ref):
        xf = xf_for(ref)
        if xf is None or borders is None:
            return frozenset()
        try:
            style_index = int(book.cells.get(sheet, {})[ref].get("style", "0"))
            border_index = int(xf.get("borderId", "0"))
        except (TypeError, ValueError):
            return frozenset()
        if style_index in edge_cache:
            return edge_cache[style_index]
        if not 0 <= border_index < len(borders):
            edge_cache[style_index] = frozenset()
            return edge_cache[style_index]
        border = borders[border_index]
        found = set()
        for side in _SIDES:
            edge = border.find(NS + side)
            if edge is None or edge.get("style") != "thin":
                continue
            color = edge.find(NS + "color")
            rgb = color.get("rgb", "").lower() if color is not None else ""
            if rgb in _BLACK_RGB:
                found.add(side)
        edge_cache[style_index] = frozenset(found)
        return edge_cache[style_index]

    return wraps, edges


def _rectangles_intersect(first, second):
    return not (
        first[2] < second[0] or second[2] < first[0]
        or first[3] < second[1] or second[3] < first[1]
    )


def _rect_is_inside(inner, outer):
    return (
        outer[0] <= inner[0] <= inner[2] <= outer[2]
        and outer[1] <= inner[1] <= inner[3] <= outer[3]
    )


def _scan_merges(worksheet, wanted_merges, grid_rect):
    """Scan requested merge data once and retain only bounded grid occupancy."""
    found = set()
    owner = {}
    merge_rect_by_anchor = {}
    partial_count = 0
    sample = []
    overlap = None
    merge_container = worksheet.find(NS + "mergeCells")
    if merge_container is None:
        return {
            "found": found, "owner": owner, "merge_rect_by_anchor": merge_rect_by_anchor,
            "partial_count": partial_count, "sample": sample, "overlap": overlap,
        }

    for node in merge_container:
        if node.tag != NS + "mergeCell":
            continue
        parsed = _actual_range(node.get("ref"))
        if parsed is None:
            continue
        merge_ref, rect = parsed
        if merge_ref in wanted_merges:
            found.add(merge_ref)
        if grid_rect is None or not _rectangles_intersect(rect, grid_rect):
            continue
        if not _rect_is_inside(rect, grid_rect):
            partial_count += 1
            if len(sample) < _MAX_SAMPLES:
                sample.append({"merge": merge_ref, "issue": "partial_merge_intersection"})
            continue
        if overlap is not None:
            continue
        r1, c1, r2, c2 = rect
        conflict = None
        for row in range(r1, r2 + 1):
            for column in range(c1, c2 + 1):
                position = (row, column)
                if position in owner:
                    conflict = position
                    break
            if conflict is not None:
                break
        if conflict is not None:
            overlap = merge_ref
            if len(sample) < _MAX_SAMPLES:
                sample.append({"merge": merge_ref, "issue": "overlapping_merge_ranges"})
            continue
        anchor = (r1, c1)
        merge_rect_by_anchor[anchor] = rect
        for row in range(r1, r2 + 1):
            for column in range(c1, c2 + 1):
                owner[(row, column)] = anchor
    return {
        "found": found, "owner": owner, "merge_rect_by_anchor": merge_rect_by_anchor,
        "partial_count": partial_count, "sample": sample, "overlap": overlap,
    }


def _merged_missing_sides(merge_rect, edge_lookup):
    first_row, first_col, last_row, last_col = merge_rect
    anchor = _cell_name(first_row, first_col)
    anchor_edges = edge_lookup(anchor)
    missing = []
    perimeter = {
        "top": ((first_row, col) for col in range(first_col, last_col + 1)),
        "bottom": ((last_row, col) for col in range(first_col, last_col + 1)),
        "left": ((row, first_col) for row in range(first_row, last_row + 1)),
        "right": ((row, last_col) for row in range(first_row, last_row + 1)),
    }
    for side in _SIDES:
        if side in anchor_edges:
            continue
        if not all(side in edge_lookup(_cell_name(row, col))
                   for row, col in perimeter[side]):
            missing.append(side)
    return missing


def _check_grid(grid_ref, grid_rect, merge_index, edge_lookup):
    first_row, first_col, last_row, last_col = grid_rect
    owner = merge_index["owner"]
    merge_rect_by_anchor = merge_index["merge_rect_by_anchor"]
    sample = merge_index["sample"]
    partial_count = merge_index["partial_count"]
    if merge_index["overlap"] is not None:
        failed_count = partial_count + 1
        return {
            "check": "black_grid", "passed": False, "expected": grid_ref,
            "actual": {
                "range": grid_ref, "checked_units": 0,
                "failed_count": failed_count, "sample": sample[:_MAX_SAMPLES],
            },
        }

    checked_units = 0
    failed_count = partial_count
    for row in range(first_row, last_row + 1):
        for column in range(first_col, last_col + 1):
            anchor = owner.get((row, column))
            if anchor is not None:
                if (row, column) != anchor:
                    continue
                merge_rect = merge_rect_by_anchor[anchor]
                missing_sides = _merged_missing_sides(merge_rect, edge_lookup)
                unit = {"merge": _cell_name(row, column)}
            else:
                ref = _cell_name(row, column)
                present = edge_lookup(ref)
                missing_sides = [side for side in _SIDES if side not in present]
                unit = {"cell": ref}
            checked_units += 1
            if missing_sides:
                failed_count += 1
                if len(sample) < _MAX_SAMPLES:
                    unit["missing_sides"] = missing_sides
                    sample.append(unit)

    return {
        "check": "black_grid", "passed": failed_count == 0, "expected": grid_ref,
        "actual": {
            "range": grid_ref, "checked_units": checked_units,
            "failed_count": failed_count, "sample": sample[:_MAX_SAMPLES],
        },
    }


def check_layout(book, sheet, expectations):
    """Check requested layout properties from an already parsed native workbook.

    The function reads only the known worksheet and optional ``xl/styles.xml``
    part. It never recalculates, mutates, saves, or accesses external resources.
    Invalid expectation shapes raise ``ValueError`` before workbook inspection.
    """
    normalized = _normalize_expectations(expectations)
    if not isinstance(sheet, str) or sheet not in book.sheets:
        raise ValueError("sheet must be an exact existing worksheet name")

    worksheet = xml(book.parts[book.sheets[sheet]])
    merge_container = worksheet.find(NS + "mergeCells")
    grid_value = normalized.get("black_grid")
    grid_rect = grid_value[1] if grid_value is not None else None
    merge_index = {"found": set(), "owner": {}, "merge_rect_by_anchor": {},
                   "partial_count": 0, "sample": [], "overlap": None}
    if "merges" in normalized or grid_rect is not None:
        merge_index = _scan_merges(worksheet, set(normalized.get("merges", ())), grid_rect)

    wraps = edge_lookup = None
    if "wrap_cells" in normalized or grid_rect is not None:
        wraps, edge_lookup = _style_readers(book, sheet)

    checks = []
    if "merges" in normalized:
        expected = normalized["merges"]
        missing = [ref for ref in expected if ref not in merge_index["found"]]
        checks.append({
            "check": "merges", "passed": not missing, "expected": expected,
            "actual": {"matched_count": len(expected) - len(missing), "missing": missing},
        })
    if "wrap_cells" in normalized:
        expected = normalized["wrap_cells"]
        actual = [{"cell": ref, "wrap_text": wraps(ref)} for ref in expected]
        checks.append({
            "check": "wrap_cells", "passed": all(item["wrap_text"] for item in actual),
            "expected": expected, "actual": actual,
        })
    if grid_value is not None:
        checks.append(_check_grid(grid_value[0], grid_rect, merge_index, edge_lookup))
    if "orientation" in normalized:
        page_setup = worksheet.find(NS + "pageSetup")
        actual = page_setup.get("orientation") if page_setup is not None else None
        expected = normalized["orientation"]
        checks.append({
            "check": "orientation", "passed": actual == expected,
            "expected": expected, "actual": actual,
        })
    if "paper_size" in normalized:
        page_setup = worksheet.find(NS + "pageSetup")
        saved_setting = page_setup.get("paperSize") if page_setup is not None else None
        expected = normalized["paper_size"]
        expected_code = {"A4": "9", "Letter": "1"}[expected]
        actual = {"9": "A4", "1": "Letter"}.get(saved_setting, saved_setting)
        checks.append({
            "check": "paper_size", "passed": saved_setting == expected_code,
            "expected": expected, "actual": actual,
        })

    passed = all(item["passed"] for item in checks)
    report = {
        "schema_version": "tl_xlsx_layout_check_v1",
        "status": "ok" if passed else "failed",
        "sheet": sheet,
        "verification": "xlsx_structure",
        "checks": checks,
    }
    if not passed:
        report["error_code"] = "layout_mismatch"
    return report
