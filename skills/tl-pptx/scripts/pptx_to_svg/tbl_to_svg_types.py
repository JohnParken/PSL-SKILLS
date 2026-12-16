"""Shared definitions for tbl_to_svg and its implementation modules."""

# Upstream MIT, Hugo He 2025-2026.
from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree as ET
from .emu_units import NS, ooxml_bool


@dataclass
class TableResult:
    """Composite render output, replacement metadata, and effect diagnostics."""

    svg: str = ""
    defs: list[str] = None
    native_payload: dict[str, Any] | None = None
    native_status: str | None = None
    effect_reason: str | None = None

    def __post_init__(self) -> None:
        if self.defs is None:
            self.defs = []


@dataclass(frozen=True)
class _TableStyleContext:
    """Small, best-effort view of the table style regions we render."""

    style: ET.Element | None
    table_properties: ET.Element | None

    def regions_for_row(self, row_index: int) -> tuple[tuple[str, ET.Element], ...]:
        if self.style is None:
            return ()

        names: list[str] = []
        first_row = bool(
            self.table_properties is not None
            and ooxml_bool(self.table_properties.get("firstRow"))
        )
        if first_row and row_index == 0:
            names.append("firstRow")
        elif (
            self.table_properties is not None
            and ooxml_bool(self.table_properties.get("bandRow"))
        ):
            band_index = row_index - (1 if first_row else 0)
            names.append("band1H" if band_index % 2 == 0 else "band2H")
        names.append("wholeTbl")

        regions: list[tuple[str, ET.Element]] = []
        for name in names:
            region = self.style.find(f"a:{name}", NS)
            if region is not None:
                regions.append((name, region))
        return tuple(regions)


@dataclass
class _CellSlot:
    """Per-grid-position resolution of <a:tc> attributes."""

    element: ET.Element
    col_span: int = 1
    row_span: int = 1
    is_dropped: bool = False  # True for h/vMerge slaves: don't paint anything
