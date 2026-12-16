# SPDX-License-Identifier: MIT
"""Fill a native workbook from one paired ET snapshot without staging a JSON file."""
import json
from pathlib import Path
import sys

from _artifact_runtime.archive_delivery import editing, validate_delivery_output, validate_input_path
from _artifact_runtime.controlled_cleanup import _unique_object
from stdlib_xlsx import Workbook, address
from xlsx_ai_notice import NOTICE_TEXT, normalize_options, require_delivery_notice
from xlsx_content_guard import ContentError, options
from xlsx_delivery import finish_delivery, unused_output, write_failure
from xlsx_et_batch import read_source
from xlsx_tabular import column_name
from xlsx_workflow_runtime import snapshot


def _plan():
    raw = sys.stdin.buffer.read(65537)
    if not raw or len(raw) > 65536:
        raise ValueError('Supply a JSON mapping up to 64 KiB: sheet, target, key, columns')
    plan = json.loads(raw, object_pairs_hook=_unique_object)
    fields = {'sheet', 'target', 'key', 'target_key', 'columns', 'mode', 'overwrite', 'unmatched', 'template_sha256'}
    if not isinstance(plan, dict) or set(plan) - fields:
        raise ValueError('Invalid ET edit mapping fields')
    columns = plan.get('columns')
    if not isinstance(columns, dict) or not columns:
        raise ValueError('columns must map source headers to target headers')
    names = [plan.get(k) for k in ('sheet', 'target', 'key')] + list(columns) + list(columns.values())
    target_key = plan.get('target_key', plan.get('key'))
    if any(not isinstance(n, str) or not n.strip() or len(n) > 255 for n in [*names, target_key]):
        raise ValueError('Expected sheet, target, key and nonblank column names')
    if target_key in columns.values() or plan['key'] in columns or len(set(columns.values())) != len(columns):
        raise ValueError('Map distinct non-key columns only')
    if plan.get('mode', 'match') not in ('match', 'fill_rows') or plan.get('overwrite', 'blank_only') not in ('blank_only', 'replace_values'):
        raise ValueError('Invalid edit mode or overwrite policy')
    if plan.get('unmatched', 'error') not in ('keep', 'error'):
        raise ValueError('Invalid unmatched policy')
    if plan.get('mode') == 'fill_rows' and ('overwrite' in plan or 'unmatched' in plan):
        raise ValueError('fill_rows only accepts empty templates')
    return plan


def _rows(book, sheet, required):
    if sheet not in book.cells:
        raise ValueError('Unknown worksheet: ' + sheet)
    headers = {}
    rows = {}
    for ref, cell in book.cells[sheet].items():
        value = cell.get('value')
        if cell.get('formula') is None and (value is None or value == NOTICE_TEXT or isinstance(value, str) and not value.strip()):
            continue
        row, col = address(ref)
        if row == 1:
            if isinstance(value, str) and value in required:
                if value in headers or cell.get('formula') is not None:
                    raise ValueError('Duplicate or calculated header: ' + value)
                headers[value] = col
        else:
            rows.setdefault(row, {})[col] = cell
    if set(headers) != required:
        raise ValueError('Missing required header in row 1 of ' + sheet)
    return headers, rows


def _index(rows, key_column):
    index = {}
    for row in sorted(rows):
        cell = rows[row].get(key_column, {})
        value = cell.get('value')
        if value is None or cell.get('formula') is not None or cell.get('type') == 'e':
            raise ContentError('missing_key', 'Expected a literal identifier at row ' + str(row))
        key = (type(value), value)
        if key in index:
            raise ContentError('duplicate_key', 'Duplicate identifier at row ' + str(row))
        index[key] = row
    return index


def _patch(source, book, plan):
    key = plan['key']
    target_key = plan.get('target_key', key)
    mapping = plan['columns']
    src, rows = _rows(source, plan['sheet'], {key, *mapping})
    dst, existing = _rows(book, plan['target'], {target_key, *mapping.values()})
    origins = _index(rows, src[key])
    filling = plan.get('mode') == 'fill_rows'
    if filling:
        if existing:
            raise ContentError('template_not_empty', 'fill_rows requires a header-only target sheet')
        targets = {item: row for row, item in enumerate(origins, 2)}
        mapping = {key: target_key, **mapping}
    else:
        targets = _index(existing, dst[target_key])
    matched = targets.keys() & origins.keys()
    metrics = dict(source_data_rows=len(origins), matched_rows=len(matched), unmatched_target_rows=len(targets) - len(matched),
                   unused_source_rows=len(origins) - len(matched))
    if not matched:
        raise ContentError('no_matching_rows', 'No matching identifiers. Check key types or use fill_rows for a header-only template', metrics)
    if metrics['unmatched_target_rows'] and plan.get('unmatched') != 'keep':
        raise ContentError('unmatched_target_rows', 'Some target identifiers have no matching source', metrics)
    writes = {}
    for item, row in targets.items():
        if item not in matched:
            continue
        for name, dest in mapping.items():
            cell = rows[origins[item]].get(src[name])
            if cell is None or cell.get('value') is None:
                raise ContentError('missing_source_value', 'Missing mapped value in ET row ' + str(origins[item]), metrics)
            ref = column_name(dst[dest]) + str(row)
            previous = book.cells[plan['target']].get(ref, {})
            if previous.get('value') == NOTICE_TEXT:
                raise ContentError('protected_notice', 'Cannot overwrite AI notice at ' + ref, metrics)
            if previous.get('formula') is not None:
                raise ContentError('protected_formula', 'Cannot overwrite target formula at ' + ref, metrics)
            if previous.get('value') not in (None, '') and plan.get('overwrite') != 'replace_values':
                raise ContentError('target_not_blank', 'Target already populated at ' + ref, metrics)
            if source.date1904 != book.date1904 and cell.get('numeric_interpretation', {}).get('kind') in ('date', 'date_time', 'fictional_date'):
                raise ValueError('Date systems differ; mapped date would change')
            writes[ref] = {'value': cell['value']}
    return writes, metrics


def run_edit(args):
    """Pin input versions and use the same native writer and archive as normal edits."""
    if args.continue_edit is not None and args.output is None:
        template, expected = args.continue_edit
        output = template
    elif args.edit is not None and args.output is not None:
        template, output, expected = args.edit, args.output, None
        unused_output(output, [template, args.from_et_edit])
    else:
        raise ValueError('--from-et-edit requires --edit TEMPLATE --output COPY or --continue-edit FILE SHA256')
    if args.legacy_exit or args.allow_clear or args.allow_empty_data or args.preserve_caches or args.header_rows not in (None, 1):
        raise ValueError('ET edits require one header row, data, recalculation and strict delivery')
    for name in (template, output):
        validate_delivery_output(name)
        if not name.lower().endswith('.xlsx'):
            raise ValueError('ET edits support native XLSX templates only')
    validate_input_path(Path(template))
    require_delivery_notice(output, normalize_options(args.ai_notice, args.ai_notice_cell))
    plan = _plan()
    source, digest = read_source(args, args.from_et_edit)
    with editing(template, output, expected):
        raw, prior = snapshot(template)
        if (expected is not None and prior != expected) or plan.get('template_sha256', prior) != prior:
            raise ValueError('Template SHA-256 mismatch')
        book = Workbook.from_bytes(raw, template)
        writes, metrics = _patch(source, book, plan)
        book.patch({'sheets': [{'name': plan['target'], 'cells': writes}]})
        book.content_policy = dict(options(args), header_rows=1, require_data=True)
        book.mapped_content = True
        calculation = book.calculate()
        if calculation['status'] != 'calculated_subset':
            raise ContentError('calculation_incomplete', 'Cannot verify recalculated template formulas', metrics)

        def verify(candidate, _notice):
            for ref, entry in writes.items():
                actual = candidate.cells[plan['target']].get(ref, {})
                value = actual.get('value')
                if actual.get('formula') is not None or type(value) is not type(entry['value']) or value != entry['value']:
                    raise ContentError('content_mismatch', 'Mapped ET value mismatch at ' + ref, metrics)
            for name, original in ((args.from_et_edit, digest), (template, prior)):
                if snapshot(name)[1] != original:
                    raise ContentError('input_changed', 'Input changed before publication', metrics)

        try:
            published = book._save_for_delivery(output, ai_notice=args.ai_notice, ai_notice_cell=args.ai_notice_cell, verify_content=verify)
        except (OSError, ValueError, RuntimeError) as exc:
            if getattr(exc, 'publication', None) is None:
                raise
            return 1, write_failure(exc, output), args.verbose
        summary = book.publication['content_summary']
        summary.update(metrics)
        transfer = dict(metrics, sha256=digest, template_sha256=prior, source_status=source.wps_source_status,
                        schema=source.wps_input_schema, cached_formulas_unverified=sum('formula' in c for cells in source.cells.values() for c in cells.values()))
        result = dict(book.publication, status=calculation['status'], output=output, sha256=published, task_status='no_intermediates',
                      ai_notice=book.ai_notice_result, et_transfer=transfer)
        finish_delivery(result, output, [template, args.from_et_edit])
        return 0, result, args.verbose
