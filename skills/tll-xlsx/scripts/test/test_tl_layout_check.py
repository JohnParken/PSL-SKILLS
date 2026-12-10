"""Regression tests for the bounded read-only XLSX layout verifier."""

import sys
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stdlib_xlsx import NS, Workbook, encoded_xml, xml
from tl_layout_check import check_layout


class LayoutCheckTests(unittest.TestCase):
    @staticmethod
    def _default_spec():
        values = {
            "A1": "经营情况汇总",
            "A2": "序号", "B2": "资产", "D2": "情况", "E2": "备注",
            "B3": "项目", "C3": "金额",
            "A4": 1, "B4": "资产一", "C4": 12.5, "D4": "正常", "E4": "详细记录一",
            "A5": 2, "B5": "资产二", "C5": 22.5, "D5": "正常", "E5": "详细记录二",
            "A6": 3, "B6": "资产三", "C6": 32.5, "D6": "正常", "E6": "详细记录三",
            "A7": "说明：本表用于演示多级表头和完整黑色边框。",
        }
        return {"sheets": [{"name": "Data", "cells": {
            ref: {"value": value} for ref, value in values.items()
        }}]}

    @staticmethod
    def _simple_spec():
        return {"sheets": [{"name": "Data", "cells": {
            "A1": {"value": "Name"}, "B1": {"value": "Amount"},
            "A2": {"value": "Item"}, "B2": {"value": 10},
        }}]}

    def test_generated_multilevel_default_layout_passes_without_mutation(self):
        book = Workbook.create(self._default_spec())
        before = dict(book.parts)
        report = check_layout(book, "Data", {
            "merges": ["A2:A3", "B2:C2", "D2:D3", "E2:E3"],
            "wrap_cells": ["A7"],
            "black_grid": "A2:E6",
            "orientation": "landscape",
            "paper_size": "A4",
        })

        self.assertEqual(report["schema_version"], "tl_xlsx_layout_check_v1")
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["sheet"], "Data")
        self.assertEqual(report["verification"], "xlsx_structure")
        self.assertNotIn("error_code", report)
        self.assertEqual([item["check"] for item in report["checks"]], [
            "merges", "wrap_cells", "black_grid", "orientation", "paper_size",
        ])
        self.assertEqual(report["checks"][0]["actual"], {
            "matched_count": 4, "missing": [],
        })
        self.assertEqual(report["checks"][1]["actual"], [
            {"cell": "A7", "wrap_text": True},
        ])
        self.assertEqual(report["checks"][2]["actual"]["range"], "A2:E6")
        self.assertEqual(report["checks"][2]["actual"]["checked_units"], 21)
        self.assertEqual(report["checks"][4]["actual"], "A4")
        self.assertEqual(book.parts, before)

    def test_readable_bottom_border_does_not_pass_black_grid(self):
        appearance = {"preset": "readable", "sheets": {"Data": {"range": "A1:B2"}}}
        book = Workbook.create(self._simple_spec(), appearance=appearance)
        before = dict(book.parts)

        report = check_layout(book, "Data", {"black_grid": "A1:B2"})

        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["error_code"], "layout_mismatch")
        grid = report["checks"][0]
        self.assertFalse(grid["passed"])
        self.assertGreater(grid["actual"]["failed_count"], 0)
        self.assertLessEqual(len(grid["actual"]["sample"]), 10)
        self.assertEqual(book.parts, before)

    def test_partial_merge_intersection_fails_with_bounded_diagnostic(self):
        book = Workbook.create(self._simple_spec(), appearance={
            "preset": "readable", "sheets": {"Data": {}}
        })
        part = book.sheets["Data"]
        worksheet = xml(book.parts[part])
        merge_cells = worksheet.find(NS + "mergeCells")
        if merge_cells is None:
            merge_cells = ET.SubElement(worksheet, NS + "mergeCells")
        ET.SubElement(merge_cells, NS + "mergeCell", {"ref": "A1:C1"})
        book.parts[part] = encoded_xml(worksheet)
        before = dict(book.parts)

        report = check_layout(book, "Data", {"black_grid": "B1:B2"})

        self.assertEqual(report["status"], "failed")
        grid = report["checks"][0]["actual"]
        self.assertTrue(any(
            item.get("issue") == "partial_merge_intersection" and item["merge"] == "A1:C1"
            for item in grid["sample"]
        ))
        self.assertLessEqual(len(grid["sample"]), 10)
        self.assertEqual(book.parts, before)

    def test_absent_cell_cannot_inherit_a_black_style_zero(self):
        book = Workbook.create({"sheets": [{"name": "Data", "cells": {
            "A1": {"value": "present"},
        }}]}, appearance={"preset": "readable", "sheets": {"Data": {}}})
        styles = xml(book.parts["xl/styles.xml"])
        borders = styles.find(NS + "borders")
        black_border = ET.Element(NS + "border")
        for side in ("left", "right", "top", "bottom"):
            edge = ET.SubElement(black_border, NS + side, {"style": "thin"})
            ET.SubElement(edge, NS + "color", {"rgb": "FF000000"})
        borders.append(black_border)
        borders.set("count", str(len(borders)))
        styles.find(NS + "cellXfs")[0].set("borderId", str(len(borders) - 1))
        book.parts["xl/styles.xml"] = encoded_xml(styles)
        part = book.sheets["Data"]
        worksheet = xml(book.parts[part])
        worksheet.find(NS + "sheetData/" + NS + "row/" + NS + "c").set("s", "0")
        book.parts[part] = encoded_xml(worksheet)
        book.cells["Data"]["A1"]["style"] = "0"
        before = dict(book.parts)

        report = check_layout(book, "Data", {"black_grid": "A1:B1"})

        self.assertEqual(report["status"], "failed")
        grid = report["checks"][0]["actual"]
        self.assertEqual(grid["failed_count"], 1)
        self.assertEqual(grid["sample"], [{
            "cell": "B1", "missing_sides": ["left", "right", "top", "bottom"],
        }])
        self.assertEqual(book.parts, before)

    def test_invalid_bounded_or_closed_input_raises_without_mutation(self):
        book = Workbook.create(self._simple_spec())
        before = dict(book.parts)
        too_many_cells = ["A" + str(row) for row in range(1, 66)]
        invalid_requests = (
            {"wrap_cells": too_many_cells},
            {"black_grid": "A1:Z900"},
            {"wrap_cells": []},
            {"merges": []},
            {"unexpected": True},
        )
        for request in invalid_requests:
            with self.subTest(request=list(request)):
                with self.assertRaises(ValueError):
                    check_layout(book, "Data", request)
                self.assertEqual(book.parts, before)


if __name__ == "__main__":
    unittest.main()
