"""Focused tests for semantic extraction from framed MS-PPT records."""

from dataclasses import dataclass
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dps_binary_content import binary_content


RT_TEXT_HEADER = 0x0F9F
RT_TEXT_CHARS = 0x0FA0
RT_TEXT_BYTES = 0x0FA8
RT_OUTLINE_TEXT_REF = 0x0F9E
RT_CSTRING = 0x0FBA
RT_PLACEHOLDER = 0x0BC3
RT_EXOBJ_REF = 0x0BC1
RT_SLIDE = 0x03EE
RT_NOTES = 0x03F0
RT_DRAWING = 0x040C
RT_OFFICEART_DG = 0xF002
RT_SPGR = 0xF003
RT_SP = 0xF004
RT_FSPGR = 0xF009
RT_FSP = 0xF00A
RT_FOPT = 0xF00B
RT_CLIENT_TEXTBOX = 0xF00D
RT_CHILD_ANCHOR = 0xF00F
RT_CLIENT_DATA = 0xF011
TEXT_TYPE_TITLE = 0
TEXT_TYPE_BODY = 1
TEXT_TYPE_NOTES = 2
PT_NOTES_IMAGE = 11
PT_NOTES_BODY = 12
PT_TITLE = 13
PT_BODY = 14
TABLE_PROPERTIES_ID = 0x039F


@dataclass(frozen=True)
class Record:
    """Represent a framed record and its already-built test children."""

    kind: int
    data: memoryview = memoryview(b"")
    version: int = 0
    instance: int = 0
    nested: tuple["Record", ...] = ()

    def children(self) -> tuple["Record", ...]:
        """Return the nested records supplied by the fixture."""
        return iter(self.nested)


def rec(
    kind: int,
    data: bytes = b"",
    *,
    version: int = 0,
    instance: int = 0,
    children: tuple[Record, ...] = (),
) -> Record:
    """Create a record fixture with an optional nested child sequence."""
    return Record(kind, memoryview(data), version, instance, children)


def text_header(text_type: int) -> Record:
    """Create a text-header atom with the requested presentation text role."""
    return rec(RT_TEXT_HEADER, struct.pack("<I", text_type))


def text_chars(text: str) -> Record:
    """Create a UTF-16LE text atom from a Python string."""
    return rec(RT_TEXT_CHARS, text.encode("utf-16le"))


def text_bytes(value: bytes) -> Record:
    """Create an 8-bit text atom from the supplied bytes."""
    return rec(RT_TEXT_BYTES, value)


def shape(
    *,
    text: str | None = None,
    text_type: int = TEXT_TYPE_BODY,
    placeholder: int | None = None,
    outline_ref: int | None = None,
    external_id: int | None = None,
    anchor: tuple[int, int, int, int] | None = None,
    shape_type: int = 0x0A,
    group: bool = False,
    deleted: bool = False,
    extra_children: tuple[Record, ...] = (),
) -> Record:
    """Build a shape fixture with optional text, metadata, references and anchors."""
    shape_children = [
        rec(
            RT_FSP,
            struct.pack("<II", 7, int(group) | (0x08 if deleted else 0)),
            instance=shape_type,
        )
    ]
    if anchor is not None:
        shape_children.append(rec(RT_CHILD_ANCHOR, struct.pack("<iiii", *anchor)))
    if text is not None:
        shape_children.append(
            rec(
                RT_CLIENT_TEXTBOX,
                children=(text_header(text_type), text_chars(text)),
            )
        )
    if outline_ref is not None:
        shape_children.append(
            rec(
                RT_CLIENT_TEXTBOX,
                children=(rec(RT_OUTLINE_TEXT_REF, struct.pack("<i", outline_ref)),),
            )
        )
    client_records = []
    if placeholder is not None:
        client_records.append(
            rec(RT_PLACEHOLDER, struct.pack("<IB", 0, placeholder))
        )
    if external_id is not None:
        client_records.append(rec(RT_EXOBJ_REF, struct.pack("<I", external_id)))
    if client_records:
        shape_children.append(rec(RT_CLIENT_DATA, children=tuple(client_records)))
    shape_children.extend(extra_children)
    return rec(RT_SP, children=tuple(shape_children))


def group_shape(
    *,
    bounds: tuple[int, int, int, int] | None = None,
    table: bool = False,
    placeholder: int | None = None,
    shape_type: int = 0x0A,
    deleted: bool = False,
) -> Record:
    """Build a group-shape fixture with optional table and geometry metadata."""
    children = []
    if bounds is not None:
        children.append(rec(RT_FSPGR, struct.pack("<iiii", *bounds)))
    children.append(
        rec(
            RT_FSP,
            struct.pack("<II", 1, 1 | (0x08 if deleted else 0)),
            instance=shape_type,
        )
    )
    if table:
        opid = TABLE_PROPERTIES_ID
        # MS-ODRAW reserves the high value bits; only fIsTable is meaningful.
        children.append(
            rec(
                RT_FOPT,
                struct.pack("<HI", opid, 0x40000001),
                instance=1,
            )
        )
    if placeholder is not None:
        client_data = rec(
            RT_CLIENT_DATA,
            children=(rec(RT_PLACEHOLDER, struct.pack("<IB", 0, placeholder)),),
        )
        children.append(client_data)
    return rec(RT_SP, children=tuple(children))


def office_group(*members: Record) -> Record:
    """Wrap supplied shape records in an OfficeArt group container."""
    return rec(RT_SPGR, children=tuple(members))


def live_page(*members: Record, notes: bool = False, extra=()) -> Record:
    """Build a live slide or notes page with the supplied drawing records."""
    drawing_group = rec(
        RT_SPGR,
        children=(group_shape(), *members),
    )
    drawing = rec(
        RT_DRAWING,
        children=(rec(RT_OFFICEART_DG, children=(drawing_group,)),),
    )
    return rec(RT_NOTES if notes else RT_SLIDE, children=(drawing, *extra))


class BinaryContentTests(unittest.TestCase):
    """Exercise binary slide text, shapes, tables and content-gap handling."""

    def test_saved_paragraph_levels_use_utf16_units_and_preserve_flat_text_on_error(self):
        """Keep flat text while reporting malformed saved paragraph levels."""
        original = "A🙂\r二级"
        first = struct.pack("<IHIH", 4, 0, 1, 1)
        second = struct.pack("<IHI", 3, 2, 0)
        character_run = struct.pack("<II", 7, 0)
        for style, expected in [(first + second + character_run, [0, 2]),
                                (first + second[:3], None)]:
            source = (text_header(TEXT_TYPE_BODY), text_chars(original), rec(4001, style))
            for drawing, outline in [(shape(placeholder=PT_BODY, outline_ref=0), source),
                                     (shape(placeholder=PT_BODY, extra_children=(rec(RT_CLIENT_TEXTBOX, children=source),)), ())]:
                blocks, issues = binary_content(live_page(drawing), list(outline), lambda _: None)
                self.assertEqual(blocks[0]["text"], "A🙂\n二级")
                self.assertEqual(blocks[0].get("paragraph_levels"), expected)
                self.assertEqual([issue["code"] for issue in issues], ["paragraph_levels_unavailable"] if expected is None else [])

    def extract(
        self,
        page: Record,
        outline: list[Record] | None = None,
        callback=None,
        *,
        notes: bool = False,
    ):
        """Extract a fixture page with an optional outline and object resolver."""
        return binary_content(
            page,
            outline or [],
            callback or (lambda _object_id: None),
            notes=notes,
        )

    def test_utf16_chinese_low_byte_high_character_and_joined_atoms(self):
        """Decode mixed legacy byte and UTF-16 atoms while joining their text."""
        page = live_page(
            shape(text="中文"),
            rec(
                RT_SP,
                children=(
                    rec(RT_FSP, struct.pack("<II", 8, 0), instance=0x0A),
                    rec(
                        RT_CLIENT_TEXTBOX,
                        children=(
                            text_header(TEXT_TYPE_BODY),
                            text_bytes(b"caf\xe9"),
                            text_chars("!"),
                        ),
                    ),
                ),
            ),
        )
        blocks, issues = self.extract(page)
        self.assertEqual(
            blocks,
            [
                {"kind": "paragraph", "text": "中文"},
                {"kind": "paragraph", "text": "café!"},
            ],
        )
        self.assertEqual(issues, [])

    def test_malformed_utf16_retains_replacement_and_reports_partial(self):
        """Retain replacement text and a partial issue for malformed UTF-16."""
        broken_text = rec(
            RT_SP,
            children=(
                rec(RT_FSP, struct.pack("<II", 9, 0), instance=0x0A),
                rec(
                    RT_CLIENT_TEXTBOX,
                    children=(
                        text_header(TEXT_TYPE_BODY),
                        rec(RT_TEXT_CHARS, b"\x00\xd8"),
                    ),
                ),
            ),
        )
        odd_text = rec(
            RT_SP,
            children=(
                rec(RT_FSP, struct.pack("<II", 10, 0), instance=0x0A),
                rec(
                    RT_CLIENT_TEXTBOX,
                    children=(text_header(TEXT_TYPE_BODY), rec(RT_TEXT_CHARS, b"A\x00\xff")),
                ),
            ),
        )
        blocks, issues = self.extract(live_page(broken_text, odd_text))
        self.assertEqual(
            [block["text"] for block in blocks],
            ["�", "A"],
        )
        self.assertEqual(
            [issue["code"] for issue in issues],
            [
                "text_encoding_invalid",
                "shape_content_partial",
                "text_encoding_invalid",
                "shape_content_partial",
            ],
        )

    def test_title_role_and_paragraph_normalization(self):
        """Classify title placeholders and normalize paragraph line breaks."""
        page = live_page(
            shape(text="标题", text_type=TEXT_TYPE_BODY, placeholder=PT_TITLE),
            shape(text="one\rtwo\vthree", placeholder=PT_BODY),
        )
        blocks, issues = self.extract(page)
        self.assertEqual(
            blocks,
            [
                {"kind": "title", "text": "标题"},
                {"kind": "paragraph", "text": "one\ntwo\nthree"},
            ],
        )
        self.assertEqual(issues, [])

    def test_repeated_and_distinct_shape_text_is_preserved(self):
        """Preserve repeated text and distinct text from separate shapes."""
        page = live_page(
            shape(text="repeat"),
            shape(text="repeat"),
            shape(text="different"),
        )
        blocks, _issues = self.extract(page)
        self.assertEqual(
            [block["text"] for block in blocks],
            ["repeat", "repeat", "different"],
        )

    def test_private_records_and_graphics_report_gaps_without_names(self):
        """Report unsupported content records without exposing private record names."""
        private_kind = 0x7777
        page = live_page(
            shape(shape_type=0x05),
            extra=(rec(private_kind, b"private payload"),),
        )
        blocks, issues = self.extract(page)
        codes = [issue["code"] for issue in issues]
        self.assertEqual(blocks, [])
        self.assertIn("visual_content_unavailable", codes)
        self.assertIn("unsupported_slide_content", codes)
        self.assertTrue(all("7777" not in repr(issue) for issue in issues))

    def test_external_object_callback_and_missing_reference(self):
        """Resolve referenced external objects once and report missing references."""
        page = live_page(shape(external_id=91), shape(external_id=92))
        calls = []

        def resolve(object_id):
            calls.append(object_id)
            if object_id == 91:
                return {"kind": "chart", "title": "Quarterly"}
            return None

        blocks, issues = self.extract(page, callback=resolve)
        self.assertEqual(calls, [91, 92])
        self.assertEqual(blocks, [{"kind": "chart", "title": "Quarterly"}])
        self.assertEqual(issues, [{"code": "external_object_unavailable", "object": "shape 3"}])
        self.assertNotIn("92", repr(issues))

    def test_deleted_shapes_and_groups_never_emit_text_or_resolve_objects(self):
        """Ignore deleted shapes and groups, including their object references."""
        calls = []
        deleted_group = office_group(
            group_shape(deleted=True),
            shape(text="deleted group text", external_id=99),
        )
        page = live_page(
            shape(text="deleted shape text", external_id=98, deleted=True),
            deleted_group,
        )
        blocks, issues = self.extract(
            page,
            callback=calls.append,
        )
        self.assertEqual(blocks, [])
        self.assertEqual(issues, [])
        self.assertEqual(calls, [])

    def test_outline_reference_coalesces_atoms_without_duplicate_output(self):
        """Join outline text atoms once when multiple shapes reference the same entry."""
        outline = [
            text_header(TEXT_TYPE_TITLE),
            text_chars("Heading "),
            text_chars("text"),
        ]
        page = live_page(shape(outline_ref=0))
        blocks, issues = self.extract(page, outline)
        self.assertEqual(blocks, [{"kind": "title", "text": "Heading text"}])
        self.assertEqual(issues, [])

        duplicate_text_shape = live_page(
            shape(text="Heading text", text_type=TEXT_TYPE_TITLE, outline_ref=0)
        )
        blocks, issues = self.extract(duplicate_text_shape, outline)
        self.assertEqual(blocks, [{"kind": "title", "text": "Heading text"}])
        self.assertIn("textbox_text_ref_conflict", [issue["code"] for issue in issues])

    def test_outline_reference_missing_and_unreferenced_are_partial(self):
        """Report missing and unreferenced outline entries as partial content."""
        page = live_page(shape(outline_ref=7))
        blocks, issues = self.extract(
            page,
            [text_header(TEXT_TYPE_BODY), text_chars("unused")],
        )
        codes = [issue["code"] for issue in issues]
        self.assertEqual(blocks, [])
        self.assertIn("outline_reference_missing", codes)
        self.assertIn("outline_text_unreferenced", codes)

    def test_notes_body_and_custom_text_filter_metadata_and_slide_image(self):
        """Keep notes body text while filtering metadata and notes-slide imagery."""
        notes_image_group = office_group(
            group_shape(placeholder=PT_NOTES_IMAGE),
            shape(shape_type=0x01),
        )
        page = live_page(
            shape(text="speaker notes", text_type=TEXT_TYPE_NOTES, placeholder=PT_NOTES_BODY),
            shape(text="custom note", text_type=4),
            shape(text="date", placeholder=7),
            shape(text="slide number", placeholder=8),
            shape(text="footer", placeholder=9),
            shape(text="header", placeholder=10),
            shape(text="image placeholder", placeholder=PT_NOTES_IMAGE),
            notes_image_group,
            office_group(group_shape(placeholder=5), shape(shape_type=0x01)),
            notes=True,
        )
        blocks, issues = self.extract(page, notes=True)
        self.assertEqual(
            blocks,
            [
                {"kind": "paragraph", "text": "speaker notes"},
                {"kind": "textbox", "text": "custom note"},
            ],
        )
        self.assertEqual(issues, [])

    def test_grouped_shapes_keep_tree_order(self):
        """Preserve nested group order when emitting shape text blocks."""
        nested_group = office_group(
            group_shape(),
            shape(text="nested", text_type=TEXT_TYPE_BODY),
        )
        page = live_page(
            office_group(
                group_shape(),
                shape(text="first"),
                nested_group,
                shape(text="last"),
            ),
        )
        blocks, issues = self.extract(page)
        self.assertEqual(
            [block["text"] for block in blocks],
            ["first", "nested", "last"],
        )
        self.assertEqual(issues, [])

    def test_proven_table_uses_cell_anchors_and_ignores_line_decoration(self):
        """Build a table from cell anchors while ignoring decorative line shapes."""
        merged_cell = shape(text="merged", anchor=(0, 0, 200, 50))
        bottom_left = shape(text="A", anchor=(0, 50, 100, 100))
        bottom_right = shape(text="B", anchor=(100, 50, 200, 100))
        border = shape(shape_type=0x14)
        table_group = office_group(
            group_shape(bounds=(0, 0, 200, 100), table=True),
            merged_cell,
            bottom_left,
            bottom_right,
            border,
        )
        blocks, issues = self.extract(live_page(table_group))
        self.assertEqual(
            blocks,
            [
                {
                    "kind": "table",
                    "rows": [["merged", ""], ["A", "B"]],
                    "merges": [
                        {"row": 1, "column": 1, "row_span": 1, "column_span": 2}
                    ],
                }
            ],
        )
        self.assertEqual(issues, [])

    def test_ambiguous_table_keeps_cell_text_and_partial_issue(self):
        """Retain cell text and report a gap when table geometry is ambiguous."""
        table_group = office_group(
            group_shape(bounds=(0, 0, 200, 100), table=True),
            shape(text="A", anchor=(0, 0, 100, 50)),
            shape(text="B", anchor=(100, 50, 200, 100)),
        )
        blocks, issues = self.extract(live_page(table_group))
        self.assertEqual(
            [block["text"] for block in blocks],
            ["A", "B"],
        )
        self.assertIn(
            "table_geometry_ambiguous",
            [issue["code"] for issue in issues],
        )

    def test_generic_metadata_atom_is_not_emitted_as_text(self):
        """Exclude generic metadata atoms from user-facing slide text."""
        generic_cstring = rec(RT_CSTRING, "metadata only".encode("utf-16le"))
        page = live_page(
            rec(
                RT_SP,
                children=(
                    rec(RT_FSP, struct.pack("<II", 1, 0), instance=0x0A),
                    rec(RT_CLIENT_TEXTBOX, children=(generic_cstring,)),
                ),
            ),
        )
        blocks, _issues = self.extract(page)
        self.assertEqual(blocks, [])

        page_with_name_metadata = live_page(extra=(generic_cstring,))
        blocks, issues = self.extract(page_with_name_metadata)
        self.assertEqual(blocks, [])
        self.assertEqual(issues, [])


if __name__ == "__main__":
    unittest.main()
