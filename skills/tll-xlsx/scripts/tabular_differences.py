# SPDX-License-Identifier: MIT
"""Read two physical ranges for a separate exception report, never a posting source."""
from contextlib import ExitStack, closing
from collections import Counter
from decimal import Context, Inexact, localcontext

from tabular_compute_query import QUERY_SCHEMA, fields, labels, read_source_spec, require
from tabular_diff_index import DifferenceIndex
from tabular_pages import DIFF_RESULT
from tabular_store import workspace
from tabular_stream import _blocks, stream_bounds

KINDS = {'amount_mismatch': '金额不符', 'left_only': '仅左表有', 'right_only': '仅右表有',
         'duplicate_left': '左表重复', 'duplicate_right': '右表重复',
         'ambiguous_left': '右表重号，左表待核', 'ambiguous_right': '左表重号，右表待核'}


def _read(index, stream_source, original, side, join):
    spec = original.copy()
    fill = spec.pop('fill_merged', [])
    read_source_spec(spec)
    spec['fill_merged'] = fill
    keys = [pair[side] for pair in join['on']]
    amount = join['compare'][side]
    required = set(keys + [amount])
    local = {'from': side, 'sources': {side: spec}, 'streaming': True, 'group_by': keys,
             'aggregates': {'amount': {'op': 'sum', 'column': amount}}}
    bounds = stream_bounds(local)
    with ExitStack() as resources:
        iterator, meta = resources.enter_context(stream_source(spec, bounds))
        resources.enter_context(closing(iterator))
        meta.update(stored_rows=0, gap_cells=0, gap_examples=[], formula_caches_used=0)
        count = 0
        columns = []
        for frame, names, gaps in _blocks(iterator, bounds, spec, meta, local):
            labels(keys, frame.columns)
            labels([amount], frame.columns)
            require(amount not in fill, 'Cannot inherit a comparison amount')
            columns = [letter for letter, name in names.items() if name in required]
            for physical, missing in gaps.items():
                require(not set(missing).intersection(columns), f'Incomplete {side} comparison field at row {physical}')
            require(not meta['formula_caches_used'], 'Unverified formula caches cannot be used for difference reports')
            for physical, row in zip(frame.index, frame.to_dict('records')):
                try:
                    index.add(side, int(physical), [row[key] for key in keys], row[amount])
                except ValueError as exc:
                    raise ValueError(f'{side} comparison row {physical}: {exc}') from exc
                count += 1
        require(count == bounds[2]-meta['header_rows'][1], 'Incomplete comparison range')
        meta.update(status='ok', partial=False, row_count=count, key_fields=keys, amount_field=amount,
                    field_integrity={'status': 'complete', 'required_columns': columns},
                    range_integrity={'status': 'unverified' if meta['gap_cells'] else 'complete'})
        return meta


def differences(query, stream_source, writer):
    """Always cover both complete sides, without applying aggregate filters or joins."""
    fields(query, ('schema_version', 'from', 'sources', 'aggregates', 'lookups'))
    require(query['schema_version'] == QUERY_SCHEMA and len(query['sources']) == 2, 'Expected two comparison ranges')
    require(isinstance(query['aggregates'], dict) and len(query['aggregates']) == 1
            and list(query['aggregates'].values()) == [{'op': 'count'}], 'For a difference report omit aggregates or use one row count')
    require(isinstance(query['lookups'], list) and len(query['lookups']) == 1, 'Expected one comparison')
    join = query['lookups'][0]
    fields(join, ('source', 'cardinality', 'compare', 'on'), ('on_missing', 'select'))
    require(join['cardinality'] == 'one_to_one' and join.get('on_missing', 'blank') == 'blank',
            'Difference reports require one_to_one with on_missing blank or omitted')
    fields(join['compare'], ('left', 'right'))
    require(isinstance(join['on'], list) and 1 <= len(join['on']) <= 16, 'Expected 1 to 16 comparison keys')
    for pair in join['on']:
        fields(pair, ('left', 'right'))
    require(isinstance(join.get('select', {}), dict) and all(v == join['compare']['right'] for v in join.get('select', {}).values()),
            'Omit select or select only the comparison amount')
    require(set(query['sources']) == {query['from'], join['source']}, 'Use two separate comparison sources')
    with workspace() as db, localcontext(Context(prec=4096)) as context:
        context.traps[Inexact] = True
        index = DifferenceIndex(db)
        left = _read(index, stream_source, query['sources'][query['from']], 'left', join)
        right = _read(index, stream_source, query['sources'][join['source']], 'right', join)
        require(left['file'] != right['file'] or left['sha256'] == right['sha256'], 'Workbook changed between sources')
        counts = Counter()
        for item in index.iter_differences():
            counts[item['kind']] += 1
            writer.add(item)
        totals = index.summary
        require(all(counts[k] == totals[k] for k in KINDS) and writer.count == sum(counts.values()), 'Difference count mismatch')
        require(left['row_count'] == totals['left_rows'] and right['row_count'] == totals['right_rows'], 'Comparison coverage mismatch')
    return dict(schema_version=DIFF_RESULT, sources={'left': left, 'right': right}, totals=totals, status='ok', partial=False,
                group_count=writer.count, matched_rows=totals['matched_rows'], review_required=True,
                review_reasons=['difference_report_only'], safe_for_automatic_handoff=False)
