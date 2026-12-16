"""Shared definitions for builder and its implementation modules."""

# Upstream MIT, Hugo He 2025-2026.
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET
from .template_structure_types import TemplateSlideSpec


SLIDE_LAYOUT_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"
)
NOTES_SLIDE_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
)
THEME_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.theme+xml"


@dataclass(frozen=True)
class PptxStructureContext:
    """Resolved base package structure reused when slide XML is regenerated."""

    slide_layout_targets: dict[int, str]
    slide_master_parts: dict[int, str]

    def slide_layout_target(self, slide_num: int) -> str:
        """Return the slide layout target for a generated slide."""
        try:
            return self.slide_layout_targets[slide_num]
        except KeyError as exc:
            raise RuntimeError(
                f"Missing slide layout relationship for generated slide {slide_num}"
            ) from exc

    def slide_master_part(self, slide_num: int) -> str:
        """Return the slide master package part for a generated slide."""
        try:
            return self.slide_master_parts[slide_num]
        except KeyError as exc:
            raise RuntimeError(
                f"Missing slide master relationship for generated slide {slide_num}"
            ) from exc


@dataclass(frozen=True)
class RoundtripSlidePatch:
    """One authoring slide overlay applied onto its preserved source part."""

    source_ref_ids: frozenset[str]
    edited_ref_ids: frozenset[str]
    deleted_ref_ids: frozenset[str]
    visual_changed: bool
    authoring_visual_changed: bool
    motion_changed: bool
    transition_changed: bool
    transition_replaced: bool
    animation_changed: bool
    notes_changed: bool
    advance_changed: bool = False
    # Shared with this page's authoring-report document.
    warnings: list[dict[str, Any]] | None = None


@dataclass(frozen=True)
class _NotesMasterReference:
    """Notes master selected for one generated notes slide."""

    package_part: str
    created_theme_part: str | None = None


@dataclass
class _TemplateRuntimeSlide:
    """Parsed slide package state used by explicit Layout structure export."""

    spec: TemplateSlideSpec
    slide_path: Path
    rels_path: Path
    tree: ET.ElementTree
    root: ET.Element
    rels: dict[str, dict[str, str]]
    shapes: dict[str, ET.Element]
    shape_ids_by_svg_id: dict[str, list[str]]
_NOTES_MASTER_CONTENT_TYPE = (
    'application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml'
)
