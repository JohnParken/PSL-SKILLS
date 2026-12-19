"""Read-only, typed grouped calculation shared by the spreadsheet providers."""
from collections import defaultdict
from datetime import date
from decimal import Context, Decimal, Inexact, ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext
import operator

from tabular_compute_query import (FILTER_OPERATORS, MAX_LOOKUP_SAMPLES, QUERY_SCHEMA, blank, decimal_value, fields, labels,
                                   metric_number, prepare_condition, read_source_spec, require, require_metric)
from tabular_quality import _condition_names
from tabular_result_input import RESULT_SCHEMA, diagnostic_name, encode_key

MAX_GROUPS = 10000
MAX_POSITIONS = 400000
MAX_METRICS = 64
MAX_ORDER_FIELDS = 16
ARITHMETIC = {'add': operator.add, 'subtract': operator.sub, 'multiply': operator.mul}
AGGREGATES = frozenset(('sum', 'count', 'count_distinct', 'min', 'max', 'mean', 'median', 'quantile'))
PARTITIONED_DERIVED = ('period_change', 'share', 'rank')
ARITHMETIC_DERIVED = (*ARITHMETIC, 'divide')
DATE_BUCKET_UNITS = ('year', 'quarter', 'month')
ON_MISSING_POLICIES = ('reject', 'blank')
OUTPUT_LAYOUTS = ('groups', 'keyed')
MAX_LOOKUP_ROWS_PER_KEY = 5


def operation_capabilities():
    """Expose the same supported operations used by validation and execution."""
    return {
        'type_errors': ['reject', 'isolate'],
        'detail_modes': ['report', 'exclude'],
        'amount_rounding': ['half_up', 'half_even'],
        'aggregates_ops': sorted(AGGREGATES),
        'derived_ops': [*ARITHMETIC_DERIVED, *PARTITIONED_DERIVED],
        'where_ops': list(FILTER_OPERATORS),
        'date_bucket_units': list(DATE_BUCKET_UNITS),
        'on_missing_policies': list(ON_MISSING_POLICIES),
        'output_layouts': list(OUTPUT_LAYOUTS),
    }


class LookupDiagnosticError(ValueError):
    """A lookup refusal with safe, bounded diagnostic data."""

    def __init__(self, message, diagnostics):
        super().__init__(message)
        self.diagnostics = diagnostics


class LookupMissingError(LookupDiagnosticError):
    """A rejected lookup with unmatched fact rows."""

    def __init__(self, diagnostics):
        super().__init__('No dimension row for a fact key. Check the dimension and key types, '
                         'or use on_missing="blank" to inspect the unmatched row count', diagnostics)


def sample_key_component(value):
    """Preserve short scalar identifiers without disclosing paths or long text."""
    sample = scalar(value)
    if isinstance(sample, str):
        if diagnostic_name(sample) == '<redacted>' or len(sample.encode('utf-8')) > 48:
            return '<redacted>'
    elif type(sample) is int and sample.bit_length() > 128:
        return '<redacted>'
    return sample


def typed_key(row, names):
    """Keep bool, text, date and decimal key components distinct."""
    return tuple((type(row[name]), row[name]) for name in names)


def group_rows(rows, names):
    """Group in source order and cap the result cardinality."""
    groups = {(): []} if not names else {}
    for row in rows:
        key = typed_key(row, names)
        groups.setdefault(key, []).append(row)
        require(len(groups) <= MAX_GROUPS, 'Group count exceeds 10000')
    return groups


def validated_lookup_index(rows, physical_rows, keys, context, side, *, unique=True):
    """Check all physical rows and index unique sides without collecting unbounded samples."""
    indexed, duplicate_keys, duplicate_samples = {}, set(), {}
    blank_count, duplicate_rows = 0, 0
    blank_samples = []
    truncated = False
    for physical, row in zip(physical_rows, rows):
        key = typed_key(row, keys)
        if any(blank(value) for _, value in key):
            blank_count += 1
            if len(blank_samples) < MAX_LOOKUP_SAMPLES:
                blank_samples.append(int(physical))
            continue
        if not unique:
            continue
        first = indexed.get(key)
        if first is None:
            indexed[key] = (row, int(physical))
            require(len(indexed) <= MAX_GROUPS, 'Group count exceeds 10000')
            continue
        if key not in duplicate_keys:
            duplicate_keys.add(key)
            duplicate_rows += 1  # Count the original row once per conflicting key.
            if len(duplicate_samples) < MAX_LOOKUP_SAMPLES:
                duplicate_samples[key] = [first[1]]
        duplicate_rows += 1
        numbers = duplicate_samples.get(key)
        if numbers is not None and len(numbers) < MAX_LOOKUP_ROWS_PER_KEY:
            numbers.append(int(physical))
        else:
            truncated = True

    if blank_count:
        instruction = ('Fill or exclude the reported dimension rows before looking up'
                       if side == 'right' else
                       'Fill or exclude the reported fact rows in the source before computing; where runs after lookups')
        raise LookupDiagnosticError(f'Lookup keys may not be blank on the {side} side. {instruction}', {
            **context, 'side': side, 'blank_row_count': blank_count, 'sample_blank_row_numbers': blank_samples,
            'sample_truncated': blank_count > len(blank_samples),
        })
    if duplicate_keys:
        instruction = ('Deduplicate the dimension or correct its key conflicts before looking up'
                       if side == 'right' else
                       'Check fact key uniqueness or use cardinality="many_to_one" if repeats are valid')
        raise LookupDiagnosticError(f'Duplicate {side}-side lookup key. {instruction}', {
            **context, 'side': side, 'duplicate_key_count': len(duplicate_keys), 'duplicate_row_count': duplicate_rows,
            'sample_duplicate_keys': [[sample_key_component(value) for _, value in key] for key in duplicate_samples],
            'sample_duplicate_row_numbers': list(duplicate_samples.values()), 'sample_truncated': truncated,
        })
    return indexed


def apply_lookup(rows, physical_rows, names, specs, sources, *, indexes=None):
    """Apply stable left-only joins, rejecting ambiguous keys and column collisions."""
    diagnostics = []
    for lookup_index, spec in enumerate(specs):
        fields(spec, ('source', 'on', 'cardinality', 'select'), ('on_missing',))
        require(spec['source'] in sources and spec['cardinality'] in ('many_to_one', 'one_to_one'),
                'Invalid lookup source or cardinality')
        policy = spec.get('on_missing', 'reject')
        require(policy in ON_MISSING_POLICIES, 'Invalid lookup missing-key policy')
        source = spec['source']
        right, right_names, right_physical_rows = sources[source]
        on = spec['on']
        require(isinstance(on, list) and on, 'Lookup requires explicit key mappings')
        for item in on:
            fields(item, ('left', 'right'))
        left_keys = labels([item['left'] for item in on], names)
        right_keys = labels([item['right'] for item in on], right_names)
        select = spec['select']
        require(isinstance(select, dict) and select, 'Lookup requires at least one selected dimension column')
        labels(list(select.values()), right_names)
        require(all(alias and alias not in names for alias in select), 'Lookup column collides with an existing column')
        context = {'lookup_index': lookup_index, 'lookup_source': source if diagnostic_name(source) != '<redacted>' else '<redacted>'}
        if indexes is None or lookup_index not in indexes:
            indexed = validated_lookup_index(right, right_physical_rows, right_keys, context, 'right')
            if indexes is not None:
                indexes[lookup_index] = indexed
        else:
            indexed = indexes[lookup_index]
        validated_lookup_index(rows, physical_rows, left_keys, context, 'left', unique=spec['cardinality'] == 'one_to_one')
        missing = 0
        samples = {}
        truncated = False
        for physical_row, row in zip(physical_rows, rows):
            identity = typed_key(row, left_keys)
            match = indexed.get(identity)
            if match is None:
                missing += 1
                if policy == 'reject':
                    if identity not in samples:
                        if len(samples) < MAX_LOOKUP_SAMPLES:
                            samples[identity] = int(physical_row)
                        else:
                            truncated = True
                    continue
            row.update({alias: match[0][column] if match else None for alias, column in select.items()})
        if missing and policy == 'reject':
            raise LookupMissingError({
                **context,
                'unmatched_row_count': missing,
                'sample_unmatched_keys': [[sample_key_component(value) for _, value in key] for key in samples],
                'sample_unmatched_row_numbers': list(samples.values()),
                'sample_truncated': truncated,
            })
        names.update(select)
        diagnostics.append({'source': spec['source'], 'unmatched_rows': missing, 'on_missing': policy})
    return diagnostics


def add_buckets(rows, columns, specs):
    """Add stable calendar labels for explicitly typed dates."""
    buckets = {}
    for spec in specs:
        fields(spec, ('column', 'as', 'unit'))
        column, alias, unit = spec['column'], spec['as'], spec['unit']
        labels([column], columns)
        require(isinstance(alias, str) and alias and alias not in columns, 'Invalid or duplicate date bucket name')
        require(unit in DATE_BUCKET_UNITS, 'Unsupported date bucket unit')
        for row in rows:
            value = row[column]
            require(value is None or type(value) is date, 'Bucket columns require a declared date type')
            if value is None:
                row[alias] = None
            elif unit == 'year':
                row[alias] = f'{value.year:04}'
            elif unit == 'quarter':
                row[alias] = f'{value.year:04}-Q{(value.month - 1) // 3 + 1}'
            else:
                row[alias] = f'{value.year:04}-{value.month:02}'
        columns.add(alias)
        buckets[alias] = unit
    return buckets


def exact_sum(values):
    """Sum bounded decimal inputs with a trap for unintended rounding."""
    with localcontext(Context(prec=4096)) as context:
        context.traps[Inexact] = True
        return sum(values, Decimal(0))


def percentile(values, quantile):
    """Use linear interpolation between adjacent sorted order statistics."""
    ordered = sorted(values)
    with localcontext(Context(prec=4096)) as context:
        context.traps[Inexact] = True
        position = quantile * (len(ordered) - 1)
        low = int(position)
        return ordered[low] + (ordered[min(low + 1, len(ordered) - 1)] - ordered[low]) * (position - low)


def prepare_metrics(specs, columns, *, column_types=None):
    """Resolve and validate all measures, including empty-result queries."""
    require(isinstance(specs, dict) and 1 <= len(specs) <= MAX_METRICS, 'Provide 1..64 aggregates')
    output = {}
    for name, spec in specs.items():
        fields(spec, ('op',), ('column', 'where', 'q'))
        require(bool(name), 'Aggregate aliases may not be blank')
        op = spec['op']
        require(isinstance(op, str) and op in AGGREGATES, 'aggregates[].op must be a supported aggregate')
        column = spec.get('column')
        if column is not None or op != 'count':
            labels([column], columns)
        require(('q' in spec) == (op == 'quantile'), 'Only quantile requires q')
        quantile = decimal_value(spec['q']) if op == 'quantile' else Decimal('0.5')
        require(0 <= quantile <= 1, 'Quantile q must be between zero and one')
        predicate = None
        if 'where' in spec:
            predicate = prepare_condition(spec['where'], columns, column_types=column_types,
                                          path=f'aggregates[{diagnostic_name(name)}].where')
        output[name] = op, column, predicate, quantile
    return output


def validate_amount(query, metrics):
    """Rounding is opt-in and applies only to sums of the named column."""
    if 'amount_policy' not in query:
        return None
    policy = query['amount_policy']
    fields(policy, ('column', 'decimal_places', 'rounding', 'round_at'))
    require(type(policy['decimal_places']) is int and 0 <= policy['decimal_places'] <= 12
            and policy['rounding'] in ('half_up', 'half_even') and policy['round_at'] in ('per_row', 'after_sum')
            and any(op == 'sum' and field == policy['column'] for op, field, _, _ in metrics.values()),
            'Invalid amount_policy or missing sum on its column')
    require('pivot' not in query, 'Amount policy does not support pivot output')
    return policy


def rounded(value, policy):
    """Keep the quantization independent of the host and streaming Decimal contexts."""
    mode = ROUND_HALF_UP if policy['rounding'] == 'half_up' else ROUND_HALF_EVEN
    with localcontext(Context(prec=4096, rounding=mode)):
        return value.quantize(Decimal(1).scaleb(-policy['decimal_places']))


def sum_operand(value, column, policy):
    """Do not change filter values or group identities when rounding a monetary sum."""
    number = metric_number(value)
    if policy and policy['column'] == column and policy['round_at'] == 'per_row':
        return rounded(number, policy)
    return number


def collect_unallocated(query, metrics, audit, target, policy):
    """Accumulate only known operands on rows whose group identity is disputed."""
    if not audit or not audit.unallocated:
        return
    for name, (op, column, condition, _) in metrics.items():
        if op != 'sum':
            continue
        needed = _condition_names(query['aggregates'][name].get('where')) | {column}
        dependencies = set().union(*(audit.dependencies.get(key, ()) for key in needed))
        values = []
        for row in audit.unallocated:
            if dependencies.intersection(audit.gaps.get(audit.positions[id(row)], {})):
                continue
            if (condition is None or condition(row)) and not blank(row[column]):
                require(type(row[column]) in (int, Decimal), 'Unallocated amount requires a numeric column')
                values.append(sum_operand(row[column], column, policy))
        if values:
            target[name] = exact_sum([target.get(name, Decimal(0)), *values])


def record_original_sums(rows, metrics, policy, target):
    """Audit monetary inputs separately from any per-transaction quantization."""
    if policy and policy['round_at'] == 'per_row':
        chosen = {key: spec for key, spec in metrics.items() if spec[:2] == ('sum', policy['column'])}
        for key, value in aggregates(rows, chosen).items():
            if value is not None:
                target[key] = exact_sum([target.get(key, Decimal(0)), value])


def aggregates(rows, specs, policy=None):
    """Compute conditional metrics with exact sums and typed distinct counts."""
    result = {}
    for name, (op, column, predicate, quantile) in specs.items():
        selected = rows if predicate is None else [row for row in rows if predicate(row)]
        values = [row[column] for row in selected if not blank(row[column])] if column is not None else selected
        if op == 'count':
            result[name] = len(values)
        elif op == 'count_distinct':
            result[name] = len({(type(value), value) for value in values})
        elif not values:
            result[name] = None
        else:
            for value in values:
                require_metric(value)
            numbers = [sum_operand(value, column, policy) if op == 'sum' else metric_number(value) for value in values]
            if op == 'sum':
                result[name] = exact_sum(numbers)
            elif op == 'mean':
                with localcontext(Context(prec=34, rounding=ROUND_HALF_EVEN)):
                    result[name] = exact_sum(numbers) / len(numbers)
            elif op in ('median', 'quantile'):
                result[name] = percentile(numbers, quantile)
            else:
                result[name] = (min if op == 'min' else max)(numbers)
    return result


def divide(left, right, policy):
    """Keep blank and zero-denominator handling explicit."""
    if left is None or right is None:
        return None
    if not right:
        require(policy == 'blank', 'Zero denominator in derived calculation')
        return None
    with localcontext(Context(prec=34, rounding=ROUND_HALF_EVEN)):
        return Decimal(left) / Decimal(right)


def previous_bucket(label, unit, offset):
    """Find a previous calendar bucket without assuming observed periods are contiguous."""
    if label is None:
        return None
    year = int(label[:4])
    if unit == 'year':
        return f'{year - offset:04}'
    span = 12 if unit == 'month' else 4
    year, part = divmod(year * span + int(label[-2:] if unit == 'month' else label[-1]) - 1 - offset, span)
    return f'{year:04}-{part + 1:02}' if unit == 'month' else f'{year:04}-Q{part + 1}'


def derived_partition(rows, settings, groups, buckets, name, available):
    """Compute the partitioned share, calendar change or competition rank."""
    fields(settings, ('op', 'metric'), ('period', 'offset', 'partition_by', 'on_missing', 'zero_denominator', 'descending'))
    op, metric = settings['op'], settings['metric']
    require(metric in available, 'Unknown derived metric reference')
    partition = labels(settings.get('partition_by', []), groups)
    policy = zero_policy(settings)
    if op == 'period_change':
        require(set(settings) <= {'op', 'metric', 'period', 'offset', 'partition_by', 'on_missing', 'zero_denominator'},
                'Invalid period_change fields')
        period, offset = settings.get('period'), settings.get('offset')
        require(period in buckets and period in groups and period not in partition
                and type(offset) is int and 1 <= offset <= 1200 and set(partition + [period]) == set(groups),
                'period_change requires a grouped date bucket and all remaining grouping fields')
        missing = settings.get('on_missing', 'reject')
        require(missing in ON_MISSING_POLICIES, 'Invalid missing period policy')
        index = {(typed_key(row['group'], partition), row['group'][period]): row['values'][metric] for row in rows}
        for row in rows:
            prior = previous_bucket(row['group'][period], buckets[period], offset)
            key = typed_key(row['group'], partition), prior
            require((prior is not None and key in index) or missing == 'blank', 'Missing comparison period')
            base, current = index.get(key) if prior is not None else None, row['values'][metric]
            change = exact_sum([Decimal(current), Decimal(base).copy_negate()]) if current is not None and base is not None else None
            row['values'][name] = divide(change, base, policy)
        return
    if op == 'share':
        require(set(settings) <= {'op', 'metric', 'partition_by', 'zero_denominator'}, 'Invalid share fields')
    else:
        require(set(settings) <= {'op', 'metric', 'partition_by', 'descending'}
                and type(settings.get('descending', True)) is bool, 'Invalid rank fields')
    indexed = defaultdict(list)
    for row in rows:
        indexed[typed_key(row['group'], partition)].append(row)
    for members in indexed.values():
        ready = [row for row in members if row['values'][metric] is not None]
        for row in members:
            row['values'][name] = None
        if op == 'share':
            denominator = exact_sum([Decimal(row['values'][metric]) for row in ready])
            for row in ready:
                row['values'][name] = divide(row['values'][metric], denominator, policy)
        else:
            ordered = sorted(ready, key=lambda row: row['values'][metric], reverse=settings.get('descending', True))
            last, rank = None, 0
            for position, row in enumerate(ordered, 1):
                value = row['values'][metric]
                if value != last:
                    last, rank = value, position
                row['values'][name] = rank


def zero_policy(settings):
    """Resolve the explicit division-by-zero policy."""
    policy = settings.get('zero_denominator', 'reject')
    require(policy in ('reject', 'blank'), 'Invalid zero denominator policy')
    return policy


def calculate_derived(rows, specs, groups, buckets, available):
    """Evaluate named derived values in declared order."""
    require(isinstance(specs, dict) and len(specs) <= MAX_METRICS, 'Invalid derived measures')
    for name, settings in specs.items():
        require(name and name not in available and isinstance(settings, dict), 'Invalid or duplicate derived metric name')
        op = settings.get('op')
        if op in PARTITIONED_DERIVED:
            derived_partition(rows, settings, groups, buckets, name, available)
        else:
            fields(settings, ('op', 'left', 'right'), ('zero_denominator',) if op == 'divide' else ())
            require(op in ARITHMETIC_DERIVED, 'Unsupported derived operation')
            operands = [settings['left'], settings['right']]
            for arg in operands:
                if isinstance(arg, dict):
                    fields(arg, ('metric',))
                    require(arg['metric'] in available, 'Unknown derived metric reference')
                else:
                    decimal_value(arg)
            policy = zero_policy(settings)
            for row in rows:
                left, right = (row['values'][arg['metric']] if isinstance(arg, dict) else decimal_value(arg) for arg in operands)
                with localcontext(Context(prec=4096)) as context:
                    context.traps[Inexact] = True
                    if op == 'divide':
                        value = divide(left, right, policy)
                    else:
                        value = None if left is None or right is None else ARITHMETIC[op](Decimal(left), Decimal(right))
                row['values'][name] = value
        available.add(name)


def order_value(row, spec):
    """Resolve a validated order field from its declared result namespace."""
    values = row['group'] if spec['group'] else row['values']
    return values[spec['field']]


def order_category(value):
    """Return the exact comparable family for a supported scalar value."""
    if type(value) in (int, Decimal):
        return 'numeric'
    if type(value) in (bool, str, date):
        return type(value)
    return None


def prepare_order_by(specs, rows, groups, metrics):
    """Resolve order fields and reject ambiguous or incompatible values."""
    require(isinstance(specs, list) and 1 <= len(specs) <= MAX_ORDER_FIELDS,
            'order_by must contain 1..16 fields')
    prepared, names = [], set()
    for item in specs:
        fields(item, ('field',), ('descending',))
        name, descending = item['field'], item.get('descending', False)
        require(isinstance(name, str) and name, 'order_by field must be a nonblank string')
        require(type(descending) is bool, 'order_by descending must be a boolean')
        require(name not in names, 'order_by fields must be unique')
        names.add(name)
        is_group, is_metric = name in groups, name in metrics
        require(is_group or is_metric, 'order_by field must name a group field or metric')
        require(not (is_group and is_metric), 'Ambiguous order_by field')
        spec = {'field': name, 'descending': descending, 'group': is_group}
        categories = {category for row in rows
                      if (value := order_value(row, spec)) is not None
                      for category in (order_category(value),)}
        require(None not in categories, 'order_by values must be sortable scalar values')
        require(len(categories) <= 1, 'order_by fields may not contain mixed types')
        prepared.append(spec)
    return prepared


def sort_records(rows, order_by):
    """Stably sort by each key in turn, keeping blank values at the end."""
    ordered = list(rows)
    for spec in reversed(order_by):
        present = [row for row in ordered if order_value(row, spec) is not None]
        missing = [row for row in ordered if order_value(row, spec) is None]
        present.sort(key=lambda row, rule=spec: order_value(row, rule), reverse=spec['descending'])
        ordered = present + missing
    return ordered


def top_rows(rows, spec, groups, metrics, order_by=None):
    """Apply per-partition TopN after all totals and derived metrics are available."""
    fields(spec, ('metric', 'n'), ('partition_by', 'descending', 'ties'))
    metric, count = spec['metric'], spec['n']
    names = labels(spec.get('partition_by', []), groups)
    descending, ties = spec.get('descending', True), spec.get('ties', 'include')
    require(metric in metrics and type(count) is int and 1 <= count <= MAX_GROUPS
            and type(descending) is bool and ties in ('include', 'truncate'), 'Invalid top_n configuration')
    if order_by:
        require(metric == order_by[0]['field'] and descending == order_by[0]['descending'],
                'top_n metric and direction must match the first order_by field')
    partitions = defaultdict(list)
    for row in rows:
        if row['values'][metric] is not None:
            partitions[typed_key(row['group'], names)].append(row)
    selected = []
    for members in partitions.values():
        ordered = (sort_records(members, order_by) if order_by else
                   sorted(members, key=lambda row: row['values'][metric], reverse=descending))
        boundary = ordered[min(count, len(ordered)) - 1]['values'][metric]
        selected.extend(row for idx, row in enumerate(ordered)
                        if idx < count or ties == 'include' and row['values'][metric] == boundary)
    return selected


def scalar(value):
    """Preserve raw decimals as exact JSON text and dates as ISO text."""
    if isinstance(value, Decimal):
        require(abs(value.as_tuple().exponent) <= 4096, 'Derived value exceeds the serialized decimal exponent limit')
        return format(value, 'f')
    return value.isoformat() if type(value) is date else value


def format_values(values, formats):
    """Produce raw and display scalars independently."""
    output = {}
    for name, value in values.items():
        raw = scalar(value)
        display = None if raw is None else str(raw)
        if name in formats and raw is not None:
            spec = formats[name]
            scale = decimal_value(spec.get('scale', '1'))
            with localcontext(Context(prec=4096, rounding=ROUND_HALF_EVEN)):
                shown = value * scale * (100 if spec.get('percent') else 1)
                decimals = spec.get('decimals')
                grouping = ',' if spec.get('thousands') else ''
                template = grouping + ('f' if decimals is None else f'.{decimals}f')
                display = format(shown, template) + ('%' if spec.get('percent') else '') + spec.get('suffix', '')
        output[name] = {'raw': raw, 'display': display}
    return output


def validate_formats(formats, available):
    """Reject ambiguous or unbounded formatting settings."""
    require(isinstance(formats, dict) and formats.keys() <= available, 'Invalid formats or unknown metric')
    for spec in formats.values():
        fields(spec, (), ('scale', 'decimals', 'thousands', 'percent', 'suffix'))
        decimal_value(spec.get('scale', '1'))
        require(type(spec.get('decimals', 0)) is int and 0 <= spec.get('decimals', 0) <= 20
                and all(type(spec.get(name, False)) is bool for name in ('thousands', 'percent'))
                and isinstance(spec.get('suffix', ''), str) and len(spec.get('suffix', '')) <= 40,
                'Invalid metric formatting options')


def render_pivot(rows, spec, columns, metrics, formats):
    """Render a bounded row/column matrix over observed date or text keys."""
    fields(spec, ('rows', 'columns', 'metrics'))
    row_names = labels(spec['rows'], columns)
    column_names = labels(spec['columns'], columns)
    chosen = labels(spec['metrics'], metrics)
    require(row_names and column_names and chosen and not set(row_names) & set(column_names),
            'Pivot axes must be nonempty and disjoint; select at least one measure')
    first = group_rows(rows, row_names)
    second = group_rows(rows, column_names)
    require(len(first) * len(second) * len(chosen) <= 100000, 'Pivot exceeds 100000 output positions')
    cross = group_rows(rows, row_names + column_names)
    selected_metrics = {name: metrics[name] for name in chosen}
    return {'row_fields': row_names, 'column_fields': column_names, 'metrics': chosen,
            'columns': [[scalar(value) for _, value in key] for key in second],
            'rows': [{'key': [scalar(value) for _, value in row],
                      'cells': [format_values(aggregates(cross[row + col], selected_metrics), formats)
                                if row + col in cross else None for col in second]} for row in first]}


def _row_products(rows, columns, products, audit=None):
    """Evaluate exact row products before aggregation, never multiply two totals."""
    require(isinstance(products, dict) and len(products) <= 16, 'Expected up to 16 product columns')
    require(len(rows) * len(products) <= MAX_POSITIONS, 'Product expansion exceeds position budget')
    for label, fields_used in products.items():
        require(isinstance(label, str) and label.strip() and label not in columns, 'Expected a new product name')
        operands = labels(fields_used, columns)
        require(len(operands) == 2, 'Each product needs two distinct numeric columns')
        source_fields = audit.product_operands(label, operands) if audit else None
        with localcontext(Context(prec=4096)) as context:
            context.traps[Inexact] = True
            for row in rows:
                if audit and audit.missing_product(row, source_fields):
                    row[label] = None
                    continue
                left, right = (row[field] for field in operands)
                require(type(left) in (int, Decimal) and type(right) in (int, Decimal), 'Product operands must be numeric')
                row[label] = metric_number(left) * metric_number(right)
        columns.add(label)


def compute(query, load, *, audit=None, inspect_rows=None):
    """Evaluate the full declared selection once and retain source diagnostics."""
    fields(query, ('schema_version', 'sources', 'from', 'aggregates'),
           ('lookups', 'where', 'date_buckets', 'group_by', 'derived', 'top_n', 'order_by',
            'formats', 'pivot', 'output', 'row_products', 'type_errors', 'detail_policy', 'amount_policy'))
    require(query['schema_version'] == QUERY_SCHEMA, 'Unsupported calculation query schema')
    sources = query['sources']
    require(isinstance(sources, dict) and 1 <= len(sources) <= 16 and query['from'] in sources,
            'Declare 1..16 sources and an existing fact source')
    related = query.get('lookups', [])
    bucket_specs = query.get('date_buckets', [])
    require(isinstance(related, list), 'lookups must be an array')
    require(isinstance(bucket_specs, list), 'date_buckets must be an array of objects with column, unit and as')
    require(len(related) <= 16, 'Too many lookups (maximum 16)')
    require(len(bucket_specs) <= 16, 'Too many date buckets (maximum 16)')
    diagnostics, frames, positions = {}, {}, 0
    for alias, spec in sources.items():
        read_source_spec(spec)
        frame, evidence = load(spec)
        positions += frame.size
        require(positions <= MAX_POSITIONS, 'Overall selection exceeds 400000 positions')
        frames[alias] = frame.to_dict('records'), set(frame.columns), frame.index
        diagnostics[alias] = {**evidence, 'cleaning_applied': frame.cleaning_applied} if frame.cleaning_applied else evidence
    rows, columns, physical_rows = frames[query['from']]
    rows = [row.copy() for row in rows]
    columns = set(columns)
    source_count = len(rows)
    lookup_evidence = apply_lookup(rows, physical_rows, columns, related, frames)
    require(len(rows) == source_count, 'Lookup changed fact row count')
    column_types = dict(sources[query['from']].get('types', {}))
    for spec in related:
        dimension_types = sources[spec['source']].get('types', {})
        column_types.update({alias: dimension_types[column] for alias, column in spec['select'].items() if column in dimension_types})
    buckets = add_buckets(rows, columns, bucket_specs)
    predicate = prepare_condition(query['where'], columns, column_types=column_types) if 'where' in query else None
    if audit is not None:
        rows = audit.select(query, rows, physical_rows, predicate, diagnostics, column_types)
    elif predicate:
        rows = [row for row in rows if predicate(row)]
    _row_products(rows, columns, query.get('row_products', {}), audit)
    groups = labels(query.get('group_by', []), columns)
    metrics = prepare_metrics(query['aggregates'], columns, column_types=column_types)
    policy = validate_amount(query, metrics)
    if audit is not None:
        if audit.unallocated and query.get('row_products'):
            _row_products(audit.unallocated, set(columns) - set(query['row_products']), query['row_products'], audit)
        collect_unallocated(query, metrics, audit, audit.unallocated_sums, policy)
        audit.assess(query, rows, metrics, diagnostics, columns)
        record_original_sums(rows, metrics, policy, audit.original_sums)
    if inspect_rows:
        inspect_rows(rows, groups, audit)
    records = [{'group': dict(zip(groups, (value for _, value in key))),
                'values': aggregates(members, metrics, policy), 'row_count': len(members)}
               for key, members in group_rows(rows, groups).items()]
    controls = aggregates(rows, {name: spec for name, spec in metrics.items() if spec[0] in ('sum', 'count')}, policy)
    return render_result(query, diagnostics, lookup_evidence, rows, columns, buckets, groups, metrics,
                         records, len(rows), controls, audit)


def render_result(query, diagnostics, lookup_evidence, rows, columns, buckets, groups, metrics,
                  records, matched, controls, audit, *, bulk=None):
    """Reconcile all groups before ranking, truncation, display scaling or keyed export."""
    if bulk is not None:
        grouped, original_groups = bulk.grouped, bulk.size
        require(grouped == matched, 'External grouping lost source rows')
        checked, adjustments = bulk.checked, bulk.adjustments
        policy = query.get('amount_policy')
        formats = query.get('formats', {})
    else:
        grouped = sum(item['row_count'] for item in records)
        require(grouped == matched, 'Grouping lost source rows')
        checked = {}
        for name, expected in controls.items():
            values = [item['values'][name] for item in records if item['values'][name] is not None]
            total = sum(values) if metrics[name][0] == 'count' else exact_sum(values) if values else None
            require(total == expected, 'Grouped totals do not reconcile')
            checked[name] = scalar(total)
        policy = query.get('amount_policy')
        adjustments = {}
        if policy and policy['round_at'] == 'per_row' and audit:
            for name, original in audit.original_sums.items():
                adjustments[name] = {'original_total': scalar(original), 'rounded_total': checked[name],
                                     'difference': scalar(exact_sum([controls[name], original.copy_negate()]))}
        if policy and policy['round_at'] == 'after_sum':
            for name, (op, column, _, _) in metrics.items():
                if op == 'sum' and column == policy['column'] and controls[name] is not None:
                    for item in records:
                        value = item['values'][name]
                        if value is not None:
                            item['values'][name] = rounded(value, policy)
                    group_total = exact_sum([item['values'][name] for item in records if item['values'][name] is not None])
                    final = rounded(controls[name], policy)
                    adjustments[name] = {'original_total': checked[name], 'rounded_total': scalar(final), 'sum_of_rounded_groups': scalar(group_total),
                                         'difference': scalar(exact_sum([final, controls[name].copy_negate()])),
                                         'group_difference': scalar(exact_sum([group_total, final.copy_negate()]))}
        original_groups = len(records)
        available = set(metrics)
        calculate_derived(records, query.get('derived', {}), groups, buckets, available)
        formats = query.get('formats', {})
        validate_formats(formats, available)
        order_by = None
        if 'order_by' in query:
            output_spec = query.get('output', {})
            if isinstance(output_spec, dict):
                require(output_spec.get('layout', 'groups') != 'keyed',
                        'order_by is not supported with keyed output')
            order_by = prepare_order_by(query['order_by'], records, groups, available)
        if 'top_n' in query:
            records = top_rows(records, query['top_n'], groups, available, order_by)
        if order_by:
            records = sort_records(records, order_by)
    partial = any(meta['status'] != 'ok' for meta in diagnostics.values())
    result = {'schema_version': RESULT_SCHEMA, 'status': 'partial' if partial else 'ok',
              'partial': partial, 'sources': diagnostics, 'lookups': lookup_evidence, 'matched_rows': matched,
              'group_count': len(records), 'rounding': 'half_even; divisions and means use 34 significant digits'}
    output = query.get('output', {})
    fields(output, (), ('layout', 'key_by'))
    layout = output.get('layout', 'groups')
    require(layout in OUTPUT_LAYOUTS, 'Invalid result layout')
    if layout == 'keyed':
        fields(output, ('layout', 'key_by'))
        key_fields = labels(output['key_by'], groups)
        require(key_fields, 'Keyed output requires key_by')
        indexed = {}
        for record in records:
            key_values = [record['group'][name] for name in key_fields]
            require(all(type(value) in (str, date) and not blank(value) for value in key_values),
                    'Keyed output requires nonblank text or date keys to protect identifier identity')
            key = encode_key([scalar(value) for value in key_values])
            require(key not in indexed, 'Output business key is not unique')
            indexed[key] = {'values': format_values(record['values'], formats)}
        result.update(key_fields=key_fields, by_key=indexed)
    else:
        require('key_by' not in output, 'key_by requires layout keyed')
        result['groups'] = [{'key': {name: scalar(value) for name, value in row['group'].items()},
                             'values': format_values(row['values'], formats), 'row_count': row['row_count']} for row in records]
    scales = {field: str(spec['scale']) for field, spec in formats.items() if 'scale' in spec and decimal_value(spec['scale']) != 1}
    if scales:
        result['display_scales'] = scales
    places = {field: spec['decimals'] for field, spec in formats.items() if 'decimals' in spec and not spec.get('percent')}
    if places:
        result['display_decimals'] = places
    if 'pivot' in query:
        result['pivot'] = render_pivot(rows, query['pivot'], columns, metrics, formats)
    if audit is not None:
        audit.finish(query, result)
    summary = result.get('business_quality', {})
    physical = summary.get('physical_rows', matched)
    excluded = summary.get('excluded_rows', 0)
    unknown = summary.get('filter_unknown_rows', 0) + summary.get('group_unknown_rows', 0)
    if summary:
        require(physical == matched + excluded + unknown and summary['selected_rows'] == matched, 'Source row counts do not reconcile')
        for name in metrics:
            report = result['metric_integrity'][name]
            known = report['valid_rows'] + report['blank_rows'] + report['unavailable_rows']
            uncertain = report['filter_unknown_rows'] - summary['filter_unknown_rows']
            require(0 <= uncertain <= matched - known, 'Metric row counts do not reconcile')
            report['condition_excluded_rows'] = matched - known - uncertain
            if metrics[name][0] == 'count':
                require(controls[name] == report['valid_rows'], 'Count differs from audited operand count')
        require(physical == sum(summary[key] for key in ('blank_rows', 'unknown_rows', 'nonempty_rows')),
                'Source classifications do not reconcile')
    if policy:
        result['amount_policy'] = policy
        result['rounding_totals'] = adjustments
    if summary.get('group_unknown_rows'):
        sums = {}
        for name, allocated in controls.items():
            if metrics[name][0] == 'sum':
                remainder = audit.unallocated_sums.get(name)
                known_values = [v for v in (allocated, remainder) if v is not None]
                sums[name] = {'allocated_amount': scalar(allocated), 'unallocated_amount': scalar(remainder),
                              'all_known_amount': scalar(exact_sum(known_values)) if known_values else None}
        result['group_coverage'] = {'known_group_rows': matched, 'unknown_group_rows': summary['group_unknown_rows'],
                                    'allocation_complete': False, 'sum_metrics': sums}
    reasons = []
    if summary:
        selection = audit.selection
        result['selection_evidence'] = dict(selection, matched_rows_truncated=matched > len(selection['matched_row_examples']))
        physical_metric = any(spec.get('op') in ('sum', 'min', 'max', 'mean') and any(word in str(spec.get('column')) for word in ('数量', '总量', '单价', '用量', '工程量'))
                       for spec in query['aggregates'].values())
        if physical_metric and any(item['unknown_rows'] or item['truncated'] or len(item['values']) > 1 and field not in groups
                            for field, item in selection['measure_units'].items()):
            reasons.append('check_measure_units')
            summary['message'] += '请按计量单位核对明细，单位未知或混用时不得直接合并。'
    if not matched:
        reasons.append('empty_selection')
        if summary:
            summary['message'] += '没有可分配的匹配行，请核对来源范围、筛选条件和缺口，不能推断金额为零。'
    if summary and 'where' in query:
        result['filter_check'] = audit.filters.report(summary, matched)
        if result['filter_check']['status'] == 'unmatched_branch':
            reasons.append('unmatched_filter_branch')
    if matched and summary and any('where' in spec and result['metric_integrity'][name].get('condition_excluded_rows') == matched
                                   for name, spec in query['aggregates'].items()):
        reasons.append('empty_metric_selection')
    counts_all = any(metric.get('op') == 'count' and 'column' not in metric and 'where' not in metric for metric in query['aggregates'].values())
    if summary and counts_all and any(
            spec['op'] in ('sum', 'mean', 'min', 'max') and 'where' not in spec and result['metric_integrity'][name]['valid_rows'] != matched
            for name, spec in query['aggregates'].items()):
        reasons.append('row_count_differs_from_metric')
        summary['message'] += '匹配行数与数值有效行数不同，请核实空白、缺口和表尾说明。'
    if any(source.get('business') for source in diagnostics.values()):
        reasons.append('review_business_semantics')
    cached = sum(source.get('formula_caches_used', 0) for source in diagnostics.values())
    if cached:
        result['formula_cache_summary'] = {'used_cells': cached, 'freshness_verified': False}
        reasons.append('formula_cache_freshness_unverified')
        if summary:
            summary['message'] += '统计使用公式保存值，未核实缓存时效，须复核后重算。'
    if any(source.get('recovered_formula_operands') for source in diagnostics.values()):
        reasons.append('review_recovered_formulas')
        if summary:
            summary['message'] += '已按显式策略推导公式，复核依赖后再使用。'
    for alias, source in diagnostics.items():
        upstream = source.pop('_formula_upstream', {})
        if upstream and alias == query['from']:
            for entry in result.get('metric_integrity', {}).values():
                affected = entry.get('affected_cell_examples', [])
                links = {ref: upstream[ref] for ref in affected if ref in upstream}
                if links:
                    entry['upstream_cell_examples'] = links
        source['workbook_status'] = 'partial' if (source.get('source_status') == 'partial' or source.get('unresolved_other_sheets')
                                                  or source.get('range_status') == 'partial' or source.get('gap_cells')
                                                  or source.get('formula_audit', {}).get('recovered_in_range')) else 'not_fully_checked'
        source['selected_range_status'] = source.get('range_integrity', {}).get('status', 'complete' if source.get('range_status') == 'ok' else 'unverified')
        if source.get('formula_audit', {}).get('recovered_in_range'):
            source['selected_range_status'] = 'unverified'
    result['statistics_status'] = 'partial' if result['partial'] else 'complete'
    if result['partial']:
        reasons.append('partial_result')
    for key in ('key_blank_rows', 'key_unknown_rows', 'required_blank_rows', 'required_unknown_rows',
                'filter_unknown_rows', 'group_unknown_rows'):
        if summary.get(key):
            reasons.append(key)
    if any(source.get('detail_rows', {}).get('mode') == 'report' or source.get('detail_rows', {}).get('unconfirmed_labels')
           for source in diagnostics.values()):
        reasons.append('possible_summary_or_header')
        if summary:
            summary['message'] += '发现疑似汇总行或重复表头，尚未排除，请核对明细范围。'
    if any(source.get('type_errors') for source in diagnostics.values()):
        reasons.append('isolated_type_errors')
        if summary:
            summary['message'] += '已隔离类型异常单元格，请核对来源中的 type_errors。'
    if summary.get('review_required') and not reasons:
        reasons.append('business_quality')
    review = bool(reasons)
    result.update(review_required=review, review_reasons=reasons, safe_for_automatic_handoff=not review)
    if summary:
        summary['review_required'] = review
    result['reconciliation'] = {
        'status': 'unverified' if result['partial'] else 'balanced',
        'scope': 'before_top_n', 'grouped_rows': grouped, 'groups_checked': original_groups,
        'control_totals': checked, 'review_required': review,
    }
    return result
