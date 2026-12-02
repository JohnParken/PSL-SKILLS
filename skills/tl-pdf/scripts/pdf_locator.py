"""Bounded helpers for finding PDF pages before projecting full page content."""

from __future__ import annotations

from dataclasses import dataclass
import itertools
import json
import math
import re
import unicodedata
from typing import Any

from pdf_projection import MAX_PAGE_CHARACTERS, MAX_PAGE_DIMENSION, MAX_PAGE_IMAGES
from pdf_paging import MAX_PAGES
from pdf_visibility import ContentPage


MAX_BOOKMARK_BYTES = 48 * 1024 * 1024
MAX_BOOKMARKS = 256
MAX_BOOKMARK_DEPTH = 24
MAX_BOOKMARK_TITLE_BYTES = 512
MAX_BOOKMARK_TITLE_CHARACTERS = 256
MAX_SEARCH_LINES = 4_096
MAX_SEARCH_TERMS = 4
MAX_SEARCH_TERM_BYTES = 64
MAX_SEARCH_TERMS_BYTES = 256
MAX_MATCHES_PER_TERM = 4
MAX_SEARCH_MATCH_BLOCKS = 40
MAX_MATCH_TEXT_BYTES = 1_200
MAX_MATCH_BLOCK_BYTES = 1_800
MAX_TOC_HEADINGS = 128

_CJK_RANGES = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0x20000, 0x323AF),
)
_SECTION_PREFIX = re.compile(r"^第[一二三四五六七八九十百千万亿〇零0-9]{1,8}\s*[章节篇部卷]")
_OTHER_HEADING_PREFIX = re.compile(
    r"^(?:附录|附表|审计报告|财务报表|合并资产负债表|合并利润表|合并现金流量表|"
    r"董事会报告|监事会报告|独立董事|公司债券|释义|重要提示|目录)"
)
_INLINE_PAGE_LABEL = re.compile(
    r"^(.+?)(?:\s*[.．·•⋯…_—-]{2,}\s*|\s{2,})([0-9０-９]{1,4})$"
)
_ASCII_DIGITS = re.compile(r"^[0-9]{1,4}$")


@dataclass(frozen=True)
class _Hit:
    start: int
    end: int
    term_index: int


def read_bookmarks(data: bytes, page_count: int) -> tuple[list[dict], list[str]]:
    """Read a bounded PDFium outline without following external actions."""
    if not isinstance(data, bytes) or len(data) > MAX_BOOKMARK_BYTES:
        return [], ["bookmark_limit"]
    if type(page_count) is not int or not 1 <= page_count <= MAX_PAGES:
        return [], ["bookmark_unreadable"]

    try:
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(data)
    except MemoryError:
        raise
    except Exception:
        return [], ["bookmark_unreadable"]

    blocks: list[dict] = []
    issues: set[str] = set()
    try:
        bookmarks = itertools.islice(
            document.get_toc(max_depth=MAX_BOOKMARK_DEPTH), MAX_BOOKMARKS + 1
        )
        for index, bookmark in enumerate(bookmarks):
            if index >= MAX_BOOKMARKS:
                issues.add("bookmark_limit")
                break
            try:
                title = _clean_text(bookmark.get_title(), MAX_BOOKMARK_TITLE_CHARACTERS)
                if not title:
                    issues.add("bookmark_unreadable")
                    continue
                if len(title.encode("utf-8")) > MAX_BOOKMARK_TITLE_BYTES:
                    title = _truncate_utf8(title, MAX_BOOKMARK_TITLE_BYTES)
                    issues.add("bookmark_limit")
                level = bookmark.level
                if type(level) is not int or not 0 <= level < MAX_BOOKMARK_DEPTH:
                    issues.add("bookmark_unreadable")
                    continue

                heading = {"title": title, "source": "bookmark", "level": level}
                # PDFium returns a PdfDest only for an internal PDF destination.
                # Reading the destination never opens URI or other PDF actions.
                destination = bookmark.get_dest()
                if destination is not None:
                    target_index = destination.get_index()
                    if type(target_index) is int and 0 <= target_index < page_count:
                        heading["target_page"] = target_index + 1
                    else:
                        issues.add("bookmark_unreadable")
                blocks.append({"heading": heading})
                if level == MAX_BOOKMARK_DEPTH - 1 and bookmark.get_count() > 0:
                    issues.add("bookmark_limit")
            except MemoryError:
                raise
            except Exception:
                issues.add("bookmark_unreadable")
    except MemoryError:
        raise
    except Exception:
        issues.add("bookmark_unreadable")
    finally:
        try:
            document.close()
        except MemoryError:
            raise
        except Exception:
            issues.add("bookmark_unreadable")

    return blocks, sorted(issues)


def read_search_page(page: Any, terms: tuple[str, ...]) -> tuple[list[dict], list[str]]:
    """Search visible, cropped page text without running table projection."""
    prepared, term_issue = _prepare_terms(terms)
    if term_issue:
        return [], [term_issue]
    if not prepared:
        return [], []

    lines, issues, visible_bbox = _visible_lines(page)
    if not lines:
        return [], issues
    if visible_bbox is None:
        return [], sorted(set(issues) | {"page_limit"})

    normalized_lines = [_normalize_with_map(line["text"]) for line in lines]
    direct_hits: dict[int, list[tuple[int, _Hit]]] = {i: [] for i in range(len(prepared))}
    for term_index, (_, pattern) in enumerate(prepared):
        found = 0
        limited = False
        for line_index, (normalized, starts, ends) in enumerate(normalized_lines):
            for match in pattern.finditer(normalized):
                if found == MAX_MATCHES_PER_TERM:
                    issues.append("search_match_limit")
                    limited = True
                    break
                start, end = _original_span(match.start(), match.end(), starts, ends)
                if start < end:
                    direct_hits[term_index].append((line_index, _Hit(start, end, term_index)))
                    found += 1
            if limited:
                break

    candidates: dict[tuple[int, int], list[_Hit]] = {}
    for hits in direct_hits.values():
        for line_index, hit in hits:
            candidates.setdefault((line_index, line_index), []).append(hit)

    # A wrapped heading can span two adjacent visual lines. Require close
    # geometry and matching left alignment so separate columns do not join.
    missing = {i for i, hits in direct_hits.items() if not hits}
    if missing:
        pair_checks = 0
        page_width = visible_bbox[2] - visible_bbox[0]
        for line_index, first in enumerate(lines):
            for next_index in range(line_index + 1, min(len(lines), line_index + 9)):
                second = lines[next_index]
                if second["top"] is not None and first["top"] is not None:
                    if second["top"] - first["top"] > max(36.0, 2.5 * _line_height(first)):
                        break
                if not _adjacent_lines(first, second, page_width):
                    continue
                pair_checks += len(missing)
                if pair_checks > 100_000:
                    issues.append("search_match_limit")
                    break
                combined = first["text"] + "\n" + second["text"]
                normalized, starts, ends = _normalize_with_map(combined)
                for term_index in tuple(missing):
                    _, pattern = prepared[term_index]
                    match = pattern.search(normalized)
                    if match is None:
                        continue
                    start, end = _original_span(match.start(), match.end(), starts, ends)
                    if start < end:
                        candidates.setdefault((line_index, next_index), []).append(
                            _Hit(start, end, term_index)
                        )
                        missing.remove(term_index)
                if not missing:
                    break
                if pair_checks > 100_000:
                    break
            if not missing or pair_checks > 100_000:
                break
    if missing:
        return [], sorted(set(issues))

    records = _build_records(candidates, lines, prepared)
    if len(records) > MAX_SEARCH_MATCH_BLOCKS:
        issues.append("search_match_limit")
        records = _select_records(records, prepared)
    for record in records:
        if len(json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_MATCH_BLOCK_BYTES:
            issues.append("search_text_unavailable")
            return [], sorted(set(issues))
    return records, sorted(set(issues))


def parse_printed_toc(page: Any) -> tuple[list[dict], list[str]]:
    """Extract clear entry headings and adjacent printed labels from one TOC page."""
    lines, issues, visible_bbox = _visible_lines(page)
    if not lines or visible_bbox is None:
        return [], issues
    marker_indices = [i for i, line in enumerate(lines) if _is_toc_marker(line["text"])]
    if not marker_indices:
        return [], issues
    marker_index = marker_indices[0]
    marker_top = lines[marker_index]["top"]
    page_left, _, page_right, _ = visible_bbox
    page_width = page_right - page_left

    entries: list[dict[str, Any]] = []
    number_lines: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        if index <= marker_index:
            continue
        text = _clean_text(line["text"], 220)
        if not text:
            continue
        number = _numeric_label(text)
        if number is not None:
            number_lines.append((index, number))
            continue

        inline = _split_inline_page_label(text)
        title = inline[0] if inline else text
        if not _valid_toc_title(title):
            continue
        recognized = _looks_like_heading(title)
        paired_layout_candidate = (
            line["x0"] is not None
            and line["x0"] < page_left + 0.78 * page_width
            and line["top"] >= marker_top
        )
        if recognized or inline or paired_layout_candidate:
            entries.append(
                {
                    "line_index": index,
                    "line": line,
                    "title": title,
                    "printed_page": inline[1] if inline else None,
                    "recognized": recognized or inline is not None,
                }
            )

    if not entries:
        return [], issues

    for number_index, label in number_lines:
        number_line = lines[number_index]
        if number_line["x0"] is None or number_line["x0"] < page_left + 0.65 * page_width:
            continue
        best_distance = math.inf
        best_entry = None
        for entry in entries:
            target = entry["line"]
            if entry["printed_page"] is not None:
                continue
            if target["x0"] is None or target["x1"] is None or number_line["x0"] is None:
                continue
            gap = number_line["x0"] - target["x1"]
            if gap < max(16.0, page_width * 0.035):
                continue
            distance = abs(_vertical_center(number_line) - _vertical_center(target))
            height = max(_line_height(number_line), _line_height(target))
            if distance > max(24.0, 1.8 * height):
                continue
            if distance < best_distance:
                best_distance = distance
                best_entry = entry
        if best_entry is not None:
            best_entry["printed_page"] = label

    blocks = []
    seen_titles: set[str] = set()
    for entry in entries:
        if not entry["recognized"] and entry["printed_page"] is None:
            continue
        title = _clean_text(entry["title"], 180)
        normalized_title = unicodedata.normalize("NFKC", title).casefold()
        if normalized_title in seen_titles:
            continue
        seen_titles.add(normalized_title)
        heading = {"title": title, "source": "printed_toc"}
        if entry["printed_page"] is not None:
            heading["printed_page"] = entry["printed_page"]
        blocks.append({"heading": heading})
        if len(blocks) >= MAX_TOC_HEADINGS:
            issues.append("toc_limit")
            break
    return blocks, sorted(set(issues))


def _visible_lines(page: Any) -> tuple[list[dict[str, Any]], list[str], tuple[float, float, float, float] | None]:
    issues: set[str] = set()
    owned_base = False
    visible = None
    try:
        base = page
        if not isinstance(page, ContentPage):
            base = ContentPage(page.pdf, page.page_obj, page.page_number, page.initial_doctop)
            owned_base = True
        page_bbox = _safe_bbox(getattr(base, "bbox", None))
        if page_bbox is None:
            return [], ["page_limit"], None
        crop_bbox = _safe_bbox(getattr(base, "cropbox", None)) or page_bbox
        visible_bbox = _intersection(page_bbox, crop_bbox)
        if visible_bbox is None or not _safe_bbox(visible_bbox):
            return [], ["page_limit"], None
        width = visible_bbox[2] - visible_bbox[0]
        height = visible_bbox[3] - visible_bbox[1]
        if min(width, height) <= 0 or max(width, height) > MAX_PAGE_DIMENSION:
            return [], ["page_limit"], None

        visible = base.crop(visible_bbox, strict=False)
        chars = visible.chars
        if len(chars) > MAX_PAGE_CHARACTERS:
            return [], ["page_limit"], visible_bbox
        images = visible.images
        if len(images) > MAX_PAGE_IMAGES:
            return [], ["page_limit"], visible_bbox
        if images:
            issues.add("images_unread")
        if getattr(base, "hidden_text", False) or getattr(visible, "hidden_text", False):
            issues.add("hidden_text_omitted")

        if not chars:
            if images or "hidden_text_omitted" in issues:
                issues.add("search_text_unavailable")
            return [], sorted(issues), visible_bbox

        raw_lines = visible.extract_text_lines(
            strip=True,
            return_chars=True,
            x_tolerance=2,
            y_tolerance=3,
            keep_blank_chars=False,
            use_text_flow=False,
        )
        if len(raw_lines) > MAX_SEARCH_LINES:
            return [], sorted(issues | {"page_limit"}), visible_bbox
        lines = []
        for raw in raw_lines:
            lines.extend(_split_line_columns(raw))
            if len(lines) > MAX_SEARCH_LINES:
                return [], sorted(issues | {"page_limit"}), visible_bbox
        lines.sort(key=lambda line: (line["top"] if line["top"] is not None else 0, line["x0"] if line["x0"] is not None else 0))
        if not lines and images:
            issues.add("search_text_unavailable")
        return lines, sorted(issues), visible_bbox
    except MemoryError:
        raise
    except Exception:
        return [], sorted(issues | {"search_text_unavailable"}), None
    finally:
        if visible is not None:
            try:
                visible.close()
            except MemoryError:
                raise
            except Exception:
                pass
        if owned_base:
            try:
                base.close()
            except MemoryError:
                raise
            except Exception:
                pass


def _prepare_terms(terms: tuple[str, ...]) -> tuple[list[tuple[str, re.Pattern[str]]], str | None]:
    if not isinstance(terms, tuple) or len(terms) > MAX_SEARCH_TERMS:
        return [], "search_term_limit"
    prepared: list[tuple[str, re.Pattern[str]]] = []
    seen: set[str] = set()
    total_bytes = 0
    try:
        for term in terms:
            if not isinstance(term, str):
                return [], "search_term_limit"
            if len(term) > MAX_SEARCH_TERM_BYTES:
                return [], "search_term_limit"
            title = _clean_text(term, MAX_SEARCH_TERM_BYTES)
            if not title or len(title.encode("utf-8")) > MAX_SEARCH_TERM_BYTES:
                return [], "search_term_limit"
            total_bytes += len(title.encode("utf-8"))
            normalized = unicodedata.normalize("NFKC", title).casefold().strip()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            prepared.append((title, re.compile(_term_pattern(normalized))))
    except (re.error, UnicodeError, ValueError):
        return [], "search_term_limit"
    if total_bytes > MAX_SEARCH_TERMS_BYTES:
        return [], "search_term_limit"
    return prepared, None


def _term_pattern(term: str) -> str:
    compact = "".join(character for character in term if not character.isspace())
    only_cjk = bool(compact) and all(_is_cjk(character) for character in compact)
    source = compact if only_cjk else term
    pattern: list[str] = []
    previous_cjk = False
    for character in source:
        if character.isspace():
            pattern.append(r"\s{0,4}")
            previous_cjk = False
            continue
        current_cjk = _is_cjk(character)
        if previous_cjk and current_cjk:
            pattern.append(r"\s{0,4}")
        pattern.append(re.escape(character))
        previous_cjk = current_cjk
    return "".join(pattern)


def _normalize_with_map(text: str) -> tuple[str, list[int], list[int]]:
    normalized: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    index = 0
    while index < len(text):
        end = index + 1
        while end < len(text) and _same_normalization_cluster(text[end - 1], text[end]):
            end += 1
        part = unicodedata.normalize("NFKC", text[index:end]).casefold()
        normalized.extend(part)
        starts.extend([index] * len(part))
        ends.extend([end] * len(part))
        index = end
    return "".join(normalized), starts, ends


def _same_normalization_cluster(previous: str, current: str) -> bool:
    category = unicodedata.category(current)
    codepoint = ord(current)
    previous_codepoint = ord(previous)
    current_mark = unicodedata.combining(current) != 0 or category in {"Mc", "Me"}
    variation = 0xFE00 <= codepoint <= 0xFE0F or 0xE0100 <= codepoint <= 0xE01EF
    joiner = current == "\u200d" or previous == "\u200d"
    hangul_jamo = (
        0x1100 <= codepoint <= 0x11FF
        or 0xA960 <= codepoint <= 0xA97F
        or 0xD7B0 <= codepoint <= 0xD7FF
    ) and (
        0x1100 <= previous_codepoint <= 0x11FF
        or 0xA960 <= previous_codepoint <= 0xA97F
        or 0xD7B0 <= previous_codepoint <= 0xD7FF
    )
    return current_mark or variation or joiner or hangul_jamo


def _original_span(start: int, end: int, starts: list[int], ends: list[int]) -> tuple[int, int]:
    if start < 0 or end <= start or end > len(starts) or len(starts) != len(ends):
        return 0, 0
    return starts[start], ends[end - 1]


def _adjacent_lines(first: dict[str, Any], second: dict[str, Any], page_width: float) -> bool:
    values = (first["top"], first["bottom"], second["top"], second["bottom"], first["x0"], second["x0"])
    if any(value is None for value in values):
        return False
    if second["top"] <= first["top"]:
        return False
    vertical_gap = second["top"] - first["bottom"]
    max_height = max(_line_height(first), _line_height(second))
    if vertical_gap < -max_height or vertical_gap > max(24.0, 2.0 * max_height):
        return False
    return abs(first["x0"] - second["x0"]) <= max(22.0, 0.055 * page_width)


def _split_line_columns(raw_line: dict[str, Any]) -> list[dict[str, Any]]:
    chars = raw_line.get("chars")
    if not isinstance(chars, (list, tuple)) or not chars:
        text = _clean_text(raw_line.get("text", ""), MAX_PAGE_CHARACTERS)
        if not text:
            return []
        return [
            {
                "text": text,
                "x0": _finite_number(raw_line.get("x0")),
                "x1": _finite_number(raw_line.get("x1")),
                "top": _finite_number(raw_line.get("top")),
                "bottom": _finite_number(raw_line.get("bottom")),
            }
        ]

    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for char in chars:
        x0 = _finite_number(char.get("x0"))
        x1 = _finite_number(char.get("x1"))
        if current and x0 is not None and x1 is not None:
            previous = current[-1]
            previous_x1 = _finite_number(previous.get("x1"))
            height = max(
                _finite_number(char.get("height")) or 0.0,
                _finite_number(previous.get("height")) or 0.0,
            )
            if previous_x1 is not None and x0 - previous_x1 > max(24.0, 2.5 * height):
                groups.append(current)
                current = []
        current.append(char)
    if current:
        groups.append(current)

    lines = []
    for group in groups:
        pieces: list[str] = []
        previous = None
        for char in group:
            text = char.get("text", "")
            if not isinstance(text, str):
                continue
            x0 = _finite_number(char.get("x0"))
            if previous is not None and x0 is not None:
                previous_x1 = _finite_number(previous.get("x1"))
                previous_text = previous.get("text", "")
                if (
                    previous_x1 is not None
                    and x0 - previous_x1 > 2.0
                    and not previous_text.isspace()
                    and not text.isspace()
                ):
                    pieces.append(" ")
            pieces.append(text)
            previous = char
        value = _clean_text("".join(pieces), MAX_PAGE_CHARACTERS)
        if not value:
            continue
        x_values = [_finite_number(char.get(key)) for char in group for key in ("x0", "x1")]
        x_values = [value for value in x_values if value is not None]
        lines.append(
            {
                "text": value,
                "x0": min(x_values) if x_values else _finite_number(raw_line.get("x0")),
                "x1": max(x_values) if x_values else _finite_number(raw_line.get("x1")),
                "top": _finite_number(raw_line.get("top")),
                "bottom": _finite_number(raw_line.get("bottom")),
            }
        )
    return lines


def _build_records(
    candidates: dict[tuple[int, int], list[_Hit]],
    lines: list[dict[str, Any]],
    prepared: list[tuple[str, re.Pattern[str]]],
) -> list[dict]:
    records: list[tuple[int, int, dict]] = []
    for (first_index, last_index), hits in candidates.items():
        source = lines[first_index]["text"]
        if last_index != first_index:
            source += "\n" + lines[last_index]["text"]
        windows = []
        for hit in hits:
            start = max(0, hit.start - 110)
            end = min(len(source), hit.end + 150)
            windows.append([start, end, {hit.term_index}])
        windows.sort(key=lambda item: (item[0], item[1]))
        merged: list[list[Any]] = []
        for start, end, term_indexes in windows:
            if merged and start <= merged[-1][1] + 50:
                merged[-1][1] = max(merged[-1][1], end)
                merged[-1][2].update(term_indexes)
            else:
                merged.append([start, end, set(term_indexes)])
        for start, end, term_indexes in merged:
            text = _truncate_context(source, start, end, MAX_MATCH_TEXT_BYTES)
            term_values = [prepared[i][0] for i in sorted(term_indexes)]
            block = {"match": {"text": text, "terms": term_values}}
            while (
                len(json.dumps(block, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                > MAX_MATCH_BLOCK_BYTES
                and len(text) > 8
            ):
                text = _shrink_text(text, 16)
                block["match"]["text"] = text
            records.append((first_index, start, block))

    records.sort(key=lambda item: (item[0], item[1]))
    return [record for _, _, record in records]


def _select_records(records: list[dict], prepared: list[tuple[str, re.Pattern[str]]]) -> list[dict]:
    selected: list[dict] = []
    selected_ids: set[int] = set()
    for term, _ in prepared:
        for record in records:
            if term in record["match"]["terms"]:
                candidate_id = id(record)
                if candidate_id not in selected_ids:
                    selected.append(record)
                    selected_ids.add(candidate_id)
                break
    for record in records:
        if len(selected) >= MAX_SEARCH_MATCH_BLOCKS:
            break
        if id(record) not in selected_ids:
            selected.append(record)
            selected_ids.add(id(record))
    return selected[:MAX_SEARCH_MATCH_BLOCKS]


def _truncate_context(source: str, start: int, end: int, byte_limit: int) -> str:
    left = start
    right = end
    text = source[left:right]
    while len(text.encode("utf-8")) > byte_limit and right - left > 16:
        if start - left >= right - end:
            left += 8
        else:
            right -= 8
        text = source[left:right]
    if left:
        text = "…" + text
    if right < len(source):
        text += "…"
    while len(text.encode("utf-8")) > byte_limit and len(text) > 2:
        text = text[:-2] + "…"
    return text


def _shrink_text(text: str, step: int) -> str:
    if len(text) <= 2:
        return text
    return text[: max(1, len(text) - step)] + "…"


def _is_toc_marker(text: str) -> bool:
    compact = "".join(
        character
        for character in unicodedata.normalize("NFKC", text).casefold()
        if not character.isspace()
    )
    return compact in {"目录", "contents", "tableofcontents"} or (
        "目录" in compact and len(compact) <= 16
    )


def _numeric_label(text: str) -> str | None:
    normalized = unicodedata.normalize("NFKC", text).strip()
    return normalized if _ASCII_DIGITS.fullmatch(normalized) else None


def _split_inline_page_label(text: str) -> tuple[str, str] | None:
    match = _INLINE_PAGE_LABEL.fullmatch(text)
    if not match:
        return None
    label = _numeric_label(match.group(2))
    title = _clean_text(match.group(1), 220)
    if label is None or not _valid_toc_title(title):
        return None
    return title, label


def _valid_toc_title(title: str) -> bool:
    normalized = unicodedata.normalize("NFKC", title).strip()
    if not 2 <= len(normalized) <= 220 or _numeric_label(normalized) is not None:
        return False
    return any(character.isalpha() or _is_cjk(character) for character in normalized)


def _looks_like_heading(title: str) -> bool:
    normalized = unicodedata.normalize("NFKC", title).strip()
    return bool(_SECTION_PREFIX.match(normalized) or _OTHER_HEADING_PREFIX.match(normalized))


def _clean_text(value: Any, max_characters: int) -> str:
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFC", value)
    cleaned = "".join(
        character
        for character in text
        if character in "\n\t " or unicodedata.category(character) not in {"Cc", "Cf", "Cs"}
    )
    cleaned = " ".join(cleaned.split())
    return cleaned[:max_characters]


def _truncate_utf8(text: str, byte_limit: int) -> str:
    result = []
    used = 0
    for character in text:
        size = len(character.encode("utf-8"))
        if used + size > byte_limit:
            break
        result.append(character)
        used += size
    return "".join(result)


def _safe_bbox(value: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(value, (tuple, list)) or len(value) != 4:
        return None
    try:
        bbox = tuple(float(part) for part in value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(part) for part in bbox):
        return None
    x0, top, x1, bottom = bbox
    if (
        x1 <= x0
        or bottom <= top
        or max(abs(x0), abs(top), abs(x1), abs(bottom)) > MAX_PAGE_DIMENSION * 2
        or x1 - x0 > MAX_PAGE_DIMENSION
        or bottom - top > MAX_PAGE_DIMENSION
    ):
        return None
    return bbox  # type: ignore[return-value]


def _intersection(
    first: tuple[float, float, float, float],
    second: tuple[float, float, float, float],
) -> tuple[float, float, float, float] | None:
    result = (max(first[0], second[0]), max(first[1], second[1]), min(first[2], second[2]), min(first[3], second[3]))
    return result if result[2] > result[0] and result[3] > result[1] else None


def _finite_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _line_height(line: dict[str, Any]) -> float:
    top, bottom = line.get("top"), line.get("bottom")
    return max(0.0, bottom - top) if top is not None and bottom is not None else 0.0


def _vertical_center(line: dict[str, Any]) -> float:
    return (line["top"] + line["bottom"]) / 2


def _is_cjk(character: str) -> bool:
    codepoint = ord(character)
    return any(start <= codepoint <= end for start, end in _CJK_RANGES)
