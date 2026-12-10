"""Decode bounded stored MS-DOC table row and cell formatting evidence."""

from wps_binary_fib import Region, require
from wps_review_sprms import decode_border, signed, twips

MAX_ROW_SPRMS = 4096
MAX_COLUMNS = 63
MAX_ROW_DIAGNOSTICS = 1000
MAX_UNKNOWN_OPERAND_BYTES = 128
BORDER_NAMES = ('top', 'left', 'bottom', 'right', 'inside_horizontal', 'inside_vertical')
CELL_BORDER_NAMES = ('top', 'left', 'bottom', 'right')
CELL_BORDER_MASKS = {1: 'top', 2: 'left', 4: 'bottom', 8: 'right',
                     16: 'diagonal_top_left_to_bottom_right',
                     32: 'diagonal_top_right_to_bottom_left'}
TABLE_ALIGNMENTS = {
    0x5400: ('physical_left', 'center', 'physical_right'),
    0x548A: ('logical_left', 'center', 'logical_right'),
}


def _emit(note, diagnostics, code, location, **details):
    """Bound retained diagnostics and forward them through the caller callback."""
    if len(diagnostics) >= MAX_ROW_DIAGNOSTICS:
        return
    item = {'code': code, 'location': location, **details}
    diagnostics.append(item)
    if note is not None:
        note(code, location, **details)


def _border_map(operand, width):
    """Decode the six ordered table borders from one exact-size operand."""
    require(len(operand.data) == width * len(BORDER_NAMES), operand.location(),
            'Invalid table border operand length')
    return {
        name: decode_border(operand.region(index * width, width))
        for index, name in enumerate(BORDER_NAMES)
    }


def _decode_tc80(index, record):
    """Decode one complete legacy table cell record."""
    flags = record.number(0, 2)
    preferred_width = record.number(2, 2)
    width_type = (flags >> 9) & 7
    require(width_type in (0, 1, 2, 3), record.location(), 'Unsupported TC80 width type', 'unsupported')
    width = twips(preferred_width) if width_type == 3 else None
    borders = {
        name: {'status': 'explicit', **decode_border(record.region(4 + edge * 4, 4))}
        for edge, name in enumerate(CELL_BORDER_NAMES)
    }
    horz_merge = flags & 3
    vert_merge = (flags >> 5) & 3
    text_flow = (flags >> 2) & 7
    vertical_alignment = (flags >> 7) & 3
    return {
        'index': index,
        'tcgrf_raw': flags,
        'horizontal_merge': horz_merge,
        'vertical_merge': vert_merge,
        'text_flow': text_flow,
        'vertical_alignment': vertical_alignment,
        'preferred_width_raw': preferred_width,
        'preferred_width_type': width_type,
        'preferred_width': width,
        'fit_text': bool(flags & (1 << 12)),
        'no_wrap': bool(flags & (1 << 13)),
        'hide_mark': bool(flags & (1 << 14)),
        'borders': borders,
    }


def _decode_definition(operand):
    """Validate column edges and complete optional TC80 entries."""
    columns = operand.number(0, 1)
    require(columns <= MAX_COLUMNS, operand.location(), 'Table column limit exceeded', 'resource_limit')
    edge_offset = 1
    edge_bytes = 2 * (columns + 1)
    edge_region = operand.region(edge_offset, edge_bytes)
    edges = [signed(edge_region, 2 * index, 2) for index in range(columns + 1)]
    require(all(left <= right for left, right in zip(edges, edges[1:])),
            edge_region.location(), 'Table grid edges are not non-decreasing')
    tc_offset = edge_offset + edge_bytes
    tc_bytes = len(operand.data) - tc_offset
    require(tc_bytes >= 0 and tc_bytes % 20 == 0, operand.location(tc_offset),
            'Truncated TC80 record')
    tc_count = tc_bytes // 20
    require(tc_count <= columns, operand.location(tc_offset), 'Too many TC80 records')
    cells = []
    for index in range(tc_count):
        record = operand.region(tc_offset + 20 * index, 20)
        cells.append(_decode_tc80(index, record))
    widths = []
    for index, (left, right) in enumerate(zip(edges, edges[1:])):
        width = right - left
        widths.append({'index': index, 'left': twips(left), 'right': twips(right),
                       'width': twips(width)})
    return {
        'column_count': columns,
        'edges_twips': edges,
        'edges': [twips(value) for value in edges],
        'widths': widths,
        'cells': cells,
        'tc80_count': tc_count,
        'columns_without_tc80': columns - tc_count,
        'scope': 'stored_grid_and_initial_tc80_only',
    }


def _row_borders(operand, sprm):
    """Return a tagged row fallback from modern or legacy borders."""
    if sprm == 0xD613:
        return {'source_sprm': hex(sprm), 'encoding': 'brc',
                'edges': _border_map(operand, 8)}
    return {'source_sprm': hex(sprm), 'encoding': 'brc80',
            'edges': _border_map(operand, 4)}


def _parse_cell_override(operand, sprm, column_count):
    """Validate a cell range and decode one inline border override."""
    expected = 11 if sprm == 0xD62F else 7
    require(len(operand.data) == expected, operand.location(), 'Invalid inline cell border operand length')
    first = operand.number(0, 1)
    limit = operand.number(1, 1)
    mask = operand.number(2, 1)
    allowed = 0x3F if sprm == 0xD62F else 0x0F
    require(first < limit <= column_count and not mask & ~allowed,
            operand.location(), 'Invalid inline cell border range or mask')
    width = 8 if sprm == 0xD62F else 4
    border = decode_border(operand.region(3, width))
    return {
        'first_cell': first,
        'limit_cell': limit,
        'edges': [name for bit, name in CELL_BORDER_MASKS.items() if mask & bit],
        'mask': mask,
        'border': border,
        'source_sprm': hex(sprm),
        'encoding': 'brc' if width == 8 else 'brc80',
    }


def _cell_borders(cells, column_count, row_borders, direct_borders):
    """Attach explicit cell borders and honest row/style fallback states."""
    table_cells = []
    fallback_names = {
        'top': ['top', 'inside_horizontal'],
        'left': ['left', 'inside_vertical'],
        'bottom': ['bottom', 'inside_horizontal'],
        'right': ['right', 'inside_vertical'],
    }
    for index in range(column_count):
        has_tc80 = index < len(cells)
        source = cells[index] if has_tc80 else {'index': index, 'borders': {}}
        cell = dict(source)
        cell['tc80_status'] = 'stored' if has_tc80 else 'default_tc80_by_spec'
        borders = {}
        for name in CELL_BORDER_NAMES:
            if name in source.get('borders', {}):
                borders[name] = source['borders'][name]
            else:
                borders[name] = {'status': 'table_fallback' if row_borders else 'inherit_unresolved',
                                 'fallback_edges': fallback_names[name]}
        for edge, value in direct_borders.get(index, {}).items():
            borders[edge] = value
        cell['borders'] = borders
        if row_borders is None:
            cell['border_fallback_status'] = 'row_or_table_style_not_decoded'
        else:
            cell['border_fallback_status'] = 'stored_row_border_fallback'
        table_cells.append(cell)
    return table_cells


def repeating_header_flag(prls):
    """Read sprmTTableHeader when explicitly saved on a row mark."""
    for code, operand in reversed(prls):
        if code == 0x3404:
            value = operand.number(0, 1)
            return bool(value) if value in (0, 1) else None
    return None


def decode_row(prls, note, location):
    """Decode stored row geometry and borders without resolving table styles."""
    require(note is None or callable(note), location, 'Invalid table diagnostic callback')
    require(isinstance(location, dict), {'stage': 'table_row'}, 'Invalid table row location')
    require(len(prls) <= MAX_ROW_SPRMS, location, 'Table SPRM count budget exceeded', 'resource_limit')
    diagnostics = []
    definition = None
    definition_columns = None
    row_borders = None
    alignment = None
    indent = {}
    direct_borders = {}
    inline_overrides = []
    unsupported_sprms = []
    saw_definition = False
    for index, item in enumerate(prls):
        require(isinstance(item, tuple) and len(item) == 2, location,
                'Invalid table SPRM record')
        sprm, operand = item
        require(type(sprm) is int and 0 <= sprm <= 0xFFFF,
                location, 'Invalid table SPRM code')
        require(isinstance(operand, Region), location, 'Table SPRM operand must be a bounded Region')
        if sprm == 0xD608:
            definition = _decode_definition(operand)
            definition_columns = definition['column_count']
            saw_definition = True
            direct_borders = {}
            inline_overrides = []
        elif sprm in (0xD613, 0xD605):
            row_borders = _row_borders(operand, sprm)
        elif sprm in TABLE_ALIGNMENTS:
            require(len(operand.data) == 2, operand.location(), 'Invalid table alignment operand length')
            value = operand.number(0, 2)
            values = TABLE_ALIGNMENTS[sprm]
            require(value < len(values), operand.location(), 'Invalid table alignment value')
            alignment = {'source_sprm': hex(sprm), 'value': values[value], 'raw_value': value}
        elif sprm in (0x9601, 0x9602):
            require(len(operand.data) == 2, operand.location(), 'Invalid table indent operand length')
            value = signed(operand, 0, 2)
            require(sprm != 0x9602 or value >= 0,
                    operand.location(), 'Invalid table half-gap value')
            key = 'left_origin' if sprm == 0x9601 else 'half_gap'
            indent[key] = {'source_sprm': hex(sprm), **twips(value)}
        elif sprm in (0xD62F, 0xD620):
            if definition_columns is None:
                _emit(note, diagnostics, 'cell_border_without_definition', operand.location(),
                      sprm=hex(sprm), order=index)
                unsupported_sprms.append({'sprm': hex(sprm), 'reason': 'column_count_unavailable'})
                continue
            override = _parse_cell_override(operand, sprm, definition_columns)
            override['order'] = index
            inline_overrides.append(override)
            for cell_index in range(override['first_cell'], override['limit_cell']):
                cell_edges = direct_borders.setdefault(cell_index, {})
                for edge in override['edges']:
                    cell_edges[edge] = {'status': 'explicit', **override['border'],
                                         'source_sprm': override['source_sprm'],
                                         'order': index}
        else:
            raw = bytes(operand.data[:MAX_UNKNOWN_OPERAND_BYTES])
            item_details = {'sprm': hex(sprm), 'operand_length': len(operand.data),
                            'raw_hex': raw.hex(), 'raw_truncated': len(raw) < len(operand.data),
                            'effective_claim': 'not_applied'}
            unsupported_sprms.append(item_details)
            _emit(note, diagnostics, 'unsupported_table_sprm', operand.location(), **item_details)
    if not saw_definition:
        _emit(note, diagnostics, 'missing_table_definition', location)
    column_count = definition['column_count'] if definition is not None else None
    cells = definition['cells'] if definition is not None else []
    decorated_cells = _cell_borders(cells, column_count or 0, row_borders, direct_borders)
    effective_status = 'partial' if unsupported_sprms or definition is None else 'stored'
    return {
        'status': effective_status,
        'geometry_status': 'stored' if definition is not None else 'missing_definition',
        'border_status': 'partial' if unsupported_sprms else 'stored_evidence',
        'column_count': column_count,
        'edges_twips': definition['edges_twips'] if definition is not None else None,
        'edges': definition['edges'] if definition is not None else None,
        'widths': definition['widths'] if definition is not None else [],
        'tc80_count': definition['tc80_count'] if definition is not None else 0,
        'columns_without_tc80': definition['columns_without_tc80'] if definition is not None else None,
        'cells': decorated_cells,
        'table_borders': row_borders,
        'table_alignment': alignment,
        'table_indent': indent,
        'inline_cell_border_overrides': inline_overrides,
        'unsupported_sprms': unsupported_sprms,
        'diagnostics': diagnostics,
    }
