"""Canonical top-level table indexing and compact table-only output."""


_DEFAULT_ROW_LIMIT = 12
_DEFAULT_TABLE_LIMIT = 12
_TABLE_CELL_LIMIT = 256
_TABLE_TEXT_LIMIT = 7000
_CELL_TEXT_LIMIT = 240
_MERGE_LIMIT = 32
_HEADER_LIMIT = 64


def canonical_body_table_entries(result):
    """Return top-level main-body tables in source order with parser indexes."""
    tables = result.get('tables', [])
    if not isinstance(tables, list):
        return [], 'table_collection_unavailable'
    if result.get('format') == 'ms_doc_subset':
        return [], 'canonical_body_table_index_unavailable'
    if result.get('format') == 'rtf':
        blocks = result.get('blocks')
        if not isinstance(blocks, list):
            return ([(index, table) for index, table in enumerate(tables)], None)
        indexes = [block.get('index') for block in blocks if block.get('type') == 'table']
        if (any(type(index) is not int or not 0 <= index < len(tables) for index in indexes)
                or len(indexes) != len(set(indexes))):
            return [], 'canonical_body_table_index_unavailable'
        return [(index, tables[index]) for index in indexes], None
    if result.get('format') == 'ooxml-word':
        entries = []
        for index, table in enumerate(tables):
            if not isinstance(table, dict):
                return [], 'canonical_body_table_index_unavailable'
            if table.get('parent_table_id') is None and table.get('depth', 0) == 0:
                entries.append((index, table))
        return entries, None
    return [], 'canonical_body_table_index_unavailable' if tables else None


def _rows(table):
    rows = table.get('rows', []) if isinstance(table, dict) else []
    if not isinstance(rows, list):
        return []
    return rows


def _cells(row):
    if isinstance(row, dict):
        cells = row.get('cells', [])
        return cells if isinstance(cells, list) else []
    return row if isinstance(row, list) else []


def ooxml_reflow_body(result):
    """Map an ordered OOXML body whose tables can be rebuilt without losing cells."""
    body = result.get('body_blocks')
    tables = result.get('tables', [])
    entries, unresolved = canonical_body_table_entries(result)
    if not isinstance(body, list) or unresolved or len(entries) != len(tables):
        raise ValueError('OOXML table order or nested table structure is unavailable for reflow')
    seen = {}
    for index, table in entries:
        table_id = table.get('id')
        width = table.get('grid_columns')
        rows = _rows(table)
        if (not isinstance(table_id, str) or table_id in seen or table.get('status') != 'ok'
                or not table.get('grid_complete') or type(width) is not int or width <= 0 or not rows):
            raise ValueError('OOXML table layout is unavailable for safe reflow')
        for row in rows:
            cells = _cells(row)
            if (not isinstance(row, dict) or row.get('grid_before') != 0 or row.get('grid_after') != 0
                    or len(cells) != width or any(
                        not isinstance(cell, dict) or cell.get('column') != column or cell.get('grid_span') != 1
                        or cell.get('v_merge') or cell.get('legacy_h_merge_raw') or cell.get('nested_table_ids')
                        or not isinstance(cell.get('text'), str) for column, cell in enumerate(cells))):
                raise ValueError('OOXML reflow requires rectangular unmerged tables without nested content')
        seen[table_id] = index
    paragraphs, order = [], []
    for block in body:
        if block.get('type') == 'paragraph' and isinstance(block.get('text'), str):
            order.append({'type': 'paragraph', 'index': len(paragraphs)})
            paragraphs.append(block['text'])
        elif block.get('type') == 'table' and block.get('table_id') in seen:
            order.append({'type': 'table', 'index': seen.pop(block['table_id'])})
        else:
            raise ValueError('OOXML block cannot be mapped to the editable body')
    if seen:
        raise ValueError('OOXML ordered body does not cover every table')
    return paragraphs, order


def _cell_text(cell):
    if isinstance(cell, dict):
        value = cell.get('text', '')
    else:
        value = cell
    return value if isinstance(value, str) else str(value)


def _grid_columns(table):
    columns = table.get('grid_columns') if isinstance(table, dict) else None
    if type(columns) is int and columns >= 0:
        return columns
    bounds = table.get('cell_boundaries_twips') if isinstance(table, dict) else None
    if (table.get('merge_geometry_status') == 'explicit_grid_recovered'
            and isinstance(bounds, list)):
        return len(bounds)
    return None


def _grid_status(table):
    columns = _grid_columns(table)
    if columns is None:
        return 'unknown'
    if table.get('grid_complete') is False or table.get('status') == 'partial':
        return 'partial'
    if table.get('format') == 'rtf' or table.get('merge_geometry_status') == 'explicit_grid_recovered':
        return 'explicit_complete'
    return 'explicit_complete' if table.get('grid_complete') is True else 'partial'


def edit_indexes(result):
    """Map certified RTF body tables by identity to the editor's canonical order."""
    if (result.get('format') != 'rtf' or result.get('status') != 'ok' or result.get('partial')
            or result.get('current_view_available') is False or not isinstance(result.get('blocks'), list)):
        return {}
    entries, unresolved = canonical_body_table_entries(result)
    if unresolved:
        return {}
    return {id(table): index for index, (_, table) in enumerate(entries)
            if table.get('merge_geometry_status') == 'explicit_grid_recovered'
            and _grid_status(table) == 'explicit_complete' and not table.get('merges')
            and all(len(_cells(row)) == _grid_columns(table) for row in _rows(table))}


def add_edit_target(cell, index, row, column):
    """Offer a guarded batch operation only for short, complete physical values."""
    text = cell.get('text')
    if index is not None and isinstance(text, str) and len(text) <= 128 and not cell.get('text_truncated'):
        cell['edit_target'] = {'operation': 'update_cell', 'table_index': index,
                               'row': row, 'col': column, 'expected_text': text}


def _selected_rows(row_count, header_rows, row_limit):
    known = [index for index in header_rows if type(index) is int and 0 <= index < row_count]
    priority = known[:row_limit]
    if not priority and row_count:
        priority = [0]
    selected = list(priority)
    for index in range(row_count):
        if len(selected) >= row_limit:
            break
        if index not in selected:
            selected.append(index)
    return sorted(selected), known


def _clip_merge_data(value):
    if isinstance(value, list):
        return value[:_MERGE_LIMIT], len(value), max(0, len(value) - _MERGE_LIMIT)
    if not isinstance(value, dict):
        return value, 0, 0
    clipped = dict(value)
    total = 0
    omitted = 0
    for key in ('horizontal', 'vertical'):
        entries = clipped.get(key)
        if isinstance(entries, list):
            total += len(entries)
            clipped[key] = entries[:_MERGE_LIMIT]
            omitted += max(0, len(entries) - _MERGE_LIMIT)
    return clipped, total, omitted


def _table_projection(table, table_index, budget=None, row_limit=_DEFAULT_ROW_LIMIT):
    budget = budget if budget is not None else {'cells': _TABLE_CELL_LIMIT, 'text': _TABLE_TEXT_LIMIT}
    rows = []
    merge_cells = []
    source_rows = _rows(table)
    total_rows = (table.get('row_count') if isinstance(table, dict)
                  and type(table.get('row_count')) is int else len(source_rows))
    header_rows = table.get('header_rows', []) if isinstance(table, dict) else []
    if not isinstance(header_rows, list):
        header_rows = []
    selected_rows, valid_headers = _selected_rows(len(source_rows), header_rows, row_limit)
    shown_header_rows = valid_headers[:_HEADER_LIMIT]
    for row_index in selected_rows:
        row = source_rows[row_index]
        cells = []
        for physical_column, cell in enumerate(_cells(row)):
            if budget['cells'] <= 0:
                continue
            if isinstance(cell, dict):
                grid_column = cell.get('column')
                grid_span = cell.get('grid_span', 1)
                merge = {
                    key: cell[key] for key in (
                        'v_merge', 'horizontal_merge', 'vertical_merge', 'legacy_h_merge_raw'
                    ) if cell.get(key) not in (None, '', False)
                }
                if (type(grid_column) is not int
                        and table.get('merge_geometry_status') == 'explicit_grid_recovered'):
                    grid_column = physical_column
            else:
                grid_column = physical_column if _grid_columns(table) is not None else None
                grid_span = 1
                merge = {}
            if (isinstance(table, dict) and table.get('read_only_binary_group')
                    and isinstance(cell, dict)):
                physical_column = cell.get('index', physical_column)
            if type(grid_column) is not int:
                grid_column = None
            if type(grid_span) is not int or grid_span < 1:
                grid_span = None
            item = {
                'physical_column': physical_column,
                'grid_column': grid_column,
                'text': _cell_text(cell)[:min(_CELL_TEXT_LIMIT, budget['text'])],
            }
            budget['cells'] -= 1
            original_text = _cell_text(cell)
            budget['text'] = max(0, budget['text'] - len(item['text']))
            if len(item['text']) < len(original_text):
                item['text_truncated'] = True
            if grid_span not in (None, 1):
                item['grid_span'] = grid_span
            if merge:
                item['merge'] = merge
                merge_cells.append({
                    'row_index': row_index, 'physical_column': physical_column,
                    'grid_column': grid_column, **merge,
                })
            cells.append(item)
        row_item = {'row_index': row_index, 'cells': cells}
        if isinstance(table, dict) and table.get('read_only_binary_group'):
            row_item['source_row_index'] = row.get('source_row_index', row_index) if isinstance(row, dict) else row_index
        if isinstance(row, dict):
            if 'grid_before' in row:
                row_item['grid_before'] = row['grid_before']
            if 'grid_after' in row:
                row_item['grid_after'] = row['grid_after']
        omitted_cells = len(_cells(row)) - len(cells)
        if omitted_cells:
            row_item['omitted_cells'] = omitted_cells
        rows.append(row_item)
    output = {
        'table_index': table_index,
        'status': table.get('status', 'ok') if isinstance(table, dict) else 'unknown',
        'row_count': total_rows,
        'displayed_row_count': len(rows),
        'omitted_rows': total_rows - len(rows),
        'grid_columns': _grid_columns(table),
        'grid_status': _grid_status(table),
        'header_rows': shown_header_rows,
        'header_rows_omitted': max(0, len(valid_headers) - len(shown_header_rows)),
        'rows': rows,
    }
    if isinstance(table, dict) and isinstance(table.get('merges'), list):
        output['merges'] = table['merges'][:_MERGE_LIMIT]
        merge_count = len(table['merges'])
        merge_omitted = max(0, merge_count - _MERGE_LIMIT)
    elif merge_cells:
        output['merges'] = merge_cells[:_MERGE_LIMIT]
        merge_count = len(merge_cells)
        merge_omitted = max(0, merge_count - _MERGE_LIMIT)
    else:
        output['merges'] = [] if output['grid_status'] == 'explicit_complete' else None
        merge_count = 0
        merge_omitted = 0
    if isinstance(table, dict) and isinstance(table.get('merges'), dict):
        output['merges'], merge_count, merge_omitted = _clip_merge_data(table['merges'])
    if merge_omitted:
        output['merge_count'] = merge_count
        output['merges_truncated'] = merge_omitted
    truncated_cells = sum(bool(cell.get('text_truncated')) for row in rows for cell in row['cells'])
    omitted_cells = sum(row.get('omitted_cells', 0) for row in rows)
    if truncated_cells:
        output['truncated_cell_text_count'] = truncated_cells
    if omitted_cells:
        output['omitted_cell_count'] = omitted_cells
    if output['omitted_rows'] or output['header_rows_omitted'] or truncated_cells or omitted_cells or output.get('merges_truncated'):
        output['preview_truncated'] = True
    if isinstance(table, dict):
        for key in ('grouping_status', 'merge_status', 'merge_geometry_status'):
            value = table.get(key)
            if value not in (None, '', 'ok'):
                output[key] = value
        parent = table.get('parent_table_id')
        if parent is not None:
            output['parent_table_id'] = parent
    return output


def _binary_table_groups(result, budget, row_limit, table_index=None):
    structure = result.get('binary_table_structure', {})
    rows = structure.get('rows', []) if isinstance(structure, dict) else []
    groups = structure.get('tables', []) if isinstance(structure, dict) else []
    if not isinstance(rows, list) or not isinstance(groups, list):
        return [], 'binary_table_grouping_unresolved', None
    if not groups and rows:
        groups = [{'first_row_index': 0, 'row_count': len(rows), 'grouping_status': 'unknown',
                   'horizontal_merges': [], 'vertical_merges': []}]
    projected = []
    group_count = len(groups)
    if table_index is not None:
        if table_index >= group_count:
            return [], 'table_index_out_of_range', group_count
        group_indexes = [table_index]
    else:
        group_indexes = list(range(min(group_count, _DEFAULT_TABLE_LIMIT)))
    for preview_index in group_indexes:
        group = groups[preview_index]
        if not isinstance(group, dict):
            return [], 'binary_table_grouping_unresolved', None
        start = group.get('first_row_index')
        count = group.get('row_count')
        if (type(start) is not int or type(count) is not int or start < 0 or count < 0
                or start + count > len(rows)):
            return [], 'binary_table_grouping_unresolved', None
        output_rows = []
        selected_indexes, _ = _selected_rows(count, [], row_limit)
        for local_index in selected_indexes:
            row = rows[start + local_index]
            cells = _cells(row)
            output_rows.append({
                'row_index': local_index,
                'source_row_index': start + local_index,
                'cells': [{
                    'index': cell.get('index', physical_column) if isinstance(cell, dict) else physical_column,
                    'text': _cell_text(cell),
                } for physical_column, cell in enumerate(cells)],
            })
        raw_item = {
            'read_only_binary_group': True,
            'status': group.get('grouping_status', 'partial'),
            'rows': output_rows, 'row_count': count, 'header_rows': [],
            'merges': {
                'status': group.get('merge_status', 'unknown'),
                'horizontal': group.get('horizontal_merges', []),
                'vertical': group.get('vertical_merges', []),
            },
        }
        item = _table_projection(raw_item, preview_index, budget, row_limit)
        item.update(index_status='read_only_binary_group_index', editable=False)
        projected.append(item)
    return projected, None, group_count


def project_tables(result, table_index=None):
    """Project only canonical top-level body tables, retaining source gaps."""
    status = result.get('status', 'unsupported')
    if status not in ('ok', 'partial'):
        return {
            'schema_version': 'wps_table_view_v1', 'status': status,
            'partial': result.get('partial', False), 'tables': [],
            'diagnostics': result.get('diagnostics', result.get('issues', []))[:20],
        }
    if result.get('format') == 'ms_doc_subset':
        budget = {'cells': _TABLE_CELL_LIMIT, 'text': _TABLE_TEXT_LIMIT}
        binary_tables, unresolved, count = _binary_table_groups(
            result, budget, _DEFAULT_ROW_LIMIT, table_index)
        if unresolved:
            if unresolved == 'table_index_out_of_range':
                return {
                    'schema_version': 'wps_table_view_v1', 'status': 'invalid_argument',
                    'partial': False, 'table_count': count, 'table_index_base': 0, 'tables': [],
                    'diagnostics': [{'code': unresolved,
                                     'message': f'Table index {table_index} is outside 0..{count - 1}.'}],
                }
            return {
                'schema_version': 'wps_table_view_v1', 'status': 'partial', 'partial': True,
                'table_count': None, 'table_index_base': 0, 'tables': [],
                'diagnostics': [{'code': unresolved, 'message': 'Stored physical rows could not be grouped safely.'}],
            }
        omitted_tables = 0 if table_index is not None else count - len(binary_tables)
        return {
            'schema_version': 'wps_table_view_v1', 'status': 'partial', 'partial': True,
            'table_count': count, 'tables': binary_tables,
            'omitted_tables': omitted_tables, 'table_index_base': 0,
            'scope': 'read_only_ms_doc_table_group_previews; preview indexes do not match the edit interface',
            'diagnostics': [{'code': 'canonical_body_table_index_unavailable',
                             'message': 'MS-DOC output contains physical row-group previews only; keyed edits are unavailable.'}],
        }
    entries, unresolved = canonical_body_table_entries(result)
    if unresolved:
        return {
            'schema_version': 'wps_table_view_v1', 'status': 'partial', 'partial': True,
            'table_count': None, 'table_index_base': 0, 'tables': [],
            'diagnostics': [{
                'code': unresolved,
                'message': ('This reader exposes physical MS-DOC row fragments without a certified '
                            'top-level table index shared with the edit interface.'),
            }],
        }
    count = len(entries)
    if table_index is not None:
        if table_index >= count:
            return {
                'schema_version': 'wps_table_view_v1', 'status': 'invalid_argument',
                'partial': False, 'table_count': count, 'table_index_base': 0, 'tables': [],
                'diagnostics': [{
                    'code': 'table_index_out_of_range',
                    'message': f'Table index {table_index} is outside 0..{count - 1}.',
                }],
            }
        entries = [(table_index, entries[table_index][1])]
    table_limit = 1 if table_index is not None else _DEFAULT_TABLE_LIMIT
    preview_entries = ([(index, table) for index, (_, table) in enumerate(entries[:table_limit])]
                       if table_index is None else entries)
    budget = {'cells': _TABLE_CELL_LIMIT, 'text': _TABLE_TEXT_LIMIT}
    projected = [_table_projection(table, index, budget) for index, table in preview_entries]
    diagnostics = []
    if projected and result.get('format') == 'ooxml-word':
        try:
            ooxml_reflow_body(result)
        except ValueError as exc:
            for table in projected:
                table.update(editable=False, edit_limitation='ooxml_reflow_structure_unavailable')
            diagnostics.append({
                'code': 'ooxml_reflow_structure_unavailable',
                'message': str(exc),
            })
    partial = status == 'partial' or any(table['status'] != 'ok' or table['grid_status'] != 'explicit_complete'
                                          for table in projected)
    omitted_tables = 0 if table_index is not None else count - len(projected)
    if not partial and not omitted_tables and not any(item.get('preview_truncated') for item in projected):
        indexes = edit_indexes(result)
        for view, (_, table) in zip(projected, preview_entries):
            for row in view['rows']:
                for cell in row['cells']:
                    add_edit_target(cell, indexes.get(id(table)), row['row_index'], cell['physical_column'])
    partial = partial or omitted_tables > 0 or any(table.get('preview_truncated') for table in projected)
    if status == 'partial':
        codes = []
        for item in result.get('diagnostics', result.get('issues', [])):
            if isinstance(item, dict) and item.get('code') and item['code'] not in codes:
                codes.append(item['code'])
            if len(codes) >= 20:
                break
        diagnostics.extend({'code': code} for code in codes)
    if any(table['grid_status'] != 'explicit_complete' for table in projected):
        diagnostics.append({
            'code': 'table_grid_unresolved',
            'message': 'Physical cell text is retained; grid coordinates or merge coverage are not certified.',
        })
    for key, code, message in (
            ('omitted_rows', 'table_rows_preview_truncated',
             'Only bounded physical rows are shown; row_count and omitted_rows retain coverage.'),
            ('header_rows_omitted', 'table_header_preview_truncated',
             'Some known header row indexes exceed the compact preview limit.'),
            ('omitted_cell_count', 'table_cells_preview_truncated',
             'Some physical cells are omitted from the preview.'),
            ('truncated_cell_text_count', 'table_cell_text_truncated',
             'Some cell text is shortened in the compact preview.'),
            ('merges_truncated', 'table_merges_preview_truncated',
             'Only a bounded merge list is shown; merge_count and merges_truncated retain coverage.')):
        if any(table.get(key) for table in projected):
            diagnostics.append({'code': code, 'message': message})
    if omitted_tables:
        diagnostics.append({'code': 'table_previews_truncated',
                            'message': 'Use --table-index N to select a table omitted from this preview.'})
    return {
        'schema_version': 'wps_table_view_v1',
        'status': 'partial' if partial else 'ok',
        'partial': partial,
        'table_count': count,
        'tables': projected,
        'omitted_tables': omitted_tables,
        'table_index_base': 0,
        'scope': 'top_level_body_tables; table_index is zero-based and matches the table edit interface',
        'diagnostics': diagnostics,
    }
