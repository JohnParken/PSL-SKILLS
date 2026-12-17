"""Evaluate the official preset against bounded, decoded review evidence."""
from collections import defaultdict, deque
from dataclasses import dataclass
import re

from wps_review_preset_structure import check_structure

MAX_VIOLATIONS = 96
MAX_TITLE_EVIDENCE = 32
PT_TOLERANCE = 0.5
CHAR_TOLERANCE = 0.02
LATIN = 'Times New Roman'
BODY_FONT = '仿宋_GB2312'
TITLE_FONT = '方正小标宋简体'
HEADING_FONTS = ('黑体', '楷体_GB2312')
SECTION_PT = {
    'page_width': 595.3, 'page_height': 841.9, 'margin_top': 72.0, 'margin_bottom': 72.0,
    'margin_left': 89.86, 'margin_right': 74.27, 'header_distance': 42.5, 'footer_distance': 49.6,
}
RTF_PAGE_KEYS = {
    'paperw': 'page_width', 'paperh': 'page_height', 'margt': 'margin_top', 'margb': 'margin_bottom',
    'margl': 'margin_left', 'margr': 'margin_right',
}
RTF_ALIGN = {'ql': 'physical_left', 'qr': 'physical_right', 'qc': 'center', 'qj': 'justify'}
TITLE_NAMES = {
    'title': 'title', '标题': 'title', '主标题': 'title', 'subtitle': 'subtitle', '副标题': 'subtitle',
}
TITLE_IDS = {62: 'title', 74: 'subtitle'}
HEADING_NAME = re.compile(r'(?:heading|标题)\s*([1-9])', re.I)
DATE_TEXT = re.compile(r'[0-9０-９〇零一二三四五六七八九]{4}年[0-9０-９一二三四五六七八九十]{1,3}月[0-9０-９一二三四五六七八九十]{1,3}日')
SIGNATURE_TEXT = re.compile(r'[^\s，。；：！？]{2,60}(?:党[委组]|办公室|[局部委厅院处科中心组会所行社校站队司])')
RIGHT_ALIGN = ('physical_right', 'logical_right')
LEFT_ALIGN = ('physical_left', 'logical_left')
JUSTIFY = ('justify', 'justify_low_compression', 'justify_medium_compression', 'justify_high_compression')
BODY_GAPS = {
    'uninterpreted_sprm', 'piece_prm_not_applied', 'paragraph_properties_not_mapped', 'character_properties_not_mapped',
    'unresolved_style_reference', 'unresolved_font_reference', 'style_revision_view_unresolved',
    'paragraph_style_reset_preceding_operands', 'undecoded_symbol_glyph',
}
TABLE_GAPS = {
    'unresolved_table_markers', 'nested_table_formatting_unverified', 'table_cell_count_disagrees_with_definition',
}
CATEGORIES = ('sections', 'titles', 'headings', 'body', 'tables', 'numbering', 'headers', 'risks', 'coverage')
UNKNOWN_FORMAT = 'Stored formatting is missing or its effective source could not be resolved.'


def _counts():
    return dict.fromkeys(('passed', 'failed', 'unverified'), 0)


def _pt(value):
    return value.get('pt') if isinstance(value, dict) else None


def _close(value, expected, tolerance=PT_TOLERANCE):
    return None if value is None else abs(value - expected) <= tolerance


def _line_matches(value, pt):
    if value is None:
        return None
    return value.get('rule') == 'exact' and _close(_pt(value), pt)


def _measure_matches(value, *, pt, chars=None):
    if value is None:
        return None
    if 'chars' in value and chars is not None:
        return _close(value['chars'], chars, CHAR_TOLERANCE)
    if pt == 0 and 'lines' in value:
        return _close(value['lines'], 0, CHAR_TOLERANCE)
    return _close(_pt(value), pt)


def _font_matches(value, expected):
    if not isinstance(value, dict) or not value.get('name'):
        return None
    names = [value['name'], *value.get('aliases', ())]
    return expected.casefold() in {name.strip().casefold() for name in names}


def _stored_values(formatting):
    return {key: item['value'] for key, item in formatting.items()}


def _twips(raw):
    return {'twips': raw, 'pt': raw / 20}


def _state(ok):
    return 'unverified' if ok is None else 'passed' if ok else 'failed'


@dataclass
class TitleGap:
    """Remember only the evidence needed to check the trailing title separator."""

    title_index: int
    blank_count: int = 0
    first_blank: int | None = None
    first_spacing: dict | None = None
    uncertain: bool = False
    manual_line_breaks: int = 0


class OfficialPreset:
    """Consume decoded paragraphs in source order and finish from the review projection."""

    def __init__(self):
        self.styles = {}
        self.counts = {category: _counts() for category in CATEGORIES}
        self.roles = defaultdict(_counts)
        self.violations = []
        self.last_by_rule = {}
        self.unverified = {}
        self.omitted_violations = 0
        self.titles = []
        self.title_count = 0
        self.main_title_seen = False
        self.first_content_seen = False
        self.gap = None
        self.tail = deque(maxlen=3)
        self.short_table_spacing = defaultdict(list)
        self.table_rows = []
        self.numbering_sections = {}
        self.outline = []
        self.risk_paragraphs = {}

    def set_styles(self, styles):
        """Index stored style descriptors by their local style index."""
        self.styles = {item['istd']: item for item in styles}

    def emit(self, rule_id, actual, expected, *, ok, reason=None, severity='error',
             message=None, weight=1, **location):
        """Count every evaluation and keep bounded, coalesced failure evidence."""
        if 'paragraphs' in location:
            location['paragraphs'] = list(location['paragraphs'])
        if rule_id in self.risk_paragraphs:
            index = self.risk_paragraphs[rule_id]
            location.setdefault('paragraphs', [index, index])
        counts = self.counts[rule_id.partition('.')[0]]
        counts[_state(ok)] += weight
        if ok is None or reason:
            if ok is False:
                counts['unverified'] += 1
            key = (rule_id, reason or UNKNOWN_FORMAT)
            if key not in self.unverified:
                self.unverified[key] = {'rule_id': rule_id, 'reason': key[1], 'count': 0, **location}
            self.unverified[key]['count'] += weight if ok is None else 1
        if ok is not False:
            return ok
        item = {'rule_id': rule_id, 'severity': severity, 'actual': actual, 'expected': expected,
                'message': message or 'Stored evidence differs from the official preset.', **location}
        last = self.last_by_rule.get(rule_id)
        current_range = item.get('paragraphs')
        if last is not None and current_range and last.get('paragraphs') and last.keys() == item.keys():
            if last['paragraphs'][1] + 1 == current_range[0] and all(
                    last.get(key) == value for key, value in item.items() if key != 'paragraphs'):
                last['paragraphs'][1] = current_range[1]
                return ok
        if len(self.violations) < MAX_VIOLATIONS:
            self.violations.append(item)
            self.last_by_rule[rule_id] = item
        else:
            self.omitted_violations += 1
        return ok

    def bind_tables(self, groups, repeating):
        """Associate each stored row with its proven table group and repeat flag."""
        self.table_rows = [{'row_index': index + 1, 'header': flag} for index, flag in enumerate(repeating)]
        for group in groups:
            first = group['first_row_index']
            stop = first + group['row_count']
            guarded = group['grouping_status'] == 'stored'
            seen_header = False
            for row in self.table_rows[first:stop]:
                seen_header |= row['header'] is True
                if row['header'] is not True:
                    row['header'] = False if guarded and seen_header else None
                row['table_index'] = group['table_index'] + 1

    def _section(self, properties, index):
        for field, expected in SECTION_PT.items():
            value = properties.get(field)
            self.emit(f'sections.{field}', value, {'pt': expected, 'tolerance_pt': PT_TOLERANCE},
                      ok=_close(_pt(value), expected), section_index=index)
        orientation = properties.get('orientation')
        self.emit('sections.orientation', orientation, 'portrait',
                  ok=None if orientation is None else orientation == 'portrait', section_index=index)

    def _paragraph_format(self, role, values, *, align, first_line, zero_sides, location, spacing=True, message=None):
        checks = []
        alignment = values.get('alignment')
        if alignment in ('logical_left', 'logical_right') and values.get('right_to_left'):
            alignment = 'physical_right' if alignment == 'logical_left' else 'physical_left'
        if align is not None:
            checks.append(('alignment', values.get('alignment'), align,
                           None if alignment is None else alignment in align))
        if first_line is not None:
            value = values.get('first_line_indent')
            checks.append(('first_line_indent', value, {'chars': first_line, 'pt': first_line * 16},
                           _measure_matches(value, pt=first_line * 16, chars=first_line)))
        if zero_sides:
            for key in ('indent_left', 'indent_right', 'indent_left_physical', 'indent_right_physical'):
                value = values.get(key)
                # Physical indents are redundant when only the logical controls are available.
                if value is not None or not key.endswith('_physical'):
                    checks.append((key, value, {'pt': 0, 'chars': 0}, _measure_matches(value, pt=0, chars=0)))
        if spacing:
            checks.append(('line_spacing', values.get('line_spacing'), {'rule': 'exact', 'pt': 28},
                           _line_matches(values.get('line_spacing'), 28)))
        for key in ('space_before', 'space_after') if first_line is not None else ():
            value, auto = values.get(key), values.get(f'{key}_auto')
            checks.append((key, {'spacing': value, 'auto': auto}, {'pt': 0, 'auto': False},
                           False if auto else _measure_matches(value, pt=0)))
        return [self.emit(f'{role}.{key}', actual, expected, ok=ok, message=message, **location)
                for key, actual, expected, ok in checks]

    def _characters(self, role, formats, font, size, bold, location, *, message=None):
        checks = []
        for key, expected in (('font_east_asian', font), ('font_ascii', LATIN), ('size', size), ('bold', bold)):
            if expected is None:
                continue
            actual = [item.get(key) for item in formats]
            results = []
            for item in actual:
                if key.startswith('font_'):
                    results.append(_font_matches(item, expected))
                elif key == 'size':
                    results.append(_close(_pt(item), expected))
                else:
                    results.append(None if item is None else item == expected)
            offending = []
            for value, match in zip(actual, results):
                if match is False and value not in offending and len(offending) < 4:
                    offending.append(value)
            ok = False if offending else None if not results or None in results else True
            checks.append(self.emit(f'{role}.{key}', offending or None, expected, ok=ok, message=message, **location))
        return checks

    def _style_role(self, paragraph):
        istd = paragraph['paragraph_style']['istd']
        style = self.styles.get(istd, {})
        builtin = style.get('builtin_id')
        if builtin in TITLE_IDS:
            return TITLE_IDS[builtin], 'builtin_style_id'
        for name in (style.get('name') or '', *style.get('aliases', ())):
            key = name.strip().casefold()
            if key in TITLE_NAMES:
                return TITLE_NAMES[key], 'named_style'
        return None, None

    def _heading_level(self, paragraph):
        if not paragraph['verified_papx']:
            return None
        level = paragraph['format']['outline_level']['value']
        if level < 9:
            return level
        style = self.styles.get(paragraph['paragraph_style']['istd'], {})
        builtin = style.get('builtin_id')
        if builtin is not None and 1 <= builtin <= 9:
            return builtin - 1
        match = HEADING_NAME.fullmatch((style.get('name') or '').strip())
        return int(match[1]) - 1 if match else None

    def _finish_gap(self, next_index=None):
        gap = self.gap
        if gap is None:
            return
        self.gap = None
        expected = {'blank_paragraphs': 1, 'line_spacing': {'rule': 'exact', 'pt': 28}}
        actual = {'blank_paragraphs': gap.blank_count, 'next_nonblank_paragraph': next_index}
        if gap.blank_count:
            actual['blank_paragraphs_range'] = [gap.first_blank, gap.first_blank + gap.blank_count - 1]
        if gap.manual_line_breaks:
            actual['manual_line_breaks_in_blank_paragraphs'] = gap.manual_line_breaks
        ok = None if gap.uncertain else gap.blank_count == 1 and not gap.manual_line_breaks
        self.emit('titles.blank_after', actual, expected, ok=ok, paragraphs=[gap.title_index, gap.title_index],
                  reason='Stored fields, visibility or title evidence prevent confirming the separator.' if gap.uncertain else None,
                  message='The end of the title block must be followed by exactly one blank paragraph.')
        if ok:
            location = {'paragraphs': [gap.first_blank, gap.first_blank]}
            spacing = gap.first_spacing or {}
            line = spacing.get('line_spacing')
            self.emit('titles.blank_line_spacing', line, expected['line_spacing'],
                      ok=_line_matches(line, 28), **location)

    def _title(self, paragraph, values, formats, role, evidence):
        index = paragraph['index']
        if role == 'title':
            self._finish_gap(index)
            self.main_title_seen = True
        self.gap = TitleGap(index)
        self.title_count += 1
        if len(self.titles) < MAX_TITLE_EVIDENCE:
            style = self.styles.get(paragraph['paragraph_style']['istd'], {})
            self.titles.append({'paragraph': index, 'role': role, 'basis': evidence,
                                'style_name': style.get('name'), 'builtin_id': style.get('builtin_id')})
        location = {'paragraphs': [index, index], 'role': role}
        checks = self._paragraph_format('titles', values, align=('center',), first_line=0, zero_sides=True, location=location)
        checks += self._characters('titles', formats, TITLE_FONT, 18, False, location)
        self._role_total(role, checks)

    def _role_total(self, role, checks):
        status = 'failed' if False in checks else 'unverified' if None in checks else 'passed'
        self.roles[role][status] += 1

    def _table_text(self, values, formats, row_info, index):
        location = {'paragraphs': [index, index]}
        table = None
        header = None
        if row_info:
            table, header = row_info.get('table_index'), row_info.get('header')
            location.update({key: row_info[key] for key in ('table_index', 'row_index') if key in row_info})
        checks = self._characters('tables', formats, BODY_FONT, 16, True if header else None, location)
        if header is None:
            checks.append(self.emit('tables.row_role', None, 'header or data row', ok=None, **location,
                                    reason='The stored row does not establish whether it is a header.'))
        else:
            checks += self._paragraph_format('tables', values, align=('center',) if header else LEFT_ALIGN,
                                             first_line=None, zero_sides=False, location=location, spacing=False)
        line = values.get('line_spacing')
        if _line_matches(line, 25):
            ranges = self.short_table_spacing[table]
            if ranges and ranges[-1][1] + 1 == index and ranges[-1][2:] == [line, checks]:
                ranges[-1][1] = index
            else:
                ranges.append([index, index, line, checks])
            return
        checks.append(self.emit('tables.line_spacing', line, {'rule': 'exact', 'pt': 28},
                                ok=_line_matches(line, 28), **location))
        self._role_total('table_cell', checks)

    def _short_lines(self):
        tail = list(self.tail)
        ending = [kind for kind, _ in tail]
        ending_table = tail[0][1] if ending == ['table', 'signature', 'date'] else None
        uncertain_table = tail[0][1] if ending == ['table', 'right_aligned', 'date'] else None
        for table, ranges in self.short_table_spacing.items():
            for start, end, line, checks in ranges:
                ok = None if table is None or table == uncertain_table else table == ending_table
                if ok is None:
                    reason = 'The table boundaries or position before the sign-off are unverified.'
                else:
                    reason = None
                self.emit('tables.line_spacing', line, {'rule': 'exact', 'pt': 28, 'terminal_signoff_table_pt': 25},
                          ok=ok, reason=reason, paragraphs=[start, end], table_index=table, weight=end - start + 1)
                status = 'failed' if False in [*checks, ok] else 'unverified' if None in [*checks, ok] else 'passed'
                self.roles['table_cell'][status] += end - start + 1

    def record(self, paragraph, formats, *, text, mark, verified_characters, marked_flags, row_index):
        """Check one saved paragraph without retaining its text or full run list."""
        index, source_role = paragraph['index'], paragraph['role']
        section = paragraph['section_index']
        if paragraph['numbering_kind'] != 'none_observed':
            self.numbering_sections[index] = section
        for flag in marked_flags:
            rule = 'risks.revision_visibility' if flag in ('inserted_revision', 'deleted_revision') else 'risks.hidden_content'
            self.risk_paragraphs.setdefault(rule, index)
        values = _stored_values(paragraph['format']) if paragraph['verified_papx'] else {}
        formats = formats if verified_characters else []
        clean = text.strip()
        boundary_break = mark == '\x0c'
        flow = 'unknown' if marked_flags or any(char in text for char in '\x01\x08\x13\x14\x15') else 'text' if clean else 'blank'
        row = self.table_rows[row_index] if row_index is not None else None
        if row is not None:
            table = row.get('table_index')
            if not self.tail or self.tail[-1] != ('table', table):
                self.tail.append(('table', table))
            self._finish_gap(index)
            if source_role == 'table_cell' and flow != 'blank':
                self._table_text(values, formats, row, index)
            self.first_content_seen = True
            return
        role, basis = self._style_role(paragraph) if values else (None, None)
        level = self._heading_level(paragraph)
        title_candidate = (flow == 'text' and level is None and values.get('alignment') == 'center'
                           and formats and all(_close(_pt(item.get('size')), 18) for item in formats))
        if role is None and title_candidate:
            if not self.first_content_seen:
                role, basis = 'title', 'opening_centered_18pt'
            elif self.gap is not None and self.gap.blank_count == 0:
                role, basis = 'subtitle', 'opening_centered_18pt_subtitle'
        if role is not None and clean:
            self._title(paragraph, values, formats, role, basis)
            self.first_content_seen = True
            self.tail.append(('other', None))
            return
        if flow == 'blank' and not boundary_break:
            if self.gap is not None:
                self.gap.blank_count += 1
                self.gap.manual_line_breaks += text.count('\x0b')
                if self.gap.first_blank is None:
                    self.gap.first_blank, self.gap.first_spacing = index, values
            return
        if self.gap is not None and (flow == 'unknown' or title_candidate or boundary_break and not clean):
            self.gap.uncertain = True
        self._finish_gap(index)
        if not clean:
            return
        self.first_content_seen = True
        location = {'paragraphs': [index, index]}
        if level is None and flow == 'text' and values.get('alignment') in RIGHT_ALIGN:
            if DATE_TEXT.fullmatch(clean):
                signoff_role = 'date'
            elif SIGNATURE_TEXT.fullmatch(clean):
                signoff_role = 'signature'
            else:
                signoff_role = 'right_aligned'
            self.tail.append((signoff_role, None))
            if signoff_role != 'right_aligned':
                location['role'] = signoff_role
                checks = self._paragraph_format('body', values, align=RIGHT_ALIGN, first_line=0, zero_sides=False, location=location)
                checks += self._characters('body', formats, BODY_FONT, 16, False, location)
                self._role_total(signoff_role, checks)
                return
        else:
            self.tail.append(('other', None))
        if level is not None:
            self.outline.append((section, index, index, level))
            heading_level = level + 1
            heading_role = f'heading_{heading_level}'
            location.update(role=heading_role, heading_level=heading_level, outline_level=level)
            message = f'Checked as {heading_role} (level {heading_level}; 0-based outline_level={level}).'
            checks = self._paragraph_format('headings', values, align=LEFT_ALIGN, first_line=0,
                                            zero_sides=True, location=location, message=message)
            font = HEADING_FONTS[level] if level < len(HEADING_FONTS) else BODY_FONT
            checks += self._characters('headings', formats, font, 16, False, location, message=message)
            self._role_total(heading_role, checks)
        elif not values:
            self.emit('body.role', None, 'resolved paragraph role', ok=None, **location)
            self._role_total('unclassified', [None])
        else:
            checks = self._paragraph_format('body', values, align=JUSTIFY, first_line=2, zero_sides=False, location=location)
            checks += self._characters('body', formats, BODY_FONT, 16, False, location)
            self._role_total('body', checks)

    def check_other(self, legacy):
        """Check the direct measurements exposed by an RTF/OOXML content reader."""
        page = legacy.get('page_properties') or {}
        properties = {field: _twips(page[key]) for key, field in RTF_PAGE_KEYS.items() if key in page}
        width, height = page.get('paperw'), page.get('paperh')
        if width is not None and height is not None and width != height:
            properties['orientation'] = 'portrait' if width < height else 'landscape'
        self._section(properties, 1)
        for index, paragraph in enumerate(legacy.get('paragraphs', ()), 1):
            if not isinstance(paragraph, dict):
                continue
            stored = paragraph.get('format', {})
            level = paragraph.get('outline_level')
            if level is None and stored.get('alignment') != 'qj':
                continue
            heading = type(level) is int and 0 <= level < 9
            location = {'paragraphs': [index, index]}
            message = None
            if heading:
                self.outline.append((1, index, index, level))
                heading_level = level + 1
                heading_role = f'heading_{heading_level}'
                location.update(role=heading_role, heading_level=heading_level, outline_level=level)
                message = f'Checked as {heading_role} (level {heading_level}; 0-based outline_level={level}).'
            values = {field: _twips(stored[key]) for key, field in
                      (('fi', 'first_line_indent'), ('li', 'indent_left'), ('ri', 'indent_right'),
                       ('sb', 'space_before'), ('sa', 'space_after')) if key in stored}
            if 'sl' in stored and 'slmult' in stored:
                exact = stored['sl'] < 0 and stored['slmult'] == 0
                values['line_spacing'] = {**_twips(abs(stored['sl'])), 'rule': 'exact' if exact else 'other'}
            values['alignment'] = RTF_ALIGN.get(stored.get('alignment'))
            self._paragraph_format('headings' if heading else 'body', values,
                                   align=LEFT_ALIGN if heading else JUSTIFY, first_line=0 if heading else 2,
                                   zero_sides=heading, location=location, message=message)
        for field, rule in (('revision_control_count', 'risks.revision_visibility'), ('hidden_control_count', 'risks.hidden_content')):
            if legacy.get(field):
                self.emit(rule, {field: legacy[field]}, {field: 0}, ok=False, severity='warning',
                          message='The RTF stream contains stored visibility or revision controls.')
        if legacy['format'] == 'ooxml-word':
            for index, metadata in enumerate(legacy.get('paragraph_metadata', ()), 1):
                level = metadata.get('outline_level')
                if type(level) is int and 0 <= level < 9:
                    self.outline.append((None, index, index, level))
            hidden = [item for item in legacy.get('visibility', {}).get('runs', ()) if item.get('state') == 'hidden']
            if hidden:
                self.emit('risks.hidden_content', {'stored_runs': len(hidden), 'first_source': hidden[0].get('source')},
                          {'stored_runs': 0}, ok=False, severity='warning', message='OOXML contains stored hidden text.')
        for category in ('titles', 'headings', 'body', 'tables', 'numbering'):
            self.emit(f'{category}.container_coverage', legacy['format'], 'complete saved formatting evidence', ok=None,
                      reason='The content reader supplies only a subset of the fields needed for this check.')

    def finish(self, result):
        """Return deterministic stored-conformance results and remaining evidence gaps."""
        binary = result['format'] == 'ms_doc_subset'
        if binary:
            self._finish_gap()
            self._short_lines()
            if not self.main_title_seen:
                for rule in ('titles.identification', 'titles.blank_after'):
                    self.emit(rule, None, 'title block with a confirmed main title', ok=None,
                              reason='No main title could be identified from its saved style or opening paragraph format.')
            for section in result['sections']:
                self._section(_stored_values(section['properties']), section['index'])
            if not result['sections']:
                self.emit('sections.coverage', None, 'decoded section properties', ok=None)
        header_slots = check_structure(result, self.emit, numbering_sections=self.numbering_sections, outline=self.outline)
        diagnostics = result.get('diagnostic_counts', {})
        for rule, codes in (('coverage.format_evidence', BODY_GAPS), ('tables.coverage', TABLE_GAPS)):
            gaps = {code: diagnostics[code] for code in sorted(codes) if code in diagnostics}
            if gaps:
                self.emit(rule, gaps, {}, ok=None, reason='Some stored operands or their formatting sources are unsupported.')
        if any(item.get('sprm') != '0x3404' for row in result['tables']['rows']
               for item in row['format'].get('unsupported_sprms', ())):
            self.emit('tables.stored_properties', None, 'resolved stored table properties', ok=None,
                      reason='One or more table operands or conditional table style properties are unresolved.')
        if not all(value for key, value in result['review_limitations'].items() if key.endswith('_verified')):
            self.emit('coverage.visual_layout', None, 'rendered layout and font evidence', ok=None,
                      reason='Pagination, visible layout, rendered numbering and font substitution were not verified.')
        status = ('violations_found' if self.violations else
                  'incomplete' if self.unverified else 'pass')
        return {
            'preset': 'official', 'status': status,
            'summary': {'categories': self.counts, 'paragraph_roles': dict(self.roles),
                        'violation_groups_omitted': self.omitted_violations,
                        'title_records_omitted': self.title_count - len(self.titles)},
            'violations': self.violations, 'unverified_rules': list(self.unverified.values()),
            'titles': self.titles, 'header_slots': header_slots,
        }
