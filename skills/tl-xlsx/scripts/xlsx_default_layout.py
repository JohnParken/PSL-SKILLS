"""Conservative readability defaults for newly created workbooks."""
from dataclasses import dataclass
from decimal import Decimal
import math
import re
import unicodedata
from xml.etree import ElementTree as ET

from stdlib_xlsx import MAX_CELLS, NS, address, encoded_xml, xml
from xlsx_appearance import HEADER_COLOR, ROW_COLORS, StyleRegistry
from xlsx_default_header import grouped_header
from xlsx_headers import header_bounds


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
_NOTE_RE = re.compile(r'^(?:注|说明|备注|填报说明|填报要求)\s*[：:]')
_TITLE_RE = re.compile(
    r'(?:(?:报|汇总|统计|分析|明细|登记|一览|对照|进度|情况)表|清单|台账|名册|名单|报告|概览|汇总|目录|日程|计划)$'
    r'|\b(?:table|report|summary|register|schedule|statement|roster|list|overview|matrix|title)$', re.IGNORECASE,
)
_ARITHMETIC_LITERAL_RE = re.compile(
    r'[+-]?\d+(?:\.\d+)?\s*[×x*÷/+\-]\s*[+-]?\d+(?:\.\d+)?\s*=\s*[+-]?\d+(?:\.\d+)?'
    r'|[一二三四五六七八九]{2}得?[零一二三四五六七八九十百]{1,3}', re.IGNORECASE,
)
_LONG_TEXT_HEIGHT_LIMIT = 240
_MAX_AUTO_MERGES = 10000


def _header_bands(columns):
    """Index the start and end of each contiguous run of labels."""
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


def _header_label(item):
    """Treat displayed calculations as data even though they are text cells."""
    return _literal_label(item) and not _ARITHMETIC_LITERAL_RE.fullmatch(
        unicodedata.normalize('NFKC', item['value']).strip())


@dataclass
class _SheetLayout:
    first_header: int
    last_header: int
    bands: dict
    merges: list
    title: tuple | None
    notes: set
    merge_area: int

    def is_header(self, row):
        return self.first_header <= row <= self.last_header


def _is_note(item):
    return _literal_label(item) and bool(_NOTE_RE.match(item['value'].lstrip()))


def _plan_sheet_layout(rows, protected, merge_budget, sheet_name):
    """Recognize a top header and optional title and trailing full-width notes."""
    first, second = rows.get(1, {}), rows.get(2, {})
    title = None
    first_header = 1
    if len(first) == 1:
        col, item = next(iter(first.items()))
        if (_header_label(item) and not (_is_note(item) or _is_total_label(item))
                and len(item['value']) <= 64 and '\n' not in item['value']
                and (item['value'].strip() == sheet_name or _TITLE_RE.search(item['value'].strip()))
                and len(second) >= 2 and min(second) == col
                and all(_header_label(entry) for entry in second.values())):
            title = (1, col)
            first_header = 2
    levels = {
        row_num: {col: item['value'] if _header_label(item) else None
                  for col, item in rows[row_num].items()}
        for row_num in range(first_header, first_header + 4) if row_num in rows
    }
    grouped = grouped_header(levels, first_header, protected)
    merges, merge_area = [], 0
    last, bands = first_header, {}
    if grouped:
        grouped_last, left, right, candidates = grouped
        area = sum((bottom - top + 1) * (end - start + 1)
                   for top, start, bottom, end in candidates)
        if len(candidates) <= _MAX_AUTO_MERGES and area <= merge_budget:
            merges, merge_area = list(candidates), area
            last, bands = grouped_last, {left: right}
    if not merges:
        header = rows.get(first_header, {})
        if (len(header) < 2 or not all(_header_label(item) for item in header.values())
                or (title and max(header) - min(header) + 1 != len(header))):
            return _SheetLayout(0, 0, {}, [], None, set(), 0)
        bands = _header_bands(header)

    notes = set()
    # A single continuous table band gives unambiguous bounds for titles and notes.
    if len(bands) != 1:
        return _SheetLayout(first_header, last, bands, merges, None, notes, merge_area)
    left, right = next(iter(bands.items()))
    span = right - left + 1
    special_rows = []
    if title:
        special_rows.append(title[0])
    trailing_notes = []
    for row_num in sorted(rows, reverse=True):
        row = rows[row_num]
        if row_num <= last or set(row) != {left} or not _is_note(row[left]):
            break
        trailing_notes.append(row_num)
    if trailing_notes and row_num > last and any(left <= col <= right for col in rows[row_num]):
        special_rows.extend(reversed(trailing_notes))
    formatted_title = None
    for row_num in special_rows:
        if (span < 2 or len(merges) >= _MAX_AUTO_MERGES or merge_area + span > merge_budget
                or any((row_num, col) in protected for col in range(left, right + 1))):
            continue
        merges.append((row_num, left, row_num, right))
        merge_area += span
        if title and row_num == title[0]:
            formatted_title = title
        else:
            notes.add((row_num, left))
    return _SheetLayout(first_header, last, bands, merges, formatted_title, notes, merge_area)


def _explicit_sheet_layout(rows, settings):
    """Apply declared row roles without inferring merges or extra headings."""
    first = last = 0
    columns = set()
    header = settings['header_rows']
    if header is not None:
        first, last = header_bounds(header, 1, max(rows, default=0))
        if last - first + 1 > len(rows) or any(number not in rows for number in range(first, last + 1)):
            raise ValueError('Every declared header row must contain a value or formula')
        columns = {column for number in range(first, last + 1) for column in rows[number]}
    title = None
    if 'title_row' in settings:
        title_row = settings['title_row']
        if type(title_row) is not int or title_row < 1 or (first and title_row >= first):
            raise ValueError('title_row must be a positive row number before the declared headers')
        title_cells = rows.get(title_row, {})
        if len(title_cells) != 1 or not _literal_label(next(iter(title_cells.values()))):
            raise ValueError('title_row must contain exactly one nonblank literal text cell')
        title = (title_row, next(iter(title_cells)))
    return _SheetLayout(first, last, _header_bands(columns), [], title, set(), 0)


def _add_sheet_merges(tree, ranges):
    if not ranges:
        return
    merges = ET.Element(NS + 'mergeCells', {'count': str(len(ranges))})
    for top, left, bottom, right in sorted(ranges):
        ET.SubElement(merges, NS + 'mergeCell', {
            'ref': f'{_col_name(left)}{top}:{_col_name(right)}{bottom}',
        })
    tree.insert(list(tree).index(tree.find(NS + 'sheetData')) + 1, merges)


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


def validate_column_widths(config, sheets):
    """Check optional per-sheet widths without changing other layout defaults."""
    if config is None:
        return {}
    if not isinstance(config, dict) or not config or set(config) - set(sheets):
        raise ValueError('column_widths must map existing worksheet names to column widths')
    result = {}
    for sheet, widths in config.items():
        if not isinstance(widths, dict) or not widths:
            raise ValueError('column_widths requires a nonempty column-letter mapping for ' + sheet)
        converted = {}
        for letter, width in widths.items():
            if not isinstance(letter, str) or not re.fullmatch(r'[A-Z]{1,3}', letter):
                raise ValueError('column_widths keys must be uppercase Excel column letters')
            if (isinstance(width, bool) or not isinstance(width, (int, float, Decimal))
                    or not Decimal(str(width)).is_finite() or not 3 <= width <= 80):
                raise ValueError('column_widths values must be numbers from 3 to 80')
            converted[address(letter + '1')[1]] = float(width)
        result[sheet] = converted
    return result


def _default_settings(appearance, sheets):
    if set(appearance) != {'preset', 'sheets'} or not isinstance(appearance.get('sheets'), dict):
        raise ValueError('Default appearance requires preset: default and a sheets settings mapping')
    settings = appearance['sheets']
    if settings.keys() - sheets.keys():
        raise ValueError('Appearance names an unknown sheet')
    for options in settings.values():
        if not isinstance(options, dict) or options.keys() - {'header_rows', 'title_row', 'column_widths'}:
            raise ValueError('Unknown default sheet appearance settings')
        if 'title_row' in options and 'header_rows' not in options:
            raise ValueError('title_row requires explicit header_rows, which may be null')
    return settings


def apply_default_layout(book, spec, column_widths=None, *, appearance=None):
    """Lay out new sheets with explicit row roles or inferred report structure."""
    sheet_settings = _default_settings(appearance, book.sheets) if appearance is not None else {}
    if appearance is not None:
        column_widths = {
            name: options['column_widths'] for name, options in sheet_settings.items() if 'column_widths' in options
        } or None
    overrides = validate_column_widths(column_widths, book.sheets)
    book.flush()
    book.documents.clear()
    styles = xml(book.parts['xl/styles.xml'])
    registry = StyleRegistry(styles, formal=True)
    cell_count = sum(len(sheet_cells) for sheet_cells in book.cells.values())
    remaining_merge_area = MAX_CELLS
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
        rows = {}
        for ref, item in populated:
            row_index, col = address(ref)
            rows.setdefault(row_index, {})[col] = item
        sheet_overrides = overrides.get(name, {})
        if sheet_overrides:
            populated_cols = {col for row in rows.values() for col in row}
            if (not populated_cols or min(sheet_overrides) < min(populated_cols)
                    or max(sheet_overrides) > max(populated_cols)):
                raise ValueError('column_widths must stay within populated worksheet columns: ' + name)
        settings = sheet_settings.get(name, {})
        if 'header_rows' in settings:
            layout = _explicit_sheet_layout(rows, settings)
        else:
            layout = _plan_sheet_layout(rows, {address(ref) for ref in explicit | cell_fmts.keys()},
                                        remaining_merge_area, name)
        remaining_merge_area -= layout.merge_area
        spans = {(top, left): right for top, left, _, right in layout.merges if left < right}
        covered = {(row_num, col) for top, left, bottom, right in layout.merges
                   for row_num in range(top, bottom + 1) for col in range(left, right + 1)
                   if (row_num, col) != (top, left)}
        amount_cols = {
            col for row_num in range(max(1, layout.first_header), layout.last_header + 1)
            for col, item in rows[row_num].items()
            if (row_num, col) not in spans and _is_amount_header(item)
        }
        inferred_formats = {}
        for ref, item in populated:
            ref_upper = ref.upper()
            row_num, col = address(ref)
            if (
                col in amount_cols
                and row_num > layout.last_header
                and ref_upper not in explicit
                and ref_upper not in cell_fmts
                and (item['formula'] is not None or _is_numeric_scalar(item['value']))
            ):
                inferred_formats[ref_upper] = _DEFAULT_AMOUNT_FORMAT
        indented_text = set()
        for ref, item in populated:
            ref_upper = ref.upper()
            position = address(ref)
            if (ref_upper not in explicit
                    and position != layout.title and position not in layout.notes
                    and not _is_percentage_format(cell_fmts.get(ref_upper))
                    and _needs_indented_text(cells, ref, item, layout.is_header(position[0]))):
                indented_text.add(ref_upper)
        widths = {}
        pct_cols = set()
        for ref, item in populated:
            row_num, col = address(ref)
            if (row_num, col) in spans:
                continue
            ref_upper = ref.upper()
            fmt = cell_fmts.get(ref_upper, inferred_formats.get(ref_upper))
            if not layout.is_header(row_num) and _is_percentage_format(fmt):
                pct_cols.add(col)
            if item['value'] is not None:
                cell_width = _display_width(item['value'], fmt)
                if ref_upper in indented_text:
                    cell_width += 3
                widths[col] = max(widths.get(col, 0), cell_width)
            elif item['formula'] is not None:
                widths[col] = max(widths.get(col, 0), _estimate_uncached_formula_width(fmt))
        widths = {col: min(40, max(10, width + 3 + (1 if col in pct_cols else 0))) for col, width in widths.items()}
        widths.update(sheet_overrides)
        tree = xml(book.parts[book.sheets[name]])
        data = tree.find(NS + 'sheetData')
        _add_sheet_merges(tree, layout.merges)
        if widths:
            cols = ET.Element(NS + 'cols')
            for col, width in sorted(widths.items()):
                ET.SubElement(cols, NS + 'col', {'min': str(col), 'max': str(col), 'width': str(width), 'customWidth': '1'})
            tree.insert(list(tree).index(data), cols)
        pending_before = len(pending)
        for row in data:
            height = 0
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
                is_header = layout.is_header(row_number)
                is_title = (row_number, col) == layout.title
                is_note = (row_number, col) in layout.notes
                ref_upper = ref.upper()
                value = item['value']
                lines = [text_width(line) for line in value.split('\n')] if isinstance(value, str) and item['formula'] is None else []
                span_end = spans.get((row_number, col))
                width = (sum(widths.get(index, 10) for index in range(col, span_end + 1))
                         if span_end else widths.get(col, 10))
                if is_title:
                    width = width * 11 // 14
                capacity = max(1, width - 2 - (3 if ref_upper in indented_text else 0))
                wrap = is_note or len(lines) > 1 or any(line > capacity for line in lines)
                line_count = sum(max(1, math.ceil(line / capacity)) for line in lines) if wrap else 1
                long_text = not (is_header or is_title) and line_count >= 3
                config = {'wrap_headers': wrap, 'wrap_text': wrap, 'header_alignment': 'center'}
                if not is_header and _is_percentage_format(cell_fmts.get(ref_upper)):
                    config['body_alignment'] = 'right'
                    config['indent'] = 1
                if ref_upper in indented_text:
                    config['body_alignment'] = 'left'
                    config['indent'] = 1
                if long_text or is_note:
                    config.update(body_alignment='left', vertical='top')
                if is_note:
                    config['borders'] = False
                if is_title:
                    config.update(font_size=14, borders=False)
                cell.set('s', str(registry.style(
                    HEADER_COLOR if is_header else ROW_COLORS[0], is_header or is_title,
                    config, inferred_formats.get(ref_upper),
                )))
                if is_title:
                    height = max(height, min(120, line_count * 18 + 8))
                elif wrap:
                    limit = _LONG_TEXT_HEIGHT_LIMIT if long_text or is_note else 120
                    height = max(height, min(limit, line_count * 15 + 6))
            if len(row_values) >= 2:
                row_num = int(row.get('r') or 0)
                min_col, max_col = min(row_values), max(row_values)
                is_hdr_row = layout.is_header(row_num)
                gap_style = str(registry.style(
                    HEADER_COLOR if is_hdr_row else ROW_COLORS[0], is_hdr_row,
                    {'wrap_headers': False, 'wrap_text': False, 'header_alignment': 'center'},
                ))
                existing_cols = {address(c.get('r'))[1]: c for c in row if c.get('r')}
                added = False
                for col in range(min_col + 1, max_col):
                    if (row_num, col) in covered:
                        continue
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
                head_end = layout.bands.get(min_col, 0)
                label = row_values[min_col]
                if row_num > layout.last_header and max_col < head_end and _is_total_label(label):
                    pending.append((row, max_col + 1, head_end, gap_style, explicit))
            if height:
                row.set('ht', str(height))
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
