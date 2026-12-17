"""Validation and typed predicates for the versioned tabular query."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import operator
import re

from tabular_result_input import bare_name, diagnostic_name

QUERY_SCHEMA = 'tabular_compute_v1'
COMPARISONS = dict(eq=operator.eq, ne=operator.ne, lt=operator.lt, le=operator.le,
                   gt=operator.gt, ge=operator.ge)
NUMERIC_TYPES = (int, Decimal)
BLANK_OPERATORS = ('is_blank', 'not_blank')
FILTER_OPERATORS = (*COMPARISONS, 'in', 'not_in', 'contains', 'startswith', *BLANK_OPERATORS)
MAX_LOOKUP_SAMPLES = 10
GROUPED_DECIMAL = re.compile(r'[+-]?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?')


class TypeConversionDiagnosticError(ValueError):
    """A source selection contains one or more invalid typed cells."""

    def __init__(self, diagnostics):
        first = diagnostics['sample_invalid_cells'][0]
        super().__init__(
            f"Sheet {diagnostics['sheet']} at {first['cell']} (row {first['row']}, col {first['column']}): {first['reason']}. "
            f"Found {diagnostics['invalid_cell_count']} invalid cell(s). Check the source formats or use explicitly authorized types cleaning options"
        )
        self.diagnostics = diagnostics


def require(condition, message):
    """Raise a query error with a concise diagnostic."""
    if not condition:
        raise ValueError(message)


def fields(obj, required=(), optional=()):
    """Validate an object's required and supported keys."""
    require(isinstance(obj, dict) and set(required) <= obj.keys() <= set(required) | set(optional),
            'Expected fields ' + ', '.join(required) + '; optional ' + ', '.join(optional))


def labels(value, columns, *, maximum=16):
    """Validate a bounded list of unique existing columns."""
    require(isinstance(value, list) and len(value) <= maximum
            and all(isinstance(item, str) and item in columns for item in value)
            and len(set(value)) == len(value), 'Invalid or duplicate column names')
    return value


def decimal_value(value):
    """Convert a trusted decimal lexeme or typed number without float arithmetic."""
    require(type(value) in (Decimal, int, str), 'Expected an exact decimal value')
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError('Invalid decimal value') from exc
    require(result.is_finite() and len(result.as_tuple().digits) <= 1024
            and abs(result.as_tuple().exponent) <= 1024, 'Decimal exceeds supported precision or exponent')
    return result


def _protect_identifier(token):
    require(not re.fullmatch(r'[+-]?(?:0[0-9]+|[0-9]{16,})', token),
            'Possible text identifier. Keep as text or explicitly declare decimal for a confirmed amount')


def require_metric(value):
    """Report likely identifiers separately from ordinary untyped text."""
    if isinstance(value, str):
        _protect_identifier(value.strip())
    require(type(value) in NUMERIC_TYPES, 'Numeric aggregates require numeric cells or an explicitly declared decimal column')


def metric_number(value):
    """Require explicit decimal typing before treating likely text identifiers as amounts."""
    if isinstance(value, str):
        token = value.strip()
        _protect_identifier(token)
        require(re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?', token),
                'Invalid decimal value')
    return decimal_value(value)


def _business_date(text, period_start):
    """Accept only year-first calendar text and explicitly requested start-of-period dates."""
    if period_start:
        month = re.fullmatch(r'([0-9]{4})(?:年([0-9]{1,2})月|[-/]([0-9]{1,2}))', text)
        if month:
            return date(int(month[1]), int(month[2] or month[3]), 1)
        quarter = re.fullmatch(r'([0-9]{4})(?:年(?:第)?([一二三四1-4])季度|[- ]?[Qq]([1-4]))', text)
        if quarter:
            digit = (quarter[2] or quarter[3]).translate(str.maketrans('一二三四', '1234'))
            return date(int(quarter[1]), 3 * int(digit) - 2, 1)
    stamp = re.fullmatch(r'([0-9]{4})([-/年])([0-9]{1,2})([-/月])([0-9]{1,2})(日?)'
                         r'(?:[ T]([0-9]{1,2}):([0-9]{2})(?::([0-9]{2})(?:\.[0-9]{1,6})?)?)?', text)
    require(stamp and stamp[2] + stamp[4] + stamp[6] in ('--', '//', '年月日'), 'Expected a year-first calendar date')
    if stamp[7]:
        require(int(stamp[7]) < 24 and int(stamp[8]) < 60 and int(stamp[9] or 0) < 60, 'Invalid clock time')
    return date(int(stamp[1]), int(stamp[3]), int(stamp[5]))


def _amount_text(value, options):
    """Parse declared accounting conventions without scaling numeric cells."""
    token = value
    negative = options.get('allow_parentheses') and token.startswith('(') and token.endswith(')')
    if negative:
        token = token[1:-1]
    if 'strip_prefix' in options:
        token = token.removeprefix(options['strip_prefix'])
    percent = options.get('allow_percent') and token.endswith(('%', '％'))
    if percent:
        token = token[:-1]
    if options.get('allow_thousands') and ',' in token:
        require(GROUPED_DECIMAL.fullmatch(token) is not None, 'Invalid thousands grouping')
        token = token.replace(',', '')
    require(not negative or not token.lstrip().startswith(('+', '-')), 'Conflicting accounting signs')
    require('_' not in token, 'Invalid decimal value')
    number = decimal_value(token)
    if negative:
        number = number.copy_negate()
    if percent:
        sign, digits, exponent = number.as_tuple()
        number = decimal_value(Decimal((sign, digits, exponent - 2)))
    return number, token != value


def as_date(value, epoch):
    """Convert exact Excel serials or ISO date text using the declared epoch."""
    if type(value) is date:
        return value
    if isinstance(value, str):
        require(re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value) is not None,
                'Expected ISO date YYYY-MM-DD')
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise ValueError('Invalid calendar date. Use a valid YYYY-MM-DD value') from None
    serial = decimal_value(value)
    require(epoch in ('1900', '1904'), 'Invalid date serial or unknown workbook epoch')
    if epoch == '1904':
        origin = date(1904, 1, 1)
        require(0 <= serial < (date.max - origin).days + 1, 'Invalid 1904 date serial')
        return origin + timedelta(days=int(serial))
    require(1 <= serial < 2958466, 'Invalid 1900 date serial')
    days = int(serial)
    require(days != 60, 'Excel serial 60 is not a real calendar date')
    return date(1899, 12, 31) + timedelta(days=days - int(days > 60))


def blank(value):
    """Blank cells and empty saved text are treated as blank."""
    return value is None or value == ''


def type_name(kind):
    """Resolve a declared type independently of any source cleaning options."""
    return kind['type'] if isinstance(kind, dict) else kind


def convert(value, kind, epoch, format_hint=None, *, cleaning=None):
    """Normalize a reader-provided scalar using an explicit column type."""
    if blank(value):
        return None
    name = type_name(kind)
    options = kind if isinstance(kind, dict) else {}
    if name == 'decimal':
        if not isinstance(value, str):
            return decimal_value(value)
        number, changed = _amount_text(value, options)
        if changed and cleaning is not None:
            cleaning['cleaned_decimal_cells'] += 1
        return number
    if name == 'date':
        if isinstance(value, str) and options:
            return _business_date(value, options.get('period_start', False))
        return as_date(value, epoch)
    if name == 'boolean':
        require(type(value) is bool, 'Expected a boolean cell')
    if name == 'text':
        if isinstance(value, str):
            if not options.get('trim'):
                return value
            trimmed = value.strip()
            if trimmed != value and cleaning is not None:
                cleaning['trimmed_text_cells'] += 1
            return trimmed or None
        width = options.get('zero_pad')
        if width is None and isinstance(format_hint, str) and re.fullmatch(r'0{2,64}', format_hint):
            width = len(format_hint)
        require(type(width) is int and 1 <= width <= 64, 'Numeric identifier requires explicit zero_pad or a saved zero mask')
        number = decimal_value(value)
        require(0 <= number < 10 ** width and number == number.to_integral_value(),
                'Identifier is outside its declared zero-pad width')
        return str(int(number)).zfill(width)
    return value


class HeaderSelectionError(ValueError):
    """Expose a physical coordinate suggestion without guessing the intended header."""

    def __init__(self, area, first, value):
        super().__init__(f'Header rows must be fully inside the selected region {area}. '
                         f'Use header_rows={first} or header_row_count=1 if the selection starts with a single header.')
        self.diagnostics = {'reason_code': 'header_outside_selected_range', 'selected_range': area,
                            'provided_header_rows': value, 'first_selected_row': first, 'suggested_header_rows': first}


def normalize_query(query):
    """Resolve explicit relative header counts before selecting either calculation engine."""
    require(isinstance(query, dict) and isinstance(query.get('sources'), dict), 'Expected calculation sources')
    require('types' not in query, 'Place types inside the corresponding source, e.g. sources.f.types for alias f, not at the query root')
    if 'formulas' in query:
        policy = query.pop('formulas')
        require(policy in ('cached', 'verified', 'recover_safe', 'reject'), 'Invalid formula policy')
        for source in query['sources'].values():
            require(isinstance(source, dict) and 'formulas' not in source, 'Conflicting formula policy')
            source['formulas'] = policy
    for source in query['sources'].values():
        require(isinstance(source, dict), 'Expected a source object')
        area = source.get('range')
        match = re.fullmatch(r'[A-Za-z]{1,3}([1-9][0-9]{0,6}):[A-Za-z]{1,3}([1-9][0-9]{0,6})', str(area))
        if 'header_row_count' in source:
            require('header_rows' not in source and match, 'Use either header_row_count with an A1 range or physical header_rows')
            count = source.pop('header_row_count')
            require(type(count) is int and 1 <= count <= 64, 'header_row_count must be an integer from 1 to 64')
            first, last = map(int, match.groups())
            require(first+count-1 <= last, 'header_row_count exceeds selection')
            source['header_rows'] = first if count == 1 else f'{first}:{first+count-1}'
        value = source.get('header_rows')
        if match and re.fullmatch(r'[1-9][0-9]{0,6}(:[1-9][0-9]{0,6})?', str(value)):
            first, last = map(int, match.groups())
            rows = list(map(int, str(value).split(':')))
            if not first <= rows[0] <= rows[-1] <= last:
                raise HeaderSelectionError(area, first, value)
    joins = query.get('lookups')
    if isinstance(joins, list) and joins and all(isinstance(j, dict) and j.get('cardinality') == 'one_to_one'
                                              and isinstance(j.get('compare'), dict) for j in joins):
        for join in joins:
            join.setdefault('select', {})
        if set(query) <= {'schema_version', 'sources', 'from', 'lookups', 'streaming', 'quality'}:
            query['aggregates'] = {'笔数': {'op': 'count'}}
    return query


def read_source_spec(spec):
    """Validate provider-independent source options."""
    fields(spec, ('file', 'sheet', 'range', 'header_rows'), ('types', 'formulas', 'sha256'))
    bare_name(spec['file'])
    require(all(isinstance(spec[name], str) and spec[name] for name in ('sheet', 'range')), 'Source sheet and range are required')
    require(type(spec['header_rows']) in (str, int)
            and bool(re.fullmatch(r'[1-9][0-9]{0,6}(:[1-9][0-9]{0,6})?', str(spec['header_rows']))),
            'header_rows must identify physical worksheet rows, e.g. 1 or "2:3"')
    require(spec.get('formulas', 'cached') in ('cached', 'reject', 'verified', 'recover_safe'), 'Invalid saved-formula policy')
    if 'sha256' in spec:
        require(isinstance(spec['sha256'], str) and re.fullmatch('[0-9a-f]{64}', spec['sha256']), 'Invalid source SHA-256')
    types = spec.get('types', {})
    require(isinstance(types, dict), 'Source types must be an object')
    for kind in types.values():
        if not isinstance(kind, dict):
            require(kind in ('text', 'decimal', 'date', 'boolean'), 'Unsupported declared column type')
        elif kind.get('type') in ('amount', 'identifier', 'period'):
            from tabular_units import validate_kind
            validate_kind(kind)
        elif kind.get('type') == 'text':
            fields(kind, ('type',), ('trim', 'zero_pad'))
            require(type(kind.get('trim', False)) is bool, 'Text trim must be a boolean')
            if 'zero_pad' in kind:
                require(type(kind['zero_pad']) is int and 1 <= kind['zero_pad'] <= 64,
                        'Text zero_pad must be an integer in 1..64')
        elif kind.get('type') == 'date':
            fields(kind, ('type',), ('period_start',))
            require(type(kind.get('period_start', False)) is bool, 'Date period_start must be a boolean')
        elif kind.get('type') == 'decimal':
            fields(kind, ('type',), ('allow_thousands', 'strip_prefix', 'allow_parentheses', 'allow_percent'))
            for flag in ('allow_parentheses', 'allow_percent'):
                require(type(kind.get(flag, False)) is bool, 'Decimal cleaning flags must be boolean')
            require(type(kind.get('allow_thousands', False)) is bool, 'Decimal allow_thousands must be a boolean')
            if 'strip_prefix' in kind:
                prefix = kind['strip_prefix']
                require(isinstance(prefix, str) and 1 <= len(prefix) <= 8, 'Decimal strip_prefix must be a string of 1..8 characters')
        else:
            raise ValueError('Source type options require type "text", "date" or "decimal"')


def column_names(schema):
    """Resolve only unique header names; physical column IDs always work."""
    paths = {}
    for item in schema['columns']:
        parts = [str(token['value']) for token in item['path'] if not blank(token['value'])]
        paths[item['column']] = ' / '.join(parts)
    physical = {'col:' + column for column in paths}
    unique = {path for path in paths.values() if path and list(paths.values()).count(path) == 1} - physical
    return {column: path if path in unique else 'col:' + column for column, path in paths.items()}


class ObjectFrame:
    """Store typed cell records and their physical source row numbers."""

    def __init__(self, columns, index, records, *, cleaning_applied=None):
        self.columns = tuple(columns)
        self.index = tuple(index)
        self._records = records
        self.cleaning_applied = cleaning_applied or {}

    @property
    def size(self):
        return len(self.columns) * len(self.index)

    def to_dict(self, orient):
        require(orient == 'records', 'Only records orientation is supported')
        return [record.copy() for record in self._records]


TOTAL_LABELS = frozenset(('合计', '总计', '小计', '汇总', '累计', '本页合计', '本月合计', '本年累计',
                          '本期合计', '本月累计', '全行合计', '全辖合计', '全省合计', '集团合计'))


SECTION_LABEL = re.compile(r'.{0,72}(?:小计|合计(?:金额)?|总计|汇总|累计)(?:[（(][^()（）]{1,12}[）)])?[：:]?')


def marker_kind(value, confirmed=()):
    """Separate known totals from unconfirmed business-specific suffixes."""
    if not isinstance(value, str):
        return None
    label = value.strip()
    if label in TOTAL_LABELS or label in confirmed:
        return 'total_rows'
    if SECTION_LABEL.fullmatch(label):
        return 'possible_section_rows'
    return None


def detail_rows(rows, names, query, gaps, evidence):
    """Recognize exact labels and full header repeats before scalar conversions."""
    policy = query.get('detail_policy', {})
    if 'detail_policy' in query:
        fields(policy, ('column', 'mode'), ('confirmed_labels',))
        labels([policy['column']], names.values())
        require(policy['mode'] in ('report', 'exclude'), 'Expected report or exclude for detail_policy')
    confirmed = policy.get('confirmed_labels', [])
    require(isinstance(confirmed, list) and len(confirmed) <= 128
            and all(isinstance(item, str) and item == item.strip() and marker_kind(item) for item in confirmed)
            and len(set(confirmed)) == len(confirmed), 'Expected unique exact summary labels in confirmed_labels')
    confirmed = set(confirmed)
    marker = policy.get('column', next(iter(names.values())))
    index = list(names.values()).index(marker)
    letter = list(names)[index]
    mode = policy.get('mode', 'report')
    for number, cells in rows:
        uncertain = gaps.get(number, {})
        label = cells[index][0]
        if letter in uncertain and mode == 'exclude':
            raise ValueError('Cannot determine total label at ' + letter + str(number))
        reason = marker_kind(label, confirmed)
        if (len(names) > 1 and not uncertain
              and all(isinstance(cell[0], str) and cell[0].strip() == name for name, cell in zip(names.values(), cells))):
            reason = 'repeated_header_rows'
        if reason:
            report = evidence.setdefault('detail_rows', {'mode': mode, 'column': marker, 'excluded_rows': 0, 'examples': []})
            report[reason] = report.get(reason, 0) + 1
            if len(report['examples']) < 8:
                report['examples'].append({'row': number, 'reason': reason})
            if reason == 'possible_section_rows':
                report['unconfirmed_labels'] = True
                examples = report.setdefault('possible_section_labels', [])
                if label.strip() not in examples:
                    if len(examples) < 8:
                        examples.append(label.strip())
                    else:
                        report['labels_truncated'] = True
            if reason == 'total_rows' and label.strip() in confirmed:
                report['confirmed_section_rows'] = report.get('confirmed_section_rows', 0) + 1
            if reason == 'possible_section_rows':
                report['retained_section_rows'] = report.get('retained_section_rows', 0) + 1
            elif mode == 'exclude':
                report['excluded_rows'] += 1
                gaps.pop(number, None)
                continue
        yield number, cells


def prepare_frame(schema, rows, spec, epoch, *, query=None, gaps=None, evidence=None):
    """Store values from validated readers without type inference."""
    names = column_names(schema)
    declared = spec.get('types', {})
    labels(list(declared), names.values())
    records = []
    physical_rows = []
    cleaning = {'trimmed_text_cells': 0, 'cleaned_decimal_cells': 0}
    invalid_cell_count = 0
    samples = []
    isolate = query is not None and query.get('type_errors') == 'isolate'
    if query is not None:
        require(query.get('type_errors', 'reject') in ('reject', 'isolate'), 'Invalid type_errors')
        rows = detail_rows(rows, names, query, gaps, evidence)
    for row_number, cells in rows:
        physical_rows.append(row_number)
        record = {}
        for physical, (value, hint) in zip(names, cells):
            name = names[physical]
            kind = declared.get(name)
            try:
                record[name] = convert(value, kind, epoch, hint, cleaning=cleaning)
            except (ValueError, OverflowError) as exc:
                invalid_cell_count += 1
                if isolate:
                    gaps.setdefault(row_number, {})[physical] = 'invalid_type'
                    report = evidence.setdefault('type_errors', {'count': 0, 'cells': []})
                    report['count'] += 1
                    if len(report['cells']) < 8:
                        report['cells'].append(physical + str(row_number))
                if len(samples) < MAX_LOOKUP_SAMPLES:
                    # convert() uses fixed validation messages, never the original cell value.
                    reason = str(exc) if isinstance(exc, ValueError) else 'Value exceeds supported range'
                    samples.append({'cell': f'{physical}{row_number}', 'row': row_number, 'column': physical,
                                    'column_name': diagnostic_name(name), 'declared_type': type_name(kind), 'reason': reason})
                record[name] = None  # Keep scanning to count every invalid cell before rejecting the frame.
        require(len(record) == len(names), 'Incomplete source row')
        records.append(record)
    if invalid_cell_count and not isolate:
        raise TypeConversionDiagnosticError({'sheet': diagnostic_name(spec['sheet']), 'invalid_cell_count': invalid_cell_count,
                                             'sample_invalid_cells': samples, 'sample_truncated': invalid_cell_count > len(samples)})
    return ObjectFrame(names.values(), physical_rows, records, cleaning_applied=cleaning if any(cleaning.values()) else None)


def operand(value, column_type):
    """Interpret predicate constants using the declared column type."""
    column_type = type_name(column_type)
    if column_type in ('amount', 'decimal'):
        return decimal_value(value)
    if column_type in ('period', 'date'):
        require(isinstance(value, str), 'Date comparisons require ISO date text')
        return as_date(value, None)
    return value


def comparable(left, right):
    """Permit exact comparisons of integers and decimals without conflating booleans."""
    return type(left) is type(right) or (type(left) in NUMERIC_TYPES and type(right) in NUMERIC_TYPES)


def prepare_condition(node, columns, *, column_types=None, depth=0, path='where'):
    """Compile a bounded AND/OR predicate to evaluate for each matched row."""
    require(isinstance(node, dict), f'{path} must be a JSON object. Supply a predicate or an and/or group')
    require(depth <= 8, f'{path} exceeds the filter nesting limit of eight levels. Flatten the and/or groups')
    if set(node) in ({'and'}, {'or'}):
        op, children = next(iter(node.items()))
        group_path = f'{path}.{op}'
        require(isinstance(children, list), f'{group_path} must be a JSON list of predicate objects')
        require(1 <= len(children) <= 16, f'{group_path} must contain 1..16 predicates')
        predicates = [prepare_condition(child, columns, column_types=column_types, depth=depth + 1, path=f'{group_path}[{position}]')
                      for position, child in enumerate(children)]
        combine = all if op == 'and' else any
        return lambda row: combine(predicate(row) for predicate in predicates)

    require('column' in node, f'{path}.column is required. Supply a source column name')
    require('op' in node, f'{path}.op is required. Supply a supported filter operator')
    fields(node, ('column', 'op'), ('value',))
    column, op = node['column'], node['op']
    require(isinstance(column, str) and column in columns, f'{path}.column must name an existing column. Check source headers')
    require(op in FILTER_OPERATORS, f'{path}.op is unsupported. Use one of: {", ".join(FILTER_OPERATORS)}')
    if op in BLANK_OPERATORS:
        require('value' not in node, f'{path}.value is not used by blank predicates. Omit it')
        return lambda row: blank(row[column]) == (op == 'is_blank')
    require('value' in node, f'{path}.value is required for {op}. Supply the comparison value')
    value = node['value']
    column_type = column_types.get(column) if column_types else None
    if op in ('in', 'not_in'):
        require(isinstance(value, list) and 1 <= len(value) <= 1000, 'Membership requires 1..1000 values')
        values = [operand(item, column_type) for item in value]
        return lambda row: not blank(row[column]) and (
            any(comparable(row[column], item) and row[column] == item for item in values) == (op == 'in'))
    if op in ('contains', 'startswith'):
        require(isinstance(value, str), 'Text predicates require a text value')
        match = (lambda item: value in item) if op == 'contains' else (lambda item: item.startswith(value))
        return lambda row: isinstance(row[column], str) and match(row[column])

    right = operand(value, column_type)

    def compare(row):
        left = row[column]
        return not blank(left) and comparable(left, right) and COMPARISONS[op](left, right)

    return compare
