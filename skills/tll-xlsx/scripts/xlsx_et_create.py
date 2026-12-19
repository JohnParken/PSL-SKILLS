# SPDX-License-Identifier: MIT
"""Create a values-only XLSX from verified in-memory ET values."""
from decimal import Decimal
import re

from stdlib_xlsx import Workbook, address
from xlsx_ai_notice import NOTICE_TEXT
from xlsx_compute import zero_masks
from xlsx_content_guard import options
from xlsx_et_plan import trusted_report_formulas

FORMATS = {'date': 'yyyy-mm-dd', 'fictional_date': 'yyyy-mm-dd',
           'date_time': 'yyyy-mm-dd hh:mm:ss', 'time_of_day': 'hh:mm:ss', 'duration': '[h]:mm:ss'}


NUMBER_MASK = re.compile(r'(?:0{1,32}|#,##0)(?:[.]0{1,12}#{0,12})?%?')
DATE_MASK = re.compile(r'yyyy(?:"年"|年)m{1,2}(?:"月"|月)d{1,2}(?:"日"|日)')
SAFE_FORMATS = frozenset(FORMATS.values()) | {'@', 'yyyy/mm/dd', 'm/d/yy', 'm/d/yy h:mm', 'h:mm', 'hh:mm', 'h:mm:ss', 'mm:ss'}


def _format(cell):
    """Only copy bounded numeric masks. Never interpret arbitrary custom sections."""
    info = cell.get('numeric_interpretation', {})
    if not isinstance(info, dict):
        raise ValueError('Invalid ET numeric interpretation')
    code = info.get('format_code') or cell.get('custom_format_raw')
    if not isinstance(code, str):
        code = ''
    if code == '@' and cell['type'] == 'text':
        return code
    if cell['type'] == 'number':
        if code in SAFE_FORMATS or NUMBER_MASK.fullmatch(code) or DATE_MASK.fullmatch(code):
            return code
        if info.get('status') == 'interpreted':
            return FORMATS.get(info.get('kind'))
    return None


def _entry(cell, cached):
    """Keep literal text and exact stored numbers. Never execute ET formulas."""
    if 'formula' in cell and (not cached or cell.get('cache_status') != 'unverified' or cell['value'] is None):
        raise ValueError('ET formulas need usable saved values and explicit --use-cached-values')
    if cell['type'] == 'e':
        raise ValueError('ET error values cannot be exported as ordinary business data')
    item = {'value': cell['value']}
    fmt = _format(cell)
    if fmt:
        item['number_format'] = fmt
    return item


def _rows(cells):
    return len({address(ref)[0] for ref, cell in cells.items() if cell['value'] is not None})


def _verify_sheet(name, expected, actual, formulas, masks):
    for ref, cell in expected.items():
        value = cell['value']
        if value is None:
            continue
        found = actual.get(ref, {})
        fmt = _format(cell)
        if fmt and masks.get(str(found.get('style'))) != fmt:
            raise ValueError(f'ET format mismatch at {name}!{ref}')
        if found.get('formula') != formulas.get(ref):
            raise ValueError(f'ET formula mismatch at {name}!{ref}')
        if type(found.get('value')) is not type(value) or found['value'] != value:
            raise ValueError(f'ET value mismatch at {name}!{ref}')


def _verify(source, book, notice, report_formulas=None):
    """Compare every nonblank value and coordinate before publishing any bytes."""
    report_formulas = report_formulas or {}
    if book.date1904 != source.date1904 or list(book.cells)[:len(source.cells)] != list(source.cells):
        raise ValueError('ET date system or worksheet order changed')
    masks = zero_masks(book)
    for name, expected in source.cells.items():
        actual = book.cells[name]
        _verify_sheet(name, expected, actual, report_formulas.get(name, {}), masks)
    for name, cells in book.cells.items():
        for ref, cell in cells.items():
            if (name, ref) == (notice['sheet'], notice['cell']):
                continue
            expected_formula = report_formulas.get(name, {}).get(ref)
            if cell.get('formula') != expected_formula:
                raise ValueError(f'Unexpected ET formula at {name}!{ref}')
            if (cell['value'] is not None
                    and source.cells.get(name, {}).get(ref, {}).get('value') is None):
                raise ValueError('Unexpected value outside ET source cells')


def _sheet_entries(name, cells, args, headers, formulas):
    if not isinstance(formulas, dict) or set(formulas) - set(cells):
        raise ValueError('Invalid internal ET report formula coordinates')
    entries = {}
    for ref, cell in cells.items():
        formula = formulas.get(ref)
        if formula is None:
            entries[ref] = _entry(cell, args.use_cached_values)
            continue
        if ('formula' in cell or not isinstance(formula, str)
                or not isinstance(cell.get('value'), Decimal)):
            raise ValueError('Invalid internally generated ET report formula')
        entry = _entry(cell, args.use_cached_values)
        entries[ref] = {'formula': formula}
        if 'number_format' in entry:
            entries[ref]['number_format'] = entry['number_format']
    data_rows = len({address(ref)[0] for ref, cell in cells.items()
                     if cell['value'] not in (None, NOTICE_TEXT)
                     and str(cell['value']).strip() and address(ref)[0] > headers})
    skipped = sum(cell['type'] == 'number' and 'number_format' not in entries[ref]
                  and cell.get('numeric_interpretation', {}).get('format_code')
                  not in (None, '', 'General') for ref, cell in cells.items())
    cached = sum('formula' in cell for cell in cells.values())
    return {'name': name, 'cells': entries}, data_rows, skipped, cached


def _workbook_sheets(source, args, headers, report_formulas):
    sheets = []
    data_rows = {}
    skipped = 0
    cached = 0
    for name, cells in source.cells.items():
        formulas = report_formulas.get(name, {})
        sheet, rows, unsupported_formats, formulas_cached = _sheet_entries(
            name, cells, args, headers, formulas)
        sheets.append(sheet)
        data_rows[name] = rows
        skipped += unsupported_formats
        cached += formulas_cached
    return sheets, data_rows, skipped, cached


def _calculate_report_formulas(book, source, report_formulas):
    formula_count = sum(len(items) for items in report_formulas.values())
    if not formula_count:
        return formula_count
    calculation = book.calculate()
    if (calculation['status'] != 'calculated_subset'
            or calculation['calculated_count'] != formula_count
            or calculation['issues']):
        raise ValueError('Internal ET report formula calculation failed')
    for name, formulas in report_formulas.items():
        for ref, formula in formulas.items():
            expected = source.cells[name][ref]['value']
            calculated = book.cells[name].get(ref, {})
            if (calculated.get('formula') != formula
                    or type(calculated.get('value')) is not type(expected)
                    or calculated.get('value') != expected):
                raise ValueError(f'ET report formula value mismatch at {name}!{ref}')
    return formula_count


def publish_values(source, args, filename, output, digest):
    """Verify and deliver one native workbook from the normalized source values."""
    headers = getattr(args, 'header_rows', None)
    if headers is None:
        headers = 1
    report_formulas = trusted_report_formulas(source)
    if (not isinstance(report_formulas, dict)
            or set(report_formulas) - set(source.cells)):
        raise ValueError('Invalid internal ET report formula map')
    sheets, data_rows, skipped_formats, cached = _workbook_sheets(
        source, args, headers, report_formulas)
    rows = sum(_rows(cells) for cells in source.cells.values())
    if not rows:
        raise ValueError('Empty ET source has no business values')
    book = Workbook.create({'sheets': sheets}, date1904=source.date1904)
    book.content_policy = dict(options(args), header_rows=headers)
    formula_count = _calculate_report_formulas(book, source, report_formulas)
    result = book.publish_delivery(
        output, ai_notice=args.ai_notice, ai_notice_cell=args.ai_notice_cell,
        protected_inputs=[filename],
        verify_content=lambda candidate, notice: _verify(
            source, candidate, notice, report_formulas))
    result['content_summary'].update(source_data_rows=sum(data_rows.values()), matched_rows=sum(data_rows.values()))
    result.update(task_status='no_intermediates', business_content_verified=True,
                  et_transfer={'schema': source.wps_input_schema, 'source_status': source.wps_source_status, 'sha256': digest, 'sheets': len(sheets),
                               'nonempty_rows': rows, 'data_rows': data_rows, 'header_rows': headers,
                               'unsupported_formats': skipped_formats, 'cached_formulas_unverified': cached,
                               'generated_report_formulas': formula_count,
                               'values': sum(cell['value'] is not None for cells in source.cells.values() for cell in cells.values())})
    if getattr(source, 'auto_metadata', False) and not getattr(source, 'verified_regions', None):
        result['et_transfer']['accepted_metadata_only'] = True
    if getattr(source, 'verified_regions', None):
        result['et_transfer']['verified_regions'] = source.verified_regions
    return result
