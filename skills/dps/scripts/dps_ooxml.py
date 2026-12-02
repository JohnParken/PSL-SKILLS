"""Read slides by their typed OPC relationships and presentation order."""
from io import BytesIO
from posixpath import split
import zipfile

from dps_package_guards import (MalformedXmlError, XmlBudget, check_archive, parse_xml, preflight_archive,
                                read_part, resolve_internal_target)
from dps_records import ReadError
from dps_xml_content import xml_content


P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
P_TYPE = "application/vnd.openxmlformats-officedocument.presentationml."
MAIN_TYPES = {P_TYPE + value + ".main+xml" for value in ("presentation", "template", "slideshow")}
PARTS = {
    "officeDocument": (MAIN_TYPES, f"{{{P}}}presentation"),
    "slide": ({P_TYPE + "slide+xml"}, f"{{{P}}}sld"),
    "notesSlide": ({P_TYPE + "notesSlide+xml"}, f"{{{P}}}notes"),
    "chart": ({"application/vnd.openxmlformats-officedocument.drawingml.chart+xml"}, f"{{{C}}}chartSpace"),
}


class Opc:
    def __init__(self, archive):
        self.archive = archive
        self.names = set(archive.namelist())
        self.budget = XmlBudget()
        self.roots = {}
        self.node_counts = {}
        self.relations = {}
        self.visit_bytes = 0
        self.visit_nodes = 0
        self.defaults = {}
        self.overrides = {}
        if "[Content_Types].xml" not in self.names or "_rels/.rels" not in self.names:
            raise ReadError("unsupported_format", "Missing OPC content types or root relationships")
        types = self.xml("[Content_Types].xml")
        if types.tag != f"{{{CT}}}Types":
            raise ValueError("Invalid OPC content-types root")
        for child in types:
            content_type = child.get("ContentType")
            if child.tag == f"{{{CT}}}Override":
                key = child.get("PartName", "")
                if not key.startswith("/") or resolve_internal_target(key, "") != key[1:]:
                    raise ValueError("Noncanonical OPC content type override")
                registry, key = self.overrides, key[1:]
            elif child.tag == f"{{{CT}}}Default":
                registry, key = self.defaults, child.get("Extension", "").casefold()
            else:
                raise ValueError("Unknown OPC type declaration")
            if not key or not content_type or key in registry:
                raise ValueError("Ambiguous or incomplete OPC type declaration")
            registry[key] = content_type

    def xml(self, name):
        self.visit_bytes += self.archive.getinfo(name).file_size
        if self.visit_bytes > 64 * 1024 * 1024:
            raise ReadError("resource_limit", "XML part traversal exceeds 64 MiB")
        if name not in self.roots:
            self.roots[name] = parse_xml(read_part(self.archive, name), self.budget)
            self.node_counts[name] = sum(1 for _ in self.roots[name].iter())
        self.visit_nodes += self.node_counts[name]
        if self.visit_nodes > 250_000:
            raise ReadError("resource_limit", "XML part traversal exceeds 250000 elements")
        return self.roots[name]

    def rels(self, part):
        if part in self.relations:
            return self.relations[part]
        folder, leaf = split(part)
        name = (folder + "/" if folder else "") + "_rels/" + leaf + ".rels"
        rels = {}
        if name in self.names:
            root = self.xml(name)
            if root.tag != f"{{{PKG}}}Relationships":
                raise ValueError("Invalid OPC relationships root")
            for rel in root:
                rid, kind, target = rel.get("Id"), rel.get("Type"), rel.get("Target")
                mode = rel.get("TargetMode", "Internal")
                if (rel.tag != f"{{{PKG}}}Relationship" or not rid or rid in rels or not kind
                        or not target or mode not in ("Internal", "External")):
                    raise ValueError("Invalid or ambiguous OPC relationship")
                rels[rid] = (kind, None if mode == "External" else resolve_internal_target(target, part))
        self.relations[part] = rels
        return rels

    def of_kind(self, part, kind):
        return [rid for rid, (typ, _) in self.rels(part).items() if typ == R + "/" + kind]

    def resolve(self, part, rid, kind):
        typ, target = self.rels(part).get(rid, ("", None))
        if typ != R + "/" + kind or target is None or target not in self.names:
            return None
        allowed, root_tag = PARTS[kind]
        actual = self.overrides.get(target, self.defaults.get(target.rsplit(".", 1)[-1].casefold()))
        if actual not in allowed:
            if kind == "officeDocument":
                raise ReadError("unsupported_format", "OPC package is outside the supported PresentationML subset")
            raise ValueError("Unexpected content type for a presentation part")
        root = self.xml(target)
        if root.tag != root_tag:
            raise ValueError("Incorrect presentation part root")
        return target, root


def read_ooxml(data, notes, make_slide):
    stream = BytesIO(data)
    preflight_archive(stream, len(data))
    with zipfile.ZipFile(stream) as archive:
        check_archive(archive)
        package = Opc(archive)
        main = package.of_kind("", "officeDocument")
        if len(main) != 1 or not (presentation := package.resolve("", main[0], "officeDocument")):
            raise ReadError("unsupported_format", "A unique internal PresentationML main part is required")
        part, root = presentation
        lists = root.findall(f"{{{P}}}sldIdLst")
        if len(lists) > 1:
            raise ValueError("Ambiguous slide order")
        entries = [] if not lists else list(lists[0])
        if len(entries) > 4096:
            raise ReadError("resource_limit", "Slide count exceeds 4096")
        slides, targets, slide_ids = [], set(), set()
        note_owners = set()
        global_issues = []
        if any(name.casefold().endswith("/vbaproject.bin") for name in package.names):
            global_issues.append({"code": "macro_omitted"})
        for number, entry in enumerate(entries, 1):
            sid, rid = entry.get("id"), entry.get(f"{{{R}}}id")
            if (entry.tag != f"{{{P}}}sldId" or not sid or not sid.isascii() or not sid.isdecimal()
                    or len(sid) > 10 or not 256 <= int(sid) <= 2147483647 or int(sid) in slide_ids or not rid):
                raise ValueError("Invalid or duplicate presentation slide identifier")
            slide_ids.add(int(sid))
            try:
                result = package.resolve(part, rid, "slide")
            except MalformedXmlError:
                slides.append(make_slide(number, [], [], [{"code": "slide_parse_failed"}]))
                continue
            if not result:
                slides.append(make_slide(number, [], [], [{"code": "slide_unavailable"}]))
                continue
            slide_part, slide_root = result
            if slide_part in targets:
                raise ValueError("Multiple slide entries resolve to the same part")
            targets.add(slide_part)
            try:
                blocks, issues = xml_content(slide_root, slide_part, package.resolve)
            except MalformedXmlError:
                slides.append(make_slide(number, [], [], [{"code": "slide_parse_failed"}]))
                continue
            note_blocks = []
            if notes:
                refs = package.of_kind(slide_part, "notesSlide")
                if len(refs) > 1:
                    raise ValueError("Ambiguous notes relationship")
                if refs:
                    try:
                        note = package.resolve(slide_part, refs[0], "notesSlide")
                    except MalformedXmlError:
                        note = None
                    if note:
                        if note[0] in note_owners:
                            raise ValueError("Multiple presentation slides reference the same notes part")
                        note_owners.add(note[0])
                        back_refs = package.of_kind(note[0], "slide")
                        if back_refs and (len(back_refs) != 1 or package.rels(note[0])[back_refs[0]][1] != slide_part):
                            raise ValueError("Notes point to a different slide")
                        try:
                            note_blocks, gaps = xml_content(note[1], note[0], package.resolve, notes=True)
                            issues.extend({**gap, "scope": "notes"} for gap in gaps)
                        except MalformedXmlError:
                            issues.append({"code": "notes_unavailable"})
                    else:
                        issues.append({"code": "notes_unavailable"})
            slides.append(make_slide(number, blocks, note_blocks, issues))
        return slides, global_issues
