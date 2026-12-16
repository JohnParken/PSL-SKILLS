"""Shared definitions for converter and its implementation modules."""

# Upstream MIT, Hugo He 2025-2026.
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from pptx_embedded_fonts import EmbeddedFontBundle
from pptx_workspace import PackageResourceInventory
from .import_diagnostics import ImportDiagnostic
from .notes_import import ImportedSpeakerNote


@dataclass
class ConvertOptions:
    """Convert behavior knobs.

    images_subdir: where to write image files relative to output_dir. SVG image
        href will use './<images_subdir>/<filename>'.
    sound_subdir: where to write transition/object cue audio relative to
        output_dir. New workspaces use ``sounds``.
    embed_images: when True, base64-encode images inline instead of writing
        files. Default False (matches svg_to_pptx default of external images).
    keep_hidden: include shapes marked hidden="1". Default False.
    inheritance_mode: how to render master/layout shapes per slide SVG.
        - "both" (default): emit both views — layered under svg/ for template
          designers (master/layout/slide as separate files) and flat under
          svg-flat/ for previewers (each slide self-contained). Costs roughly
          1.3-1.5× converter time and ~1.6-2× disk vs. either single mode.
        - "layered": skip inherited shapes inside the slide. The orchestrator
          renders every master and layout to its own SVG, plus
          svg/inheritance.json describing the reuse graph. Optimised for
          template authors who need to see "what is shared vs. unique".
        - "flat": inline the inherited shapes visible under the source
          ``showMasterSp`` flags for preview pages and screenshot pipelines.
    strict: stop on the first unsupported or malformed source construct.
        Default False keeps usable content and records structured diagnostics.
    roundtrip: create the fixed semantic workspace and source-preserving
        package contracts used by the editable ``authoring-svg-flat/`` route.
    """

    images_subdir: str = "images"
    sound_subdir: str = "sounds"
    embed_images: bool = False
    keep_hidden: bool = False
    inheritance_mode: str = "both"
    asset_name_map: dict[str, str] = field(default_factory=dict)
    strict: bool = False
    roundtrip: bool = False


@dataclass
class PartArtifact:
    """Result of converting a master or layout part to SVG (layered mode only)."""

    role: str  # "master" | "layout"
    part_path: str  # OOXML part path, e.g. "ppt/slideLayouts/slideLayout3.xml"
    filename: str  # output svg filename, e.g. "layout_03_title.xml.svg"
    svg: str
    media_files: dict[str, bytes] = field(default_factory=dict)
    parent_master_part_path: str | None = None
    theme_part_path: str | None = None
    show_master_shapes: bool = True


@dataclass
class SlideArtifact:
    """Result of converting a single slide."""

    index: int  # 1-based
    svg: str
    media_files: dict[str, bytes] = field(default_factory=dict)
    layout_part_path: str | None = None
    master_part_path: str | None = None
    show_inherited_shapes: bool = True


@dataclass
class ConvertResult:
    """Result of converting an entire .pptx.

    ``slides`` holds the layered/primary view (or, in pure flat mode, the flat
    view). ``flat_slides`` is populated only in ``"both"`` mode and contains
    self-contained renderings of every slide; callers that don't care about
    the flat view can ignore it.
    """

    slides: list[SlideArtifact] = field(default_factory=list)
    canvas_px: tuple[float, float] = (1280.0, 720.0)
    theme_colors: dict[str, str] = field(default_factory=dict)
    theme_fonts: dict[str, str] = field(default_factory=dict)
    theme_xml: bytes | None = None
    embedded_fonts: EmbeddedFontBundle | None = None
    resource_inventory: PackageResourceInventory = field(
        default_factory=PackageResourceInventory
    )
    speaker_notes: tuple[ImportedSpeakerNote, ...] = ()
    native_structure: dict[str, object] | None = None
    source_pptx_path: Path | None = None
    layouts: list[PartArtifact] = field(default_factory=list)
    masters: list[PartArtifact] = field(default_factory=list)
    flat_slides: list[SlideArtifact] = field(default_factory=list)
    master_themes: dict[str, dict[str, object]] = field(default_factory=dict)
    diagnostics: list[ImportDiagnostic] = field(default_factory=list)
    animation_config: dict[str, object] = field(
        default_factory=lambda: {
            "version": 1,
            "defaults": {
                "transition": {
                    "effect": "none",
                    "duration": 0.0,
                },
            },
            "slides": {},
        }
    )
    animation_media_files: dict[str, bytes] = field(default_factory=dict)
    source_file: str = ""
    strict: bool = False
