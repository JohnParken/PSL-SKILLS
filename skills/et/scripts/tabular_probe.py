# SPDX-License-Identifier: MIT
"""Bounded worksheet discovery. Suggestions never authorize a calculation."""
from contextlib import ExitStack, closing
import re

from tabular_guidance import blocks
from tabular_compute_query import blank, require
from tabular_stream import _letter, _layout

SAMPLE = (1, 1, 64, 256)
FIELD = re.compile('编号|代码|部门|单位|项目|机构|日期|月份|期间|数量|单价|金额|名称|应付|已付|收入|支出|余额|类别|序号|客户|合同|年度|地区')
TOTAL = re.compile(r'^(?:合计(?:金额)?|总计|小计|汇总|备注|说明|综合报价|报价单位)(?:[（(：: ].*)?$')


class Extent:
    """Track occupied rows by column, even beyond the decoded sample."""

    def __init__(self):
        self.names = []
        self.last = {}
        self.last_shared = {}
        self.footer = {}
        self.bottom = self.right = 0

    def text_marker(self, row, column, text):
        """Keep only the final possible subtotal position, never the cell text."""
        if column <= SAMPLE[3] and isinstance(text, str) and TOTAL.fullmatch(text.strip()):
            self.mark_footer(row, column)

    def mark_footer(self, row, column):
        """Record a label matched inline or in the validated string table."""
        self.footer[column] = max(self.footer.get(column, 0), row)

    def observe(self, row, column):
        """Observe a physical value or formula position."""
        self.bottom = max(row, self.bottom)
        self.right = max(column, self.right)
        if column <= SAMPLE[3]:
            self.last[column] = max(row, self.last.get(column, 0))


def _nested_level(rows, groups, number, level, low, high):
    """Follow strictly nested horizontal groups with verified text children, at most four levels."""
    if any(len(groups.get(row, ())) > SAMPLE[3] for row in range(number, number+4)):
        return level
    parents = [(left, right) for left, right in groups.get(number, ()) if low <= left < right <= high]
    while number < level < number+3 and parents:
        labels = rows.get(level, {})
        leaves = rows.get(level+1, {})
        if not leaves or any(not isinstance(value, str) or reason or formula
                             for row in (labels, leaves) for col, (value, reason, formula) in row.items() if low <= col <= high):
            break
        children = [(left, right) for left, right in groups.get(level, ())
                    if left in labels and left in leaves and right in leaves
                    and any(start <= left < right <= end and right-left < end-start for start, end in parents)]
        if not children:
            break
        parents = children
        level += 1
    return level


def _headers(rows, merges):
    """Prefer dense labels followed by data and explicit multi-level merges."""
    groups = {}
    for start, left, end, right in merges:
        if start == end and left < right <= SAMPLE[3]:
            groups.setdefault(start, set()).add((left, right))
    for number, cells in rows.items():
        texts = {col: val.strip() for col, (val, reason, formula) in cells.items()
                 if isinstance(val, str) and val.strip() and not reason and not formula}
        if not texts or len(texts) != len(cells) or TOTAL.fullmatch(texts[min(texts)]) and len(texts) == 1:
            continue
        low, high = min(texts), max(texts)
        level = number
        for start, left, end, right in merges:
            if start == number and left in texts and right <= SAMPLE[3]:
                high = max(high, right)
                if end > start and end <= number+3:
                    level = max(level, end)
                if left < right and len(texts) > 1 and number+1 in rows:
                    children = rows[number+1]
                    if any(left <= col <= right and isinstance(cell[0], str) for col, cell in children.items()):
                        level = max(level, number+1)
        previous_level = level
        level = _nested_level(rows, groups, number, level, low, high)
        following = rows.get(level+1, {})
        overlap = [cell for col, cell in following.items() if low <= col <= high]
        if not overlap or (len(texts) == 1 and (high != low or len(following) > 1)):
            continue
        terms = sum(bool(FIELD.search(val)) for val in texts.values())
        numeric = any(not isinstance(val, str) and not blank(val) for val, _, _ in overlap)
        if len(texts) == 1 and not terms and not numeric:
            continue
        if not terms and not numeric and number-1 in rows:
            continue
        score = min(terms, 4)*2 + min(len(overlap), 4) + 3*numeric + 4*(level > number) + 10*(level-previous_level)
        yield score, number, level, low, high


def _suggest(rows, extent, merges):
    candidates = []
    for score, first, last, left, right in sorted(_headers(rows, merges), key=lambda item: -item[0]):
        bottom = max(extent.last.get(col, 0) for col in range(left, right+1))
        if bottom <= last:
            continue
        totals = [row for row, cells in rows.items() if last < row <= bottom and
                  any(left <= col <= right and isinstance(cell[0], str) and TOTAL.fullmatch(cell[0].strip()) for col, cell in cells.items())]
        tail = [col for col, row in extent.footer.items() if left <= col <= right and row == bottom]
        # A subtotal can occur between detail blocks. Only suggest trimming a
        # footer when no later sampled row contains additional business values.
        detail_end = bottom
        if totals and bottom <= SAMPLE[2] and not any(
                totals[0] < row <= bottom and sum(left <= col <= right for col in cells) > 1
                for row, cells in rows.items()):
            detail_end = totals[0]-1
        if tail and bottom > SAMPLE[2]:
            detail_end = bottom-1
        # A merged comment may span detail and footer. Never clip it silently.
        excluded = []
        while (right > left and rows[first].get(right, (None,))[0] in ('备注', '说明', '附注', '备注说明')
               and not any(low < right <= high and end >= first for _, low, end, high in merges)
                and any(start <= detail_end < end and low == high == right for start, low, end, high in merges)):
            excluded.insert(0, _letter(right))
            right -= 1
        header = first if first == last else f'{first}:{last}'
        letters = [_letter(col) for col in range(left, right+1)]
        selected = [area for area in merges if first <= area[0] <= last and area[1] <= right and area[3] >= left]
        try:
            _, labels, _, _, _ = _layout(iter(rows.items()), (first, left, bottom, right),
                                         {'header_rows': header}, {'_merges': selected}, letters)
        except ValueError:
            continue
        names = list(labels.values())
        if detail_end <= last:
            continue
        candidates.append({'range': f'{letters[0]}{first}:{letters[-1]}{detail_end}', 'observed_column_end_row': bottom, 'header_rows': header,
                           'columns': [name[:40] for name in names[:12]],
                           'columns_truncated': len(names) > 12 or any(len(name) > 40 for name in names),
                           'first_data_row': last+1, 'possible_total_rows_in_sample': totals[:8],
                           'excluded_merged_note_columns': excluded,
                           'possible_footer_row': bottom if tail or bottom in totals else None, 'score': score})
        if len(candidates) == 3:
            break
    return candidates


def discover(name, sheet, stream_source):
    """Sample labels only, retain file identity and disclose the limits of inference."""
    require(sheet is None or sheet.strip(), 'Expected a worksheet name')
    extent = Extent()
    spec = {'file': name, 'sheet': sheet, 'range': 'A1:IV64', 'header_rows': 1}
    with ExitStack() as stack:
        iterator, evidence = stack.enter_context(stream_source(spec, SAMPLE, probe=extent))
        stack.enter_context(closing(iterator))
        rows = {}
        for number, cells in iterator:
            row = {col: cell for col, cell in cells.items() if not blank(cell[0]) or cell[1] or cell[2]}
            if row:
                rows[number] = row
        merges = evidence.pop('_merges', [])
        candidates = _suggest(rows, extent, merges)
        detail_blocks = blocks(rows, merges, SAMPLE)
    partial = bool(evidence.get('source_status') == 'partial' or evidence.get('missing_shared_strings')
                   or evidence.get('unreadable_shared_strings') or any(cell[1] for row in rows.values() for cell in row.values()))
    return dict(source_status=evidence.get('source_status', 'selected_sheet_only'), sample_gap_cells=sum(bool(cell[1]) for row in rows.values() for cell in row.values()),
                unresolved_other_sheets=evidence.get('unresolved_other_sheets', 0),
                schema_version='tabular_probe_v1', status='partial' if partial else 'ok', partial=partial,
                file=name, sha256=evidence['sha256'], sheet=spec['sheet'], sheet_names=extent.names[:32],
                sheet_count=len(extent.names), sheet_names_truncated=len(extent.names) > 32,
                observed_last_row=extent.bottom, observed_last_column=extent.right, sample_range=spec['range'],
                coverage='header_sample_only', input_mode=evidence.get('input_mode', 'ooxml_stream'),
                candidates=candidates, detail_blocks=detail_blocks, review_required=True, safe_for_automatic_handoff=False,
                guidance='核对候选字段、表尾合计、空行及多表边界。未核实完整性，不能按样本统计。确认范围后用 streaming=true 计算。')
