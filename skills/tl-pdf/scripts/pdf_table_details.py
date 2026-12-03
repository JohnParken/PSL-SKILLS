"""Conservative, bounded table evidence for the detailed read view."""
from __future__ import annotations

from bisect import bisect_right
import re

from pdf_paging import ProjectedRows, encode

MAX_EVIDENCE_BYTES = 1000
_UNIT = re.compile(r"(?:单位\s*[:：]\s*([^、；。\s]{1,20})\s*$)|((?:人民币|港币|港元|美元|欧元)\s*(?:亿元|万元|千元|百万元|元))\s*$")
_NUMBER = re.compile(r"[+−\-(（]?(?:[¥￥$])?[0-9０-９]+(?:[,.，．][0-9０-９]+)*[%％]?[)）]?")
_NOTE = re.compile(r"^(?:注|附注)(?:\s*[0-9一二三四五六七八九十]+)?\s*[:：.]|^notes?\s*[:：]", re.IGNORECASE)
_FINAL_TOTAL = re.compile(r"^(?:合计|总计|總計|grand total|total)$", re.IGNORECASE)


def add_table_details(tables, lines, page_box, line_text, aligned_cells, issues):
    """Attach visible geometry and distinctly aligned labels while keeping source prose."""
    line_tops = [line['top'] for line in lines]
    explicit_units = visible_units(lines, line_text)
    for bbox, rows in tables:
        details = {'bbox': relative_box(bbox, page_box)}
        count = header_count(rows)
        if count:
            details['header_rows'] = count
        if rows.column_spans:
            before = bisect_right(line_tops, bbox[1])
            headers = outside_headers(lines[max(0, before - 3):before], bbox, rows.column_spans, aligned_cells)
            if headers:
                details['column_headers'] = headers
        unit = unit_at(explicit_units, bbox[1], page_box)
        if unit:
            details['unit'] = unit
        after = bisect_right(line_tops, bbox[3])
        if after < len(lines):
            line = lines[after]
            text = line_text(line['words'])
            if line['top'] - bbox[3] <= max(22, 2 * line['height']) and _NOTE.search(text):
                if len(text) <= 200:
                    details['footnotes'] = [text]
                else:
                    issues.add('table_detail_limit')
        if len(encode(details)) > MAX_EVIDENCE_BYTES:
            issues.add('table_detail_limit')
            details = {'bbox': details['bbox']}
        rows.details = details


def relative_box(bbox, page):
    """Convert a page-coordinate box to clamped normalized coordinates."""
    width = page[2] - page[0]
    height = page[3] - page[1]
    return [round(min(1.0, max(0.0, value)), 6) for value in (
        (bbox[0] - page[0]) / width, (bbox[1] - page[1]) / height,
        (bbox[2] - page[0]) / width, (bbox[3] - page[1]) / height)]


def visible_units(lines, line_text):
    """Collect short visible unit labels and their page-relative top positions."""
    result = []
    for line in lines:
        text = line_text(line['words'])
        match = _UNIT.search(text)
        if match and len(text) <= 65:
            result.append((line['top'], ''.join((match[1] or match[2]).split())))
    return result


def unit_at(units, table_top, page_box):
    """Select a nearby or unambiguous page-header unit for this table."""
    preceding = [(top, unit) for top, unit in units if top < table_top]
    if not preceding:
        return None
    top, unit = preceding[-1]
    if table_top - top <= 56:
        return unit
    page_header_bottom = page_box[1] + 0.18 * (page_box[3] - page_box[1])
    if top <= page_header_bottom and len({value for _, value in units}) == 1:
        return unit
    return None


def header_count(rows):
    """Identify a leading text header only when followed by tabular numbers."""
    for index, row in enumerate(rows[:3]):
        if sum(number_cell(value) for value in row[1:]) >= 1:
            return index if index and any(sum(bool(value) for value in head) >= 2 for head in rows[:index]) else 0
    return 0


def number_cell(value):
    """Return whether a cell fully matches the supported numeric format."""
    return isinstance(value, str) and _NUMBER.fullmatch(value.strip()) is not None


def outside_headers(lines, bbox, spans, aligned_cells):
    """Match aligned labels immediately above a ruled table to its columns."""
    if not lines or len(spans) < 2 or len(spans) > 8:
        return []
    leaf = lines[-1]
    if not 0 <= bbox[1] - leaf['bottom'] <= max(24, leaf['height'] * 2.1):
        return []
    cells = aligned_cells(leaf)
    if not cells or any(number_cell(text) or len(text) > 48 for _, _, text in cells):
        return []
    columns = []
    for left, right, _ in cells:
        center = (left + right) / 2
        matches = [index for index, (start, stop) in enumerate(spans) if start <= center <= stop]
        if len(matches) != 1:
            return []
        columns.append(matches[0])
    if columns != list(range(columns[0], columns[-1] + 1)) or columns[0] > 1 or columns[-1] != len(spans) - 1:
        return []
    leaves = [header(text, col, col) for col, (_, _, text) in zip(columns, cells)]
    if len(lines) >= 2 and 0 <= leaf['top'] - lines[-2]['bottom'] <= max(11, leaf['height']):
        groups = grouped_headers(aligned_cells(lines[-2]), spans, columns)
        if groups:
            return [groups, leaves]
    return [leaves]


def grouped_headers(cells, spans, columns):
    # The label must be centered over one unambiguous contiguous set of columns.
    # This is deliberately limited to a second level with complete coverage.
    """Group labels over contiguous column spans when alignment is unambiguous."""
    if len(cells) < 2 or len(cells) >= len(columns):
        return []
    start, finish = columns[0], columns[-1]
    groups = []
    for left, right, text in cells:
        if len(text) > 48:
            return []
        center = (left + right) / 2
        ends = [end for end in range(start, finish + 1)
                if abs(center - (spans[start][0] + spans[end][1]) / 2) <= 8]
        if len(ends) != 1:
            return []
        end = ends[0]
        groups.append(header(text, start, end))
        start = end + 1
    return groups if start == finish + 1 else []


def header(text, first, last):
    """Build a one-based column-range label for a table heading."""
    return {'text': text, 'first_column': first + 1, 'last_column': last + 1}


def link_previous_table(blocks, page, load_previous):
    """Link a table to the preceding physical page only on strong repeated evidence."""
    tables = [block for block in blocks if isinstance(block, ProjectedRows)]
    if not tables:
        return
    current = tables[0]
    details = current.details
    bbox = details.get('bbox')
    key = heading_key(current)
    if not bbox or bbox[1] > 0.30 or not key:
        return
    previous = [block for block in load_previous() if isinstance(block, ProjectedRows)]
    if not previous:
        return
    last = previous[-1]
    last_label = next((row[0] for row in reversed(last) if row and row[0]), '')
    if _FINAL_TOTAL.fullmatch(last_label.strip()):
        return
    prior_bbox = last.details.get('bbox')
    if not prior_bbox or prior_bbox[3] < 0.72 or key != heading_key(last):
        return
    if abs(bbox[0] - prior_bbox[0]) > 0.04 or abs(bbox[2] - prior_bbox[2]) > 0.04:
        return
    if details.get('unit') and last.details.get('unit') and details['unit'] != last.details['unit']:
        return
    if max(map(len, current)) != max(map(len, last)):
        return
    details['continues_from'] = {'page': page - 1, 'table': len(previous), 'evidence': 'repeated_headers'}


def heading_key(table):
    """Return the strongest available header evidence for table continuation matching."""
    if table.details.get('column_headers'):
        return table.details['column_headers']
    if table.details.get('header_rows'):
        return table[:table.details['header_rows']]
    return None
