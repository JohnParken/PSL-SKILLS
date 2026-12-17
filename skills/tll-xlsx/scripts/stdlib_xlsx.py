#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""openpyxl + pandas backed XLSX/XLSM/CSV bounded reading, preview, formula audit, creation, local editing, and subset calculation.

See references/write-and-edit.md for the JSON contract.
"""
from bisect import bisect_left
import copy
import csv
import io
import posixpath
import re
import sys
import zipfile
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

# Explicit local import also works when launched with python -I -S -B.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from formula_engine import FormulaError, evaluate
from xlsx_xml import parse_xml
from stdlib_xlsx_input import (MAX_CELLS, MAX_CSV_BYTES, MAX_CSV_FIELD, MAX_JSON_DEPTH,
                               _col_letters, _expand_sheet_rows, address, check_json_depth, clean_text,
                               parse_spec, read_spec, validate_spec as _validate_spec)

class UnsupportedInputError(ValueError):
    """The input is outside native spreadsheet reading support."""


WPS_UNSUPPORTED_MESSAGE = '不支持读取 WPS 格式：.wps 使用 wps skill，.et/.ett 使用 et skill；请依据实际主入口定位，本入口不会自动调用。'

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
NS = "{" + MAIN + "}"
MAX_BYTES = 128 * 1024 * 1024
MAX_MEMBERS = 10000
MAX_INPUT_WARNING_SAMPLES = 5
SPECIAL_FORMULA_NOT_EVALUATED = "Shared/array/special formulas are not evaluated"


def xml(data):
    return parse_xml(data)






def formula_like_literal_warnings(sheets):
    """Summarize submitted literal values that look like formulas, without retaining values."""
    count = 0
    cells = []
    for sheet in sheets:
        for ref, entry in sheet["cells"].items():
            value = entry.get("value") if "value" in entry else None
            if isinstance(value, str) and value.startswith("="):
                count += 1
                if len(cells) < MAX_INPUT_WARNING_SAMPLES:
                    cells.append({"sheet": sheet["name"], "cell": ref.upper()})
    if not count:
        return []
    return [{
        "code": "formula_like_literal",
        "message": "This value starts with '=' and will be stored as text; use the 'formula' field if you want it calculated.",
        "count": count,
        "cells": cells,
    }]


def numeric(value):
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Non-finite numbers are not supported")
    # Bound serialization and avoid gigantic decimal representations.
    if result and not -307 <= result.adjusted() <= 307:
        raise ValueError("Number outside supported XLSX numeric range")
    return result


def encoded_xml(root):
    """Serialize generated trees with local, deterministic namespace bindings.

    Do not mutate ElementTree's process-global namespace registry or the caller's
    tree. Existing-file edits use their separate namespace-preserving DOM path.
    """
    root = copy.deepcopy(root)
    default_uri = root.tag.split("}", 1)[0].lstrip("{")
    prefixes = {MAIN: "x", REL: "r", PKG: "p", CT: "ct",
                "http://www.w3.org/XML/1998/namespace": "xml"}
    if default_uri not in (MAIN, PKG, CT):
        raise ValueError("Unsupported generated XML root namespace")
    bindings = {"": default_uri}

    def qualified(name, attribute=False):
        if not name.startswith("{"):
            return name
        uri, local = name[1:].split("}", 1)
        if uri not in prefixes:
            raise ValueError("Unsupported generated XML namespace: " + uri)
        prefix = "" if uri == default_uri and not attribute else prefixes[uri]
        if prefix != "xml":
            bindings[prefix] = uri
        return prefix + ":" + local if prefix else local

    for node in root.iter():
        node.tag = qualified(node.tag)
        attributes = {}
        for name, value in node.attrib.items():
            attributes[qualified(name, attribute=True)] = value
        node.attrib = attributes
    for prefix, uri in bindings.items():
        root.set("xmlns:" + prefix if prefix else "xmlns", uri)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8")


def relation_target(base, target):
    path = posixpath.normpath(target.lstrip("/") if target.startswith("/")
                             else posixpath.join(posixpath.dirname(base), target))
    if path.startswith("../") or "\\" in path:
        raise ValueError("Invalid package relationship target")
    return path


class _WriteIndex:
    """Operation-local lookup for ordered DOM siblings; unusual layouts use the old scan.

    Never retain this across patch/calculate calls: callers can directly edit the
    exposed DOM between operations. Indexing only locates nodes, not their values.
    """

    def __init__(self, parent, local, key):
        self.parent = parent
        self.nodes = [n for n in parent.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == local]
        self.keys = [key(n) for n in self.nodes]
        if any(a >= b for a, b in zip(self.keys, self.keys[1:])):
            raise ValueError("Unordered or duplicate DOM siblings")
        self.by_key = dict(zip(self.keys, self.nodes))
        self.children = {}

    def insert(self, key, node):
        position = bisect_left(self.keys, key)
        later = self.nodes[position] if position < len(self.nodes) else None
        self.parent.insertBefore(node, later)
        self.keys.insert(position, key)
        self.nodes.insert(position, node)
        self.by_key[key] = node


class Workbook:
    """Open or create a workbook while keeping source and delivery state distinct."""

    # Presence is significant. Only loaded workbooks carry preservation evidence.
    original_parts: dict[str, bytes]
    original_sheets: dict
    requested_styles: dict
    requested_formats: dict
    inherited_cells: set

    # These fields become available at their respective creation or publication steps.
    _creating_now: bool
    _created_here: bool
    _pending_charts_spec: dict | None
    appearance_report: dict | None
    input_warnings: list
    publication: dict
    ai_notice_result: dict

    def __init__(self, parts, infos=None):
        self.parts = parts
        self.infos = infos or {}
        self.changed = set()
        self._edit_status = None
        self._creation_status = "success"
        self.delivery_receipt = None
        self._source_name = None
        self.documents = {}
        self.sheets = {}
        self.cells = {}
        self.date1904 = False
        self.full_precision = True
        self._index()

    @classmethod
    def load(cls, path):
        if Path(path).suffix.lower() in (".wps", ".et", ".ett"):
            raise UnsupportedInputError(WPS_UNSUPPORTED_MESSAGE)
        if Path(path).suffix.lower() not in (".xlsx", ".xlsm"):
            raise ValueError("Only .xlsx and .xlsm packages are supported")
        with open(path, "rb") as probe:
            if probe.read(8) == bytes.fromhex("d0cf11e0a1b11ae1"):
                raise UnsupportedInputError("不支持读取 CFB 二进制内容；它不是原生 XLSX/XLSM，请按实际内容确认文字或表格并分别使用 wps skill 或 et skill；CFB 签名不证明 WPS 来源。")
        book = cls._load_archive(path)
        book._source_name = Path(path).name
        return book

    @classmethod
    def from_bytes(cls, data, source):
        """Parse a caller-owned immutable snapshot with the same package checks."""
        if Path(source).suffix.lower() not in (".xlsx", ".xlsm"):
            raise ValueError("Read views support only native .xlsx/.xlsm")
        if data[:8] == bytes.fromhex("d0cf11e0a1b11ae1"):
            raise UnsupportedInputError("不支持读取 CFB 二进制内容；它不是原生 XLSX/XLSM，请按实际内容确认文字或表格并分别使用 wps skill 或 et skill；CFB 签名不证明 WPS 来源。")
        book = cls._load_archive(io.BytesIO(data))
        book._source_name = Path(source).name
        return book

    @classmethod
    def _load_archive(cls, source, **options):
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_MEMBERS or sum(i.file_size for i in infos) > MAX_BYTES:
                raise ValueError("Workbook exceeds package limits")
            names = [i.filename for i in infos]
            if len(set(names)) != len(names):
                raise ValueError("Duplicate ZIP members")
            if any(n.startswith("/") or "\\" in n or ".." in n.split("/") for n in names):
                raise ValueError("Unsafe ZIP member name")
            if any(n.startswith("_xmlsignatures/") for n in names):
                raise ValueError("Signed workbooks are not supported for this workflow")
            parts = {i.filename: archive.read(i) for i in infos}
        book = cls(parts, {i.filename: i for i in infos}, **options)
        # Store references to immutable ZIP payloads, never the live mutable XML documents.
        book.original_parts = parts.copy()
        book.original_sheets = book.sheets.copy()
        book.requested_styles = {}
        book.requested_formats = {}
        book.inherited_cells = set()
        return book

    @classmethod
    def create(cls, spec, appearance=None, *, column_widths=None, date1904=False):
        if appearance is not None and column_widths is not None:
            raise ValueError('Set column widths inside appearance when providing appearance settings')
        default_layout = appearance is None or isinstance(appearance, dict) and appearance.get('preset') == 'default'
        sheets = validate_spec(spec, allow_charts=True)
        normalized_spec = {"sheets": sheets}
        template = Path(__file__).resolve().parent.parent / "assets" / "minimal_xlsx"
        # Source asset names satisfy skill naming rules; ZIP names follow OOXML.
        # Restore names in memory, never by renaming files in the installed skill.
        package_names = {
            "content_types.xml": "[Content_Types].xml",
            "_rels/root.rels": "_rels/.rels",
        }
        parts = {}
        for path in template.rglob("*"):
            if path.is_file():
                source_name = path.relative_to(template).as_posix()
                package_name = package_names.get(source_name, source_name)
                if package_name in parts:
                    raise ValueError("Duplicate template package member: " + package_name)
                parts[package_name] = path.read_bytes()
        wb = ET.Element(NS + "workbook")
        if date1904:
            ET.SubElement(wb, NS + "workbookPr", {"date1904": "1"})
        listing = ET.SubElement(wb, NS + "sheets")
        rels = ET.Element("{" + PKG + "}Relationships")
        types = xml(parts["[Content_Types].xml"])
        for item in list(types):
            if item.get("PartName", "").startswith("/xl/worksheets/"):
                types.remove(item)
        for name in list(parts):
            if name.startswith("xl/worksheets/"):
                del parts[name]
        for index, sheet in enumerate(sheets, 1):
            part = "xl/worksheets/sheet%d.xml" % index
            ET.SubElement(listing, NS + "sheet", {
                "name": sheet["name"], "sheetId": str(index), "{" + REL + "}id": "s%d" % index})
            ET.SubElement(rels, "{" + PKG + "}Relationship", {
                "Id": "s%d" % index, "Type": REL + "/worksheet", "Target": "worksheets/sheet%d.xml" % index})
            ET.SubElement(types, "{" + CT + "}Override", {
                "PartName": "/" + part, "ContentType": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"})
            worksheet = ET.Element(NS + "worksheet")
            properties = ET.SubElement(worksheet, NS + "sheetPr")
            ET.SubElement(properties, NS + "pageSetUpPr", {"fitToPage": "1"})
            ET.SubElement(worksheet, NS + "sheetData")
            print_setup = {"fitToWidth": "1", "fitToHeight": "0"}
            if default_layout or sheet.get("charts"):
                print_setup.update(paperSize="9", orientation="landscape")
            ET.SubElement(worksheet, NS + "pageSetup", print_setup)
            parts[part] = encoded_xml(worksheet)
        for name, kind in (("styles", "styles"), ("sharedStrings", "sharedStrings")):
            ET.SubElement(rels, "{" + PKG + "}Relationship", {
                "Id": name, "Type": REL + "/" + kind, "Target": name + ".xml"})
        # Generate the package entrypoint for the newly created workbook.
        root_rels = ET.Element("{" + PKG + "}Relationships")
        ET.SubElement(root_rels, "{" + PKG + "}Relationship", {
            "Id": "workbook", "Type": REL + "/officeDocument", "Target": "xl/workbook.xml"})
        parts["_rels/.rels"] = encoded_xml(root_rels)
        parts["xl/workbook.xml"] = encoded_xml(wb)
        parts["xl/_rels/workbook.xml.rels"] = encoded_xml(rels)
        parts["[Content_Types].xml"] = encoded_xml(types)
        book = cls(parts)
        book._creating_now = True
        book.patch(normalized_spec, _allow_charts=True)
        book._creating_now = False
        book._created_here = True
        book._pending_charts_spec = copy.deepcopy(normalized_spec) if any(s.get("charts") for s in sheets) else None
        book.appearance_report = None
        if default_layout:
            from xlsx_default_layout import apply_default_layout
            apply_default_layout(book, normalized_spec, column_widths=column_widths, appearance=appearance)
        else:
            from xlsx_appearance import apply_appearance
            book.appearance_report = apply_appearance(book, appearance, normalized_spec)
        if any("number_format" in e for s in sheets for e in s["cells"].values()):
            from tl_openpyxl_write import apply_cell_number_formats
            apply_cell_number_formats(book, normalized_spec)
        return book

    def _index(self):
        root = xml(self.parts["xl/workbook.xml"])
        if root.tag != NS + "workbook":
            raise ValueError("Only transitional OOXML workbooks are supported")
        props = root.find(NS + "workbookPr")
        self.date1904 = props is not None and props.get("date1904") in ("1", "true")
        calc = root.find(NS + "calcPr")
        self.full_precision = calc is None or calc.get("fullPrecision") not in ("0", "false")
        rels = {r.get("Id"): r for r in xml(self.parts["xl/_rels/workbook.xml.rels"])}
        strings = []
        for rel in rels.values():
            if rel.get("Type", "").endswith("/sharedStrings"):
                shared_path = relation_target("xl/workbook.xml", rel.get("Target", ""))
                strings = ["".join(t.text or "" for t in item.iter(NS + "t"))
                           for item in xml(self.parts[shared_path])]
        self.cells = {}
        self.sheets = {}
        count = 0
        for sheet in root.findall(NS + "sheets/" + NS + "sheet"):
            name = sheet.get("name")
            if not name or name.casefold() in (s.casefold() for s in self.sheets):
                raise ValueError("Missing or duplicate sheet name")
            rel = rels[sheet.get("{" + REL + "}id")]
            if rel.get("TargetMode") == "External" or not rel.get("Type", "").endswith("/worksheet"):
                raise ValueError("Only internal worksheets are supported")
            part = relation_target("xl/workbook.xml", rel.get("Target", ""))
            self.sheets[name] = part
            sheet_cells = {}
            tree = xml(self.parts[part])
            for row in tree.findall(NS + "sheetData/" + NS + "row"):
                if row.get("r") is not None and any(len(c) and address(c.get("r", ""))[0] != int(row.get("r")) for c in row.findall(NS + "c")):
                    raise ValueError("Conflicting row coordinates: " + name)
            for cell in tree.findall(NS + "sheetData/" + NS + "row/" + NS + "c"):
                ref = cell.get("r", "").upper()
                address(ref)
                if ref in sheet_cells:
                    raise ValueError("Duplicate cell: " + name + "!" + ref)
                formula = cell.find(NS + "f")
                v = cell.find(NS + "v")
                kind = cell.get("t", "n")
                text = v.text if v is not None else None
                value = None
                if kind == "inlineStr":
                    value = "".join(t.text or "" for t in cell.findall(NS + "is/" + NS + "t"))
                    if not value:
                        value = "".join(t.text or "" for t in cell.findall(NS + "is/" + NS + "r/" + NS + "t"))
                elif kind == "str" and v is not None:
                    # An empty string result has a present but empty <v/>.
                    # A missing <v> still means a missing formula cache.
                    value = text or ""
                elif text is not None:
                    if kind == "s":
                        index = int(text)
                        if not 0 <= index < len(strings):
                            raise ValueError("Invalid shared string index")
                        value = strings[index]
                    elif kind == "b":
                        if text not in ("0", "1"):
                            raise ValueError("Invalid boolean value")
                        value = text == "1"
                    elif kind in ("str", "e", "d"):
                        value = text
                    elif kind == "n":
                        value = numeric(text)
                    else:
                        raise ValueError("Unknown cell type: " + kind)
                sheet_cells[ref] = {"value": value, "type": kind, "style": cell.get("s", "0"),
                                    "formula": formula.text or "" if formula is not None else None,
                                    "formula_attributes": dict(formula.attrib) if formula is not None else {},
                                    "cache_status": "unverified" if formula is not None and v is not None and (text is not None or kind == "str") else
                                    "missing" if formula is not None else "not_applicable"}
                count += 1
                if count > MAX_CELLS:
                    raise ValueError("Workbook exceeds cell limit")
            self.cells[name] = sheet_cells

    def document(self, part):
        if part not in self.documents:
            self.documents[part] = parse_xml(self.parts[part], dom=True)
        return self.documents[part]

    @staticmethod
    def element(doc, local):
        prefix = doc.documentElement.prefix
        return doc.createElementNS(MAIN, (prefix + ":" if prefix else "") + local)

    def cell_node(self, sheet, ref):
        doc = self.document(self.sheets[sheet])
        data = doc.getElementsByTagNameNS(MAIN, "sheetData")[0]
        row_num, col_num = address(ref)
        rows = [n for n in data.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == "row"]
        row = next((n for n in rows if int(n.getAttribute("r")) == row_num), None)
        if row is None:
            row = self.element(doc, "row")
            row.setAttribute("r", str(row_num))
            later = next((n for n in rows if int(n.getAttribute("r")) > row_num), None)
            data.insertBefore(row, later)
        nodes = [n for n in row.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == "c"]
        cell = next((n for n in nodes if n.getAttribute("r").upper() == ref), None)
        if cell is None:
            cell = self.element(doc, "c")
            cell.setAttribute("r", ref)
            later = next((n for n in nodes if address(n.getAttribute("r"))[1] > col_num), None)
            row.insertBefore(cell, later)
        self.changed.add(self.sheets[sheet])
        return doc, cell

    def _write_cell_node(self, sheet, ref, indexes):
        """Use fresh batch indexes without changing the public DOM mutation path."""
        part = self.sheets[sheet]
        doc = self.document(part)
        row_num, col_num = address(ref)
        if part not in indexes:
            data = doc.getElementsByTagNameNS(MAIN, "sheetData")[0]
            try:
                indexes[part] = _WriteIndex(data, "row", lambda n: int(n.getAttribute("r")))
            except ValueError:
                indexes[part] = None
        rows = indexes[part]
        if rows is None:
            return self.cell_node(sheet, ref)
        row = rows.by_key.get(row_num)
        if row is None:
            row = self.element(doc, "row")
            row.setAttribute("r", str(row_num))
            rows.insert(row_num, row)
        if row_num not in rows.children:
            try:
                cells = _WriteIndex(row, "c", lambda n: address(n.getAttribute("r"))[1])
                # The legacy search compares the full address, not just its column.
                if any(address(n.getAttribute("r"))[0] != row_num for n in cells.nodes):
                    raise ValueError("Cell address does not match its row")
                rows.children[row_num] = cells
            except ValueError:
                rows.children[row_num] = None
        cells = rows.children[row_num]
        if cells is None or ref != ref.upper():
            # Fallback can insert siblings; discard this sheet's index afterwards.
            indexes[part] = None
            return self.cell_node(sheet, ref)
        cell = cells.by_key.get(col_num)
        if cell is None:
            cell = self.element(doc, "c")
            cell.setAttribute("r", ref)
            cells.insert(col_num, cell)
        self.changed.add(part)
        return doc, cell

    def put_value(self, doc, cell, value, cache=False):
        for child in list(cell.childNodes):
            if child.nodeType == child.ELEMENT_NODE and child.localName in ("v", "is"):
                cell.removeChild(child)
        if cell.hasAttribute("t"):
            cell.removeAttribute("t")
        if value is None:
            return
        if isinstance(value, bool):
            cell.setAttribute("t", "b")
            text = "1" if value else "0"
        elif isinstance(value, (Decimal, int, float)):
            number = numeric(value)
            # A zero can carry an arbitrarily large exponent. Avoid expanding
            # it when writing fixed-point formula caches.
            text = str(number)
            if cache:
                text = "0" if number.is_zero() else format(number, "f")
        elif isinstance(value, str):
            clean_text(value)
            if cache:
                cell.setAttribute("t", "str")
                text = value
            else:
                cell.setAttribute("t", "inlineStr")
                inline = self.element(doc, "is")
                node = self.element(doc, "t")
                node.setAttribute("xml:space", "preserve")
                node.appendChild(doc.createTextNode(value))
                inline.appendChild(node)
                cell.insertBefore(inline, next((n for n in cell.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == "extLst"), None))
                return
        else:
            raise ValueError("Cell values must be JSON scalar values")
        node = self.element(doc, "v")
        node.appendChild(doc.createTextNode(text))
        cell.insertBefore(node, next((n for n in cell.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName == "extLst"), None))

    def patch(self, spec, *, allow_shared_formulas=False, preserve_caches=False, _allow_charts=False):
        # A failed patch can leave partially updated XML. Allow in-memory diagnostics,
        # but even another successful patch must not publish that instance.
        tracking_edit = not getattr(self, "_creating_now", False) and self._edit_status != "patch_failed"
        if tracking_edit:
            self._edit_status = "patch_failed"
        indexes = {}
        styles = None
        sheets = validate_spec(spec, allow_charts=_allow_charts)
        from xlsx_content_guard import remember
        remember(self, sheets, tracking_edit)
        if tracking_edit and hasattr(self, 'original_parts'):
            from xlsx_format_guard import prepare_patch
            prepare_patch(self, sheets)
        if preserve_caches:
            for item in sheets:
                cells = self.cells.get(item["name"], {})
                for ref, entry in item["cells"].items():
                    existing = cells.get(ref.upper())
                    if "formula" in entry or (existing is not None and existing["formula"] is not None):
                        raise ValueError("--preserve-caches only edits ordinary cells: " + item["name"] + "!" + ref)
        format_targets = [] if getattr(self, "_creating_now", False) else [
            (item["name"], ref.upper()) for item in sheets if item["name"] in self.cells
            for ref, entry in item["cells"].items() if "number_format" in entry and "style" not in entry
        ]
        inherited_formats = {}
        if format_targets:
            from tl_openpyxl_write import inherited_number_format_bases
            inherited_formats = inherited_number_format_bases(self, format_targets)
        self.input_warnings = formula_like_literal_warnings(sheets)
        for item in sheets:
            sheet = item["name"]
            if sheet not in self.sheets:
                raise ValueError("Patch cannot add sheets: " + sheet)
            tree = xml(self.parts[self.sheets[sheet]])
            special_cells = [
                (r, c) for r, c in self.cells[sheet].items() if c["formula_attributes"]
            ]
            if special_cells and not (allow_shared_formulas or preserve_caches):
                raise ValueError("Editing sheets with shared/array/special formulas is not supported")
            protected_spans = []
            if special_cells:
                for sp_ref, sp_cell in special_cells:
                    sr, sc = address(sp_ref)
                    protected_spans.append((sr, sc, sr, sc))
                    span_ref = sp_cell["formula_attributes"].get("ref")
                    if span_ref:
                        sp_first, sp_last = span_ref.split(":") if ":" in span_ref else (span_ref, span_ref)
                        sr1, sc1 = address(sp_first)
                        sr2, sc2 = address(sp_last)
                        protected_spans.append((sr1, sc1, sr2, sc2))
            merges = [n.get("ref") for n in tree.findall(NS + "mergeCells/" + NS + "mergeCell")]
            for ref, entry in item["cells"].items():
                ref = ref.upper()
                row, col = address(ref)
                for sr1, sc1, sr2, sc2 in protected_spans:
                    if sr1 <= row <= sr2 and sc1 <= col <= sc2:
                        raise ValueError("Cannot overwrite a shared/array/special formula cell or range: " + ref)
                for merged in merges:
                    first, last = merged.split(":") if ":" in merged else (merged, merged)
                    r1, c1 = address(first)
                    r2, c2 = address(last)
                    if r1 <= row <= r2 and c1 <= col <= c2 and ref != first:
                        raise ValueError("Write only the merged cell anchor: " + first)
                doc, node = self._write_cell_node(sheet, ref, indexes)
                if "style" in entry:
                    style = entry["style"]
                    if styles is None:
                        styles = xml(self.parts["xl/styles.xml"]).find(NS + "cellXfs")
                    if styles is None or type(style) is not int or not 0 <= style < len(styles):
                        raise ValueError("Invalid style index")
                    node.setAttribute("s", str(style))
                for child in list(node.childNodes):
                    if child.nodeType == child.ELEMENT_NODE and child.localName == "f":
                        node.removeChild(child)
                self.put_value(doc, node, entry.get("value"))
                if "formula" in entry:
                    formula = entry["formula"]
                    if not isinstance(formula, str) or not formula.lstrip("=").strip():
                        raise ValueError("Formula must be nonempty text")
                    clean_text(formula)
                    f = self.element(doc, "f")
                    f.appendChild(doc.createTextNode(formula[1:] if formula.startswith("=") else formula))
                    node.insertBefore(f, node.firstChild)
            # Replacing stored cells in preservation mode cannot expand the extent.
            if not preserve_caches or any(ref.upper() not in self.cells[sheet] for ref in item["cells"]):
                doc = self.document(self.sheets[sheet])
                for node in list(doc.getElementsByTagNameNS(MAIN, "dimension")):
                    node.parentNode.removeChild(node)
        self.flush()
        self._index()
        if not getattr(self, "_creating_now", False) and any(
            "number_format" in e for s in sheets for e in s["cells"].values()
        ):
            from tl_openpyxl_write import apply_cell_number_formats
            apply_cell_number_formats(self, {"sheets": sheets}, inherited_formats)
        if tracking_edit:
            self._edit_status = "edited"

    def flush(self):
        for part, doc in self.documents.items():
            self.parts[part] = doc.toxml(encoding="utf-8")

    def calculate(self, values_only=False, *, preserve_special_caches=False):
        # Diagnostics may still inspect a rejected edit, but must not make it publishable.
        tracking_edit = self._edit_status != "patch_failed" and (self._source_name is not None or self.requires_edit_delivery)
        if tracking_edit:
            self._edit_status = "failed"
        else:
            self._creation_status = "failed"
        results, active, failures = {}, set(), {}
        canonical = {s.casefold(): s for s in self.sheets}

        def resolve(sheet, ref):
            name = canonical.get(sheet.casefold())
            if name is None:
                raise FormulaError("calculation_error", "Missing sheet: " + sheet)
            key = (name, ref)
            if key in results:
                return results[key]
            if key in failures:
                raise failures[key]
            if key in active:
                raise FormulaError("cycle", "Circular reference: %s!%s" % key)
            cell = self.cells[name].get(ref)
            if cell is None:
                return None
            if cell["formula"] is None:
                if cell["type"] == "e":
                    raise FormulaError("calculation_error", "Existing error: " + str(cell["value"]))
                if cell["type"] == "d":
                    raise FormulaError("unsupported", "ISO date arithmetic is unsupported")
                return cell["value"]
            if len(active) >= 100:
                raise FormulaError("unsupported", "Dependency depth exceeds 100")
            active.add(key)
            try:
                if not self.full_precision:
                    raise FormulaError("unsupported", "Precision-as-displayed calculation is unsupported")
                if cell["formula_attributes"]:
                    raise FormulaError("unsupported", SPECIAL_FORMULA_NOT_EVALUATED)
                result = evaluate(cell["formula"], name, resolve)
                if result is None:
                    result = Decimal(0)
                if isinstance(result, Decimal):
                    numeric(result)
                results[key] = result
                return result
            except FormulaError as exc:
                failures[key] = exc
                raise
            except (ValueError, ArithmeticError, RecursionError) as exc:
                error = FormulaError("calculation_error", str(exc))
                failures[key] = error
                raise error from exc
            finally:
                active.remove(key)

        formula_keys = [(s, ref) for s, cells in self.cells.items() for ref, c in cells.items() if c["formula"] is not None]
        errors = []
        for sheet, cells in self.cells.items():
            for ref, cell in cells.items():
                if cell["formula"] is None and cell["type"] == "e":
                    errors.append({"sheet": sheet, "cell": ref, "code": "calculation_error", "message": "Existing error: " + str(cell["value"])})
        for sheet, ref in formula_keys:
            try:
                resolve(sheet, ref)
            except FormulaError as exc:
                errors.append({"sheet": sheet, "cell": ref, "code": exc.code, "message": str(exc)})
        fatal = any(e["code"] != "unsupported" for e in errors)
        report = {"status": "failed" if fatal else "incomplete" if errors else "calculated_subset",
                  "engine": "python_decimal_subset", "formula_count": len(formula_keys),
                  "calculated_count": len(results), "issues": errors,
                  "output_written": False, "excel_equivalence_verified": False,
                  "retained_not_refreshed": [kind for kind in ("charts", "pivotTables", "pivotCache", "externalLinks")
                                             if any(p.startswith("xl/" + kind) for p in self.parts)]}
        if fatal or values_only and errors:
            report["status"] = "failed"
            return report
        indexes = {}
        retained_caches = 0
        for sheet, ref in formula_keys:
            cell = self.cells[sheet][ref]
            failure = failures.get((sheet, ref))
            if preserve_special_caches and (cell["formula_attributes"] or (
                    failure is not None and failure.code == "unsupported" and str(failure) == SPECIAL_FORMULA_NOT_EVALUATED)):
                # Do not touch the original cache or formula markup. Resolve
                # rejects special formulas and dependent formulas propagate that failure.
                retained_caches += cell["cache_status"] == "unverified"
                continue
            doc, node = self._write_cell_node(sheet, ref, indexes)
            # Other unknown formulas do not retain potentially stale caches.
            result = results.get((sheet, ref))
            # Excel's direct blank reference yields zero; evaluator returns None for blank.
            if (sheet, ref) in results and result is None:
                result = Decimal(0)
            self.put_value(doc, node, result, cache=not values_only)
            if values_only:
                for child in list(node.childNodes):
                    if child.nodeType == child.ELEMENT_NODE and child.localName == "f":
                        node.removeChild(child)
        if formula_keys:
            doc = self.document("xl/workbook.xml")
            calc = doc.getElementsByTagNameNS(MAIN, "calcPr")
            node = calc[0] if calc else self.element(doc, "calcPr")
            if not calc:
                # calcPr precedes these optional workbook children in OOXML order.
                later = {"oleSize", "customWorkbookViews", "pivotCaches", "smartTagPr", "smartTagTypes", "webPublishing", "fileRecoveryPr", "webPublishObjects", "extLst"}
                anchor = next((n for n in doc.documentElement.childNodes if n.nodeType == n.ELEMENT_NODE and n.localName in later), None)
                doc.documentElement.insertBefore(node, anchor)
            for key, val in {"calcMode": "auto", "fullCalcOnLoad": "1", "forceFullCalc": "1"}.items():
                node.setAttribute(key, val)
            self.changed.add("xl/workbook.xml")
            self.drop_calc_chain()
        if retained_caches:
            report["retained_unverified_formula_cache_count"] = retained_caches
        self.flush()
        # Refresh values and removed formulas for subsequent inspection/analysis.
        # Stored caches remain unverified without this calculation's report.
        self._index()
        if getattr(self, "_pending_charts_spec", None) is not None:
            from tl_openpyxl_write import attach_charts_to_created_book
            attach_charts_to_created_book(self, self._pending_charts_spec)
            self._pending_charts_spec = None
        if tracking_edit:
            self._edit_status = report["status"]
        else:
            self._creation_status = report["status"]
        report["changed_parts"] = sorted(self.changed)
        return report

    def drop_calc_chain(self):
        path = "xl/_rels/workbook.xml.rels"
        doc = parse_xml(self.parts[path], dom=True)
        removed = set()
        for rel in list(doc.getElementsByTagNameNS(PKG, "Relationship")):
            if rel.getAttribute("Type").endswith("/calcChain"):
                part = relation_target("xl/workbook.xml", rel.getAttribute("Target"))
                removed.add(part)
                self.parts.pop(part, None)
                rel.parentNode.removeChild(rel)
        if not removed:
            return
        self.parts[path] = doc.toxml(encoding="utf-8")
        types = parse_xml(self.parts["[Content_Types].xml"], dom=True)
        for node in list(types.getElementsByTagNameNS(CT, "Override")):
            if node.getAttribute("PartName").lstrip("/") in removed:
                node.parentNode.removeChild(node)
        self.parts["[Content_Types].xml"] = types.toxml(encoding="utf-8")
        self.changed.update(removed | {path, "[Content_Types].xml"})

    @property
    def requires_edit_delivery(self):
        """An explicit edit or recalculation of an input cannot use the raw save path."""
        return self._edit_status is not None

    def save(self, path, *, ai_notice=False, ai_notice_cell=None):
        """Return a digest. Hosted saves require notice and expose delivery_receipt."""
        if self.requires_edit_delivery:
            raise ValueError("Edited workbooks require run_xlsx_task.py --edit / --continue-edit or publish_edit()")
        import os
        self.delivery_receipt = None
        if ai_notice is not False or ai_notice_cell is not None or "ROUTER_CONFIG_VARIABLES" in os.environ:
            return self.publish_delivery(path, ai_notice=ai_notice, ai_notice_cell=ai_notice_cell)["sha256"]
        return self._save_for_delivery(path)

    def publish_edit(self, path, *, ai_notice=False, ai_notice_cell=None, protected_inputs=()):
        """Publish a separate edited workbook and return its verified delivery receipt."""
        if self._edit_status not in ("edited", "calculated_subset", "incomplete"):
            raise ValueError("Expected a successful edit or recalculation before publication")
        return self.publish_delivery(path, ai_notice=ai_notice, ai_notice_cell=ai_notice_cell, protected_inputs=protected_inputs)

    def publish_delivery(self, path, *, ai_notice=False, ai_notice_cell=None, protected_inputs=(), verify_content=None):
        """Write, verify and archive one workbook, including a fresh creation."""
        from xlsx_ai_notice import normalize_options, require_delivery_notice
        from _artifact_runtime.archive_delivery import validate_input_path
        from xlsx_delivery import finish_delivery, unused_output, verify_delivery_output

        self.delivery_receipt = None
        status = self._edit_status or self._creation_status
        if status not in ("success", "edited", "calculated_subset", "incomplete"):
            raise ValueError("Expected a successful edit or calculation before publication")
        if not isinstance(protected_inputs, (list, tuple)):
            raise ValueError("protected_inputs must be a list of input filenames")
        protected = [validate_input_path(Path(item)) for item in protected_inputs]
        if self._source_name:
            protected.append(Path(self._source_name))
        output = unused_output(path, protected)
        require_delivery_notice(output, normalize_options(ai_notice, ai_notice_cell))
        digest = self._save_for_delivery(output, ai_notice=ai_notice, ai_notice_cell=ai_notice_cell, verify_content=verify_content)
        if Workbook.load(output).parts != self.parts:
            raise ValueError("Written package does not match validated package")
        verify_delivery_output(output, self.publication)
        result = dict(self.publication, status=status, output=str(output), sha256=digest,
                      verification="written_package_passed", ai_notice=self.ai_notice_result)
        finish_delivery(result, output, protected)
        result["delivery_required"] = not result["archive_verified"]
        self.delivery_receipt = result
        return result

    def _save_for_delivery(self, path, *, ai_notice=False, ai_notice_cell=None, verify_content=None):
        """Serialize once. The owning CLI, workflow batch or publish_edit must finish delivery."""
        from xlsx_delivery import active_edit, publish_output_bytes, unused_output, validate_delivery_output
        path = validate_delivery_output(path)
        self.publication = {}
        if active_edit(path) is None:
            unused_output(path)
        self.flush()
        if getattr(self, "_created_here", False):
            # DOM edits during calculation emit lowercase encoding names. Only
            # normalize new reports; preserve existing-file parts as contracted.
            for name, data in self.parts.items():
                if name.endswith((".xml", ".rels")):
                    data = re.sub(br'^<\?xml\s+[^?]*\?>\s*', b'', data, count=1)
                    self.parts[name] = b'<?xml version="1.0" encoding="UTF-8"?>\n' + data
        if path.suffix.lower() not in (".xlsx", ".xlsm"):
            raise ValueError("Output must be .xlsx or .xlsm")
        macro = b"macroEnabled" in self.parts["[Content_Types].xml"]
        if macro != (path.suffix.lower() == ".xlsm"):
            raise ValueError("Output extension must match workbook macro content type")
        from xlsx_ai_notice import apply_notice, options_for_save, require_xlsx_output, verify_serialized_notice
        notice_options = options_for_save(path, ai_notice, ai_notice_cell)
        require_xlsx_output(path, notice_options)
        notice_receipt = apply_notice(self, notice_options) if notice_options is not None else None
        if notice_receipt is not None:
            self.flush()
        for name, data in self.parts.items():
            if name.endswith((".xml", ".rels")):
                xml(data)
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in self.parts.items():
                archive.writestr(self.infos.get(name, name), data)
        serialized = payload.getvalue()
        if notice_receipt is not None:
            verify_serialized_notice(serialized, notice_receipt)
        content = {}
        guarded = hasattr(self, 'content_targets') and (notice_options is not None or getattr(self, 'content_policy', None))
        original = hasattr(self, 'original_parts') and (notice_options is not None or self.requires_edit_delivery)
        if guarded or verify_content is not None or original:
            candidate = Workbook.from_bytes(serialized, path)
            if original:
                from xlsx_format_guard import verify_format
                content['format_preservation'] = verify_format(self, candidate, notice_receipt)
            if verify_content is not None:
                verify_content(candidate, notice_receipt)
            if guarded:
                from xlsx_content_guard import verify
                content.update(verify(self, candidate, getattr(self, 'content_policy', {}), mapped=getattr(self, 'mapped_content', False)))
        if not original and notice_options is not None:
            content['format_preservation'] = {'required': False, 'mode': 'new_workbook'}
        self.publication = publish_output_bytes(path, serialized, replace_owned=True)
        self.publication.update(content)
        if notice_receipt is not None:
            self.ai_notice_result = notice_receipt
        elif hasattr(self, "ai_notice_result"):
            del self.ai_notice_result
        return self.publication['published_sha256']

    def inspect(self):
        return {"date_system": "1904" if self.date1904 else "1900", "dates": "numeric serials are not converted",
                "sheets": [{"name": name, "cells": cells} for name, cells in self.cells.items()]}










    # Syntax validity, including mismatched delimiters, remains json.loads' job.








def validate_spec(spec, *, allow_charts=False):
    return _validate_spec(spec, allow_charts=allow_charts, max_cells=MAX_CELLS)


def read_csv(path, encoding="utf-8-sig", delimiter=",", *, data=None):
    if data is None:
        with open(path, "rb") as handle:
            data = handle.read(MAX_CSV_BYTES + 1)
    elif not isinstance(data, bytes):
        raise ValueError("CSV snapshot must be immutable bytes")
    if len(data) > MAX_CSV_BYTES:
        raise ValueError("CSV/TSV exceeds byte limit: " + str(MAX_CSV_BYTES))
    previous_limit = csv.field_size_limit()
    rows = []
    fields = 0
    try:
        csv.field_size_limit(MAX_CSV_FIELD)
        for row in csv.reader(io.StringIO(data.decode(encoding), newline=""), delimiter=delimiter):
            fields += len(row)
            if fields > MAX_CELLS or len(rows) >= MAX_CELLS:
                raise ValueError("CSV/TSV exceeds row/field limit: " + str(MAX_CELLS))
            rows.append(row)
    finally:
        csv.field_size_limit(previous_limit)
    return {"rows": rows, "types": "text"}


def main(*, formal_delivery=False):
    from tl_cli_runner import run_cli
    return run_cli(sys.modules[__name__], formal_delivery=formal_delivery)


if __name__ == "__main__":
    sys.exit(main())
