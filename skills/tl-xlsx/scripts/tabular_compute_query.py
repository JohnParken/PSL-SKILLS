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


def convert(value, kind, epoch, format_hint=None):
    """Normalize a reader-provided scalar using an explicit column type."""
    if blank(value):
        return None
    if kind == 'decimal':
        return decimal_value(value)
    if kind == 'date':
        return as_date(value, epoch)
    if kind == 'boolean':
        require(type(value) is bool, 'Expected a boolean cell')
    if kind == 'text' or isinstance(kind, dict):
        if isinstance(value, str):
            return value
        width = kind.get('zero_pad') if isinstance(kind, dict) else None
        if width is None and isinstance(format_hint, str) and re.fullmatch(r'0{2,64}', format_hint):
            width = len(format_hint)
        require(type(width) is int and 1 <= width <= 64, 'Numeric identifier requires explicit zero_pad or a saved zero mask')
        number = decimal_value(value)
        require(0 <= number < 10 ** width and number == number.to_integral_value(),
                'Identifier is outside its declared zero-pad width')
        return str(int(number)).zfill(width)
    return value


def read_source_spec(spec):
    """Validate provider-independent source options."""
    fields(spec, ('file', 'sheet', 'range', 'header_rows'), ('types', 'formulas', 'sha256'))
    bare_name(spec['file'])
    require(all(isinstance(spec[name], str) and spec[name] for name in ('sheet', 'range')), 'Source sheet and range are required')
    require(type(spec['header_rows']) in (str, int)
            and bool(re.fullmatch(r'[1-9][0-9]{0,6}(:[1-9][0-9]{0,6})?', str(spec['header_rows']))),
            'header_rows must identify physical worksheet rows, e.g. 1 or "2:3"')
    require(spec.get('formulas', 'cached') in ('cached', 'reject'), 'Invalid saved-formula policy')
    if 'sha256' in spec:
        require(isinstance(spec['sha256'], str) and re.fullmatch('[0-9a-f]{64}', spec['sha256']), 'Invalid source SHA-256')
    types = spec.get('types', {})
    require(isinstance(types, dict), 'Source types must be an object')
    for kind in types.values():
        if isinstance(kind, dict):
            fields(kind, ('type', 'zero_pad'))
            require(kind['type'] == 'text' and type(kind['zero_pad']) is int and 1 <= kind['zero_pad'] <= 64,
                    'Text zero_pad must be an integer in 1..64')
        else:
            require(kind in ('text', 'decimal', 'date', 'boolean'), 'Unsupported declared column type')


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

    def __init__(self, columns, index, records):
        self.columns = tuple(columns)
        self.index = tuple(index)
        self._records = records

    @property
    def size(self):
        return len(self.columns) * len(self.index)

    def to_dict(self, orient):
        require(orient == 'records', 'Only records orientation is supported')
        return [record.copy() for record in self._records]


def prepare_frame(schema, rows, spec, epoch):
    """Store values from validated readers without type inference."""
    names = column_names(schema)
    declared = spec.get('types', {})
    labels(list(declared), names.values())
    records = []
    physical_rows = []
    for row_number, cells in rows:
        physical_rows.append(row_number)
        record = {}
        for physical, (value, hint) in zip(names, cells):
            name = names[physical]
            try:
                record[name] = convert(value, declared.get(name), epoch, hint)
            except (ValueError, OverflowError) as exc:
                column = 0
                for letter in physical:
                    column = column * 26 + ord(letter) - ord('A') + 1
                raise ValueError(f'Sheet {diagnostic_name(spec["sheet"])} at row {row_number - 1}, col {column - 1}: {exc}') from None
        require(len(record) == len(names), 'Incomplete source row')
        records.append(record)
    return ObjectFrame(names.values(), physical_rows, records)


def operand(value, column_type):
    """Interpret predicate constants using the declared column type."""
    if column_type == 'decimal':
        return decimal_value(value)
    if column_type == 'date':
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
