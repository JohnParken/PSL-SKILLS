"""Validate calculation handoffs and plan keyed WPS table updates."""
import json
from heapq import nsmallest

from tabular_result_input import bare_name, diagnostic_name, encode_key, load_result
from wps_table_view import canonical_body_table_entries

OPERATION_FIELDS = ('operation', 'op', 'type')


def _field_names(names):
    shown = [diagnostic_name(name) for name in nsmallest(8, names, key=diagnostic_name)]
    if len(names) > len(shown):
        shown.append(f'{len(names) - len(shown)} more')
    return '[' + ', '.join(shown) + ']'


def _check_fill_aliases(operation):
    conflicts = [key for key in OPERATION_FIELDS if key in operation and operation[key] != 'fill_table_by_key']
    if conflicts:
        raise ValueError(f'Conflicting keyed-fill operation fields: {_field_names(conflicts)}. Keep only one operation selector')


def edit_operation_type(operation):
    """Validate an edit object and read its operation name."""
    if not isinstance(operation, dict):
        raise ValueError('Each edit operation must be an object')
    if any(operation.get(key) == 'fill_table_by_key' for key in OPERATION_FIELDS):
        _check_fill_aliases(operation)
    return operation.get('operation') or operation.get('op') or operation.get('type')


def edit_cell_coordinates(operation):
    """Use the same zero-based cell coordinates for planning and execution."""
    row, col = operation.get('row', 0), operation.get('col', 0)
    if isinstance(row, (bool, float)) or isinstance(col, (bool, float)):
        raise ValueError('Cell coordinates must be integers')
    return int(row), int(col)


def keyed_result_files(operations):
    """Identify protected calculation inputs before building a candidate."""
    if not isinstance(operations, list):
        raise ValueError('Edit operations must be a list of objects')
    return list(dict.fromkeys(bare_name(item.get('result_file'))
                              for item in operations if edit_operation_type(item) == 'fill_table_by_key'))


def _path(value, name):
    if (not isinstance(value, list) or not value
            or not all(isinstance(item, str) and item.strip() for item in value)):
        raise ValueError(name + ' must be a nonempty array of header labels')
    return tuple(item.strip() for item in value)


def _table_rows(table):
    rows = table.get('rows') if isinstance(table, dict) else None
    if not isinstance(rows, list):
        raise ValueError('Selected table has no structured rows')
    return rows


def _row_cells(row):
    cells = row.get('cells') if isinstance(row, dict) else row
    if not isinstance(cells, list):
        raise ValueError('Selected table contains a malformed row')
    return cells


def _grid_columns(table):
    columns = table.get('grid_columns')
    if type(columns) is int and columns > 0:
        return columns
    bounds = table.get('cell_boundaries_twips')
    if table.get('merge_geometry_status') == 'explicit_grid_recovered' and isinstance(bounds, list) and bounds:
        return len(bounds)
    raise ValueError('Selected table has no certified grid; keyed fill is unsafe')


def _grid_cell(table, row, column):
    cells = _row_cells(row)
    matches = []
    for physical_column, cell in enumerate(cells):
        if isinstance(cell, dict) and type(cell.get('column')) is int:
            start = cell['column']
            span = cell.get('grid_span', 1)
        elif table.get('merge_geometry_status') == 'explicit_grid_recovered':
            start = physical_column
            span = 1
        else:
            raise ValueError('A cell lacks a certified grid coordinate')
        if type(span) is not int or span < 1:
            raise ValueError('A cell has an invalid grid span')
        if start <= column < start + span:
            matches.append((physical_column, cell, start, span))
    if len(matches) > 1:
        raise ValueError('A logical column resolves to multiple physical cells')
    return matches[0] if matches else None


def _merge_spans(table):
    merges = table.get('merges')
    if not isinstance(merges, list):
        return
    for span in merges:
        if (isinstance(span, list) and len(span) == 4
                and all(type(value) is int for value in span)):
            yield span


def _merge_anchor(table, row_index, column):
    for top, left, bottom, right in _merge_spans(table):
        if top <= row_index <= bottom and left <= column <= right:
            return top, left
    return None


def _header_label(table, row_index, column, rows, anchors, editor):
    anchor = _merge_anchor(table, row_index, column)
    if anchor is not None:
        row_index, column = anchor
    found = _grid_cell(table, rows[row_index], column)
    if found is None:
        return None
    physical, cell, *_ = found
    identity = (row_index, physical)
    if isinstance(cell, dict) and cell.get('v_merge') == 'continue':
        identity = anchors.get(cell.get('merge_anchor_id'))
        if identity is None:
            raise ValueError('Vertical header merge has no certified header anchor')
    return identity, editor[identity[0]][identity[1]].strip()


def _header_columns(table, rows, header_rows, grid_columns, editor):
    anchors = {}
    header_set = set(header_rows)
    if not header_set.issuperset(table.get('header_rows', [])):
        raise ValueError('header_rows must include every repeating header row')
    for top, _, bottom, _ in _merge_spans(table):
        if any((row in header_set) != (top in header_set) for row in range(top, bottom + 1)):
            raise ValueError('Vertical merge crosses the header and data boundary')
    for row_index in header_rows:
        for physical, cell in enumerate(_row_cells(rows[row_index])):
            if isinstance(cell, dict) and cell.get('id'):
                anchors[cell['id']] = (row_index, physical)
    for index, row in enumerate(rows):
        if index not in header_set and any(isinstance(cell, dict) and cell.get('v_merge') == 'continue'
                                           and cell.get('merge_anchor_id') in anchors for cell in _row_cells(row)):
            raise ValueError('Vertical merge crosses the header and data boundary')
    result = {}
    for column in range(grid_columns):
        seen, path = set(), []
        for row_index in header_rows:
            label = _header_label(table, row_index, column, rows, anchors, editor)
            if label is not None and label[0] not in seen:
                seen.add(label[0])
                if label[1]:
                    path.append(label[1])
        result.setdefault(tuple(path), []).append(column)
    return result


def _resolve_header(mapping, path, field, table_index):
    columns = mapping.get(path, [])
    if len(columns) != 1:
        reason = 'missing' if not columns else 'ambiguous'
        raise ValueError(
            f'{field} is {reason} at table_index {table_index}. Use read_wps.py --tables-only --table-index {table_index} '
            'to check the exact multi-level header path and 0-based header_rows'
        )
    return columns[0]


def _same_scalar(left, right):
    return type(left) is type(right) and left == right


def _cell_value(value):
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    if type(value) in (int, bool):
        return json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    raise ValueError('Calculation value is not a supported scalar')


def _assert_unmerged(table, row_index, column, found, purpose, table_index):
    physical, cell, _, span = found
    if span != 1 or _merge_anchor(table, row_index, column) is not None:
        raise ValueError(f'{purpose} cell at table_index {table_index}, row {row_index}, col {physical} is merged. Stop automatic fill')
    if isinstance(cell, dict) and (cell.get('v_merge') is not None
                                   or cell.get('legacy_h_merge_raw') is not None
                                   or cell.get('horizontal_merge') is not None
                                   or cell.get('vertical_merge') is not None):
        raise ValueError(f'{purpose} cell at table_index {table_index}, row {row_index}, col {physical} is merged. Stop automatic fill')
    return physical


def _scoped_records(result, key_fields, fixed_values):
    selected = {}
    ignored = 0
    for encoded, record in result['by_key'].items():
        key_values = json.loads(encoded)
        indexed = dict(zip(key_fields, key_values))
        if any(not _same_scalar(indexed[name], value) for name, value in fixed_values.items()):
            ignored += 1
            continue
        selected[encoded] = record
    return selected, ignored


def plan_fill_table_by_key(original, editor_tables, operation):
    """Resolve a complete handoff to physical cell updates without writing."""
    if not isinstance(operation, dict):
        raise ValueError('fill_table_by_key operation must be an object')
    allowed = {'type', 'op', 'operation', 'table_index', 'header_rows', 'row_key_columns', 'fixed_key_values',
               'columns', 'result_file', 'expected_result_sha256'}
    unknown = set(operation) - allowed
    if unknown:
        raise ValueError(f'Unknown keyed-fill operation fields: {_field_names(unknown)}. Remove the extra fields')
    _check_fill_aliases(operation)
    table_index = operation.get('table_index')
    if type(table_index) is not int or table_index < 0:
        raise ValueError('table_index must be a nonnegative zero-based integer')
    header_rows = operation.get('header_rows')
    rows_key_map = operation.get('row_key_columns')
    fixed_values = operation.get('fixed_key_values', {})
    columns = operation.get('columns')
    if (not isinstance(header_rows, list) or not header_rows
            or any(type(index) is not int or index < 0 for index in header_rows)
            or header_rows != sorted(set(header_rows))):
        raise ValueError('header_rows must be unique increasing zero-based row indexes')
    if not isinstance(rows_key_map, dict) or not rows_key_map:
        raise ValueError('row_key_columns must map result key fields to header paths')
    if not isinstance(fixed_values, dict):
        raise ValueError('fixed_key_values must be an object')
    if not isinstance(columns, list) or not columns or len(columns) > 256:
        raise ValueError('columns must contain between 1 and 256 metric mappings')
    if not isinstance(operation.get('result_file'), str):
        raise ValueError('result_file must be a bare task filename')
    result = load_result(operation['result_file'], operation.get('expected_result_sha256'))
    key_fields = result['key_fields']
    mapped, required = rows_key_map.keys() | fixed_values.keys(), set(key_fields)
    missing, extra = required - mapped, mapped - required
    if missing or extra:
        raise ValueError(
            f'row_key_columns / fixed_key_values at table_index {table_index}: missing={_field_names(missing)}, '
            f'extra={_field_names(extra)}. Map each result key_fields entry once'
        )
    duplicate = rows_key_map.keys() & fixed_values.keys()
    if duplicate:
        raise ValueError(f'A result key field cannot be both row-derived and fixed: {_field_names(duplicate)}. Keep it in one mapping')
    normalized_key_paths = {
        name: _path(path, 'row_key_columns[' + diagnostic_name(name) + ']')
        for name, path in rows_key_map.items()
    }
    normalized_columns = []
    seen_header = set()
    for index, item in enumerate(columns):
        if not isinstance(item, dict) or set(item) != {'header', 'metric', 'use'}:
            raise ValueError('Each columns entry requires exactly header, metric and use')
        header = _path(item.get('header'), 'columns[].header')
        metric = item.get('metric')
        use = item.get('use')
        if not isinstance(metric, str) or not metric or use not in ('raw', 'display'):
            raise ValueError('Each metric mapping requires metric and use=raw/display')
        if header in seen_header:
            raise ValueError('Duplicate target header mapping')
        seen_header.add(header)
        normalized_columns.append((index, header, metric, use))

    entries, unresolved = canonical_body_table_entries(original)
    if unresolved:
        raise ValueError('Top-level body table index is unresolved')
    if table_index >= len(entries):
        raise ValueError(f'Table index {table_index} is outside 0..{len(entries) - 1}')
    source_index, table = entries[table_index]
    if source_index >= len(editor_tables):
        raise ValueError('Selected table is not available to the edit interface')
    if table.get('status', 'ok') != 'ok':
        raise ValueError(f'Selected table at table_index {table_index} is partial. Stop automatic fill and report the table coverage gap')
    if table.get('grid_complete') is False or (table.get('merge_geometry_status') == 'unknown'):
        raise ValueError('Selected table grid or merge geometry is unresolved')
    grid_columns = _grid_columns(table)
    rows = _table_rows(table)
    if any(index >= len(rows) for index in header_rows):
        raise ValueError('header_rows contains a row outside the selected table')
    edit_rows = editor_tables[source_index]
    if len(edit_rows) != len(rows) or any(len(edit) != len(_row_cells(row)) for edit, row in zip(edit_rows, rows)):
        raise ValueError('Selected table row coordinates do not match the edit interface')
    header_map = _header_columns(table, rows, header_rows, grid_columns, edit_rows)
    key_columns = {
        name: _resolve_header(header_map, path, f'row_key_columns[{diagnostic_name(name)}]', table_index)
        for name, path in normalized_key_paths.items()
    }
    metric_columns = [(_resolve_header(header_map, header, f'columns[{index}].header', table_index), metric, use)
                      for index, header, metric, use in normalized_columns]
    selected_grid_columns = list(key_columns.values()) + [item[0] for item in metric_columns]
    if len(selected_grid_columns) != len(set(selected_grid_columns)):
        raise ValueError('Key and metric mappings resolve to the same table column')

    scoped_records, ignored_records = _scoped_records(result, key_fields, fixed_values)
    if not scoped_records:
        raise ValueError('No calculation records match fixed_key_values')
    matched_keys = set()
    updates = []
    header_set = set(header_rows)
    document_keys = set()
    for row_index, row in enumerate(rows):
        if row_index in header_set:
            continue
        row_key = dict(fixed_values)
        target_cells = {}
        for name, column in key_columns.items():
            found = _grid_cell(table, row, column)
            if found is None:
                raise ValueError(f'Missing key target at table_index {table_index}, row {row_index}, grid col {column}')
            physical = _assert_unmerged(table, row_index, column, found, 'Key', table_index)
            if physical >= len(edit_rows[row_index]):
                raise ValueError(f'Key cell is missing at table_index {table_index}, row {row_index}, col {physical}')
            row_key[name] = edit_rows[row_index][physical]
        encoded = encode_key([row_key[name] for name in key_fields])
        if encoded in document_keys:
            raise ValueError(f'Duplicate document business key in row {row_index}')
        document_keys.add(encoded)
        record = scoped_records.get(encoded)
        if record is None:
            raise ValueError(f'Unmatched document business key in row {row_index}')
        matched_keys.add(encoded)
        for column, metric, use in metric_columns:
            found = _grid_cell(table, row, column)
            if found is None:
                raise ValueError(f'Missing metric target at table_index {table_index}, row {row_index}, grid col {column}')
            physical = _assert_unmerged(table, row_index, column, found, 'Metric', table_index)
            if physical >= len(edit_rows[row_index]):
                raise ValueError(f'Metric cell is missing at table_index {table_index}, row {row_index}, col {physical}')
            values = record.get('values', {})
            if metric not in values:
                raise ValueError(f'Missing calculation metric at table_index {table_index}, row {row_index}, col {physical}. Check columns[].metric')
            metric_value = values[metric]
            if use not in metric_value:
                raise ValueError(f'Missing calculation value at table_index {table_index}, row {row_index}, col {physical}. Check columns[].use')
            updates.append({
                'operation': 'update_cell', 'table_index': source_index,
                'row': row_index, 'col': physical,
                'text': _cell_value(metric_value[use]),
            })
    unmatched_records = set(scoped_records) - matched_keys
    if unmatched_records:
        raise ValueError(f'{len(unmatched_records)} scoped calculation key(s) have no table row')
    if not updates:
        raise ValueError('The selected table contains no metric targets')
    return updates


def prepare_edit_operations(original, editor_tables, operations):
    """Yield updates in batch order so each fill uses the current in-memory edits."""
    if not isinstance(operations, list):
        raise ValueError('Edit operations must be a list')
    entries, unresolved = canonical_body_table_entries(original)
    occupied = set()
    for operation in operations:
        op_type = edit_operation_type(operation)
        if unresolved and op_type in ('update_cell', 'fill_table_by_key'):
            raise ValueError('Top-level body table index is unresolved')
        if op_type == 'fill_table_by_key':
            updates = plan_fill_table_by_key(original, editor_tables, operation)
            for update in updates:
                target = (update['table_index'], update['row'], update['col'])
                if target in occupied:
                    raise ValueError('Multiple edit operations target the same table cell')
                occupied.add(target)
                yield update
        elif op_type == 'update_cell':
            index = operation.get('table_index', 0)
            if type(index) is not int:
                raise ValueError('table_index must be a 0-based integer')
            if index < 0 or index >= len(entries):
                raise ValueError(f'Table index {index} is outside 0..{len(entries) - 1}')
            source_index = entries[index][0]
            row, col = edit_cell_coordinates(operation)
            target = (source_index, row, col)
            if target in occupied:
                raise ValueError('Multiple edit operations target the same table cell')
            occupied.add(target)
            yield {**operation, 'operation': 'update_cell', 'table_index': source_index, 'row': row, 'col': col}
        else:
            yield operation
