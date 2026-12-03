"""Read and structurally validate bounded, transitional PPTX packages.

This is an independent package reader, not an OOXML schema validator or a
PowerPoint renderer. It never extracts files, follows links, or rewrites input.
"""

from __future__ import annotations

import io
import posixpath
import re
import stat
import zipfile
import zlib
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterator
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from .images import ImageValidationError, inspect_image
from .content import ContentReader
from .office_compat import (
    COMPAT_HINT, CORE_REF_TAGS, CUSTOM_XML, OFFICE_EMBEDDED_FONT_TYPES, OFFICE_PASSIVE_MEDIA_TYPES,
    PRINTER, THUMBNAIL, allowed_metadata_target, is_external_media_rel, is_isolatable_xml_part,
    is_passive_av_media, jpeg_thumbnail_has_bounded_padding, metadata_role, passive_office_hyperlink,
    png_trailing_zero_padding, record_compat_diag,
)
from .xml_validation import (
    A_NS, CHART_NS, CHARTEX_NS, ID_RE, MATH_NS, MC_NS, P_NS,
    SecurityValidationError, ValidationError, XmlParseError, _alternate_content_branch, _semantic_elements, safe_xml,
)


MAX_ZIP_BYTES = 128 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_MEMBER_BYTES = 64 * 1024 * 1024
MAX_ENTRIES = 5000
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_R_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
DGM_NS = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
REL_BASE = R_NS + "/"
TYPE_BASE = "application/vnd.openxmlformats-officedocument."
DIAGRAM_DATA_TYPE = TYPE_BASE + "drawingml.diagramData+xml"
PRESENTATION_TYPE = TYPE_BASE + "presentationml.presentation.main+xml"
WORKBOOK_TYPE = TYPE_BASE + "spreadsheetml.sheet.main+xml"
XLSX_TYPE = TYPE_BASE + "spreadsheetml.sheet"
REL_TYPE = "application/vnd.openxmlformats-package.relationships+xml"
CORE_REL = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
XML_REFERENCE_ATTRIBUTES = frozenset("{" + R_NS + "}" + name for name in ("id", "embed", "link"))
IMAGE_FORMATS = {"image/png": "png", "image/jpeg": "jpg"}
UNSUPPORTED_RELATIONSHIPS = frozenset({"vbaProject", "control", "activeXControl", "activeXControlBinary"})
KNOWN_RELATIONSHIP_TARGETS = {
    REL_BASE + "slide": ("{" + P_NS + "}sld", TYPE_BASE + "presentationml.slide+xml"),
    REL_BASE + "slideLayout": ("{" + P_NS + "}sldLayout", TYPE_BASE + "presentationml.slideLayout+xml"),
    REL_BASE + "slideMaster": ("{" + P_NS + "}sldMaster", TYPE_BASE + "presentationml.slideMaster+xml"),
    REL_BASE + "notesSlide": ("{" + P_NS + "}notes", TYPE_BASE + "presentationml.notesSlide+xml"),
    REL_BASE + "notesMaster": ("{" + P_NS + "}notesMaster", TYPE_BASE + "presentationml.notesMaster+xml"),
    REL_BASE + "theme": ("{" + A_NS + "}theme", TYPE_BASE + "theme+xml"),
    REL_BASE + "tableStyles": ("{" + A_NS + "}tblStyleLst", TYPE_BASE + "presentationml.tableStyles+xml"),
    REL_BASE + "chart": ("{" + CHART_NS + "}chartSpace", TYPE_BASE + "drawingml.chart+xml"),
    "http://schemas.microsoft.com/office/2014/relationships/chartEx": (
        "{" + CHARTEX_NS + "}chartSpace", "application/vnd.ms-office.chartex+xml",
    ),
}


@dataclass
class _Budget:
    entries: int = 0
    uncompressed: int = 0

    def consume(self, entry_count: int, byte_count: int) -> None:
        self.entries += entry_count
        self.uncompressed += byte_count
        if self.entries > MAX_ENTRIES or self.uncompressed > MAX_UNCOMPRESSED_BYTES:
            raise SecurityValidationError("Package and embedded workbooks exceed the shared resource budget")


@dataclass(frozen=True)
class _Relationship:
    kind: str
    target: str
    external: bool


@dataclass
class _Package:
    label: str
    parts: dict[str, bytes]
    types: dict[str, str] = field(default_factory=dict)
    xml: dict[str, ET.Element] = field(default_factory=dict)
    relationships: dict[str, dict[str, _Relationship]] = field(default_factory=dict)
    understood_choices: set[ET.Element] = field(default_factory=set)
    skipped_media: set[str] = field(default_factory=set)
    skipped_embeddings: set[str] = field(default_factory=set)
    corrupt_xml_parts: set[str] = field(default_factory=set)
    ignored_metadata: dict[str, str] = field(default_factory=dict)


def _member_name(name: str, *, directory: bool = False) -> str:
    candidate = name[:-1] if directory and name.endswith("/") else name
    if (
        not candidate
        or candidate.startswith("/")
        or any(character in candidate for character in ("\\", ":", "?", "#", "%"))
        or any(ord(character) < 32 or ord(character) == 127 for character in candidate)
        or any(segment in ("", ".", "..") for segment in candidate.split("/"))
    ):
        raise SecurityValidationError("Package contains an unsafe or ambiguous member name")
    return candidate


def _read_zip(data: bytes, label: str, budget: _Budget) -> dict[str, bytes]:
    if not isinstance(data, bytes) or not data.startswith(b"PK\x03\x04") or len(data) > MAX_ZIP_BYTES:
        raise ValidationError(f"{label}: expected a ZIP package no larger than 128 MiB")
    parts: dict[str, bytes] = {}
    names: set[str] = set()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            budget.consume(len(members), sum(item.file_size for item in members))
            for member in members:
                is_directory = member.is_dir()
                name = _member_name(member.filename, directory=is_directory)
                if member.filename != member.orig_filename or name.casefold() in names:
                    raise SecurityValidationError(f"{label}: duplicate or noncanonical ZIP member")
                names.add(name.casefold())
                if member.flag_bits & (1 | 64):
                    raise SecurityValidationError(f"{label}: encrypted ZIP members are unsupported")
                if member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise ValidationError(f"{label}: only stored and deflated ZIP members are supported")
                mode = stat.S_IFMT(member.external_attr >> 16)
                expected_mode = stat.S_IFDIR if is_directory else stat.S_IFREG
                if mode not in (0, expected_mode):
                    raise SecurityValidationError(f"{label}: links and special ZIP members are unsupported")
                if member.file_size > MAX_MEMBER_BYTES or (is_directory and member.file_size):
                    raise SecurityValidationError(f"{label}: oversized or nonempty directory member")
                if not 0 <= member.header_offset < len(data):
                    raise SecurityValidationError(f"{label}: invalid ZIP member offset")
                payload = archive.read(member)
                if len(payload) != member.file_size:
                    raise SecurityValidationError(f"{label}: ZIP member size mismatch")
                if not is_directory:
                    parts[name] = payload
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, RuntimeError, NotImplementedError, zlib.error) as error:
        raise ValidationError(f"{label}: corrupt or unsupported ZIP data") from error
    if "[Content_Types].xml" not in parts or "_rels/.rels" not in parts:
        raise ValidationError(f"{label}: package content types or root relationships are missing")
    return parts


def _uri_path(value: str, label: str) -> str:
    if not value or any(ord(character) < 32 or ord(character) == 127 for character in value) or "\\" in value:
        raise ValidationError(f"{label}: invalid internal part URI")
    try:
        parsed = urlsplit(value)
    except ValueError as error:
        raise ValidationError(f"{label}: invalid internal part URI") from error
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or re.search(r"%(?:2f|5c)", value, flags=re.IGNORECASE):
        raise ValidationError(f"{label}: internal part URI must stay within the package")
    try:
        return unquote(parsed.path, encoding="utf-8", errors="strict")
    except UnicodeDecodeError as error:
        raise ValidationError(f"{label}: invalid URI encoding") from error


def _load_content_types(package: _Package, *, allow_office_compat: bool = False, diagnostics: list | None = None) -> None:
    root = safe_xml(package.parts["[Content_Types].xml"], package.label + " content types")
    package.xml["[Content_Types].xml"] = root
    if root.tag != "{" + CT_NS + "}Types":
        raise ValidationError(f"{package.label}: invalid content types root")
    defaults: dict[str, str] = {}
    overrides: dict[str, str] = {}
    for entry in root:
        content_type = entry.get("ContentType", "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+\-/]+", content_type) or "/" not in content_type:
            raise ValidationError(f"{package.label}: invalid content type")
        if "macroenabled" in content_type.casefold() or "vba" in content_type.casefold() or "activex" in content_type.casefold():
            raise SecurityValidationError(f"{package.label}: macro and ActiveX content is unsupported")
        if entry.tag == "{" + CT_NS + "}Default":
            extension = entry.get("Extension", "").casefold()
            if not re.fullmatch(r"[a-z0-9]+", extension) or extension in defaults:
                raise ValidationError(f"{package.label}: duplicate or invalid default content type")
            defaults[extension] = content_type
        elif entry.tag == "{" + CT_NS + "}Override":
            raw_name = entry.get("PartName", "")
            if not raw_name.startswith("/"):
                raise ValidationError(f"{package.label}: content type override needs an absolute part name")
            name = _member_name(_uri_path(raw_name, package.label)[1:])
            if name in overrides or name == "[Content_Types].xml":
                raise ValidationError(f"{package.label}: duplicate or invalid content type override")
            if name not in package.parts:
                if allow_office_compat:
                    record_compat_diag(diagnostics, {"code": "dangling_content_type_override", "part": name})
                    continue
                raise ValidationError(f"{package.label}: dangling content type override ({name}; {COMPAT_HINT})")
            overrides[name] = content_type
        else:
            raise ValidationError(f"{package.label}: unsupported content types element")
        if list(entry):
            raise ValidationError(f"{package.label}: content type declarations cannot contain children")
    for name in package.parts:
        if name == "[Content_Types].xml":
            continue
        extension = name.rsplit(".", 1)[-1].casefold()
        content_type = overrides.get(name, defaults.get(extension))
        if content_type is None:
            raise ValidationError(f"{package.label}: a package member has no content type")
        package.types[name] = content_type
        if name.endswith(".rels") and content_type != REL_TYPE:
            raise ValidationError(f"{package.label}: relationships part has an incorrect content type")
        if content_type == REL_TYPE and not name.endswith(".rels"):
            raise ValidationError(f"{package.label}: relationship data has an invalid part name")


def _relationships_owner(name: str) -> str:
    if name == "_rels/.rels":
        return ""
    directory, filename = posixpath.split(name)
    if posixpath.basename(directory) != "_rels" or not filename.endswith(".rels"):
        raise ValidationError("Relationships part has no valid owner path")
    return posixpath.join(posixpath.dirname(directory), filename[:-5])


def _external_link(target: str, kind: str, label: str) -> None:
    if kind != REL_BASE + "hyperlink" or any(character.isspace() for character in target) or "\\" in target:
        raise ValidationError(f"{label}: only passive HTTP, HTTPS and mailto hyperlinks may be external")
    try:
        parsed = urlsplit(target)
    except ValueError as error:
        raise ValidationError(f"{label}: malformed external hyperlink") from error
    if parsed.scheme not in ("http", "https", "mailto"):
        raise ValidationError(f"{label}: unsupported external hyperlink scheme")
    if parsed.scheme in ("http", "https") and not parsed.netloc:
        raise ValidationError(f"{label}: HTTP hyperlink has no host")
    if parsed.scheme == "mailto" and not parsed.path:
        raise ValidationError(f"{label}: mail hyperlink has no address")


def _load_relationships(package: _Package, *, allow_office_compat: bool = False,
                        diagnostics: list | None = None, metadata_counts: Counter | None = None) -> None:
    for name, root in package.xml.items():
        if not name.endswith(".rels"):
            continue
        if root.tag != "{" + PACKAGE_R_NS + "}Relationships":
            raise ValidationError(f"{package.label}: invalid relationships root")
        owner = _relationships_owner(name)
        if owner and owner not in package.parts:
            raise ValidationError(f"{package.label}: relationships owner is missing")
        if owner in package.ignored_metadata and package.ignored_metadata[owner] != CUSTOM_XML and len(root):
            raise ValidationError(f"{package.label}: opaque Office metadata cannot own relationships")
        entries: dict[str, _Relationship] = {}
        package.relationships[owner] = entries
        for entry in root:
            if entry.tag != "{" + PACKAGE_R_NS + "}Relationship" or list(entry):
                raise ValidationError(f"{package.label}: invalid relationship element")
            if set(entry.attrib) - {"Id", "Type", "Target", "TargetMode"}:
                raise ValidationError(f"{package.label}: unsupported relationship attributes")
            identifier = entry.get("Id", "")
            kind = entry.get("Type", "")
            target = entry.get("Target", "")
            mode = entry.get("TargetMode", "Internal")
            if not ID_RE.fullmatch(identifier) or identifier in entries:
                raise ValidationError(f"{package.label}: duplicate or invalid relationship ID")
            rel_short = kind.rsplit("/", 1)[-1]
            if not kind.startswith(("http://", "https://")) or rel_short in UNSUPPORTED_RELATIONSHIPS:
                raise SecurityValidationError(f"{package.label}: unsupported relationship type")
            if rel_short == "oleObject" and (not allow_office_compat or mode != "Internal"):
                hint = f" {COMPAT_HINT}" if mode == "Internal" else ""
                raise ValidationError(f"{package.label}: unsupported relationship type (oleObject){hint}")
            if not target or any(ord(character) < 32 or ord(character) == 127 for character in target):
                raise ValidationError(f"{package.label}: invalid relationship target")
            if mode == "External":
                if kind == REL_BASE + "hyperlink":
                    if allow_office_compat:
                        retained = passive_office_hyperlink(target, owner, diagnostics, metadata_counts)
                        if retained is not None:
                            entries[identifier] = _Relationship(kind, retained, True)
                            continue
                    try:
                        _external_link(target, kind, package.label)
                    except ValidationError as error:
                        if target.lower().startswith(("http://", "https://", "mailto:")):
                            if allow_office_compat:
                                record_compat_diag(diagnostics, {"code": "malformed_external_link_skipped", "owner": owner, "id": identifier})
                                entries[identifier] = _Relationship(kind, "", True)
                                continue
                            raise ValidationError(f"{error} {COMPAT_HINT}") from error
                        raise
                    entries[identifier] = _Relationship(kind, target, True)
                    continue
                if is_external_media_rel(kind) and target.lower().startswith(("http://", "https://")):
                    if allow_office_compat:
                        record_compat_diag(diagnostics, {"code": "external_media_skipped", "owner": owner, "id": identifier, "kind": rel_short})
                        entries[identifier] = _Relationship(kind, "", True)
                        continue
                    raise ValidationError(f"{package.label}: external media relationship is unsupported ({rel_short}; {COMPAT_HINT})")
                _external_link(target, kind, package.label)
                entries[identifier] = _Relationship(kind, target, True)
                continue
            if mode != "Internal":
                raise ValidationError(f"{package.label}: invalid relationship target mode")
            uri_path = _uri_path(target, package.label)
            if uri_path.startswith("/"):
                resolved = posixpath.normpath(uri_path[1:])
            else:
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(owner), uri_path))
            _member_name(resolved)
            if resolved not in package.parts or resolved.endswith(".rels") or resolved == "[Content_Types].xml":
                raise ValidationError(f"{package.label}: relationship target is missing or invalid")
            role = package.ignored_metadata.get(resolved)
            if role and not allowed_metadata_target(role, kind, owner, REL_BASE):
                raise ValidationError(f"{package.label}: ignored Office metadata cannot be used as document content")
            expected = KNOWN_RELATIONSHIP_TARGETS.get(kind)
            if expected is not None:
                expected_root, expected_type = expected
                target_root = package.xml.get(resolved)
                if not (allow_office_compat and resolved in package.corrupt_xml_parts and package.types[resolved] == expected_type):
                    if target_root is None or target_root.tag != expected_root or package.types[resolved] != expected_type:
                        raise ValidationError(f"{package.label}: relationship target root or content type mismatch")
            if kind == REL_BASE + "image" and package.types[resolved] not in IMAGE_FORMATS:
                if not (allow_office_compat and resolved in package.skipped_media):
                    raise ValidationError(f"{package.label}: image relationship does not target supported image data")
            if kind == REL_BASE + "hyperlink":
                if allow_office_compat and resolved.startswith("ppt/slides/") and resolved.endswith(".xml"):
                    if diagnostics is not None:
                        diagnostics.append({"code": "office_action_link_skipped", "owner": owner, "target": resolved})
                else:
                    raise ValidationError(f"{package.label}: internal hyperlinks must use slide relationships")
            if kind == REL_BASE + "package" and package.types[resolved] != XLSX_TYPE:
                if not (allow_office_compat and resolved in package.skipped_embeddings):
                    raise ValidationError(f"{package.label}: only XLSX packages may be embedded {COMPAT_HINT}")
            if rel_short == "oleObject" and resolved not in package.skipped_embeddings and package.types[resolved] != XLSX_TYPE:
                raise ValidationError(f"{package.label}: OLE object relationship targets non-embedding part")
            entries[identifier] = _Relationship(kind, resolved, False)
    for name, root in package.xml.items():
        if name.endswith(".rels"):
            continue
        entries = package.relationships.get(name, {})
        for element in root.iter():
            for attribute, identifier in element.attrib.items():
                if attribute in XML_REFERENCE_ATTRIBUTES and identifier not in entries:
                    if (allow_office_compat and not identifier and attribute == "{" + R_NS + "}id"
                            and element.tag == "{" + A_NS + "}hlinkClick"
                            and element.get("action") == "ppaction://noaction"):
                        continue
                    if element.tag not in CORE_REF_TAGS:
                        if allow_office_compat:
                            record_compat_diag(diagnostics, {"code": "unresolved_relationship_skipped", "part": name, "id": identifier})
                            continue
                        raise ValidationError(f"{package.label}: XML references an unresolved relationship {COMPAT_HINT}")
                    raise ValidationError(f"{package.label}: XML references an unresolved relationship")


def _load_package(data: bytes, label: str, budget: _Budget, *, workbook: bool = False,
                  allow_png_zero_padding: bool = False, allow_office_compat: bool = False,
                  diagnostics: list | None = None, metadata_counts: Counter[tuple[str, str]] | None = None) -> _Package:
    package = _Package(label, _read_zip(data, label, budget))
    _load_content_types(package, allow_office_compat=allow_office_compat and not workbook, diagnostics=diagnostics)
    for name, content_type in package.types.items():
        payload = package.parts[name]
        role = metadata_role(name, content_type, workbook=workbook)
        if "/embeddings/" in name and (content_type != XLSX_TYPE or not name.casefold().endswith(".xlsx")):
            if allow_office_compat and not workbook:
                package.skipped_embeddings.add(name)
                record_compat_diag(diagnostics, {"code": "embedded_object_skipped", "part": name, "content_type": content_type})
                continue
            raise ValidationError(f"{label}: only XLSX chart workbooks may be embedded ({name}: {content_type}; {COMPAT_HINT})")
        if content_type == XLSX_TYPE:
            if workbook or not name.casefold().endswith(".xlsx"):
                raise ValidationError(f"{label}: nested or non-XLSX embedded packages are unsupported")
        elif role == PRINTER:
            if allow_office_compat:
                package.ignored_metadata[name] = role
            else:
                raise ValidationError(f"{label}: unsupported binary package content ({name}: {content_type}; {COMPAT_HINT})")
        elif content_type in IMAGE_FORMATS:
            try:
                inspect_image(payload, IMAGE_FORMATS[content_type])
            except ImageValidationError as error:
                if role == THUMBNAIL and jpeg_thumbnail_has_bounded_padding(payload):
                    if allow_office_compat:
                        package.ignored_metadata[name] = role
                        continue
                    raise ValidationError(f"{label}: invalid PNG/JPEG image in {name} ({error}; {COMPAT_HINT})") from error
                tail_bytes = png_trailing_zero_padding(payload) if IMAGE_FORMATS[content_type] == 'png' else None
                if (allow_png_zero_padding or (allow_office_compat and not workbook)) and tail_bytes is not None:
                    if diagnostics is not None:
                        diagnostics.append({'code': 'png_trailing_zero_padding', 'part': name, 'bytes': tail_bytes})
                elif tail_bytes is not None:
                    raise ValidationError(
                        f"{label}: invalid PNG/JPEG image in {name} "
                        f"(PNG has {tail_bytes} trailing zero bytes after IEND; inspect may opt in with --allow-png-zero-padding)"
                    ) from error
                elif role != THUMBNAIL and allow_office_compat and not workbook:
                    package.skipped_media.add(name)
                    record_compat_diag(diagnostics, {"code": "invalid_media_skipped", "part": name, "content_type": content_type})
                elif role != THUMBNAIL and not workbook:
                    raise ValidationError(f"{label}: invalid PNG/JPEG image in {name} ({error}; {COMPAT_HINT})") from error
                else:
                    raise ValidationError(f"{label}: invalid PNG/JPEG image in {name} ({error})") from error
        elif content_type in OFFICE_PASSIVE_MEDIA_TYPES or content_type.startswith("image/") or is_passive_av_media(name, content_type):
            if allow_office_compat and not workbook:
                package.skipped_media.add(name)
                record_compat_diag(diagnostics, {"code": "unsupported_media_skipped", "part": name, "content_type": content_type})
            else:
                raise ValidationError(f"{label}: only PNG and JPEG media are supported ({name}: {content_type}; {COMPAT_HINT})")
        elif content_type in OFFICE_EMBEDDED_FONT_TYPES and name.startswith("ppt/fonts/"):
            if allow_office_compat and not workbook:
                record_compat_diag(diagnostics, {"code": "embedded_font_skipped", "part": name, "content_type": content_type})
            else:
                raise ValidationError(f"{label}: unsupported binary package content ({name}: {content_type}; {COMPAT_HINT})")
        elif content_type.endswith("+xml") or content_type in ("application/xml", "text/xml"):
            ignored_pi = set() if role == CUSTOM_XML and allow_office_compat else None
            try:
                package.xml[name] = safe_xml(
                    payload, f"{label} part {name}",
                    understood_choices=package.understood_choices,
                    ignored_pi=ignored_pi,
                    compat_hint=role == CUSTOM_XML and not allow_office_compat,
                )
            except XmlParseError as error:
                if is_isolatable_xml_part(name) and not workbook:
                    if allow_office_compat:
                        package.corrupt_xml_parts.add(name)
                        if not name.startswith(("ppt/slides/", "ppt/notesSlides/")):
                            record_compat_diag(diagnostics, {"code": "auxiliary_xml_parse_failed", "part": name})
                        continue
                    raise ValidationError(f"{error} {COMPAT_HINT}") from error
                raise
            if ignored_pi:
                package.ignored_metadata[name] = CUSTOM_XML
        else:
            raise ValidationError(f"{label}: unsupported binary package content ({name}: {content_type})")
    _load_relationships(package, allow_office_compat=allow_office_compat and not workbook,
                        diagnostics=diagnostics, metadata_counts=metadata_counts)
    if metadata_counts is not None:
        scope = "embedded_xlsx" if workbook else "presentation"
        metadata_counts.update((scope, kind) for kind in package.ignored_metadata.values())
    return package


def _find_relationship(
    package: _Package,
    owner: str,
    kind: str,
    *,
    required: bool = True,
) -> _Relationship | None:
    candidates = [item for item in package.relationships.get(owner, {}).values() if item.kind == kind]
    if len(candidates) > 1 or (required and not candidates) or any(item.external for item in candidates):
        raise ValidationError(f"{package.label}: missing, duplicate or external required relationship")
    return candidates[0] if candidates else None


def _root_part(package: _Package, expected_type: str, expected_tag: str) -> str:
    relation = _find_relationship(package, "", REL_BASE + "officeDocument")
    assert relation is not None
    name = relation.target
    if package.types.get(name) != expected_type or name not in package.xml or package.xml[name].tag != expected_tag:
        raise ValidationError(f"{package.label}: unsupported document type or main XML root")
    return name


def _integer(value: str, minimum: int, maximum: int, label: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}", value):
        raise ValidationError(f"{label}: expected an integer")
    result = int(value)
    if not minimum <= result <= maximum:
        raise ValidationError(f"{label}: integer is outside the supported range")
    return result


def _validate_embedded_workbook(data: bytes, label: str, budget: _Budget, *,
                                allow_office_compat: bool = False, metadata_counts: Counter[tuple[str, str]] | None = None) -> None:
    package = _load_package(data, label, budget, workbook=True,
                            allow_office_compat=allow_office_compat, metadata_counts=metadata_counts)
    main_name = _root_part(package, WORKBOOK_TYPE, "{" + SHEET_NS + "}workbook")
    root = package.xml[main_name]
    sheets = root.findall("{" + SHEET_NS + "}sheets/{" + SHEET_NS + "}sheet")
    if not sheets:
        raise ValidationError(f"{label}: workbook has no worksheets")
    identifiers: set[int] = set()
    names: set[str] = set()
    targets: set[str] = set()
    relationships = package.relationships.get(main_name, {})
    for sheet in sheets:
        identifier = _integer(sheet.get("sheetId", ""), 1, 4294967295, label)
        name = sheet.get("name", "")
        relation = relationships.get(sheet.get("{" + R_NS + "}id", ""))
        if identifier in identifiers or not name or name.casefold() in names:
            raise ValidationError(f"{label}: duplicate or invalid worksheet identity")
        identifiers.add(identifier)
        names.add(name.casefold())
        if relation is None or relation.external or relation.kind != REL_BASE + "worksheet" or relation.target in targets:
            raise ValidationError(f"{label}: invalid worksheet relationship")
        targets.add(relation.target)
        worksheet = package.xml.get(relation.target)
        if worksheet is None or worksheet.tag != "{" + SHEET_NS + "}worksheet":
            raise ValidationError(f"{label}: unsupported worksheet root")
        if package.types[relation.target] != TYPE_BASE + "spreadsheetml.worksheet+xml":
            raise ValidationError(f"{label}: worksheet content type mismatch")
        if len(worksheet.findall("{" + SHEET_NS + "}sheetData")) != 1:
            raise ValidationError(f"{label}: worksheet must contain one sheetData element")


def _shape_tree(root: ET.Element, label: str, *, allow_office_compat: bool = False, diagnostics: list | None = None) -> ET.Element:
    common = root.findall("{" + P_NS + "}cSld")
    if len(common) != 1:
        raise ValidationError(f"{label}: expected one common slide element")
    trees = common[0].findall("{" + P_NS + "}spTree")
    if len(trees) != 1:
        raise ValidationError(f"{label}: expected one shape tree")
    identifiers: set[int] = set()
    for element in root.iter("{" + P_NS + "}cNvPr"):
        identifier = _integer(element.get("id", ""), 1, 4294967295, label)
        if identifier in identifiers:
            if allow_office_compat:
                record_compat_diag(diagnostics, {"code": "duplicate_shape_id", "part": label})
                continue
            raise ValidationError(f"{label}: duplicate drawing object IDs {COMPAT_HINT}")
        identifiers.add(identifier)
    return trees[0]


def _typed_root(package: _Package, name: str, tag: str, type_suffix: str, *, allow_office_compat: bool = False, diagnostics: list | None = None) -> ET.Element:
    root = package.xml.get(name)
    if root is None or root.tag != "{" + P_NS + "}" + tag or package.types.get(name) != TYPE_BASE + type_suffix:
        raise ValidationError(f"{package.label}: incorrect {tag} root or content type")
    _shape_tree(root, package.label + " " + name, allow_office_compat=allow_office_compat, diagnostics=diagnostics)
    return root


def _paragraph_text(root: ET.Element, understood_choices: set[ET.Element], *, keep_empty: bool,
                    allow_office_compat: bool = False, diagnostics: list | None = None) -> tuple[list[str], int]:
    """Return stored text and the number of paragraphs losing math structure."""
    paragraphs = []
    math_paragraphs = 0
    for paragraph in _semantic_elements(root, understood_choices,
                                        allow_office_compat=allow_office_compat, diagnostics=diagnostics):
        if paragraph.tag != "{" + A_NS + "}p":
            continue
        pieces = []
        contains_math = False
        for item in _semantic_elements(paragraph, understood_choices,
                                       allow_office_compat=allow_office_compat, diagnostics=diagnostics):
            contains_math |= item.tag.startswith("{" + MATH_NS + "}")
            if item.tag in ("{" + A_NS + "}t", "{" + MATH_NS + "}t"):
                pieces.append(item.text or "")
            elif item.tag == "{" + A_NS + "}br":
                pieces.append("\n")
        text = "".join(pieces)
        math_paragraphs += int(contains_math)
        if text or keep_empty:
            paragraphs.append(text)
    return paragraphs, math_paragraphs


def _non_table_paragraph_text(root: ET.Element, understood_choices: set[ET.Element], *,
                              allow_office_compat: bool = False, diagnostics: list | None = None) -> list[str]:
    """Extract non-empty paragraph text from slide shapes while skipping native tables."""
    def walk(node: ET.Element) -> Iterator[ET.Element]:
        if node.tag == "{" + A_NS + "}tbl":
            return
        if node.tag == "{" + MC_NS + "}AlternateContent":
            branch = _alternate_content_branch(node, understood_choices, "PPTX")
            if branch is None:
                if allow_office_compat:
                    return
                raise ValidationError("PPTX: AlternateContent has no supported Choice or Fallback for inspection")
            for child in branch:
                yield from walk(child)
            return
        yield node
        for child in node:
            yield from walk(child)

    paragraphs = []
    for element in walk(root):
        if element.tag != "{" + A_NS + "}p":
            continue
        pieces = []
        for item in _semantic_elements(element, understood_choices,
                                       allow_office_compat=allow_office_compat, diagnostics=diagnostics):
            if item.tag in ("{" + A_NS + "}t", "{" + MATH_NS + "}t"):
                pieces.append(item.text or "")
            elif item.tag == "{" + A_NS + "}br":
                pieces.append("\n")
        text = "".join(pieces)
        if text:
            paragraphs.append(text)
    return paragraphs


def _slide_title(root: ET.Element, understood_choices: set[ET.Element], *,
                 allow_office_compat: bool = False, diagnostics: list | None = None) -> str | None:
    """Return normalized text of the first non-empty title/ctrTitle placeholder, if any."""
    for shape in _semantic_elements(root, understood_choices,
                                    allow_office_compat=allow_office_compat, diagnostics=diagnostics):
        if shape.tag != "{" + P_NS + "}sp":
            continue
        nonvisual = _semantic_child(shape, "{" + P_NS + "}nvSpPr", understood_choices, allow_office_compat=allow_office_compat)
        properties = _semantic_child(nonvisual, "{" + P_NS + "}nvPr", understood_choices, allow_office_compat=allow_office_compat) if nonvisual is not None else None
        placeholder = _semantic_child(properties, "{" + P_NS + "}ph", understood_choices, allow_office_compat=allow_office_compat) if properties is not None else None
        if placeholder is None or placeholder.get("type") not in ("title", "ctrTitle"):
            continue
        paragraphs, _ = _paragraph_text(shape, understood_choices, keep_empty=False,
                                        allow_office_compat=allow_office_compat, diagnostics=diagnostics)
        title = re.sub(r"\s+", " ", " ".join(paragraphs)).strip()
        if title:
            return title
    return None


def _image_descriptions(root: ET.Element, understood_choices: set[ET.Element], *,
                        allow_office_compat: bool = False, diagnostics: list | None = None) -> list[dict]:
    items = []
    for element in _semantic_elements(root, understood_choices,
                                      allow_office_compat=allow_office_compat, diagnostics=diagnostics):
        if element.tag != "{" + P_NS + "}pic":
            continue
        nv = _semantic_child(element, "{" + P_NS + "}nvPicPr", understood_choices, allow_office_compat=allow_office_compat)
        cnv = _semantic_child(nv, "{" + P_NS + "}cNvPr", understood_choices, allow_office_compat=allow_office_compat) if nv is not None else None
        if cnv is None:
            continue
        entry = {}
        for attr, key in (("title", "title"), ("descr", "description")):
            val = (cnv.get(attr) or "").strip()
            if val:
                entry[key] = val[:1000]
        if entry:
            items.append(entry)
            if len(items) >= 50:
                break
    return items


def _slide_links(root: ET.Element, understood_choices: set[ET.Element], rels: dict[str, _Relationship], *,
                 allow_office_compat: bool = False, diagnostics: list | None = None) -> list[dict]:
    items = []
    seen = set()
    for element in _semantic_elements(root, understood_choices,
                                      allow_office_compat=allow_office_compat, diagnostics=diagnostics):
        if element.tag not in ("{" + A_NS + "}hlinkClick", "{" + A_NS + "}hlinkHover"):
            continue
        rel = rels.get(element.get("{" + R_NS + "}id", ""))
        if rel is None or not rel.external or rel.kind != REL_BASE + "hyperlink":
            continue
        if not rel.target.startswith(("http://", "https://", "mailto:")):
            continue
        tooltip = (element.get("tooltip") or "").strip()[:256]
        sig = (rel.target, tooltip)
        if sig in seen:
            continue
        seen.add(sig)
        item = {"url": rel.target}
        if tooltip:
            item["tooltip"] = tooltip
        items.append(item)
        if len(items) >= 100:
            break
    return items


def _smartart_rel_ids(root: ET.Element, understood_choices: set[ET.Element], *,
                      allow_office_compat: bool = False) -> Iterator[ET.Element]:
    for child in root:
        if child.tag == "{" + DGM_NS + "}relIds":
            yield child
        elif child.tag == "{" + MC_NS + "}AlternateContent":
            branch = _alternate_content_branch(child, understood_choices, "PPTX")
            if branch is None:
                if allow_office_compat:
                    continue
                raise ValidationError("PPTX: AlternateContent has no supported Choice or Fallback for inspection")
            yield from _smartart_rel_ids(branch, understood_choices, allow_office_compat=allow_office_compat)


def _smartart_extract(package: _Package, slide_root: ET.Element, owner: str,
                      understood_choices: set[ET.Element], *,
                      allow_office_compat: bool = False, diagnostics: list | None = None) -> tuple[list[dict], list[dict]]:
    relationships = package.relationships.get(owner, {})
    items, diags, total_chars = [], [], 0
    for graphic_data in _semantic_elements(slide_root, understood_choices,
                                           allow_office_compat=allow_office_compat, diagnostics=diagnostics):
        if graphic_data.tag != "{" + A_NS + "}graphicData" or graphic_data.get("uri") != DGM_NS:
            continue
        for rel_ids in _smartart_rel_ids(graphic_data, understood_choices, allow_office_compat=allow_office_compat):
            identifier = rel_ids.get("{" + R_NS + "}dm", "")
            relation = relationships.get(identifier)
            if (not identifier or relation is None or relation.external
                    or relation.kind != REL_BASE + "diagramData"):
                if allow_office_compat:
                    diags.append({"code": "smartart_unavailable", "scope": "slide"})
                    continue
                raise ValidationError(
                    "PPTX: SmartArt has a missing or invalid diagram data relationship "
                    "(inspect may opt in with --allow-office-compat)"
                )
            target = relation.target
            dgm_root = package.xml.get(target)
            if (dgm_root is None or package.types.get(target) != DIAGRAM_DATA_TYPE
                    or dgm_root.tag != "{" + DGM_NS + "}dataModel"):
                if allow_office_compat:
                    diags.append({"code": "smartart_unavailable", "scope": "slide", "part": target})
                    continue
                raise ValidationError(
                    "PPTX: SmartArt diagram data target has an invalid type "
                    "(inspect may opt in with --allow-office-compat)"
                )
            texts: list[str] = []
            for point in dgm_root.iter("{" + DGM_NS + "}pt"):
                extracted, _ = _paragraph_text(point, understood_choices, keep_empty=False,
                                               allow_office_compat=allow_office_compat, diagnostics=diagnostics)
                if not extracted:
                    direct = [(t.text or "").strip() for t in point.iter("{" + DGM_NS + "}t") if (t.text or "").strip()]
                    extracted = direct
                for line in extracted:
                    if len(texts) >= 500 or total_chars + len(line) > 200000:
                        break
                    texts.append(line)
                    total_chars += len(line)
            items.append({"part": target, "texts": texts})
            diags.append({"code": "smartart_structure_flattened", "scope": "slide", "part": target, "texts": len(texts)})
    return items, diags


def _semantic_child(root: ET.Element, tag: str, understood_choices: set[ET.Element], *,
                    allow_office_compat: bool = False) -> ET.Element | None:
    """Find a direct semantic child, transparently traversing MCE wrappers."""
    for child in root:
        if child.tag == tag:
            return child
        if child.tag == "{" + MC_NS + "}AlternateContent":
            branch = _alternate_content_branch(child, understood_choices, "PPTX")
            if branch is None:
                if allow_office_compat:
                    continue
                raise ValidationError("PPTX: AlternateContent has no supported Choice or Fallback for inspection")
            found = _semantic_child(branch, tag, understood_choices, allow_office_compat=allow_office_compat)
            if found is not None:
                return found
    return None


def _notes_text(root: ET.Element, understood_choices: set[ET.Element], *,
                allow_office_compat: bool = False, diagnostics: list | None = None) -> tuple[list[str], int]:
    paragraphs = []
    math_paragraphs = 0
    for shape in _semantic_elements(root, understood_choices,
                                    allow_office_compat=allow_office_compat, diagnostics=diagnostics):
        if shape.tag == "{" + P_NS + "}sp":
            nonvisual = _semantic_child(shape, "{" + P_NS + "}nvSpPr", understood_choices, allow_office_compat=allow_office_compat)
            properties = _semantic_child(nonvisual, "{" + P_NS + "}nvPr", understood_choices, allow_office_compat=allow_office_compat) if nonvisual is not None else None
            placeholder = _semantic_child(properties, "{" + P_NS + "}ph", understood_choices, allow_office_compat=allow_office_compat) if properties is not None else None
            if placeholder is not None and placeholder.get("type") in ("sldImg", "sldNum", "dt", "ftr", "hdr"):
                continue
            text, count = _paragraph_text(shape, understood_choices, keep_empty=True,
                                          allow_office_compat=allow_office_compat, diagnostics=diagnostics)
            paragraphs.extend(text)
            math_paragraphs += count
        elif shape.tag == "{" + P_NS + "}graphicFrame":
            for element in _semantic_elements(shape, understood_choices,
                                              allow_office_compat=allow_office_compat, diagnostics=diagnostics):
                if element.tag == "{" + A_NS + "}tbl":
                    text, count = _paragraph_text(element, understood_choices, keep_empty=True,
                                                  allow_office_compat=allow_office_compat, diagnostics=diagnostics)
                    paragraphs.extend(text)
                    math_paragraphs += count
    return paragraphs, math_paragraphs


def _inspect(data: bytes, *, allow_png_zero_padding: bool = False, allow_office_compat: bool = False,
             include_content: bool = True, hints_out: list[dict] | None = None) -> dict:
    from .master_roster import read_master_roster

    budget = _Budget()
    diagnostics: list = []
    metadata_counts: Counter[tuple[str, str]] = Counter()
    package = _load_package(data, "PPTX", budget, allow_png_zero_padding=allow_png_zero_padding,
                            allow_office_compat=allow_office_compat, diagnostics=diagnostics,
                            metadata_counts=metadata_counts)
    for name, content_type in package.types.items():
        if content_type == XLSX_TYPE:
            try:
                _validate_embedded_workbook(package.parts[name], f"Embedded workbook {name}", budget,
                                            allow_office_compat=allow_office_compat, metadata_counts=metadata_counts)
            except SecurityValidationError:
                raise
            except ValidationError as error:
                if allow_office_compat:
                    record_compat_diag(diagnostics, {"code": "embedded_workbook_skipped", "part": name})
                else:
                    raise ValidationError(f"{error} {COMPAT_HINT}") from error
    diagnostics.extend({"code": code, "scope": scope, "count": count}
                       for (scope, code), count in sorted(metadata_counts.items()))
    main_name = _root_part(package, PRESENTATION_TYPE, "{" + P_NS + "}presentation")
    presentation = package.xml[main_name]
    master_targets, note_master_targets = read_master_roster(
        package, main_name, allow_office_compat=allow_office_compat, diagnostics=diagnostics,
    )
    sizes = presentation.findall("{" + P_NS + "}sldSz")
    if len(sizes) != 1:
        raise ValidationError("PPTX: presentation must contain one slide size")
    width = _integer(sizes[0].get("cx", ""), 914400, 51206400, "slide width")
    height = _integer(sizes[0].get("cy", ""), 914400, 51206400, "slide height")
    rosters = presentation.findall("{" + P_NS + "}sldIdLst")
    if len(rosters) > 1:
        raise ValidationError("PPTX: presentation must contain one slide roster")
    slide_entries = list(rosters[0]) if rosters else []
    if not slide_entries:
        if allow_office_compat:
            record_compat_diag(diagnostics, {"code": "empty_presentation", "scope": "presentation"})
        else:
            raise ValidationError(f"PPTX: presentation must contain a nonempty slide roster {COMPAT_HINT}")
    slide_ids: set[int] = set()
    slide_targets: set[str] = set()
    relationships = package.relationships.get(main_name, {})
    inspected_slides = []
    def _semantic_walk(node: ET.Element, choices: set[ET.Element]) -> Iterator[ET.Element]:
        return _semantic_elements(node, choices, allow_office_compat=allow_office_compat, diagnostics=diagnostics)
    content_reader = ContentReader(package, _semantic_walk, _alternate_content_branch) if include_content else None
    for number, entry in enumerate(slide_entries, 1):
        if entry.tag != "{" + P_NS + "}sldId":
            raise ValidationError("PPTX: unsupported slide roster entry")
        identifier = _integer(entry.get("id", ""), 256, 2147483647, "slide ID")
        relation = relationships.get(entry.get("{" + R_NS + "}id", ""))
        if identifier in slide_ids or relation is None or relation.external or relation.kind != REL_BASE + "slide":
            raise ValidationError("PPTX: duplicate slide ID or invalid slide relationship")
        slide_ids.add(identifier)
        if relation.target in slide_targets:
            raise ValidationError("PPTX: slide roster reuses the same part")
        slide_targets.add(relation.target)
        if allow_office_compat and relation.target in package.corrupt_xml_parts:
            record_compat_diag(diagnostics, {"code": "slide_parse_failed", "slide": number, "part": relation.target})
            inspected_slides.append({
                "number": number, "text": [], "notes": [],
                "objects": {"shapes": 0, "images": 0, "tables": 0, "charts": 0},
                "content_assessment": {"status": "partial", "scope": "slide_and_notes_before_projection",
                                       "diagnostics": [{"code": "slide_parse_failed", "part": relation.target}]},
            })
            if hints_out is not None:
                hints_out.append({"title": None, "non_table_text": []})
            continue
        root = _typed_root(package, relation.target, "sld", "presentationml.slide+xml",
                           allow_office_compat=allow_office_compat, diagnostics=diagnostics)
        layout = _find_relationship(package, relation.target, REL_BASE + "slideLayout")
        assert layout is not None
        _typed_root(package, layout.target, "sldLayout", "presentationml.slideLayout+xml",
                    allow_office_compat=allow_office_compat, diagnostics=diagnostics)
        master = _find_relationship(package, layout.target, REL_BASE + "slideMaster")
        assert master is not None
        if master.target not in master_targets:
            raise ValidationError("PPTX: slide layout uses an unlisted slide master")
        _typed_root(package, master.target, "sldMaster", "presentationml.slideMaster+xml",
                    allow_office_compat=allow_office_compat, diagnostics=diagnostics)
        note_relation = _find_relationship(package, relation.target, REL_BASE + "notesSlide", required=False)
        notes, note_root, notes_math = [], None, 0
        if note_relation is not None:
            try:
                note_root = _typed_root(package, note_relation.target, "notes", "presentationml.notesSlide+xml",
                                        allow_office_compat=allow_office_compat, diagnostics=diagnostics)
                note_slide = _find_relationship(package, note_relation.target, REL_BASE + "slide")
                note_master = _find_relationship(package, note_relation.target, REL_BASE + "notesMaster")
                if note_slide is None or note_slide.target != relation.target or note_master is None:
                    raise ValidationError(f"PPTX: notes do not point back to their slide and notes master {COMPAT_HINT}")
                if note_master.target not in note_master_targets:
                    raise ValidationError(f"PPTX: notes use an unlisted notes master {COMPAT_HINT}")
                _typed_root(package, note_master.target, "notesMaster", "presentationml.notesMaster+xml",
                            allow_office_compat=allow_office_compat, diagnostics=diagnostics)
                notes, notes_math = _notes_text(note_root, package.understood_choices,
                                                allow_office_compat=allow_office_compat, diagnostics=diagnostics)
            except SecurityValidationError:
                raise
            except ValidationError as error:
                if allow_office_compat:
                    notes, note_root, notes_math = [], None, 0
                    record_compat_diag(diagnostics, {"code": "notes_unavailable", "slide": number, "part": note_relation.target})
                else:
                    msg = str(error) if COMPAT_HINT in str(error) else f"{error} {COMPAT_HINT}"
                    raise ValidationError(msg) from error
        counts = {"shapes": 0, "images": 0, "tables": 0, "charts": 0}
        for element in _semantic_walk(root, package.understood_choices):
            if element.tag in ("{" + P_NS + "}sp", "{" + P_NS + "}cxnSp"):
                counts["shapes"] += 1
            elif element.tag == "{" + P_NS + "}pic":
                counts["images"] += 1
            elif element.tag == "{" + A_NS + "}tbl":
                counts["tables"] += 1
            elif element.tag in ("{" + CHART_NS + "}chart", "{" + CHARTEX_NS + "}chart"):
                counts["charts"] += 1
        text, text_math = _paragraph_text(root, package.understood_choices, keep_empty=False,
                                          allow_office_compat=allow_office_compat, diagnostics=diagnostics)
        slide = {
            "number": number,
            "text": text,
            "notes": notes,
            "objects": counts,
        }
        if root.get("show") in ("0", "false"):
            slide["hidden"] = True
        if content_reader is not None:
            img_desc = _image_descriptions(root, package.understood_choices,
                                           allow_office_compat=allow_office_compat, diagnostics=diagnostics)
            if img_desc:
                slide["image_descriptions"] = img_desc
            links = _slide_links(root, package.understood_choices, package.relationships.get(relation.target, {}),
                                 allow_office_compat=allow_office_compat, diagnostics=diagnostics)
            if links:
                slide["links"] = links
            smartart, smartart_diags = _smartart_extract(package, root, relation.target, package.understood_choices,
                                                         allow_office_compat=allow_office_compat, diagnostics=diagnostics)
            if smartart:
                slide["smartart"] = smartart
            content, content_diagnostics = content_reader.extract(root, relation.target, 'slide')
            content_diagnostics.extend(smartart_diags)
            for field, records in content.items():
                if records:
                    slide[field] = records
            if note_root is not None and note_relation is not None:
                note_content, note_diagnostics = content_reader.extract(note_root, note_relation.target, 'notes')
                for field, records in note_content.items():
                    if records:
                        slide['notes_' + field] = records
                content_diagnostics.extend(note_diagnostics)
            if content_diagnostics:
                slide['content_assessment'] = {
                    'status': 'partial',
                    'scope': 'slide_and_notes_before_projection',
                    'diagnostics': content_diagnostics,
                }
        if text_math or notes_math:
            slide["text_assessment"] = {
                "status": "math_structure_not_preserved",
                "scope": "slide_text_and_notes_before_projection",
                "math_paragraphs": {"text": text_math, "notes": notes_math},
                "diagnostics": ["math_text_flattened"],
            }
        inspected_slides.append(slide)
        if hints_out is not None:
            hints_out.append({
                "title": _slide_title(root, package.understood_choices,
                                      allow_office_compat=allow_office_compat, diagnostics=diagnostics),
                "non_table_text": _non_table_paragraph_text(root, package.understood_choices,
                                                            allow_office_compat=allow_office_compat, diagnostics=diagnostics),
            })
    title = ""
    core = _find_relationship(package, "", CORE_REL, required=False)
    if core is not None and not (allow_office_compat and core.target in package.corrupt_xml_parts):
        properties = package.xml.get(core.target)
        if properties is None or properties.tag != "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}coreProperties":
            raise ValidationError("PPTX: invalid core document properties")
        titles = properties.findall("{http://purl.org/dc/elements/1.1/}title")
        if len(titles) > 1:
            raise ValidationError("PPTX: duplicate document title")
        if titles:
            title = titles[0].text or ""
    result = {
        "slide_count": len(inspected_slides),
        "parts": len(package.parts),
        "slide_size": {"width_emu": width, "height_emu": height},
        "structural_validation": "passed",
        "visual_validation": "not_run",
        "title": title,
        "slides": inspected_slides,
    }
    if diagnostics:
        result['structural_validation'] = 'partial'
        result['diagnostics'] = diagnostics
    return result


def validate_presentation(data: bytes) -> dict:
    """Validate the supported structural contract without returning deck text."""
    result = _inspect(data, include_content=False)
    result.pop("title")
    result.pop("slides")
    return result


def inspect_presentation(data: bytes, *, allow_png_zero_padding: bool = False,
                         allow_office_compat: bool = False, hints_out: list[dict] | None = None) -> dict:
    """Return slide order, native object counts, text, notes and document title."""
    return _inspect(data, allow_png_zero_padding=allow_png_zero_padding,
                    allow_office_compat=allow_office_compat, hints_out=hints_out)
