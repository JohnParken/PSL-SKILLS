"""In-memory contract tests for the DPS PresentationML semantic reader."""

from __future__ import annotations

import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from dps_xml_content import A, C, M, MC, P, R, xml_content


def q(namespace: str, local: str) -> str:
    """Build an ElementTree expanded name from a namespace and local name."""
    return "{%s}%s" % (namespace, local)


def add(
    parent: ET.Element,
    namespace: str,
    local: str,
    attributes: dict | None = None,
    text: str | None = None,
) -> ET.Element:
    """Append and return one expanded-name XML element with optional text."""
    element = ET.SubElement(parent, q(namespace, local), attributes or {})
    element.text = text
    return element


def make_slide(root_name: str = "sld") -> tuple[ET.Element, ET.Element]:
    """Build a minimal PresentationML slide root and shape tree for tests."""
    root = ET.Element(q(P, root_name))
    common = add(root, P, "cSld")
    tree = add(common, P, "spTree")
    return root, tree


def add_shape(
    parent: ET.Element,
    name: str,
    paragraphs: list[str],
    placeholder: str | None = None,
    textbox: bool = False,
) -> ET.Element:
    """Add a text shape with the requested title role, body and name."""
    shape = add(parent, P, "sp")
    non_visual = add(shape, P, "nvSpPr")
    add(non_visual, P, "cNvPr", {"id": str(len(parent)), "name": name})
    shape_props = add(non_visual, P, "cNvSpPr", {"txBox": "1" if textbox else "0"})
    del shape_props
    nv_props = add(non_visual, P, "nvPr")
    if placeholder is not None:
        add(nv_props, P, "ph", {"type": placeholder})
    add(shape, P, "spPr")
    body = add(shape, P, "txBody")
    add(body, A, "bodyPr")
    add(body, A, "lstStyle")
    for paragraph_text in paragraphs:
        paragraph = add(body, A, "p")
        chunks = paragraph_text.split("\n")
        for index, chunk in enumerate(chunks):
            run = add(paragraph, A, "r")
            add(run, A, "t", text=chunk)
            if index < len(chunks) - 1:
                add(paragraph, A, "br")
    return shape


def add_group(parent: ET.Element, name: str) -> ET.Element:
    """Add a named grouped shape to a PresentationML shape tree."""
    group = add(parent, P, "grpSp")
    non_visual = add(group, P, "nvGrpSpPr")
    add(non_visual, P, "cNvPr", {"id": str(len(parent)), "name": name})
    add(non_visual, P, "cNvGrpSpPr")
    add(non_visual, P, "nvPr")
    add(group, P, "grpSpPr")
    return group


def add_frame(parent: ET.Element, name: str) -> ET.Element:
    """Add a named graphic frame to a PresentationML shape tree."""
    frame = add(parent, P, "graphicFrame")
    non_visual = add(frame, P, "nvGraphicFramePr")
    add(non_visual, P, "cNvPr", {"id": str(len(parent)), "name": name})
    add(non_visual, P, "cNvGraphicFramePr")
    add(non_visual, P, "nvPr")
    add(frame, P, "xfrm")
    graphic = add(frame, A, "graphic")
    return add(graphic, A, "graphicData")


def add_table_cell(
    row: ET.Element,
    value: str,
    properties: dict | None = None,
) -> ET.Element:
    """Add a table cell with text and optional merge-span properties."""
    cell = add(row, A, "tc", properties or {})
    body = add(cell, A, "txBody")
    add(body, A, "bodyPr")
    add(body, A, "lstStyle")
    paragraph = add(body, A, "p")
    if value:
        run = add(paragraph, A, "r")
        add(run, A, "t", text=value)
    add(cell, A, "tcPr")
    return cell


def add_chart_title(chart: ET.Element, text: str) -> None:
    """Add a rich-text chart title with one text run."""
    title = add(chart, C, "title")
    tx = add(title, C, "tx")
    rich = add(tx, C, "rich")
    add(rich, A, "bodyPr")
    add(rich, A, "lstStyle")
    paragraph = add(rich, A, "p")
    for part in (text[:2], text[2:]):
        run = add(paragraph, A, "r")
        add(run, A, "t", text=part)


def add_reference(
    parent: ET.Element,
    container_tag: str,
    reference_tag: str,
    cache_tag: str,
    points: list[tuple[int, str]],
    count: int | None,
    formula: str | None = None,
) -> ET.Element:
    """Add a chart reference with formula, saved cache and indexed points."""
    container = add(parent, C, container_tag)
    reference = add(container, C, reference_tag)
    if formula is not None:
        add(reference, C, "f", text=formula)
    cache = add(reference, C, cache_tag)
    if count is not None:
        add(cache, C, "ptCount", {"val": str(count)})
    for index, value in points:
        point = add(cache, C, "pt", {"idx": str(index)})
        add(point, C, "v", text=value)
    return container


def make_sparse_chart() -> ET.Element:
    """Build chart XML with sparse caches and saved literal categories."""
    chart_space = ET.Element(q(C, "chartSpace"))
    chart = add(chart_space, C, "chart")
    add_chart_title(chart, "Sales")
    plot = add(chart, C, "plotArea")
    bar_chart = add(plot, C, "barChart")
    series = add(bar_chart, C, "ser")
    tx = add(series, C, "tx")
    tx_ref = add(tx, C, "strRef")
    add(tx_ref, C, "f", text="Sheet1!$B$1")
    cache = add(tx_ref, C, "strCache")
    name_point = add(cache, C, "pt", {"idx": "0"})
    add(name_point, C, "v", text="北区")
    add_reference(
        series,
        "cat",
        "strRef",
        "strCache",
        [(0, "Q1"), (2, "Q3")],
        3,
        "Sheet1!$A$2:$A$4",
    )
    add_reference(
        series,
        "val",
        "numRef",
        "numCache",
        [(0, "12.50"), (2, "37.00")],
        3,
        "Sheet1!$B$2:$B$4",
    )
    literal_series = add(add(plot, C, "lineChart"), C, "ser")
    literal_name = add(add(literal_series, C, "tx"), C, "strLit")
    literal_name_point = add(literal_name, C, "pt", {"idx": "0"})
    add(literal_name_point, C, "v", text="Literal series")
    literal_categories = add(add(literal_series, C, "cat"), C, "strLit")
    add(literal_categories, C, "ptCount", {"val": "2"})
    for index, value in enumerate(("Jan", "Feb")):
        point = add(literal_categories, C, "pt", {"idx": str(index)})
        add(point, C, "v", text=value)
    literal_values = add(add(literal_series, C, "val"), C, "numLit")
    add(literal_values, C, "ptCount", {"val": "2"})
    for index, value in enumerate(("1.0", "2.0")):
        point = add(literal_values, C, "pt", {"idx": str(index)})
        add(point, C, "v", text=value)
    axis = add(plot, C, "valAx")
    add(axis, C, "axId", {"val": "1"})
    axis_title = add(axis, C, "title")
    rich = add(add(axis_title, C, "tx"), C, "rich")
    paragraph = add(rich, A, "p")
    run = add(paragraph, A, "r")
    add(run, A, "t", text="Revenue (USD)")
    add(axis, C, "numFmt", {"formatCode": "$0.00"})
    add(axis, C, "majorUnit", {"val": "10"})
    add(chart_space, C, "externalData", {q(R, "id"): "rIdEmbeddedWorkbook"})
    return chart_space


class RequiredChoice(ET.Element):
    """Mark a compatibility Choice with one required namespace URI."""

    def __init__(self, required_namespaces: tuple[str | None, ...]):
        super().__init__(q(MC, "Choice"))
        self.required_namespaces = required_namespaces


class XmlContentTests(unittest.TestCase):
    """Exercise PresentationML text, table, chart and unsupported-object parsing."""

    def test_titles_chinese_nested_groups_and_notes_filter(self) -> None:
        """Extract nested Chinese text and filter notes placeholders by role."""
        slide, tree = make_slide()
        add_shape(tree, "Title", ["主题"], placeholder="title")
        group = add_group(tree, "Group")
        add_shape(group, "Nested", ["第一段", "第二段"])
        add_shape(tree, "Caption", ["line one\nline two"], textbox=True)

        blocks, issues = xml_content(slide, "ppt/slides/slide1.xml", lambda *_: None)

        self.assertEqual(
            blocks,
            [
                {"kind": "title", "text": "主题"},
                {"kind": "paragraph", "text": "第一段\n第二段"},
                {"kind": "textbox", "text": "line one\nline two"},
            ],
        )
        self.assertEqual(issues, [])

        notes, notes_tree = make_slide("notes")
        add_shape(notes_tree, "Body", ["讲者备注"], placeholder="body")
        add_shape(notes_tree, "Footer", ["generated footer"], placeholder="ftr")
        add_shape(notes_tree, "Custom note", ["手写补充"], textbox=True)
        picture = add(notes_tree, P, "pic")
        nv_pic = add(picture, P, "nvPicPr")
        add(nv_pic, P, "cNvPr", {"id": "88", "name": "Slide image"})
        add(nv_pic, P, "cNvPicPr")
        pic_props = add(nv_pic, P, "nvPr")
        add(pic_props, P, "ph", {"type": "sldImg"})
        add(picture, P, "blipFill")
        add(picture, P, "spPr")
        note_blocks, note_issues = xml_content(
            notes, "ppt/notesSlides/notesSlide1.xml", lambda *_: None, notes=True
        )
        self.assertEqual(
            note_blocks,
            [
                {"kind": "paragraph", "text": "讲者备注"},
                {"kind": "textbox", "text": "手写补充"},
            ],
        )
        self.assertEqual(note_issues, [])

    def test_table_rows_and_structural_merge_spans(self) -> None:
        """Return table cells and structural row and column merge spans."""
        slide, tree = make_slide()
        data = add_frame(tree, "Table 1")
        table = add(data, A, "tbl")
        first_row = add(table, A, "tr")
        add_table_cell(first_row, "A", {"gridSpan": "2"})
        add_table_cell(first_row, "", {"hMerge": "1"})
        add_table_cell(first_row, "B", {"gridSpan": "2"})
        add_table_cell(first_row, "", {"hMerge": "1"})
        add_table_cell(first_row, "C", {"rowSpan": "2"})
        second_row = add(table, A, "tr")
        for value in ("d", "e", "f", "g"):
            add_table_cell(second_row, value)
        add_table_cell(second_row, "", {"vMerge": "1"})

        blocks, issues = xml_content(slide, "ppt/slides/slide1.xml", lambda *_: None)

        self.assertEqual(
            blocks,
            [
                {
                    "kind": "table",
                    "rows": [["A", "", "B", "", "C"], ["d", "e", "f", "g", ""]],
                    "merges": [
                        {"row": 1, "column": 1, "row_span": 1, "column_span": 2},
                        {"row": 1, "column": 3, "row_span": 1, "column_span": 2},
                        {"row": 1, "column": 5, "row_span": 2, "column_span": 1},
                    ],
                }
            ],
        )
        self.assertEqual(issues, [])

        partial_slide, partial_tree = make_slide()
        partial_data = add_frame(partial_tree, "Partial table")
        partial_table = add(partial_data, A, "tbl")
        partial_row = add(partial_table, A, "tr")
        add_table_cell(partial_row, "Origin", {"gridSpan": "2"})
        add_table_cell(partial_row, "Unmarked covered cell")
        partial_blocks, partial_issues = xml_content(
            partial_slide, "ppt/slides/slide2.xml", lambda *_: None
        )
        self.assertEqual(partial_blocks[0]["rows"], [["Origin", "Unmarked covered cell"]])
        self.assertNotIn("merges", partial_blocks[0])
        self.assertIn(
            "table_merge_ambiguous", [item["code"] for item in partial_issues]
        )

    def test_sparse_chart_cache_retains_indices_literals_and_units(self) -> None:
        """Preserve sparse chart indices, literal values, units and category sources."""
        slide, tree = make_slide()
        data = add_frame(tree, "Chart 1")
        relationship = add(data, C, "chart", {q(R, "id"): "rIdChart"})
        del relationship
        chart_root = make_sparse_chart()
        calls = []

        def resolve(part: str, rid: str, kind: str):
            calls.append((part, rid, kind))
            return "ppt/charts/chart1.xml", chart_root

        blocks, issues = xml_content(slide, "ppt/slides/slide1.xml", resolve)
        chart = blocks[0]
        series = chart["series"][0]

        self.assertEqual(calls, [("ppt/slides/slide1.xml", "rIdChart", "chart")])
        self.assertEqual(chart["title"], "Sales")
        self.assertEqual(series["name"], "北区")
        self.assertEqual(series["name_source"], "saved_cache")
        self.assertEqual(series["category_source"], "saved_cache")
        self.assertEqual(series["categories"], [{"index": 0, "value": "Q1"}, {"index": 2, "value": "Q3"}])
        self.assertEqual(series["category_holes"], [[1, 1]])
        self.assertEqual(series["values"], [{"index": 0, "value": "12.50"}, {"index": 2, "value": "37.00"}])
        self.assertEqual(series["value_holes"], [[1, 1]])
        self.assertTrue(series["category_formula_present"])
        self.assertEqual(chart["axes"][0]["title"], "Revenue (USD)")
        self.assertEqual(chart["axes"][0]["number_format"], "$0.00")
        self.assertEqual(chart["axes"][0]["major_unit"], "10")
        self.assertNotIn("id", chart["axes"][0])
        literal_series = chart["series"][1]
        self.assertEqual(literal_series["category_source"], "saved_literal")
        self.assertEqual(literal_series["value_source"], "saved_literal")
        self.assertEqual(literal_series["values"][1], {"index": 1, "value": "2.0"})
        self.assertEqual(issues, [])
        rendered = repr((blocks, issues))
        self.assertNotIn("rIdChart", rendered)
        self.assertNotIn("rIdEmbeddedWorkbook", rendered)
        self.assertNotIn("chart1.xml", rendered)

    def test_missing_external_chart_and_missing_value_cache_are_local(self) -> None:
        """Keep missing chart parts and absent cache values local to their objects."""
        slide, tree = make_slide()
        data = add_frame(tree, "External chart")
        add(data, C, "chart", {q(R, "id"): "rIdExternal"})
        blocks, issues = xml_content(slide, "ppt/slides/slide1.xml", lambda *_: None)
        self.assertEqual(blocks[0], {"kind": "chart", "source": "unavailable"})
        self.assertEqual(issues[0]["code"], "chart_unavailable")
        self.assertTrue(issues[0]["object"].startswith("External chart"))
        self.assertNotIn("rIdExternal", repr((blocks, issues)))

        second_slide, second_tree = make_slide()
        second_data = add_frame(second_tree, "Chart with no cache")
        add(second_data, C, "chart", {q(R, "id"): "rIdChart"})
        chart_root = ET.Element(q(C, "chartSpace"))
        series = add(add(add(chart_root, C, "chart"), C, "plotArea"), C, "barChart")
        item = add(series, C, "ser")
        value = add(item, C, "val")
        reference = add(value, C, "numRef")
        add(reference, C, "f", text="Sheet1!$A$1")
        value_blocks, value_issues = xml_content(
            second_slide,
            "ppt/slides/slide2.xml",
            lambda *_: ("ppt/charts/chart2.xml", chart_root),
        )
        result_series = value_blocks[0]["series"][0]
        self.assertEqual(result_series["value_source"], "missing_cache")
        self.assertNotIn("values", result_series)
        self.assertTrue(result_series["value_formula_present"])
        self.assertIn("chart_cache_missing", [item["code"] for item in value_issues])

    def test_value_container_states_and_unknown_chart_types_are_partial(self) -> None:
        """Mark missing or malformed chart value containers and unknown types partial."""
        expected_codes = {
            "absent": "chart_value_container_absent",
            "empty": "chart_value_container_empty",
            "malformed": "chart_value_container_malformed",
        }
        for state, expected_code in expected_codes.items():
            with self.subTest(state=state):
                slide, tree = make_slide()
                data = add_frame(tree, "Value state")
                add(data, C, "chart", {q(R, "id"): "local-rid"})
                root = ET.Element(q(C, "chartSpace"))
                plot = add(add(root, C, "chart"), C, "plotArea")
                series = add(add(plot, C, "barChart"), C, "ser")
                if state == "empty":
                    add(series, C, "val")
                elif state == "malformed":
                    add(add(series, C, "val"), C, "strLit")
                blocks, issues = xml_content(
                    slide,
                    "ppt/slides/slide1.xml",
                    lambda *_, selected=root: ("private/chart.xml", selected),
                )
                self.assertNotIn("series", blocks[0])
                self.assertIn(expected_code, [item["code"] for item in issues])
                self.assertNotIn("local-rid", repr((blocks, issues)))
                self.assertNotIn("private/chart.xml", repr((blocks, issues)))

        slide, tree = make_slide()
        data = add_frame(tree, "Unknown chart")
        add(data, C, "chart", {q(R, "id"): "local-rid"})
        root = ET.Element(q(C, "chartSpace"))
        plot = add(add(root, C, "chart"), C, "plotArea")
        unknown = add(plot, C, "funnelChart")
        series = add(unknown, C, "ser")
        value = add(add(series, C, "val"), C, "numLit")
        point = add(value, C, "pt", {"idx": "0"})
        add(point, C, "v", text="99")
        extension_list = add(plot, C, "extLst")
        extension = add(extension_list, C, "ext", {"uri": "urn:future"})
        stray_series = add(extension, C, "ser")
        stray_value = add(add(stray_series, C, "val"), C, "numLit")
        stray_point = add(stray_value, C, "pt", {"idx": "0"})
        add(stray_point, C, "v", text="100")
        blocks, issues = xml_content(
            slide,
            "ppt/slides/slide1.xml",
            lambda *_: ("private/chart.xml", root),
        )
        self.assertNotIn("series", blocks[0])
        codes = [item["code"] for item in issues]
        self.assertIn("chart_type_unsupported", codes)
        self.assertIn("chart_series_missing", codes)
        self.assertNotIn("100", repr(blocks))

    def test_duplicate_and_out_of_range_chart_points_are_dropped(self) -> None:
        """Drop ambiguous duplicate and out-of-range chart points from cache output."""
        slide, tree = make_slide()
        data = add_frame(tree, "Sparse errors")
        add(data, C, "chart", {q(R, "id"): "local-rid"})
        root = ET.Element(q(C, "chartSpace"))
        plot = add(add(root, C, "chart"), C, "plotArea")
        series = add(add(plot, C, "barChart"), C, "ser")
        values = add(add(series, C, "val"), C, "numRef")
        cache = add(values, C, "numCache")
        add(cache, C, "ptCount", {"val": "2"})
        for value in ("1.0", "2.0"):
            point = add(cache, C, "pt", {"idx": "0"})
            add(point, C, "v", text=value)
        point = add(cache, C, "pt", {"idx": "2"})
        add(point, C, "v", text="3.0")
        blocks, issues = xml_content(
            slide,
            "ppt/slides/slide1.xml",
            lambda *_: ("private/chart.xml", root),
        )
        extracted = blocks[0]["series"][0]
        self.assertNotIn("values", extracted)
        self.assertEqual(extracted["value_holes"], [[0, 1]])
        codes = [item["code"] for item in issues]
        self.assertIn("chart_point_index_duplicate", codes)
        self.assertIn("chart_point_out_of_range", codes)
        self.assertIn("chart_value_container_malformed", codes)

    def test_known_text_only_math_private_nodes_and_hidden_shapes(self) -> None:
        """Keep supported text-only math while excluding private and hidden shapes."""
        slide, tree = make_slide()
        shape = add_shape(tree, "Text object", [])
        body = shape.find("./p:txBody", {"p": P})
        paragraph = add(body, A, "p")
        first_run = add(paragraph, A, "r")
        add(first_run, A, "t", text="before")
        math = add(paragraph, M, "oMath")
        math_run = add(math, M, "r")
        add(math_run, M, "t", text="must not leak")
        extension = add(paragraph, A, "extLst")
        extension_item = add(extension, A, "ext", {"uri": "urn:private"})
        add(extension_item, A, "t", text="metadata text")
        last_run = add(paragraph, A, "fld")
        add(last_run, A, "t", text="after")

        hidden = add_shape(tree, "Hidden shape", ["hidden text"])
        hidden.find("./p:nvSpPr/p:cNvPr", {"p": P}).set("hidden", "1")
        hidden_group = add_group(tree, "Hidden group")
        hidden_group.find("./p:nvGrpSpPr/p:cNvPr", {"p": P}).set("hidden", "true")
        add_shape(hidden_group, "Child", ["hidden group text"])
        add(tree, "urn:private:visible", "drawing")

        blocks, issues = xml_content(slide, "ppt/slides/slide1.xml", lambda *_: None)
        self.assertEqual(blocks, [{"kind": "paragraph", "text": "beforeafter"}])
        codes = [item["code"] for item in issues]
        self.assertIn("unsupported_math_content", codes)
        self.assertIn("unsupported_paragraph_extension", codes)
        self.assertIn("unsupported_visual_object", codes)
        self.assertNotIn("must not leak", repr(blocks))
        self.assertNotIn("metadata text", repr(blocks))
        self.assertNotIn("hidden text", repr(blocks))

    def test_alternate_content_and_unsupported_visual_gaps(self) -> None:
        """Select supported alternate content and report unsupported visual content."""
        slide, tree = make_slide()
        alternate = add(tree, MC, "AlternateContent")
        unknown_choice = RequiredChoice(("urn:future:drawing",))
        unknown_choice.set("Requires", "future")
        alternate.append(unknown_choice)
        add_shape(unknown_choice, "Not selected", ["unsupported branch"])
        fallback = add(alternate, MC, "Fallback")
        add_shape(fallback, "Fallback text", ["fallback text"])

        selected = add(tree, MC, "AlternateContent")
        supported_choice = RequiredChoice((A,))
        selected.append(supported_choice)
        add_shape(supported_choice, "Supported choice", ["selected text"])
        supported_fallback = add(selected, MC, "Fallback")
        add_shape(supported_fallback, "Ignored fallback", ["unused fallback"])

        picture = add(tree, P, "pic")
        nv_pic = add(picture, P, "nvPicPr")
        add(nv_pic, P, "cNvPr", {"id": "40", "name": "Photo"})
        add(nv_pic, P, "cNvPicPr")
        add(nv_pic, P, "nvPr")
        add(picture, P, "blipFill")
        add(picture, P, "spPr")

        data = add_frame(tree, "SmartArt")
        data.set("uri", "http://schemas.openxmlformats.org/drawingml/2006/diagram")
        add(data, "urn:diagram", "relIds")

        blocks, issues = xml_content(slide, "ppt/slides/slide1.xml", lambda *_: None)
        self.assertEqual(
            blocks,
            [
                {"kind": "paragraph", "text": "fallback text"},
                {"kind": "paragraph", "text": "selected text"},
            ],
        )
        codes = [item["code"] for item in issues]
        self.assertIn("alternate_content_fallback_used", codes)
        self.assertIn("unsupported_picture", codes)
        self.assertIn("unsupported_graphic_content", codes)
        self.assertIn("unsupported_graphic_frame", codes)

    def test_resolver_value_error_propagates(self) -> None:
        """Propagate relationship resolver errors rather than masking broken references."""
        slide, tree = make_slide()
        data = add_frame(tree, "Fatal chart")
        add(data, C, "chart", {q(R, "id"): "rIdChart"})

        for error in (ValueError("fatal parent validation"), OSError("unreadable")):
            with self.subTest(error=type(error).__name__):
                def invalid_resolver(*_, failure=error):
                    raise failure

                with self.assertRaises(type(error)):
                    xml_content(slide, "ppt/slides/slide1.xml", invalid_resolver)


if __name__ == "__main__":
    unittest.main()
