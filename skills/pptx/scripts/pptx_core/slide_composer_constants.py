"""Static layout constants and formatting helpers for the slide composer."""

from __future__ import annotations

from xml.sax.saxutils import escape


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
