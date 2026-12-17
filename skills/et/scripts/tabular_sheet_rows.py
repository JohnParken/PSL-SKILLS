# SPDX-License-Identifier: MIT
"""Stream bounded worksheet rows from transitional OOXML without building a tree."""

from collections import deque
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from xml.parsers import expat
import re


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"
CHUNK_SIZE = 64 * 1024
MAX_XML_DEPTH = 64
MAX_XML_NODES = 20_000_000
MAX_CELL_TEXT = 1_048_576
MAX_SHARED_STRINGS = 1_048_576
MAX_SHARED_STRING_TEXT = 1_048_576
MAX_SHARED_TEXT = 64 * 1024 * 1024
MAX_ROWS = 1_048_576
MAX_COLUMNS = 16_384
MAX_ATTRIBUTES = 128
MAX_ATTRIBUTE_TEXT = 1_048_576

_ROW_RE = re.compile(r"[1-9][0-9]{0,6}\Z")
_CELL_REF_RE = re.compile(r"([A-Za-z]{1,3})([1-9][0-9]{0,6})\Z")
_RANGE_RE = re.compile(
    r"([A-Za-z]{1,3}[1-9][0-9]{0,6}):([A-Za-z]{1,3}[1-9][0-9]{0,6})\Z"
)
_DATE_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"(?:T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})?)?\Z"
)
_SHEET_CHILDREN = {
    "sheetPr", "dimension", "sheetViews", "sheetFormatPr", "cols", "sheetData",
    "sheetCalcPr", "sheetProtection", "protectedRanges", "scenarios", "autoFilter",
    "sortState", "dataConsolidate", "customSheetViews", "mergeCells", "phoneticPr",
    "conditionalFormatting", "dataValidations", "hyperlinks", "printOptions", "pageMargins",
    "pageSetup", "headerFooter", "rowBreaks", "colBreaks", "customProperties", "cellWatches",
    "ignoredErrors", "smartTags", "drawing", "legacyDrawing", "legacyDrawingHF", "picture",
    "oleObjects", "controls", "webPublishItems", "tableParts", "extLst",
}
_CELL_ATTRIBUTES = {"r", "s", "t", "cm", "vm", "ph"}
_FORMULA_ATTRIBUTES = {
    "t", "ref", "si", "ca", "dt2D", "dtr", "del1", "del2", "r1", "r2", "aca", "bx",
}


def _name_parts(name):
    """Split an Expat expanded name into namespace and local name."""
    if "}" not in name:
        return "", name
    return tuple(name.rsplit("}", 1))


def _column_number(letters):
    """Return a 1-based Excel column number from ASCII column letters."""
    number = 0
    for char in letters.upper():
        if not "A" <= char <= "Z":
            raise ValueError("Invalid worksheet cell reference")
        number = number * 26 + ord(char) - ord("A") + 1
    if not 1 <= number <= MAX_COLUMNS:
        raise ValueError("Worksheet column is outside Excel bounds")
    return number


def _cell_reference(value):
    """Return a validated (row, column) pair for an A1 reference."""
    match = _CELL_REF_RE.fullmatch(value or "")
    if match is None:
        raise ValueError("Invalid worksheet cell reference")
    column = _column_number(match.group(1))
    row = int(match.group(2))
    if row > MAX_ROWS:
        raise ValueError("Worksheet row is outside Excel bounds")
    return row, column


def _range_reference(value, allow_single=False):
    """Return validated inclusive bounds for a cell or range reference."""
    if allow_single:
        try:
            row, column = _cell_reference(value)
        except ValueError:
            pass
        else:
            return row, column, row, column
    match = _RANGE_RE.fullmatch(value or "")
    if match is None:
        raise ValueError("Invalid merged-cell range")
    top, left = _cell_reference(match.group(1))
    bottom, right = _cell_reference(match.group(2))
    if top > bottom or left > right:
        raise ValueError("Invalid merged-cell range")
    return top, left, bottom, right


def _valid_date(value):
    """Return whether a value is a valid ISO date or date-time string."""
    if not _DATE_RE.fullmatch(value):
        return False
    try:
        if "T" in value:
            datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        else:
            date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _validate_bounds(bounds):
    """Validate and return an inclusive 1-based worksheet rectangle."""
    if not isinstance(bounds, (tuple, list)) or len(bounds) != 4:
        raise ValueError("bounds must contain top, left, bottom, and right")
    if any(isinstance(value, bool) or not isinstance(value, int) for value in bounds):
        raise ValueError("bounds must contain integer coordinates")
    top, left, bottom, right = bounds
    if not (1 <= top <= bottom <= MAX_ROWS and 1 <= left <= right <= MAX_COLUMNS):
        raise ValueError("bounds are outside Excel limits")
    return top, left, bottom, right


def _validate_strings(strings):
    """Check that shared strings are a bounded list of strings or invalid slots."""
    if not isinstance(strings, list) or len(strings) > MAX_SHARED_STRINGS:
        raise ValueError("strings must be a bounded list")
    total = 0
    for value in strings:
        if value is None:
            continue
        if not isinstance(value, str) or len(value) > MAX_SHARED_STRING_TEXT:
            raise ValueError("strings contains an invalid item")
        total += len(value)
        if total > MAX_SHARED_TEXT:
            raise ValueError("shared strings exceed the text limit")


class _GuardedXMLParser:
    """Set strict namespace, entity, depth, and node guards around Expat."""

    def __init__(self, on_start, on_end, on_text):
        self.stack = []
        self.nodes = 0
        self.root = None
        self.root_closed = False
        self.callbacks = (on_start, on_end, on_text)
        self.parser = expat.ParserCreate(namespace_separator="}")
        self.parser.buffer_text = False
        self.parser.StartElementHandler = self._start
        self.parser.EndElementHandler = self._end
        self.parser.CharacterDataHandler = self._text
        self.parser.StartDoctypeDeclHandler = self._reject_declaration
        self.parser.EntityDeclHandler = self._reject_declaration
        self.parser.UnparsedEntityDeclHandler = self._reject_declaration
        self.parser.NotationDeclHandler = self._reject_declaration
        self.parser.ExternalEntityRefHandler = self._reject_external
        self.parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)

    @staticmethod
    def _reject_declaration(*_args):
        raise ValueError("DTD and entity declarations are not allowed")

    @staticmethod
    def _reject_external(*_args):
        raise ValueError("External entities are not allowed")

    def _start(self, name, attributes):
        """Guard and dispatch one XML start element."""
        namespace, local = _name_parts(name)
        # Worksheet extensions (e.g. x14 conditional formatting) do not supply saved cells.
        if namespace != MAIN_NS and self.stack[:2] != ["worksheet", "extLst"]:
            raise ValueError("Unsupported XML namespace")
        if len(attributes) > MAX_ATTRIBUTES:
            raise ValueError("XML element has too many attributes")
        if any(len(value) > MAX_ATTRIBUTE_TEXT for value in attributes.values()):
            raise ValueError("XML attribute exceeds the text limit")
        if self.root_closed:
            raise ValueError("XML contains more than one root element")
        if not self.stack:
            if self.root is not None:
                raise ValueError("XML contains more than one root element")
            self.root = local
        if len(self.stack) >= MAX_XML_DEPTH:
            raise ValueError("XML nesting exceeds the depth limit")
        self.nodes += 1
        if self.nodes > MAX_XML_NODES:
            raise ValueError("XML exceeds the node limit")
        self.stack.append(local)
        self.callbacks[0](local, attributes, tuple(self.stack))

    def _end(self, name):
        """Dispatch a balanced end element before unwinding parser state."""
        namespace, local = _name_parts(name)
        if namespace != MAIN_NS and self.stack[:2] != ["worksheet", "extLst"]:
            raise ValueError("Unsupported XML namespace")
        if not self.stack or self.stack[-1] != local:
            raise ValueError("Invalid XML element structure")
        self.callbacks[1](local, tuple(self.stack))
        self.stack.pop()
        if not self.stack:
            self.root_closed = True

    def _text(self, data):
        """Dispatch a text chunk without retaining unneeded XML content."""
        if data:
            self.callbacks[2](data, tuple(self.stack))

    def finish(self):
        """Signal EOF to Expat so truncated XML is rejected."""
        self.feed(b"", True)

    def feed(self, chunk, final=False):
        """Feed one byte chunk, converting malformed XML to ValueError."""
        try:
            self.parser.Parse(chunk, final)
        except expat.ExpatError as exc:
            raise ValueError("Invalid XML document") from exc


def _parse_chunks(stream, parser):
    """Feed bounded byte chunks and finish the XML document through EOF."""
    if not callable(getattr(stream, "read", None)):
        raise TypeError("stream must be a binary file-like object")
    while True:
        chunk = stream.read(CHUNK_SIZE)
        if chunk == b"":
            break
        if not isinstance(chunk, bytes):
            raise ValueError("XML stream must return bytes")
        parser.feed(chunk)
        yield None
    parser.finish()


def _cell_record(attributes):
    """Create bounded state for a cell while retaining only its projected text."""
    cell = {
        "ref": attributes.get("r"),
        "kind": attributes.get("t", "n"),
        "formula": False,
        "formula_type": None,
        "formula_unsupported": False,
        "value_seen": False,
        "value_parts": [],
        "inline_seen": False,
        "inline_parts": [],
        "text_length": 0,
        "unsupported": any(
            _name_parts(name)[0] or _name_parts(name)[1] not in _CELL_ATTRIBUTES
            for name in attributes
        ) or any(name in attributes for name in ("cm", "vm", "ph")),
        "column": None,
    }
    return cell


def _append_cell_text(cell, field, data):
    """Append selected cell text while enforcing its aggregate character cap."""
    cell["text_length"] += len(data)
    if cell["text_length"] > MAX_CELL_TEXT:
        raise ValueError("Cell text exceeds the limit")
    if field is not None:
        cell[field].append(data)


def _decode_number(raw, _strings):
    """Parse a finite decimal payload."""
    token = raw.strip()
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", token):
        return None, "invalid_number"
    try:
        value = Decimal(token)
    except (InvalidOperation, ValueError):
        return None, "invalid_number"
    if not value.is_finite() or len(value.as_tuple().digits) > 1024 or abs(value.as_tuple().exponent) > 1024:
        return None, "invalid_number"
    return value, None


def _decode_shared_string(raw, strings):
    """Resolve a shared-string index without accepting malformed slots."""
    index_text = raw.strip()
    if not index_text.isascii() or not index_text.isdigit():
        return None, "invalid_shared_string"
    significant = index_text.lstrip("0") or "0"
    if len(significant) > 7:
        return None, "invalid_shared_string"
    index = int(significant)
    if index >= len(strings) or strings[index] is None:
        return None, "invalid_shared_string"
    return strings[index], None


def _decode_boolean(raw, _strings):
    """Parse an OOXML boolean payload."""
    boolean = raw.strip()
    if boolean not in ("0", "1"):
        return None, "invalid_boolean"
    return boolean == "1", None


def _decode_text(raw, _strings):
    """Return a cached string payload without trimming its content."""
    return raw, None


def _decode_date(raw, _strings):
    """Validate and return an explicit ISO date payload."""
    date_value = raw.strip()
    if not _valid_date(date_value):
        return None, "invalid_date"
    return date_value, None


def _decode_error(_raw, _strings):
    """Mark an OOXML error value as unusable for statistics."""
    return None, "cell_error"


_VALUE_DECODERS = {
    "n": _decode_number,
    "s": _decode_shared_string,
    "b": _decode_boolean,
    "str": _decode_text,
    "d": _decode_date,
    "e": _decode_error,
}
_MISSING_REASONS = {"s": "invalid_shared_string", "b": "invalid_boolean", "e": "cell_error"}


def _decode_cell(cell, strings):
    """Return (value, reason) for a selected cell using its cached OOXML value."""
    kind = cell["kind"]
    issue = "unsupported_formula" if cell["formula_unsupported"] else None
    issue = issue or ("unsupported_cell_content" if cell["unsupported"] else None)
    if issue:
        return None, issue
    if cell["inline_seen"]:
        if cell["formula"] or cell["value_seen"] or kind != "inlineStr":
            return None, "unsupported_cell_content"
        return "".join(cell["inline_parts"]), None
    raw = "".join(cell["value_parts"])
    if not cell["value_seen"] or (kind == "n" and not raw.strip()):
        reason = _MISSING_REASONS.get(kind, None if kind in ("n", "str", "inlineStr") else "unsupported_cell_type")
        return None, "missing_formula_cache" if cell["formula"] else reason
    decoder = _VALUE_DECODERS.get(kind)
    if decoder is None:
        return None, "unsupported_cell_type"
    return decoder(raw, strings)


class _WorksheetStream:
    """Convert worksheet SAX callbacks into bounded projected row dictionaries."""

    def __init__(self, bounds, strings):
        self.bounds = bounds
        self.strings = strings
        self.ready_rows = deque()
        self.root_counts = {"sheetData": 0, "mergeCells": 0}
        self.current_row = None
        self.current_cell = None
        self.last_row = 0

    def start(self, local, attributes, path):
        """Dispatch worksheet elements to their structural handlers."""
        if len(path) == 1:
            self._start_root(local)
        elif len(path) == 2 and path[0] == "worksheet":
            self._start_root_child(local)
        elif len(path) == 3 and path[:2] == ("worksheet", "sheetData"):
            self._start_data_child(local, attributes)
        elif len(path) == 4 and path[:3] == ("worksheet", "sheetData", "row"):
            self._start_row_child(local, attributes)
        elif len(path) >= 5 and path[:4] == ("worksheet", "sheetData", "row", "c"):
            self._start_cell_descendant(local, attributes, path)
        elif path[:2] == ("worksheet", "mergeCells"):
            self._start_merge_child(local, attributes, path)

    @staticmethod
    def _start_root(local):
        """Require the transitional worksheet root element."""
        if local != "worksheet":
            raise ValueError("Unsupported worksheet XML root")

    def _start_root_child(self, local):
        """Accept defined worksheet sections and count unique data sections."""
        if local not in _SHEET_CHILDREN:
            raise ValueError("Unsupported worksheet structure")
        if local in self.root_counts:
            self.root_counts[local] += 1
            if self.root_counts[local] > 1:
                raise ValueError("Duplicate worksheet section")

    def _start_data_child(self, local, attributes):
        """Require worksheet data to contain physical row elements."""
        if local != "row":
            raise ValueError("Invalid sheetData structure")
        self._start_row(attributes)

    def _start_row_child(self, local, attributes):
        """Require worksheet rows to contain cell elements."""
        if local != "c":
            raise ValueError("Invalid worksheet row structure")
        self._start_cell(attributes)

    def _start_cell_descendant(self, local, attributes, path):
        """Capture cell payload nodes and flag unsupported cell descendants."""
        if len(path) == 5:
            self._start_cell_child(local, attributes)
        else:
            self._validate_cell_descendant(local, path)

    def _start_cell_child(self, local, attributes):
        """Track formulas, cached values, and inline string containers."""
        if local not in ("f", "v", "is"):
            self.current_cell["unsupported"] = True
        elif local == "f":
            self._start_formula(attributes)
        elif local == "v":
            if self.current_cell["value_seen"]:
                self.current_cell["unsupported"] = True
            self.current_cell["value_seen"] = True
        else:
            if self.current_cell["inline_seen"]:
                self.current_cell["unsupported"] = True
            self.current_cell["inline_seen"] = True

    def _start_merge_child(self, local, attributes, path):
        """Reject malformed merge sections and merges that overlap selection."""
        if len(path) != 3 or local != "mergeCell":
            raise ValueError("Invalid mergeCells structure")
        self._check_merge(attributes.get("ref", ""))

    def _start_row(self, attributes):
        if self.current_row is not None:
            raise ValueError("Nested worksheet rows are invalid")
        raw_row = attributes.get("r", "")
        if not _ROW_RE.fullmatch(raw_row):
            raise ValueError("Worksheet row number is missing or invalid")
        row_number = int(raw_row)
        if row_number > MAX_ROWS:
            raise ValueError("Worksheet row is outside Excel bounds")
        if row_number <= self.last_row:
            raise ValueError("Worksheet rows are duplicate or out of order")
        self.current_row = {
            "number": row_number,
            "last_column": 0,
            "cell_count": 0,
            "leading": [],
            "cells": {},
        }
        self.last_row = row_number

    def _start_cell(self, attributes):
        if self.current_cell is not None or self.current_row is None:
            raise ValueError("Invalid worksheet cell nesting")
        self.current_row["cell_count"] += 1
        if self.current_row["cell_count"] > MAX_COLUMNS:
            raise ValueError("Worksheet row exceeds the column limit")
        self.current_cell = _cell_record(attributes)
        raw_ref = self.current_cell["ref"]
        if raw_ref is None:
            return
        row_number, column = _cell_reference(raw_ref)
        if row_number != self.current_row["number"]:
            raise ValueError("Cell reference conflicts with its row")
        self._assign_column(column)

    def _assign_column(self, column):
        row = self.current_row
        if column <= row["last_column"]:
            raise ValueError("Worksheet cells are duplicate or out of order")
        if row["leading"]:
            if column != len(row["leading"]) + 1:
                raise ValueError("Worksheet row has ambiguous cell references")
            for inferred, record in enumerate(row["leading"], 1):
                self._store_cell(inferred, record)
            row["leading"].clear()
        row["last_column"] = column
        self.current_cell["column"] = column

    def _store_cell(self, column, cell):
        row_number = self.current_row["number"]
        top, left, bottom, right = self.bounds
        if top <= row_number <= bottom and left <= column <= right:
            value, reason = _decode_cell(cell, self.strings)
            self.current_row["cells"][column] = (value, reason, cell["formula"])

    def _finish_cell(self):
        cell = self.current_cell
        row = self.current_row
        if cell["column"] is not None:
            self._store_cell(cell["column"], cell)
            return
        if row["last_column"]:
            column = row["last_column"] + 1
            if column > MAX_COLUMNS:
                raise ValueError("Worksheet column is outside Excel bounds")
            row["last_column"] = column
            self._store_cell(column, cell)
            return
        row["leading"].append(cell)

    def _finish_row(self):
        row = self.current_row
        if row["leading"]:
            raise ValueError("Worksheet row has ambiguous cell references")
        top, _, bottom, _ = self.bounds
        if top <= row["number"] <= bottom:
            self.ready_rows.append((row["number"], row["cells"]))
        self.current_row = None

    def _start_formula(self, attributes):
        cell = self.current_cell
        if cell["formula"]:
            cell["unsupported"] = True
            return
        cell["formula"] = True
        formula_type = attributes.get("t")
        cell["formula_type"] = formula_type
        if any(
            _name_parts(name)[0] or _name_parts(name)[1] not in _FORMULA_ATTRIBUTES
            for name in attributes
        ):
            cell["formula_unsupported"] = True
        if formula_type not in (None, "normal", "shared"):
            cell["formula_unsupported"] = True
        if formula_type == "shared":
            shared_index = attributes.get("si", "")
            if not shared_index.isascii() or not shared_index.isdigit():
                cell["formula_unsupported"] = True
        if formula_type in ("array", "dataTable"):
            ref = attributes.get("ref")
            if ref is None:
                cell["formula_unsupported"] = True
            else:
                formula_bounds = _range_reference(ref, allow_single=True)
                if self._overlaps(formula_bounds, self.bounds):
                    raise ValueError("Unsupported array formula overlaps selection")
        elif formula_type not in (None, "normal", "shared"):
            ref = attributes.get("ref")
            if ref is not None and self._overlaps(
                    _range_reference(ref, allow_single=True), self.bounds):
                raise ValueError("Unsupported formula overlaps selection")

    def _validate_cell_descendant(self, local, path):
        cell = self.current_cell
        if "rPr" in path or "rPh" in path or "phoneticPr" in path:
            return
        if local == "t" and path[-2] in ("is", "r"):
            if "rPh" in path or "phoneticPr" in path:
                return
            if path[-2] == "r" and "is" not in path[:-1]:
                cell["unsupported"] = True
            return
        if local == "rPh" and path[-2] == "is":
            return
        if local == "r" and path[-2] == "is":
            return
        if local == "rPr" and path[-2] == "r":
            return
        cell["unsupported"] = True

    def text(self, data, path):
        """Collect only cached values, formulas, and inline string text."""
        if self.current_cell is None or len(path) < 5:
            return
        if path[:4] != ("worksheet", "sheetData", "row", "c"):
            return
        if len(path) == 5 and path[-1] == "f":
            _append_cell_text(self.current_cell, None, data)
        elif len(path) == 5 and path[-1] == "v":
            _append_cell_text(self.current_cell, "value_parts", data)
        elif (path[-1] == "t" and path[-2] in ("is", "r")
              and "rPh" not in path and "phoneticPr" not in path):
            _append_cell_text(self.current_cell, "inline_parts", data)

    def end(self, _local, path):
        """Finalize cells and rows as their closing tags arrive."""
        if len(path) == 4 and path == ("worksheet", "sheetData", "row", "c"):
            self._finish_cell()
            self.current_cell = None
        elif len(path) == 3 and path == ("worksheet", "sheetData", "row"):
            self._finish_row()

    @staticmethod
    def _overlaps(first, second):
        return not (
            first[2] < second[0] or second[2] < first[0]
            or first[3] < second[1] or second[3] < first[1]
        )

    def _check_merge(self, reference):
        merge = _range_reference(reference)
        if merge[0] == merge[2] and merge[1] == merge[3]:
            raise ValueError("Merged-cell range must contain multiple cells")
        if self._overlaps(merge, self.bounds):
            raise ValueError("Merged cells overlap selection")

    def finish(self, parser):
        """Require a complete worksheet root and exactly one sheetData section."""
        if parser.root != "worksheet" or not parser.root_closed:
            raise ValueError("Invalid worksheet XML root")
        if self.root_counts["sheetData"] != 1:
            raise ValueError("Missing or duplicate sheetData element")
        if self.current_row is not None or self.current_cell is not None:
            raise ValueError("Incomplete worksheet structure")


def iter_rows(stream, bounds, strings):
    """Yield physical rows as ``(row_number, {column: (value, reason, formula)})``.

    Bounds are inclusive 1-based ``(top, left, bottom, right)`` coordinates. The
    input must be the already-selected uncompressed worksheet XML stream. Consume
    the iterator through exhaustion so late XML or structure failures are seen;
    callers must discard that worksheet's accumulated statistics if iteration
    raises.
    """
    rectangle = _validate_bounds(bounds)
    _validate_strings(strings)
    handler = _WorksheetStream(rectangle, strings)
    parser = _GuardedXMLParser(handler.start, handler.end, handler.text)
    for _ in _parse_chunks(stream, parser):
        while handler.ready_rows:
            yield handler.ready_rows.popleft()
    handler.finish(parser)
    while handler.ready_rows:
        yield handler.ready_rows.popleft()


class _SharedStringsStream:
    """Collect bounded shared strings while excluding OOXML phonetic runs."""

    def __init__(self):
        self.values = []
        self.item = None
        self.total_text = 0

    def start(self, local, _attributes, path):
        """Validate a shared string element and start its item state."""
        if len(path) == 1:
            if local != "sst":
                raise ValueError("Unsupported shared strings XML root")
            return
        if len(path) == 2 and path[0] == "sst":
            if local != "si":
                raise ValueError("Unsupported shared strings structure")
            if len(self.values) >= MAX_SHARED_STRINGS:
                raise ValueError("Shared strings exceed the item limit")
            self.item = {"parts": [], "text_length": 0, "invalid": False}
            return
        if self.item is None:
            raise ValueError("Invalid shared strings structure")
        if len(path) == 3 and path[:2] == ("sst", "si"):
            if local not in ("t", "r", "rPh", "phoneticPr"):
                self.item["invalid"] = True
        elif len(path) == 4 and path[:3] == ("sst", "si", "r"):
            if local not in ("rPr", "t"):
                self.item["invalid"] = True
        elif "rPr" not in path and "rPh" not in path and local != "t":
            self.item["invalid"] = True

    def text(self, data, path):
        """Collect rich text while counting and excluding phonetic payloads."""
        if self.item is None or "si" not in path:
            return
        self.item["text_length"] += len(data)
        if self.item["text_length"] > MAX_SHARED_STRING_TEXT:
            raise ValueError("Shared string exceeds the text limit")
        if (path[-1] == "t" and "rPh" not in path and "phoneticPr" not in path
                and "rPr" not in path):
            self.item["parts"].append(data)

    def end(self, _local, path):
        """Append one bounded item when its closing tag arrives."""
        if len(path) == 2 and path == ("sst", "si"):
            if self.item["invalid"]:
                self.values.append(None)
            else:
                value = "".join(self.item["parts"])
                self.total_text += len(value)
                if self.total_text > MAX_SHARED_TEXT:
                    raise ValueError("Shared strings exceed the total text limit")
                self.values.append(value)
            self.item = None

    def finish(self, parser):
        """Require a complete shared strings document and closed items."""
        if parser.root != "sst" or not parser.root_closed or self.item is not None:
            raise ValueError("Invalid shared strings XML root")


def read_strings(stream):
    """Return bounded shared strings from an uncompressed OOXML sharedStrings part.

    Rich-text runs are concatenated in order. Phonetic runs and properties are
    excluded. Semantically unsupported individual items occupy a ``None`` slot
    so their cell references can be reported as invalid by :func:`iter_rows`.
    """
    handler = _SharedStringsStream()
    parser = _GuardedXMLParser(handler.start, handler.end, handler.text)
    for _ in _parse_chunks(stream, parser):
        pass
    handler.finish(parser)
    return handler.values
