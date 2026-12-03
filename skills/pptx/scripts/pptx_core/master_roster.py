"""Resolve slide and notes master references for the bounded PPTX reader."""

from __future__ import annotations

from .validation import P_NS, R_NS, REL_BASE, ValidationError, _Package, _find_relationship, _integer, _typed_root


def read_master_roster(
    package: _Package, main_name: str, *, allow_office_compat: bool, diagnostics: list,
) -> tuple[set[str], set[str]]:
    """Resolve presentation masters from their rosters and validated relationships."""
    root = package.xml[main_name]
    relationships = package.relationships.get(main_name, {})
    rosters = root.findall("{" + P_NS + "}sldMasterIdLst")
    if len(rosters) != 1 or not list(rosters[0]):
        raise ValidationError("PPTX: presentation must contain a nonempty slide master roster")
    identifiers: set[int] = set()
    master_targets: set[str] = set()
    for entry in rosters[0]:
        if entry.tag != "{" + P_NS + "}sldMasterId":
            raise ValidationError("PPTX: invalid slide master roster entry")
        identifier = _integer(entry.get("id", ""), 2147483648, 4294967295, "slide master ID")
        relation = relationships.get(entry.get("{" + R_NS + "}id", ""))
        if identifier in identifiers or relation is None or relation.external or relation.kind != REL_BASE + "slideMaster":
            raise ValidationError("PPTX: duplicate master ID or invalid master relationship")
        identifiers.add(identifier)
        if relation.target in master_targets:
            raise ValidationError("PPTX: slide master roster reuses the same part")
        master_targets.add(relation.target)
        _typed_root(package, relation.target, "sldMaster", "presentationml.slideMaster+xml",
                    allow_office_compat=allow_office_compat, diagnostics=diagnostics)
        _find_relationship(package, relation.target, REL_BASE + "theme")
    note_rosters = root.findall("{" + P_NS + "}notesMasterIdLst")
    if len(note_rosters) > 1:
        raise ValidationError("PPTX: duplicate notes master roster")
    note_targets: set[str] = set()
    for entry in list(note_rosters[0]) if note_rosters else []:
        if entry.tag != "{" + P_NS + "}notesMasterId":
            raise ValidationError("PPTX: invalid notes master roster entry")
        relation = relationships.get(entry.get("{" + R_NS + "}id", ""))
        if relation is None or relation.external or relation.kind != REL_BASE + "notesMaster" or relation.target in note_targets:
            raise ValidationError("PPTX: invalid or duplicate notes master relationship")
        note_targets.add(relation.target)
    if not note_rosters and allow_office_compat:
        relation = _find_relationship(package, main_name, REL_BASE + "notesMaster", required=False)
        if relation is not None:
            note_targets.add(relation.target)
            diagnostics.append({"code": "notes_master_roster_missing", "scope": "presentation", "count": 1})
    for target in note_targets:
        _typed_root(package, target, "notesMaster", "presentationml.notesMaster+xml",
                    allow_office_compat=allow_office_compat, diagnostics=diagnostics)
        _find_relationship(package, target, REL_BASE + "theme")
    return master_targets, note_targets
