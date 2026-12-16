# SPDX-License-Identifier: MIT
"""Check business values in the serialized candidate before publication."""
from collections import Counter
from xlsx_ai_notice import NOTICE_TEXT

OPTIONS = ('require_data', 'header_rows', 'min_data_rows', 'expected_data_rows', 'allow_empty_data', 'allow_clear')


class ContentError(ValueError):
    """Safe failure information shared by runner, workflow and native writer."""

    def __init__(self, reason, message, summary=None):
        super().__init__(message)
        self.receipt = dict(reason_code=reason, business_content_verified=False, business_complete=False,
                            delivery_complete=False, output_written=False, archive_attempted=False,
                            content_summary=summary or {}, recovery_action='inspect_source_and_mapping')


def add_options(parser):
    for name in OPTIONS:
        flag = '--' + name.replace('_', '-')
        if name in ('header_rows', 'min_data_rows', 'expected_data_rows'):
            parser.add_argument(flag, type=int)
        else:
            parser.add_argument(flag, action='store_true')


def options(args):
    return {name: getattr(args, name, None) for name in OPTIONS if getattr(args, name, None) is not None and getattr(args, name) is not False}


def validate(policy):
    if not isinstance(policy, dict) or set(policy) - set(OPTIONS):
        raise ValueError('Invalid business data options')
    for key, value in policy.items():
        if key in ('header_rows', 'min_data_rows', 'expected_data_rows'):
            if type(value) is not int or not int(key == 'min_data_rows') <= value <= 1048576:
                raise ValueError('Invalid header or minimum data row count')
        elif not isinstance(value, bool):
            raise ValueError('Expected boolean business data option')
    if 'expected_data_rows' in policy and policy['expected_data_rows'] < policy.get('min_data_rows', 0):
        raise ValueError('Expected row count below requested minimum')
    if policy.get('allow_empty_data') and (policy.get('require_data') or policy.get('min_data_rows')):
        raise ValueError('Cannot both require data and allow empty data')


def remember(book, sheets, editing):
    """Retain the original index (patch rebuilds it) and union of requested coordinates."""
    if editing and any(not sheet['cells'] for sheet in sheets):
        raise ContentError('empty_patch', 'No edit cells supplied. Check source rows and column mapping')
    if not hasattr(book, 'content_targets'):
        book.content_targets = {}
        book.content_before = book.cells if editing else {}
    for sheet in sheets:
        if editing and hasattr(book, 'content_policy'):
            originals = book.cells.get(sheet['name'], {})
            for ref, entry in sheet['cells'].items():
                original = originals.get(ref.upper(), {})
                if (entry.get('value') == '' and 'formula' not in entry
                        and original.get('value') is None and original.get('formula') is None):
                    entry['value'] = None
        book.content_targets.setdefault(sheet['name'], set()).update(ref.upper() for ref in sheet['cells'])


def _value(cell):
    if not cell:
        return None
    if cell.get('formula') is not None:
        return ('formula', cell['formula'])
    value = cell.get('value')
    if value is None or value == NOTICE_TEXT or (isinstance(value, str) and not value.strip()):
        return None
    return (type(value), value)


def _entries(cells):
    return {ref: val for ref, cell in cells.items() if (val := _value(cell)) is not None}


def _row(ref):
    return int(ref.lstrip('ABCDEFGHIJKLMNOPQRSTUVWXYZ'))


def _headers(entries, policy):
    if 'header_rows' in policy:
        return policy['header_rows']
    default = int(bool(policy.get('require_data') or policy.get('min_data_rows') or policy.get('expected_data_rows')))
    # Scalar results and text notes are valid. Infer only a multi-column text header.
    first = min((_row(ref) for ref in entries), default=0)
    top = [item for ref, item in entries.items() if _row(ref) == first]
    if len(top) == 1 and top[0][0] is str:
        second = [item for ref, item in entries.items() if _row(ref) == first + 1]
        if len(second) >= 2 and all(kind is str for kind, _ in second):
            return first + 1
    return first if len(top) >= 2 and all(kind is str for kind, _ in top) else default


def verify(book, candidate, policy, *, mapped=False):
    """Compare values/formulas, not formula caches. For template writes count only mapped cells."""
    validate(policy)
    targets = book.content_targets
    minimum = policy.get('min_data_rows', 1)
    totals = Counter()
    summary = {'sheets_checked': 0, 'header_only': False}
    for name, cells in book.content_before.items():
        if name not in targets and (name not in candidate.cells or _entries(cells) != _entries(candidate.cells[name])):
            raise ContentError('unexpected_cell_change', 'Non-target sheet changed in ' + name)
    for name, refs in targets.items():
        before = _entries(book.content_before.get(name, {}))
        after = _entries(candidate.cells[name])
        if after != _entries(book.cells[name]):
            raise ContentError('content_mismatch', 'Serialized cells changed in ' + name)
        if any(ref not in refs and before.get(ref) != after.get(ref) for ref in before.keys() | after.keys()):
            raise ContentError('unexpected_cell_change', 'Non-target values or formulas changed in ' + name)
        headers = _headers(after or before, policy)
        retained = set(after) & refs
        cleared = (set(before) - set(after)) & refs
        populated = retained if mapped else after
        rows = {_row(ref) for ref in populated if _row(ref) > headers}
        source_rows = {_row(ref) for ref in before if _row(ref) > headers and (not mapped or ref in refs)}
        counts = dict(source_data_rows=len(source_rows), output_data_rows=len(rows),
                      nonempty_business_cells=sum(_row(ref) > headers for ref in populated),
                      written_cells=len(refs), nonempty_writes=len(retained), blank_writes=len(refs) - len(retained),
                      added_cells=len(retained - before.keys()), cleared_cells=len(cleared),
                      updated_cells=sum(before[ref] != after[ref] for ref in retained & before.keys()))
        if mapped:
            counts['populated_target_rows'] = len(rows)
        totals.update(counts)
        summary.update(totals)
        summary['sheets_checked'] += 1
        summary['header_only'] |= bool(after and not rows and not mapped)
        detail = dict(counts, sheet=name, header_rows=headers, header_only=bool(after and not rows and not mapped))
        authorized_clear = bool(cleared and policy.get('allow_clear'))
        if cleared and not authorized_clear:
            raise ContentError('unapproved_clear', 'Existing values would be cleared. Check missing inputs or authorize --allow-clear', detail)
        if (getattr(book, 'continuing_delivery', False) and not mapped and source_rows - rows
                and not (authorized_clear and policy.get('allow_empty_data'))):
            raise ContentError('lost_business_rows', 'Removing prior data rows requires explicit clear and empty-data authorization', detail)
        if 'expected_data_rows' in policy and len(rows) != policy['expected_data_rows']:
            raise ContentError('row_count_mismatch', 'Unexpected business row count in ' + name, detail)
        if not mapped and not policy.get('allow_clear') and source_rows - rows:
            raise ContentError('lost_business_rows', 'Existing business rows disappeared in ' + name, detail)
        if not retained and refs and not authorized_clear and not policy.get('allow_empty_data'):
            raise ContentError('empty_write', 'No populated target cells. Check source rows and mapping', detail)
        if len(rows) < minimum and not policy.get('allow_empty_data'):
            if not authorized_clear or policy.get('require_data') or policy.get('min_data_rows'):
                raise ContentError('header_only_output' if not rows else 'insufficient_data_rows',
                                   'Insufficient business data rows after headers in sheet ' + name, detail)
        if len(targets) == 1:
            summary.update(sheet=name, header_rows=headers)
    return {'business_content_verified': True, 'content_summary': summary}
