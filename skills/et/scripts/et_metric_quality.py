# SPDX-License-Identifier: MIT
"""Audit ET operands against the physical rows used by the shared computation."""
from tabular_quality import MetricQuality as BaseQuality, _evidence
from tabular_compute_query import column_names
from et_table_data import bounds
from et_value_integrity import check_selection
from wps_biff8_headers import column_name


class MetricQuality(BaseQuality):
    """Project ET parser evidence into the common audit."""

    def capture(self, result, sheet, table, spec, recovery):
        """Clip parser intervals to the bounded selection. Never infer coverage from samples."""
        top, left, bottom, right = bounds(spec['range'], result['schema_version'])
        first = table['data_first_row']
        header = check_selection(result, sheet, (top, left, first - 1, right))
        self.base.update(header['reasons'])
        self.base.update(set(table['header_states']) - {'formula_cache_used'})
        self.examples = header['affected_cell_examples']
        if table['merge_issues']:
            self.base.add('ambiguous_merge')
        if recovery and result.get('issues_truncated'):
            self.base.add('recovery_diagnostics_truncated')
        self.names = column_names(table['header']) if table.get('header') else {col: col for col in table['columns']}
        self.dependencies = {label: {col} for col, label in self.names.items()}
        index = result.get('value_gap_index', {}).get(sheet['name'], {})
        remaining = 400000
        for reason, col, start, end in index.get('intervals', []):
            if not left <= col <= right:
                continue
            letter = column_name(col)
            for row in range(max(first, start), min(bottom, end) + 1):
                if not remaining:
                    self.base.add('overlapping_gap_budget')
                    return
                remaining -= 1
                self.gaps[row][letter] = reason
        for item in table['rows']:
            row = item['source_row']
            for col, cell in item['cells'].items():
                state = cell['analysis_state']
                if state != 'usable':
                    self.states[row, col] = state
                    self.gaps[row].setdefault(col, state)


def analysis_integrity(result, query, table, rows, metrics):
    """Keep the original analyze status while separating usable aggregate fields."""
    if not metrics:
        return {}
    audit = MetricQuality()
    sheet = next(item for item in result['sheets'] if item['name'] == query['sheet'])
    audit.capture(result, sheet, table, query, False)
    selected = {row['source_row'] for row in rows}
    excluded = set(table['excluded_source_rows'])
    filters = {item['column'] for item in query.get('filters', [])}
    grouping = set(query.get('group_by', []))
    distinct = set(query.get('distinct_by', []))
    scopes = {}
    for metric in metrics:
        reasons, examples = set(audit.base), list(audit.examples)
        operands = grouping | {metric.get('column')}
        for number, gaps in audit.gaps.items():
            if number in excluded:
                continue
            cols = filters | distinct
            if number in selected:
                cols |= operands
            for col in cols.intersection(gaps):
                reasons.add(gaps[col])
                if len(examples) < 4:
                    examples.append(col + str(number))
        if table['filled_text_positions'] and table['range_integrity']['status'] != 'complete':
            reasons.add('check_inherited_text')
        scopes[metric['as']] = _evidence(reasons, examples)
    return scopes
