"""Shared definitions for svg_authoring_view and its implementation modules."""

# Upstream MIT, Hugo He 2025-2026.
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SourceReference:
    source_ref: str
    source_path: tuple[int, ...]
    initial_authoring_subtree_sha256: str | None = None
    representation: str = "inline"
    proxy_asset: Path | None = None
    proxy_asset_sha256: str | None = None

    def as_dict(self, output_dir: Path) -> dict[str, object]:
        payload: dict[str, object] = {
            "source_path": list(self.source_path),
            "initial_authoring_subtree_sha256": self.initial_authoring_subtree_sha256,
            "representation": self.representation,
        }
        if self.representation == "source-proxy":
            if self.proxy_asset is None or self.proxy_asset_sha256 is None:
                raise ValueError(
                    f"Source proxy {self.source_ref} has no immutable asset record"
                )
            from svg_authoring_view import _portable_path

            payload["proxy_asset"] = _portable_path(self.proxy_asset, output_dir)
            payload["proxy_asset_sha256"] = self.proxy_asset_sha256
        return payload


@dataclass
class ProjectionStats:
    txbody_metadata: int = 0
    hidden_geometry_carriers: int = 0
    geometry_preview_wrappers: int = 0
    geometry_detail_markers: int = 0
    compatibility_normalizations: int = 0
    asset_references_rewritten: int = 0
    coordinate_attributes_compacted: int = 0
    style_declarations_compacted: int = 0
    inherited_text_attributes_compacted: int = 0
    single_tspans_collapsed: int = 0
    source_object_proxies: int = 0
    source_object_proxy_bytes: int = 0
    semantic_shapes: int = 0
    semantic_tables: int = 0
    semantic_table_preview_bytes: int = 0
    unused_definitions_pruned: int = 0
    source_attributes: Counter[str] = field(default_factory=Counter)

    def as_dict(self) -> dict[str, object]:
        return {
            "txbody_metadata": self.txbody_metadata,
            "hidden_geometry_carriers": self.hidden_geometry_carriers,
            "geometry_preview_wrappers": self.geometry_preview_wrappers,
            "geometry_detail_markers": self.geometry_detail_markers,
            "compatibility_normalizations": self.compatibility_normalizations,
            "source_attributes": dict(sorted(self.source_attributes.items())),
            "asset_references_rewritten": self.asset_references_rewritten,
            "coordinate_attributes_compacted": self.coordinate_attributes_compacted,
            "style_declarations_compacted": self.style_declarations_compacted,
            "inherited_text_attributes_compacted": (
                self.inherited_text_attributes_compacted
            ),
            "single_tspans_collapsed": self.single_tspans_collapsed,
            "source_object_proxies": self.source_object_proxies,
            "source_object_proxy_bytes": self.source_object_proxy_bytes,
            "semantic_shapes": self.semantic_shapes,
            "semantic_tables": self.semantic_tables,
            "semantic_table_preview_bytes": self.semantic_table_preview_bytes,
            "unused_definitions_pruned": self.unused_definitions_pruned,
        }

    def merge(self, other: "ProjectionStats") -> None:
        self.txbody_metadata += other.txbody_metadata
        self.hidden_geometry_carriers += other.hidden_geometry_carriers
        self.geometry_preview_wrappers += other.geometry_preview_wrappers
        self.geometry_detail_markers += other.geometry_detail_markers
        self.compatibility_normalizations += other.compatibility_normalizations
        self.asset_references_rewritten += other.asset_references_rewritten
        self.coordinate_attributes_compacted += (
            other.coordinate_attributes_compacted
        )
        self.style_declarations_compacted += other.style_declarations_compacted
        self.inherited_text_attributes_compacted += (
            other.inherited_text_attributes_compacted
        )
        self.single_tspans_collapsed += other.single_tspans_collapsed
        self.source_object_proxies += other.source_object_proxies
        self.source_object_proxy_bytes += other.source_object_proxy_bytes
        self.semantic_shapes += other.semantic_shapes
        self.semantic_tables += other.semantic_tables
        self.semantic_table_preview_bytes += other.semantic_table_preview_bytes
        self.unused_definitions_pruned += other.unused_definitions_pruned
        self.source_attributes.update(other.source_attributes)


@dataclass
class ProjectionReport:
    source: Path
    output: Path
    original_bytes: int
    projected_bytes: int
    stats: ProjectionStats
    source_sha256: str
    initial_authoring_sha256: str
    source_references: list[SourceReference]

    def as_dict(self) -> dict[str, object]:
        saved = self.original_bytes - self.projected_bytes
        reduction = (saved / self.original_bytes * 100) if self.original_bytes else 0.0
        return {
            "source": str(self.source),
            "output": str(self.output),
            "original_bytes": self.original_bytes,
            "projected_bytes": self.projected_bytes,
            "bytes_saved": saved,
            "reduction_percent": round(reduction, 2),
            "source_sha256": self.source_sha256,
            "initial_authoring_sha256": self.initial_authoring_sha256,
            "source_ref_count": len(self.source_references),
            "removed": self.stats.as_dict(),
        }
