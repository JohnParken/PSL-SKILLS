# SPDX-License-Identifier: MIT
"""Bounded ET projections, numeric filters and exact reports for native delivery."""
from decimal import Decimal, localcontext
from functools import partial
import operator
from types import SimpleNamespace

from stdlib_xlsx import address
from xlsx_et_units import convert_cells, convert_sum_cells
from xlsx_tabular import column_name

OPS = {'=': operator.eq, '!=': operator.ne, '>': operator.gt, '>=': operator.ge,
       '<': operator.lt, '<=': operator.le}
BASE_KEYS = {'sheet', 'columns', 'filters', 'sum', 'group_by', 'target', 'label'}
REPORT_KEYS = {'order_by', 'rank_by', 'rank', 'total', 'totals', 'ratio',
               'formula_columns', 'units'}
REQUEST_KEYS = BASE_KEYS | REPORT_KEYS | {'output'}
_REPORT_TOKEN = object()


def trusted_report_formulas(source):
    """Return formulas only when attached by this module to a projection."""
    if getattr(source, '_report_token', None) is _REPORT_TOKEN:
        return vars(source).get('_report_formulas', {})
    return {}


def _value(row, key):
    return row.get(key, {}).get('value')


def _matches(row, filters):
    for col, compare, target in filters:
        value = _value(row, col)
        if value is None:
            return False
        if type(value) is not type(target):
            raise ValueError('ET filter requires matching types; keep identifiers as strings')
        if not compare(value, target):
            return False
    return True


def _columns(names, headers):
    if (not isinstance(names, list) or not names
            or any(not isinstance(item, str) or item not in headers for item in names)
            or len(set(names)) != len(names)):
        raise ValueError('Expected distinct column names from the first row')
    return [headers[name] for name in names]


def _filters(items, headers):
    if not isinstance(items, list) or len(items) > 16:
        raise ValueError('ET filters must be an array of up to 16 conditions')
    result = []
    for item in items:
        if (not isinstance(item, dict) or set(item) != {'column', 'op', 'value'}
                or item['op'] not in OPS):
            raise ValueError('Expected ET filter column, op, value')
        target = item['value']
        if isinstance(target, int) and not isinstance(target, bool):
            target = Decimal(target)
        if isinstance(target, Decimal) and (
                not target.is_finite() or abs(target.adjusted()) > 1000):
            raise ValueError('Nonfinite or oversized ET filter')
        if not isinstance(target, (Decimal, str, bool)):
            raise ValueError('Invalid ET filter value')
        result.append((_columns([item['column']], headers)[0], OPS[item['op']], target))
    return result


def _table(cells):
    rows = {}
    for ref, cell in cells.items():
        row, col = address(ref)
        if cell['value'] is not None:
            rows.setdefault(row, {})[col] = cell
    headers = {}
    first = rows.pop(1, {})
    for col in sorted(first):
        value = first[col]['value']
        if not isinstance(value, str) or not value.strip() or value in headers:
            raise ValueError('ET queries need unique nonempty text headers in row 1')
        headers[value] = col
    if not headers:
        raise ValueError('Missing ET header row')
    return headers, rows


def _text(value):
    return {'type': 'text', 'value': value}


def _labels(cells):
    result = {}
    for ref, cell in cells.items():
        row, col = address(ref)
        if row == 1:
            result[cell['value']] = col
    return result


def _data_rows(cells):
    rows = {}
    for ref, cell in cells.items():
        row, col = address(ref)
        if row > 1 and cell.get('value') is not None:
            rows.setdefault(row, {})[col] = cell
    return rows


def _order_fields(order_by, labels):
    """Accept legacy multi-key ordering and the bounded custom-order request."""
    if isinstance(order_by, dict):
        items = [order_by]
    elif isinstance(order_by, list):
        items = order_by
    else:
        raise ValueError('order_by must be an object or array')
    parsed = []
    seen_fields = set()
    for item in items:
        allowed = {'field', 'descending', 'custom_order', 'unknown', 'nulls'}
        if not isinstance(item, dict) or set(item) - allowed or 'field' not in item:
            raise ValueError('Expected order_by entries with a field and known options')
        field = item['field']
        descending = item.get('descending', False)
        custom = item.get('custom_order')
        unknown = item.get('unknown', 'reject')
        nulls = item.get('nulls', 'last')
        if (not isinstance(field, str) or field not in labels
                or not isinstance(descending, bool)):
            raise ValueError('order_by fields must name projected labels and descending must be boolean')
        if field in seen_fields:
            raise ValueError('order_by fields must be distinct')
        if unknown not in ('last', 'reject') or nulls not in ('first', 'last'):
            raise ValueError('order_by unknown must be last or reject and nulls must be first or last')
        if custom is not None:
            if (not isinstance(custom, list) or not custom
                    or any(not isinstance(value, (str, Decimal, bool, int))
                           for value in custom)):
                raise ValueError('custom_order must be a nonempty list of distinct scalar values')
            custom = [Decimal(value) if isinstance(value, int)
                      and not isinstance(value, bool) else value for value in custom]
            if len(set(custom)) != len(custom):
                raise ValueError('custom_order values must be distinct')
        elif 'unknown' in item:
            raise ValueError('unknown requires custom_order')
        seen_fields.add(field)
        parsed.append((labels[field], descending, custom, unknown, nulls))
    return parsed


def _sort_rows(rows, ordered, fields):
    for col, descending, custom, unknown, nulls in reversed(fields):
        values = [_value(rows[row], col) for row in ordered]
        present = [value for value in values if value is not None]
        if custom is None:
            types = {type(value) for value in present}
            if (len(types) > 1 or types - {Decimal, str, bool}
                    or any(isinstance(value, Decimal) and not value.is_finite()
                           for value in present)):
                raise ValueError('order_by values must have one consistent scalar type per field')
            nonempty = [row for row in ordered if _value(rows[row], col) is not None]
            nonempty.sort(
                key=lambda row, selected_col=col: _value(rows[row], selected_col),
                reverse=descending)
        else:
            if (len({type(value) for value in custom}) != 1
                    or any(isinstance(value, Decimal) and not value.is_finite()
                           for value in custom)):
                raise ValueError('custom_order values must have one consistent scalar type')
            positions = {value: index for index, value in enumerate(custom)}
            unknown_rows = [row for row in ordered
                            if _value(rows[row], col) is not None
                            and _value(rows[row], col) not in positions]
            if unknown_rows and unknown == 'reject':
                raise ValueError('order_by encountered values outside custom_order')
            for value in present:
                if type(value) is not type(custom[0]):
                    raise ValueError('custom_order values must match the field type')
            known_rows = [row for row in ordered if _value(rows[row], col) in positions]
            known_rows.sort(
                key=lambda row, ranks=positions, column=col: ranks[_value(rows[row], column)], reverse=descending)
            nonempty = known_rows + unknown_rows
        empty = [row for row in ordered if _value(rows[row], col) is None]
        ordered = empty + nonempty if nulls == 'first' else nonempty + empty
    return ordered


def _reorder_cells(cells, rows, ordered):
    result = {ref: cell for ref, cell in cells.items() if address(ref)[0] == 1}
    for out_row, source_row in enumerate(ordered, 2):
        for col, cell in rows[source_row].items():
            result[column_name(col) + str(out_row)] = cell
    cells.clear()
    cells.update(result)


def _report_rows(cells, order_by):
    rows = _data_rows(cells)
    ordered = sorted(rows)
    labels = _labels(cells)
    fields = _order_fields(order_by, labels)
    if fields:
        ordered = _sort_rows(rows, ordered, fields)
        _reorder_cells(cells, rows, ordered)
    return _data_rows(cells), labels


def _numeric_column(rows, labels, field, *, every_row):
    if not isinstance(field, str) or field not in labels:
        raise ValueError('Report fields must name projected labels')
    col = labels[field]
    numbers = []
    for row in rows.values():
        value = _value(row, col)
        if value is None and not every_row:
            continue
        if not isinstance(value, Decimal) or not value.is_finite():
            message = 'Every row needs a numeric value for ratio fields'
            if not every_row:
                message = 'total fields must contain numeric values or blanks'
            raise ValueError(message)
        numbers.append(value)
    if not numbers:
        raise ValueError('Report field must contain numeric values')
    return col, numbers


def _add_rank(cells, rows, labels, field):
    col, values = _numeric_column(rows, labels, field, every_row=True)
    if '排名' in labels:
        raise ValueError('rank_by cannot replace an existing 排名 label')
    ranks = {}
    for index, value in enumerate(sorted(values, reverse=True), 1):
        ranks.setdefault(value, index)
    rank_col = max(labels.values()) + 1
    cells[column_name(rank_col) + '1'] = _text('排名')
    for row_number, row in rows.items():
        rank = ranks[_value(row, col)]
        cells[column_name(rank_col) + str(row_number)] = {
            'type': 'number', 'value': Decimal(rank)}
    labels['排名'] = rank_col
    return _data_rows(cells)


def _add_configured_rank(cells, rows, labels, item):
    required = {'field', 'partition_by', 'descending', 'method', 'label'}
    if not isinstance(item, dict) or set(item) != required:
        raise ValueError('rank requires field, partition_by, descending, method and label')
    field = item['field']
    partition_by = item['partition_by']
    descending = item['descending']
    method = item['method']
    label = item['label']
    if (not isinstance(field, str) or field not in labels
            or not isinstance(partition_by, list)
            or any(not isinstance(name, str) or name not in labels
                   for name in partition_by)
            or len(set(partition_by)) != len(partition_by)
            or not isinstance(descending, bool)
            or method not in ('competition', 'dense', 'ordinal', 'average')
            or not isinstance(label, str) or not label.strip() or label in labels):
        raise ValueError('Invalid rank field, partition, method, direction or label')
    value_col = labels[field]
    groups = {}
    for row_number, row in rows.items():
        value = _value(row, value_col)
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError('Every row needs a numeric rank value')
        key_values = tuple(_value(row, labels[name]) for name in partition_by)
        if any(value is not None and not isinstance(value, (Decimal, str, bool))
               for value in key_values):
            raise ValueError('rank partition fields must contain scalar values or blanks')
        key = tuple((type(value), value) for value in key_values)
        groups.setdefault(key, []).append((row_number, value))
    ranks = {}
    for items in groups.values():
        ordered = sorted(items, key=lambda pair: pair[1], reverse=descending)
        position = 0
        dense_rank = 0
        while position < len(ordered):
            end = position + 1
            while end < len(ordered) and ordered[end][1] == ordered[position][1]:
                end += 1
            dense_rank += 1
            if method == 'competition':
                rank_value = Decimal(position + 1)
            elif method == 'dense':
                rank_value = Decimal(dense_rank)
            elif method == 'average':
                rank_value = Decimal(position + 1 + end) / Decimal(2)
            elif method == 'ordinal':
                rank_value = None
            else:
                raise ValueError('Unsupported rank method')
            for tied_position in range(position, end):
                row_number = ordered[tied_position][0]
                if method == 'ordinal':
                    ranks[row_number] = Decimal(tied_position + 1)
                else:
                    ranks[row_number] = rank_value
            position = end
    rank_col = max(labels.values()) + 1
    cells[column_name(rank_col) + '1'] = _text(label)
    for row_number in rows:
        cell = {'type': 'number', 'value': ranks[row_number]}
        cells[column_name(rank_col) + str(row_number)] = cell
        rows[row_number][rank_col] = cell
    labels[label] = rank_col


def _range(col, rows):
    return f'{column_name(col)}2:{column_name(col)}{max(rows)}'


def _append_formula_column(cells, rows, labels, label, calculate):
    if not isinstance(label, str) or not label.strip() or label in labels:
        raise ValueError('Formula column labels must be distinct nonempty text')
    col = max(labels.values()) + 1
    cells[column_name(col) + '1'] = _text(label)
    formulas = {}
    for row_number, row in rows.items():
        value, expression = calculate(row, row_number)
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError('Report formulas must produce finite numeric values')
        ref = column_name(col) + str(row_number)
        cell = {'type': 'number', 'value': value}
        cells[ref] = cell
        row[col] = cell
        formulas[ref] = expression
    labels[label] = col
    return formulas


def _calculate_formula(left_col, right_col, op, row, row_number):
    left_value = _value(row, left_col)
    right_value = _value(row, right_col)
    if (not isinstance(left_value, Decimal) or not left_value.is_finite()
            or not isinstance(right_value, Decimal) or not right_value.is_finite()):
        raise ValueError('Every formula row needs numeric operands')
    left_ref = f'{column_name(left_col)}{row_number}'
    right_ref = f'{column_name(right_col)}{row_number}'
    with localcontext() as ctx:
        ctx.prec = 28
        if op == 'add':
            value, expression = left_value + right_value, f'{left_ref}+{right_ref}'
        elif op == 'subtract':
            value, expression = left_value - right_value, f'{left_ref}-{right_ref}'
        elif op == 'multiply':
            value, expression = left_value * right_value, f'{left_ref}*{right_ref}'
        elif op == 'divide':
            if right_value == 0:
                raise ValueError('formula column denominator cannot be zero')
            value, expression = left_value / right_value, f'{left_ref}/{right_ref}'
        else:
            if left_value == 0:
                raise ValueError('growth_rate base cannot be zero')
            value = (right_value - left_value) / left_value
            expression = f'({right_ref}-{left_ref})/{left_ref}'
    return value, expression


def _add_formula_columns(cells, rows, labels, items, sheet_cells=None):
    if not isinstance(items, list) or not items:
        raise ValueError('formula_columns must be a nonempty array')
    formulas = {}
    for item in items:
        if not isinstance(item, dict) or item.get('op') not in (
                'add', 'subtract', 'multiply', 'divide', 'growth_rate', 'sheet_sum'):
            raise ValueError('Unsupported formula_columns operation')
        op = item['op']
        if op == 'sheet_sum':
            if set(item) != {'label', 'op', 'sheet', 'field'}:
                raise ValueError('sheet_sum requires label, sheet and field')
            sheet = item['sheet']
            field = item['field']
            if not isinstance(sheet, str) or not isinstance(sheet_cells, dict) or sheet not in sheet_cells:
                raise ValueError('sheet_sum must name a projected report sheet')
            other_cells = sheet_cells[sheet]
            other_labels = _labels(other_cells)
            other_rows = _data_rows(other_cells)
            other_col, values = _numeric_column(
                other_rows, other_labels, field, every_row=False)
            if not other_rows:
                raise ValueError('sheet_sum source has no data rows')
            label = item['label']
            if not isinstance(label, str) or not label.strip() or label in labels:
                raise ValueError('Formula column labels must be distinct nonempty text')
            col = max(labels.values()) + 1
            cells[column_name(col) + '1'] = _text(label)
            with localcontext() as ctx:
                ctx.prec = 2048
                total = sum(values, Decimal(0))
            escaped_sheet = sheet.replace("'", "''")
            ref_range = _range(other_col, other_rows)
            expression = f"SUM('{escaped_sheet}'!{ref_range})"
            for row_number, row in rows.items():
                row_ref = column_name(col) + str(row_number)
                cell = {'type': 'number', 'value': total}
                formulas[row_ref] = expression
                cells[row_ref] = cell
                row[address(row_ref)[1]] = cell
            labels[label] = col
            continue
        if set(item) != {'label', 'op', 'left', 'right'}:
            raise ValueError('Formula columns require label, op, left and right')
        left_field = item['left']
        right_field = item['right']
        if (not isinstance(left_field, str) or left_field not in labels
                or not isinstance(right_field, str) or right_field not in labels):
            raise ValueError('Formula operands must name projected labels')
        left_col = labels[left_field]
        right_col = labels[right_field]

        calculate = partial(_calculate_formula, left_col, right_col, op)
        formulas.update(_append_formula_column(
            cells, rows, labels, item['label'], calculate))
    return formulas


def _sum_cell(rows, col, value):
    """Carry only a uniform, plain decimal mask from the detail column."""
    result = {'type': 'number', 'value': value}
    masks = set()
    for row in rows.values():
        if _value(row, col) is None:
            continue
        cell = row[col]
        mask = cell.get('numeric_interpretation', {}).get('format_code') or cell.get('custom_format_raw')
        if mask not in ('0', '0.00', '#,##0', '#,##0.00'):
            return result
        masks.add(mask)
    if len(masks) == 1:
        result['custom_format_raw'] = masks.pop()
    return result


def _add_totals(cells, rows, labels, fields):
    if (not isinstance(fields, list) or not fields
            or any(not isinstance(field, str) for field in fields)
            or len(set(fields)) != len(fields)):
        raise ValueError('total must be a nonempty array of distinct projected labels')
    if not rows:
        raise ValueError('Cannot add ET totals without data rows')
    footer = max(rows) + 1
    first_col = min(labels.values())
    cells[column_name(first_col) + str(footer)] = _text('合计')
    formula_map = {}
    for field in fields:
        col, numbers = _numeric_column(rows, labels, field, every_row=False)
        if col == first_col:
            raise ValueError('total fields must be nonfirst projected columns')
        with localcontext() as ctx:
            ctx.prec = 2048
            total_value = sum(numbers, Decimal(0))
        ref = column_name(col) + str(footer)
        formula = f'SUM({column_name(col)}2:{column_name(col)}{max(rows)})'
        cells[ref] = _sum_cell(rows, col, total_value)
        formula_map[ref] = formula
    return formula_map


def _add_configured_totals(cells, rows, labels, item):
    if (not isinstance(item, dict) or set(item) != {'label', 'columns'}
            or not isinstance(item['label'], str) or not item['label'].strip()
            or not isinstance(item['columns'], dict) or not item['columns']):
        raise ValueError('totals requires a nonempty label and columns object')
    if not rows:
        raise ValueError('Cannot add ET totals without data rows')
    footer = max(rows) + 1
    first_col = min(labels.values())
    cells[column_name(first_col) + str(footer)] = _text(item['label'])
    formula_map = {}
    for field, config in item['columns'].items():
        if (not isinstance(field, str) or not field.strip()
                or not isinstance(config, dict) or 'op' not in config):
            raise ValueError('Each totals column needs a field and operation')
        op = config['op']
        if op not in ('sum', 'average', 'min', 'max', 'count', 'ratio_of_sums'):
            raise ValueError('Unsupported totals operation')
        if op == 'ratio_of_sums':
            if set(config) != {'op', 'numerator', 'denominator'}:
                raise ValueError('ratio_of_sums requires numerator and denominator')
            if field in labels and labels[field] == first_col:
                raise ValueError('Totals fields cannot replace the row label column')
            if field not in labels:
                col = max(labels.values()) + 1
                cells[column_name(col) + '1'] = _text(field)
                labels[field] = col
            col = labels[field]
            numerator_col, numerator = _numeric_column(
                rows, labels, config['numerator'], every_row=False)
            denominator_col, denominator = _numeric_column(
                rows, labels, config['denominator'], every_row=False)
            denominator_total = sum(denominator, Decimal(0))
            if denominator_total == 0:
                raise ValueError('ratio_of_sums denominator cannot be zero')
            with localcontext() as ctx:
                ctx.prec = 28
                value = sum(numerator, Decimal(0)) / denominator_total
            expression = (f'SUM({_range(numerator_col, rows)})/'
                          f'SUM({_range(denominator_col, rows)})')
        else:
            if set(config) != {'op'}:
                raise ValueError(f'{op} totals accepts only op')
            if field not in labels:
                raise ValueError('Totals fields must name projected labels')
            col = labels[field]
            if op == 'count':
                values = [_value(row, col) for row in rows.values()]
                value = Decimal(sum(item is not None for item in values))
                expression = f'COUNTA({_range(col, rows)})'
            else:
                col, numbers = _numeric_column(rows, labels, field, every_row=False)
                if op == 'sum':
                    with localcontext() as ctx:
                        ctx.prec = 2048
                        value = sum(numbers, Decimal(0))
                    expression = f'SUM({_range(col, rows)})'
                elif op == 'average':
                    with localcontext() as ctx:
                        ctx.prec = 28
                        value = sum(numbers, Decimal(0)) / Decimal(len(numbers))
                    expression = f'AVERAGE({_range(col, rows)})'
                elif op == 'min':
                    value = min(numbers)
                    expression = f'MIN({_range(col, rows)})'
                else:
                    value = max(numbers)
                    expression = f'MAX({_range(col, rows)})'
        if col == first_col:
            raise ValueError('Totals fields cannot replace the row label column')
        ref = column_name(col) + str(footer)
        cells[ref] = _sum_cell(rows, col, value) if op == 'sum' else {'type': 'number', 'value': value}
        formula_map[ref] = expression
    return formula_map


def _ratio_cell(row, row_number, numerator_col, denominator_col, ratio_col):
    top = _value(row, numerator_col)
    bottom = _value(row, denominator_col)
    if bottom == 0:
        raise ValueError('ratio denominator cannot be zero')
    with localcontext() as ctx:
        ctx.prec = 28
        ratio_value = top / bottom
    ref = column_name(ratio_col) + str(row_number)
    formula = (f'{column_name(numerator_col)}{row_number}/'
               f'{column_name(denominator_col)}{row_number}')
    return ref, formula, {'type': 'number', 'value': ratio_value}


def _add_ratio(cells, rows, labels, item):
    if not isinstance(item, dict) or set(item) != {'numerator', 'denominator', 'label'}:
        raise ValueError('ratio requires numerator, denominator and label')
    label = item['label']
    if not isinstance(label, str) or not label.strip() or label in labels:
        raise ValueError('ratio label must be a distinct nonempty projected label')
    num_col = _numeric_column(rows, labels, item['numerator'], every_row=True)[0]
    den_col = _numeric_column(rows, labels, item['denominator'], every_row=True)[0]
    ratio_col = max(labels.values()) + 1
    cells[column_name(ratio_col) + '1'] = _text(label)
    formulas = {}
    for row_number, row in rows.items():
        ref, formula, formula_cell = _ratio_cell(
            row, row_number, num_col, den_col, ratio_col)
        cells[ref] = formula_cell
        formulas[ref] = formula
    return formulas


def _apply_report_operations(cells, request, sheet_cells=None):
    rows, labels = _report_rows(cells, request.get('order_by', []))
    formula_map = {}
    if 'formula_columns' in request:
        formula_map.update(_add_formula_columns(
            cells, rows, labels, request['formula_columns'], sheet_cells))
    if 'rank_by' in request:
        rows = _add_rank(cells, rows, labels, request['rank_by'])
    if 'rank' in request:
        _add_configured_rank(cells, rows, labels, request['rank'])
    if 'total' in request and 'totals' in request:
        raise ValueError('Use either total or totals in one ET report')
    if 'total' in request:
        formula_map.update(_add_totals(cells, rows, labels, request['total']))
    if 'totals' in request:
        formula_map.update(_add_configured_totals(
            cells, rows, labels, request['totals']))
    if 'ratio' in request:
        formula_map.update(_add_ratio(cells, rows, labels, request['ratio']))
    return formula_map


def _projection_options(source, request):
    name = request.get('sheet')
    if name not in source.cells:
        raise ValueError('Specify an exact source sheet for each query')
    headers, source_rows = _table(source.cells[name])
    filters = _filters(request.get('filters', []), headers)
    sum_mode = 'sum' in request
    if ((sum_mode and 'columns' in request)
            or (not sum_mode and ('group_by' in request or 'label' in request))):
        raise ValueError('Select columns or aggregate with sum, group_by and label')
    names = (request.get('group_by', []) if sum_mode
             else request.get('columns', list(headers)))
    cols = [] if sum_mode and names == [] else _columns(names, headers)
    measure = _columns([request['sum']], headers)[0] if sum_mode else None
    labels = list(names)
    if sum_mode:
        label = request.get('label', request['sum'] + '合计')
        if not isinstance(label, str) or not label.strip() or label in labels:
            raise ValueError('Expected a distinct sum label')
        labels.append(label)
    target = request.get('target', name)
    if not isinstance(target, str) or not target:
        raise ValueError('Expected a nonempty target sheet name')
    return SimpleNamespace(source_rows=source_rows, filters=filters, sum_mode=sum_mode,
                           cols=cols, measure=measure, labels=labels, target=target)


def _project_cells(context):
    result = {column_name(index) + '1': _text(label)
              for index, label in enumerate(context.labels, 1)}
    groups = {}
    matched = 0
    with localcontext() as ctx:
        ctx.prec = 2048
        for source_row in sorted(context.source_rows):
            row = context.source_rows[source_row]
            if not _matches(row, context.filters):
                continue
            matched += 1
            if context.sum_mode:
                number = _value(row, context.measure)
                if not isinstance(number, Decimal):
                    raise ValueError('Every selected amount must be numeric')
                key = tuple((type(_value(row, col)), _value(row, col))
                            for col in context.cols)
                if any(value is None for _, value in key):
                    raise ValueError('Missing ET grouping key')
                if key not in groups:
                    groups[key] = [row, Decimal(0)]
                groups[key][1] += number
            else:
                if not any(col in row for col in context.cols):
                    raise ValueError('Projection would silently drop an entire row')
                for out, col in enumerate(context.cols, 1):
                    if col in row:
                        result[column_name(out) + str(matched + 1)] = row[col]
    for index, (row, total) in enumerate(groups.values(), 2):
        for out, col in enumerate(context.cols, 1):
            result[column_name(out) + str(index)] = row[col]
        result[column_name(len(context.cols) + 1) + str(index)] = {
            'type': 'number', 'value': total}
    report = {'source_data_rows': len(context.source_rows), 'matched_rows': matched,
              'output_data_rows': len(groups) if context.sum_mode else matched}
    return result, report


def _project_one(source, request, *, defer_report=False, sheet_cells=None):
    if isinstance(request, dict) and {'row_products', 'aggregates'} & request.keys():
        raise ValueError('Use et_cli.py compute --output-temp with row_products and aggregates, then --from-compute. An ET plan supports one sum per sheet.')
    if not isinstance(request, dict) or set(request) - REQUEST_KEYS:
        raise ValueError('Unknown ET output option')
    if set(request) == {'output'}:
        return source, None
    context = _projection_options(source, request)
    result, report = _project_cells(context)
    if 'units' in request:
        if context.sum_mode:
            convert_sum_cells(result, request['units'], request['sum'], context.labels)
        else:
            convert_cells(result, request['units'])
    formulas = {}
    if not defer_report:
        formulas = _apply_report_operations(result, request, sheet_cells)
    projected = SimpleNamespace(**{
        **vars(source), 'cells': {context.target: result},
        '_report_token': _REPORT_TOKEN,
        '_report_formulas': {context.target: formulas}})
    return projected, report


def _project_many(source, request):
    if set(request) != {'output', 'sheets'}:
        raise ValueError('A multi-sheet ET output accepts only output and sheets')
    items = request['sheets']
    if not isinstance(items, list) or not 1 <= len(items) <= 12:
        raise ValueError('Expected 1 to 12 ET sheet requests')
    output_cells = {}
    output_formulas = {}
    targets = set()
    reports = []
    for item in items:
        if not isinstance(item, dict) or 'output' in item or 'sheets' in item:
            raise ValueError('ET sheet requests cannot nest sheets or output')
        projected, report = _project_one(source, item, defer_report=True)
        if report is None:
            raise ValueError('ET sheet requests must project source data')
        target, cells = next(iter(projected.cells.items()))
        if target.casefold() in targets:
            raise ValueError('ET report target sheet names must be unique')
        targets.add(target.casefold())
        if report['output_data_rows'] == 0:
            raise ValueError('ET report sheet has no data rows')
        output_cells[target] = cells
        reports.append({'target': target, **report})
    base_sheet_cells = {name: dict(cells) for name, cells in output_cells.items()}
    for item, report in zip(items, reports):
        target = report['target']
        output_formulas[target] = _apply_report_operations(
            output_cells[target], item, base_sheet_cells)
    metrics = {
        'source_data_rows': sum(item['source_data_rows'] for item in reports),
        'matched_rows': sum(item['matched_rows'] for item in reports),
        'output_data_rows': sum(item['output_data_rows'] for item in reports),
        'sheet_reports': reports,
    }
    projected = SimpleNamespace(**{
        **vars(source), 'cells': output_cells,
        '_report_token': _REPORT_TOKEN, '_report_formulas': output_formulas})
    return projected, metrics


def project(source, request):
    """Project one or more sheets without mutating input or executing its formulas."""
    if not isinstance(request, dict):
        raise ValueError('ET output request must be an object')
    if 'sheets' in request:
        return _project_many(source, request)
    return _project_one(source, request)
