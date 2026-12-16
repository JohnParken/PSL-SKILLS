"""Shared definitions for normalized_chart_svg and its implementation modules."""

# Upstream MIT, Hugo He 2025-2026.
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SeriesVisualStyle:
    """Resolved paint used only by the normalized SVG fallback."""

    fill: str | None
    fill_opacity: float = 1.0
    stroke: str | None = None
    stroke_opacity: float = 1.0
    stroke_width: float = 1.5
    line_cap: str = "round"
    marker_fill: str | None = None
    marker_fill_opacity: float = 1.0
    marker_stroke: str | None = None
    marker_stroke_opacity: float = 1.0
    marker_stroke_width: float = 1.0
    marker_size: float = 5.0


@dataclass(frozen=True)
class _Rect:
    x: float
    y: float
    w: float
    h: float
