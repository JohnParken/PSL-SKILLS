# SPDX-License-Identifier: MIT
"""Bounded business inspection and explicit conversion over the same physical cells."""
from collections import Counter
from contextlib import closing
from datetime import date
import json
import re

from tabular_compute_query import blank, read_source_spec, require
from tabular_period import parse_period
from tabular_units import (ANNOTATION, KEY, NOTE, POWERS, amount, canonical, format_units, identifier,
                           row_unit, scale, validate_base)

EMPTY = (None, None, False)
MEASURES = ('累计', '余额', '发生额', '截至', '本期', '上期', '同比', '环比')
PERIOD_FIELD = re.compile('期间|报告期|所属期|月份|季度|年月|账期|日期|时点')
AMOUNT_FIELD = re.compile('金额|支出|收入|余额|成本|单价|预算|贷款|存款|报价|经费|发生额|数值|规模|总量|敞口')


def _guard_size(bounds):
    top, left, bottom, right = bounds
    require(right-left < 256 and (bottom-top+1)*(right-left+1) <= 200000, 'Business range exceeds 256 columns or 200000 positions')


def _context(rows, first, last, spec):
    from tabular_stream import _letter
    notes = []
    periods = []
    for unit in NOTE.findall(spec['sheet']):
        notes.append(('sheet', canonical(unit)))
    if re.search('单位[：:]', spec['sheet']) and not notes:
        notes.append(('sheet', 'unknown'))
    for number, cells in rows.items():
        standalone = sum(not blank(value) or bool(gap or formula) for value, gap, formula in cells.values()) == 1
        for column, (value, reason, formula) in cells.items():
            ref = _letter(column)+str(number)
            if reason and number < first:
                notes.append((ref, 'unknown'))
            if not isinstance(value, str):
                continue
            if number < first or standalone or number > last and value.strip().startswith(('注：', '注:', '单位：', '单位:')):
                matches = NOTE.findall(value)
                if not matches and re.search('单位[：:]|金额均以', value):
                    notes.append((ref, 'unknown'))
                for unit in matches:
                    notes.append((ref, 'unknown' if formula or reason else canonical(unit)))
                if number < first and not (formula or reason):
                    period = parse_period(value, base=spec.get('_base'))
                    if period and len(periods) < 4:
                        periods.append(dict(cell=ref, **period))
    return notes, periods


def _header(description, name, notes, policy, base):
    tokens = [token for token in description['path'] if not blank(token['value'])]
    labels = [str(token['value']) for token in tokens]
    paths = [ANNOTATION.sub('', label).strip() for label in labels]
    caption = ' / '.join(labels)
    markers = [key for key in MEASURES if key in caption]
    units = [(token['cell'], canonical(unit)) for token in tokens for unit in ANNOTATION.findall(str(token['value']))]
    kind = policy.get('type')
    if kind == 'amount':
        require(not KEY.search(caption), 'Identifier-like field cannot be scaled as money')
    if not kind:
        if KEY.search(caption):
            kind = 'identifier'
        elif PERIOD_FIELD.search(caption) and not (units or AMOUNT_FIELD.search(caption)):
            kind = 'period'
        elif units or AMOUNT_FIELD.search(caption):
            kind = 'amount'
        else:
            kind = 'other'
    if kind == 'amount':
        units += notes
        for token in tokens:
            label = str(token['value'])
            if re.search(r'[（(][^()（）]*(?:元|币|美元|港币|%|‰|美元/吨|英镑)[^()（）]*[）)]', ANNOTATION.sub('', label)):
                units.append((token['cell'], 'unknown'))
    item = dict(column=description['column'], name=name[:128], business_path=[part[:96] for part in paths[:8]],
                source_headers=[token['cell'] for token in tokens[:8]], role=kind, measures=markers,
                counts=Counter(), examples=[], review_required=False)
    if len(paths) > 8 or len(name) > 128 or any(len(part) > 96 for part in paths):
        item.update(header_truncated=True, review_required=True)
    for label in reversed(paths):
        period = parse_period(label, base=base)
        if period:
            item['period'] = period
            if period['review_required']:
                item['review_required'] = True
            break
        if label in ('本期', '上期'):
            item['period'] = label
            break
    return item, units


def _example(item, ref, status, **details):
    if len(item['examples']) < 4:
        item['examples'].append(dict(cell=ref, status=status, **details))


def _key(value, code, policy, item, ref, seen):
    text, flags, gap = identifier(value, code, policy)
    for flag in flags:
        item['counts'][flag] += 1
        _example(item, ref, flag)
    if flags:
        item['review_required'] = True
    if gap:
        return None, gap
    previous, source = seen.setdefault(text, ((type(value), value), ref))
    if source != ref:
        if previous != (type(value), value):
            raise ValueError('Identifier normalization collision at '+source+' and '+ref)
        item['counts']['duplicate'] += 1
        _example(item, ref, 'duplicate', first=source)
        item['review_required'] = True
    if value != text:
        item['counts']['normalized'] += 1
        _example(item, ref, 'normalized')
    item['counts']['identifier'] += 1
    return text, None


def _period(value, policy, item, ref, base):
    period = parse_period(value, base=policy.get('base', base))
    if not period:
        return None, 'blank_period' if blank(value) else 'unrecognized_period'
    item['counts'][period['kind']] += 1
    _example(item, ref, 'period', **period)
    boundary = period[policy.get('boundary', 'end')]
    if period['review_required'] or not boundary:
        return None, 'uncertain_period'
    return date.fromisoformat(boundary), None


def _money(value, code, policy, item, ref, context, row_units, sources):
    number, suffixes, category, gap = amount(value)
    item['counts'][category] += 1
    if gap:
        return None, gap
    formats = format_units(code) if not isinstance(value, str) else set()
    local = [(ref, unit, 'format') for unit in sorted(formats)]
    local += [(ref, unit, 'text') for unit in sorted(suffixes)]
    local += row_units
    units = context | {unit for _, unit, _ in local}
    if not units and 'default_unit' in policy:
        units.add(policy['default_unit'])
        local.append((ref, policy['default_unit'], 'default'))
    for cell, unit, origin in local:
        sources.setdefault((unit, origin), cell)
    if len(units) > 1:
        return None, 'unit_conflict'
    if not units:
        return None, 'unknown_unit'
    unit = next(iter(units))
    if unit not in POWERS:
        if not policy and unit not in ('unknown', 'date_or_time', 'scaled_format', 'unknown_currency'):
            return number, None
        return None, 'incompatible_unit'
    target = policy.get('target_unit', unit)
    if unit != target:
        item['counts']['scaled'] += 1
        _example(item, ref, 'scaled', source_unit=unit, target_unit=target)
    return scale(number, unit, target), None


def _row_units(rows, column, letter, first, bottom):
    result = {}
    for row in range(first, bottom+1):
        value, gap, formula = rows.get(row, {}).get(column, EMPTY)
        unit = 'unknown' if gap or formula else row_unit(value)
        result[row] = [(letter+str(row), unit, 'row_unit')]
    return result


def _column(rows, index, item, units, policy, formats, row_units, spec, first, bottom):
    role = item['role']
    sources = {(unit, 'sheet' if ref == 'sheet' else 'header' if ref in item['source_headers'] else 'note', ref): ref for ref, unit in units}
    context = {unit for _, unit in units}
    seen = {}
    for number in range(first, bottom+1):
        value, gap, formula = rows.get(number, {}).get(index, EMPTY)
        ref = item['column']+str(number)
        code = formats.get((number, index), '')
        if formula and spec.get('_business'):
            item['review_required'] = True
            item['counts']['formula_cache_unverified'] += 1
        if not gap:
            if role == 'identifier':
                value, gap = _key(value, code, policy, item, ref, seen)
            elif role == 'period':
                value, gap = _period(value, policy, item, ref, spec.get('_base'))
            elif role == 'amount':
                value, gap = _money(value, code, policy, item, ref, context, row_units.get(number, []), sources)
            else:
                item['counts']['blank' if blank(value) else 'stored'] += 1
        if gap:
            item['review_required'] = True
            item['counts'][gap] += 1
            _example(item, ref, gap)
        if policy:
            rows.setdefault(number, {})[index] = (None if gap else value, gap, formula)
    unique = sorted({key[0] for key in sources})
    if unique:
        item.update(unit=unique[0] if len(unique) == 1 else None, units=unique,
                    unit_sources=[dict(cell=ref, unit=key[0], source=key[1]) for key, ref in list(sources.items())[:8]],
                    unit_sources_truncated=len(sources) > 8)
        if len(unique) > 1:
            item['review_required'] = True
    if 'target_unit' in policy:
        item['target_unit'] = policy['target_unit']


def _guard_totals(query, rows, names, policies, first, bottom, captions):
    """A sum across snapshots is not a flow. Require a narrower source in ambiguous cases."""
    if bottom <= first:
        return
    sums = {metric.get('column') for metric in query.get('aggregates', {}).values() if isinstance(metric, dict) and metric.get('op') == 'sum'}
    if not any(kind['type'] in ('amount', 'period') for kind in policies.values()):
        return
    for index, name in names.items():
        if name in sums and policies.get(name, {}).get('type') == 'amount':
            require(not re.search('累计|余额|截至|时点|同比|环比', captions[index]), 'Non-additive amount needs a single snapshot or separate reconciliation')
        if not sums or not (PERIOD_FIELD.search(name) or policies.get(name, {}).get('type') == 'period'):
            continue
        for row in range(first, bottom+1):
            value = rows.get(row, {}).get(index, EMPTY)[0]
            if isinstance(value, str) and re.search('累计|截至|年末|月末|同比|环比', value):
                raise ValueError('Non-additive period at row '+str(row)+'. Select one period before summing')


def project(iterator, bounds, spec, evidence, query):
    """Check all physical keys before aggregation so a later collision cannot merge earlier rows."""
    from tabular_stream import _layout, _letter
    _guard_size(bounds)
    _, left, bottom, right = bounds
    letters = [_letter(index) for index in range(left, right+1)]
    rows = {}
    for number, cells in iterator:
        require(not rows or number > next(reversed(rows)), 'Unordered business rows')
        rows[number] = cells
    formats = evidence.pop('_formats', {})
    merges = evidence.get('_merges', [])
    try:
        schema, names, starts, _, _ = _layout(iter(rows.items()), bounds, dict(spec, _include_heading=True), evidence, letters)
    except ValueError as exc:
        if str(exc) not in ('Clipped merge in selection', 'Merge crosses header and data'):
            raise
        from tabular_guidance import selection_error
        raise selection_error(str(exc), spec, bounds, rows, merges, evidence) from exc
    first, last = evidence['header_rows']
    notes, periods = _context(rows, first, last, spec)
    policies = {name: kind for name, kind in spec.get('types', {}).items() if isinstance(kind, dict) and kind.get('type') in ('amount', 'identifier', 'period')}
    mapping = dict(enumerate(names.values(), left))
    captions = {index: ' / '.join(str(token['value']) for token in entry['path'] if not blank(token['value']))
                for index, entry in enumerate(schema['columns'], left)}
    _guard_totals(query, rows, mapping, policies, last+1, bottom, captions)
    fields = [index for index, name in captions.items() if name.split(' / ')[-1].strip() in ('单位', '金额单位')]
    for index, caption in captions.items():
        if caption.split(' / ')[-1].strip() == '计量单位':
            physical = {'个', '床', '台', '辆', '套', '张', '件', '支', '批', '人', '次', '平方米', '公斤', '千克', '吨', '米', '亩', '户', '笔'}
            cells = [values[index] for number, values in rows.items() if number > last and index in values]
            if not cells or any(gap or formula or str(value).strip() not in physical for value, gap, formula in cells):
                fields.append(index)
    require(len(fields) <= 1, 'Ambiguous row unit fields')
    row_units = _row_units(rows, fields[0], _letter(fields[0]), last+1, bottom) if fields else {}
    reports = []
    for index, description in enumerate(schema['columns'], left):
        name = mapping[index]
        policy = policies.get(name, {})
        if not spec.get('_business') and not policy:
            continue
        item, units = _header(description, name, notes, policy, spec.get('_base'))
        if spec.get('_business') and item['role'] == 'amount' and not ANNOTATION.search(captions[index]) and not re.search('金额|收入|余额|单价|发生额|敞口', name):
            values = [cells[index][0] for number, cells in rows.items() if number > last and index in cells and not blank(cells[index][0])]
            if values and all(isinstance(value, str) and amount(value)[2] == 'unrecognized' for value in values):
                item['role'] = 'other'
                units = []
        if item['role'] == 'other' and spec.get('_business'):
            for number, cells in rows.items():
                if number <= last:
                    continue
                value = cells.get(index, EMPTY)[0]
                code = formats.get((number, index), '')
                if not blank(value) and (format_units(code) if not isinstance(value, str) else amount(value)[1]):
                    item['role'] = 'amount'
                    units += notes
                    break
        _column(rows, index, item, units, policy, formats, row_units, spec, last+1, bottom)
        reports.append(item)
    evidence['business'] = dict(columns=reports[:6], columns_truncated=len(reports) > 6, context_units=notes[:8], context_periods=periods, review_required=True)
    remaining = iter((number, rows[number]) for number in sorted(rows) if number > last)
    return remaining, (schema, names, starts, *next(remaining, (None, {}))), reports


def business_page(args, stream_source):
    """Return bounded header paths, value classes and sample coordinates, never raw key values."""
    from tabular_sheet_rows import _range_reference
    require(args.sheet and args.selection and args.header_rows, '--business requires --sheet, --range and --header-rows')
    bounds = _range_reference(args.selection)
    _guard_size(bounds)
    start = args.start if args.start is not None else 0
    limit = args.limit if args.limit is not None else 6
    require(start >= 0 and 1 <= limit <= 6 and (not start or args.expected_sha256), 'Invalid business page or missing digest')
    spec = dict(file=args.business, sheet=args.sheet, range=args.selection, header_rows=args.header_rows)
    if args.expected_sha256 is not None:
        spec['sha256'] = args.expected_sha256
    read_source_spec(spec)
    if args.base_date is not None:
        validate_base(args.base_date)
    spec.update(_business=True, _base=args.base_date)
    with stream_source(spec, bounds) as (iterator, meta):
        with closing(iterator):
            _, _, reports = project(iterator, bounds, spec, meta, {})
    require(start < len(reports), 'Business page beyond selected columns')
    partial = meta.get('source_status') == 'partial' or any(item['review_required'] for item in reports)
    result = dict(schema_version='tabular_business_v1', file=args.business, sheet=args.sheet, range=args.selection,
                  header_rows=meta['header_rows'], sha256=meta['sha256'], status='partial' if partial else 'ok', partial=partial,
                  coverage='selected_range_only', context_units=[dict(cell=ref, unit=unit) for ref, unit in meta['business']['context_units']],
                  context_periods=meta['business']['context_periods'], start=start,
                  column_count=len(reports), items=[], next_arguments=None, review_required=True, safe_for_automatic_handoff=False)
    for item in reports[start:start+limit]:
        result['items'].append(item)
        if len(json.dumps(result, ensure_ascii=False).encode()) > 28000:
            result['items'].pop()
            break
    require(result['items'], 'Business report exceeds page budget')
    offset = start+len(result['items'])
    if offset < len(reports):
        result['next_arguments'] = ['--business', args.business, '--sheet='+args.sheet, '--range', args.selection, '--header-rows', args.header_rows,
                                    '--start', str(offset), '--limit', str(limit), '--expected-sha256', meta['sha256']]
        if args.base_date:
            result['next_arguments'] += ['--base-date', args.base_date]
    return result
