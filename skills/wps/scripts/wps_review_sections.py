"""Decode stored section settings and header paragraph-rule evidence."""
from bisect import bisect_left

from wps_binary_fib import require
from wps_review_format import property_value
from wps_review_sprms import bool8, iter_prls, signed, twips

SECTION_TWIPS = {0xB01F: 'page_width', 0xB020: 'page_height', 0xB021: 'margin_left', 0xB022: 'margin_right',
                 0xB025: 'gutter', 0xB017: 'header_distance', 0xB018: 'footer_distance', 0x900C: 'column_spacing'}
SECTION_BOOL = {0x300A: 'different_first_page', 0x3005: 'columns_evenly_spaced', 0x3019: 'column_separator',
                0x322A: 'right_to_left_gutter'}
BREAK_TYPES = ('continuous', 'new_column', 'next_page', 'even_page', 'odd_page')


def _defaults():
    return {
        'page_width': twips(12240), 'page_height': twips(15840), 'orientation': 'portrait',
        'margin_top': None, 'margin_bottom': None, 'margin_left': None, 'margin_right': None,
        'gutter': twips(0), 'right_to_left_gutter': False, 'header_distance': None, 'footer_distance': None,
        'different_first_page': False, 'column_count': 1, 'columns_evenly_spaced': True, 'column_spacing': None,
        'column_separator': False, 'section_break': 'next_page',
    }


def _section_value(sprm, operand):
    if sprm in SECTION_BOOL:
        return SECTION_BOOL[sprm], bool8(operand)
    if sprm in SECTION_TWIPS:
        raw = operand.number(0, 2)
        if sprm in (0xB01F, 0xB020):
            require(144 <= raw <= 31680, operand.location(), 'Invalid page dimension')
        if sprm == 0x900C:
            require(raw <= 31680, operand.location(), 'Invalid column spacing')
        return SECTION_TWIPS[sprm], twips(raw)
    if sprm in (0x9023, 0x9024):
        raw = signed(operand)
        require(abs(raw) <= 31665, operand.location(), 'Invalid vertical margin')
        return ('margin_top' if sprm == 0x9023 else 'margin_bottom'), {
            **twips(abs(raw)), 'mode': 'fixed' if raw < 0 else 'minimum', 'raw_twips': raw,
        }
    if sprm == 0x301D:
        raw = operand.number(0, 1)
        require(raw in (1, 2), operand.location(), 'Invalid page orientation')
        return 'orientation', 'portrait' if raw == 1 else 'landscape'
    if sprm == 0x500B:
        raw = operand.number(0, 2)
        require(raw < 44, operand.location(), 'Invalid column count')
        return 'column_count', raw + 1
    if sprm == 0x3009:
        raw = operand.number(0, 1)
        require(raw < len(BREAK_TYPES), operand.location(), 'Invalid section break')
        return 'section_break', BREAK_TYPES[raw]
    return None


def section_properties(region, note):
    properties = {key: property_value(value) for key, value in _defaults().items()}
    if region is None:
        return properties
    custom = {}
    for sprm, operand in iter_prls(region):
        if sprm in (0xF203, 0xF204):
            column = operand.number(0, 1)
            raw = operand.number(1, 2)
            require(column < 44 and (718 if sprm == 0xF203 else 0) <= raw <= 31680,
                    operand.location(), 'Invalid explicit section column geometry')
            key = 'width' if sprm == 0xF203 else 'space_after'
            custom.setdefault(column, {})[key] = property_value(twips(raw), 'direct', operand, sprm)
            continue
        decoded = _section_value(sprm, operand)
        if decoded is None:
            note('uninterpreted_sprm', operand.location(), group='SEPX', sprm=hex(sprm))
            continue
        key, value = decoded
        properties[key] = property_value(value, 'direct', operand, sprm)
    if not properties['columns_evenly_spaced']['value']:
        count = properties['column_count']['value']
        require(all(index < count for index in custom), region.location(), 'Section column out of range')
        if count > 1 and any('width' not in custom.get(index, {}) for index in range(count)):
            note('section_column_widths_incomplete', region.location())
        properties['custom_columns'] = property_value(
            [{'index': index, **custom[index]} for index in sorted(custom)], 'direct')
    return properties


def read_sections(fib, mapping, dop, note):
    sections = []
    properties_cache = {}
    for stored in (mapping or {}).get('sections', ()):
        raw = stored['properties']
        key = (raw['offset'], raw['size'])
        if key not in properties_cache:
            region = fib.word.region(raw['offset'] + 2, raw['size']) if raw['offset'] is not None else None
            properties_cache[key] = section_properties(region, note)
        sections.append({'index': stored['index'] + 1, **stored['main_range'],
                         'source': stored['source'], 'properties': properties_cache[key]})
    if not sections:
        sections.append({'index': 1, 'cp_start': 0, 'cp_end': fib.main_count, 'source': None,
                         'properties': section_properties(None, note)})
    document = {'section_count': len(sections),
                'different_odd_even_pages': property_value(bool(dop.number(0, 2) & 1), 'direct') if dop else property_value(None)}
    first = sections[0]['properties']
    document['common_section_properties'] = {
        key: item['value'] for key, item in first.items() if item['value'] is not None
        and all(section['properties'].get(key, {}).get('value') == item['value'] for section in sections[1:])
    }
    return document, sections


def header_rules(mapping, starts, paragraphs, shape_cps, *, unknown_shapes, even_pages, sections, reserve):
    """Report effective stored bottom borders and linked-slot provenance."""
    if not mapping or not mapping['slots']:
        return {'status': mapping['mapping_status'] if mapping else 'mapping_unavailable', 'slots': []}
    slots = []
    previous = {}
    for slot in mapping['slots']:
        kind = slot['kind']
        if not kind.endswith('_header'):
            continue
        start, end = (slot['content_range'][key] for key in ('cp_start', 'cp_end'))
        first, stop = bisect_left(starts, start), bisect_left(starts, end)
        inherited = previous.get(kind) if slot['empty'] else None
        saved = paragraphs[first:stop]
        borders = []
        for paragraph in saved:
            bottom = paragraph['border_bottom']
            if bottom['value']['line_type'] != 'none':
                borders.append({'cp_start': paragraph['cp_start'], 'border': bottom})
        index = slot['section_index'] + 1
        title_page = sections[index - 1]['properties']['different_first_page']['value']
        pos = bisect_left(shape_cps, start)
        has_shape = pos < len(shape_cps) and shape_cps[pos] < slot['stored_range']['cp_end']
        current = {
            'section_index': index, 'kind': kind, 'cp_start': start, 'cp_end': end, 'source': slot['source'],
            'active_by_stored_settings': title_page if kind == 'first_header' else even_pages if kind == 'even_header' else True,
            'stored_empty': slot['empty'], 'inherited_from_section': None, 'border_lines': borders,
            'paragraph_bottom_border_present': bool(borders) if borders or all(item['verified_papx'] for item in saved) else None,
            'undecoded_graphic_object': has_shape or (unknown_shapes and not slot['empty']),
        }
        if inherited:
            for key in ('border_lines', 'paragraph_bottom_border_present', 'undecoded_graphic_object'):
                current[key] = inherited[key]
            if not inherited['stored_empty'] or inherited['inherited_from_section'] is not None:
                current['inherited_from_section'] = inherited['inherited_from_section'] or inherited['section_index']
        if current['undecoded_graphic_object']:
            current['diagnostic'] = '存在未解码图形对象，页眉线可能为形状而非段落边框'
        reserve(current)
        previous[kind] = current
        slots.append(current)
    return {'status': 'stored_header_slots', 'scope': 'decoded_paragraph_bottom_borders', 'slots': slots}
