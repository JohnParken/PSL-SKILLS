"""Built-in, offline SVG line icons and compact metric glyphs."""

from __future__ import annotations


# Paths use a shared 24 px grid. Only these local paths reach the SVG emitter.
ICON_PATHS = {
    "trend": "M3 18 L9 12 L13 15 L21 6 M15 6 H21 V12",
    "shield": "M12 2 L21 6 V12 Q21 18 12 22 Q3 18 3 12 V6 Z M8 12 L11 15 L16 9",
    "target": "M22 12 A10 10 0 1 1 12 2 M17 12 A5 5 0 1 1 12 7 M12 12 L21 3 M17 3 H21 V7",
    "chart": "M3 3 V21 H21 M8 16 V11 M13 16 V6 M18 16 V9",
    "layers": "M2 8 L12 3 L22 8 L12 13 Z M2 12 L12 17 L22 12 M2 16 L12 21 L22 16",
    "users": "M15 7 A4 4 0 1 1 7 7 A4 4 0 1 1 15 7 M3 21 V19 Q3 14 11 14 Q19 14 19 19 V21 M17 4 Q23 7 18 11 M20 15 Q23 16 23 21",
    "check": "M4 12 L9 17 L20 6",
    "spark": "M12 2 L15 9 L22 12 L15 15 L12 22 L9 15 L2 12 L9 9 Z",
    "clock": "M22 12 A10 10 0 1 1 2 12 A10 10 0 1 1 22 12 M12 6 V12 L16 15",
    "flow": "M3 3 H10 V9 H3 Z M14 15 H21 V21 H14 Z M7 9 V18 H14 M11 15 L14 18 L11 21",
    "doc": "M5 2 H14 L20 8 V22 H5 Z M14 2 V8 H20 M8 12 H17 M8 16 H17",
    "flag": "M4 22 V3 H20 L17 8 L20 13 H4",
    "link": "M9 8 L13 4 Q17 0 21 4 Q24 8 20 12 L16 16 M8 8 L4 12 Q0 16 4 20 Q8 24 12 20 L16 16 M8 16 L16 8",
    "grid": "M3 3 H21 V21 H3 Z M3 12 H21 M12 3 V21",
    "filter": "M2 4 H22 L15 13 V19 L9 22 V13 Z",
    "bolt": "M14 2 L4 14 H11 L10 22 L20 10 H13 Z",
}

TREND_PATHS = {
    "up": "M5 17 L19 5 M11 5 H19 V13",
    "down": "M5 7 L19 19 M11 19 H19 V11",
    "flat": "M4 12 H20 M14 6 L20 12 L14 18",
}


def icon_name(value: object, label: str) -> str:
    if not isinstance(value, str) or value not in ICON_PATHS:
        raise ValueError(f"{label} must be one of: {', '.join(sorted(ICON_PATHS))}")
    return value


def draw_glyph(out, path, x, y, size, color):
    out.append(
        f'<path d="{path}" transform="translate({x:.2f} {y:.2f}) scale({size / 24:.6f})" '
        f'fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
    )


def draw_icon(out, icon, x, y, size, color):
    draw_glyph(out, ICON_PATHS[icon], x, y, size, color)
