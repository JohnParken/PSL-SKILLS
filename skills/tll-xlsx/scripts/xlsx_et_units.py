# SPDX-License-Identifier: MIT
"""Bind worksheet headings and exact business values to explicit unit declarations."""
from decimal import Decimal, Inexact, ROUND_HALF_UP, localcontext
import re

from stdlib_xlsx import address
from xlsx_tabular import column_name

FAMILIES = (
    {'元': 1, '百元': 100, '千元': 1000, '万元': 10000, '百万元': 1000000, '亿元': 100000000},
    {'个': 1, '千个': 1000, '万个': 10000, '亿个': 100000000},
    {'人': 1, '千人': 1000, '万人': 10000},
    {'克': 1, '千克': 1000, '吨': 1000000, '万吨': 10000000000},
    {'平方米': 1, '万平方米': 10000, '公顷': 10000},
    {'小数': 10000, '百分比': 100, '千分比': 10, '基点': 1},
    {'秒': 1, '分钟': 60, '小时': 3600},
)
UNITS = {unit for family in FAMILIES for unit in family}


def unit_spec(field, spec):
    """Resolve compatible units. Reject contradictory source and output labels."""
    if not isinstance(spec, dict) or set(spec) - {'from_unit', 'to_unit', 'decimals', 'label', 'rounding'}:
        raise ValueError('Expected from_unit, to_unit and optional label, decimals')
    start, end = spec.get('from_unit'), spec.get('to_unit')
    places = spec.get('decimals')
    if 'rounding' in spec and (spec['rounding'] != 'half_up' or 'decimals' not in spec):
        raise ValueError('Explicit half_up rounding requires decimals')
    if 'decimals' in spec and (type(places) is not int or not 0 <= places <= 12):
        raise ValueError('Unit display precision must be 0..12')
    if not all(isinstance(value, str) and value.strip() for value in (field, start, end)):
        raise ValueError('Unit conversion requires a field and both units')
    family = next((items for items in FAMILIES if start in items and end in items), None)
    if not family:
        raise ValueError('Incompatible or unknown units')
    suffix = re.search(r'[（(]([^（）()]+)[）)]$', field)
    if suffix and suffix[1] in UNITS:
        if suffix[1] != start:
            raise ValueError('Source header contradicts declared unit')
        field = field[:suffix.start()].strip()
    name = spec.get('label', field + '（' + end + '）')
    if not isinstance(name, str) or not name.endswith(('（' + end + '）', '(' + end + ')')) or not name.strip(' （）()'):
        raise ValueError('Converted header must include target unit')
    return name, family[start], family[end], places


def convert_sum_cells(cells, units, source, labels):
    """Match a single measure by source or projected name, verifying original units."""
    target = labels[-1]
    if not isinstance(units, dict) or not ({source, target} & units.keys()):
        return convert_cells(cells, units)
    if source in labels[:-1] and source in units:
        raise ValueError('Ambiguous measure and grouping key for unit conversion')
    if source != target and source in units and target in units:
        raise ValueError('Specify the measure conversion once')
    mapped = dict(units)
    spec = mapped.pop(source if source in mapped else target)
    unit_spec(source, spec)
    if target == spec.get('label'):
        # The explicitly requested final header already includes the destination unit.
        cells[column_name(len(labels)) + '1'] = {'type': 'text', 'value': source}
        mapped[source] = spec
    else:
        mapped[target] = spec
    return convert_cells(cells, mapped)


def convert_cells(cells, units):
    """Convert projected numbers once, reconcile totals and retain exact stored precision."""
    if not isinstance(units, dict) or not 1 <= len(units) <= 64:
        raise ValueError('Expected 1..64 unit conversions by field')
    headers = {}
    columns = {}
    for ref, cell in cells.items():
        row, col = address(ref)
        if row == 1:
            if cell['value'] in headers:
                raise ValueError('Duplicate unit source label')
            headers[cell['value']] = col
        elif cell['value'] is not None:
            columns.setdefault(col, []).append(ref)
    if not units.keys() <= headers.keys():
        raise ValueError('Unknown unit conversion field')
    labels = set(headers)
    for field, spec in units.items():
        name, numerator, denominator, places = unit_spec(field, spec)
        if name != field and name in labels:
            raise ValueError('Unit label already exists')
        labels.add(name)
        col = headers[field]
        cells[column_name(col) + '1'] = {'type': 'text', 'value': name}
        with localcontext() as context:
            context.prec = 4096
            context.traps[Inexact] = True
            before = after = Decimal(0)
            for ref in columns.get(col, []):
                cell = cells[ref]
                value = cell['value']
                if (cell.get('type') != 'number' or not isinstance(value, Decimal) or not value.is_finite()
                        or cell.get('numeric_interpretation', {}).get('kind') in ('date', 'time_of_day', 'date_time', 'duration')):
                    raise ValueError('Expected a numeric amount at ' + ref)
                converted = value * numerator / denominator
                before += value
                after += converted
                if spec.get('rounding') == 'half_up':
                    with localcontext() as rounding:
                        rounding.traps[Inexact] = False
                        converted = converted.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
                if converted and (not -307 <= converted.adjusted() <= 307 or len(converted.normalize().as_tuple().digits) > 15):
                    raise ValueError('Unit conversion exceeds worksheet precision at ' + ref)
                item = {'type': 'number', 'value': converted}
                if places is not None:
                    item['custom_format_raw'] = '0' + ('.' + '0' * places if places else '')
                cells[ref] = item
            if before * numerator != after * denominator:
                raise ValueError('Converted totals do not reconcile')
