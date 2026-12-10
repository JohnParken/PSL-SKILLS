"""Bounded SttbfFfn and STSH structures for the binary format review."""
from dataclasses import dataclass

from wps_access import ParseError
from wps_binary_fib import require
from wps_review_sprms import iter_prls

MAX_FONTS = 2048
MAX_STYLES = 4093
MAX_STYLE_DEPTH = 32
STYLE_TYPES = {1: 'paragraph', 2: 'character', 3: 'table', 4: 'numbering'}
STYLE_GROUPS = {1: ('papx', 'chpx'), 2: ('chpx',), 3: ('tapx', 'papx', 'chpx'), 4: ('papx',)}


def utf16(region):
    """Strictly decode a bounded UTF-16LE region."""
    try:
        return bytes(region.data).decode('utf-16le')
    except UnicodeDecodeError as exc:
        raise ParseError('corrupt', region.location(exc.start), 'Invalid UTF-16LE formatting metadata') from exc


def read_fonts(region):
    """Decode the non-extended, counted FFN records (MS-DOC 2.9)."""
    if region is None:
        return []
    count = region.number(0, 2)
    require(count <= MAX_FONTS, region.location(), 'Font count budget exceeded', 'resource_limit')
    require(region.number(2, 2) == 0, region.location(2), 'Unexpected SttbfFfn extra bytes')
    cursor = 4
    fonts = []
    for index in range(count):
        size = region.number(cursor, 1)
        record = region.region(cursor + 1, size)
        names = record.region(39, size - 39)
        alias_at = record.number(4, 1)
        first_size = alias_at * 2 if alias_at else len(names.data)
        name = utf16(names.region(0, first_size))
        alias = utf16(names.region(first_size, len(names.data) - first_size)) if alias_at else None
        require(name.endswith('\0') and '\0' not in name[:-1] and len(name) > 1,
                names.location(), 'Invalid primary FFN name')
        require(alias is None or (alias.endswith('\0') and '\0' not in alias[:-1] and len(alias) > 1),
                names.location(first_size), 'Invalid alternate FFN name')
        fonts.append({'ftc': index, 'name': name[:-1], 'aliases': [alias[:-1]] if alias else [],
                      'charset_raw': record.number(3, 1), 'source': region.location(cursor)})
        cursor += size + 1
    require(cursor == len(region.data), region.location(cursor), 'Trailing bytes in SttbfFfn')
    return fonts


@dataclass
class Styles:
    """Stored style definitions with checked, base-first inheritance paths."""

    definitions: dict
    chains: dict
    fonts: dict

    def chain(self, index, kind, note, location):
        style = self.definitions.get(index)
        if style is None or style['type'] != kind:
            if index != 10 or kind != 'character':
                note('unresolved_style_reference', location, istd=index, style_type=kind)
            return ()
        return self.chains[index]

    def catalog(self):
        """Expose the style names and relationships without repeated SPRM arrays."""
        return [{key: value for key, value in style.items() if key != 'groups'} for style in self.definitions.values()]


def _read_style(record, base_size, index, note):
    kind_base = record.number(2, 2)
    kind, parent = kind_base & 15, kind_base >> 4
    require(kind in STYLE_TYPES, record.location(2), 'Invalid style type')
    count = record.number(4, 2) & 15
    chars = record.number(base_size, 2)
    name = record.region(base_size + 2, chars * 2)
    cursor = base_size + 2 + 2 * chars
    require(record.number(cursor, 2) == 0, record.location(cursor), 'Missing style name terminator')
    names = utf16(name).split(',')
    require(all(names) and all('\0' not in item for item in names), name.location(), 'Invalid style name/alias')
    cursor += 2
    keys = STYLE_GROUPS[kind]
    revision = base_size == 18 and bool(record.number(10, 2) & 0x1000)
    require(count <= len(keys) + int(revision) and (not revision or kind in (1, 2)),
            record.location(4), 'Invalid style UPX count')
    groups = {}
    for slot in range(count):
        size = record.number(cursor, 2)
        upx = record.region(cursor + 2, size)
        cursor += 2 + size + size % 2
        record.view(cursor, 0)
        if slot == len(keys):
            note('style_revision_view_unresolved', upx.location(), istd=index)
            continue
        key = keys[slot]
        if key == 'papx' and size:
            upx = upx.region(2, size - 2)
        groups[key] = tuple(iter_prls(upx))
    require(cursor == len(record.data), record.location(cursor), 'Trailing bytes in STD')
    return {'istd': index, 'name': names[0], 'aliases': names[1:], 'type': STYLE_TYPES[kind],
            'istd_base': None if parent == 0xFFF else parent, 'builtin_id': record.number(0, 2) & 0xFFF,
            'source': record.location(), 'groups': groups}


def _style_chains(definitions):
    chains = {}
    for index, definition in definitions.items():
        path = []
        seen = set()
        current = index
        while current is not None:
            require(current not in seen, definition['source'], 'Style inheritance cycle')
            require(len(path) < MAX_STYLE_DEPTH, definition['source'], 'Style inheritance depth exceeded', 'resource_limit')
            style = definitions.get(current)
            require(style is not None, definition['source'], 'Style base refers to an empty or absent entry')
            seen.add(current)
            path.append(style)
            current = style['istd_base']
        chains[index] = tuple(reversed(path))
    return chains


def read_styles(region, note):
    """Decode stylesheet defaults, defined slots and inheritance (MS-DOC 2.9)."""
    if region is None:
        note('stylesheet_missing', {'stage': 'STSH'})
        return Styles({}, {}, {})
    header_length = region.number(0, 2)
    header = region.region(2, header_length)
    header.view(0, 18)
    count, base_size = header.number(0, 2), header.number(2, 2)
    require(count <= MAX_STYLES, header.location(), 'Style count budget exceeded', 'resource_limit')
    require(count >= 15 and base_size in (10, 18), header.location(), 'Invalid stylesheet header')
    fonts = {key: header.number(offset, 2) for key, offset in
             (('font_ascii', 12), ('font_east_asian', 14), ('font_other', 16))}
    if header_length >= 20:
        fonts['font_complex_script'] = header.number(18, 2)
    cursor = 2 + header_length
    definitions = {}
    for index in range(count):
        size = region.number(cursor, 2)
        if size:
            definitions[index] = _read_style(region.region(cursor + 2, size), base_size, index, note)
        cursor += 2 + size
    require(cursor == len(region.data), region.location(cursor), 'Trailing bytes in STSH')
    return Styles(definitions, _style_chains(definitions), fonts)
