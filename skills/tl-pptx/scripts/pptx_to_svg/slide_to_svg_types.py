"""Shared definitions for slide_to_svg and its implementation modules."""

# Upstream MIT, Hugo He 2025-2026.
from __future__ import annotations

from dataclasses import dataclass, field
from .color_resolver import ColorPalette
from .fill_to_svg import FillResult
from .import_diagnostics import ImportDiagnostic, append_diagnostic
from .ooxml_loader import OoxmlPackage, PartRef
from .shape_walker import ShapeNode


@dataclass
class AssemblyContext:
    """Per-slide accumulator for unique IDs + media + defs."""

    palette: ColorPalette | None
    pkg: OoxmlPackage
    slide_part: PartRef
    theme: PartRef | None = None
    slide_number: int | None = None
    theme_fonts: dict[str, str] = field(default_factory=dict)
    media_subdir: str = "images"
    embed_images: bool = False
    keep_hidden: bool = False
    strict: bool = False
    group_id_prefix: str = ""
    render_graphic_previews: bool = True
    preserve_placeholder_inheritance: bool = False
    asset_name_map: dict[str, str] = field(default_factory=dict)
    diagnostics: list[ImportDiagnostic] = field(default_factory=list)
    source_slide_index: int | None = None
    current_node: ShapeNode | None = None

    # Sequence counters (single-element lists so handlers can mutate)
    grad_seq: list[int] = field(default_factory=lambda: [0])
    marker_seq: list[int] = field(default_factory=lambda: [0])
    filter_seq: list[int] = field(default_factory=lambda: [0])
    shape_seq: list[int] = field(default_factory=lambda: [0])
    clip_seq: list[int] = field(default_factory=lambda: [0])

    # Accumulated outputs
    defs: list[str] = field(default_factory=list)
    media: dict[str, bytes] = field(default_factory=dict)
    group_fills: list[FillResult | None] = field(default_factory=list)

    def bind_palette(self) -> None:
        """Route tolerant color diagnostics through the current object context."""
        if self.palette is None:
            return
        self.palette.strict = self.strict
        self.palette.diagnostic_sink = self._diagnose_color

    def diagnose(
        self,
        code: str,
        message: str,
        fallback: str,
        *,
        node: ShapeNode | None = None,
    ) -> None:
        """Record one recoverable source-contract violation."""
        source_node = node or self.current_node
        append_diagnostic(
            self.diagnostics,
            ImportDiagnostic(
                code=code,
                message=message,
                fallback=fallback,
                part_path=self.slide_part.path,
                slide_index=self.source_slide_index,
                shape_id=source_node.spid if source_node is not None else "",
                shape_name=source_node.name if source_node is not None else "",
                shape_kind=source_node.kind if source_node is not None else "",
            ),
        )

    def _diagnose_color(self, code: str, message: str, fallback: str) -> None:
        self.diagnose(code, message, fallback)
