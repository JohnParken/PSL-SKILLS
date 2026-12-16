# SPDX-License-Identifier: MIT
"""Compare duplicate stored cells without inferring formulas or evaluating formatting."""
from decimal import Decimal
import hashlib
import json


def _digest(value):
    return hashlib.sha256(json.dumps(value, default=str, sort_keys=True, ensure_ascii=False).encode()).digest()


def signature(cell):
    """Keep a small comparable identity even outside a parse-time page."""
    formula = cell.get('formula')
    cache = cell.get('cache_status', 'not_applicable')
    kind = cell['type']
    if kind == 'blank' and not formula:
        return ('style' if cell.get('style_only_record') else 'blank', None, None, cache)
    if formula and (not (formula.get('text') or formula.get('tokens_hex')) or formula.get('truncated')):
        cache = 'opaque_' + cache
    value = cell.get('value')
    if cell.get('text_truncated'):
        cache = 'opaque_' + cache
    if kind == 'number' and isinstance(value, Decimal) and value.is_finite():
        # Compare exact stored amounts without rounding to the active decimal context.
        sign, digits, exponent = value.as_tuple()
        length = len(digits)
        while length and digits[length - 1] == 0:
            length -= 1
        value = (sign, digits[:length], exponent + len(digits) - length) if length else 0
    return ('formula_' + kind if formula else kind, _digest(value), _digest(formula) if formula else None, cache)


def choose(previous, current):
    """Return action, replace and whether the business value remains ambiguous."""
    if previous == current and not previous[3].startswith('opaque_'):
        return 'duplicate_identical', False, False
    blank = ('style', 'blank')
    if previous[0] in blank and current[0] in blank:
        return 'duplicate_identical', False, False
    if previous[0] in blank or current[0] in blank:
        replace = previous[0] in blank
        style = (previous if replace else current)[0] == 'style'
        return ('duplicate_style_only' if style else 'duplicate_blank_candidate'), replace, not style
    if previous[2] and previous[2] == current[2] and {previous[3], current[3]} == {'missing', 'unverified'}:
        return 'duplicate_formula_cache_recovered', previous[3] == 'missing', False
    return 'duplicate_conflict', False, True


def _candidate(cell):
    value = cell.get('value')
    sample = {'type': cell['type'], 'value': value}
    if isinstance(value, str) and len(value) > 256:
        sample.update(value=value[:256], truncated=True)
    if 'formula' in cell:
        sample['formula_sha256'] = _digest(cell['formula']).hex()
    return sample


def keep_evidence(first, second, replace):
    """Retain a bounded second candidate in the full cell record, never as an extra row."""
    selected = second if replace else first
    other = first if replace else second
    alternatives = first.get('duplicate_candidates', [])
    if len(alternatives) < 3:
        alternatives.append(_candidate(other))
    else:
        selected['duplicate_candidates_truncated'] = True
    selected['duplicate_candidates'] = alternatives


def store_cell(context, ref, item):
    """Record the final cache state only once even if the source repeats a cell."""
    cells = context.cells
    gaps = context.text_reader.value_gaps
    if ref in cells:
        old = cells.get(ref)
        previous = signature(old) if old is not None else cells.signatures[ref]
        action, replace, uncertain = choose(previous, signature(item))
        context.report.add('duplicate_cell_ignored' if not replace else 'duplicate_cell_recovered',
                           sheet=context.sheet_name, cell=ref, decision=action)
        gaps.note(action, context.sheet_name, ref)
        if uncertain:
            gaps.mark(context.sheet_name, 'duplicate_cell_ignored', ref)
            if old is not None:
                keep_evidence(old, item, replace)
        if not replace:
            return
    if item.get('cache_status') == 'missing':
        context.missing_caches[ref] = True
    else:
        context.missing_caches.pop(ref, None)
    cells[ref] = item
