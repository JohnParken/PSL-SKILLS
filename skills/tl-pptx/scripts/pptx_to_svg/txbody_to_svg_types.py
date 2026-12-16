"""Shared definitions for txbody_to_svg and its implementation modules."""

# Upstream MIT, Hugo He 2025-2026.
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable
from xml.etree import ElementTree as ET
from .formula_import import FormulaImport


# Default font size = 1800 (= 18 pt = 24 px). Spec is actually 1800 (18pt).
DEFAULT_FONT_SIZE_PX = 24.0
DEFAULT_LINE_HEIGHT_RATIO = 1.2  # leading multiplier
DEFAULT_FILL_HEX = "#000000"


@dataclass
class TextRun:
    """A single run with resolved style + text."""

    text: str
    font_size_px: float
    font_family: str  # full font-family stack (latin, ea fallback joined)
    fill: str
    fill_opacity: float = 1.0
    defs: list[str] = field(default_factory=list)
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strikethrough: bool = False
    letter_spacing_px: float = 0.0
    is_break: bool = False  # marks an a:br within a paragraph
    hyperlink_href: str | None = None
    formula_latex: str | None = None
    font_faces: dict[str, str] = field(default_factory=dict)
    baseline_shifted: bool = False


HyperlinkResolver = Callable[[str, str], str | None]


InlineFormulaResolver = Callable[[ET.Element], tuple[FormulaImport | None, str]]


TextDiagnosticSink = Callable[[str, str, str], None]


@dataclass
class TextParagraph:
    """One <a:p>: a list of runs sharing alignment + level."""

    runs: list[TextRun] = field(default_factory=list)
    align: str = "l"  # l / ctr / r / just / dist
    level: int = 0
    indent_px: float = 0.0
    margin_left_px: float = 0.0
    line_height_ratio: float = DEFAULT_LINE_HEIGHT_RATIO
    line_spacing_px: float | None = None
    space_before_px: float = 0.0
    space_after_px: float = 0.0
    empty_line_font_size_px: float = DEFAULT_FONT_SIZE_PX
    bullet_prefix: str = ""  # rendered prefix like '• ' or '1. '
    bullet_fill: str | None = None
    bullet_fill_opacity: float = 1.0


@dataclass
class TextResult:
    """Resolved text body ready for SVG emission.

    `svg` is one or more <text> elements, already absolutely positioned
    inside the slide coordinate system. `defs` holds text gradient fills.
    `frame` carries the source box used by separately positioned vertical text.
    """

    svg: str = ""
    defs: list[str] = field(default_factory=list)
    contains_inline_formula: bool = False
    frame: tuple[float, float, float, float] | None = None
