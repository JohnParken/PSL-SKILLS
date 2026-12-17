"""Regression tests for the independently packaged legacy pandas-profile loader."""

from io import BytesIO
from datetime import date, timedelta
from pathlib import Path
import sys
import unittest
from unittest import mock
from unittest.mock import MagicMock
import zipfile
from xml.etree import ElementTree


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import legacy_pandas_frames
from openpyxl import Workbook as OpenpyxlWorkbook
from openpyxl.styles import PatternFill
from pandas import isna
from pandas.testing import assert_frame_equal
from stdlib_xlsx import Workbook as CheckedWorkbook


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _cache_formula_results(data, results):
    """Add cached values to openpyxl-written formula cells in memory."""
    source = BytesIO(data)
    output = BytesIO()
    with zipfile.ZipFile(source, "r") as archive:
        members = [(info, archive.read(info.filename)) for info in archive.infolist()]
    with zipfile.ZipFile(output, "w") as archive:
        for info, payload in members:
            if info.filename == "xl/worksheets/sheet1.xml":
                root = ElementTree.fromstring(payload)
                for coordinate, result in results.items():
                    cell = root.find(f".//{{{MAIN_NS}}}c[@r='{coordinate}']")
                    cached = cell.find(f"{{{MAIN_NS}}}v")
                    if cached is None:
                        cached = ElementTree.SubElement(cell, f"{{{MAIN_NS}}}v")
                    cached.text = str(result)
                payload = ElementTree.tostring(root, encoding="utf-8")
            archive.writestr(info, payload)
    return output.getvalue()


def _profile_workbook_bytes():
    workbook = OpenpyxlWorkbook()
    sheet = workbook.active
    sheet.title = "Data"
    sheet.append(["Name", "Score", "Score", "Flag", "When", "Elapsed", None, "Cached", None])
    sheet.append(["alpha", 7.0, 2.5, True, "2024-01-02", 1.0, "#DIV/0!", "=20+22", None])
    sheet["E2"].value = date(2024, 1, 2)
    sheet["E2"].number_format = "yyyy-mm-dd"
    sheet["F2"].value = timedelta(days=1, hours=1, minutes=30)
    sheet["F2"].number_format = "[h]:mm:ss"
    sheet["G2"].data_type = "e"

    # Keep a wholly blank row in the source and a later value to test that it
    # survives parsing while rows after the final value are trimmed.
    sheet["A3"].fill = PatternFill(fill_type="solid", fgColor="FFEEEEEE")
    sheet.append(["beta", 8, 3.5, False, date(2024, 1, 3),
                  timedelta(days=2), None, "=10+3", None])

    # Style-only cells extend XML dimensions without adding visible data.
    sheet["J2"].number_format = "0.00"
    sheet["A10"].fill = PatternFill(fill_type="solid", fgColor="FFEEEEEE")
    buffer = BytesIO()
    workbook.save(buffer)
    return _cache_formula_results(buffer.getvalue(), {"H2": 42, "H4": 13})


class LegacyPandasFramesTests(unittest.TestCase):
    def setUp(self):
        self.data = _profile_workbook_bytes()
        self.book = CheckedWorkbook.from_bytes(self.data, "sample.xlsx")

    def test_header_types_blank_rows_and_cached_formula_values(self):
        frames = legacy_pandas_frames.load_excel_frames(self.data, self.book)
        frame = frames["Data"]

        self.assertEqual(
            list(frame.columns),
            ["Name", "Score", "Score.1", "Flag", "When", "Elapsed", "Unnamed: 6", "Cached"],
        )
        self.assertEqual(len(frame), 3)
        self.assertEqual(frame.iloc[0, 0], "alpha")
        self.assertEqual(frame.iloc[0, 1], 7)
        self.assertEqual(frame.iloc[0, 2], 2.5)
        self.assertTrue(frame.iloc[0, 3])
        self.assertEqual(frame.iloc[0, 4].date().isoformat(), "2024-01-02")
        self.assertEqual(str(frame.dtypes.iloc[5]), "timedelta64[ns]")
        self.assertEqual(str(frame.iloc[0, 5]), "1 days 01:30:00")
        self.assertTrue(isna(frame.iloc[0, 6]))
        self.assertEqual(frame.iloc[0, 7], 42)
        self.assertTrue(frame.iloc[1].isna().all())
        self.assertEqual(frame.iloc[2, 0], "beta")
        self.assertEqual(frame.iloc[2, 7], 13)

    def test_selected_sheet_ignores_unselected_expansion(self):
        fake_book = type("CheckedBook", (), {
            "cells": {
                "Data": self.book.cells["Data"],
                "Huge": {"E200001": {"value": 1}},
            },
        })()

        frames = legacy_pandas_frames.load_excel_frames(self.data, fake_book, sheet="Data")
        self.assertEqual(list(frames), ["Data"])
        self.assertEqual(frames["Data"].iloc[0, 7], 42)

    def test_empty_sheet_returns_empty_frame(self):
        workbook = OpenpyxlWorkbook()
        buffer = BytesIO()
        workbook.save(buffer)
        data = buffer.getvalue()
        checked = CheckedWorkbook.from_bytes(data, "empty.xlsx")

        frames = legacy_pandas_frames.load_excel_frames(data, checked)
        self.assertEqual(list(frames), ["Sheet"])
        self.assertTrue(frames["Sheet"].empty)

    def test_dense_expansion_is_rejected_before_openpyxl_load(self):
        for cells in ({"Data": {"E200001": {"value": 1}}},
                      {"Data": {"E120000": {"value": 1}}, "Other": {"E90000": {"value": 1}}}):
            with self.subTest(sheets=len(cells)):
                fake_book = type("CheckedBook", (), {"cells": cells})()
                with mock.patch.object(legacy_pandas_frames, "load_workbook") as open_workbook:
                    with self.assertRaisesRegex(ValueError, "cell limit"):
                        legacy_pandas_frames.load_excel_frames(b"unused", fake_book)
                open_workbook.assert_not_called()

    def test_row_iterator_is_closed_when_conversion_fails(self):
        """A failed conversion must release the active worksheet iterator."""
        closed = mock.Mock()

        def rows():
            try:
                yield (mock.Mock(value=1, coordinate='A1', column=1),)
            finally:
                closed()

        workbook = MagicMock(sheetnames=['Data'])
        workbook['Data'].iter_rows.return_value = rows()
        with (
            mock.patch.object(legacy_pandas_frames, 'load_workbook', return_value=workbook) as load,
            mock.patch.object(legacy_pandas_frames, '_convert_cell', side_effect=ValueError('bad cell')),
            self.assertRaisesRegex(ValueError, 'bad cell'),
        ):
            legacy_pandas_frames.load_excel_frames(self.data, self.book)
        closed.assert_called_once_with()
        workbook.close.assert_called_once_with()
        self.assertTrue(load.call_args.args[0].closed)

    def test_workbook_is_closed_when_sheet_processing_fails(self):
        fake_book = type("CheckedBook", (), {
            "cells": {"Data": {"A1": {"value": 1}}},
        })()
        workbook = MagicMock()
        workbook.sheetnames = ["Data"]
        with mock.patch.object(legacy_pandas_frames, "load_workbook", return_value=workbook) as opener:
            with mock.patch.object(legacy_pandas_frames, "_read_sheet_rows", side_effect=RuntimeError("broken")):
                with self.assertRaisesRegex(RuntimeError, "broken"):
                    legacy_pandas_frames.load_excel_frames(self.data, fake_book)
        opener.assert_called_once_with(
            mock.ANY,
            read_only=True,
            data_only=True,
            keep_links=False,
        )
        workbook.close.assert_called_once_with()

    @unittest.skipUnless(
        tuple(int(part) for part in __import__("openpyxl").__version__.split(".")[:2]) >= (3, 1),
        "pandas 2.3.3 requires openpyxl >= 3.1 for its own reader",
    )
    def test_values_match_pandas_reader_when_its_version_gate_allows_it(self):
        from pandas import read_excel

        expected = read_excel(BytesIO(self.data), sheet_name="Data", engine="openpyxl")
        actual = legacy_pandas_frames.load_excel_frames(self.data, self.book)["Data"]
        assert_frame_equal(actual, expected)


if __name__ == "__main__":
    unittest.main()
