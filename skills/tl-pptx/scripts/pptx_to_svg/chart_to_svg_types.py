"""Shared definitions for chart_to_svg and its implementation modules."""

# Upstream MIT, Hugo He 2025-2026.
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class ChartResult:
    """Native chart marker payload or a transparent unsupported status."""

    native_payload: dict[str, Any] | None = None
    native_status: str | None = None
    normalized_svg: str | None = None


@dataclass(frozen=True)
class _LinePaint:
    color: str | None
    opacity: float
    width: float
    cap: str
    visible: bool
    automatic: bool


@dataclass(frozen=True)
class _ShapePaint:
    fill: str | None
    fill_opacity: float
    fill_explicit: bool
    line: _LinePaint | None


@dataclass(frozen=True)
class _MarkerPaint:
    symbol: str | None
    size: float
    shape: _ShapePaint
