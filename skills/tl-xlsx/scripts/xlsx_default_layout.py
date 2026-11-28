"""Conservative readability defaults for newly created workbooks."""
from decimal import Decimal
import math
import re
import unicodedata
from xml.etree import ElementTree as ET

from stdlib_xlsx import NS, address, encoded_xml, xml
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


def apply_default_layout(book, spec):
    """Style populated cells only; never change explicitly supplied cell styles."""
    book.flush()
    book.documents.clear()
    styles = xml(book.parts['xl/styles.xml'])
    registry = StyleRegistry(styles)
    for sheet in spec['sheets']:
        name = sheet['name']
        cells = book.cells[name]
        explicit = {ref.upper() for ref, entry in sheet['cells'].items() if 'style' in entry}
        cell_fmts = {ref.upper(): entry.get('number_format') for ref, entry in sheet['cells'].items()}
        populated = [(ref, item) for ref, item in cells.items() if item['value'] is not None or item['formula'] is not None]
        first = [item for ref, item in populated if address(ref)[0] == 1]
        header = len(first) >= 2 and all(isinstance(item['value'], str) and item['value'] and item['formula'] is None for item in first)
        widths = {}
        for ref, item in populated:
            col = address(ref)[1]
            fmt = cell_fmts.get(ref.upper())
            if item['value'] is not None:
                widths[col] = max(widths.get(col, 0), _display_width(item['value'], fmt))
            elif item['formula'] is not None:
                widths[col] = max(widths.get(col, 0), _estimate_uncached_formula_width(fmt))
        widths = {col: min(40, max(10, width + 3)) for col, width in widths.items()}
        tree = xml(book.parts[book.sheets[name]])
        data = tree.find(NS + 'sheetData')
        if widths:
            cols = ET.Element(NS + 'cols')
            for col, width in sorted(widths.items()):
                ET.SubElement(cols, NS + 'col', {'min': str(col), 'max': str(col), 'width': str(width), 'customWidth': '1'})
            tree.insert(list(tree).index(data), cols)
        for row in data:
            height_lines = 1
            for cell in row:
                ref = cell.get('r')
                item = cells[ref]
                if ref in explicit or (item['value'] is None and item['formula'] is None):
                    continue
                row_number, col = address(ref)
                is_header = header and row_number == 1
                value = item['value']
                lines = str(value).split('\n') if isinstance(value, str) and item['formula'] is None else []
                wrap = bool(lines and (len(lines) > 1 or any(text_width(line) > widths.get(col, 10) - 2 for line in lines)))
                config = {'wrap_headers': wrap, 'wrap_text': wrap, 'header_alignment': 'center'}
                cell.set('s', str(registry.style(HEADER_COLOR if is_header else ROW_COLORS[0], is_header, config)))
                if wrap:
                    capacity = max(1, widths.get(col, 10) - 2)
                    height_lines = max(height_lines, sum(max(1, math.ceil(text_width(line) / capacity)) for line in lines))
            if height_lines > 1:
                row.set('ht', str(min(120, height_lines * 15 + 4)))
                row.set('customHeight', '1')
        book.parts[book.sheets[name]] = encoded_xml(tree)
    book.parts['xl/styles.xml'] = encoded_xml(styles)
    book._index()
