# SPDX-License-Identifier: MIT
"""Resolve physical input fields for the validated tabular_compute_v1 operations."""
from collections import Counter

from tabular_quality import required_names

from et_table_data import bounds
from et_value_integrity import check_selection
from tabular_compute_query import column_names


def alias_is_physical_count(query, alias, dependencies):
    return (alias == query['from'] and not dependencies
            and all(item.get('op') == 'count' and not item.get('column') for item in query['aggregates'].values()))


def required_columns(query, spec, table, quality=None):
    """Validate all referenced fields. Pure physical counts use the declared row bounds."""
    all_columns = set(table['columns'])
    if query is None:
        return all_columns
    try:
        aliases = [key for key, source in query['sources'].items() if source is spec]
        if len(aliases) != 1:
            return all_columns
        dependencies = required_names(query, aliases[0], quality or {})
        names = column_names(table['header'])
        selected = {key for key, name in names.items() if name in dependencies}
        if alias_is_physical_count(query, aliases[0], dependencies):
            return set()
        return selected or all_columns
    except (KeyError, TypeError, AttributeError):
        # The common query validator supplies the detailed error for invalid queries.
        return all_columns


def field_coverage(result, sheet, table, spec, required):
    """Every header contributes to name resolution. Only required data columns supply operands."""
    top, left, bottom, right = bounds(spec['range'], result['schema_version'])
    first = table['data_first_row']
    header = check_selection(result, sheet, (top, left, first - 1, right))
    data = check_selection(result, sheet, (first, left, bottom, right), required) if first <= bottom else header
    reasons = set(header['reasons']) | set(data['reasons'])
    counts = Counter(table['header_states'])
    for row in table['rows']:
        for key in required:
            state = row['cells'][key]['analysis_state']
            if state != 'usable':
                counts[state] += 1
    counts.pop('formula_cache_used', None)
    reasons.update(counts)
    columns = [key for key in table['columns'] if key in required]
    return {'status': 'unverified' if reasons else 'complete', 'required_columns': columns,
            'reasons': sorted(reasons), 'affected_cell_examples': (header['affected_cell_examples'] + data['affected_cell_examples'])[:4]}, dict(counts)
