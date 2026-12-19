# SPDX-License-Identifier: MIT
"""Stream independent vertical and horizontal region suggestions, never edit source rows."""
from collections import defaultdict, deque
from decimal import Decimal
from contextlib import ExitStack, closing
import json
import re

from tabular_compute_query import blank, marker_kind, require
from tabular_probe import FIELD, TOTAL, _nested_level
from tabular_stream import _layout, _letter

FIELD_HINT = re.compile('日期|姓名|品名|科目|摘要|规格|类型|标识|户名|账号|单号|销量|价格|\b(?:code|amount|name|date|id)\b', re.I)
MAX_REGIONS = 32


def _label(cell):
    value, reason, formula = cell
    return value.strip() if isinstance(value, str) and not reason and not formula else ''


def _runs(cells):
    """Split a header at unoccupied columns, keeping the width of merged anchors."""
    start = end = None
    for col in sorted(cells):
        if end is not None and col > end + 1:
            yield start, end
            start = None
        if start is None:
            start = col
        end = col
    if start is not None:
        yield start, end


def _paired_labels(labels):
    """Require distinct fields within each half and matching measure names."""
    if len(labels) < 6 or len(labels) % 2 or not all(labels):
        return False
    middle = len(labels) // 2
    first, second = labels[:middle], labels[middle:]
    return first[1:] == second[1:] and all(
        len(set(group)) == middle and re.search('科目|项目|名称|类别', group[0])
        for group in (first, second))


def _independent_data(sides, number, window):
    """Require different row labels and numeric evidence on both sides."""
    measured = set()
    independent = False
    for row, data in window.items():
        if row <= number:
            continue
        keys = [_label(data[start]) if start in data else '' for start, _ in sides]
        if all(keys) and keys[0] != keys[1]:
            independent = True
        for key, (start, end) in zip(keys, sides):
            if key and any(not gap and isinstance(value, (int, Decimal)) and not isinstance(value, bool)
                           for col, (value, gap, _) in data.items() if start < col <= end):
                measured.add(start)
    return independent and len(measured) == 2


def _bands(expanded, cells, merges, number, window):
    """Split only flat, symmetric tables with independent data."""
    for left, right in _runs(expanded):
        middle = (left + right + 1) // 2
        sides = ((left, middle - 1), (middle, right))
        labels = [_label(cells[col]) if col in cells else '' for col in range(left, right + 1)]
        if (_paired_labels(labels) and not any(low <= right and high >= left for _, low, _, high in merges)
                and _independent_data(sides, number, window)):
            yield from sides
        else:
            yield left, right


def _headers(number, cells, following, merges, window, spans_by_row):
    """Require a contiguous label row, field vocabulary and evidence below it."""
    if not any(_label(cell) for cell in cells.values()):
        return
    expanded = dict(cells)
    for _, low, _, high in merges:
        if low in cells and high <= 256:
            for col in range(low+1, high+1):
                expanded.setdefault(col, cells[low])
    for left, right in _bands(expanded, cells, merges, number, window):
        if left == right:
            continue
        labels = [_label(cell) for col, cell in cells.items() if left <= col <= right]
        if len(labels) < 2 or not all(labels):
            continue
        if marker_kind(labels[0]) or any(re.fullmatch(r'[+-]?[0-9,]+(?:[.][0-9]+)?', item) for item in labels):
            continue
        spans = [area for area in merges if left <= area[1] <= right]
        if not any(left <= col <= right for col in following) and not any(area[2] > number for area in spans):
            continue
        second = any(end > number or (low < high and any(
            _label(cell) for col, cell in following.items() if low <= col <= high)) for _, low, end, high in spans)
        last = number + int(second)
        if second and any(end == number and low < high for _, low, end, high in spans):
            groups = {row: [(low, high) for start, low, end, high in spans_by_row.get(row, ())
                            if start == end and left <= low < high <= right] for row in window}
            last = _nested_level(window, groups, number, last, left, right)
        last = max([last] + [end for _, _, end, _ in spans])
        if last > number+3 or (last > number+1 and any(
                not _label(cell) for row in range(number+1, last+1)
                for col, cell in window.get(row, {}).items() if left <= col <= right)):
            continue
        for row in range(number+1, last+1):
            spans.extend(area for area in spans_by_row.get(row, ()) if area[1] <= right and area[3] >= left)
        header_rows = [(row, window.get(row, {})) for row in range(number, last+1)]
        if not any(FIELD.search(label) or FIELD_HINT.search(label) for label in labels):
            if last < number+2 or not any(FIELD.search(_label(cell)) or FIELD_HINT.search(_label(cell))
                                          for _, row_cells in header_rows[1:] for col, cell in row_cells.items() if left <= col <= right):
                continue
        header = f'{number}:{last}' if second else number
        letters = [_letter(i) for i in range(left, right+1)]
        try:
            _, names, _, _, _ = _layout(iter(header_rows),
                                         (number, left, last+1, right), {'header_rows': header},
                                         {'_merges': spans}, letters)
        except ValueError:
            continue
        yield Region(left, right, number, last, header, list(names.values()), header_rows)


class Region:
    """Store counts and bounded evidence for one active column band."""

    def __init__(self, left, right, top, last, header, labels, header_rows):
        self.left, self.right, self.top = left, right, top
        self.header, self.labels = header, labels
        self.header_rows = [(row, {col: cell for col, cell in row_cells.items() if left <= col <= right}) for row, row_cells in header_rows]
        self.last = self.end = self.data_end = last
        self.counts = defaultdict(int)
        self.examples = []
        self.unconfirmed = []
        self.omitted = False

    def event(self, row, kind, label=''):
        """Keep short examples; counts always cover the scanned band."""
        self.counts[kind] += 1
        if len(self.examples) < 6:
            self.examples.append({'row': row, 'kind': kind})
        if kind == 'possible_section_rows' and label not in self.unconfirmed:
            if len(self.unconfirmed) < 8:
                self.unconfirmed.append(label)
            else:
                self.omitted = True

    def consume(self, number, cells):
        """Keep intermediate totals in the range; identify trailing summary and notes."""
        if number <= self.last:
            return
        selected = [cell for col, cell in cells.items() if self.left <= col <= self.right]
        if not selected:
            return
        self.end = number
        if len(selected) == len(self.labels) and all(
                _label(cells.get(col, (None, None, False))) == label for col, label in enumerate(self.labels, self.left)):
            self.event(number, 'repeated_header_rows')
            return
        first = _label(cells[self.left]) if self.left in cells else ''
        reason = marker_kind(first)
        if reason:
            self.event(number, reason, first)
        elif len(selected) == 1 and TOTAL.fullmatch(first):
            self.event(number, 'possible_notes')
        elif len(selected) == 1 and first and self.data_end < number-1 and self.counts.get('possible_notes'):
            self.event(number, 'possible_notes')
        else:
            self.data_end = number
            self.counts['other_rows'] += 1

    def report(self):
        """Report both untrimmed and suggested detail extents."""
        start = _letter(self.left) + str(self.top) + ':' + _letter(self.right)
        return dict(range=start+str(self.end), header_rows=self.header,
                    columns=[item[:40] for item in self.labels[:12]],
                    columns_truncated=len(self.labels) > 12 or any(len(item) > 40 for item in self.labels),
                    last_detail_candidate=self.data_end, counts=dict(self.counts), examples=self.examples,
                    possible_section_labels=self.unconfirmed, labels_truncated=self.omitted)


class Inventory:
    """Bound the report independently of input length and retain physical order."""

    def __init__(self):
        self.active = []
        self.completed = []
        self.count = self.gaps = self.size = 0

    def close(self, band):
        """Release a band as soon as a new header supersedes it."""
        self.active.remove(band)
        if band.data_end <= band.last:
            return
        self.count += 1
        item = band.report()
        self.size += len(json.dumps(item, ensure_ascii=False).encode('utf-8')) + 1
        if self.size <= 23500 and len(self.completed) < MAX_REGIONS:
            self.completed.append((band.top, band.left, item))

    def accept(self, number, cells, following, window, spans_by_row):
        """Handle repeated page headers separately from adjoining new tables."""
        repeated = set()
        self.gaps += sum(bool(cell[1]) for cell in cells.values())
        for new in _headers(number, cells, following, spans_by_row.get(number, ()), window, spans_by_row):
            overlap = [old for old in self.active if old.right >= new.left and old.left <= new.right]
            if any(number <= old.last for old in overlap):
                continue
            if len(overlap) == 1:
                old = overlap[0]
                if old.left == new.left and old.labels == new.labels and number == old.end+1 and new.last == number:
                    old.event(number, 'repeated_header_rows')
                    old.end = new.last
                    repeated.add(old)
                    continue
            for old in overlap:
                self.close(old)
            self.active.append(new)
        for band in self.active:
            if band not in repeated:
                band.consume(number, cells)


def _occupied(iterator):
    for number, cells in iterator:
        visible = {col: cell for col, cell in cells.items() if cell[1] or cell[2] or not blank(cell[0])}
        if visible:
            yield number, visible


def scan_regions(name, sheet, stream_source, probe, *, batch=None):
    """Scan stored rows to EOF after binding the range to the discovered snapshot."""
    info = probe(name, sheet) if batch is None else dict(sheet=sheet, sha256=batch.digest, observed_last_row=1048576,
                                                        observed_last_column=256, partial=False, source_status='selected_sheet_only')
    end, width = info['observed_last_row'], info['observed_last_column']
    right = min(256, max(width, 1))
    bottom = max(1, end)
    spec = dict(file=name, sheet=info['sheet'], sha256=info['sha256'], header_rows=1,
                fill_merged=True, range='A1:'+_letter(right)+str(bottom))
    if batch is not None:
        spec['_batch'] = True
        spec['_expected'] = batch.expected
        if batch.book is not None:
            spec['_book'] = batch.book
    inventory = Inventory()
    with ExitStack() as stack:
        iterator, evidence = stack.enter_context(stream_source(spec, (1, 1, bottom, right)))
        stack.enter_context(closing(iterator))
        require(evidence['sha256'] == info['sha256'], 'Workbook changed during discovery')
        merges = defaultdict(list)
        if batch is not None:
            batch.bind(evidence)
        for area in evidence.pop('_merges', []):
            merges[area[0]].append(area)
        rows = _occupied(iterator)
        pending = deque()
        while True:
            while len(pending) < 4:
                item = next(rows, None)
                if item is None:
                    break
                pending.append(item)
            if not pending:
                break
            window = dict(pending)
            number, cells = pending.popleft()
            following = window.get(number+1, {})
            inventory.accept(number, cells, following, window, merges)
            if batch is not None:
                batch.accept(number, cells, following, inventory.active)
        if batch is not None:
            info['partial'] = bool(evidence.get('missing_shared_strings') or evidence.get('unreadable_shared_strings') or evidence.get('width_truncated'))
    for band in list(inventory.active):
        inventory.close(band)
    truncated = width > right or len(inventory.completed) < inventory.count
    partial = bool(truncated or inventory.gaps or info['partial'] or evidence.get('source_status') == 'partial')
    return dict(schema_version='tabular_regions_v1', file=name, sheet=info['sheet'], sha256=info['sha256'],
                status='partial' if partial else 'ok', partial=partial, scanned_range=spec['range'],
                gap_cells=inventory.gaps, source_status=info['source_status'], region_count=inventory.count,
                regions=[item for _, _, item in sorted(inventory.completed)], truncated=truncated,
                review_required=True, safe_for_automatic_handoff=False, coverage='candidate_regions_only',
                guidance='候选范围含汇总和说明，先预览边界。按业务口径明确 detail_policy 后逐区计算，禁止将探测结果当作汇总。')
