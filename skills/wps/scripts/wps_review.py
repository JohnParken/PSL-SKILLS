"""Read-only format review projections for WPS-family documents."""
from bisect import bisect_right
from collections import Counter
import re

from wps_binary_fib import require
from wps_binary_tables import TableScanOptions, inspect_tables
from wps_cfb import MAX_FILE_BYTES, SIGNATURE
from wps_maximum_pages import canonical
from wps_review_binary import (DOP_PAIR, FONT_PAIR, LFO_PAIR, LIST_PAIR, MAX_FORMAT_SEGMENTS, PAPX_PAIR, STYLE_PAIR,
                               list_tail, load_binary_review, table_regions)
from wps_review_format import CharacterFormatting, apply_paragraph, paragraph_defaults, property_value
from wps_review_sections import header_rules, read_sections
from wps_review_sprms import iter_prls, twips
from wps_review_styles import read_fonts, read_styles

MAX_DIAGNOSTICS = 128
MAX_REVIEW_RESULT_BYTES = 32 * 1024 * 1024
MAX_TABLE_CELLS = 100000
MAX_APPLIED_OPERANDS = 2_000_000
REVISION_FLAGS = ('inserted_revision', 'deleted_revision', 'hidden', 'field_hidden', 'web_hidden')
VISUAL_LIMITATIONS = {
    'visual_pagination_verified': False, 'visual_page_numbers_verified': False,
    'text_graphic_overlap_verified': False, 'rendered_list_numbering_verified': False,
}
MANUAL_NUMBER = re.compile(r'^\s*(?:第[零〇一二三四五六七八九十百千0-9]+[章节条]|[一二三四五六七八九十0-9]+[、．.]|[（(][一二三四五六七八九十0-9]+[）)])')


class Diagnostics:
    """Keep bounded examples plus exact counts even for repetitive input."""

    def __init__(self):
        self.first_by_code = {}
        self.additional = []
        self.counts = Counter()
        self.examples = set()

    @property
    def items(self):
        first = list(self.first_by_code.values())[:MAX_DIAGNOSTICS]
        return first + self.additional[:MAX_DIAGNOSTICS - len(first)]

    def note(self, code, location, **evidence):
        self.counts[code] += 1
        if code in self.first_by_code and len(self.additional) >= MAX_DIAGNOSTICS:
            return
        record = {'code': code, 'location': location, **evidence}
        identity = canonical(record)
        if identity in self.examples:
            return
        self.examples.add(identity)
        if code not in self.first_by_code:
            self.first_by_code[code] = record
        else:
            self.additional.append(record)


def parse_range(raw):
    """Accept an inclusive 1-based range, with bounded integer conversion."""
    require(isinstance(raw, str) and re.fullmatch(r'[0-9]{1,9}:[0-9]{1,9}', raw.strip()) is not None,
            {'stage': 'options'}, 'Expected --paragraph-range START:END (e.g. 3:8)', 'invalid_argument')
    start, end = map(int, raw.strip().split(':'))
    require(1 <= start <= end, {'stage': 'options'}, 'Expected 1 <= START <= END', 'invalid_argument')
    return start, end


def _values(formatting):
    return {key: item['value'] for key, item in formatting.items()}


def _payload(profile, detected, source, diag):
    diag.note('visual_layout_unverified', {'stage': 'review'})
    return {'schema_version': 'wps_review_v2' if profile == 'review' else 'wps_review_details_v1',
            'profile': profile, 'reading_mode': profile, 'status': 'partial', 'partial': True, 'format': detected, 'source': source,
            'producer_verified': False, 'next_arguments': None}


class ParagraphFormatting:
    """Resolve PAR properties at the paragraph mark and character style at each CHPX group."""

    def __init__(self, review_input, styles, fonts, lists, note):
        self.input = review_input
        self.styles = styles
        self.lists = lists
        self.note = note
        self.applied_operands = 0
        self.character = CharacterFormatting(styles, fonts, note, self.charge)
        self.pap_defaults = paragraph_defaults()
        self.runs = review_input.character_runs
        self.run_starts = [run['cp_start'] for run in self.runs]
        self.segments = 0
        self.list_prls = {}

    def charge(self, count):
        self.applied_operands += count
        require(self.applied_operands <= MAX_APPLIED_OPERANDS, {'stage': 'review'},
                'Review property evaluation budget exceeded', 'resource_limit')

    def _list_formatting(self, ilfo, ilvl, formatting, location):
        if ilfo in (0, -2047) or ilvl == 12:
            return
        style_id, region = self.lists.paragraph_formatting(ilfo, ilvl)
        if style_id is not None:
            for style in self.styles.chain(style_id, 'paragraph', self.note, location):
                prls = style['groups'].get('papx', ())
                self.charge(len(prls))
                apply_paragraph(formatting, prls, self.note,
                                source='style', istd=style['istd'], preserve_indents=ilfo < 0)
        if region is not None:
            key = region.base
            if key not in self.list_prls:
                self.list_prls[key] = tuple(iter_prls(region))
            self.charge(len(self.list_prls[key]))
            apply_paragraph(formatting, self.list_prls[key], self.note, source='direct', preserve_indents=ilfo < 0)

    def paragraph(self, location, preview, table_style=None):
        start, end = location['cp_start'], location['cp_end']
        mark = location['text_cp_end']
        group = self.input.paragraph_fkp.properties(mark, start) if mark < end else None
        source = group['source'] if group else {'stream': 'WordDocument', 'cp': mark}
        if group is None:
            self.note('paragraph_properties_not_mapped', source)
        prls = group['prls'] if group else ()
        self.charge(len(prls))
        index = group['istd'] if group else 0
        direct_start = 0
        formatting = self.pap_defaults.copy()
        char_base = self.character.defaults.copy()
        if table_style is not None:
            self._apply_style_chain(formatting, char_base, table_style, 'table', source)
        for position, (sprm, operand) in enumerate(prls):
            if sprm == 0x4600:
                index = operand.number(0, 2)
                direct_start = position + 1
        self._apply_style_chain(formatting, char_base, index, 'paragraph', source)
        apply_paragraph(formatting, prls[direct_start:], self.note, source='direct')
        for sprm, operand in prls[:direct_start]:
            if (sprm >> 10) & 7 != 5:
                self.note('paragraph_style_reset_preceding_operands', operand.location(), sprm=hex(sprm))
        definition = self.styles.definitions.get(index)
        builtin = definition.get('builtin_id') if definition else None
        if builtin is not None and 1 <= builtin <= 9:
            formatting['outline_level'] = property_value(builtin - 1, 'style', istd=index)
        elif definition is None and 1 <= index <= 9:
            formatting['outline_level'] = property_value(index - 1, 'style', istd=index)
        ilfo, ilvl = (formatting[key]['value'] for key in ('list_override_index', 'list_level'))
        self._list_formatting(ilfo, ilvl, formatting, source)
        list_info = self.lists.describe(ilfo, ilvl)
        if ilfo not in (0, -2047):
            numbering = list_info
            numbering_kind = 'native_list'
        else:
            prefix = MANUAL_NUMBER.match(preview)
            numbering = {'prefix': prefix.group().strip()} if prefix else None
            numbering_kind = 'text_prefix_candidate' if prefix else 'none_observed'
        result = {'index': location['index'] + 1, 'cp_start': start, 'cp_end': end, 'text_cp_end': mark,
                  'paragraph_style': {'istd': index, 'name': definition['name'] if definition else None},
                  'source': source, 'verified_papx': group is not None and not self.input.text.prms[self.input.text.piece_index(mark)],
                  'format': formatting,
                  'numbering': numbering, 'numbering_kind': numbering_kind}
        return result, char_base

    def _apply_style_chain(self, formatting, char_base, index, kind, source):
        chain = self.styles.chain(index, kind, self.note, source)
        for style in chain:
            builtin = style.get('builtin_id')
            if kind == 'paragraph' and builtin is not None and 1 <= builtin <= 9:
                formatting['outline_level'] = property_value(builtin - 1, 'style', istd=style['istd'])
            prls = style['groups'].get('papx', ())
            self.charge(len(prls))
            apply_paragraph(formatting, prls, self.note, source='style', istd=style['istd'])
        self.character.apply_styles(char_base, chain)

    def character_runs(self, paragraph, base):
        start, end = paragraph['cp_start'], paragraph['cp_end']
        cursor = start
        index = max(0, bisect_right(self.run_starts, start) - 1)
        while cursor < end:
            self.segments += 1
            require(self.segments <= MAX_FORMAT_SEGMENTS, {'cp': cursor, 'stream': 'WordDocument'},
                    'Review CP segment budget exceeded', 'resource_limit')
            while index < len(self.runs) and self.runs[index]['cp_end'] <= cursor:
                index += 1
            run = self.runs[index] if index < len(self.runs) else None
            if run is None or cursor < run['cp_start']:
                stop = min(end, run['cp_start']) if run is not None else end
                source = {'stream': 'WordDocument', 'cp': cursor}
                self.note('character_properties_not_mapped', source)
                char_style, formatting = 10, base
                verified = False
            else:
                stop = min(end, run['cp_end'])
                source = run['source']
                char_style, formatting = self.character.direct(base, run['prls'])
                verified = not self.input.text.prms[source['piece']]
            yield {'cp_start': cursor, 'cp_end': stop, 'character_style_istd': char_style, 'source': source,
                   'verified_chpx_without_piece_override': verified, 'format': formatting}
            cursor = stop


class FormatSummary:
    """Group comparable body paragraphs by section, role and decoded format."""

    def __init__(self):
        self.groups = {}
        self.numbering = {'configurations': [], 'paragraphs': []}
        self.numbering_ids = {}
        self.flags = Counter()
        self.result_bytes = 0

    def reserve(self, value):
        self.result_bytes += len(canonical(value).encode('utf-8'))
        require(self.result_bytes <= MAX_REVIEW_RESULT_BYTES, {'stage': 'review'},
                'Review result byte budget exceeded; narrow the range for detail', 'resource_limit')

    def _record_numbering(self, paragraph):
        kind = paragraph['numbering_kind']
        info = paragraph['numbering'] or {}
        item = {'paragraph': paragraph['index'], 'kind': kind}
        if kind == 'native_list':
            key = canonical(info)
            configuration_id = self.numbering_ids.get(key)
            if configuration_id is None:
                configuration_id = len(self.numbering['configurations']) + 1
                configuration = {'id': configuration_id, **info}
                self.reserve(configuration)
                self.numbering_ids[key] = configuration_id
                self.numbering['configurations'].append(configuration)
            item['configuration_id'] = configuration_id
        else:
            item.update(info)
        self.reserve(item)
        self.numbering['paragraphs'].append(item)

    def record(self, paragraph, runs, *, collect_evidence=False):
        found = {}
        weight = Counter()
        mark = paragraph['text_cp_end']
        verified = True
        marked_flags = set() if collect_evidence else None
        for run in runs:
            units = max(0, min(mark, run['cp_end']) - run['cp_start'])
            for flag in REVISION_FLAGS:
                if run['format'][flag]['value']:
                    self.flags[flag] += units
                    if marked_flags is not None and units:
                        marked_flags.add(flag)
            if units:
                if collect_evidence:
                    verified &= run['verified_chpx_without_piece_override']
                values = {key: value for key, value in _values(run['format']).items() if key not in REVISION_FLAGS}
                key = canonical(values)
                found.setdefault(key, values)
                weight[key] += units
        if paragraph['numbering_kind'] != 'none_observed':
            self._record_numbering(paragraph)
        if paragraph['role'] == 'table_row_mark':
            return None
        role = (paragraph['section_index'], paragraph['role'], paragraph['paragraph_style']['istd'],
                paragraph['format']['outline_level']['value'])
        values = {'paragraph_format': _values(paragraph['format']),
                  'character_formats': [found[key] for key in sorted(found, key=lambda key: (-weight[key], key))]}
        key = canonical(values)
        variants = self.groups.setdefault(role, {})
        if key not in variants:
            self.reserve(values)
            variants[key] = {'format': values, 'paragraphs': []}
        evidence = variants[key]['paragraphs']
        if evidence and evidence[-1][1] == paragraph['index'] - 1:
            evidence[-1][1] += 1
        else:
            evidence.append([paragraph['index'], paragraph['index']])
        return values['character_formats'], verified, marked_flags

    def result(self):
        baselines, deltas = [], []
        for (section, role, style, level), variants in sorted(self.groups.items()):
            def order(variant):
                ranges = variant['paragraphs']
                return -sum(end - start + 1 for start, end in ranges), ranges[0][0]

            baseline, *others = sorted(variants.values(), key=order)
            baseline_id = len(baselines) + 1
            baselines.append({'id': baseline_id, 'section_index': section, 'role': role, 'istd': style,
                              'outline_level': level, **baseline})
            for variant in others:
                before, current = baseline['format'], variant['format']
                changes = {key: value for key, value in current['paragraph_format'].items() if before['paragraph_format'][key] != value}
                delta = {'baseline_id': baseline_id, 'paragraphs': variant['paragraphs'], 'changed_paragraph_format': changes}
                if before['character_formats'] != current['character_formats']:
                    delta['character_formats'] = current['character_formats']
                deltas.append(delta)
        return baselines, deltas

    def revision_summary(self):
        return {'scope': 'body_or_requested_body_range', 'unit': 'stored_utf16_cp', 'effective_view_verified': False,
                **{flag: self.flags[flag] for flag in REVISION_FLAGS}}


def _table_formats(stored, body, note, summary, repeating_headers=None):
    """Reuse checked row-mark and table grouping evidence from the main reader."""
    if '\x07' not in body:
        return [], [], 'no_stored_table_markers'
    from wps_review_tables import decode_row, repeating_header_flag
    text = stored.text
    fib = text.fib
    _, ranges = table_regions(fib)
    papx_base = stored.regions[PAPX_PAIR].base if PAPX_PAIR in stored.regions else -1
    options = TableScanOptions(piece_prms=text.prms, data_region=stored.paragraph_fkp.data_region,
                               table_ranges=tuple(span for span in ranges if span[0] != papx_base),
                               word_ranges=stored.paragraph_fkp.word_ranges, include_layout=False)
    evidence = inspect_tables(body, 0, fib.word, fib.table, text.pieces, text.positions, fib.fib_end, options)
    if evidence['unresolved_markers']:
        note('unresolved_table_markers', {'stream': 'WordDocument'}, count=evidence['unresolved_marker_count'])
    if evidence.get('nested_row_evidence'):
        note('nested_table_formatting_unverified', {'stream': 'WordDocument'})
    rows = []
    observed_cells = 0
    for row in evidence['rows']:
        source = row['source']
        group = stored.paragraph_fkp.properties(source['row_mark_cp'], source['cp_start'])
        prls = group['prls'] if group else ()
        if repeating_headers is not None:
            repeating_headers.append(repeating_header_flag(prls))
        table_style = next((operand.number(0, 2) for sprm, operand in reversed(prls) if sprm == 0x563A), None)
        decoded = decode_row(tuple((sprm, operand) for sprm, operand in prls if (sprm >> 10) & 7 == 5), note, source)
        if decoded['column_count'] is not None and decoded['column_count'] != len(row['cells']):
            note('table_cell_count_disagrees_with_definition', source, cells=len(row['cells']), columns=decoded['column_count'])
        observed_cells += len(row['cells'])
        require(observed_cells <= MAX_TABLE_CELLS, source, 'Review table cell budget exceeded', 'resource_limit')
        item = {'source': source, 'table_style_istd': table_style, 'stored_cell_count': len(row['cells']), 'format': decoded}
        summary.reserve(item)
        rows.append(item)
    groups = [{key: table[key] for key in ('table_index', 'first_row_index', 'row_count', 'source', 'grouping_status')}
              for table in evidence.get('tables', ())]
    return rows, groups, evidence['table_grouping']


def _header_review(stored, evaluator, sections, document, diag, reserve):
    fib = stored.text.fib
    header_start = fib.main_count + fib.other_counts[0]
    header_ranges, header_text = stored.text.paragraphs(header_start, header_start + fib.other_counts[1])
    relevant = [(slot['content_range']['cp_start'], slot['content_range']['cp_end'])
                for slot in (stored.header_mapping or {}).get('slots', ()) if slot['kind'].endswith('_header') and not slot['empty']]
    headers = []
    cursor = 0
    for location in header_ranges:
        while cursor < len(relevant) and location['cp_start'] >= relevant[cursor][1]:
            cursor += 1
        if cursor < len(relevant) and relevant[cursor][0] <= location['cp_start']:
            paragraph, _ = evaluator.paragraph(location, '')
            cp = paragraph['cp_start']
            headers.append({'cp_start': cp, 'verified_papx': paragraph['verified_papx'],
                            'border_bottom': paragraph['format']['border_bottom']})
    object_cps = list(stored.shape_cps)
    cp = header_start
    count = 0
    for char in header_text:
        if char in ('\x01', '\x08'):
            count += 1
            require(count <= 1000, {'stream': 'WordDocument', 'cp': cp}, 'Header object marker budget exceeded', 'resource_limit')
            object_cps.append(cp)
        cp += 2 if ord(char) > 0xFFFF else 1
    if count:
        diag.note('undecoded_graphic_object', {'stage': 'header story'}, marker_count=count)
    return header_rules(stored.header_mapping, [item['cp_start'] for item in headers], headers, sorted(set(object_cps)),
                        unknown_shapes=stored.unlocated_header_graphics, even_pages=document['different_odd_even_pages']['value'],
                        sections=sections, reserve=reserve)


def _binary(data, profile, bounds, source, compatibility, diag, preset):
    from wps_review_lists import parse_lists

    stored = load_binary_review(data, compatibility, diag.note)
    fib = stored.text.fib
    regions = stored.regions
    fonts = read_fonts(regions.get(FONT_PAIR))
    if FONT_PAIR not in regions and fib.main_count:
        diag.note('font_table_missing', {'stream': fib.table_name})
    styles = read_styles(regions.get(STYLE_PAIR), diag.note)
    lists = parse_lists(regions.get(LIST_PAIR), list_tail(fib, regions.get(LIST_PAIR)), regions.get(LFO_PAIR), diag.note)
    evaluator = ParagraphFormatting(stored, styles, fonts, lists, diag.note)
    document, sections = read_sections(fib, stored.header_mapping, regions.get(DOP_PAIR), diag.note)
    result = _payload(profile, 'ms_doc_subset', source, diag)
    result.update(fib_version=hex(fib.version), table_stream=fib.table_name, document_baseline=document,
                  sections=sections, font_table=fonts, styles=styles.catalog(), paragraph_index_base=1)
    locations, body = stored.text.paragraphs(0, fib.main_count)
    require(not body or body.endswith('\r'), {'stream': 'WordDocument', 'cp': fib.main_count}, 'Missing terminal body paragraph')
    if any(marker in body for marker in ('\x01', '\x08')):
        diag.note('undecoded_graphic_object', {'stage': 'body story'})
    if any(marker in body for marker in ('\x13', '\x14', '\x15')):
        diag.note('field_display_unverified', {'stage': 'body story'})
    summary = FormatSummary()
    repeating_headers = [] if preset is not None else None
    table_rows, groups, grouping = _table_formats(stored, body, diag.note, summary, repeating_headers)
    if preset is not None:
        preset.set_styles(result['styles'])
        preset.bind_tables(groups, repeating_headers)
    result['tables'] = {'grouping_status': grouping, 'groups': groups, 'rows': table_rows}
    result['headers'] = _header_review(stored, evaluator, sections, document, diag, summary.reserve)
    _body_projection(result, locations, body, bounds, sections, table_rows, evaluator, summary, preset)
    if any(summary.flags[flag] for flag in ('inserted_revision', 'deleted_revision')):
        diag.note('effective_revision_view_unverified', {'stage': 'stored CHPX'})
    return result


def _body_projection(result, locations, body, bounds, sections, rows, evaluator, summary, preset):
    result['paragraph_count'] = len(locations)
    if bounds is None:
        selected = locations
    else:
        selected = locations[bounds[0] - 1:bounds[1]]
        result['requested_paragraph_range'] = list(bounds)
    body_utf16 = body.encode('utf-16le')
    section_starts = [section['cp_start'] for section in sections]
    row_starts = [row['source']['cp_start'] for row in rows]
    details = []
    for location in selected:
        start, mark = location['cp_start'], location['text_cp_end']
        row_offset = bisect_right(row_starts, start) - 1
        row = rows[row_offset] if row_offset >= 0 and start < rows[row_offset]['source']['cp_end'] else None
        text = body_utf16[2 * start:2 * (mark if bounds is not None else min(mark, start + 160))].decode('utf-16le', 'ignore')
        paragraph, char_base = evaluator.paragraph(location, text, table_style=row['table_style_istd'] if row else None)
        role = 'table_row_mark' if row and mark == row['source']['row_mark_cp'] else 'table_cell' if row else (
            'heading' if paragraph['format']['outline_level']['value'] < 9 else 'body')
        paragraph.update(section_index=bisect_right(section_starts, start), role=role)
        if bounds is None:
            observation = summary.record(paragraph, evaluator.character_runs(paragraph, char_base), collect_evidence=preset is not None)
            if preset is not None:
                decoded, verified, marked_flags = observation or ([], True, ())
                if mark - start > 160:
                    text = body_utf16[2 * start:2 * mark].decode('utf-16le')
                delimiter = body_utf16[2 * mark:2 * mark + 2].decode('utf-16le')
                preset.record(paragraph, decoded, text=text, mark=delimiter, verified_characters=verified,
                              marked_flags=marked_flags, row_index=row_offset if row else None)
        else:
            runs = []
            for run in evaluator.character_runs(paragraph, char_base):
                summary.reserve(run)
                runs.append(run)
                for flag in REVISION_FLAGS:
                    if run['format'][flag]['value']:
                        summary.flags[flag] += max(0, min(mark, run['cp_end']) - run['cp_start'])
            record = {**paragraph, 'text': text}
            summary.reserve(record)
            details.append({**record, 'runs': runs})
    if bounds is None:
        result['role_baselines'], result['deltas'] = summary.result()
        result['numbering'] = summary.numbering
    else:
        result['paragraphs'] = details
    result['revision_and_hidden_text'] = summary.revision_summary()


def _stored_tables(legacy, summary):
    result = []
    for index, table in enumerate(legacy.get('tables', ())):
        item = {'table_index': index, 'column_count': table.get('grid_columns'), 'scope': 'stored_container_geometry'}
        edges = table.get('cell_boundaries_twips')
        if isinstance(edges, list) and edges and all(type(edge) is int for edge in edges):
            item.update(column_count=len(edges), widths=[twips(right - left) for left, right in zip([0, *edges], edges)])
        summary.reserve(item)
        result.append(item)
    return {'groups': result, 'rows': [], 'grouping_status': 'stored_container_geometry'}


def _other_container(data, profile, bounds, source, diag, compatibility, preset):
    from read_wps import read_bytes

    legacy = read_bytes(data, source=source, reading_mode='standard', include_related=True, compatibility=compatibility)
    if legacy.get('status') not in ('ok', 'partial'):
        return legacy
    result = _payload(profile, legacy['format'], source, diag)
    unavailable = ('document_baseline', 'sections', 'font_table', 'styles', 'character_runs', 'numbering', 'table_borders', 'headers')
    for key in unavailable:
        diag.note('unsupported_in_container', {'stage': 'review', 'field': key}, container=legacy['format'])
    for issue in legacy.get('issues', legacy.get('diagnostics', [])):
        diag.note(issue.get('code', 'content_reader_diagnostic'), {'stage': 'content reader'}, evidence=issue)
    paragraphs = legacy.get('paragraphs', [])
    result.update(paragraph_count=len(paragraphs), paragraph_index_base=1, unsupported_in_container=list(unavailable))
    summary = FormatSummary()
    result['tables'] = _stored_tables(legacy, summary)
    if preset is not None:
        preset.check_other(legacy)
    metadata = legacy.get('paragraph_metadata', [])
    if bounds is None:
        evidence = []
        for index, paragraph in enumerate(paragraphs):
            if isinstance(paragraph, dict) and paragraph.get('format'):
                evidence.append({'index': index + 1, 'stored_format': paragraph['format']})
            elif index < len(metadata) and metadata[index].get('outline_level') is not None:
                evidence.append({'index': index + 1, 'stored_outline_level': metadata[index]['outline_level']})
        result.update(stored_paragraph_formats=evidence, role_baselines=[], deltas=[])
        summary.reserve(evidence)
    else:
        result['requested_paragraph_range'] = list(bounds)
        result['paragraphs'] = []
        for index, paragraph in enumerate(paragraphs[bounds[0] - 1:bounds[1]], bounds[0]):
            item = {'index': index, 'text': paragraph['text'] if isinstance(paragraph, dict) else paragraph, 'runs': [],
                    'stored_format': paragraph.get('format', {}) if isinstance(paragraph, dict) else {}}
            if index <= len(metadata):
                item['stored_outline_level'] = metadata[index - 1]['outline_level']
            summary.reserve(item)
            result['paragraphs'].append(item)
    return result


def read_format_review(data, *, profile='review', paragraph_range=None, source=None, compatibility='data', check_preset=None):
    """Return the canonical unpaged review projection. CLI applies stdout budget."""
    require(isinstance(data, bytes) and len(data) <= MAX_FILE_BYTES, {'stage': 'input'},
            'Input exceeds byte budget or is not bytes', 'resource_limit')
    require(profile in ('review', 'review-details') and (paragraph_range is None) == (profile == 'review'),
            {'stage': 'options'}, 'review-details requires a paragraph range; review uses the whole body', 'invalid_argument')
    require(check_preset is None or (profile == 'review' and check_preset == 'official'),
            {'stage': 'options'}, 'The official preset requires profile review', 'invalid_argument')
    preset = None
    if check_preset is not None:
        from wps_review_preset import OfficialPreset
        preset = OfficialPreset()
    bounds = parse_range(paragraph_range) if paragraph_range is not None else None
    diag = Diagnostics()
    if data.startswith(SIGNATURE):
        result = _binary(data, profile, bounds, source, compatibility, diag, preset)
    else:
        result = _other_container(data, profile, bounds, source, diag, compatibility, preset)
    if result.get('status') == 'partial':
        result['diagnostics'] = diag.items
        result['diagnostic_counts'] = dict(diag.counts)
        result['review_limitations'] = {**VISUAL_LIMITATIONS, 'gap_codes': sorted(diag.counts)}
        if preset is not None:
            result['preset_check'] = preset.finish(result)
    return result
