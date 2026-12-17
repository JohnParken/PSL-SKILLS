"""Check preset-sensitive structure using only the public WPS review projection."""

MAX_EVIDENCE = 8
MAX_LINE_KINDS = 8
GEOMETRY_TOLERANCE_TWIPS = 10
BORDER_WIDTH_PT = 0.5
BORDER_WIDTH_TOLERANCE_PT = 0.0625
REVISION_FLAGS = ('inserted_revision', 'deleted_revision')
HIDDEN_FLAGS = ('hidden', 'field_hidden', 'web_hidden')
CELL_EDGES = ('top', 'left', 'bottom', 'right')


def _int(value):
    """Return an actual integer, excluding booleans."""
    return value if type(value) is int else None


def _measurement(value):
    """Read a stored twips value from a public property wrapper."""
    if isinstance(value, dict) and 'value' in value:
        value = value['value']
    if isinstance(value, dict):
        value = value.get('twips')
    return _int(value)


def _section_for(source_cp, sections):
    """Resolve an owning section only when the CP range proves it."""
    if not isinstance(sections, list) or not sections:
        return None
    cp = _int(source_cp)
    if cp is None:
        return sections[0] if len(sections) == 1 else None
    for section in sections:
        if not isinstance(section, dict):
            continue
        start = _int(section.get('cp_start'))
        end = _int(section.get('cp_end'))
        if start is not None and end is not None and start <= cp < end:
            return section
    return None


def _available_width(section):
    """Compute the stored page width after margins and gutter."""
    if not isinstance(section, dict):
        return None
    properties = section.get('properties')
    if not isinstance(properties, dict):
        return None
    values = [_measurement(properties.get(key)) for key in
              ('page_width', 'margin_left', 'margin_right', 'gutter')]
    if any(value is None for value in values):
        return None
    width, left, right, gutter = values
    available = width - left - right - gutter
    return available if available > 0 else None


def _sum_widths(widths):
    """Sum stored column widths without deriving unknown geometry."""
    if not isinstance(widths, list) or not widths:
        return None
    values = []
    for width in widths:
        value = _measurement(width)
        if value is None and isinstance(width, dict):
            value = _measurement(width.get('width'))
        if value is None:
            return None
        values.append(value)
    return sum(values)


def _row_width(row):
    """Return a row's stored grid width in twips."""
    if not isinstance(row, dict):
        return None
    formatting = row.get('format')
    if not isinstance(formatting, dict):
        return None
    edges = formatting.get('edges_twips')
    if isinstance(edges, list) and len(edges) >= 2:
        values = [_int(edge) for edge in edges]
        if all(value is not None for value in values):
            if all(left <= right for left, right in zip(values, values[1:])):
                return values[-1] - values[0]
            return None
    return _sum_widths(formatting.get('widths'))


def _table_groups(tables):
    """Associate rows only through explicit table group ranges."""
    if not isinstance(tables, dict):
        return []
    rows = tables.get('rows')
    groups = tables.get('groups')
    if not isinstance(rows, list):
        rows = []
    if not isinstance(groups, list):
        groups = []
    grouped = []
    seen = set()
    for group_position, group in enumerate(groups):
        if not isinstance(group, dict):
            continue
        first = _int(group.get('first_row_index'))
        count = _int(group.get('row_count'))
        if first is not None and count is not None and first >= 0 and count > 0:
            row_indices = list(range(first, min(first + count, len(rows))))
            seen.update(row_indices)
            missing_row_count = count - len(row_indices)
        else:
            row_indices = []
            missing_row_count = 1
        table_index = _int(group.get('table_index'))
        if table_index is None:
            table_index = group_position
        grouped.append({
            'group': group,
            'row_indices': row_indices,
            'table_index': table_index,
            'group_position': group_position,
            'missing_row_count': missing_row_count,
        })
    unassigned = [index for index in range(len(rows)) if index not in seen]
    if unassigned:
        grouped.append({
            'group': {'grouping_status': 'unknown'},
            'row_indices': unassigned,
            'table_index': None,
            'group_position': None,
            'missing_row_count': 0,
        })
    return grouped


def _geometry_checks(result, tables, groups):
    """Compare stored table widths with their owning section text widths."""
    examples = []
    checked = 0
    failed = 0
    unknown = 0
    sections = result.get('sections')
    rows = tables.get('rows', []) if isinstance(tables, dict) else []
    for item in groups:
        group = item['group']
        table_index = item['table_index']
        row_indices = item['row_indices']
        direct_width = _sum_widths(group.get('widths'))
        candidates = []
        if direct_width is not None:
            candidates.append((direct_width, None, group.get('source')))
        else:
            for row_index in row_indices:
                row = rows[row_index]
                width = _row_width(row)
                source = row.get('source') if isinstance(row, dict) else None
                candidates.append((width, row_index, source))
            unknown += item.get('missing_row_count', 0)
        if not candidates:
            if not item.get('missing_row_count'):
                unknown += 1
            if len(examples) < MAX_EVIDENCE:
                examples.append({'table_index': table_index, 'status': 'unknown',
                                 'reason': 'stored_table_width_unavailable'})
            continue
        for actual, row_index, source in candidates:
            source_cp = source.get('cp_start') if isinstance(source, dict) else None
            section = _section_for(source_cp, sections)
            expected = _available_width(section)
            if actual is None or expected is None:
                unknown += 1
                if len(examples) < MAX_EVIDENCE:
                    examples.append({'table_index': table_index, 'row_index': row_index,
                                     'actual_twips': actual, 'expected_twips': expected,
                                     'status': 'unknown'})
                continue
            checked += 1
            matches = actual <= expected + GEOMETRY_TOLERANCE_TWIPS
            if not matches:
                failed += 1
            if not matches and len(examples) < MAX_EVIDENCE:
                examples.append({'table_index': table_index, 'row_index': row_index,
                                 'actual_twips': actual, 'expected_twips': expected,
                                 'status': 'match' if matches else 'mismatch'})
    if not groups:
        return None
    ok = False if failed else None if unknown or not checked else True
    return {
        'actual': {'checked': checked, 'failed': failed, 'unverified': unknown,
                   'examples': examples},
        'expected': {'max_section_text_width_twips': 'page_width - margin_left - margin_right - gutter',
                     'tolerance_twips': GEOMETRY_TOLERANCE_TWIPS},
        'ok': ok,
        'reason': 'Some table widths or owning section dimensions are unavailable.'
        if unknown or not checked else None,
    }


def _row_fallback_edge(side, candidates, row_position, row_count, group_status,
                       cell_index, column_count):
    """Resolve an outer or inside row border only with known table position."""
    if not isinstance(candidates, list) or not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    if side == 'top' and 'top' in candidates and 'inside_horizontal' in candidates:
        if row_position is None:
            return None
        if row_position > 0:
            return 'inside_horizontal'
        return 'top' if group_status == 'stored' else None
    if side == 'bottom' and 'bottom' in candidates and 'inside_horizontal' in candidates:
        if row_position is None or row_count is None:
            return None
        if row_position < row_count - 1:
            return 'inside_horizontal'
        return 'bottom' if group_status == 'stored' else None
    if side == 'left' and 'left' in candidates and 'inside_vertical' in candidates:
        return 'inside_vertical' if cell_index > 0 else 'left'
    if side == 'right' and 'right' in candidates and 'inside_vertical' in candidates:
        if column_count is None:
            return None
        return 'inside_vertical' if cell_index < column_count - 1 else 'right'
    return None


def _border_measurement(border):
    """Classify one directly stored border as match, mismatch, or unknown."""
    if not isinstance(border, dict):
        return None, None
    value = border.get('value') if isinstance(border.get('value'), dict) else border
    line_type = value.get('line_type')
    width = value.get('width_pt')
    if line_type is None or line_type == 'none':
        return False, {'line_type': line_type or 'absent', 'width_pt': width}
    if line_type != 'single' or type(width) not in (int, float):
        if line_type != 'single':
            return False, {'line_type': line_type, 'width_pt': width}
        return None, {'line_type': line_type, 'width_pt': width}
    if width <= 0:
        return False, {'line_type': line_type, 'width_pt': width}
    matches = abs(width - BORDER_WIDTH_PT) <= BORDER_WIDTH_TOLERANCE_PT
    return matches, {'line_type': line_type, 'width_pt': width}


def _effective_border(row, cell, side, row_position, row_count, group_status,
                      cell_index, column_count):
    """Resolve explicit cell borders before stored row-border fallbacks."""
    cell_borders = cell.get('borders') if isinstance(cell, dict) else None
    record = cell_borders.get(side) if isinstance(cell_borders, dict) else None
    if isinstance(record, dict):
        status = record.get('status')
        if status == 'explicit' or 'line_type' in record or isinstance(record.get('value'), dict):
            return _border_measurement(record)
        if status != 'table_fallback':
            return None, None
        candidates = record.get('fallback_edges')
    else:
        return None, None
    edge = _row_fallback_edge(side, candidates, row_position, row_count,
                              group_status, cell_index, column_count)
    if edge is None:
        return None, None
    formatting = row.get('format') if isinstance(row, dict) else None
    row_borders = formatting.get('table_borders') if isinstance(formatting, dict) else None
    row_edges = row_borders.get('edges') if isinstance(row_borders, dict) else None
    if not isinstance(row_edges, dict) or edge not in row_edges:
        return None, None
    return _border_measurement(row_edges[edge])


def _border_checks(tables, groups):
    """Check stored effective cell edges while preserving unresolved fallback."""
    rows = tables.get('rows', []) if isinstance(tables, dict) else []
    checked = 0
    failed = 0
    unknown = 0
    examples = []
    for item in groups:
        group = item['group']
        group_status = group.get('grouping_status')
        row_indices = item['row_indices']
        row_count = len(row_indices)
        missing_rows = item.get('missing_row_count', 0)
        unknown += missing_rows
        if not row_indices and not missing_rows:
            unknown += 1
        for row_position, row_index in enumerate(row_indices):
            row = rows[row_index]
            formatting = row.get('format') if isinstance(row, dict) else None
            cells = formatting.get('cells') if isinstance(formatting, dict) else None
            if not isinstance(cells, list) or not cells:
                unknown += 1
                if len(examples) < MAX_EVIDENCE:
                    examples.append({'table_index': item['table_index'], 'row_index': row_index,
                                     'status': 'unknown', 'reason': 'stored_cell_borders_unavailable'})
                continue
            column_count = _int(formatting.get('column_count'))
            if column_count is None:
                column_count = len(cells)
            for cell_index, cell in enumerate(cells):
                for side in CELL_EDGES:
                    matches, actual = _effective_border(
                        row, cell, side, row_position, row_count, group_status,
                        cell_index, column_count)
                    if matches is None:
                        unknown += 1
                    else:
                        checked += 1
                        if not matches:
                            failed += 1
                    if matches is not True and len(examples) < MAX_EVIDENCE:
                        examples.append({
                            'table_index': item['table_index'], 'row_index': row_index,
                            'cell_index': cell_index, 'edge': side,
                            'actual': actual, 'status': 'unknown' if matches is None else
                            'match' if matches else 'mismatch',
                        })
    if not groups:
        return None
    ok = False if failed else None if unknown or not checked else True
    return {
        'actual': {'checked': checked, 'failed': failed, 'unverified': unknown,
                   'examples': examples},
        'expected': {'line_type': 'single', 'width_pt': BORDER_WIDTH_PT,
                     'width_tolerance_pt': BORDER_WIDTH_TOLERANCE_PT},
        'ok': ok,
        'reason': 'Some cell borders are unavailable or their row fallback is unresolved.'
        if unknown or not checked else None,
    }


def _outline_ranges(result):
    """Collect heading ranges and their observed outline levels."""
    baselines = result.get('role_baselines')
    deltas = result.get('deltas')
    if not isinstance(baselines, list):
        ranges = []
        for paragraph in result.get('paragraphs', []):
            if not isinstance(paragraph, dict):
                continue
            formatting = paragraph.get('format')
            outline = formatting.get('outline_level') if isinstance(formatting, dict) else None
            level = outline.get('value') if isinstance(outline, dict) else paragraph.get('stored_outline_level')
            level = _int(level)
            index = _int(paragraph.get('index'))
            if paragraph.get('role') == 'heading' and index is not None and level is not None and 0 <= level < 9:
                ranges.append((paragraph.get('section_index'), index, index, level))
        return sorted(ranges, key=lambda item: (item[0] or 0, item[1], item[2]))
    baseline_by_id = {item.get('id'): item for item in baselines
                      if isinstance(item, dict) and _int(item.get('id')) is not None}
    ranges = []
    for baseline in baselines:
        if not isinstance(baseline, dict) or baseline.get('role') != 'heading':
            continue
        level = _int(baseline.get('outline_level'))
        if level is None or not 0 <= level < 9:
            continue
        section = baseline.get('section_index')
        for span in baseline.get('paragraphs', []):
            if isinstance(span, list) and len(span) == 2:
                start, end = _int(span[0]), _int(span[1])
                if start is not None and end is not None and start <= end:
                    ranges.append((section, start, end, level))
    if isinstance(deltas, list):
        for delta in deltas:
            if not isinstance(delta, dict):
                continue
            baseline = baseline_by_id.get(delta.get('baseline_id'))
            if not isinstance(baseline, dict) or baseline.get('role') != 'heading':
                continue
            level = _int(baseline.get('outline_level'))
            section = baseline.get('section_index')
            if level is None or not 0 <= level < 9:
                continue
            for span in delta.get('paragraphs', []):
                if isinstance(span, list) and len(span) == 2:
                    start, end = _int(span[0]), _int(span[1])
                    if start is not None and end is not None and start <= end:
                        ranges.append((section, start, end, level))
    return sorted(ranges, key=lambda item: (item[0] or 0, item[1], item[2]))


def _detail_numbering(result):
    """Adapt detail-profile paragraph evidence to compact numbering records."""
    paragraphs = result.get('paragraphs')
    if not isinstance(paragraphs, list):
        return None
    items = []
    for paragraph in paragraphs:
        if not isinstance(paragraph, dict):
            continue
        kind = paragraph.get('numbering_kind')
        if kind not in ('native_list', 'text_prefix_candidate'):
            continue
        numbering = paragraph.get('numbering')
        if not isinstance(numbering, dict):
            numbering = {}
        items.append({
            'paragraph': paragraph.get('index'), 'kind': kind,
            'configuration_id': paragraph.get('configuration_id'),
            'configuration': numbering, 'section_index': paragraph.get('section_index'),
        })
    return items


def _numbering_checks(result, numbering_sections, outline):
    """Find adjacent mixed numbering and implausible hierarchy jumps."""
    numbering = result.get('numbering')
    if not isinstance(numbering, dict):
        detail_items = _detail_numbering(result)
        if detail_items is None:
            return [_outline_check(outline)] if outline else []
        items = detail_items
        configurations = {}
    else:
        raw_items = numbering.get('paragraphs')
        raw_configurations = numbering.get('configurations')
        items = raw_items if isinstance(raw_items, list) else []
        configurations = {
            item.get('id'): item for item in raw_configurations or []
            if isinstance(item, dict) and _int(item.get('id')) is not None
        } if isinstance(raw_configurations, list) else {}
    normalized = []
    for item in items:
        if not isinstance(item, dict):
            continue
        paragraph = _int(item.get('paragraph'))
        kind = item.get('kind')
        if paragraph is None or kind not in ('native_list', 'text_prefix_candidate'):
            continue
        config = item.get('configuration')
        if not isinstance(config, dict):
            config = configurations.get(item.get('configuration_id'), {})
        normalized.append({
            'paragraph': paragraph, 'kind': kind, 'configuration': config,
            'section_index': numbering_sections.get(paragraph, item.get('section_index')),
        })
    normalized.sort(key=lambda item: item['paragraph'])
    mixed_count = 0
    mixed_examples = []
    for previous, current in zip(normalized, normalized[1:]):
        adjacent = current['paragraph'] == previous['paragraph'] + 1
        same_section = (previous['section_index'] is not None
                        and previous['section_index'] == current['section_index'])
        if (adjacent and same_section and previous['kind'] != current['kind']):
            mixed_count += 1
            if len(mixed_examples) < MAX_EVIDENCE:
                mixed_examples.append([previous['paragraph'], current['paragraph']])
    native = [item for item in normalized if item['kind'] == 'native_list']
    jump_examples = []
    jump_count = 0
    unknown_native = 0
    for previous, current in zip(native, native[1:]):
        if current['paragraph'] != previous['paragraph'] + 1:
            continue
        previous_config = previous['configuration']
        current_config = current['configuration']
        if not isinstance(previous_config, dict) or not isinstance(current_config, dict):
            unknown_native += 1
            continue
        previous_level = _int(previous_config.get('ilvl'))
        current_level = _int(current_config.get('ilvl'))
        previous_identity = (previous_config.get('lfo_index'), previous_config.get('list_id'))
        current_identity = (current_config.get('lfo_index'), current_config.get('list_id'))
        if (previous_level is None or current_level is None
                or any(value is None for value in (*previous_identity, *current_identity))):
            unknown_native += 1
            continue
        if previous_identity != current_identity:
            continue
        if current_level > previous_level + 1:
            jump_count += 1
            if len(jump_examples) < MAX_EVIDENCE:
                jump_examples.append({
                    'paragraphs': [previous['paragraph'], current['paragraph']],
                    'levels': [previous_level, current_level],
                })
    outline_rule = _outline_check(outline if outline is not None else _outline_ranges(result))
    checks = []
    kinds = {item['kind'] for item in normalized}
    if len(kinds) > 1:
        first_native = next(item['paragraph'] for item in normalized if item['kind'] == 'native_list')
        first_typed = next(item['paragraph'] for item in normalized if item['kind'] == 'text_prefix_candidate')
        checks.append({
            'rule_id': 'numbering.mixed_representation',
            'actual': {'representation_counts': {
                kind: sum(item['kind'] == kind for item in normalized)
                for kind in ('native_list', 'text_prefix_candidate')},
                'adjacent_examples': mixed_examples, 'adjacent_count': mixed_count},
            'expected': 'A contiguous numbered sequence uses one stored numbering representation.',
            'ok': False,
            'severity': 'warning',
            'message': ('Native numbering and typed numbering candidates both occur. '
                        'Only adjacent evidence in the same section suggests they belong to one sequence.'),
            'location': {'paragraphs': mixed_examples[0]} if mixed_examples else
            {'paragraphs': [first_native, first_native], 'first_typed_candidate_paragraph': first_typed},
        })
    else:
        checks.append({'rule_id': 'numbering.mixed_representation', 'actual': sorted(kinds),
                       'expected': 'One stored numbering representation', 'ok': True})
    if jump_count:
        checks.append({
            'rule_id': 'numbering.native_list_level_jump',
            'actual': {'jumps': jump_count, 'examples': jump_examples},
            'expected': 'Adjacent items in the same native list increase by at most one level.',
            'ok': False, 'severity': 'warning',
            'location': {'paragraphs': jump_examples[0]['paragraphs']},
        })
    elif unknown_native:
        checks.append({
            'rule_id': 'numbering.native_list_level_jump',
            'actual': {'unverified_transitions': unknown_native},
            'expected': 'Adjacent items in the same native list increase by at most one level.',
            'ok': None, 'severity': 'warning',
            'reason': 'Stored list identity or level evidence is incomplete.',
        })
    else:
        checks.append({'rule_id': 'numbering.native_list_level_jump', 'actual': 0,
                       'expected': 'No observed native list level jumps', 'ok': True})
    checks.append(outline_rule)
    return checks


def _outline_check(outline):
    examples = []
    jumps = 0
    previous_by_section = {}
    for section, start, end, level in outline:
        if section in previous_by_section:
            previous_end, previous_level = previous_by_section[section]
            if level > previous_level + 1:
                jumps += 1
                if len(examples) < MAX_EVIDENCE:
                    examples.append({
                        'paragraphs': [previous_end, start],
                        'levels': [previous_level, level],
                        'heading_levels': [previous_level + 1, level + 1],
                    })
        previous_by_section[section] = (end, level)
    return {'rule_id': 'numbering.outline_level_jump',
            'actual': {'jumps': jumps, 'examples': examples},
            'expected': 'Consecutive observed heading levels do not skip an outline level.',
            'ok': not jumps, 'severity': 'warning',
            'location': {'paragraphs': examples[0]['paragraphs']} if examples else {}}


def _risk_checks(result):
    """Report stored revision and hidden-content evidence without changing status."""
    review = result.get('revision_and_hidden_text')
    if not isinstance(review, dict):
        return [{
            'rule_id': 'risks.revision_visibility', 'actual': None,
            'expected': 'Stored revision and hidden-text counters are available.',
            'ok': None, 'severity': 'warning',
            'reason': 'Revision and hidden-text evidence is absent from this projection.',
        }]
    if result.get('format') != 'ms_doc_subset':
        return [{
            'rule_id': 'risks.revision_visibility',
            'actual': {'format': result.get('format'), 'scope': review.get('scope')},
            'expected': 'Stored revision and hidden-text counters are available.',
            'ok': None, 'severity': 'warning',
            'reason': 'This container does not expose binary revision and hidden-text evidence.',
        }]
    values = {flag: _int(review.get(flag)) for flag in (*REVISION_FLAGS, *HIDDEN_FLAGS)}
    missing = [flag for flag, count in values.items() if count is None]
    revision_count = sum(values[flag] or 0 for flag in REVISION_FLAGS)
    hidden_count = sum(values[flag] or 0 for flag in HIDDEN_FLAGS)
    effective_verified = review.get('effective_view_verified') is True
    checks = []
    if revision_count or not effective_verified or missing:
        checks.append({
            'rule_id': 'risks.revision_visibility',
            'actual': {'counts': {key: value for key, value in values.items()
                                  if key in REVISION_FLAGS},
                       'effective_view_verified': review.get('effective_view_verified')},
            'expected': 'No stored inserted/deleted revision marks.',
            'ok': False if revision_count else None if missing else True,
            'severity': 'warning',
            'reason': 'Stored revision counters are incomplete.' if missing else None,
        })
    if review:
        checks.append({
            'rule_id': 'risks.hidden_content',
            'actual': {'counts': {key: value for key, value in values.items()
                                  if key in HIDDEN_FLAGS}},
            'expected': 'No stored hidden-text or hidden-field flags.',
            'ok': False if hidden_count else None if missing else True,
            'severity': 'warning',
            'reason': 'One or more hidden-text counters are unavailable.' if missing else None,
        })
    return checks


def _header_summary(result, emit):
    """Return compact stored header-slot evidence without asserting a layout."""
    headers = result.get('headers')
    if not isinstance(headers, dict) or not isinstance(headers.get('slots'), list):
        emit('headers.slots', result.get('headers'), 'stored header slots', ok=None,
             severity='warning', reason='Header slot evidence is unavailable.')
        return []
    slots = headers['slots']
    if headers.get('status') != 'stored_header_slots':
        emit('headers.slots', {'status': headers.get('status'), 'slot_count': len(slots)},
             'stored header slots', ok=None, severity='warning',
             reason='The header projection does not confirm stored slot mapping.')
    summary = []
    for slot in slots:
        if not isinstance(slot, dict):
            continue
        empty = slot.get('stored_empty')
        stored_content = 'unknown' if type(empty) is not bool else 'absent' if empty else 'present'
        line_counts = {}
        border_lines = slot.get('border_lines')
        if not isinstance(border_lines, list):
            border_lines = []
        for item in border_lines:
            border = item.get('border') if isinstance(item, dict) else None
            if not isinstance(border, dict):
                continue
            value = border.get('value') if isinstance(border.get('value'), dict) else border
            key = (value.get('line_type'), value.get('width_pt'))
            line_counts[key] = line_counts.get(key, 0) + 1
        lines = [
            {'line_type': key[0], 'width_pt': key[1], 'count': count}
            for key, count in list(line_counts.items())[:MAX_LINE_KINDS]
        ]
        border_present = slot.get('paragraph_bottom_border_present')
        border_state = ('unknown' if border_present is None else
                        'present' if border_present else 'absent')
        graphic = slot.get('undecoded_graphic_object')
        section = slot.get('section_index')
        emit('headers.line_state', border_state, 'known saved paragraph border and graphic evidence',
             ok=True if border_present is not None and graphic is False else None, section_index=section,
             reason='A graphic object or unresolved paragraph format prevents a conclusive header line check.'
             if border_present is None or graphic is not False else None)
        summary.append({
            'section_index': section, 'kind': slot.get('kind'),
            'stored_content': stored_content, 'paragraph_line_state': border_state,
            'lines': lines, 'line_kinds_omitted': max(0, len(line_counts) - len(lines)), 'graphic': graphic,
            'active_by_stored_settings': slot.get('active_by_stored_settings'),
            'inherited_from_section': slot.get('inherited_from_section'),
        })
    return summary


def check_structure(result, emit, *, numbering_sections=None, outline=None):
    """Check stored preset structure and return bounded header slot evidence.

    The function consumes only the public review projection. It does not read
    source bytes, parse documents, infer rendered layout, or change reader status.
    """
    if not isinstance(result, dict) or not callable(emit):
        raise TypeError('result must be a review dictionary and emit must be callable')
    tables = result.get('tables')
    groups = _table_groups(tables)
    for group in groups:
        table_index = group['table_index']
        location = {} if table_index is None else {'table_index': table_index + 1}
        geometry = _geometry_checks(result, tables, [group])
        emit('tables.geometry_width', geometry['actual'], geometry['expected'],
             ok=geometry['ok'], reason=geometry['reason'], **location)
        borders = _border_checks(tables, [group])
        emit('tables.border_appearance', borders['actual'], borders['expected'],
             ok=borders['ok'], reason=borders['reason'], **location)
    for check in _numbering_checks(result, numbering_sections or {}, outline):
        location = check.pop('location', {})
        emit(check.pop('rule_id'), check.pop('actual'), check.pop('expected'),
             ok=check.pop('ok'), **check, **location)
    for check in _risk_checks(result):
        emit(check.pop('rule_id'), check.pop('actual'), check.pop('expected'),
             ok=check.pop('ok'), **check)
    return _header_summary(result, emit)
