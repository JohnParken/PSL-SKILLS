"""Guarded table editing for keyed fills and template row insertion."""

from copy import deepcopy

from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

from tl_contract import EditGuardMismatch
from tl_edit import cell_run, edit_cell_value, fields, index, plain_run, text

def _cell_plain_text(cell):
    """Read ordinary cell text and reject content that a keyed fill could erase."""
    if any(child.tag not in {qn('w:tcPr'), qn('w:p')} for child in cell):
        raise ValueError('Keyed table fills reject nested or non-paragraph cell content')
    properties = cell.findall(qn('w:tcPr'))
    if len(properties) > 1:
        raise ValueError('Keyed table fills reject duplicate cell properties')
    forbidden_properties = {qn('w:tcPrChange'), qn('w:cellIns'), qn('w:cellDel')}
    if properties and any(node.tag in forbidden_properties for node in properties[0].iter()):
        raise ValueError('Keyed table fills reject merged or revised data cells')
    paragraphs = cell.findall(qn('w:p'))
    if not paragraphs:
        raise ValueError('Keyed table fills require at least one ordinary paragraph per cell')
    paragraphs_text = []
    for paragraph in paragraphs:
        if any(child.tag not in {qn('w:pPr'), qn('w:r')} for child in paragraph):
            raise ValueError('Keyed table fills reject fields, hyperlinks and anchored paragraph content')
        ppr = paragraph.findall(qn('w:pPr'))
        if len(ppr) > 1 or ppr and list(paragraph).index(ppr[0]) != 0:
            raise ValueError('Keyed table fills reject ambiguous paragraph properties')
        if ppr and any(node.tag in {qn('w:numPr'), qn('w:sectPr'), qn('w:pPrChange')} for node in ppr[0].iter()):
            raise ValueError('Keyed table fills reject numbered or revised paragraphs')
        characters = []
        for run in paragraph.findall(qn('w:r')):
            if any(child.tag not in {qn('w:rPr'), qn('w:t'), qn('w:tab'), qn('w:br'), qn('w:cr')}
                   or child.tag == qn('w:br') and child.get(qn('w:type'), 'textWrapping') != 'textWrapping'
                   for child in run):
                raise ValueError('Keyed table fills reject fields, images, revisions and non-text runs')
            rpr = run.findall(qn('w:rPr'))
            if len(rpr) > 1 or rpr and list(run).index(rpr[0]) != 0:
                raise ValueError('Keyed table fills reject ambiguous run properties')
            if rpr and any(node.tag in {qn('w:rPrChange'), qn('w:vanish'), qn('w:specVanish'), qn('w:webHidden')}
                           for node in rpr[0].iter()):
                raise ValueError('Keyed table fills reject hidden or revised text')
            for child in run:
                if child.tag == qn('w:t'):
                    characters.append(child.text or '')
                elif child.tag == qn('w:tab'):
                    characters.append('\t')
                elif child.tag in (qn('w:br'), qn('w:cr')):
                    characters.append('\n')
        paragraphs_text.append(''.join(characters))
    return '\n'.join(paragraphs_text)


def table_structure_error(message, table_index, row=None, col=None):
    """Attach zero-based physical coordinates to a structure diagnostic."""
    location = f'table_index {table_index}'
    if row is not None:
        location += f', row {row}'
    if col is not None:
        location += f', col {col}'
    return ValueError(f'{message} at {location} (0-based physical coordinates). Stop automatic editing')


def _located_cell_text(cell, table_index, row, col):
    try:
        return _cell_plain_text(cell)
    except ValueError as exc:
        raise table_structure_error(str(exc), table_index, row, col) from None


def checked_cell_run(cell, table, table_index, row, col):
    """Validate a single ordinary run using the existing unmerged-cell rules."""
    try:
        run = cell_run(cell, table)
        plain_run(run)
    except ValueError as exc:
        raise table_structure_error(str(exc), table_index, row, col) from None
    return run


def _template_run(cell, table, table_index, row, col):
    paragraphs = cell.findall(qn('w:p'))
    runs = Paragraph(paragraphs[0], table).runs if len(paragraphs) == 1 else []
    if len(runs) != 1:
        raise table_structure_error('The row template must contain one ordinary text run per cell', table_index, row, col)
    try:
        plain_run(runs[0])
    except ValueError as exc:
        raise table_structure_error(str(exc), table_index, row, col) from None
    return runs[0]


def _table_grid(table, table_index):
    """Build a physical-cell grid and permit merges only within selected headers."""
    grids = table.findall(qn('w:tblGrid'))
    if (len(grids) != 1 or not grids[0].findall(qn('w:gridCol'))
            or any(node.tag != qn('w:gridCol') for node in grids[0])
            or any(node.tag not in {qn('w:tblPr'), qn('w:tblGrid'), qn('w:tr')} for node in table)):
        raise table_structure_error('Keyed table fills require one explicit ordinary table grid', table_index)
    width = len(grids[0])
    rows = table.findall(qn('w:tr'))
    if not rows:
        raise table_structure_error('Keyed table fills require at least one table row', table_index)
    layout = []
    for row_index, row in enumerate(rows):
        row_properties = row.findall(qn('w:trPr'))
        if (len(row_properties) > 1 or any(node.tag not in {qn('w:trPr'), qn('w:tc')} for node in row)
                or row_properties and any(node.tag in {qn('w:gridBefore'), qn('w:gridAfter'), qn('w:ins'),
                                                       qn('w:del'), qn('w:trPrChange')}
                                           for node in row_properties[0].iter())):
            raise table_structure_error('Keyed table fills reject omitted-grid or revised rows', table_index, row_index)
        cells = []
        column = 0
        for col, cell in enumerate(row.findall(qn('w:tc'))):
            properties = cell.findall(qn('w:tcPr'))
            props = properties[0] if properties else None
            spans = [] if props is None else props.findall(qn('w:gridSpan'))
            merges = [] if props is None else props.findall(qn('w:vMerge'))
            if len(spans) > 1 or len(merges) > 1 or props is not None and any(
                    node.tag in {qn('w:hMerge'), qn('w:cellMerge'), qn('w:tcPrChange'), qn('w:cellIns'), qn('w:cellDel')}
                    for node in props.iter()):
                raise table_structure_error('Keyed table fills reject legacy or revised cell merges', table_index, row_index, col)
            span = 1
            if spans:
                raw_span = spans[0].get(qn('w:val'), '')
                if (not raw_span.isascii() or not raw_span.isdecimal() or int(raw_span) < 1 or len(spans[0])
                        or set(spans[0].attrib) != {qn('w:val')}):
                    raise table_structure_error('Keyed table fills require a positive grid span', table_index, row_index, col)
                span = int(raw_span)
            vmerge = None
            if merges:
                vmerge = merges[0].get(qn('w:val'), 'continue')
                if vmerge not in ('restart', 'continue') or len(merges[0]):
                    raise table_structure_error('Keyed table fills require an unambiguous vertical merge', table_index, row_index, col)
            cells.append((cell, column, span, vmerge))
            column += span
        if column != width:
            raise table_structure_error('Keyed table fills require every row to cover the declared grid', table_index, row_index)
        layout.append(cells)
    return rows, layout, width


def insert_template_rows(table, operation):
    """Insert one or more cloned data rows, allowing merges confined to headers."""
    table_element = table._tbl  # pylint: disable=protected-access
    table_index = operation['table_index']
    xml_rows = table_element.findall(qn('w:tr'))
    if type(operation['expected_rows']) is not int or len(xml_rows) != operation['expected_rows']:
        raise ValueError('Table no longer matches its expected row count')
    template_index = operation['row_index']
    if type(template_index) is not int or not 0 <= template_index < len(xml_rows):
        raise ValueError('Edit index is outside the supported target range')
    template = xml_rows[template_index]
    if operation['position'] not in ('before', 'after'):
        raise ValueError('Row insertion position must be before or after')
    if 'cells' in operation:
        requested_rows = [operation['cells']]
    else:
        requested_rows = operation['rows']
    if not isinstance(requested_rows, list) or not requested_rows or len(requested_rows) > 1000:
        raise ValueError('Row insertion requires 1–1000 cell arrays')
    try:
        rows, layout, width = _table_grid(table_element, table_index)
    except ValueError:
        if any(node.tag in {qn('w:gridSpan'), qn('w:vMerge')}
               for cell in table_element.iter(qn('w:tc')) for node in cell.iter()):
            raise
        rows, layout, width = None, None, len(table.columns)
    has_merge = bool(layout and any(span != 1 or merge is not None for row in layout
                                    for _, _, span, merge in row))
    header_rows = set()
    repeated = []
    for row_index, row in enumerate(xml_rows):
        props = row.find(qn('w:trPr'))
        marker = props.find(qn('w:tblHeader')) if props is not None else None
        if marker is not None and marker.get(qn('w:val'), '1') not in ('0', 'false', 'off'):
            repeated.append(row_index)
    requested_headers = operation.get('header_rows')
    if requested_headers is not None:
        if (not isinstance(requested_headers, list)
                or any(type(value) is not int or not 0 <= value < len(xml_rows) for value in requested_headers)
                or requested_headers != list(range(len(requested_headers)))):
            raise ValueError('header_rows must be a leading zero-based row prefix')
        if repeated and not set(repeated) <= set(requested_headers):
            raise ValueError('header_rows must include every document repeating-header row')
        header_rows = set(requested_headers)
    elif repeated:
        header_rows = set(repeated)
    if has_merge:
        if repeated:
            if repeated != list(range(len(repeated))) or len(repeated) >= len(rows):
                raise ValueError('Merged headers must be a leading repeating prefix with a data row after them')
        if not header_rows:
            raise ValueError('Merged headers without repeating markers require explicit header_rows')
        if max(header_rows) >= len(rows) - 1:
            raise ValueError('Merged header rows must leave at least one data row')
        active = {}
        for row_index, row_cells in enumerate(layout):
            cell_texts = [_located_cell_text(cell, table_index, row_index, col)
                          for col, (cell, _, _, _) in enumerate(row_cells)]
            if row_index not in header_rows:
                for col, (_, _, span, merge) in enumerate(row_cells):
                    if span != 1 or merge is not None:
                        raise table_structure_error('Header merges cannot span data rows', table_index, row_index, col)
                active = {}
                continue
            following = {}
            for cell_index, (cell, column, span, merge) in enumerate(row_cells):
                if merge == 'continue':
                    origin = active.get(column)
                    if origin is None or origin['span'] != span or cell_texts[cell_index]:
                        raise table_structure_error('Header merge continuation must be empty and match its origin',
                                                    table_index, row_index, cell_index)
                    following[column] = origin
                elif merge == 'restart':
                    following[column] = {'row': row_index, 'span': span}
            active = following
        for row_index, row_cells in enumerate(layout):
            for col, (cell, _, _, _) in enumerate(row_cells):
                _located_cell_text(cell, table_index, row_index, col)
            if row_index not in header_rows and any(span != 1 or merge is not None
                                                    for _, _, span, merge in row_cells):
                raise table_structure_error('Row insertion requires unmerged data rows', table_index, row_index)
        physical_cells = template.findall(qn('w:tc'))
        actual = [_located_cell_text(cell, table_index, template_index, col) for col, cell in enumerate(physical_cells)]
        if len(physical_cells) != width or any(span != 1 or merge is not None
                                               for _, _, span, merge in layout[template_index]):
            raise table_structure_error('The row template must be an ordinary unmerged data row', table_index, template_index)
    else:
        legacy_rows = list(table.rows)
        width = len(table.columns)
        if (not width or len(legacy_rows) != operation['expected_rows']
                or len(xml_rows[template_index].tc_lst) != width):
            raise table_structure_error('Row edits require a rectangular table', table_index, template_index)
        unsafe_row_props = (qn('w:gridBefore'), qn('w:gridAfter'), qn('w:ins'), qn('w:del'))
        for row_index, candidate in enumerate(legacy_rows):
            element = candidate._tr  # pylint: disable=protected-access
            props = element.find(qn('w:trPr'))
            if len(element.tc_lst) != width or (props is not None and any(child.tag in unsafe_row_props for child in props)):
                raise table_structure_error('Row edits require a rectangular unmerged table', table_index, row_index)
            for col, cell in enumerate(element.tc_lst):
                checked_cell_run(cell, table, table_index, row_index, col)
        physical_cells = list(template.tc_lst)
        actual = [cell_run(cell, table).text for cell in physical_cells]
    data_template = template_index not in header_rows
    if not data_template:
        raise table_structure_error('Cannot insert rows using a repeating header as the template', table_index, template_index)
    for col, cell in enumerate(physical_cells):
        _template_run(cell, table, table_index, template_index, col)
    expected = operation['expected_text']
    if not isinstance(expected, list) or len(expected) != len(physical_cells):
        raise ValueError('Expected row text must match the physical template cells')
    if actual != expected:
        raise EditGuardMismatch('expected_text', f'Table row no longer matches at table_index {table_index}, row {template_index}')
    prepared = []
    for values in requested_rows:
        if not isinstance(values, list) or len(values) != len(physical_cells):
            raise ValueError('Each inserted row must match the physical template width')
        prepared.append([text(edit_cell_value(value), multiline=True) for value in values])
    new_rows = []
    for values in prepared:
        new_row = deepcopy(template)
        for paragraph in new_row.iter(qn('w:p')):
            for attribute in ('paraId', 'textId'):
                paragraph.attrib.pop(qn('w14:' + attribute), None)
        new_cells = new_row.findall(qn('w:tc'))
        for col, (cell, value) in enumerate(zip(new_cells, values)):
            _template_run(cell, table, table_index, template_index, col).text = value
        new_rows.append(new_row)
    if operation['position'] == 'before':
        previous = template.getprevious()
        for new_row in new_rows:
            if previous is None:
                template.addprevious(new_row)
            else:
                previous.addnext(new_row)
            previous = new_row
    else:
        following = template
        for new_row in new_rows:
            following.addnext(new_row)
            following = new_row


def _header_path(value):
    """Normalize a direct header name or a complete multi-row label path."""
    if isinstance(value, str):
        path = [value]
    elif isinstance(value, list):
        path = value
    else:
        raise ValueError('Header selection must be a string or a string path')
    if not path or any(not isinstance(item, str) or not item for item in path):
        raise ValueError('Header selection must contain nonempty strings')
    return tuple(path)


def _fill_table_cell(cell, table, value):
    """Replace cell content with one run while retaining its first pPr and rPr."""
    paragraphs = cell.findall(qn('w:p'))
    paragraph = Paragraph(paragraphs[0], table)
    runs = paragraph.runs
    run = runs[0] if runs else paragraph.add_run()
    run.text = value
    for extra in list(paragraphs[0].findall(qn('w:r')))[1:]:
        paragraphs[0].remove(extra)
    for child in list(paragraphs[0]):
        if child.tag not in {qn('w:pPr'), qn('w:r')}:
            paragraphs[0].remove(child)
    for extra in paragraphs[1:]:
        cell.remove(extra)


def fill_table_by_key(document, operation):
    """Map complete calculation rows onto unmerged table data rows by exact keys."""
    from tabular_result_input import encode_key, load_result  # pylint: disable=import-outside-toplevel

    required = ('type', 'table_index', 'header_rows', 'row_key_columns', 'columns', 'result_file',
                'expected_result_sha256')
    fields(operation, required, ('fixed_key_values',))
    table_index = operation['table_index']
    table = index(document.tables, table_index)
    table_element = table._tbl  # pylint: disable=protected-access
    rows, layout, width = _table_grid(table_element, table_index)
    header_rows = operation['header_rows']
    if (not isinstance(header_rows, list) or not header_rows
            or any(type(value) is not int or not 0 <= value < len(rows) for value in header_rows)
            or header_rows != sorted(set(header_rows))):
        raise ValueError('header_rows must be a nonempty sorted list of physical zero-based rows')
    header_set = set(header_rows)
    data_rows = [row_index for row_index in range(len(rows)) if row_index not in header_set]
    if not data_rows:
        raise ValueError('Keyed table fills require at least one data row')
    repeated = set()
    for row_index, row in enumerate(rows):
        props = row.find(qn('w:trPr'))
        marker = props.find(qn('w:tblHeader')) if props is not None else None
        if marker is not None and marker.get(qn('w:val'), '1') not in ('0', 'false', 'off'):
            repeated.add(row_index)
    if repeated - header_set:
        raise ValueError('header_rows must include every repeating header row')
    header_labels = [[] for _ in range(width)]
    active = {}
    row_texts = []
    for row_index, row_cells in enumerate(layout):
        current_texts = [_located_cell_text(cell, table_index, row_index, col)
                         for col, (cell, _, _, _) in enumerate(row_cells)]
        row_texts.append(current_texts)
        if row_index not in header_set:
            active = {}
            for col, (_, _, span, vmerge) in enumerate(row_cells):
                if span != 1 or vmerge is not None:
                    raise table_structure_error('Keyed table fills reject merged data cells and merge continuations',
                                                table_index, row_index, col)
            continue
        following = {}
        for cell_index, (cell, column, span, vmerge) in enumerate(row_cells):
            label = current_texts[cell_index]
            include_label = True
            if vmerge == 'continue':
                origin = active.get(column)
                if origin is None or origin['span'] != span or label:
                    raise table_structure_error('Header merge continuation must be empty and match its header origin',
                                                table_index, row_index, cell_index)
                if row_index - origin['row'] >= len(header_set) or any(
                        index not in header_set for index in range(origin['row'], row_index + 1)):
                    raise table_structure_error('Header merges cannot continue into data rows', table_index, row_index, cell_index)
                label = origin['label']
                include_label = False
                following[column] = origin
            elif vmerge == 'restart':
                origin = {'row': row_index, 'span': span, 'label': label}
                following[column] = origin
            for grid_column in range(column, column + span):
                if include_label and label:
                    header_labels[grid_column].append(label)
        active = following

    positions = {}
    for grid_column, path in enumerate(header_labels):
        positions.setdefault(tuple(path), []).append(grid_column)

    def find_column(value):
        path = _header_path(value)
        matches = positions.get(path, [])
        if len(matches) != 1:
            raise ValueError('A selected header path is missing or ambiguous')
        return matches[0]

    result = load_result(text(operation['result_file']), operation['expected_result_sha256'])
    key_fields = result['key_fields']
    key_columns = operation['row_key_columns']
    fixed_values = operation.get('fixed_key_values', {})
    if not isinstance(key_columns, dict) or not isinstance(fixed_values, dict):
        raise ValueError('Key field mappings must be objects')
    if (set(key_columns) & set(fixed_values) or set(key_columns) | set(fixed_values) != set(key_fields)
            or any(not isinstance(name, str) or not name for name in key_columns | fixed_values)):
        raise ValueError('Key field mappings must cover each calculation key exactly once')
    key_grid_columns = {name: find_column(path) for name, path in key_columns.items()}
    if len(set(key_grid_columns.values())) != len(key_grid_columns):
        raise ValueError('Business key fields must use distinct table columns')
    target_columns = []
    target_grid_columns = set()
    columns = operation['columns']
    if not isinstance(columns, list) or not columns:
        raise ValueError('columns must contain at least one output mapping')
    for entry in columns:
        fields(entry, ('header', 'metric', 'use'))
        metric = entry['metric']
        if not isinstance(metric, str) or not metric or entry['use'] not in ('raw', 'display'):
            raise ValueError('Each output mapping requires a metric and raw or display value')
        grid_column = find_column(entry['header'])
        if grid_column in target_grid_columns or grid_column in key_grid_columns.values():
            raise ValueError('Target columns must be distinct from key columns and each other')
        target_grid_columns.add(grid_column)
        target_columns.append((grid_column, metric, entry['use']))

    table_key_rows = {}
    for row_index in data_rows:
        values = []
        for key_field in key_fields:
            if key_field in fixed_values:
                values.append(fixed_values[key_field])
            else:
                values.append(row_texts[row_index][key_grid_columns[key_field]])
        result_key = encode_key(values)
        if result_key in table_key_rows:
            raise ValueError('Table contains duplicate business keys')
        table_key_rows[result_key] = row_index
    result_keys = set(result['by_key'])
    table_keys = set(table_key_rows)
    if table_keys != result_keys:
        raise ValueError('Table keys and calculation result keys do not match exactly')
    changes = []
    for result_key, row_index in table_key_rows.items():
        metrics = result['by_key'][result_key]['values']
        for grid_column, metric, use in target_columns:
            if metric not in metrics:
                raise ValueError('A selected calculation metric is missing from a result row')
            value = metrics[metric][use]
            if value is None:
                value = ''
            elif isinstance(value, str):
                pass
            elif type(value) is int:
                value = str(value)
            elif type(value) is bool:
                value = 'true' if value else 'false'
            else:
                raise ValueError('A selected calculation metric has an unsupported value type')
            cell = layout[row_index][grid_column][0]
            changes.append({'table_index': operation['table_index'], 'row_index': row_index,
                            'cell_index': grid_column, 'text': text(value, multiline=True), 'cell': cell})
    for change in changes:
        _fill_table_cell(change['cell'], table, change['text'])
    return [{key: change[key] for key in ('table_index', 'row_index', 'cell_index', 'text')}
            for change in changes]
