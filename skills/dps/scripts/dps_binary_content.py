"""Semantic extraction for one framed legacy PowerPoint slide or notes page."""

from dataclasses import dataclass
import struct
from typing import Any, Callable

from dps_paragraphs import indent_levels
from dps_records import ReadError

RT_TEXT_HEADER = 0x0F9F
RT_TEXT_CHARS = 0x0FA0
RT_TEXT_BYTES = 0x0FA8
RT_STYLE_TEXT = 0x0FA1
RT_OUTLINE_TEXT_REF = 0x0F9E
RT_CSTRING = 0x0FBA
RT_SLIDE_NUMBER = 0x0FD8
RT_DATETIME = 0x0FF7
RT_GENERIC_DATE = 0x0FF8
RT_HEADER = 0x0FF9
RT_FOOTER = 0x0FFA
RT_RTF_DATETIME = 0x1015
RT_PLACEHOLDER = 0x0BC3
RT_EXOBJ_REF = 0x0BC1
RT_SLIDE_ATOM = 0x03EF
RT_NOTES_ATOM = 0x03F1
RT_COLOR_SCHEME = 0x07F0
RT_HEADERS_FOOTERS = 0x0FD9
RT_SLIDE_SHOW_INFO = 0x03F9
RT_PROG_TAGS = 0x1388
RT_ROUNDTRIP_CONTENT_MASTER_ID = 0x0422
RT_OFFICEART_REGROUP_ITEMS = 0xF118
RT_DRAWING = 0x040C
RT_OFFICEART_DG = 0xF002
RT_OFFICEART_SPGR = 0xF003
RT_OFFICEART_SOLVER = 0xF005
RT_OFFICEART_FDG = 0xF008
RT_OFFICEART_SP = 0xF004
RT_OFFICEART_FSPGR = 0xF009
RT_OFFICEART_FSP = 0xF00A
RT_OFFICEART_FOPT = 0xF00B
RT_OFFICEART_CHILD_ANCHOR = 0xF00F
RT_OFFICEART_CLIENT_ANCHOR = 0xF010
RT_OFFICEART_DELETED_SHAPE = 0xF00E
RT_OFFICEART_CLIENT_DATA = 0xF011
RT_OFFICEART_CLIENT_TEXTBOX = 0xF00D
RT_OFFICEART_SECONDARY_FOPT = 0xF121
RT_OFFICEART_TERTIARY_FOPT = 0xF122

TEXT_TYPE_TITLE = 0
TEXT_TYPE_BODY = 1
TEXT_TYPE_NOTES = 2
TEXT_TYPE_OTHER = 4
TEXT_TYPE_CENTER_BODY = 5
TEXT_TYPE_CENTER_TITLE = 6
TEXT_TYPE_HALF_BODY = 7
TEXT_TYPE_QUARTER_BODY = 8

PT_MASTER_TITLE = 1
PT_MASTER_BODY = 2
PT_MASTER_CENTER_TITLE = 3
PT_MASTER_SUBTITLE = 4
PT_MASTER_NOTES_IMAGE = 5
PT_MASTER_NOTES_BODY = 6
PT_MASTER_DATE = 7
PT_MASTER_SLIDE_NUMBER = 8
PT_MASTER_FOOTER = 9
PT_MASTER_HEADER = 10
PT_NOTES_IMAGE = 11
PT_NOTES_BODY = 12
PT_TITLE = 13
PT_BODY = 14
PT_CENTER_TITLE = 15
PT_SUBTITLE = 16
PT_VERTICAL_TITLE = 17
PT_VERTICAL_BODY = 18
PT_OBJECT = 19
PT_GRAPH = 20
PT_TABLE = 21
PT_CLIPART = 22
PT_ORG_CHART = 23
PT_MEDIA = 24
PT_VERTICAL_OBJECT = 25
PT_PICTURE = 26

TITLE_PLACEHOLDERS = {PT_TITLE, PT_CENTER_TITLE, PT_VERTICAL_TITLE}
BODY_PLACEHOLDERS = {
    PT_BODY,
    PT_SUBTITLE,
    PT_VERTICAL_BODY,
    PT_OBJECT,
    PT_GRAPH,
    PT_TABLE,
    PT_CLIPART,
    PT_ORG_CHART,
    PT_MEDIA,
    PT_VERTICAL_OBJECT,
    PT_PICTURE,
}
HIDDEN_PLACEHOLDERS = {
    PT_MASTER_TITLE,
    PT_MASTER_BODY,
    PT_MASTER_CENTER_TITLE,
    PT_MASTER_SUBTITLE,
    PT_MASTER_NOTES_IMAGE,
    PT_MASTER_NOTES_BODY,
    PT_MASTER_DATE,
    PT_MASTER_SLIDE_NUMBER,
    PT_MASTER_FOOTER,
    PT_MASTER_HEADER,
    PT_NOTES_IMAGE,
}
META_TEXT_RECORDS = {
    RT_SLIDE_NUMBER,
    RT_DATETIME,
    RT_GENERIC_DATE,
    RT_HEADER,
    RT_FOOTER,
    RT_RTF_DATETIME,
}
DRAWING_CONTAINERS = {0x03EE, 0x03F0, RT_DRAWING, RT_OFFICEART_DG}
FOPT_RECORDS = {
    RT_OFFICEART_FOPT,
    RT_OFFICEART_SECONDARY_FOPT,
    RT_OFFICEART_TERTIARY_FOPT,
}
TABLE_PROPERTIES_ID = 0x039F
TABLE_IS_TABLE = 0x00000001
MAX_TABLE_CELLS = 10000
LINE_SHAPE_TYPES = {0x14, 0x15, 0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28}
NON_CONTENT_SLIDE_RECORDS = {
    RT_CSTRING,
    RT_SLIDE_ATOM,
    RT_NOTES_ATOM,
    RT_COLOR_SCHEME,
    RT_HEADERS_FOOTERS,
    RT_SLIDE_SHOW_INFO,
    RT_PROG_TAGS,
    RT_ROUNDTRIP_CONTENT_MASTER_ID,
}


@dataclass(frozen=True)
class _TextBody:
    text_type: int | None
    text: str | None
    levels: list[int] | None


@dataclass(frozen=True)
class _ShapeInfo:
    number: int
    placeholder: int | None
    text_body: _TextBody | None
    outline_ref: int | None
    external_ids: tuple[int, ...]
    child_anchor: tuple[int, int, int, int] | None
    is_group: bool
    is_deleted: bool
    shape_type: int | None
    malformed: bool


class _Extractor:
    def __init__(
        self,
        outline: list[Any],
        resolve_object: Callable[[int], dict[str, Any] | None],
        notes: bool,
    ) -> None:
        self.issues: list[dict[str, str]] = []
        self.blocks: list[dict[str, Any]] = []
        self.resolve_object = resolve_object
        self.notes = notes
        self.outline_texts, self.outline_issues = self._read_outline(outline)
        self.referenced_outline: set[int] = set()
        self.outline_remaining = 32 * 1024 * 1024
        self.shape_number = 0

    def issue(self, code: str, shape_number: int | None = None) -> None:
        """Record a content gap, optionally scoped to a shape number."""
        item = {"code": code}
        if shape_number is not None:
            item["object"] = f"shape {shape_number}"
        self.issues.append(item)

    @staticmethod
    def children(record: Any) -> tuple[Any, ...]:
        """Materialize a record's child iterator for semantic traversal."""
        return tuple(record.children())

    @staticmethod
    def data(record: Any) -> bytes:
        """Return a record payload as immutable bytes."""
        return bytes(record.data)

    @staticmethod
    def _u32(data: bytes, offset: int = 0) -> int | None:
        if offset < 0 or len(data) < offset + 4:
            return None
        return struct.unpack_from("<I", data, offset)[0]

    @staticmethod
    def _i32(data: bytes, offset: int = 0) -> int | None:
        if offset < 0 or len(data) < offset + 4:
            return None
        return struct.unpack_from("<i", data, offset)[0]

    @staticmethod
    def _decode_text_atom(record: Any) -> str | None:
        raw = _Extractor.data(record)
        if record.kind == RT_TEXT_BYTES:
            return raw.decode("latin-1")
        if record.kind != RT_TEXT_CHARS:
            return None
        usable = len(raw) - (len(raw) % 2)
        return raw[:usable].decode("utf-16le", errors="replace")

    @staticmethod
    def _invalid_utf16(raw: bytes) -> bool:
        if len(raw) % 2:
            return True
        try:
            raw.decode("utf-16le")
        except UnicodeDecodeError:
            return True
        return False

    @staticmethod
    def _normalize_text(text: str) -> str:
        if text.endswith("\r"):
            text = text[:-1]
        return text.replace("\r\n", "\n").replace("\r", "\n").replace("\v", "\n")

    def _read_outline(
        self,
        records: list[Any],
    ) -> tuple[list[_TextBody], list[dict[str, str]]]:
        bodies: list[_TextBody] = []
        diagnostics: list[dict[str, str]] = []
        current_type: int | None = None
        current_chunks: list[str] = []
        style = None
        current_text_seen = False
        header_open = False

        def finish() -> None:
            if not header_open:
                return
            raw_text = "".join(current_chunks)
            text = self._normalize_text(raw_text) if current_text_seen else None
            bodies.append(_TextBody(current_type, text, indent_levels(raw_text, style)))

        for record in records:
            if record.kind == RT_TEXT_HEADER:
                finish()
                current_chunks = []
                style = None
                current_text_seen = False
                header_open = True
                header = self.data(record)
                current_type = self._u32(header)
                if current_type is None or len(header) != 4:
                    current_type = None
                    diagnostics.append({"code": "outline_header_malformed"})
                continue
            if record.kind == RT_STYLE_TEXT and header_open:
                style = record.data if style is None and not (record.version or record.instance) else b""
                continue
            if record.kind not in {RT_TEXT_CHARS, RT_TEXT_BYTES}:
                continue
            if not header_open:
                diagnostics.append({"code": "outline_text_without_header"})
                continue
            raw = self.data(record)
            if record.kind == RT_TEXT_CHARS and self._invalid_utf16(raw):
                diagnostics.append({"code": "outline_text_encoding_invalid"})
            current_chunks.append(self._decode_text_atom(record) or "")
            current_text_seen = True
        finish()
        return bodies, diagnostics

    def _shape_info(self, record: Any) -> _ShapeInfo:
        self.shape_number += 1
        shape_number = self.shape_number
        placeholder_records: list[int | None] = []
        text_bodies: list[_TextBody] = []
        outline_refs: list[int | None] = []
        external_ids: list[int] = []
        child_anchors: list[tuple[int, int, int, int] | None] = []
        is_group = False
        is_deleted = False
        shape_type: int | None = None
        malformed = False

        for child in self.children(record):
            if child.kind == RT_OFFICEART_FSP:
                raw = self.data(child)
                if len(raw) != 8:
                    malformed = True
                    continue
                flags = self._u32(raw, 4)
                shape_type = child.instance
                is_group = bool(flags is not None and flags & 0x00000001)
                is_deleted = bool(flags is not None and flags & 0x00000008)
            elif child.kind == RT_OFFICEART_CHILD_ANCHOR:
                raw = self.data(child)
                if len(raw) != 16:
                    child_anchors.append(None)
                else:
                    child_anchors.append(
                        tuple(struct.unpack("<iiii", raw))
                    )
            elif child.kind == RT_OFFICEART_CLIENT_ANCHOR:
                continue
            elif child.kind == RT_OFFICEART_CLIENT_DATA:
                for client_child in self.children(child):
                    if client_child.kind == RT_PLACEHOLDER:
                        placeholder_records.append(
                            self._placeholder_id(client_child)
                        )
                    elif client_child.kind == RT_EXOBJ_REF:
                        raw = self.data(client_child)
                        external_id = self._u32(raw)
                        if external_id is None or len(raw) != 4:
                            malformed = True
                            self.issue("external_object_reference_malformed", shape_number)
                        else:
                            external_ids.append(external_id)
            elif child.kind == RT_OFFICEART_CLIENT_TEXTBOX:
                body, reference, bad_text = self._textbox(child, shape_number)
                if body is not None:
                    text_bodies.append(body)
                if reference is not None:
                    outline_refs.append(reference)
                malformed = malformed or bad_text
            elif child.kind not in {
                RT_CSTRING,
                RT_OFFICEART_FSPGR,
                RT_OFFICEART_FOPT,
                RT_OFFICEART_SECONDARY_FOPT,
                RT_OFFICEART_TERTIARY_FOPT,
                RT_OFFICEART_DELETED_SHAPE,
            }:
                self.issue("shape_record_unsupported", shape_number)

        placeholder: int | None = None
        actual_placeholders = [
            value for value in placeholder_records if value is not None
        ]
        if len(actual_placeholders) == 1:
            placeholder = actual_placeholders[0]
        elif len(actual_placeholders) > 1:
            malformed = True
            self.issue("placeholder_ambiguous", shape_number)

        text_body = text_bodies[0] if text_bodies else None
        if len(text_bodies) > 1:
            malformed = True
            self.issue("textbox_body_ambiguous", shape_number)
        outline_ref = outline_refs[0] if outline_refs else None
        if len(outline_refs) > 1:
            malformed = True
            self.issue("outline_reference_ambiguous", shape_number)
        child_anchor = child_anchors[0] if len(child_anchors) == 1 else None
        if len(child_anchors) > 1:
            malformed = True
        return _ShapeInfo(
            shape_number,
            placeholder,
            text_body,
            outline_ref,
            tuple(external_ids),
            child_anchor,
            is_group,
            is_deleted,
            shape_type,
            malformed,
        )

    def _placeholder_id(self, record: Any) -> int | None:
        raw = self.data(record)
        if len(raw) < 5:
            return None
        position = self._u32(raw)
        placement = raw[4]
        if position is None or position == 0xFFFFFFFF or placement == 0:
            return None
        return placement

    def _textbox(
        self,
        record: Any,
        shape_number: int,
    ) -> tuple[_TextBody | None, int | None, bool]:
        headers: list[int | None] = []
        text_atoms: list[Any] = []
        style = None
        references: list[int | None] = []
        malformed = False
        for child in self.children(record):
            if child.kind == RT_TEXT_HEADER:
                raw = self.data(child)
                value = self._u32(raw)
                if value is None or len(raw) != 4:
                    malformed = True
                    headers.append(None)
                else:
                    headers.append(value)
            elif child.kind in {RT_TEXT_CHARS, RT_TEXT_BYTES}:
                text_atoms.append(child)
            elif child.kind == RT_STYLE_TEXT:
                style = child.data if style is None and not (child.version or child.instance) else b""
            elif child.kind == RT_OUTLINE_TEXT_REF:
                raw = self.data(child)
                reference = self._i32(raw)
                if reference is None or len(raw) != 4 or reference < 0:
                    malformed = True
                    references.append(None)
                    self.issue("outline_reference_malformed", shape_number)
                else:
                    references.append(reference)
            elif child.kind not in META_TEXT_RECORDS:
                continue
        if len(headers) > 1 or len(references) > 1:
            malformed = True
            self.issue("textbox_header_or_reference_ambiguous", shape_number)
        text_body: _TextBody | None = None
        if headers:
            text_type = headers[0]
            if text_atoms:
                chunks: list[str] = []
                for atom in text_atoms:
                    raw = self.data(atom)
                    if atom.kind == RT_TEXT_CHARS and self._invalid_utf16(raw):
                        self.issue("text_encoding_invalid", shape_number)
                        malformed = True
                    decoded = self._decode_text_atom(atom)
                    if decoded is not None:
                        chunks.append(decoded)
                raw_text = "".join(chunks)
                text_body = _TextBody(text_type, self._normalize_text(raw_text), indent_levels(raw_text, style))
        elif text_atoms:
            self.issue("textbox_text_without_header", shape_number)
            malformed = True
        if references and text_atoms:
            malformed = True
        reference = references[0] if references and references[0] is not None else None
        return text_body, reference, malformed

    def _table_flags(
        self,
        shape_record: Any,
        shape_number: int,
    ) -> tuple[bool, int | None, bool]:
        matches: list[tuple[int, int, int]] = []
        malformed = False
        for child in self.children(shape_record):
            if child.kind not in FOPT_RECORDS:
                continue
            raw = self.data(child)
            count = child.instance
            expected_bytes = count * 6
            if len(raw) < expected_bytes:
                malformed = True
                continue
            for offset in range(0, expected_bytes, 6):
                opid = struct.unpack_from("<H", raw, offset)[0]
                property_id = opid & 0x3FFF
                if property_id != TABLE_PROPERTIES_ID:
                    continue
                value = self._u32(raw, offset + 2)
                if value is None:
                    malformed = True
                    continue
                matches.append((opid, value, shape_number))
        if not matches:
            return False, None, malformed
        if len(matches) != 1:
            self.issue("table_flags_ambiguous", shape_number)
            return False, None, True
        opid, value, _ = matches[0]
        if opid & 0xC000:
            self.issue("table_flags_malformed", shape_number)
            return False, value, True
        return bool(value & TABLE_IS_TABLE), value, malformed

    def _group_bounds(self, group_shape: Any) -> tuple[int, int, int, int] | None:
        values = [
            self.data(child)
            for child in self.children(group_shape)
            if child.kind == RT_OFFICEART_FSPGR
        ]
        if len(values) != 1 or len(values[0]) != 16:
            return None
        bounds = tuple(struct.unpack("<iiii", values[0]))
        left, top, right, bottom = bounds
        if right <= left or bottom <= top:
            return None
        return bounds

    def _shape_text(
        self,
        info: _ShapeInfo,
    ) -> _TextBody | None:
        body = info.text_body
        if info.outline_ref is not None:
            index = info.outline_ref
            if index >= len(self.outline_texts):
                self.issue("outline_reference_missing", info.number)
            else:
                self.referenced_outline.add(index)
                referenced = self.outline_texts[index]
                if referenced.text is None:
                    self.issue("outline_text_missing", info.number)
                elif body is not None and body.text:
                    self.issue("textbox_text_ref_conflict", info.number)
                else:
                    self.outline_remaining -= len(referenced.text) + len(referenced.levels or ())
                    if self.outline_remaining < 0:
                        raise ReadError("resource_limit", "Repeated slide outline text exceeds the read budget")
                    return referenced
        return body

    def _classify(
        self,
        placeholder: int | None,
        text_type: int | None,
    ) -> str | None:
        if self.notes:
            if placeholder in HIDDEN_PLACEHOLDERS:
                return None
            if placeholder == PT_NOTES_BODY:
                return "paragraph"
            if placeholder is not None:
                return None
            if text_type == TEXT_TYPE_NOTES:
                return "paragraph"
            return "textbox"
        if placeholder in HIDDEN_PLACEHOLDERS or placeholder == PT_NOTES_BODY:
            return None
        if placeholder in TITLE_PLACEHOLDERS:
            return "title"
        if placeholder in BODY_PLACEHOLDERS:
            return "paragraph"
        if text_type in {TEXT_TYPE_TITLE, TEXT_TYPE_CENTER_TITLE}:
            return "title"
        if placeholder is not None:
            return "textbox"
        if text_type in {
            TEXT_TYPE_BODY,
            TEXT_TYPE_CENTER_BODY,
            TEXT_TYPE_HALF_BODY,
            TEXT_TYPE_QUARTER_BODY,
        }:
            return "paragraph"
        if text_type == TEXT_TYPE_NOTES:
            return None
        return "textbox"

    def _shape_block(self, info: _ShapeInfo) -> list[dict[str, Any]]:
        if info.is_deleted:
            return []
        if info.malformed:
            self.issue("shape_content_partial", info.number)
        body = self._shape_text(info)
        result: list[dict[str, Any]] = []
        if body is not None and body.text and body.text.strip():
            kind = self._classify(info.placeholder, body.text_type)
            if kind is not None:
                block = {"kind": kind, "text": body.text}
                if body.levels is None:
                    self.issue("paragraph_levels_unavailable", info.number)
                elif body.levels and kind != "title":
                    block["paragraph_levels"] = body.levels
                result.append(block)
            elif info.placeholder not in HIDDEN_PLACEHOLDERS:
                self.issue("placeholder_content_unsupported", info.number)
            if (
                not self.notes
                and info.placeholder is not None
                and info.placeholder not in HIDDEN_PLACEHOLDERS
                and info.placeholder not in (
                    TITLE_PLACEHOLDERS | BODY_PLACEHOLDERS | {PT_NOTES_BODY}
                )
            ):
                self.issue("placeholder_role_unsupported", info.number)

        for external_id in info.external_ids:
            block = self.resolve_object(external_id)
            if block is None:
                self.issue("external_object_unavailable", info.number)
            elif not isinstance(block, dict) or "kind" not in block:
                self.issue("external_object_result_invalid", info.number)
            else:
                result.append(block)

        text_found = bool(result)
        visual_placeholder = info.placeholder in {
            PT_OBJECT,
            PT_GRAPH,
            PT_TABLE,
            PT_CLIPART,
            PT_ORG_CHART,
            PT_MEDIA,
            PT_VERTICAL_OBJECT,
            PT_PICTURE,
        }
        unknown_placeholder = (
            info.placeholder is not None
            and info.placeholder not in HIDDEN_PLACEHOLDERS
            and info.placeholder not in (
                TITLE_PLACEHOLDERS | BODY_PLACEHOLDERS | {PT_NOTES_BODY}
            )
        )
        if (
            not info.is_group
            and not text_found
            and not info.external_ids
            and info.placeholder not in HIDDEN_PLACEHOLDERS
            and (info.placeholder is None or visual_placeholder or unknown_placeholder)
        ):
            self.issue("visual_content_unavailable", info.number)
        return result

    def _table_block(
        self,
        group_children: tuple[Any, ...],
        group_shape: Any,
    ) -> dict[str, Any] | None:
        bounds = self._group_bounds(group_shape)
        cells_records = [
            child
            for child in group_children
            if child.kind == RT_OFFICEART_SP and child is not group_shape
        ]
        if bounds is None or not cells_records or len(cells_records) > MAX_TABLE_CELLS:
            return None
        cells: list[tuple[tuple[int, int, int, int], str]] = []
        for cell_record in cells_records:
            info = self._shape_info(cell_record)
            if info.is_deleted:
                continue
            has_text = bool(
                info.text_body is not None
                and info.text_body.text
                and info.text_body.text.strip()
            )
            if (
                info.shape_type in LINE_SHAPE_TYPES
                and not has_text
                and not info.external_ids
                and info.outline_ref is None
                and not info.malformed
            ):
                continue
            if info.is_group or info.external_ids or info.malformed:
                return None
            anchor = info.child_anchor
            if anchor is None:
                return None
            left, top, right, bottom = anchor
            group_left, group_top, group_right, group_bottom = bounds
            if (
                right <= left
                or bottom <= top
                or left < group_left
                or top < group_top
                or right > group_right
                or bottom > group_bottom
            ):
                return None
            body = self._shape_text(info)
            text = body.text if body and body.text else ""
            if info.placeholder is not None:
                kind = self._classify(info.placeholder, body.text_type if body else None)
                if kind is None:
                    return None
            cells.append((anchor, text))
        x_edges = sorted({edge for anchor, _ in cells for edge in (anchor[0], anchor[2])})
        y_edges = sorted({edge for anchor, _ in cells for edge in (anchor[1], anchor[3])})
        columns = len(x_edges) - 1
        rows = len(y_edges) - 1
        if rows < 1 or columns < 1 or rows * columns > MAX_TABLE_CELLS:
            return None
        x_index = {value: index for index, value in enumerate(x_edges)}
        y_index = {value: index for index, value in enumerate(y_edges)}
        matrix = [["" for _ in range(columns)] for _ in range(rows)]
        occupied: set[tuple[int, int]] = set()
        merges: list[dict[str, int]] = []
        for anchor, text in cells:
            left, top, right, bottom = anchor
            col_start = x_index[left]
            row_start = y_index[top]
            col_end = x_index[right]
            row_end = y_index[bottom]
            if col_end <= col_start or row_end <= row_start:
                return None
            for row in range(row_start, row_end):
                for column in range(col_start, col_end):
                    position = (row, column)
                    if position in occupied:
                        return None
                    occupied.add(position)
            matrix[row_start][col_start] = text
            row_span = row_end - row_start
            column_span = col_end - col_start
            if row_span > 1 or column_span > 1:
                merges.append(
                    {
                        "row": row_start + 1,
                        "column": col_start + 1,
                        "row_span": row_span,
                        "column_span": column_span,
                    }
                )
        if len(occupied) != rows * columns:
            return None
        block: dict[str, Any] = {"kind": "table", "rows": matrix}
        if merges:
            block["merges"] = merges
        return block

    def _has_proved_content(self, record: Any) -> bool:
        return bool(record.data) or record.kind in {
            RT_TEXT_HEADER, RT_TEXT_CHARS, RT_TEXT_BYTES, RT_OFFICEART_SP, RT_OFFICEART_SPGR,
        }

    def visit(self, record: Any, *, group_root: bool = False) -> None:
        """Extract supported shape content and report proved unsupported content."""
        if record.kind in {
            RT_OFFICEART_FSPGR,
            RT_OFFICEART_FOPT,
            RT_OFFICEART_SECONDARY_FOPT,
            RT_OFFICEART_TERTIARY_FOPT,
            RT_OFFICEART_FDG,
            RT_OFFICEART_SOLVER,
        }:
            return
        if record.kind == RT_OFFICEART_SPGR:
            self._visit_group(record)
            return
        if record.kind == RT_OFFICEART_SP:
            info = self._shape_info(record)
            if not group_root and not info.is_group:
                blocks = self._shape_block(info)
                self.blocks.extend(blocks)
            elif not group_root and info.is_group:
                self.issue("group_shape_unresolved", info.number)
            return
        if record.kind in DRAWING_CONTAINERS:
            for child in self.children(record):
                if child.kind in DRAWING_CONTAINERS or child.kind == RT_OFFICEART_SPGR:
                    self.visit(child)
                elif record.kind in {0x03EE, 0x03F0}:
                    if child.kind not in NON_CONTENT_SLIDE_RECORDS:
                        if self._has_proved_content(child):
                            self.issue("unsupported_slide_content")
                elif record.kind == RT_DRAWING:
                    if child.kind != RT_OFFICEART_DG and self._has_proved_content(child):
                        self.issue("drawing_content_unsupported")
                elif record.kind == RT_OFFICEART_DG:
                    # A direct SpContainer is the page background shape; regroup items are editing metadata.
                    if child.kind not in {
                        RT_OFFICEART_SPGR,
                        RT_OFFICEART_FDG,
                        RT_OFFICEART_SOLVER,
                        RT_OFFICEART_SP,
                        RT_OFFICEART_REGROUP_ITEMS,
                    } and self._has_proved_content(child):
                        self.issue("drawing_content_unsupported")
        elif self._has_proved_content(record):
            self.issue("unsupported_slide_content")

    def _visit_group(self, record: Any) -> None:
        children = self.children(record)
        group_shapes = [
            child for child in children if child.kind == RT_OFFICEART_SP
        ]
        group_shape = group_shapes[0] if group_shapes else None
        is_table = False
        group_number: int | None = None
        confirmed_group = False
        hidden_notes_image = False
        if group_shape is not None:
            group_info = self._shape_info(group_shape)
            group_number = group_info.number
            if group_info.is_deleted:
                return
            confirmed_group = group_info.is_group
            hidden_notes_image = (
                self.notes
                and group_info.placeholder in {PT_MASTER_NOTES_IMAGE, PT_NOTES_IMAGE}
            )
            if not confirmed_group:
                self.issue("group_structure_ambiguous", group_number)
                group_shape = None
            else:
                is_table, _, bad_flags = self._table_flags(
                    group_shape,
                    group_number,
                )
                if bad_flags:
                    self.issue("officeart_properties_malformed", group_number)
        if hidden_notes_image:
            return
        if is_table and group_shape is not None:
            checkpoint = (
                self.shape_number,
                len(self.issues),
                set(self.referenced_outline),
            )
            table = self._table_block(children, group_shape)
            if table is None:
                self.shape_number = checkpoint[0]
                del self.issues[checkpoint[1] :]
                self.referenced_outline = checkpoint[2]
                self.issue("table_geometry_ambiguous", group_number)
            else:
                self.blocks.append(table)
                for child in children:
                    if child.kind == RT_OFFICEART_SPGR:
                        self.visit(child)
                    elif child.kind not in {
                        RT_OFFICEART_SP,
                        RT_OFFICEART_FSPGR,
                        RT_OFFICEART_FOPT,
                        RT_OFFICEART_SECONDARY_FOPT,
                        RT_OFFICEART_TERTIARY_FOPT,
                    } and self._has_proved_content(child):
                        self.issue("group_content_unsupported", group_number)
                return
        for child in children:
            if (
                confirmed_group
                and child.kind == RT_OFFICEART_SP
                and child is group_shape
            ):
                continue
            if child.kind in {
                RT_OFFICEART_SP,
                RT_OFFICEART_SPGR,
            }:
                self.visit(child)
            elif child.kind not in {
                RT_OFFICEART_FSPGR,
                RT_OFFICEART_FOPT,
                RT_OFFICEART_SECONDARY_FOPT,
                RT_OFFICEART_TERTIARY_FOPT,
            } and self._has_proved_content(child):
                self.issue("group_content_unsupported", group_number)

    def run(self, slide: Any) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        """Visit one slide and return its semantic blocks and extraction issues."""
        self.issues.extend(self.outline_issues)
        self.visit(slide)
        referenced = self.referenced_outline
        for index, outline_text in enumerate(self.outline_texts):
            if index not in referenced and outline_text.text:
                self.issue("outline_text_unreferenced")
        return self.blocks, self.issues


def binary_content(
    record: Any,
    outline: list[Any],
    resolve_object: Callable[[int], dict[str, Any] | None],
    *,
    notes: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Extract proved semantic blocks from one already-selected live page.

    ``record`` is the framed live slide or notes record. ``outline`` contains
    only records after its matching SlidePersistAtom. External object IDs are
    passed to ``resolve_object`` and are never included in returned issues.
    """

    return _Extractor(outline, resolve_object, notes).run(record)
