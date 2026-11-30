"""Default-bounded whole-slide or within-slide inspection, compact view, and search."""
from __future__ import annotations

import hashlib
import hmac
import json
import re

DEFAULT_MAX_OUTPUT_BYTES = 32768
MIN_MAX_OUTPUT_BYTES = 512
MAX_MAX_OUTPUT_BYTES = 67108864
SUMMARY_HEADING_PREVIEW_CHARS = 80
MATCH_PREVIEW_CHARS = 100
MAX_SEARCH_CHARS = 500
VALID_VIEWS = ("standard", "compact")


def _heading_preview(paragraphs: list[str], title: str | None = None) -> tuple[str | None, bool]:
    """Return normalized slide title placeholder or first non-empty text, capped for summary."""
    candidate = None
    if isinstance(title, str) and title.strip():
        candidate = title.strip()
    else:
        for item in paragraphs:
            if isinstance(item, str) and item.strip():
                candidate = item.strip()
                break
    if candidate is None:
        return None, False
    collapsed = re.sub(r"\s+", " ", candidate)
    if len(collapsed) > SUMMARY_HEADING_PREVIEW_CHARS:
        return collapsed[:SUMMARY_HEADING_PREVIEW_CHARS], True
    return collapsed, False


def _match_preview(text: str, needle: str) -> tuple[str, bool]:
    """Return a whitespace-collapsed snippet centered on the first match."""
    collapsed = re.sub(r"\s+", " ", text.strip())
    if len(collapsed) <= MATCH_PREVIEW_CHARS:
        return collapsed, False
    pos = collapsed.casefold().find(needle)
    if pos < 0:
        return collapsed[:MATCH_PREVIEW_CHARS], True
    half = max((MATCH_PREVIEW_CHARS - len(needle)) // 2, 0)
    start = max(0, min(pos - half, len(collapsed) - MATCH_PREVIEW_CHARS))
    return collapsed[start:start + MATCH_PREVIEW_CHARS], True


def _iter_dataset_texts(dataset: dict) -> list[str]:
    texts = []
    if dataset.get("source") == "stored_rich_text" and isinstance(dataset.get("text"), str):
        texts.append(dataset["text"])
    if dataset.get("source") == "stored_literal" and isinstance(dataset.get("value"), str):
        texts.append(dataset["value"])
    for point in dataset.get("points", ()):
        if isinstance(point, dict) and isinstance(point.get("value"), str):
            texts.append(point["value"])
    for level in dataset.get("levels", ()):
        for point in level:
            if isinstance(point, dict) and isinstance(point.get("value"), str):
                texts.append(point["value"])
    return texts


def _search_slide(slide: dict, needle: str, *, include_notes: bool, hint: dict | None = None) -> tuple[str, str] | None:
    """Find first case-insensitive match across body text, tables, charts, images, links, smartart and allowed notes."""
    body_texts = hint["non_table_text"] if (slide.get("tables") and isinstance(hint, dict)) else slide.get("text", ())
    for item in body_texts:
        if isinstance(item, str) and needle in item.casefold():
            return "text", item
    for table in slide.get("tables", ()):
        for row in table.get("rows", ()):
            for cell in row.get("cells", ()):
                text = cell.get("text")
                if isinstance(text, str) and needle in text.casefold():
                    return "table", text
    for chart in slide.get("charts", ()):
        candidates = []
        if isinstance(chart.get("title"), dict):
            candidates.extend(_iter_dataset_texts(chart["title"]))
        for series in chart.get("series", ()):
            for role in ("name", "categories", "values", "x_values", "y_values", "bubble_sizes"):
                if isinstance(series.get(role), dict):
                    candidates.extend(_iter_dataset_texts(series[role]))
        for candidate in candidates:
            if needle in candidate.casefold():
                return "chart", candidate
    for item in slide.get("smartart", ()):
        for line in item.get("texts", ()):
            if isinstance(line, str) and needle in line.casefold():
                return "smartart", line
    for item in slide.get("image_descriptions", ()):
        for field in ("title", "description"):
            val = item.get(field)
            if isinstance(val, str) and needle in val.casefold():
                return "image", val
    for item in slide.get("links", ()):
        for field in ("tooltip", "url"):
            val = item.get(field)
            if isinstance(val, str) and needle in val.casefold():
                return "link", val
    if include_notes:
        for item in slide.get("notes", ()):
            if isinstance(item, str) and needle in item.casefold():
                return "notes", item
        for table in slide.get("notes_tables", ()):
            for row in table.get("rows", ()):
                for cell in row.get("cells", ()):
                    text = cell.get("text")
                    if isinstance(text, str) and needle in text.casefold():
                        return "notes", text
        for chart in slide.get("notes_charts", ()):
            candidates = []
            if isinstance(chart.get("title"), dict):
                candidates.extend(_iter_dataset_texts(chart["title"]))
            for series in chart.get("series", ()):
                for role in ("name", "categories", "values", "x_values", "y_values", "bubble_sizes"):
                    if isinstance(series.get(role), dict):
                        candidates.extend(_iter_dataset_texts(series[role]))
            for candidate in candidates:
                if needle in candidate.casefold():
                    return "notes", candidate
    return None


def _compact_table(table: dict) -> dict:
    """Represent a table as compact 2D cell text plus explicit non-trivial merge metadata."""
    rows = []
    merges = []
    for row in table.get("rows", ()):
        row_num = row.get("row")
        row_cells = []
        for cell in row.get("cells", ()):
            row_cells.append(cell.get("text", ""))
            span_r = cell.get("row_span", 1)
            span_c = cell.get("column_span", 1)
            hm = bool(cell.get("h_merge", False))
            vm = bool(cell.get("v_merge", False))
            if span_r != 1 or span_c != 1 or hm or vm:
                merge = {"row": row_num, "column": cell.get("column")}
                if span_r != 1:
                    merge["row_span"] = span_r
                if span_c != 1:
                    merge["column_span"] = span_c
                if hm:
                    merge["h_merge"] = True
                if vm:
                    merge["v_merge"] = True
                merges.append(merge)
        rows.append(row_cells)
    compact = {"order": table["order"], "rows": rows}
    if merges:
        compact["merges"] = merges
    return compact


def _compact_points(points: list[dict]) -> tuple[list, bool]:
    """Return dense flat list when contiguous from 0 with non-None values; else sparse entries."""
    dense = (
        isinstance(points, list)
        and all(
            isinstance(point, dict) and point.get("index") == idx and point.get("value") is not None
            for idx, point in enumerate(points)
        )
    )
    if dense:
        return [point["value"] for point in points], True
    return [{"index": point.get("index"), "value": point.get("value")} for point in points], False


def _compact_dataset(dataset: dict) -> dict:
    """Compact one chart dataset while keeping provenance, status and raw numeric strings."""
    if dataset.get("source") == "stored_literal" and "value" in dataset:
        return {"source": "stored_literal", "value": dataset["value"]}
    if dataset.get("status") != "available" or dataset.get("source") == "missing_or_unsupported":
        return {k: dataset[k] for k in ("source", "status", "value_type", "formula") if k in dataset}
    result = {"source": dataset["source"]}
    if "levels" in dataset:
        result["levels"] = [_compact_points(level)[0] for level in dataset["levels"]]
    else:
        values, _ = _compact_points(dataset.get("points", []))
        result["values"] = values
    if "number_format" in dataset:
        result["number_format"] = dataset["number_format"]
    return result


def _compact_text_block(block: dict) -> str | dict:
    if block.get("source") == "stored_rich_text" and "text" in block:
        return block["text"]
    if block.get("source") == "stored_literal" and "value" in block:
        return block["value"]
    points = block.get("points")
    if (
        block.get("status") == "available"
        and isinstance(points, list)
        and len(points) == 1
        and points[0].get("index") == 0
        and points[0].get("value") is not None
        and "number_format" not in block
    ):
        return points[0]["value"]
    return _compact_dataset(block)


def _compact_chart(chart: dict) -> dict:
    """Compact a classic DrawingML chart and hoist shared dense series categories."""
    compact = {"order": chart["order"], "source": chart["source"], "data_policy": chart["data_policy"]}
    if "chart_types" in chart:
        compact["chart_types"] = chart["chart_types"]
    if "title" in chart:
        compact["title"] = _compact_text_block(chart["title"])
    series_list = []
    multi_type = len(chart.get("chart_types", ())) != 1
    for series in chart.get("series", ()):
        entry = {"order": series["order"]}
        if multi_type and "chart_type" in series:
            entry["chart_type"] = series["chart_type"]
        if "name" in series:
            entry["name"] = _compact_text_block(series["name"])
        for role in ("categories", "values", "x_values", "y_values", "bubble_sizes"):
            if role in series:
                entry[role] = _compact_dataset(series[role])
        series_list.append(entry)
    # Hoist shared dense categories once when all series share identical dense category values.
    if series_list and all(
        isinstance(s.get("categories"), dict)
        and isinstance(s["categories"].get("values"), list)
        and all(isinstance(v, str) for v in s["categories"]["values"])
        and "number_format" not in s["categories"]
        for s in series_list
    ):
        first_cats = series_list[0]["categories"]
        if all(s["categories"] == first_cats for s in series_list[1:]):
            compact["categories"] = first_cats["values"]
            compact["categories_source"] = first_cats["source"]
            for s in series_list:
                s.pop("categories", None)
    compact["series"] = series_list
    if "axes" in chart:
        axes = []
        for axis in chart["axes"]:
            ax = {"type": axis["type"]}
            if "title" in axis:
                ax["title"] = _compact_text_block(axis["title"])
            for field in ("number_format", "display_units"):
                if field in axis:
                    ax[field] = axis[field]
            axes.append(ax)
        compact["axes"] = axes
    return compact


def _compact_slide(slide: dict, hint: dict | None) -> dict:
    """Build compact content view: deduplicate table text and drop empty boilerplate."""
    compact = {"number": slide["number"]}
    if slide.get("hidden"):
        compact["hidden"] = True
    if isinstance(hint, dict) and isinstance(hint.get("title"), str) and hint["title"]:
        compact["title"] = hint["title"]
    text = hint["non_table_text"] if (slide.get("tables") and isinstance(hint, dict)) else slide.get("text", [])
    if text:
        compact["text"] = text
    if slide.get("notes"):
        compact["notes"] = slide["notes"]
    non_zero = {k: v for k, v in slide.get("objects", {}).items() if v}
    if non_zero:
        compact["objects"] = non_zero
    if slide.get("tables"):
        compact["tables"] = [_compact_table(table) for table in slide["tables"]]
    if slide.get("charts"):
        compact["charts"] = [_compact_chart(chart) for chart in slide["charts"]]
    if slide.get("smartart"):
        compact["smartart"] = [{"texts": item["texts"]} for item in slide["smartart"]]
    if slide.get("image_descriptions"):
        compact["image_descriptions"] = slide["image_descriptions"]
    if slide.get("links"):
        compact["links"] = slide["links"]
    if slide.get("notes_tables"):
        compact["notes_tables"] = [_compact_table(table) for table in slide["notes_tables"]]
    if slide.get("notes_charts"):
        compact["notes_charts"] = [_compact_chart(chart) for chart in slide["notes_charts"]]
    for assessment in ("text_assessment", "content_assessment"):
        if assessment in slide:
            compact[assessment] = slide[assessment]
    return compact


def encoded(value: dict) -> str:
    """The CLI wire encoding, including its final newline."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n"


def select_pages(spec: str | None, count: int) -> list[int]:
    if spec is None:
        return list(range(1, count + 1))
    if len(spec) > 10000 or not re.fullmatch(r"[1-9][0-9]*(?:-[1-9][0-9]*)?(?:,[1-9][0-9]*(?:-[1-9][0-9]*)?)*", spec):
        raise ValueError("Invalid slide selection; use ascending, nonoverlapping 1-based ranges such as 1-3,5")
    selected = []
    for item in spec.split(","):
        bounds = item.split("-")
        first, last = int(bounds[0]), int(bounds[-1])
        if first > last or last > count or (selected and first <= selected[-1]):
            raise ValueError("Slide ranges must be ascending, nonoverlapping and inside the deck")
        selected.extend(range(first, last + 1))
    return selected


def bounded_result(value: dict, source: bytes, *, summary: bool = False, slides: str | None = None,
                   notes: str = "include", allow_png_zero_padding: bool = False,
                   allow_office_compat: bool = False, max_output_bytes: int | None = None,
                   cursor: str | None = None, within_slide: bool = False, view: str = "standard",
                   search: str | None = None, slide_hints: list[dict] | None = None,
                   auto_fragment: bool = False) -> dict:
    # Validation has already inspected EVERY package part. Selection never alters that boundary.
    from .runtime import RESULT_SCHEMA, TaskError
    if view not in VALID_VIEWS:
        raise TaskError(f"Unsupported inspect view {view!r}; choose 'standard' or 'compact'", "invalid_arguments")
    needle_display = None
    needle_lower = None
    if search is not None:
        needle_display = search.strip()
        if not needle_display or len(search) > MAX_SEARCH_CHARS:
            raise TaskError(f"search must be 1..{MAX_SEARCH_CHARS} non-whitespace characters", "invalid_arguments")
        needle_lower = needle_display.casefold()
    selected = select_pages(slides, value["slide_count"])
    if max_output_bytes is not None and not MIN_MAX_OUTPUT_BYTES <= max_output_bytes <= MAX_MAX_OUTPUT_BYTES:
        raise TaskError(
            f"max-output-bytes must be between {MIN_MAX_OUTPUT_BYTES} and {MAX_MAX_OUTPUT_BYTES}; rejected budgets do not bound error JSON",
            "invalid_budget",
        )
    if cursor and max_output_bytes is None:
        raise TaskError("cursor requires max-output-bytes and the original selection parameters", "invalid_cursor")
    if within_slide and max_output_bytes is None:
        raise TaskError("within-slide requires max-output-bytes", "invalid_budget")
    chosen = []
    matched_numbers = []
    for number in selected:
        slide = dict(value["slides"][number - 1])
        hint = slide_hints[number - 1] if (slide_hints is not None and number - 1 < len(slide_hints)) else None
        match_info = None
        if needle_lower is not None:
            match_info = _search_slide(slide, needle_lower, include_notes=(notes != "omit"), hint=hint)
            if match_info is None:
                continue
            matched_numbers.append(number)
        if summary:
            title_hint = hint.get("title") if isinstance(hint, dict) else None
            preview, truncated = _heading_preview(slide.get("text", []), title_hint)
            summary_slide = {"number": number}
            if slide.get("hidden"):
                summary_slide["hidden"] = True
            if preview is not None:
                summary_slide["heading_preview"] = preview
                if truncated:
                    summary_slide["heading_preview_truncated"] = True
            summary_slide["objects"] = slide["objects"]
            summary_slide["text_paragraphs"] = len(slide["text"])
            summary_slide["notes_paragraphs"] = len(slide["notes"])
            if slide.get("smartart"):
                summary_slide["smartart_count"] = len(slide["smartart"])
            if match_info is not None:
                m_source, m_text = match_info
                m_preview, m_trunc = _match_preview(m_text, needle_lower)
                summary_slide["match_source"] = m_source
                summary_slide["match_preview"] = m_preview
                if m_trunc:
                    summary_slide["match_preview_truncated"] = True
            for name in ("text_assessment", "content_assessment"):
                if name in slide:
                    summary_slide[name] = slide[name]
            slide = summary_slide
        else:
            if notes == "omit":
                for name in ("notes", "notes_tables", "notes_charts"):
                    slide.pop(name, None)
            if view == "compact":
                slide = _compact_slide(slide, hint)
        chosen.append(slide)
    binding = encoded({"version": 1, "slides": selected, "summary": summary, "notes": notes,
                       "view": view, "search": search, "budget": max_output_bytes,
                       "input": value["input"], "padding": allow_png_zero_padding,
                       "office_compat": allow_office_compat}).encode("utf-8")
    # No stored secret or installation writes. This detects modified cursors, not hostile
    # forgery by someone who already possesses the source; it is not an authorization token.
    key = hashlib.sha256(b"psl.pptx.cursor.v1\0" + source).digest()

    def token(position: int) -> str:
        signature = hmac.new(key, binding + str(position).encode("ascii"), hashlib.sha256).hexdigest()
        return str(position) + "." + signature

    coverage = {"validation": "all_package_parts", "content": "summary" if summary else "selected_slides",
                "selected_slides": selected, "notes": "counts_only" if summary else notes,
                "not_returned_is_missing": False}
    if view == "compact" and not summary:
        coverage["view"] = "compact"
    if needle_display is not None:
        coverage["search"] = needle_display
        coverage["matched_slides"] = matched_numbers

    fragment_base = {name: item for name, item in value.items() if name != "slides"}
    fragment_base["coverage"] = {**coverage, "representation": "json_text_fragments"}
    if within_slide:
        from .inspection_fragments import fragment_result
        return fragment_result(fragment_base, chosen, source, binding, max_output_bytes, cursor)
    start = 0
    if auto_fragment and cursor is not None and cursor.startswith("auto-v1."):
        from .inspection_fragments import auto_cursor_position, fragment_result
        fragment_index, fragment_offset = auto_cursor_position(cursor, chosen, source, binding)
        if fragment_offset > 0:
            return fragment_result(fragment_base, chosen, source, binding, max_output_bytes, cursor,
                                   automatic=True)
        start = fragment_index
        cursor = None
    elif cursor is not None:
        if not re.fullmatch(r"[0-9]{1,8}\.[0-9a-f]{64}", cursor):
            raise TaskError("Malformed inspection cursor", "invalid_cursor")
        start = int(cursor.split(".")[0])
        if not 0 < start < len(chosen) or not hmac.compare_digest(cursor, token(start)):
            raise TaskError("Cursor does not match this source, parameters or position; restart inspection", "invalid_cursor")
    base = {key: item for key, item in value.items() if key != "slides"}
    base["coverage"] = coverage

    def page(end: int) -> dict:
        return {**base, "slides": chosen[start:end], "pagination": {
            "start": start, "end": end, "total": len(chosen), "complete": end == len(chosen),
            "next_cursor": token(end) if end < len(chosen) else None}}

    def size(result: dict) -> int:
        return len(encoded({"schema": RESULT_SCHEMA, "ok": True, "command": "inspect", **result}).encode("utf-8"))

    if max_output_bytes is None:
        return page(len(chosen))
    if not chosen:
        empty = page(0)
        if size(empty) > max_output_bytes:
            required = size(empty)
            raise TaskError(
                f"Metadata and coverage need {required} bytes; restart using --max-output-bytes {required} (or --full). No content was truncated.",
                "output_budget_too_small",
            )
        return empty
    # Binary search avoids repeatedly serializing every prefix of a large deck.
    low, high, best = start + 1, len(chosen), None
    while low <= high:
        middle = (low + high) // 2
        candidate = page(middle)
        if size(candidate) <= max_output_bytes:
            best = candidate
            low = middle + 1
        else:
            high = middle - 1
    # The terminal cursor is shorter than intermediate cursors, so check it separately.
    final = page(len(chosen))
    if size(final) <= max_output_bytes:
        return final
    if best is None:
        required = size(page(start + 1))
        if auto_fragment:
            from .inspection_fragments import fragment_result
            return fragment_result(fragment_base, chosen, source, binding, max_output_bytes, None,
                                   automatic=True, start_index=start)
        raise TaskError(
            f"Next whole slide and metadata need {required} bytes; restart without cursor using --max-output-bytes {required} "
            "(or --full), or use --within-slide / --notes omit / --summary / --slides. No content was truncated.",
            "output_budget_too_small",
        )
    return best
