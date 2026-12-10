#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""2D rectangular header/table preview and read-only static formula audit for tll-xlsx."""
from collections import Counter
from pathlib import Path
import re

from stdlib_xlsx import NS, Workbook, address, xml
from tl_content import extract_workbook_content
from xlsx_read_view import WorksheetSelectionError, bounds as parse_range_bounds, snapshot
from xlsx_xml import parse_xml

MAX_PREVIEW_ROWS = 50
MAX_PREVIEW_COLS = 64
MAX_AUDIT_ERRORS = 500
MAX_MISSING_CACHE_CELLS = 100

BUILTIN_FUNCTIONS = {
    'ABS', 'AND', 'AVERAGE', 'AVERAGEIF', 'AVERAGEIFS', 'CEILING', 'CHOOSE',
    'COLUMN', 'COLUMNS', 'CONCAT', 'CONCATENATE', 'COUNT', 'COUNTA', 'COUNTBLANK',
    'COUNTIF', 'COUNTIFS', 'DATE', 'DATEVALUE', 'DAY', 'DAYS', 'EDATE', 'EOMONTH',
    'EXACT', 'EXP', 'FALSE', 'FIND', 'FLOOR', 'FV', 'HLOOKUP', 'HOUR', 'IF',
    'IFERROR', 'IFNA', 'IFS', 'INDEX', 'INDIRECT', 'INT', 'PMT', 'IRR', 'ISBLANK',
    'ISERR', 'ISERROR', 'ISLOGICAL', 'ISNA', 'ISNONTEXT', 'ISNUMBER', 'ISTEXT',
    'LARGE', 'LEFT', 'LEN', 'LN', 'LOG', 'LOG10', 'LOOKUP', 'LOWER', 'MATCH',
    'MAX', 'MAXIFS', 'MEDIAN', 'MID', 'MIN', 'MINIFS', 'MINUTE', 'MOD', 'MONTH',
    'MROUND', 'N', 'NA', 'NETWORKDAYS', 'NOT', 'NOW', 'NPER', 'NPV', 'OFFSET',
    'OR', 'PERCENTILE', 'PI', 'POWER', 'PRODUCT', 'PROPER', 'PV', 'QUARTILE',
    'QUOTIENT', 'RAND', 'RANDBETWEEN', 'RANK', 'RATE', 'REPLACE', 'REPT',
    'RIGHT', 'ROUND', 'ROUNDDOWN', 'ROUNDUP', 'ROW', 'ROWS', 'SEARCH', 'SECOND',
    'SIGN', 'SMALL', 'SORT', 'SQRT', 'STDEV', 'STDEVP', 'SUBSTITUTE', 'SUBTOTAL',
    'SUM', 'SUMIF', 'SUMIFS', 'SUMPRODUCT', 'TEXT', 'TEXTJOIN', 'TIME', 'TODAY',
    'TRANSPOSE', 'TRIM', 'TRUE', 'TRUNC', 'UNIQUE', 'UPPER', 'VALUE', 'VAR',
    'VARP', 'VLOOKUP', 'WEEKDAY', 'WORKDAY', 'XIRR', 'XLOOKUP', 'XMATCH', 'XNPV',
    'YEAR', 'YEARFRAC',
}


def _col_name(col_index):
    name = ''
    value = col_index
    while value > 0:
        value, rem = divmod(value - 1, 26)
        name = chr(65 + rem) + name
    return name


def preview_region(path_str, *, sheet=None, cell_range=None, max_rows=10, data=None):
    """Return an ET-style 2D rectangular preview for header/layout inspection."""
    suffix = Path(path_str).suffix.lower()
    if suffix not in ('.xlsx', '.xlsm'):
        raise ValueError('preview supports native .xlsx and .xlsm workbooks')
    _check_preview_rows(max_rows)
    content = extract_workbook_content(snapshot(path_str) if data is None else data, path_str)
    return project_preview(content, sheet=sheet, cell_range=cell_range, max_rows=max_rows)


def _check_preview_rows(max_rows):
    if type(max_rows) is not int or not 1 <= max_rows <= MAX_PREVIEW_ROWS:
        raise ValueError(f'max-rows must be 1..{MAX_PREVIEW_ROWS}')


def project_preview(content, *, sheet=None, cell_range=None, max_rows=10):
    """Project the same layout from a current parse or a validated read snapshot."""
    _check_preview_rows(max_rows)
    sheets = content.get('sheets', [])
    if not sheets:
        raise ValueError('Workbook has no worksheets')
    target_sheet = sheets[0] if sheet is None else next((s for s in sheets if s['name'] == sheet), None)
    if target_sheet is None:
        raise WorksheetSelectionError(sheet, (item['name'] for item in sheets))

    cells = target_sheet['cells']
    if cell_range is not None:
        r1, c1, r2, c2 = parse_range_bounds(cell_range)
    elif cells:
        coords = [address(ref) for ref in cells]
        r1 = min(r for r, _ in coords)
        c1 = min(c for _, c in coords)
        r2 = max(r for r, _ in coords)
        c2 = max(c for _, c in coords)
    else:
        r1, c1, r2, c2 = 1, 1, 1, 1

    truncated_rows = False
    if r2 - r1 + 1 > max_rows:
        r2 = r1 + max_rows - 1
        truncated_rows = True
    truncated_cols = False
    if c2 - c1 + 1 > MAX_PREVIEW_COLS:
        c2 = c1 + MAX_PREVIEW_COLS - 1
        truncated_cols = True

    columns = [_col_name(col) for col in range(c1, c2 + 1)]
    rows_out = []
    formula_cells = []
    blank_count = 0
    for row_idx in range(r1, r2 + 1):
        row_map = {}
        for col_idx in range(c1, c2 + 1):
            col_let = _col_name(col_idx)
            ref = f'{col_let}{row_idx}'
            cell = cells.get(ref)
            if cell is None:
                blank_count += 1
                continue
            row_map[col_let] = cell['value']
            if 'formula' in cell:
                formula_cells.append({
                    'cell': ref,
                    'formula': cell['formula']['text'],
                    'cached_value': cell['value'],
                    'cache_status': cell.get('cache_status', 'unverified'),
                })
        rows_out.append({'row': row_idx, 'cells': row_map})

    def overlaps(rng):
        parts = rng.split(':')
        mr1, mc1 = address(parts[0])
        mr2, mc2 = address(parts[-1])
        return not (mr2 < r1 or mr1 > r2 or mc2 < c1 or mc1 > c2)

    merges = [m for m in target_sheet.get('merges', []) if overlaps(m)]
    tables = [t for t in target_sheet.get('tables', []) if not t.get('ref') or overlaps(t['ref'])]
    actual_range = f'{_col_name(c1)}{r1}:{_col_name(c2)}{r2}'
    return {
        'schema_version': 'tl_xlsx_table_preview_v1',
        'status': content['status'],
        'sheet': target_sheet['name'],
        'hidden_state': target_sheet.get('hidden_state', 'visible'),
        'window': actual_range,
        'columns': columns,
        'rows': rows_out,
        'empty_positions_in_window': blank_count,
        'merges': merges,
        'tables': tables,
        'formula_cells': formula_cells,
        'frozen_panes': target_sheet.get('frozen_panes'),
        'truncated_rows': truncated_rows,
        'truncated_columns': truncated_cols,
        'note': 'Physical coordinate preview only; does not infer headers, expand merges or recalculate formulas.',
    }


def _extract_sheet_refs(formula):
    refs = []
    cleaned = re.sub(r'"(?:""|[^"])*"', '""', formula)
    for match in re.finditer(r"'((?:''|[^'])+)'!", cleaned):
        refs.append(match.group(1).replace("''", "'"))
    without_quoted = re.sub(r"'(?:''|[^'])+'!", '', cleaned)
    for match in re.finditer(r'([A-Za-z_\u4e00-\u9fff][A-Za-z0-9_.·\u4e00-\u9fff]*)!', without_quoted):
        refs.append(match.group(1))
    return refs


def _extract_name_refs(formula):
    cleaned = re.sub(r'"(?:""|[^"])*"', '""', formula)
    cleaned = re.sub(r"'(?:''|[^'])+'![$A-Za-z0-9:]+", '', cleaned)
    cleaned = re.sub(r'[A-Za-z_\u4e00-\u9fff][A-Za-z0-9_.·\u4e00-\u9fff]*![$A-Za-z0-9:]+', '', cleaned)
    names = []
    for match in re.finditer(r'(?<![A-Za-z0-9_.$!])\b([A-Za-z_][A-Za-z0-9_.]{1,254})\b(?!\s*\()', cleaned):
        token = match.group(1)
        upper = token.upper()
        if upper in ('TRUE', 'FALSE') or upper in BUILTIN_FUNCTIONS:
            continue
        if re.fullmatch(r'[A-Z]{1,3}[1-9][0-9]{0,6}', upper):
            continue
        names.append(token)
    return names


def audit_formulas(path_str, *, sheet=None):
    """Security-gated static audit of formulas, error cells, sheet refs, defined names and shared groups."""
    data = snapshot(path_str)
    book = Workbook.from_bytes(data, path_str)
    for name, raw in book.parts.items():
        if name.lower().endswith(('.xml', '.rels')):
            parse_xml(raw)
    if sheet is not None and sheet not in book.sheets:
        raise WorksheetSelectionError(sheet, book.sheets)

    wb_root = xml(book.parts['xl/workbook.xml'])
    defined_names = set()
    for dn in wb_root.findall('.//' + NS + 'definedName'):
        dn_name = dn.get('name', '')
        if dn_name:
            defined_names.add(dn_name.casefold())
    valid_sheets = {s.casefold(): s for s in book.sheets}

    errors = []
    warnings = []
    formula_count = 0
    shared_groups = 0
    array_cells = 0
    missing_caches = 0
    missing_cache_cells = []
    sheets_checked = []

    error_counts = Counter()
    warning_count = 0

    def record_error(item):
        error_counts[item.get('error', item['type'])] += 1
        if len(errors) < MAX_AUDIT_ERRORS:
            errors.append(item)

    def record_warning(item):
        nonlocal warning_count
        warning_count += 1
        if len(warnings) < MAX_AUDIT_ERRORS:
            warnings.append(item)

    for sheet_name, part in book.sheets.items():
        if sheet is not None and sheet_name != sheet:
            continue
        sheets_checked.append(sheet_name)
        ws_root = xml(book.parts[part])
        shared_primaries = {}
        shared_consumers = []

        for cell in ws_root.findall(NS + 'sheetData/' + NS + 'row/' + NS + 'c'):
            ref = (cell.get('r') or '?').upper()
            kind = cell.get('t', 'n')
            v_node = cell.find(NS + 'v')
            f_node = cell.find(NS + 'f')

            if kind == 'e':
                if v_node is None or not (v_node.text or '').strip():
                    record_error({'type': 'malformed_error_cell', 'sheet': sheet_name, 'cell': ref})
                else:
                    record_error({
                        'type': 'error_value',
                        'error': v_node.text,
                        'sheet': sheet_name,
                        'cell': ref,
                        'formula': f_node.text if f_node is not None else None,
                    })

            if f_node is None:
                continue
            f_type = f_node.get('t', '')
            f_si = f_node.get('si')
            formula_text = (f_node.text or '').strip()

            if book.cells[sheet_name][ref]['cache_status'] == 'missing':
                missing_caches += 1
                if len(missing_cache_cells) < MAX_MISSING_CACHE_CELLS:
                    missing_cache_cells.append({'sheet': sheet_name, 'cell': ref})

            if f_type == 'array':
                array_cells += 1
            if f_type == 'shared':
                if formula_text and f_node.get('ref'):
                    shared_groups += 1
                    if f_si is not None:
                        shared_primaries[f_si] = ref
                else:
                    shared_consumers.append((ref, f_si))
                    continue

            if formula_text:
                formula_count += 1
                for target_sheet in _extract_sheet_refs(formula_text):
                    if target_sheet.casefold() not in valid_sheets:
                        record_error({
                            'type': 'broken_sheet_ref',
                            'sheet': sheet_name,
                            'cell': ref,
                            'formula': formula_text,
                            'missing_sheet': target_sheet,
                        })
                for name_ref in _extract_name_refs(formula_text):
                    if name_ref.casefold() not in defined_names:
                        record_warning({
                            'type': 'unknown_name_ref',
                            'sheet': sheet_name,
                            'cell': ref,
                            'formula': formula_text,
                            'unknown_name': name_ref,
                        })

        for consumer_ref, f_si in shared_consumers:
            if f_si is None or f_si not in shared_primaries:
                record_error({
                    'type': 'orphan_shared_formula',
                    'sheet': sheet_name,
                    'cell': consumer_ref,
                    'si': f_si,
                })

    error_count = sum(error_counts.values())
    return {
        'schema_version': 'tl_xlsx_formula_audit_v1',
        'status': 'ok' if not error_count else 'errors_found',
        'sheets_checked': sheets_checked,
        'total_formulas': formula_count,
        'shared_formula_groups': shared_groups,
        'array_formula_cells': array_cells,
        'missing_cache_count': missing_caches,
        'missing_cache_cells': missing_cache_cells,
        'missing_cache_cells_omitted': missing_caches - len(missing_cache_cells),
        'error_count': error_count,
        'errors_omitted': error_count - len(errors),
        'warning_count': warning_count,
        'warnings_omitted': warning_count - len(warnings),
        'errors_by_type': error_counts,
        'errors': errors,
        'warnings': warnings,
        'note': 'Static XML inspection only; does not dynamically evaluate formulas.',
    }
