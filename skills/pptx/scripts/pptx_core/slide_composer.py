"""Pure-stdlib declarative slide composer emitting allowlisted SVG for PSL PPTX."""

from __future__ import annotations

import json
import re
from xml.sax.saxutils import escape

from .slide_icons import TREND_PATHS, draw_glyph, draw_icon, icon_name


THEMES: dict[str, dict[str, str]] = {
    "business_blue": {
        "bg": "#F8FAFC",
        "text": "#0F172A",
        "muted": "#475569",
        "primary": "#1E3A8A",
        "accent": "#2563EB",
        "card": "#FFFFFF",
        "band": "#F1F5F9",
        "header_text": "#FFFFFF",
        "border": "#CBD5E1",
        "cover_bg": "#0F172A",
        "cover_text": "#FFFFFF",
        "cover_muted": "#CBD5E1",
    },
    "slate_dark": {
        "bg": "#0F172A",
        "text": "#F8FAFC",
        "muted": "#CBD5E1",
        "primary": "#38BDF8",
        "accent": "#0EA5E9",
        "card": "#1E293B",
        "band": "#273549",
        "header_text": "#0F172A",
        "border": "#334155",
        "cover_bg": "#020617",
        "cover_text": "#FFFFFF",
        "cover_muted": "#94A3B8",
    },
    "executive_light": {
        "bg": "#FAFAF9",
        "text": "#1C1917",
        "muted": "#57534E",
        "primary": "#7C2D12",
        "accent": "#B45309",
        "card": "#FFFFFF",
        "band": "#F5F5F4",
        "header_text": "#FFFFFF",
        "border": "#D6D3D1",
        "cover_bg": "#1C1917",
        "cover_text": "#FAFAF9",
        "cover_muted": "#D6D3D1",
    },
    "emerald_clean": {
        "bg": "#F8FAFC",
        "text": "#0F172A",
        "muted": "#475569",
        "primary": "#065F46",
        "accent": "#059669",
        "card": "#FFFFFF",
        "band": "#ECFDF5",
        "header_text": "#FFFFFF",
        "border": "#CBD5E1",
        "cover_bg": "#064E3B",
        "cover_text": "#FFFFFF",
        "cover_muted": "#A7F3D0",
    },
}
THEME_CHART_COLORS: dict[str, list[str]] = {
    "business_blue": ["#2563EB", "#0D9488", "#F59E0B", "#7C3AED", "#DB2777", "#64748B"],
    "slate_dark": ["#38BDF8", "#34D399", "#FBBF24", "#A78BFA", "#F472B6", "#94A3B8"],
    "executive_light": ["#9A3412", "#B45309", "#0F766E", "#475569", "#7C2D12", "#D97706"],
    "emerald_clean": ["#059669", "#0284C7", "#D97706", "#7C3AED", "#0F766E", "#64748B"],
}

SUPPORTED_THEMES = frozenset(THEMES)
LAYOUT_COMMON_FIELDS = frozenset({"layout", "title", "subtitle", "summary", "notes"})
LAYOUT_FIELDS: dict[str, frozenset[str]] = {
    "process": LAYOUT_COMMON_FIELDS | {"steps"},
    "layers": LAYOUT_COMMON_FIELDS | {"layers"},
    "quadrant": LAYOUT_COMMON_FIELDS | {"x_axis", "y_axis", "quadrants"},
    "funnel": LAYOUT_COMMON_FIELDS | {"stages"},
    "comparison": LAYOUT_COMMON_FIELDS | {"left", "right", "highlight"},
    "closing": frozenset({"layout", "title", "subtitle", "meta", "notes"}),
    "cover": frozenset({"layout", "title", "subtitle", "meta", "notes"}),
    "section": frozenset({"layout", "title", "subtitle", "section_number", "notes"}),
    "bullets": frozenset({"layout", "title", "subtitle", "bullets", "summary", "notes"}),
    "two_column": frozenset({"layout", "title", "subtitle", "left", "right", "summary", "notes"}),
    "cards": frozenset({"layout", "title", "subtitle", "cards", "summary", "notes"}),
    "timeline": frozenset({"layout", "title", "subtitle", "steps", "summary", "notes"}),
    "metrics": frozenset({"layout", "title", "subtitle", "metrics", "bullets", "summary", "notes"}),
    "table": frozenset({"layout", "title", "subtitle", "columns", "rows", "bullets", "summary", "notes"}),
    "chart": frozenset({"layout", "title", "subtitle", "chart", "bullets", "summary", "notes"}),
    "image": frozenset({"layout", "title", "subtitle", "image_path", "caption", "fit", "bullets", "summary", "notes"}),
}
SUPPORTED_LAYOUTS = frozenset(LAYOUT_FIELDS)
FONT_FAMILY = "Microsoft YaHei, PingFang SC, Arial, sans-serif"


def _fmt(value: float) -> str:
    rounded = round(value, 2)
    return str(int(rounded)) if rounded == int(rounded) else f"{rounded:g}"


def _esc(value: str) -> str:
    return escape(value, {'"': "&quot;", "'": "&apos;"})


def _str_field(value: object, label: str, text_validator, *, maximum: int = 8000, required: bool = False) -> str:
    if value is None:
        if required:
            raise ValueError(f"{label} is required")
        return ""
    return text_validator(value, label, maximum)


def _str_list(value: object, label: str, text_validator, *, max_items: int = 20, required: bool = False) -> list[str]:
    if value is None:
        if required:
            raise ValueError(f"{label} is required")
        return []
    if not isinstance(value, list) or len(value) > max_items:
        raise ValueError(f"{label} must be a list of at most {max_items} strings")
    return [text_validator(item, f"{label}[{idx}]", 4000) for idx, item in enumerate(value, 1)]


def _icon_bullets(value, label, text_validator, *, max_items=20, required=False):
    if value is None and not required:
        return [], {}
    if not isinstance(value, list) or len(value) > max_items:
        raise ValueError(f"{label} must be a list of at most {max_items} bullets")
    texts, icons = [], {}
    for index, item in enumerate(value):
        field = f"{label}[{index + 1}]"
        if isinstance(item, dict):
            if item.keys() - {"text", "icon"} or "text" not in item:
                raise ValueError(f"{field} must contain text and optional icon")
            if "icon" in item:
                icons[index] = icon_name(item["icon"], field + ".icon")
            item = item["text"]
        texts.append(text_validator(item, field, 4000))
    return texts, icons


def _metric_options(card, field):
    icon = icon_name(card["icon"], field + ".icon") if "icon" in card else None
    trend = card.get("trend")
    if "trend" in card and (not isinstance(trend, str) or trend not in TREND_PATHS):
        raise ValueError(f"{field}.trend must be 'up', 'down' or 'flat'")
    progress = card.get("progress")
    if "progress" in card and (type(progress) not in (int, float) or not 0 <= progress <= 1):
        raise ValueError(f"{field}.progress must be a number between 0 and 1")
    return icon, trend, progress


def _cell_str(value: object, label: str, text_validator) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return text_validator(value, label, 4000)
    raise ValueError(f"{label} must be a string, number, boolean or null")


def _sanitize_nested_text(value: object, label: str, text_validator) -> object:
    if isinstance(value, str):
        return text_validator(value, label, 8000)
    if isinstance(value, list):
        return [_sanitize_nested_text(item, f"{label}[{idx}]", text_validator) for idx, item in enumerate(value)]
    if isinstance(value, dict):
        cleaned: dict[str, object] = {}
        for key, item in value.items():
            clean_key = text_validator(str(key), f"{label}.{key}", 256)
            cleaned[clean_key] = _sanitize_nested_text(item, f"{label}.{clean_key}", text_validator)
        return cleaned
    return value


def _char_width(ch: str, font_size: float) -> float:
    return font_size * (1.0 if ord(ch) >= 0x2E80 else 0.56)


_WORD_OR_CHAR_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/%+-]*|\s+|.")


def _table_column_weights(columns, rows, count, width, font_size):
    """Reserve space for unbroken tokens before sharing the rest with prose."""
    if count < 2:
        return None
    average = width / count
    floor = max(average * 0.62, font_size * 4.5)
    if floor >= average:
        return None
    # Native table font sizes are authored in pixels. Unspecified DrawingML
    # left and right cell margins are 0.1 inch each.
    margins_px = 2 * 9.6
    line_targets = [floor] * count
    token_targets = [floor] * count
    for row_index, row in enumerate([columns, *rows]):
        size_px = font_size + (1 if row_index == 0 else 0)
        for i, text in enumerate(row):
            for line in text.splitlines():
                words = _WORD_OR_CHAR_RE.findall(line)
                widths = [sum(_char_width(ch, size_px) for ch in word) for word in words]
                unbroken = max((w for word, w in zip(words, widths) if len(word) > 1 and not word.isspace()), default=0)
                line_targets[i] = max(line_targets[i], min(average, sum(widths) + margins_px))
                token_targets[i] = max(token_targets[i], min(average * 2.25, unbroken * 1.05 + margins_px))
    if max(token_targets) <= average:
        return None
    budget = width - count * floor
    token_needs = [target - floor if target > average else 0.0 for target in token_targets]
    token_total = sum(token_needs)
    if token_total >= budget:
        return [round(floor + budget * need / token_total, 2) for need in token_needs]
    reserved = [floor + need for need in token_needs]
    remaining = budget - token_total
    line_needs = [max(0.0, target - current) for target, current in zip(line_targets, reserved)]
    line_total = sum(line_needs)
    line_scale = min(1.0, remaining / line_total) if line_total else 0.0
    extra = (remaining - line_scale * line_total) / count
    return [round(current + line_scale * need + extra, 2) for current, need in zip(reserved, line_needs)]


def _wrap_text(text: str, max_px: float, font_size: float) -> list[str]:
    """Wrap paragraphs with ASCII word/number boundary awareness and CJK character wrapping."""
    lines: list[str] = []
    limit = max(max_px, font_size * 2)
    for paragraph in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current: list[str] = []
        width = 0.0
        for token in _WORD_OR_CHAR_RE.findall(paragraph):
            tok_w = sum(_char_width(ch, font_size) for ch in token)
            if current and width + tok_w > limit:
                lines.append("".join(current).rstrip())
                if token.isspace():
                    current, width = [], 0.0
                    continue
                if tok_w > limit and len(token) > 1:
                    current, width = [], 0.0
                    for ch in token:
                        cw = _char_width(ch, font_size)
                        if current and width + cw > limit:
                            lines.append("".join(current))
                            current, width = [ch], cw
                        else:
                            current.append(ch)
                            width += cw
                    continue
                current, width = [token], tok_w
            elif tok_w > limit and len(token) > 1:
                for ch in token:
                    cw = _char_width(ch, font_size)
                    if current and width + cw > limit:
                        lines.append("".join(current))
                        current, width = [ch], cw
                    else:
                        current.append(ch)
                        width += cw
            else:
                current.append(token)
                width += tok_w
        if current:
            lines.append("".join(current).rstrip())
    return lines or [""]


def _text_block(
    out: list[str], x: float, y: float, max_px: float, text: str, *,
    font_size: float, fill: str, weight: str = "normal", line_height: float = 1.38,
    max_lines: int | None = None, anchor: str = "start",
    warnings_out: list[dict] | None = None, slide_index: int = 0, field: str = "",
) -> float:
    lines = _wrap_text(text, max_px, font_size)
    if max_lines is not None and len(lines) > max_lines:
        if warnings_out is not None and field:
            warnings_out.append({
                "slide": slide_index, "field": field, "code": "text_truncated",
                "kept_lines": max_lines, "total_lines": len(lines),
            })
        lines = lines[:max_lines]
        if lines[-1]:
            lines[-1] = lines[-1][:-1] + "…" if len(lines[-1]) > 1 else "…"
    step = font_size * line_height
    weight_attr = f' font-weight="{weight}"' if weight != "normal" else ""
    anchor_attr = f' text-anchor="{anchor}"' if anchor != "start" else ""
    out.append(
        f'<text x="{_fmt(x)}" y="{_fmt(y)}" font-family="{FONT_FAMILY}" '
        f'font-size="{_fmt(font_size)}"{weight_attr}{anchor_attr} fill="{fill}">'
    )
    for idx, line in enumerate(lines):
        out.append(f'<tspan x="{_fmt(x)}" y="{_fmt(y + idx * step)}">{_esc(line)}</tspan>')
    out.append("</text>")
    return y + len(lines) * step


def _render_bullets(
    out: list[str], items: list[str], x: float, y: float, box_w: float, max_y: float,
    *, base_size: float, palette: dict[str, str], scale_min: float,
    warnings_out: list[dict] | None = None, slide_index: int = 0, field: str = "bullets", icons: dict[int, str] | None = None,
) -> None:
    if not items:
        return
    font_size = base_size
    for candidate in (base_size, base_size * 0.88, base_size * 0.78):
        total_h = 0.0
        for item in items:
            lines = _wrap_text(item, box_w - 24 * scale_min, candidate)
            total_h += len(lines) * candidate * 1.35 + 10 * scale_min
        font_size = candidate
        if y + total_h <= max_y:
            break
    cy = y
    step = font_size * 1.35
    dot_r = max(3.0, font_size * 0.22)
    for idx, item in enumerate(items):
        if cy + step > max_y + 4:
            if warnings_out is not None and field:
                warnings_out.append({
                    "slide": slide_index, "field": field, "code": "bullets_overflow",
                    "omitted_items": len(items) - idx, "total_items": len(items),
                })
            break
        remaining_lines = max(1, int((max_y - cy) // step))
        if icons and idx in icons:
            draw_icon(out, icons[idx], x, cy - 13 * scale_min, 16 * scale_min, palette["primary"])
        else:
            out.append(
                f'<rect x="{_fmt(x)}" y="{_fmt(cy - font_size * 0.45)}" '
                f'width="{_fmt(dot_r * 2)}" height="{_fmt(dot_r * 2)}" rx="{_fmt(dot_r)}" fill="{palette["accent"]}"/>'
            )
        cy = _text_block(
            out, x + 20 * scale_min, cy, box_w - 22 * scale_min, item,
            font_size=font_size, fill=palette["text"], line_height=1.35, max_lines=remaining_lines,
            warnings_out=warnings_out, slide_index=slide_index, field=f"{field}[{idx + 1}]",
        ) + 8 * scale_min


def _text_height(text: str, width: float, size: float, spacing: float, maximum: int) -> float:
    return min(len(_wrap_text(text, width, size)), maximum) * size * spacing if text else 0


def _bullets_height(items: list[str], width: float, size: float, scale: float) -> float:
    return sum(len(_wrap_text(item, width - 24 * scale, size)) * size * 1.35 + 10 * scale
               for item in items)


def _centered_body(top: float, bottom: float, preferred: float) -> tuple[float, float]:
    height = min(max(0, bottom - top), preferred)
    return top + max(0, (bottom - top - height) / 2), height


def _fit_lines(baseline: float, bottom: float, size: float, spacing: float, maximum: int) -> int:
    # Baseline plus a quarter em accommodates descenders before the card edge.
    remainder = bottom - baseline - size * 0.25
    return max(0, min(maximum, 1 + int(remainder // (size * spacing)))) if remainder >= 0 else 0


def _bounded_card_text(
    out: list[str], x: float, baseline: float, width: float, bottom: float, text: str, *,
    size: float, fill: str, spacing: float, maximum: int, field: str,
    warnings_out: list[dict] | None, slide_index: int, weight: str = "normal",
) -> float:
    if not text:
        return baseline
    limit = _fit_lines(baseline, bottom, size, spacing, maximum)
    if not limit:
        if warnings_out is not None:
            warnings_out.append({"slide": slide_index, "field": field, "code": "text_truncated",
                                 "kept_lines": 0, "total_lines": len(_wrap_text(text, width, size))})
        return baseline
    return _text_block(out, x, baseline, width, text, font_size=size, fill=fill, weight=weight,
                       line_height=spacing, max_lines=limit, warnings_out=warnings_out,
                       slide_index=slide_index, field=field)


def _notice_top(w, h):
    # AI notice uses a fixed 36 px height and a 4.8–12 px canvas-dependent margin.
    return h - 36 - min(12, max(4.8, min(w, h) / 50))


def _footer(out, w, h, sx, sy, smin, palette, index, total):
    notice_top = _notice_top(w, h)
    if w >= 500:
        x, y = 64 * sx, h - 18 * sy
        body_bottom = min(h - 42 * sy, notice_top - 2)
    else:
        # Fixed-width notice can span most of a compact canvas.
        x, y = 64 * sx, min(h - 18 * sy, notice_top - 10 * smin)
        body_bottom = min(h - 42 * sy, y - 20 * smin)
    out.append(f'<text x="{_fmt(x)}" y="{_fmt(y)}" font-family="{FONT_FAMILY}" '
               f'font-size="{_fmt(13 * smin)}" fill="{palette["muted"]}">{index} / {total}</text>')
    return body_bottom


def _chrome(
    out: list[str], w: float, h: float, sx: float, sy: float, smin: float,
    palette: dict[str, str], title: str, subtitle: str, summary: str, idx: int, total: int,
    *, warnings_out: list[dict] | None = None,
) -> tuple[float, float]:
    out.append(f'<rect x="0" y="0" width="{_fmt(w)}" height="{_fmt(h)}" fill="{palette["bg"]}"/>')
    out.append(f'<rect x="0" y="0" width="{_fmt(w)}" height="{_fmt(8 * sy)}" fill="{palette["accent"]}"/>')
    y = _text_block(out, 64 * sx, 68 * sy, w - 128 * sx, title,
                    font_size=30 * smin, fill=palette["text"], weight="bold", line_height=1.25, max_lines=2,
                    warnings_out=warnings_out, slide_index=idx, field="title")
    if subtitle:
        y = _text_block(out, 64 * sx, y + 2 * sy, w - 128 * sx, subtitle,
                        font_size=16 * smin, fill=palette["muted"], line_height=1.3, max_lines=2,
                        warnings_out=warnings_out, slide_index=idx, field="subtitle")
    line_y = y + 8 * sy
    out.append(f'<line x1="{_fmt(64 * sx)}" y1="{_fmt(line_y)}" x2="{_fmt(w - 64 * sx)}" '
               f'y2="{_fmt(line_y)}" stroke="{palette["border"]}" stroke-width="1.5"/>')
    footer = []
    bottom_y = _footer(footer, w, h, sx, sy, smin, palette, idx, total)
    if summary:
        bottom_y -= 36 * sy
        out.append(f'<rect x="{_fmt(64 * sx)}" y="{_fmt(bottom_y)}" width="{_fmt(w - 128 * sx)}" '
                   f'height="{_fmt(36 * sy)}" rx="{_fmt(6 * smin)}" fill="{palette["card"]}" stroke="{palette["border"]}" stroke-width="1"/>')
        _text_block(out, 80 * sx, bottom_y + 23 * sy, w - 160 * sx, summary,
                    font_size=14 * smin, fill=palette["primary"], weight="bold", line_height=1.2, max_lines=1,
                    warnings_out=warnings_out, slide_index=idx, field="summary")
    out.extend(footer)
    return line_y + 22 * sy, bottom_y - 14 * sy


def compose_layout_slide(
    slide: dict, *, width: float, height: float, theme: str, slide_index: int,
    slide_count: int, native_objects: bool, text_validator, warnings_out: list[dict] | None = None,
) -> str:
    """Compose a declarative layout slide into an allowlisted self-contained SVG."""
    layout = slide.get("layout")
    if not isinstance(layout, str) or layout not in SUPPORTED_LAYOUTS:
        message = f"Unsupported slide layout: {layout!r}"
        if layout == "title":
            message += "; use layout 'cover' and put the title text in the slide's 'title' field"
        raise ValueError(message)
    extra = set(slide) - LAYOUT_FIELDS[layout]
    if extra:
        message = f"Layout {layout!r} contains unsupported fields: {', '.join(sorted(extra))}"
        if layout == "table" and extra.intersection({"table", "headers"}):
            message += "; provide table data in the slide-level 'columns' and 'rows' fields"
        raise ValueError(message)
    palette = THEMES[theme]
    sx, sy = width / 1280.0, height / 720.0
    smin = min(sx, sy)
    title = _str_field(slide.get("title"), f"Slide {slide_index} title", text_validator, maximum=512, required=True)
    subtitle = _str_field(slide.get("subtitle"), f"Slide {slide_index} subtitle", text_validator, maximum=1000)
    summary = _str_field(slide.get("summary"), f"Slide {slide_index} summary", text_validator, maximum=512)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_fmt(width)} {_fmt(height)}">']

    if layout in {"cover", "closing"}:
        from .slide_diagrams import decorate

        meta = _str_field(slide.get("meta"), f"Slide {slide_index} meta", text_validator, maximum=512)
        out.append(f'<rect x="0" y="0" width="{_fmt(width)}" height="{_fmt(height)}" fill="{palette["cover_bg"]}"/>')
        bottom = _notice_top(width, height) - 2
        decorate(out, sx, sy, palette, palette["cover_bg"], bottom, closing=layout == "closing")
        out.append(f'<rect x="0" y="0" width="{_fmt(16 * sx)}" height="{_fmt(height)}" fill="{palette["accent"]}"/>')
        out.append(f'<rect x="{_fmt(96 * sx)}" y="{_fmt(180 * sy)}" width="{_fmt(72 * sx)}" height="{_fmt(6 * sy)}" fill="{palette["accent"]}"/>')
        cy = _bounded_card_text(out, 96 * sx, 250 * sy, width - 192 * sx, bottom, title,
                                size=44 * smin, fill=palette["cover_text"], weight="bold", spacing=1.25, maximum=3,
                                warnings_out=warnings_out, slide_index=slide_index, field="title")
        if subtitle:
            cy = _bounded_card_text(out, 96 * sx, cy + 16 * sy, width - 192 * sx, bottom, subtitle,
                                    size=22 * smin, fill=palette["cover_muted"], spacing=1.35, maximum=3,
                                    warnings_out=warnings_out, slide_index=slide_index, field="subtitle")
        if meta:
            baseline = max(cy + 8 * sy, min(height - 96 * sy, bottom - 26 * smin))
            _bounded_card_text(out, 96 * sx, baseline, width - 192 * sx, bottom, meta,
                               size=16 * smin, fill=palette["cover_muted"], spacing=1.3, maximum=2,
                               warnings_out=warnings_out, slide_index=slide_index, field="meta")
    elif layout == "section":
        from .slide_diagrams import decorate

        sec_num = _str_field(slide.get("section_number"), f"Slide {slide_index} section_number", text_validator, maximum=64)
        out.append(f'<rect x="0" y="0" width="{_fmt(width)}" height="{_fmt(height)}" fill="{palette["bg"]}"/>')
        footer = []
        bottom = _footer(footer, width, height, sx, sy, smin, palette, slide_index, slide_count)
        decorate(out, sx, sy, palette, palette["bg"], bottom)
        out.append(f'<rect x="0" y="0" width="{_fmt(width)}" height="{_fmt(8 * sy)}" fill="{palette["accent"]}"/>')
        out.append(f'<rect x="{_fmt(96 * sx)}" y="{_fmt(210 * sy)}" width="{_fmt(8 * sx)}" height="{_fmt(190 * sy)}" fill="{palette["accent"]}"/>')
        if sec_num:
            _text_block(out, 132 * sx, 232 * sy, width - 220 * sx, sec_num,
                        font_size=22 * smin, fill=palette["accent"], weight="bold", line_height=1.2, max_lines=1,
                        warnings_out=warnings_out, slide_index=slide_index, field="section_number")
        cy = _text_block(out, 132 * sx, 292 * sy, width - 220 * sx, title,
                         font_size=40 * smin, fill=palette["text"], weight="bold", line_height=1.25, max_lines=2,
                         warnings_out=warnings_out, slide_index=slide_index, field="title")
        if subtitle:
            _bounded_card_text(out, 132 * sx, cy + 12 * sy, width - 220 * sx, bottom, subtitle,
                               size=20 * smin, fill=palette["muted"], spacing=1.35, maximum=3,
                               warnings_out=warnings_out, slide_index=slide_index, field="subtitle")
        out.extend(footer)
    elif layout in {"process", "layers", "quadrant", "funnel", "comparison"}:
        from .slide_diagrams import draw_diagram

        top, bottom = _chrome(out, width, height, sx, sy, smin, palette, title, subtitle, summary,
                              slide_index, slide_count, warnings_out=warnings_out)
        draw_diagram(layout, slide, out, palette, sx, sy, top, bottom, slide_index, text_validator, warnings_out)
    elif layout == "bullets":
        bullets, icons = _icon_bullets(slide.get("bullets"), f"Slide {slide_index} bullets", text_validator, required=True)
        top_y, max_y = _chrome(out, width, height, sx, sy, smin, palette, title, subtitle, summary, slide_index, slide_count, warnings_out=warnings_out)
        card_h = max(80 * min(1, sy), max_y - top_y)
        out.append(f'<rect x="{_fmt(64 * sx)}" y="{_fmt(top_y)}" width="{_fmt(width - 128 * sx)}" '
                   f'height="{_fmt(card_h)}" rx="{_fmt(12 * smin)}" fill="{palette["card"]}" stroke="{palette["border"]}" stroke-width="1"/>')
        _render_bullets(out, bullets, 94 * sx, top_y + 42 * sy, width - 188 * sx, max_y - 16 * sy,
                        base_size=20 * smin, palette=palette, scale_min=smin, icons=icons,
                        warnings_out=warnings_out, slide_index=slide_index, field="bullets")
    elif layout == "two_column":
        top_y, max_y = _chrome(out, width, height, sx, sy, smin, palette, title, subtitle, summary, slide_index, slide_count, warnings_out=warnings_out)
        col_w = (width - 156 * sx) / 2.0
        text_w = col_w - 48 * sx
        sides = []
        for side_key in ("left", "right"):
            side = slide.get(side_key)
            if not isinstance(side, dict) or set(side) - {"heading", "bullets"}:
                raise ValueError(f"Slide {slide_index} {side_key} must be an object with heading/bullets")
            heading = _str_field(side.get("heading"), f"Slide {slide_index} {side_key}.heading", text_validator, maximum=256)
            bullets = _str_list(side.get("bullets"), f"Slide {slide_index} {side_key}.bullets", text_validator, required=True)
            sides.append((side_key, heading, bullets))
        preferred = max(100 * sy, *(
            (52 if heading else 38) * sy + _text_height(heading, text_w, 20 * smin, 1.25, 2)
            + _bullets_height(bullets, text_w, 17 * smin, smin) + 18 * sy
            for _, heading, bullets in sides
        ))
        top_y, col_h = _centered_body(top_y, max_y, preferred)
        for col_idx, (side_key, heading, bullets) in enumerate(sides):
            cx = 64 * sx + col_idx * (col_w + 28 * sx)
            out.append(f'<rect x="{_fmt(cx)}" y="{_fmt(top_y)}" width="{_fmt(col_w)}" height="{_fmt(col_h)}" '
                       f'rx="{_fmt(12 * smin)}" fill="{palette["card"]}" stroke="{palette["border"]}" stroke-width="1"/>')
            out.append(f'<rect x="{_fmt(cx)}" y="{_fmt(top_y)}" width="{_fmt(col_w)}" height="{_fmt(6 * sy)}" '
                       f'rx="{_fmt(3 * smin)}" fill="{palette["primary"] if col_idx == 0 else palette["accent"]}"/>')
            body_y = top_y + 38 * sy
            if heading:
                body_y = _text_block(out, cx + 24 * sx, top_y + 40 * sy, col_w - 48 * sx, heading,
                                     font_size=20 * smin, fill=palette["primary"], weight="bold", line_height=1.25, max_lines=2,
                                     warnings_out=warnings_out, slide_index=slide_index, field=f"{side_key}.heading") + 12 * sy
            _render_bullets(out, bullets, cx + 24 * sx, body_y, text_w, top_y + col_h - 16 * sy,
                            base_size=17 * smin, palette=palette, scale_min=smin,
                            warnings_out=warnings_out, slide_index=slide_index, field=f"{side_key}.bullets")
    elif layout == "cards":
        cards = slide.get("cards")
        if not isinstance(cards, list) or not 2 <= len(cards) <= 4:
            raise ValueError(f"Slide {slide_index} cards must contain 2 to 4 items")
        top_y, max_y = _chrome(out, width, height, sx, sy, smin, palette, title, subtitle, summary, slide_index, slide_count, warnings_out=warnings_out)
        gap_x = 18 * sx
        card_w = (width - 128 * sx - gap_x * (len(cards) - 1)) / len(cards)
        card_items = []
        text_w = card_w - 36 * sx
        for idx_c, card in enumerate(cards):
            if not isinstance(card, dict) or set(card) - {"heading", "badge", "body", "bullets", "icon"}:
                raise ValueError(f"Slide {slide_index} cards[{idx_c + 1}] contains unsupported fields")
            badge = _str_field(card.get("badge"), f"Slide {slide_index} cards[{idx_c + 1}].badge", text_validator, maximum=64)
            heading = _str_field(card.get("heading"), f"Slide {slide_index} cards[{idx_c + 1}].heading", text_validator, maximum=256, required=True)
            body = _str_field(card.get("body"), f"Slide {slide_index} cards[{idx_c + 1}].body", text_validator, maximum=2000)
            bullets = _str_list(card.get("bullets"), f"Slide {slide_index} cards[{idx_c + 1}].bullets", text_validator, max_items=10)
            icon = icon_name(card["icon"], f"Slide {slide_index} cards[{idx_c + 1}].icon") if "icon" in card else None
            card_items.append((badge, heading, body, bullets, icon))
        preferred = max(100 * sy, *(
            ((66 if badge or icon else 38) + 8 + (8 if body else 0) + 16) * sy
            + _text_height(heading, text_w, 19 * smin, 1.25, 2)
            + _text_height(body, text_w, 15 * smin, 1.35, 6)
            + _bullets_height(bullets, text_w, 15 * smin, smin)
            for badge, heading, body, bullets, icon in card_items
        ))
        top_y, card_h = _centered_body(top_y, max_y, preferred)
        for idx_c, (badge, heading, body, bullets, icon) in enumerate(card_items):
            cx = 64 * sx + idx_c * (card_w + gap_x)
            out.append(f'<rect x="{_fmt(cx)}" y="{_fmt(top_y)}" width="{_fmt(card_w)}" height="{_fmt(card_h)}" '
                       f'rx="{_fmt(12 * smin)}" fill="{palette["card"]}" stroke="{palette["border"]}" stroke-width="1"/>')
            out.append(f'<rect x="{_fmt(cx)}" y="{_fmt(top_y)}" width="{_fmt(card_w)}" height="{_fmt(6 * sy)}" '
                       f'rx="{_fmt(3 * smin)}" fill="{palette["accent"]}"/>')
            cy = top_y + 24 * sy
            if icon:
                draw_icon(out, icon, cx + card_w - 46 * sx if badge else cx + 18 * sx,
                          cy - 2 * sy, 24 * smin, palette["primary"])
            if badge:
                out.append(f'<rect x="{_fmt(cx + 18 * sx)}" y="{_fmt(cy)}" width="{_fmt(min(card_w - (66 if icon else 36) * sx, 110 * sx))}" '
                           f'height="{_fmt(24 * sy)}" rx="{_fmt(6 * smin)}" fill="{palette["band"]}"/>')
                _text_block(out, cx + 28 * sx, cy + 17 * sy, min(card_w - 76 * sx, 90 * sx) if icon else card_w - 56 * sx, badge,
                            font_size=12 * smin, fill=palette["primary"], weight="bold", line_height=1.2, max_lines=1,
                            warnings_out=warnings_out, slide_index=slide_index, field=f"cards[{idx_c + 1}].badge")
                cy += 42 * sy
            else:
                cy += (42 if icon else 14) * sy
            cy = _text_block(out, cx + 18 * sx, cy, card_w - 36 * sx, heading,
                             font_size=19 * smin, fill=palette["primary"], weight="bold", line_height=1.25, max_lines=2,
                             warnings_out=warnings_out, slide_index=slide_index, field=f"cards[{idx_c + 1}].heading") + 8 * sy
            if body:
                cy = _bounded_card_text(out, cx + 18 * sx, cy, text_w, top_y + card_h - 12 * sy, body,
                                 size=15 * smin, fill=palette["text"], spacing=1.35, maximum=6,
                                 warnings_out=warnings_out, slide_index=slide_index, field=f"cards[{idx_c + 1}].body") + 8 * sy
            if bullets:
                _render_bullets(out, bullets, cx + 18 * sx, cy, text_w, top_y + card_h - 14 * sy,
                                base_size=15 * smin, palette=palette, scale_min=smin,
                                warnings_out=warnings_out, slide_index=slide_index, field=f"cards[{idx_c + 1}].bullets")
    elif layout == "timeline":
        steps = slide.get("steps")
        if not isinstance(steps, list) or not 2 <= len(steps) <= 6:
            raise ValueError(f"Slide {slide_index} steps must contain 2 to 6 items")
        top_y, max_y = _chrome(out, width, height, sx, sy, smin, palette, title, subtitle, summary, slide_index, slide_count, warnings_out=warnings_out)
        gap_x = 14 * sx
        col_w = (width - 128 * sx - gap_x * (len(steps) - 1)) / len(steps)
        step_items = []
        text_w = col_w - 28 * sx
        for idx_s, item in enumerate(steps):
            if not isinstance(item, dict) or set(item) - {"step", "title", "detail"}:
                raise ValueError(f"Slide {slide_index} steps[{idx_s + 1}] contains unsupported fields")
            step_label = _str_field(item.get("step"), f"Slide {slide_index} steps[{idx_s + 1}].step", text_validator, maximum=32) or f"{idx_s + 1:02d}"
            step_title = _str_field(item.get("title"), f"Slide {slide_index} steps[{idx_s + 1}].title", text_validator, maximum=256, required=True)
            detail = _str_field(item.get("detail"), f"Slide {slide_index} steps[{idx_s + 1}].detail", text_validator, maximum=1000)
            step_items.append((step_label, step_title, detail))
        preferred = max(100 * sy, *(
            (48 + (8 if detail else 0)) * sy
            + _text_height(step_title, text_w, 17 * smin, 1.25, 3)
            + _text_height(detail, text_w, 14 * smin, 1.35, 8)
            for _, step_title, detail in step_items
        ))
        top_y, body_h = _centered_body(top_y, max_y, preferred + 68 * sy)
        card_h = max(0, body_h - 68 * sy)
        node_cy = top_y + 30 * sy
        first_cx = 64 * sx + col_w / 2.0
        last_cx = 64 * sx + (len(steps) - 1) * (col_w + gap_x) + col_w / 2.0
        out.append(f'<line x1="{_fmt(first_cx)}" y1="{_fmt(node_cy)}" x2="{_fmt(last_cx)}" '
                   f'y2="{_fmt(node_cy)}" stroke="{palette["accent"]}" stroke-width="3"/>')
        card_y = top_y + 68 * sy
        pill_w = min(col_w - 8 * sx, 78 * sx)
        for idx_s, (step_label, step_title, detail) in enumerate(step_items):
            cx = 64 * sx + idx_s * (col_w + gap_x)
            center_x = cx + col_w / 2.0
            out.append(f'<rect x="{_fmt(center_x - pill_w / 2.0)}" y="{_fmt(node_cy - 17 * sy)}" width="{_fmt(pill_w)}" '
                       f'height="{_fmt(34 * sy)}" rx="{_fmt(17 * smin)}" fill="{palette["primary"]}"/>')
            _text_block(out, center_x, node_cy + 6 * sy, pill_w - 10 * sx, step_label,
                        font_size=14 * smin, fill=palette["header_text"], weight="bold", line_height=1.1, max_lines=1, anchor="middle",
                        warnings_out=warnings_out, slide_index=slide_index, field=f"steps[{idx_s + 1}].step")
            out.append(f'<rect x="{_fmt(cx)}" y="{_fmt(card_y)}" width="{_fmt(col_w)}" height="{_fmt(card_h)}" '
                       f'rx="{_fmt(10 * smin)}" fill="{palette["card"]}" stroke="{palette["border"]}" stroke-width="1"/>')
            ty = _bounded_card_text(out, cx + 14 * sx, card_y + 32 * sy, text_w, card_y + card_h - 12 * sy, step_title,
                             size=17 * smin, fill=palette["primary"], weight="bold", spacing=1.25, maximum=3,
                             warnings_out=warnings_out, slide_index=slide_index, field=f"steps[{idx_s + 1}].title")
            if detail:
                _bounded_card_text(out, cx + 14 * sx, ty + 8 * sy, text_w, card_y + card_h - 12 * sy, detail,
                            size=14 * smin, fill=palette["muted"], spacing=1.35, maximum=8,
                            warnings_out=warnings_out, slide_index=slide_index, field=f"steps[{idx_s + 1}].detail")
    elif layout == "metrics":
        metrics = slide.get("metrics")
        if not isinstance(metrics, list) or not 1 <= len(metrics) <= 6:
            raise ValueError(f"Slide {slide_index} metrics must contain 1 to 6 cards")
        bullets = _str_list(slide.get("bullets"), f"Slide {slide_index} bullets", text_validator, max_items=8)
        top_y, max_y = _chrome(out, width, height, sx, sy, smin, palette, title, subtitle, summary, slide_index, slide_count, warnings_out=warnings_out)
        cols = min(len(metrics), 3)
        rows_cnt = (len(metrics) + cols - 1) // cols
        gap_x, gap_y = 20 * sx, 12 * sy
        card_w = (width - 128 * sx - gap_x * (cols - 1)) / cols
        text_w = card_w - 40 * sx
        bullet_w = width - 152 * sx
        preferred_bullets = _bullets_height(bullets, bullet_w, 17 * smin, smin)
        entries = []
        for idx_m, card in enumerate(metrics):
            if not isinstance(card, dict) or set(card) - {"label", "value", "delta", "note", "icon", "progress", "trend"}:
                raise ValueError(f"Slide {slide_index} metrics[{idx_m + 1}] contains unsupported fields")
            label = _str_field(card.get("label"), f"Slide {slide_index} metrics[{idx_m + 1}].label", text_validator, maximum=128, required=True)
            if "value" not in card or card["value"] is None:
                raise ValueError(f"Slide {slide_index} metrics[{idx_m + 1}].value is required")
            val = _cell_str(card.get("value"), f"Slide {slide_index} metrics[{idx_m + 1}].value", text_validator)
            delta = _str_field(card.get("delta"), f"Slide {slide_index} metrics[{idx_m + 1}].delta", text_validator, maximum=128)
            note = _str_field(card.get("note"), f"Slide {slide_index} metrics[{idx_m + 1}].note", text_validator, maximum=256)
            icon, trend, progress = _metric_options(card, f"Slide {slide_index} metrics[{idx_m + 1}]")
            entries.append((label, val, delta, " · ".join(p for p in (delta, note) if p), icon, trend, progress))
        label_y = (29 if rows_cnt == 1 else 24) * sy
        value_y = label_y + (44 if rows_cnt == 1 else 32) * sy
        detail_y = value_y + (31 if rows_cnt == 1 else 24) * sy
        value_size = (32 if rows_cnt == 1 else 24) * smin
        detail_size = 14 * smin
        row_heights = [
            max((110 if rows_cnt == 1 else 90) * sy, *(
                ((detail_y + 14 * sy + max(0, min(len(_wrap_text(detail, text_w, detail_size)), 2) - 1)
                 * detail_size * 1.25) if detail else (value_y + 18 * sy)) + (16 * sy if progress is not None else 0)
                for _, _, _, detail, _, _, progress in entries[row * cols:(row + 1) * cols]
            ))
            for row in range(rows_cnt)
        ]
        available = max(0, max_y - top_y)
        bullet_separation = 16 * sy if bullets else 0
        # Reserve measured bullet space, but on crowded slides leave enough room to retain KPI values.
        base_cards = rows_cnt * (value_y + 14 * sy) + (rows_cnt - 1) * gap_y
        bullet_budget = min(preferred_bullets, max(0, available - base_cards - bullet_separation))
        inner_available = max(0, available - (rows_cnt - 1) * gap_y - bullet_separation - bullet_budget)
        if sum(row_heights) > inner_available:
            row_floor = min(value_y + 14 * sy, inner_available / rows_cnt)
            wanted_extras = [max(0, row_height - row_floor) for row_height in row_heights]
            spare = max(0, inner_available - row_floor * rows_cnt)
            row_heights = [row_floor + spare * extra / sum(wanted_extras) for extra in wanted_extras]
        cards_h = sum(row_heights) + (rows_cnt - 1) * gap_y
        top_y, _ = _centered_body(top_y, max_y, cards_h + bullet_separation + bullet_budget)
        for idx_m, (label, val, delta, detail, icon, trend, progress) in enumerate(entries):
            r_idx, c_idx = divmod(idx_m, cols)
            cx = 64 * sx + c_idx * (card_w + gap_x)
            cy = top_y + sum(row_heights[:r_idx]) + r_idx * gap_y
            card_h = row_heights[r_idx]
            out.append(f'<rect x="{_fmt(cx)}" y="{_fmt(cy)}" width="{_fmt(card_w)}" height="{_fmt(card_h)}" '
                       f'rx="{_fmt(10 * smin)}" fill="{palette["card"]}" stroke="{palette["border"]}" stroke-width="1"/>')
            fields = (
                ("label", label, label_y, 15 * smin, palette["muted"], 1.2, 1, "bold"),
                ("value", val, value_y, value_size, palette["primary"], 1.15, 1, "bold"),
                ("detail", detail, detail_y, detail_size, palette["accent"] if delta else palette["muted"], 1.25, 2, "normal"),
            )
            if icon:
                draw_icon(out, icon, cx + card_w - 42 * sx, cy + label_y - 16 * smin, 20 * smin, palette["primary"])
            if trend:
                dark = theme == "slate_dark"
                color = {"up": "#6EE7B7" if dark else "#047857",
                         "down": "#FDA4AF" if dark else "#BE123C", "flat": palette["muted"]}[trend]
                draw_glyph(out, TREND_PATHS[trend], cx + card_w - 46 * sx, cy + value_y - 21 * smin, 22 * smin, color)
            if progress is not None and card_h >= value_y + 14 * sy:
                bar_y = cy + card_h - 12 * sy
                for fraction, color in ((1, palette["border"]), (progress, palette["accent"])):
                    if fraction:
                        out.append(f'<rect x="{_fmt(cx + 20 * sx)}" y="{_fmt(bar_y)}" '
                                   f'width="{_fmt(max(0.01, text_w * fraction))}" height="{_fmt(5 * sy)}" '
                                   f'rx="{_fmt(2.5 * smin)}" fill="{color}"/>')
            elif progress is not None and warnings_out is not None:
                warnings_out.append({"slide": slide_index, "field": f"metrics[{idx_m + 1}].progress",
                                     "code": "progress_overflow"})
            for field, content, position, size, fill, spacing, maximum, weight in fields:
                reserve = 28 * sx if (field == "label" and icon) or (field == "value" and trend) else 0
                bottom = cy + card_h - (16 if progress is not None else 7) * sy
                _bounded_card_text(out, cx + 20 * sx, cy + position, text_w - reserve, bottom, content,
                                   size=size, fill=fill, spacing=spacing, maximum=maximum, weight=weight,
                                   warnings_out=warnings_out, slide_index=slide_index, field=f"metrics[{idx_m + 1}].{field}")
        if bullets:
            _render_bullets(out, bullets, 76 * sx, top_y + cards_h + bullet_separation,
                            bullet_w, top_y + cards_h + bullet_separation + bullet_budget,
                            base_size=17 * smin, palette=palette, scale_min=smin,
                            warnings_out=warnings_out, slide_index=slide_index, field="bullets")
    elif layout == "table":
        if not native_objects:
            raise ValueError(f"Slide {slide_index} table layout requires native_objects=true")
        raw_rows = slide.get("rows")
        raw_cols = slide.get("columns", [])
        if not isinstance(raw_rows, list) or not raw_rows or any(not isinstance(r, list) for r in raw_rows):
            raise ValueError(f"Slide {slide_index} rows must be a nonempty list of cell lists")
        if not isinstance(raw_cols, list):
            raise ValueError(f"Slide {slide_index} columns must be a list")
        columns = [_cell_str(c, f"Slide {slide_index} columns[{i}]", text_validator) for i, c in enumerate(raw_cols, 1)]
        rows = [[_cell_str(c, f"Slide {slide_index} rows[{ri}][{ci}]", text_validator) for ci, c in enumerate(row, 1)]
                for ri, row in enumerate(raw_rows, 1)]
        bullets = _str_list(slide.get("bullets"), f"Slide {slide_index} bullets", text_validator, max_items=10)
        top_y, max_y = _chrome(out, width, height, sx, sy, smin, palette, title, subtitle, summary, slide_index, slide_count, warnings_out=warnings_out)
        table_w = (width - 156 * sx) * 0.62 if bullets else (width - 128 * sx)
        table_h = max(120 * min(1, sy), max_y - top_y)
        total_rows = len(rows) + (1 if columns else 0)
        max_cols = max([len(columns)] + [len(r) for r in rows])
        font_size = 15 if total_rows <= 7 and max_cols <= 5 else (13 if total_rows <= 12 and max_cols <= 8 else 11)
        avg_row_h = table_h / total_rows
        avg_col_w = table_w / max(1, max_cols)
        min_row_h = max(font_size * 1.9, 22.0 * smin)
        min_col_w = max(font_size * 4.5, 56.0 * sx)
        if warnings_out is not None and (avg_row_h < min_row_h or avg_col_w < min_col_w):
            warnings_out.append({
                "slide": slide_index,
                "field": "table",
                "code": "table_crowded",
                "rows": total_rows,
                "columns": max_cols,
                "avg_row_height_px": round(avg_row_h, 1),
                "avg_col_width_px": round(avg_col_w, 1),
            })
        table_payload: dict[str, object] = {
            "schema": "ppt-master.semantic-table.v2",
            "x": round(64 * sx, 2),
            "y": round(top_y, 2),
            "width": round(table_w, 2),
            "height": round(table_h, 2),
            "rows": rows,
            "style": {
                "band_row": True,
                "header_fill": palette["primary"],
                "header_text": palette["header_text"],
                "body_fill": palette["card"],
                "body_text": palette["text"],
                "band_fill": palette["band"],
                "border_color": palette["border"],
                "border_width": 1,
                "font_size": font_size,
                "header_font_size": font_size + 1,
                "valign": "middle",
            },
        }
        if columns:
            table_payload["columns"] = columns
        weights = _table_column_weights(columns, rows, max_cols, table_w, font_size)
        if weights is not None:
            table_payload["column_widths"] = weights
        out.append('<g data-pptx-replace-with="table" data-pptx-native-authority="json">'
                   f'<metadata type="application/json">{escape(json.dumps(table_payload, ensure_ascii=False))}</metadata></g>')
        if bullets:
            panel_x = 64 * sx + table_w + 24 * sx
            panel_w = width - 64 * sx - panel_x
            text_w, bullet_size = panel_w - 40 * sx, 16 * smin
            panel_h = min(table_h, max(120 * min(1, sy), 50 * sy + _bullets_height(bullets, text_w, bullet_size, smin)))
            out.append(f'<rect x="{_fmt(panel_x)}" y="{_fmt(top_y)}" width="{_fmt(panel_w)}" '
                       f'height="{_fmt(panel_h)}" rx="{_fmt(12 * smin)}" '
                       f'fill="{palette["card"]}" stroke="{palette["border"]}" stroke-width="1"/>')
            _render_bullets(out, bullets, panel_x + 20 * sx, top_y + 36 * sy, text_w,
                            min(max_y, top_y + panel_h) - 14 * sy,
                            base_size=bullet_size, palette=palette, scale_min=smin,
                            warnings_out=warnings_out, slide_index=slide_index, field="bullets")
    elif layout == "chart":
        if not native_objects:
            raise ValueError(f"Slide {slide_index} chart layout requires native_objects=true")
        chart = slide.get("chart")
        if not isinstance(chart, dict):
            raise ValueError(f"Slide {slide_index} chart must be a JSON object")
        chart_payload = _sanitize_nested_text(chart, f"Slide {slide_index} chart", text_validator)
        assert isinstance(chart_payload, dict)
        bullets = _str_list(slide.get("bullets"), f"Slide {slide_index} bullets", text_validator, max_items=10)
        top_y, max_y = _chrome(out, width, height, sx, sy, smin, palette, title, subtitle, summary, slide_index, slide_count, warnings_out=warnings_out)
        chart_w = (width - 156 * sx) * 0.62 if bullets else (width - 128 * sx)
        chart_payload.setdefault("x", round(64 * sx, 2))
        chart_payload.setdefault("y", round(top_y, 2))
        chart_payload.setdefault("width", round(chart_w, 2))
        chart_payload.setdefault("height", round(max(140 * min(1, sy), max_y - top_y), 2))
        chart_style = dict(chart_payload.get("style")) if isinstance(chart_payload.get("style"), dict) else {}
        chart_style.setdefault("colors", list(THEME_CHART_COLORS[theme]))
        chart_style.setdefault("axis_color", palette["muted"])
        chart_style.setdefault("grid_color", palette["border"])
        chart_type = chart_payload.get("type") or chart_payload.get("chart_type")
        chart_series = chart_payload.get("series")
        if isinstance(chart_type, str) and chart_type.strip().lower() == "pie":
            from svg_to_pptx.native_objects.chart_style_text import apply_pie_text_default

            apply_pie_text_default(chart_payload, chart_style, palette["text"])
        else:
            chart_style.setdefault("text_color", palette["text"])
        if isinstance(chart_series, list) and len(chart_series) >= 2:
            # Native legend defaults to bottom and takes no space over the plot.
            chart_style.setdefault("show_legend", True)
        chart_payload["style"] = chart_style
        out.append('<g data-pptx-replace-with="chart" data-pptx-native-authority="json">'
                   f'<metadata type="application/json">{escape(json.dumps(chart_payload, ensure_ascii=False))}</metadata></g>')
        if bullets:
            panel_x = 64 * sx + chart_w + 24 * sx
            panel_w = width - 64 * sx - panel_x
            out.append(f'<rect x="{_fmt(panel_x)}" y="{_fmt(top_y)}" width="{_fmt(panel_w)}" '
                       f'height="{_fmt(max(120 * min(1, sy), max_y - top_y))}" rx="{_fmt(12 * smin)}" '
                       f'fill="{palette["card"]}" stroke="{palette["border"]}" stroke-width="1"/>')
            _render_bullets(out, bullets, panel_x + 20 * sx, top_y + 36 * sy, panel_w - 40 * sx, max_y - 14 * sy,
                            base_size=16 * smin, palette=palette, scale_min=smin,
                            warnings_out=warnings_out, slide_index=slide_index, field="bullets")
    else:  # image
        image_path = _str_field(slide.get("image_path"), f"Slide {slide_index} image_path", text_validator, maximum=1024, required=True)
        fit = slide.get("fit", "meet")
        if fit not in ("meet", "slice"):
            raise ValueError(f"Slide {slide_index} fit must be 'meet' or 'slice'")
        caption = _str_field(slide.get("caption"), f"Slide {slide_index} caption", text_validator, maximum=512)
        bullets = _str_list(slide.get("bullets"), f"Slide {slide_index} bullets", text_validator, max_items=10)
        top_y, max_y = _chrome(out, width, height, sx, sy, smin, palette, title, subtitle, summary, slide_index, slide_count, warnings_out=warnings_out)
        box_h = max(120 * min(1, sy), max_y - top_y)
        img_box_w = (width - 156 * sx) * 0.60 if bullets else (width - 128 * sx)
        out.append(f'<rect x="{_fmt(64 * sx)}" y="{_fmt(top_y)}" width="{_fmt(img_box_w)}" '
                   f'height="{_fmt(box_h)}" rx="{_fmt(12 * smin)}" fill="{palette["card"]}" stroke="{palette["border"]}" stroke-width="1"/>')
        pad = 14 * smin
        cap_reserve = 32 * sy if caption else 0.0
        img_w = max(40 * min(1, sy), img_box_w - 2 * pad)
        img_h = max(40 * min(1, sy), box_h - 2 * pad - cap_reserve)
        out.append(
            f'<image x="{_fmt(64 * sx + pad)}" y="{_fmt(top_y + pad)}" width="{_fmt(img_w)}" '
            f'height="{_fmt(img_h)}" href="{_esc(image_path)}" preserveAspectRatio="xMidYMid {fit}"/>'
        )
        if caption:
            _text_block(out, 64 * sx + pad, top_y + box_h - 14 * sy, img_w, caption,
                        font_size=13 * smin, fill=palette["muted"], line_height=1.2, max_lines=1,
                        warnings_out=warnings_out, slide_index=slide_index, field="caption")
        if bullets:
            panel_x = 64 * sx + img_box_w + 24 * sx
            panel_w = width - 64 * sx - panel_x
            out.append(f'<rect x="{_fmt(panel_x)}" y="{_fmt(top_y)}" width="{_fmt(panel_w)}" '
                       f'height="{_fmt(box_h)}" rx="{_fmt(12 * smin)}" fill="{palette["card"]}" stroke="{palette["border"]}" stroke-width="1"/>')
            _render_bullets(out, bullets, panel_x + 20 * sx, top_y + 36 * sy, panel_w - 40 * sx, max_y - 14 * sy,
                            base_size=16 * smin, palette=palette, scale_min=smin,
                            warnings_out=warnings_out, slide_index=slide_index, field="bullets")

    out.append("</svg>")
    return "".join(out)
