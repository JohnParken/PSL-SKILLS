"""Conservative readability defaults for newly created workbooks."""
from decimal import Decimal
import math
import re
import unicodedata
from xml.etree import ElementTree as ET

from stdlib_xlsx import MAX_CELLS, NS, address, encoded_xml, xml
from xlsx_appearance import HEADER_COLOR, ROW_COLORS, StyleRegistry


def text_width(text):
    """Approximate character width without relying on installed fonts."""
    return sum(0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1 for char in text)


def _display_width(value, number_format=None):
    """Estimate rendered column width for text, numbers, dates, and formatted formulas."""
    if value is None:
        return 0
    if isinstance(value, str):
        lines = value.split('\n')
        return max((text_width(line) for line in lines), default=0)
    if not isinstance(value, (int, float, Decimal)) or isinstance(value, bool):
        return text_width(str(value))
    raw_width = len(str(value))
    if not number_format or number_format == 'General':
        return raw_width
    section = number_format.split(';', 1)[0]
    stripped = re.sub(r'"[^"]*"', '', section)
    stripped = re.sub(r'\\.', '', stripped)
    stripped = re.sub(r'\[[^\]]*\]', '', stripped)
    if '%' in stripped:
        try:
            scaled = abs(float(value)) * 100
        except (TypeError, ValueError, OverflowError):
            return raw_width
        dec_part = stripped.split('.', 1)[1] if '.' in stripped else ''
        dec_digits = sum(1 for ch in dec_part if ch in '0#?')
        int_digits = len(str(int(scaled)))
        sign = 1 if float(value) < 0 else 0
        return max(raw_width, sign + int_digits + (1 + dec_digits if dec_digits else 0) + 1)
    if any(tok in stripped.lower() for tok in ('yy', 'mm', 'dd', 'hh', 'ss')):
        return max(text_width(stripped), 10)
    try:
        num = abs(float(value))
    except (TypeError, ValueError, OverflowError):
        return raw_width
    int_part = str(int(num))
    int_len = len(int_part)
    commas = (int_len - 1) // 3 if ',' in stripped else 0
    dec_part = stripped.split('.', 1)[1] if '.' in stripped else ''
    dec_digits = sum(1 for ch in dec_part if ch in '0#?')
    extra_literals = sum(
        2 if unicodedata.east_asian_width(ch) in ('W', 'F') else 1
        for ch in stripped
        if ch not in '0#?.,_*\\%'
    )
    if ';' in number_format and '(' in number_format.split(';', 2)[1]:
        extra_literals = max(extra_literals, 2)
    elif float(value) < 0:
        extra_literals += 1
    formatted_len = int_len + commas + (1 + dec_digits if dec_digits else 0) + extra_literals
    return max(raw_width, formatted_len)


def _estimate_uncached_formula_width(number_format):
    """Estimate column width for an uncached formula cell without mutating workbook state."""
    if not number_format or number_format == 'General':
        return 0
    section = number_format.split(';', 1)[0]
    if '%' in section:
        return _display_width(Decimal('0.1234'), number_format)
    if any(tok in section.lower() for tok in ('yy', 'mm', 'dd', 'hh', 'ss')):
        return _display_width(46113, number_format)
    if ',' in section:
        return _display_width(Decimal('1234567.89'), number_format)
    return _display_width(Decimal('1234.56'), number_format)


def _col_name(col_index):
    name = ''
    value = col_index
    while value > 0:
        value, rem = divmod(value - 1, 26)
        name = chr(65 + rem) + name
    return name


def _is_percentage_format(number_format):
    if not number_format or number_format == 'General':
        return False
    section = number_format.split(';', 1)[0]
    stripped = re.sub(r'"[^"]*"', '', section)
    stripped = re.sub(r'\\.', '', stripped)
    stripped = re.sub(r'\[[^\]]*\]', '', stripped)
    return '%' in stripped


_DEFAULT_AMOUNT_FORMAT = '#,##0.00'
_AMOUNT_HEADER_RE = re.compile(r'金额(?:\(\s*(?:元|万元|亿元)\s*\))?')


def _is_amount_header(item):
    value = item['value']
    if not isinstance(value, str) or item['formula'] is not None:
        return False
    normalized = unicodedata.normalize('NFKC', value)
    return _AMOUNT_HEADER_RE.fullmatch(normalized) is not None


def _is_numeric_scalar(value):
    return isinstance(value, (Decimal, int, float)) and not isinstance(value, bool)


def _needs_indented_text(cells, ref, item, header):
    if header or not _literal_label(item):
        return False
    row_num, col = address(ref)
    if col <= 1:
        return False
    left = cells.get(f'{_col_name(col - 1)}{row_num}')
    return left is not None and (
        left['formula'] is not None or _is_numeric_scalar(left['value'])
    )


_TOTAL_LABELS = frozenset({
    '合计', '总计', '小计', '累计', 'total', 'grand total', 'subtotal', 'sub total',
})


def _header_bands(columns):
    """Index the start and end of each contiguous run of first-row labels."""
    start = end = None
    bands = {}
    for col in sorted(columns):
        if end is not None and col != end + 1:
            bands[start] = end
            start = None
        if start is None:
            start = col
        end = col
    if start is not None:
        bands[start] = end
    return bands


def _literal_label(item):
    return (isinstance(item['value'], str) and bool(item['value'].strip())
            and item['formula'] is None)


def _total_header_bands(first, second, header):
    if header:
        return _header_bands(col for col, item in first.items() if _literal_label(item))
    # The optional simple title does not change header styling. Only a single
    # contiguous literal row directly below it is accepted for total-row tails.
    if (len(first) == 1 and _literal_label(next(iter(first.values())))
            and len(second) >= 2 and all(_literal_label(item) for item in second.values())):
        start, end = min(second), max(second)
        if start == min(first) and end - start + 1 == len(second):
            return {start: end}
    return {}


def _is_total_label(item):
    if not _literal_label(item):
        return False
    label = item['value'].strip().rstrip(':：').strip().casefold()
    return label in _TOTAL_LABELS or (
        any(ord(ch) > 127 for ch in label) and ''.join(label.split()) in _TOTAL_LABELS
    )


def _style_total_tails(pending, remaining):
    """Close recognized totals within the remaining workbook cell budget."""
    for row, start, end, gap_style, explicit in pending:
        row_number = int(row.get('r'))
        existing_cols = {address(c.get('r'))[1]: c for c in row if c.get('r')}
        if end - start + 1 - len(existing_cols) > remaining:
            continue
        targets = [
            (col, f'{_col_name(col)}{row_number}') for col in range(start, end + 1)
        ]
        missing = sum(col not in existing_cols for col, _ in targets)
        if missing > remaining:
            continue
        for col, ref in targets:
            if ref in explicit:
                continue
            if col in existing_cols:
                existing_cols[col].set('s', gap_style)
            else:
                existing_cols[col] = ET.Element(NS + 'c', {'r': ref, 's': gap_style})
        if missing:
            row[:] = [existing_cols[c] for c in sorted(existing_cols)]
            remaining -= missing


def apply_default_layout(book, spec):
    """Style populated cells, interior gaps, and bounded total-row tails."""
    book.flush()
    book.documents.clear()
    styles = xml(book.parts['xl/styles.xml'])
    registry = StyleRegistry(styles)
    cell_count = sum(len(sheet_cells) for sheet_cells in book.cells.values())
    pending = []
    deferred_sheets = {}
    for sheet in spec['sheets']:
        name = sheet['name']
        cells = book.cells[name]
        explicit = {ref.upper() for ref, entry in sheet['cells'].items() if 'style' in entry}
        cell_fmts = {
            ref.upper(): entry['number_format']
            for ref, entry in sheet['cells'].items() if 'number_format' in entry
        }
        populated = [(ref, item) for ref, item in cells.items() if item['value'] is not None or item['formula'] is not None]
        first, second = {}, {}
        for ref, item in populated:
            row_index, col = address(ref)
            if row_index == 1:
                first[col] = item
            elif row_index == 2:
                second[col] = item
        header = len(first) >= 2 and all(
            isinstance(item['value'], str) and item['value'] and item['formula'] is None
            for item in first.values()
        )
        amount_cols = {col for col, item in first.items() if header and _is_amount_header(item)}
        inferred_formats = {}
        for ref, item in populated:
            ref_upper = ref.upper()
            _, col = address(ref)
            if (
                col in amount_cols
                and ref_upper not in explicit
                and ref_upper not in cell_fmts
                and (item['formula'] is not None or _is_numeric_scalar(item['value']))
            ):
                inferred_formats[ref_upper] = _DEFAULT_AMOUNT_FORMAT
        indented_text = set()
        for ref, item in populated:
            ref_upper = ref.upper()
            row_num, _ = address(ref)
            if (ref_upper not in explicit
                    and not _is_percentage_format(cell_fmts.get(ref_upper))
                    and _needs_indented_text(cells, ref, item, header and row_num == 1)):
                indented_text.add(ref_upper)
        bands = _total_header_bands(first, second, header)
        total_start_row = 2 if header else 3
        widths = {}
        pct_cols = set()
        for ref, item in populated:
            row_num, col = address(ref)
            ref_upper = ref.upper()
            fmt = cell_fmts.get(ref_upper, inferred_formats.get(ref_upper))
            if not (header and row_num == 1) and _is_percentage_format(fmt):
                pct_cols.add(col)
            if item['value'] is not None:
                cell_width = _display_width(item['value'], fmt)
                if ref_upper in indented_text:
                    cell_width += 3
                widths[col] = max(widths.get(col, 0), cell_width)
            elif item['formula'] is not None:
                widths[col] = max(widths.get(col, 0), _estimate_uncached_formula_width(fmt))
        widths = {col: min(40, max(10, width + 3 + (1 if col in pct_cols else 0))) for col, width in widths.items()}
        tree = xml(book.parts[book.sheets[name]])
        data = tree.find(NS + 'sheetData')
        if widths:
            cols = ET.Element(NS + 'cols')
            for col, width in sorted(widths.items()):
                ET.SubElement(cols, NS + 'col', {'min': str(col), 'max': str(col), 'width': str(width), 'customWidth': '1'})
            tree.insert(list(tree).index(data), cols)
        pending_before = len(pending)
        for row in data:
            height_lines = 1
            row_values = {}
            for cell in row:
                ref = cell.get('r')
                item = cells[ref]
                if item['value'] is None and item['formula'] is None:
                    continue
                row_number, col = address(ref)
                row_values[col] = item
                if ref in explicit:
                    continue
                is_header = header and row_number == 1
                ref_upper = ref.upper()
                value = item['value']
                lines = str(value).split('\n') if isinstance(value, str) and item['formula'] is None else []
                capacity = max(1, widths.get(col, 10) - 2 - (3 if ref_upper in indented_text else 0))
                wrap = bool(lines and (len(lines) > 1 or any(text_width(line) > capacity for line in lines)))
                config = {'wrap_headers': wrap, 'wrap_text': wrap, 'header_alignment': 'center'}
                if not is_header and _is_percentage_format(cell_fmts.get(ref_upper)):
                    config['body_alignment'] = 'right'
                    config['indent'] = 1
                if ref_upper in indented_text:
                    config['body_alignment'] = 'left'
                    config['indent'] = 1
                cell.set('s', str(registry.style(
                    HEADER_COLOR if is_header else ROW_COLORS[0], is_header,
                    config, inferred_formats.get(ref_upper),
                )))
                if wrap:
                    height_lines = max(height_lines, sum(max(1, math.ceil(text_width(line) / capacity)) for line in lines))
            if len(row_values) >= 2:
                row_num = int(row.get('r') or 0)
                min_col, max_col = min(row_values), max(row_values)
                is_hdr_row = header and row_num == 1
                gap_style = str(registry.style(
                    HEADER_COLOR if is_hdr_row else ROW_COLORS[0], is_hdr_row,
                    {'wrap_headers': False, 'wrap_text': False, 'header_alignment': 'center'},
                ))
                existing_cols = {address(c.get('r'))[1]: c for c in row if c.get('r')}
                added = False
                for col in range(min_col + 1, max_col):
                    gap_ref = f'{_col_name(col)}{row_num}'
                    if gap_ref in explicit:
                        continue
                    if col in existing_cols:
                        existing_item = cells.get(gap_ref)
                        if existing_item is None or (existing_item['value'] is None and existing_item['formula'] is None):
                            existing_cols[col].set('s', gap_style)
                    else:
                        existing_cols[col] = ET.Element(NS + 'c', {'r': gap_ref, 's': gap_style})
                        cell_count += 1
                        added = True
                if added:
                    row[:] = [existing_cols[c] for c in sorted(existing_cols)]
                head_end = bands.get(min_col, 0)
                label = row_values[min_col]
                if row_num >= total_start_row and max_col < head_end and _is_total_label(label):
                    pending.append((row, max_col + 1, head_end, gap_style, explicit))
            if height_lines > 1:
                row.set('ht', str(min(120, height_lines * 15 + 6)))
                row.set('customHeight', '1')
        if len(pending) != pending_before:
            deferred_sheets[book.sheets[name]] = tree
        else:
            book.parts[book.sheets[name]] = encoded_xml(tree)
    _style_total_tails(pending, max(0, MAX_CELLS - cell_count))
    for part, tree in deferred_sheets.items():
        book.parts[part] = encoded_xml(tree)
    book.parts['xl/styles.xml'] = encoded_xml(styles)
    book._index()
