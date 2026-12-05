#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""openpyxl + pandas backed XLSX/XLSM/CSV bounded reading, preview, formula audit, creation, local editing, and subset calculation.

See references/write-and-edit.md for the JSON contract.
"""
import argparse
from bisect import bisect_left
import copy
import csv
import hashlib
import io
import json
import posixpath
import re
import struct
import sys
import zipfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree as ET

# Explicit local import also works when launched with python -I -S -B.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from formula_engine import FormulaError, evaluate
from xlsx_xml import parse_xml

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
MAX_CELLS = 200000
MAX_CSV_BYTES = 16 * 1024 * 1024
MAX_CSV_FIELD = 131072
MAX_INPUT_WARNING_SAMPLES = 5
SPECIAL_FORMULA_NOT_EVALUATED = "Shared/array/special formulas are not evaluated"


def xml(data):
    return parse_xml(data)


def address(ref):
    if not isinstance(ref, str):
        raise ValueError("Cell addresses must be strings")
    match = re.fullmatch(r"([A-Za-z]{1,3})([1-9][0-9]{0,6})", ref)
    if not match:
        raise ValueError("Invalid cell address: " + ref)
    col = 0
    for char in match[1].upper():
        col = col * 26 + ord(char) - 64
    row = int(match[2])
    if col > 16384 or row > 1048576:
        raise ValueError("Cell address outside XLSX bounds: " + ref)
    return row, col


def clean_text(value):
    if len(value) > 32767 or any(
        ord(c) < 32 and c not in "\t\r\n" or 0xD800 <= ord(c) <= 0xDFFF
        or ord(c) in (0xFFFE, 0xFFFF) for c in value
    ):
        raise ValueError("Invalid XML text or Excel cell text length")
    return value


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
    def __init__(self, parts, infos=None):
        self.parts = parts
        self.infos = infos or {}
        self.changed = set()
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
        return cls._load_archive(path)

    @classmethod
    def from_bytes(cls, data, source):
        """Parse a caller-owned immutable snapshot with the same package checks."""
        if Path(source).suffix.lower() not in (".xlsx", ".xlsm"):
            raise ValueError("Read views support only native .xlsx/.xlsm")
        if data[:8] == bytes.fromhex("d0cf11e0a1b11ae1"):
            raise UnsupportedInputError("不支持读取 CFB 二进制内容；它不是原生 XLSX/XLSM，请按实际内容确认文字或表格并分别使用 wps skill 或 et skill；CFB 签名不证明 WPS 来源。")
        return cls._load_archive(io.BytesIO(data))

    @classmethod
    def _load_archive(cls, source):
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
        return cls(parts, {i.filename: i for i in infos})

    @classmethod
    def create(cls, spec, appearance=None, *, column_widths=None):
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
            for cell in xml(self.parts[part]).findall(NS + "sheetData/" + NS + "row/" + NS + "c"):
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
        indexes = {}
        sheets = validate_spec(spec, allow_charts=_allow_charts)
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

    def flush(self):
        for part, doc in self.documents.items():
            self.parts[part] = doc.toxml(encoding="utf-8")

    def calculate(self, values_only=False, *, preserve_special_caches=False):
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
                raise error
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

    def save(self, path, *, ai_notice=False, ai_notice_cell=None):
        from xlsx_delivery import validate_delivery_output
        path = validate_delivery_output(path)
        self.flush()
        if getattr(self, "_created_here", False):
            # DOM edits during calculation emit lowercase encoding names. Only
            # normalize new reports; preserve existing-file parts as contracted.
            for name, data in self.parts.items():
                if name.endswith((".xml", ".rels")):
                    data = re.sub(br'^<\?xml\s+[^?]*\?>\s*', b'', data, count=1)
                    self.parts[name] = b'<?xml version="1.0" encoding="UTF-8"?>\n' + data
        path = Path(path)
        from xlsx_delivery import publish_output_bytes, active_edit
        base = active_edit(path)
        replace_identity = base[2] if base else None
        if path.exists() and replace_identity is None:
            raise ValueError("Output already exists; choose a new filename")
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
        # Exclusive final creation protects existing files; clean only our own failed output.
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in self.parts.items():
                archive.writestr(self.infos.get(name, name), data)
        serialized = payload.getvalue()
        if notice_receipt is not None:
            verify_serialized_notice(serialized, notice_receipt)
        publish_output_bytes(path, serialized, same_turn_identity=replace_identity)
        if notice_receipt is not None:
            self.ai_notice_result = notice_receipt
        elif hasattr(self, "ai_notice_result"):
            del self.ai_notice_result
        return hashlib.sha256(payload.getbuffer()).hexdigest()

    def inspect(self):
        return {"date_system": "1904" if self.date1904 else "1900", "dates": "numeric serials are not converted",
                "sheets": [{"name": name, "cells": cells} for name, cells in self.cells.items()]}


def _col_letters(col_index):
    name = ""
    value = col_index
    while value > 0:
        value, rem = divmod(value - 1, 26)
        name = chr(65 + rem) + name
    return name


def _expand_sheet_rows(sheet):
    """Expand optional sheet['rows'] + 'start_cell' into standard cell dictionary entries."""
    rows = sheet.get("rows")
    if rows is None:
        return dict(sheet["cells"])
    if not isinstance(rows, list):
        raise ValueError("rows must be a list of row lists")
    start_ref = sheet.get("start_cell", "A1")
    start_row, start_col = address(start_ref)
    expanded = dict(sheet.get("cells") or {})
    for r_off, row_vals in enumerate(rows):
        if not isinstance(row_vals, list):
            raise ValueError("Each entry in rows must be a list")
        for c_off, item in enumerate(row_vals):
            col_num = start_col + c_off
            if col_num > 16384 or start_row + r_off > 1048576:
                raise ValueError("Row expansion exceeds Excel sheet bounds")
            ref = _col_letters(col_num) + str(start_row + r_off)
            if ref in expanded or ref.lower() in {k.lower() for k in expanded}:
                raise ValueError("Duplicate cell address from rows and cells: " + ref)
            if isinstance(item, str) and item.startswith("="):
                raise ValueError(f"Ambiguous formula-like string at {sheet['name']}!{ref}; "
                                 'use {"formula": "..."} for a formula or {"value": "..."} for literal text')
            expanded[ref] = item if isinstance(item, dict) else {"value": item}
    return expanded


def validate_spec(spec, *, allow_charts=False):
    if not isinstance(spec, dict) or set(spec) != {"sheets"} or not isinstance(spec["sheets"], list) or not spec["sheets"]:
        raise ValueError('Expected {"sheets": [{"name": "Sheet1", "cells": {...}}]}')
    seen = set()
    total = 0
    from tl_ooxml_charts import MAX_POINTS
    remaining_chart_points = MAX_POINTS
    allowed_sheet_keys = {"name", "cells", "rows", "start_cell", "charts"} if allow_charts else {"name", "cells", "rows", "start_cell"}
    normalized = []
    supported_sheet_fields = ", ".join(sorted(allowed_sheet_keys))
    for sheet_index, sheet in enumerate(spec["sheets"]):
        if not isinstance(sheet, dict):
            raise ValueError(
                "Invalid sheets[] object; supported fields: " + supported_sheet_fields
                + "; invalid object at sheets[" + str(sheet_index) + "]"
            )
        unknown_fields = set(sheet) - allowed_sheet_keys
        if unknown_fields:
            field_paths = ", ".join(
                "sheets[" + str(sheet_index) + "]." + str(field)
                for field in sorted(unknown_fields, key=str)
            )
            if "charts" in unknown_fields and not allow_charts:
                raise ValueError(
                    "charts specification is only supported in create; invalid field at "
                    + field_paths + "; supported fields: " + supported_sheet_fields
                )
            if sheet.keys() & {"merges", "orientation"}:
                raise ValueError(
                    "merges/orientation are not supported inside sheets[]. "
                    "Provide cells for the automatic report layout in create; invalid field at "
                    + field_paths + "; supported fields: " + supported_sheet_fields
                )
            raise ValueError(
                "Invalid sheets[] object; supported fields: " + supported_sheet_fields
                + "; unknown field path: " + field_paths
            )
        if "name" not in sheet or ("cells" not in sheet and "rows" not in sheet):
            raise ValueError("Each sheet requires name and cells or rows at sheets[" + str(sheet_index) + "]")
        name = sheet["name"]
        if not isinstance(name, str) or not 1 <= len(name) <= 31 or re.search(r"[\\/?*\[\]:]", name) or name.startswith("'") or name.endswith("'"):
            raise ValueError("Invalid sheet name at sheets[" + str(sheet_index) + "].name")
        clean_text(name)
        if name.casefold() in seen:
            raise ValueError("Duplicate sheet name")
        seen.add(name.casefold())
        if "cells" in sheet and not isinstance(sheet["cells"], dict):
            raise ValueError("cells must be an object at sheets[" + str(sheet_index) + "].cells")
        merged_cells = _expand_sheet_rows(sheet)
        if sheet.get("charts") is not None:
            from tl_openpyxl_write import validate_chart_specs
            remaining_chart_points = validate_chart_specs(sheet["charts"], remaining_chart_points)
        refs = set()
        for ref, entry in merged_cells.items():
            address(ref)
            if ref.upper() in refs:
                raise ValueError("Duplicate cell address")
            refs.add(ref.upper())
            if (not isinstance(entry, dict)
                    or set(entry) - {"value", "formula", "style", "number_format"}
                    or ("value" in entry) == ("formula" in entry)):
                raise ValueError("Each cell needs exactly one of value/formula and optional style/number_format")
            if "number_format" in entry:
                fmt = entry["number_format"]
                if not isinstance(fmt, str) or not 1 <= len(fmt) <= 120:
                    raise ValueError("number_format must be a 1..120 character format string")
                clean_text(fmt)
            total += 1
            if total > MAX_CELLS:
                raise ValueError("Too many cells")
        sheet_copy = dict(sheet)
        sheet_copy.pop("rows", None)
        sheet_copy.pop("start_cell", None)
        sheet_copy["cells"] = merged_cells
        normalized.append(sheet_copy)
    return normalized


MAX_JSON_DEPTH = 128


def check_json_depth(text):
    """Bound structural nesting independently of CPython decoder recursion."""
    depth = 0
    quoted = False
    escaped = False
    for character in text:
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character in "[{":
            depth += 1
            if depth > MAX_JSON_DEPTH:
                raise ValueError("JSON nesting exceeds supported depth: " + str(MAX_JSON_DEPTH))
        elif character in "}]":
            depth -= 1
    # Syntax validity, including mismatched delimiters, remains json.loads' job.


def parse_spec(text):
    """Read a strict JSON specification from already bounded text."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key: " + key)
            result[key] = value
        return result
    def reject(value):
        raise ValueError("Invalid JSON number: " + value)
    try:
        check_json_depth(text)
        return json.loads(text, parse_float=Decimal,
                          parse_constant=reject, object_pairs_hook=pairs)
    except RecursionError as exc:
        raise ValueError("JSON nesting exceeds supported parser depth") from exc


def read_spec(path, max_bytes=None):
    if max_bytes is None:
        with open(path, encoding="utf-8-sig") as handle:
            return parse_spec(handle.read())
    if type(max_bytes) is not int or max_bytes < 1:
        raise ValueError("JSON byte limit must be a positive integer")
    with open(path, "rb") as handle:
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("JSON query exceeds byte limit: " + str(max_bytes))
    return parse_spec(data.decode("utf-8-sig"))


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


def main():
    from tl_cli_runner import run_cli
    return run_cli(sys.modules[__name__])


if __name__ == "__main__":
    sys.exit(main())
