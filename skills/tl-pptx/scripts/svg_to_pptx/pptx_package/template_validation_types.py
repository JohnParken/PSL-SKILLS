"""Shared definitions for template_validation and its implementation modules."""

# Upstream MIT, Hugo He 2025-2026.
from __future__ import annotations

import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree as ET


PRESENTATION_COLLECTION_ID_MIN = 1 << 31


@dataclass(frozen=True)
class _Relationship:
    rel_id: str
    rel_type: str
    target: str
    target_mode: str | None


@dataclass(frozen=True)
class _Placeholder:
    shape: ET.Element
    placeholder_type: str
    raw_type: str | None
    idx: int
    raw_idx: int | None


class _PackageReader:
    """Cache package XML while accumulating deterministic read-back errors."""

    def __init__(self, package: zipfile.ZipFile, errors: list[str]) -> None:
        self.package = package
        self.errors = errors
        self.names = frozenset(package.namelist())
        self._xml_cache: dict[str, ET.Element | None] = {}
        self._rels_cache: dict[str, tuple[_Relationship, ...]] = {}

    def xml(self, part: str) -> ET.Element | None:
        if part in self._xml_cache:
            return self._xml_cache[part]
        if part not in self.names:
            self.errors.append(f"missing package part {part}")
            self._xml_cache[part] = None
            return None
        try:
            root = ET.fromstring(self.package.read(part))
        except (KeyError, ET.ParseError) as exc:
            self.errors.append(f"{part} is not valid XML: {exc}")
            root = None
        self._xml_cache[part] = root
        return root

    def relationships(self, source_part: str) -> tuple[_Relationship, ...]:
        if source_part in self._rels_cache:
            return self._rels_cache[source_part]
        from .template_validation import _relationships_part_for

        rels_part = _relationships_part_for(source_part)
        root = self.xml(rels_part)
        relationships: list[_Relationship] = []
        seen_ids: set[str] = set()
        if root is not None:
            for elem in root:
                attrs = {
                    key.rsplit("}", 1)[-1]: value
                    for key, value in elem.attrib.items()
                }
                rel_id = attrs.get("Id", "")
                rel_type = attrs.get("Type", "")
                target = attrs.get("Target", "")
                if not rel_id or not rel_type or not target:
                    self.errors.append(
                        f"{rels_part} contains a relationship without Id, Type, or Target"
                    )
                    continue
                if rel_id in seen_ids:
                    self.errors.append(f"{rels_part} repeats relationship id {rel_id}")
                    continue
                seen_ids.add(rel_id)
                relationships.append(_Relationship(
                    rel_id=rel_id,
                    rel_type=rel_type,
                    target=target,
                    target_mode=attrs.get("TargetMode"),
                ))
        result = tuple(relationships)
        self._rels_cache[source_part] = result
        return result
