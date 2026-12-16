# SPDX-License-Identifier: MIT
"""Create a values-only XLSX from verified in-memory ET values."""
import re

from stdlib_xlsx import Workbook, address
from xlsx_ai_notice import NOTICE_TEXT
from xlsx_compute import zero_masks
from xlsx_content_guard import options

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


def _verify(source, book, notice):
    """Compare every nonblank value and coordinate before publishing any bytes."""
    if book.date1904 != source.date1904 or list(book.cells)[:len(source.cells)] != list(source.cells):
        raise ValueError('ET date system or worksheet order changed')
    masks = zero_masks(book)
    for name, expected in source.cells.items():
        actual = book.cells[name]
        for ref, cell in expected.items():
            value = cell['value']
            if value is None:
                continue
            found = actual.get(ref, {})
            fmt = _format(cell)
            if fmt and masks.get(str(found.get('style'))) != fmt:
                raise ValueError(f'ET format mismatch at {name}!{ref}')
            if found.get('formula') is not None or type(found.get('value')) is not type(value) or found['value'] != value:
                raise ValueError(f'ET value mismatch at {name}!{ref}')
    for name, cells in book.cells.items():
        for ref, cell in cells.items():
            if cell['value'] is None or (name, ref) == (notice['sheet'], notice['cell']):
                continue
            if source.cells.get(name, {}).get(ref, {}).get('value') is None:
                raise ValueError('Unexpected value outside ET source cells')


def publish_values(source, args, filename, output, digest):
    """Verify and deliver one native workbook from the normalized source values."""
    headers = getattr(args, 'header_rows', None)
    if headers is None:
        headers = 1
    data_rows = {}
    skipped_formats = 0
    sheets = []
    cached = 0
    for name, cells in source.cells.items():
        entries = {ref: _entry(cell, args.use_cached_values) for ref, cell in cells.items()}
        data_rows[name] = len({address(ref)[0] for ref, cell in cells.items()
                               if cell['value'] not in (None, NOTICE_TEXT) and str(cell['value']).strip() and address(ref)[0] > headers})
        skipped_formats += sum(cell['type'] == 'number' and 'number_format' not in entries[ref]
                               and cell.get('numeric_interpretation', {}).get('format_code') not in (None, '', 'General')
                               for ref, cell in cells.items())
        cached += sum('formula' in cell for cell in cells.values())
        sheets.append({'name': name, 'cells': entries})
    rows = sum(_rows(cells) for cells in source.cells.values())
    if not rows:
        raise ValueError('Empty ET source has no business values')
    book = Workbook.create({'sheets': sheets}, date1904=source.date1904)
    book.content_policy = dict(options(args), header_rows=headers)
    result = book.publish_delivery(output, ai_notice=args.ai_notice, ai_notice_cell=args.ai_notice_cell,
                                   protected_inputs=[filename], verify_content=lambda candidate, notice: _verify(source, candidate, notice))
    result['content_summary'].update(source_data_rows=sum(data_rows.values()), matched_rows=sum(data_rows.values()))
    result.update(task_status='no_intermediates', business_content_verified=True,
                  et_transfer={'schema': source.wps_input_schema, 'source_status': source.wps_source_status, 'sha256': digest, 'sheets': len(sheets),
                               'nonempty_rows': rows, 'data_rows': data_rows, 'header_rows': headers,
                               'unsupported_formats': skipped_formats, 'cached_formulas_unverified': cached,
                               'values': sum(cell['value'] is not None for cells in source.cells.values() for cell in cells.values())})
    return result
