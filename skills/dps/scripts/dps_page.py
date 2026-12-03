"""Search and lossless UTF-8 JSON pages, including continuation inside a slide."""
import base64
import binascii
import hashlib
import json
import re
import struct


MIN_BYTES = 1024
MAX_BYTES = 1024 * 1024
DEFAULT_BYTES = 32 * 1024


class UsageError(ValueError):
    """The caller's selection or cursor cannot be applied."""


def encoded(value):
    """Encode one JSON value using the reader's compact UTF-8 projection."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def line(value):
    """Serialize a JSON value as one newline-terminated UTF-8 record."""
    return (encoded(value) + "\n").encode("utf-8")


def selection(spec, total):
    """Validate a slide selection and return its sorted one-based page numbers."""
    if spec is None:
        return list(range(1, total + 1))
    if len(spec) > 256:
        raise UsageError("Slide selection exceeds 256 characters")
    chosen = set()
    for token in spec.split(","):
        if not re.fullmatch(r"[1-9][0-9]{0,3}(?:-[1-9][0-9]{0,3})?", token):
            raise UsageError("Specify slide numbers or increasing ranges, e.g. 1,3-5")
        bounds = token.split("-")
        lo, hi = int(bounds[0]), int(bounds[-1])
        if not lo <= hi <= total:
            raise UsageError("Slide selection is outside the presentation")
        chosen.update(range(lo, hi + 1))
    return sorted(chosen)


def summary(slide, *, include_notes=True):
    """Build the bounded overview row for a slide and its reported gaps."""
    blocks = slide.get("blocks", [])
    item = {"slide_number": slide["slide_number"], "block_count": len(blocks),
            "tables": sum(b["kind"] == "table" for b in blocks), "charts": sum(b["kind"] == "chart" for b in blocks)}
    if "title" in slide:
        item["title_preview"] = slide["title"][:120]
    else:
        for block in blocks:
            if block["kind"] in ("textbox", "paragraph") and block.get("text"):
                item["first_text_preview"] = block["text"][:120]
                break
    if include_notes:
        item["notes_blocks"] = len(slide.get("notes", []))
    if "issues" in slide:
        item["issues"] = slide["issues"]
    return item


def text_fields(value, path=""):
    """Yield user-facing text values and their semantic field paths."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, list):
        for index, child in enumerate(value, 1):
            yield from text_fields(child, f"{path}[{index}]")
    elif isinstance(value, dict):
        for key, child in value.items():
            if key in {"title", "text", "blocks", "notes", "rows", "series", "name", "categories",
                       "values", "value", "axes", "major_unit", "number_format", "bubble_sizes",
                       "x_values", "y_values", "display_unit", "description"}:
                yield from text_fields(child, f"{path}.{key}" if path else key)


def search(slide, pattern):
    """Return matching text excerpts and issues for one slide, if any."""
    matches = []
    for path, raw in text_fields(slide):
        found = pattern.search(raw)
        if found:
            matches.append({"field": path, "excerpt": raw[max(0, found.start()-48):found.end()+48]})
    if matches or slide.get("issues"):
        result = {"slide_number": slide["slide_number"], "matches": matches}
        if slide.get("issues"):
            result["issues"] = slide["issues"]
        return result
    return None


def cursor_for(binding, index, offset):
    """Create a URL-safe cursor bound to a document selection and position."""
    pos = struct.pack(">II", index, offset)
    return base64.urlsafe_b64encode(pos + hashlib.sha256(binding + pos).digest()[:20]).decode("ascii").rstrip("=")


def position(token, binding, count):
    """Validate a continuation cursor and return its item and byte offsets."""
    if token is None:
        return 0, 0
    try:
        if len(token) != 38 or not token.isascii():
            raise ValueError()
        raw = base64.b64decode(token + "==", altchars=b"-_", validate=True)
        index, offset = struct.unpack(">II", raw[:8])
    except (ValueError, binascii.Error, struct.error) as exc:
        raise UsageError("Invalid continuation cursor") from exc
    if cursor_for(binding, index, offset) != token or index >= count:
        raise UsageError("Cursor does not match this document, selection or position")
    return index, offset


def content_page(doc, source_hash, *, slides=None, notes="include", query=None, overview=False,
                 cursor=None, max_bytes=DEFAULT_BYTES):
    """Build one bounded content, search or overview page with a resume cursor."""
    if not MIN_BYTES <= max_bytes <= MAX_BYTES:
        raise UsageError(f"Output budget must be {MIN_BYTES} to {MAX_BYTES} bytes")
    if query is not None and (not query or len(query.encode("utf-8")) > 256):
        raise UsageError("Search text must contain 1 to 256 UTF-8 bytes")
    numbers = selection(slides, len(doc["slides"]))
    selected = [doc["slides"][n-1] for n in numbers]
    view = "search" if query is not None else "summary" if overview else "content"
    # Only the decoded input and semantic options bind a cursor; the next page may use a different byte budget.
    binding = hashlib.sha256(line(["dps_content_page_v1", source_hash, numbers, notes, view, query])).digest()
    gaps = len(doc["issues"]) + sum(len(slide.get("issues", [])) for slide in selected)
    visual_code = "visual_content_unavailable"
    code_counts = {}
    for slide in selected:
        for issue in slide.get("issues", ()):
            code = issue["code"]
            code_counts[code] = code_counts.get(code, 0) + 1
    summarized_codes = {code for code, count in code_counts.items()
                        if code == visual_code or count > 10}
    summary_buckets = {code: {"count": 0, "samples": []} for code in sorted(summarized_codes)}
    projected = []
    for slide in selected:
        if not any(issue["code"] in summarized_codes for issue in slide.get("issues", ())):
            projected.append(slide)
            continue
        copy = dict(slide)
        rest = []
        for issue in slide["issues"]:
            code = issue["code"]
            if code not in summarized_codes:
                rest.append(issue)
                continue
            bucket = summary_buckets[code]
            bucket["count"] += 1
            if len(bucket["samples"]) < 3:
                bucket["samples"].append(dict(issue, slide_number=slide["slide_number"]))
        if rest:
            copy["issues"] = rest
        else:
            del copy["issues"]
        projected.append(copy)
    selected = projected
    if view == "summary":
        items = [summary(slide, include_notes=notes == "include") for slide in selected]
    elif view == "search":
        pattern = re.compile(re.escape(query), re.IGNORECASE)
        items = [hit for slide in selected if (hit := search(slide, pattern)) is not None]
    else:
        items = selected
    start, offset = position(cursor, binding, len(items))
    base = {"schema_version": "dps_content_page_v1", "format": doc["format"],
            "status": "partial" if gaps else "ok", "slide_count": len(doc["slides"]),
            "selected_slide_count": len(selected), "view": view, "notes": notes, "issue_count": gaps}
    if summary_buckets:
        base["issues_summary"] = {
            code: {
                "count": bucket["count"],
                "samples": bucket["samples"],
                "omitted_count": bucket["count"] - len(bucket["samples"]),
            }
            for code, bucket in summary_buckets.items()
        }
    if doc["issues"]:
        base["issues"] = doc["issues"]

    def page(rows, index, char_offset=0, fragment=None):
        next_token = cursor_for(binding, index, char_offset) if index < len(items) else None
        result = dict(base, slides=rows, next_cursor=next_token)
        if next_token:
            result["next_arguments"] = {"cursor": next_token}
        if fragment is not None:
            result["slide_fragment"] = fragment
        return result

    if start == len(items):
        return page([], start)
    rows = []
    pos = start
    size = len(line(page([], start)))
    while not offset and pos < len(items):
        item_size = len(encoded(items[pos]).encode("utf-8")) + int(bool(rows))
        if size + item_size > max_bytes:
            break
        rows.append(items[pos])
        size += item_size
        pos += 1
    if rows:
        return page(rows, pos)
    payload = encoded(items[pos])
    if offset >= len(payload):
        raise UsageError("Cursor points outside its slide")
    # Include the metadata, JSON escaping and the actual stdout newline when sizing a fragment.
    def fragment_page(count):
        end = offset + count
        chunk = {"slide_number": items[pos]["slide_number"], "offset_chars": offset,
                 "total_chars": len(payload), "text": payload[offset:end]}
        return page([], pos + 1 if end == len(payload) else pos, 0 if end == len(payload) else end, chunk)

    lo, hi = 0, min(max_bytes, len(payload)-offset)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(line(fragment_page(mid))) <= max_bytes:
            lo = mid
        else:
            hi = mid - 1
    if not lo:
        raise UsageError("Output budget cannot fit a continuation fragment")
    return fragment_page(lo)
