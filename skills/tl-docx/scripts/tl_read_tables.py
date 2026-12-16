"""Enrich report tables with explicit header and merged-cell coordinates."""

from collections import defaultdict
import json
import re

from docx.oxml.ns import qn

MAX_COLUMNS = 256
MAX_HEADER_LABELS = 4096
TABLE_PREVIEW_ROWS = 4
TABLE_PREVIEW_CELLS = 16
TABLE_PREVIEW_TEXT = 128
PATH_STEP = re.compile(r'w:([A-Za-z][A-Za-z0-9]*)\[([1-9][0-9]*)\]')
SPAN_STEP = re.compile(r'([A-Za-z][A-Za-z0-9]*):([A-Za-z][A-Za-z0-9]*)\[([1-9][0-9]*)\]')
NAMESPACES = {'mc': 'http://schemas.openxmlformats.org/markup-compatibility/2006',
              'v': 'urn:schemas-microsoft-com:vml', 'wps': 'http://schemas.microsoft.com/office/word/2010/wordprocessingShape',
              'wpg': 'http://schemas.microsoft.com/office/word/2010/wordprocessingGroup'}


def table_header_arg(value):
    """Parse a one-based table index and a zero-or-more header row count."""
    match = re.fullmatch(r'([1-9][0-9]{0,8}):([0-9]{1,9})', value)
    if match is None:
        raise ValueError('Table header override must have the form TABLE:ROWS')
    return tuple(map(int, match.groups()))


def resolve_path(root, location):
    """Resolve a Word row or table path in its original OOXML part."""
    steps = location.strip('/').split('/')
    # Some paths pass through compatibility wrappers or an XML drawing.
    current = root
    for depth, step in enumerate(steps):
        standard = PATH_STEP.fullmatch(step)
        if standard:
            tag, index = qn('w:' + standard[1]), int(standard[2])
        else:
            match = SPAN_STEP.fullmatch(step)
            if match is None:
                return None
            namespace = NAMESPACES.get(match[1])
            if namespace is None:
                try:
                    tag = qn(f'{match[1]}:{match[2]}')
                except KeyError:
                    return None
            else:
                tag = f'{{{namespace}}}{match[2]}'
            index = int(match[3])
        if depth == 0:
            if current.tag != tag or index != 1:
                return None
        else:
            current = next((node for ordinal, node in enumerate(current.iterchildren(tag), 1) if ordinal == index), None)
            if current is None:
                return None
    return current


def grid_value(row_node, name):
    """Read a nonnegative omitted-column count, preserving invalid metadata."""
    item = row_node.find(f'./{qn("w:trPr")}/{qn("w:" + name)}') if row_node is not None else None
    if item is None:
        return 0
    raw = item.get(qn('w:val'), '')
    return int(raw) if re.fullmatch(r'[0-9]{1,9}', raw) else None


def assign_geometry(package, table, rows):
    """Populate logical positions and return geometry issues for the table."""
    root = package.xml(table['part'])
    table_node = resolve_path(root, table['path'])
    grid = table_node.find(qn('w:tblGrid')) if table_node is not None else None
    declared_width = len(grid.findall(qn('w:gridCol'))) if grid is not None else 0
    width = declared_width
    issues = set()
    row_widths = set()
    for row in rows:
        node = resolve_path(root, row['path'])
        before, after = (grid_value(node, key) for key in ('gridBefore', 'gridAfter'))
        if node is None or before is None or after is None:
            issues.add('table_grid_offsets_unavailable')
        row.update(grid_before=before, grid_after=after)
        cells = row['cells']
        row_width = (cells[-1]['column'] + cells[-1]['colspan'] - 1 if cells else (before or 0)) + (after or 0)
        row_widths.add(row_width)
        width = max(width, row_width)
        if declared_width and row_width != declared_width:
            issues.add('table_row_grid_differs')
        if node is not None:
            for local, code in (('hMerge', 'legacy_horizontal_merge_unresolved'), ('cellMerge', 'table_merge_revision_unresolved')):
                for marker in node.iter(qn('w:' + local)):
                    closest_row = next(marker.iterancestors(qn('w:tr')), None)
                    if closest_row is node:
                        issues.add(code)
                        break
    if not declared_width:
        table['grid_inferred'] = True
        if len(row_widths) > 1:
            issues.add('table_row_grid_differs')
    table['column_count'] = width
    return issues


def vertical_groups(rows):
    """Resolve merge spans and preserve source labels without virtual cells."""
    groups = {}
    invalid = False
    for row in rows:
        for cell in row['cells']:
            origin = cell.get('origin')
            mode = cell.get('vmerge')
            if mode is None:
                continue
            key = (origin['row'], origin['column']) if origin else None
            if mode == 'restart' and key:
                groups[key] = {'row': key[0], 'column': key[1], 'column_span': cell['colspan'], 'row_span': 1}
                if cell['text'].strip() and len(cell['text']) <= 128:
                    groups[key]['label'] = cell['text']
                groups[key]['_cell'] = cell
            elif mode == 'continue' and key in groups:
                group = groups[key]
                if group['row'] + group['row_span'] != row['row_index'] or group['column_span'] != cell['colspan']:
                    invalid = True
                else:
                    group['row_span'] += 1
                    cell['merge_anchor'] = {field: group[field] for field in ('row', 'column', 'label') if field in group}
            else:
                invalid = True
    for group in groups.values():
        group.pop('_cell')['row_span'] = group['row_span']
    return list(groups.values()), invalid


def header_metadata(table, rows, override, safe):
    """Return the selected rows and both coordinate and column label paths."""
    repeated = table.get('repeat_header_rows', [])
    if override is not None:
        if override > len(rows):
            raise ValueError(f'Table {table["table_index"]} header row count exceeds its physical row count')
        source, count = 'explicit', override
    elif 0 < len(repeated) < len(rows) and repeated == list(range(1, len(repeated) + 1)):
        source, count = 'repeat_header', len(repeated)
    elif rows:
        source, count = 'first_row_candidate', 1
    else:
        source, count = 'empty', 0
    status = 'confirmed' if source in ('explicit', 'repeat_header') else 'candidate' if count else 'none'
    basis = 'explicit' if source == 'explicit' else 'document_repeat_marker' if source == 'repeat_header' else None
    descriptions = {'confirmed': '表头范围已按明确指定或文档重复表头标记选定，不代表业务含义已核验。',
                    'candidate': '首行仅为表头候选，尚未确认；保留原行内容供核对。',
                    'none': '没有可用表头行。'}
    header = {'source': source, 'rows': list(range(1, count + 1)), 'spans': [], 'columns': [],
              'status': status, 'confirmation_basis': basis, 'description': descriptions[status], 'diagnostics': []}
    if source == 'explicit' and count == 0:
        header['description'] = '已明确指定此表不使用表头。'
    if status == 'candidate':
        header['diagnostics'].append('header_candidate_unconfirmed')
    if not safe:
        header['mapping'] = 'unavailable'
        header['diagnostics'].append('header_geometry_unavailable')
        return header
    spans = [{'row': row['row_index'], 'column': cell['column'], 'column_span': cell['colspan'], 'text': cell['text']}
             for row in rows[:count] for cell in row['cells'] if cell['text'].strip() and cell.get('vmerge') != 'continue']
    header['spans'] = spans
    if table['column_count'] > MAX_COLUMNS or sum(span['column_span'] for span in spans) > MAX_HEADER_LABELS:
        header['mapping'] = 'limit_exceeded'
        return header
    labels = defaultdict(list)
    for span in spans:
        for column in range(span['column'], span['column'] + span['column_span']):
            labels[column].append(span['text'])
    header['columns'] = [{'column': column, 'labels': labels[column]} for column in range(1, table['column_count'] + 1)]
    header['mapping'] = 'available'
    return header


def enrich_tables(package, records, overrides):
    """Add opt-in report metadata without changing the legacy default view."""
    tables = {record['table_index']: record for record in records if record['type'] == 'table'}
    if overrides.keys() - tables.keys():
        raise ValueError('A table-header override references a nonexistent table')
    grouped_rows = defaultdict(list)
    for record in records:
        if record['type'] == 'table_row':
            grouped_rows[record['table_index']].append(record)
    issues = []
    for index, table in tables.items():
        rows = grouped_rows[index]
        diagnostics = assign_geometry(package, table, rows)
        groups, unresolved = vertical_groups(rows)
        if unresolved:
            diagnostics.add('unresolved_vertical_merge')
        header = header_metadata(table, rows, overrides.get(index), not diagnostics)
        table['header'] = header
        merged = [group for group in groups if group['row'] not in header['rows'] or header['source'] == 'first_row_candidate']
        table['merged_groups'] = merged
        by_origin = {(group['row'], group['column']): group for group in merged}
        for row in rows:
            if row['row_index'] in header['rows'] and header['source'] != 'first_row_candidate':
                continue
            row['merged_groups'] = [by_origin[(cell['origin']['row'], cell['origin']['column'])] for cell in row['cells']
                                    if 'origin' in cell and (cell['origin']['row'], cell['origin']['column']) in by_origin]
        repeated = table.get('repeat_header_rows', [])
        if repeated and repeated != list(range(1, len(repeated) + 1)):
            diagnostics.add('noncontiguous_repeat_headers')
        if repeated and repeated == list(range(1, len(rows) + 1)):
            diagnostics.add('all_rows_marked_repeat_header')
        if header['mapping'] == 'limit_exceeded':
            diagnostics.add('table_header_mapping_limit_exceeded')
        header['diagnostics'] = sorted(set(header['diagnostics']) | diagnostics)
        issues.extend({'code': code, 'part': table['part'], 'path': table['path'], 'table_index': index} for code in sorted(diagnostics))
    return issues


def _preview_text(value):
    """Keep a compact table preview bounded while naming omitted text."""
    if len(value) <= TABLE_PREVIEW_TEXT:
        return {'text': value}
    return {'text': value[:TABLE_PREVIEW_TEXT], 'text_truncated': True,
            'text_characters_omitted': len(value) - TABLE_PREVIEW_TEXT}


def _edit_hint(cell, visible):
    """Only recommend simple replacements matching the editor and visible text."""
    from tl_edit import cell_run, plain_run
    paragraphs = cell.findall(qn('w:p'))
    info = {'paragraph_count': len(paragraphs), 'run_count': sum(len(p.findall(qn('w:r'))) for p in paragraphs),
            'supported_operations': []}
    if any(n.tag in (qn('w:hMerge'), qn('w:cellIns'), qn('w:cellDel'), qn('w:cellMerge')) for n in cell.iter()):
        return info
    try:
        run = cell_run(cell, None)
        plain_run(run)
    except ValueError:
        return info
    if run.text == visible:
        info['supported_operations'].append('replace_cell_text')
    return info


def tables_only_projection(package, records, issues, selected_index=None):
    """Project top-level body tables with editor-compatible zero-based indices."""
    root = package.xml(package.main)
    body = root.find(qn('w:body'))
    nodes = [] if body is None else [node for node in body if node.tag == qn('w:tbl')]
    candidates = [item for item in records if item.get('type') == 'table' and item.get('part') == package.main]
    top_tables = []
    for node in nodes:
        matches = [item for item in candidates if resolve_path(root, item.get('path', '')) is node]
        if len(matches) != 1:
            raise ValueError('Top-level table locations are ambiguous')
        top_tables.append(matches[0])
    if selected_index is not None:
        if type(selected_index) is not int or not 0 <= selected_index < len(top_tables):
            raise ValueError('Table index is outside the top-level body table range')
        indexed_tables = [(selected_index, top_tables[selected_index])]
    else:
        indexed_tables = list(enumerate(top_tables))
    selected_global = {table['table_index'] for _, table in indexed_tables}
    rows_by_table = defaultdict(list)
    for record in records:
        if (record.get('type') == 'table_row' and record.get('part') == package.main
                and record.get('table_index') in selected_global):
            rows_by_table[record['table_index']].append(record)
    issues_by_table = defaultdict(list)
    for issue in issues:
        table_id = issue.get('table_index')
        if table_id in selected_global:
            issues_by_table[table_id].append(issue)

    projected = []
    projected_issues = []
    total_rows = 0
    for editor_index, table in indexed_tables:
        table_id = table['table_index']
        rows = sorted(rows_by_table[table_id], key=lambda item: item['row_index'])
        total_rows += len(rows)
        header = table.get('header', {})
        header_rows = [value - 1 for value in header.get('rows', [])]
        physical_rows = nodes[editor_index].findall(qn('w:tr'))
        aligned = len(physical_rows) == len(rows)
        merged_spans = {}
        for row in rows:
            for cell in row.get('cells', []):
                origin = cell.get('origin')
                if origin and cell.get('vmerge') == 'restart':
                    merged_spans[(origin['row'], origin['column'])] = 1
                elif origin and cell.get('vmerge') == 'continue':
                    key = (origin['row'], origin['column'])
                    if key in merged_spans:
                        merged_spans[key] += 1
        shown_rows = []
        for row in rows:
            physical_row = row['row_index'] - 1
            physical_cells = physical_rows[physical_row].findall(qn('w:tc')) if aligned and 0 <= physical_row < len(physical_rows) else []
            direct = len(physical_cells) == len(row.get('cells', []))
            cells = []
            for cell_index, cell in enumerate(row.get('cells', [])):
                item = {'cell_index': cell_index, 'grid_column': cell['column'] - 1,
                        'grid_column_span': cell['colspan'], 'text': cell['text']}
                if direct:
                    item.update(_edit_hint(physical_cells[cell_index], cell['text']))
                if cell.get('vmerge') is not None or cell.get('origin') is not None or cell['colspan'] > 1:
                    merge = {'column_span': cell['colspan']}
                    if cell.get('vmerge') is not None:
                        merge['vertical'] = cell['vmerge']
                    origin = cell.get('origin')
                    if origin is not None:
                        merge['origin'] = {'row_index': origin['row'] - 1,
                                           'grid_column': origin['column'] - 1}
                        if cell.get('vmerge') == 'restart':
                            merge['row_span'] = merged_spans.get((origin['row'], origin['column']), 1)
                    item['merge'] = merge
                cells.append(item)
            row_result = {'row_index': physical_row, 'grid_before': row.get('grid_before'),
                          'grid_after': row.get('grid_after'), 'repeat_header': row.get('repeat_header', False),
                          'cells': cells}
            shown_rows.append(row_result)
        columns = header.get('columns', [])
        shown_columns = []
        for column in columns[:TABLE_PREVIEW_CELLS]:
            labels = column.get('labels', [])
            previews = [_preview_text(value) for value in labels[:TABLE_PREVIEW_ROWS]]
            shown_labels = [item['text'] for item in previews]
            entry = {'grid_column': column['column'] - 1, 'labels': shown_labels}
            omitted_chars = [item.get('text_characters_omitted', 0) for item in previews]
            if any(omitted_chars):
                entry['label_text_characters_omitted'] = omitted_chars
            if len(labels) > TABLE_PREVIEW_ROWS:
                entry['labels_omitted'] = len(labels) - TABLE_PREVIEW_ROWS
            shown_columns.append(entry)
        header_result = {key: header[key] for key in ('source', 'status', 'confirmation_basis', 'mapping')
                         if key in header}
        header_result['rows'] = header_rows
        header_result['columns'] = shown_columns
        if len(columns) > TABLE_PREVIEW_CELLS:
            header_result['columns_omitted'] = len(columns) - TABLE_PREVIEW_CELLS
        if len(header_rows) > TABLE_PREVIEW_ROWS - 1:
            header_result['rows_omitted'] = len(header_rows) - (TABLE_PREVIEW_ROWS - 1)
        header_result['diagnostics'] = header.get('diagnostics', [])
        table_issues = issues_by_table[table_id]
        diagnostics = sorted({item['code'] for item in table_issues} | set(header_result['diagnostics']))
        # Keep the familiar nested form for small tables. Larger ones page by
        # physical row, leaving only oversized individual rows to the fragmenter.
        inline = len(shown_rows) <= 16 and sum(len(row['cells']) for row in shown_rows) <= 64
        if inline:
            inline = len(json.dumps(shown_rows, ensure_ascii=False).encode('utf-8')) <= 12288
        projected.append({'type': 'table', 'table_index': editor_index, 'row_count': len(rows),
                          'column_count': table.get('column_count', 0), 'header': header_result,
                          'rows': shown_rows if inline else [], 'rows_omitted': 0,
                          'row_layout': 'inline' if inline else 'table_row', 'diagnostics': diagnostics})
        if not inline:
            projected.extend({'type': 'table_row', 'table_index': editor_index, **row} for row in shown_rows)
        for issue in table_issues:
            item = {'code': issue['code'], 'table_index': editor_index}
            if 'row' in issue:
                item['row_index'] = issue['row'] - 1
            if 'column' in issue:
                item['grid_column'] = issue['column'] - 1
            projected_issues.append(item)
    coverage = {'tables': {'selected_count': len(indexed_tables), 'index_base': 0,
                           'selected_indices': [index for index, _ in indexed_tables],
                           'physical_rows': total_rows, 'previewed_rows': total_rows,
                           'omitted_rows': 0},
                'counts': {'table': len(indexed_tables), 'table_row_preview': total_rows}}
    return projected, projected_issues, coverage
