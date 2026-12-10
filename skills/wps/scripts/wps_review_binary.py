"""MS-DOC review input ownership, FKP loading and stored CP access."""
from bisect import bisect_right
from dataclasses import dataclass

from wps_access import ParseError, load_compound
from wps_binary_fib import (COMPRESSED_MAPPING, FC_LCB_START, MAX_OBJECT_MARKERS, FibHeader, Region,
                            parse_clx_pieces, parse_fib_header, require, validate_stream_inputs)
from wps_binary_headers import header_sections
from wps_binary_shapes import DGG_INFO_PAIR, HEADER_SPA_PAIR, PLCF_SPA_PAIR, shape_anchors
from wps_binary_table_fkp import FkpPropertyReader, init_bte
from wps_binary_tables import MAX_PROPERTY_BYTES, TableScanOptions
from wps_msdoc_charprops import inspect_character_properties
from wps_paragraph_sources import paragraph_cp_ranges
from wps_review_sprms import iter_prls

FONT_PAIR = 15
STYLE_PAIR = 1
DOP_PAIR = 31
LIST_PAIR = 73
LFO_PAIR = 74
PAPX_PAIR = 13
CHPX_PAIR = 12
REVIEW_PAIRS = (STYLE_PAIR, 6, 11, CHPX_PAIR, PAPX_PAIR, FONT_PAIR, DOP_PAIR, 33,
                PLCF_SPA_PAIR, HEADER_SPA_PAIR, DGG_INFO_PAIR, LIST_PAIR, LFO_PAIR)
MAX_METADATA_BYTES = 4 * 1024 * 1024
MAX_FORMAT_SEGMENTS = 131072


@dataclass
class StoredText:
    """Convert between stored CPs and FIB-validated physical piece ranges."""

    fib: FibHeader
    pieces: list
    positions: tuple
    prms: list

    def piece_index(self, cp):
        return bisect_right(self.positions, cp) - 1

    def read_unit(self, cp):
        index = self.piece_index(cp)
        start, _, stride, _ = self.pieces[index]
        return self.fib.word.number(start + (cp - self.positions[index]) * stride, stride)

    def read(self, left, right):
        if right <= left:
            return ''
        data = bytearray()
        index = self.piece_index(left)
        while index < len(self.pieces) and self.positions[index] < right:
            start, _, stride, _ = self.pieces[index]
            begin = max(self.positions[index], left)
            end = min(self.positions[index + 1], right)
            piece = self.fib.word.view(start + (begin - self.positions[index]) * stride, (end - begin) * stride)
            if stride == 1:
                data.extend(bytes(piece).decode('latin1').translate(COMPRESSED_MAPPING).encode('utf-16le'))
            else:
                data.extend(piece)
            index += 1
        try:
            return data.decode('utf-16le')
        except UnicodeDecodeError as exc:
            raise ParseError('corrupt', {'cp': left + exc.start // 2, 'stream': 'WordDocument'}, 'Invalid stored UTF-16 text') from exc

    def paragraphs(self, left, right):
        text = self.read(left, right)
        try:
            paragraphs = paragraph_cp_ranges(text, left, delimiters='\r\x07\x0c')
        except ValueError as exc:
            raise ParseError('resource_limit', {'stream': 'WordDocument', 'cp': left}, str(exc)) from exc
        return paragraphs, text


def table_regions(fib):
    """Reserve disjoint FIB-owned ranges before interpreting local contents."""
    regions = {}
    for pair in REVIEW_PAIRS:
        ptr = FC_LCB_START + 8 * pair
        size = fib.word.number(ptr + 4)
        if size:
            regions[pair] = fib.table.region(fib.word.number(ptr), size)
    spans = sorted((region.base, region.base + len(region.data)) for region in regions.values())
    require(all(left[1] <= right[0] for left, right in zip(spans, spans[1:])),
            fib.table.location(), 'Overlapping review Table Stream ranges')
    require(sum(len(regions[pair].data) for pair in (STYLE_PAIR, FONT_PAIR, DOP_PAIR, LIST_PAIR, LFO_PAIR) if pair in regions)
            <= MAX_METADATA_BYTES, fib.table.location(), 'Formatting metadata byte budget exceeded', 'resource_limit')
    return regions, spans


def list_tail(fib, plf_lst):
    """Bound appended LVLs by the next FIB-owned span and review byte budget."""
    if plf_lst is None:
        return None
    tail_start = plf_lst.base + len(plf_lst.data)
    stop = len(fib.table.data)
    for pair in range(fib.pair_count):
        if pair in (0, LIST_PAIR, 87):
            continue
        ptr = FC_LCB_START + 8 * pair
        start, size = fib.word.number(ptr), fib.word.number(ptr + 4)
        if size and tail_start <= start < stop and size <= len(fib.table.data) - start:
            stop = start
    return fib.table.region(tail_start, stop - tail_start)


def _reserve_other(ranges, regions, excluded):
    region = regions.get(excluded)
    if region is None:
        return ranges
    return [span for span in ranges if span[0] != region.base]


@dataclass
class ReviewInput:
    """Validated stored structures used by the review projection."""

    text: StoredText
    regions: dict
    header_mapping: object
    paragraph_fkp: FkpPropertyReader
    character_runs: list
    shape_cps: list
    unlocated_header_graphics: bool


def load_binary_review(data, compatibility, note):
    compound = load_compound(data, compatibility)
    require(not any(len(path) == 1 and path[0].casefold() in ('workbook', 'book') for path in compound.streams),
            {'stage': 'routing'}, 'Ambiguous document and workbook payloads', 'unsupported')
    validate_stream_inputs(compound.streams, text_policy='strict', field_policy='cached_result',
                           object_policy='placeholder', hidden_text='annotate', binary_paragraph_sources=False,
                           content_only=False, maximum=True, include_image_bytes=False)
    for issue in compound.issues:
        note(issue['code'], {key: issue[key] for key in ('stream', 'offset') if key in issue})
    fib = parse_fib_header(compound.streams, Region, True)
    if fib.missing_extension:
        note('fib_extension_missing', fib.word.location(fib.extension_offset))
    _, _, pieces, positions, _, prms = parse_clx_pieces(fib, True)
    stored = StoredText(fib, pieces, positions, prms)
    for index, prm in enumerate(prms):
        if prm:
            note('piece_prm_not_applied', {'stream': 'WordDocument', 'cp': positions[index]}, raw_prm=prm)
    regions, ranges = table_regions(fib)
    header_start = fib.main_count + fib.other_counts[0]
    headers = header_sections(fib.word, fib.table, header_start, fib.other_counts[1], fib.main_count, stored.read_unit, require,
                              fib_end=fib.fib_end, cb_mac=fib.cb_mac, text_spans=[(p[0], p[1]) for p in pieces],
                              allow_empty_story=True)
    if headers and headers['mapping_status'] == 'unused_empty_header_table':
        note('unused_empty_header_table', regions[11].location())
    if fib.other_counts[1] and (not headers or not headers['slots']):
        note('unmapped_header_story', {'stream': 'WordDocument', 'cp': header_start})
    if any(count for index, count in enumerate(fib.other_counts) if index != 1):
        note('other_story_formatting_out_of_scope', {'stream': 'WordDocument'})
    sepx = [(item['offset'], item['offset'] + item['size']) for item in (headers or {}).get('word_ranges', ())]
    char_props = inspect_character_properties(
        fib.word, fib.table, pieces, positions, fib.fib_end, _reserve_other(ranges, regions, CHPX_PAIR),
        review_end=fib.cb_mac, word_ranges=sepx,
    )
    runs = char_props['runs']
    last_cp = 0
    for run in runs:
        require(run['cp_start'] >= last_cp, run['source'], 'Overlapping character FKP CP ranges')
        grp = run.pop('review_group')
        run['prls'] = tuple(iter_prls(grp)) if grp is not None else ()
        last_cp = run['cp_end']
    if CHPX_PAIR not in regions and fib.main_count:
        note('character_bte_missing', fib.word.location(FC_LCB_START + 8 * CHPX_PAIR))
    length, bte, limits = init_bte(fib.word, fib.table, _reserve_other(ranges, regions, PAPX_PAIR), True, False, {}, require)
    data_stream = compound.streams.get(('Data',))
    options = TableScanOptions(word_ranges=sepx + char_props.get('fkp_ranges', []),
                               data_region=None if data_stream is None else Region(data_stream, 'Data'))
    helpers = {'require': require}
    if compatibility != 'strict':
        helpers['papx_padding'] = lambda location: note('papx_trailing_zero_padding', location)
    fkp = FkpPropertyReader(word=fib.word, bte=bte, fc_limits=limits, length=length, pieces=pieces, positions=positions,
                            fib_end=fib.fib_end, options=options, limits={'max_property_bytes': MAX_PROPERTY_BYTES},
                            helpers=helpers, result={'external_property_references': []}, review_end=fib.cb_mac)
    fkp.load_review_pages()
    if not length and fib.main_count:
        note('paragraph_bte_missing', fib.word.location(FC_LCB_START + 8 * PAPX_PAIR))
    shape_cps = set()
    unresolved_header_shapes = False
    for start, count, pair in ((0, fib.main_count, PLCF_SPA_PAIR), (header_start, fib.other_counts[1], HEADER_SPA_PAIR)):
        anchors = shape_anchors(fib.word, fib.table, start, count, stored.read_unit, _reserve_other(ranges, regions, pair),
                                header=pair == HEADER_SPA_PAIR, recover_mismatched=True)
        shape_cps.update(anchors)
        for issue in getattr(anchors, 'issues', ()):
            note(issue['code'], {'stream': issue['stream'], 'offset': issue['offset'], 'cp': issue['cp']})
            unresolved_header_shapes |= pair == HEADER_SPA_PAIR
    require(len(shape_cps) <= 2 * MAX_OBJECT_MARKERS, fib.word.location(), 'Review shape anchor budget exceeded', 'resource_limit')
    if shape_cps or unresolved_header_shapes or DGG_INFO_PAIR in regions:
        note('undecoded_graphic_object', {'stage': 'OfficeArt'})
    if fib.other_counts[5]:
        unresolved_header_shapes = True
    if DGG_INFO_PAIR in regions and not shape_cps:
        unresolved_header_shapes = True
    return ReviewInput(stored, regions, headers, fkp, runs, sorted(shape_cps), unresolved_header_shapes)
