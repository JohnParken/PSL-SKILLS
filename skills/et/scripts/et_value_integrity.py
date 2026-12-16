# SPDX-License-Identifier: MIT
"""Bounded, parser-owned evidence about missing stored values, independent of the issue budget."""
from wps_biff8_headers import address, column_name

MAX_INTERVALS = 65536
MAX_EXAMPLES = 4
CACHE = 'missing_formula_cache'
COMPLETE = 'complete_within_declared_sheets'


class ValueGaps:
    """Track known cell omissions as vertical intervals. Uncertain locations cover at least a sheet."""

    def __init__(self):
        self.by_sheet = {}
        self.intervals = 0
        self.latest = {}
        self.caches = 0
        self.other = False
        self.actions = {}
        self.samples = []

    def note(self, code, sheet=None, cell=None, count=1, *, sst_index=None):
        """Record a bounded recovery summary independently of issue truncation."""
        self.actions[code] = self.actions.get(code, 0) + count
        if len(self.samples) < MAX_EXAMPLES:
            item = {'action': code}
            if sheet is not None:
                item['sheet'] = sheet
            if cell is not None:
                item['cell'] = cell
            if sst_index is not None:
                item['sst_index'] = sst_index
            self.samples.append(item)

    def mark(self, sheet, reason, ref=None):
        """Never discard a risk when the interval budget is exhausted."""
        if reason == CACHE:
            self.caches += 1
        else:
            self.other = True
        entry = self.by_sheet.setdefault(sheet, {'sheet_reasons': [], 'intervals': []})
        if ref is None:
            if reason not in entry['sheet_reasons']:
                entry['sheet_reasons'].append(reason)
            return
        row, col = address(ref)
        spans = entry['intervals']
        key = (sheet, reason, col)
        recent = self.latest.get(key)
        if recent is not None and recent[2] - 1 <= row <= recent[3] + 1:
            recent[2] = min(recent[2], row)
            recent[3] = max(recent[3], row)
        elif self.intervals < MAX_INTERVALS:
            self.latest[key] = [reason, col, row, row]
            spans.append(self.latest[key])
            self.intervals += 1
        else:
            self.mark(sheet, 'location_budget_exceeded')

    def _guidance(self, global_risk):
        if global_risk:
            return '部分缺口无法定位，请核对原件后再确认统计结果。'
        if self.by_sheet:
            return '部分保存值未核实。请用原件核对统计所需的表头、筛选、关联和指标列。'
        if self.actions.get('drawing_text_incomplete'):
            return '部分图形说明或位置未能完整提取，请核对原件中的业务说明。'
        if any(key.startswith('drawing_') for key in self.actions):
            return '绘图与单元格已分开读取。图形中的说明请单独核对。'
        return '已保留可确认的保存值，未发现影响这些值的缺口。'

    def report(self, global_risk=False):
        """Return full location evidence separately from the compact user-facing diagnostic."""
        recovery = {}
        if self.actions or self.by_sheet or global_risk:
            recovery['recovery_summary'] = {
                'actions': self.actions, 'examples': self.samples,
                'remaining_value_risk': bool(self.by_sheet or global_risk),
                'unlocated_risk': bool(global_risk),
                'message': self._guidance(global_risk),
            }
        if not self.by_sheet and not global_risk:
            return recovery
        reasons = {'unlocated_value_risk'} if global_risk else set()
        examples = []
        for sheet, entry in self.by_sheet.items():
            reasons.update(entry['sheet_reasons'])
            for reason, col, first, last in entry['intervals']:
                reasons.add(reason)
                if len(examples) < MAX_EXAMPLES:
                    letter = column_name(col)
                    location = letter + str(first)
                    if last != first:
                        location += ':' + letter + str(last)
                    examples.append({'sheet': sheet, 'range': location, 'reason': reason})
        summary = {
            'status': 'unverified' if global_risk or self.other else 'missing_formula_caches',
            'workbook_risk': bool(global_risk), 'reasons': sorted(reasons),
            'affected_sheets': list(self.by_sheet)[:MAX_EXAMPLES],
            'located_sheet_count': len(self.by_sheet), 'examples': examples,
            'missing_formula_caches': self.caches,
            'interval_count': self.intervals,
            'location_limit_reached': 'location_budget_exceeded' in reasons,
            'whole_sheet_count': sum(bool(item['sheet_reasons']) for item in self.by_sheet.values()),
            'recommended_action': 'inspect_source' if global_risk else 'check_selected_range',
        }
        return {**recovery, 'value_integrity': summary, 'value_gap_index': self.by_sheet}


def _overlap(entry, rectangle, reasons, examples, columns):
    """Use the complete interval list, including gaps beyond the first few examples."""
    top, left, bottom, right = rectangle
    reasons.update(entry['sheet_reasons'])
    for reason, col, first, last in entry['intervals']:
        if columns is not None and column_name(col) not in columns:
            continue
        if left <= col <= right and top <= last and bottom >= first:
            reasons.add(reason)
            if len(examples) < MAX_EXAMPLES:
                examples.append(column_name(col) + str(max(top, first)))


def check_selection(result, sheet, rectangle, columns=None):
    """Only a complete index from the source parser can narrow a workbook-level omission."""
    reasons = set()
    examples = []
    if sheet.get('read_status') in ('not_read', 'not_applicable', 'partial'):
        reasons.add('sheet_not_fully_read')
    if result.get('coordinates_verified') is False or sheet.get('coordinates_verified') is False:
        reasons.add('coordinates_unverified')
    complete = (result.get('cell_value_coverage') == COMPLETE or
                (result.get('cell_value_coverage') == 'text_table_subset' and result.get('status') == 'ok'))
    omissions = result.get('omissions_affect_cell_values')
    if not complete or omissions is not False:
        summary = result.get('value_integrity') or {}
        index = result.get('value_gap_index')
        if (summary.get('workbook_risk') is not False or not isinstance(index, dict) or not index
                or len(index) != summary.get('located_sheet_count') or omissions is not True):
            reasons.add('unlocated_value_risk')
        elif sheet['name'] in index:
            _overlap(index[sheet['name']], rectangle, reasons, examples, columns)
    return {'status': 'unverified' if reasons else 'complete', 'reasons': sorted(reasons),
            'affected_cell_examples': examples}
