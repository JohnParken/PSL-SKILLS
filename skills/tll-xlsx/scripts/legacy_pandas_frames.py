"""Load bounded worksheet frames for the legacy pandas-profile workflow."""

from __future__ import annotations

from contextlib import closing
from io import BytesIO
from typing import TYPE_CHECKING

from stdlib_xlsx import address
from xlsx_openpyxl import require_openpyxl

if TYPE_CHECKING:
    from pandas import DataFrame


MAX_PROFILE_GRID_CELLS = 1_000_000
load_workbook = require_openpyxl().load_workbook


def _selected_bounds(book, sheet):
    """Return selected sheet names and their dense A1-based bounds."""
    cells_by_sheet = book.cells
    if sheet is None:
        sheet_names = list(cells_by_sheet)
    else:
        if not isinstance(sheet, str):
            raise ValueError("sheet must be a worksheet name or None")
        if sheet not in cells_by_sheet:
            raise ValueError("Unknown worksheet: " + sheet)
        sheet_names = [sheet]

    bounds_by_sheet = {}
    expanded_cells = 0
    for sheet_name in sheet_names:
        sheet_cells = cells_by_sheet[sheet_name]
        if not sheet_cells:
            bounds_by_sheet[sheet_name] = None
            continue

        max_row = 0
        max_column = 0
        for ref in sheet_cells:
            row, column = address(ref)
            max_row = max(max_row, row)
            max_column = max(max_column, column)

        expanded_cells += max_row * max_column
        if expanded_cells > MAX_PROFILE_GRID_CELLS:
            raise ValueError(
                "Pandas profile expansion exceeds cell limit: "
                f"{expanded_cells} dense cells across selected worksheets "
                f"(limit {MAX_PROFILE_GRID_CELLS})"
            )
        bounds_by_sheet[sheet_name] = (max_row, max_column)

    return sheet_names, bounds_by_sheet


def _convert_cell(cell, raw_cell, epoch):
    """Match pandas' scalar conversion and normalize elapsed values by format."""
    from openpyxl.styles.numbers import is_timedelta_format
    from openpyxl.utils.datetime import from_excel

    if cell.value is None:
        return ""
    if cell.data_type == "e":
        return float("nan")
    if is_timedelta_format(cell.number_format) and raw_cell is not None:
        if raw_cell.get("type") == "n" and raw_cell.get("value") is not None:
            return from_excel(
                float(raw_cell["value"]),
                epoch=epoch,
                timedelta=True,
            )
    if cell.data_type == "n":
        value = int(cell.value)
        if value == cell.value:
            return value
        return float(cell.value)
    return cell.value


def _read_sheet_rows(worksheet, max_row, max_column, sheet_cells, epoch):
    """Stage validated nonblank cells, then expand once for pandas parsing."""
    sparse_rows = {}
    last_row_with_data = 0
    max_column_with_data = 0
    with closing(worksheet.iter_rows(min_row=1, max_row=max_row, min_col=1, max_col=max_column)) as rows:
        for row_number, row in enumerate(rows, start=1):
            sparse_row = {}
            for cell in row:
                if cell.value is None:
                    continue
                raw_cell = sheet_cells.get(cell.coordinate)
                if raw_cell is None:
                    continue
                value = _convert_cell(cell, raw_cell, epoch)
                if value != "":
                    sparse_row[cell.column] = value
            if sparse_row:
                sparse_rows[row_number] = sparse_row
                last_row_with_data = row_number
                max_column_with_data = max(
                    max_column_with_data,
                    max(sparse_row),
                )

    if not sparse_rows:
        return []

    blank_row = [""] * max_column_with_data
    rows = [blank_row] * last_row_with_data
    for row_number, sparse_row in sparse_rows.items():
        converted_row = [""] * max_column_with_data
        for column, value in sparse_row.items():
            converted_row[column - 1] = value
        rows[row_number - 1] = converted_row
    return rows


def _frame_from_rows(rows, sheet_name):
    from pandas import DataFrame
    from pandas.errors import EmptyDataError
    from pandas.io.parsers import TextParser

    if not rows:
        return DataFrame()

    try:
        with TextParser(rows, header=0, skip_blank_lines=False) as parser:
            return parser.read()
    except EmptyDataError:
        return DataFrame()
    except (ValueError, TypeError, OverflowError) as error:
        if error.args:
            error.args = (f"{error.args[0]} (sheet: {sheet_name})", *error.args[1:])
        raise


def load_excel_frames(data: bytes, book, *, sheet: str | None = None) -> dict[str, DataFrame]:
    """Return pandas-profile DataFrames for the selected worksheets.

    ``book`` is the already validated ``stdlib_xlsx.Workbook`` parsed from the
    same immutable byte snapshot. Its cell references bound the sparse staging
    and total dense profile expansion so unchecked worksheet dimensions cannot
    expand memory.
    """
    from pandas import DataFrame

    sheet_names, bounds_by_sheet = _selected_bounds(book, sheet)

    stream = BytesIO(data)
    workbook = None
    try:
        workbook = load_workbook(
            stream,
            read_only=True,
            data_only=True,
            keep_links=False,
        )
        frames = {}
        for sheet_name in sheet_names:
            bounds = bounds_by_sheet[sheet_name]
            if bounds is None:
                frames[sheet_name] = DataFrame()
                continue

            if sheet_name not in workbook.sheetnames:
                raise ValueError("Worksheet is missing from XLSX bytes: " + sheet_name)
            rows = _read_sheet_rows(
                workbook[sheet_name],
                *bounds,
                book.cells[sheet_name],
                workbook.epoch,
            )
            frames[sheet_name] = _frame_from_rows(rows, sheet_name)
        return frames
    finally:
        try:
            if workbook is not None:
                workbook.close()
        finally:
            stream.close()
