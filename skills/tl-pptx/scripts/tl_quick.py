"""Compose bounded cover and native-table slides for the quick authoring CLI."""
from __future__ import annotations

from math import ceil
from xml.etree import ElementTree as ET
import json

from text_measure import measure_text, wrap_text
from tl_build import decode_manifest
from tl_guard import ContractError

SCHEMA = 'tl-pptx.quick.v1'
MAX_SPEC_BYTES = 256 * 1024
MAX_SLIDES = 12
WIDTH, HEIGHT = 1280, 720
MARGIN = 64
CONTENT_WIDTH = WIDTH - 2 * MARGIN
FONT = 'Microsoft YaHei'
INK, MUTED, ACCENT = '#162D47', '#445E78', '#245D93'
CELL_PT, HEADER_PT = 16, 17
CELL_PAD_X, CELL_PAD_Y = 12, 10
CARD_PT_PX = 20
CARD_PAD, CARD_GAP = 18, 20


class LayoutOverflow(ContractError):
    """Report which field requires adjustment before publication."""

    def __init__(self, slide, field, row=None):
        super().__init__('Slide content exceeds the available space. Shorten it or split the slide.')
        self.warning = {'code': 'quick_layout_overflow', 'slide': slide, 'field': field}
        if row is not None:
            self.warning['row'] = row


def _text(value, location, limit, *, allow_empty=False):
    if (not isinstance(value, str) or len(value) > limit
            or (not allow_empty and not value.strip())
            or any(ord(ch) < 32 and ch != '\n' or 0xD800 <= ord(ch) <= 0xDFFF
                   or ord(ch) in (0xFFFE, 0xFFFF) for ch in value)):
        raise ContractError(f'{location} requires valid text of at most {limit} characters')
    return value


def _text_list(values, location, minimum, maximum, limit, *, allow_empty=False):
    if not isinstance(values, list) or not minimum <= len(values) <= maximum:
        raise ContractError(f'{location} requires {minimum} to {maximum} items')
    return [_text(value, f'{location}[{index}]', limit, allow_empty=allow_empty)
            for index, value in enumerate(values, 1)]


def read_spec(stream):
    """Read one bounded UTF-8 JSON quick request."""
    payload = stream.read(MAX_SPEC_BYTES + 1)
    if len(payload) > MAX_SPEC_BYTES:
        raise ContractError('Quick request exceeds 256 KiB')
    try:
        source = payload.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ContractError('Quick request must be UTF-8 JSON') from exc
    spec = decode_manifest(source, 'Quick request')
    if set(spec) != {'schema', 'slides'} or spec['schema'] != SCHEMA:
        raise ContractError(f'Quick request requires schema {SCHEMA} and slides')
    slides = spec['slides']
    if not isinstance(slides, list) or not 1 <= len(slides) <= MAX_SLIDES:
        raise ContractError(f'Quick request requires 1 to {MAX_SLIDES} slides')
    return slides


def _wrap(value, width, size, *, bold=False):
    lines, oversized = [], False
    weight = 'bold' if bold else 'normal'
    for explicit in value.split('\n'):
        if measure_text(explicit, size=size, family=FONT, weight=weight) <= width:
            lines.append(explicit)
            continue
        wrapped, _, outliers = wrap_text(explicit, size=size, max_width=width, family=FONT, weight=weight)
        lines.extend(wrapped)
        oversized = oversized or bool(outliers)
    return lines, oversized


def _rect(root, x, y, width, height, fill):
    ET.SubElement(root, 'rect', {'x': str(x), 'y': str(y), 'width': str(width),
                                 'height': str(height), 'fill': fill})


def _draw_lines(root, lines, x, baseline, size, *, color=INK, bold=False):
    for index, line in enumerate(lines):
        node = ET.SubElement(root, 'text', {
            'x': str(x), 'y': str(baseline + index * ceil(size * 1.3)),
            'font-family': FONT, 'font-size': str(size), 'fill': color,
            'font-weight': 'bold' if bold else 'normal',
        })
        node.text = line


def _heading(root, value, slide, field, *, width, size, x, baseline, limit, color=INK, bold=True):
    lines, oversized = _wrap(value, width, size, bold=bold)
    if oversized or len(lines) > limit:
        raise LayoutOverflow(slide, field)
    _draw_lines(root, lines, x, baseline, size, color=color, bold=bold)
    return len(lines) * ceil(size * 1.3)


def _cover(root, slide, index, title):
    _rect(root, 0, 0, WIDTH, HEIGHT, INK)
    _rect(root, 84, 206, 72, 5, '#6EA9DF')
    height = _heading(root, title, index, 'title', width=1110, size=56, x=84, baseline=288, limit=3, color='#FFFFFF')
    if 'subtitle' in slide:
        subtitle = _text(slide['subtitle'], f'Slide {index} subtitle', 240)
        _heading(root, subtitle, index, 'subtitle', width=1110, size=26, x=84, baseline=296 + height,
                 limit=3, color='#CEE2F5', bold=False)


def _column_widths(grid, total_width):
    average = total_width / len(grid[0])
    minimum = average * 0.55
    weights = []
    for column in zip(*grid):
        demand = max(measure_text(line, size=HEADER_PT * 4 / 3, family=FONT)
                     for value in column for line in value.split('\n'))
        weights.append(min(2 * average, max(minimum, demand + 2 * CELL_PAD_X)))
    spare = total_width - minimum * len(weights)
    weight_total = sum(weights)
    return [minimum + spare * weight / weight_total for weight in weights]


def _table_metrics(grid, width):
    columns = _column_widths(grid, width)
    heights = []
    for index, row in enumerate(grid):
        size = (HEADER_PT if index == 0 else CELL_PT) * 4 / 3
        line_counts = []
        for value, column in zip(row, columns):
            lines, oversized = _wrap(value, column - 2 * CELL_PAD_X - 4, size, bold=index == 0)
            if oversized:
                return columns, heights, index
            line_counts.append(len(lines))
        heights.append(ceil(max(line_counts) * size * 1.38) + 2 * CELL_PAD_Y + 4)
    return columns, heights, None


def _card_lines(bullets, width):
    entries = [_wrap(value, width - 2 * CARD_PAD - 20, CARD_PT_PX) for value in bullets]
    if any(oversized for _, oversized in entries):
        return None, 0
    lines = [item[0] for item in entries]
    height = 2 * CARD_PAD + sum(len(item) * 26 for item in lines) + 6 * (len(lines) - 1)
    return lines, height


def _draw_card(root, entries, x, y, width, height):
    _rect(root, x, y, width, height, '#EAF2FA')
    baseline = y + CARD_PAD + CARD_PT_PX
    for lines in entries:
        _rect(root, x + CARD_PAD, baseline - 12, 5, 5, ACCENT)
        _draw_lines(root, lines, x + CARD_PAD + 16, baseline, CARD_PT_PX, color=MUTED)
        baseline += 26 * len(lines) + 6


def _draw_table(root, grid, top, width, widths, heights):
    table = {
        'schema': 'ppt-master.semantic-table.v2', 'x': MARGIN, 'y': top, 'width': width,
        'height': sum(heights), 'column_widths': widths, 'row_heights': heights, 'header_rows': 1,
        'rows': [[{'paragraphs': value.split('\n')} if '\n' in value else value for value in row] for row in grid],
        'style': {
            'font_family': FONT, 'font_size': CELL_PT, 'header_font_size': HEADER_PT,
            'header_fill': ACCENT, 'header_text': '#FFFFFF', 'body_text': INK, 'body_fill': '#FFFFFF',
            'band_row': True, 'band_fill': '#F2F7FC', 'border_color': '#CCDCEB', 'border_width': 1,
            'padding': {'left': CELL_PAD_X, 'right': CELL_PAD_X, 'top': CELL_PAD_Y, 'bottom': CELL_PAD_Y},
            'valign': 'top',
        },
    }
    marker = ET.SubElement(root, 'g', {'data-pptx-replace-with': 'table', 'data-pptx-native-authority': 'json'})
    ET.SubElement(marker, 'metadata', {'type': 'application/json'}).text = json.dumps(table, ensure_ascii=False)


def _table(root, slide, index, title):
    columns = _text_list(slide.get('columns'), f'Slide {index} columns', 1, 5, 100)
    rows = slide.get('rows')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 12:
        raise ContractError(f'Slide {index} table requires 1 to 12 rows')
    grid = [columns, *[_text_list(row, f'Slide {index} row {number}', len(columns), len(columns), 420,
                                  allow_empty=True) for number, row in enumerate(rows, 1)]]
    bullets = _text_list(slide.get('bullets', []), f'Slide {index} bullets', 0, 3, 180)
    top = 90 + _heading(root, title, index, 'title', width=CONTENT_WIDTH, size=34,
                        x=MARGIN, baseline=72, limit=2) - 26
    room = HEIGHT - top - 48
    if bullets:
        demand = max(measure_text(value, size=CARD_PT_PX, family=FONT) for value in bullets)
        card_width = min(270, max(184, ceil(demand) + 2 * CARD_PAD + 20))
        width = CONTENT_WIDTH - CARD_GAP - card_width
        widths, heights, overflow_row = _table_metrics(grid, width)
        entries, card_height = _card_lines(bullets, card_width)
        if overflow_row is None and entries is not None and max(sum(heights), card_height) <= room:
            _draw_table(root, grid, top, width, widths, heights)
            _draw_card(root, entries, MARGIN + width + CARD_GAP, top, card_width, card_height)
            return
    widths, heights, overflow_row = _table_metrics(grid, CONTENT_WIDTH)
    if overflow_row is not None:
        raise LayoutOverflow(index, 'table', overflow_row)
    table_height = sum(heights)
    if table_height > room:
        raise LayoutOverflow(index, 'table', next(row for row in range(len(heights)) if sum(heights[:row + 1]) > room))
    _draw_table(root, grid, top, CONTENT_WIDTH, widths, heights)
    if bullets:
        entries, card_height = _card_lines(bullets, CONTENT_WIDTH)
        if entries is None or table_height + CARD_GAP + card_height > room:
            raise LayoutOverflow(index, 'bullets')
        _draw_card(root, entries, MARGIN, top + table_height + CARD_GAP, CONTENT_WIDTH, card_height)


def compose(slides):
    """Validate the two layout shapes and return in-memory, self-contained SVG pages."""
    fields = {'cover': {'layout', 'title', 'subtitle'}, 'table': {'layout', 'title', 'columns', 'rows', 'bullets'}}
    pages = []
    for index, slide in enumerate(slides, 1):
        layout = slide.get('layout') if isinstance(slide, dict) else None
        if not isinstance(layout, str) or layout not in fields or set(slide) - fields[layout]:
            raise ContractError(f'Slide {index} requires a supported cover or table layout and fields')
        title = _text(slide.get('title'), f'Slide {index} title', 180)
        root = ET.Element('svg', {'xmlns': 'http://www.w3.org/2000/svg', 'viewBox': f'0 0 {WIDTH} {HEIGHT}'})
        if layout == 'cover':
            _cover(root, slide, index, title)
        else:
            _rect(root, 0, 0, WIDTH, HEIGHT, '#FFFFFF')
            _table(root, slide, index, title)
        pages.append(ET.tostring(root, encoding='utf-8'))
    return pages
