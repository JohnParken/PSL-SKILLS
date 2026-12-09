"""Place and verify the visible AI notice in WPS RTF footer destinations."""

from wps_rtf_builder import FONT_KAITI_GB2312, RtfDocument, escape_rtf_text, font_table_rtf
from wps_rtf_read import _parse_rtf_bytes_with_parser


NOTICE = '本内容由AI生成，仅供参考。'
FOOTER_DESTINATIONS = ('footer', 'footerf', 'footerl', 'footerr')
_ALLOWED_FOOTER_ISSUES = {'rtf_related_mapping_unknown', 'rtf_field_cached_result_unverified'}


def notice_paragraph_rtf():
    """Return the canonical, independently verifiable notice paragraph."""
    return (rf'\pard\plain\qc\fi0\li0\ri0\sb0\sa0\f{FONT_KAITI_GB2312}\fs21\cf0\v0 '
            + escape_rtf_text(NOTICE) + r'\par')


def ensure_rtf_notice(document):
    """Mark a writer document so rendering places the notice in its footer."""
    if document.footer_text == NOTICE:
        document.footer_text = None
    document.ai_notice = True


def _skip_control(data, index, end):
    """Advance over one RTF escape/control without treating escaped braces as groups."""
    index += 1
    if index >= end:
        return index
    char = data[index]
    if char == 39:
        return min(end, index + 3)
    if not ((65 <= char <= 90) or (97 <= char <= 122)):
        return index + 1
    while index < end and ((65 <= data[index] <= 90) or (97 <= data[index] <= 122)):
        index += 1
    if index < end and data[index] == 45:
        index += 1
    while index < end and 48 <= data[index] <= 57:
        index += 1
    if index < end and data[index] == 32:
        index += 1
    return index


def _top_level_matches(data, start, end, needle):
    """Find literal paragraphs only at the footer group's direct content depth."""
    matches = []
    depth = 0
    index = start
    while index < end:
        if depth == 1 and data.startswith(needle, index):
            matches.append(index)
        char = data[index]
        if char == 92:
            index = _skip_control(data, index, end)
        elif char == 123:
            depth += 1
            index += 1
        elif char == 125:
            depth -= 1
            index += 1
        else:
            index += 1
    return matches


def _fail(message):
    raise ValueError(message)


def _decode_writer_text_slot(raw):
    """Decode only the literal escapes emitted by escape_rtf_text."""
    units = bytearray()
    index = 0
    while index < len(raw):
        value = raw[index]
        if value == 92:
            if index + 1 >= len(raw):
                return None
            next_value = raw[index + 1]
            if next_value in (92, 123, 125):
                units.extend(bytes((next_value, 0)))
                index += 2
                continue
            if raw.startswith(b'\\line ', index):
                units.extend(b'\n\x00')
                index += 6
                continue
            if raw.startswith(b'\\tab ', index):
                units.extend(b'\t\x00')
                index += 5
                continue
            if next_value == 117:
                end = index + 2
                if end < len(raw) and raw[end] == 45:
                    end += 1
                digits = end
                while end < len(raw) and 48 <= raw[end] <= 57:
                    end += 1
                if digits == end or end >= len(raw) or raw[end] != 63:
                    return None
                try:
                    code_unit = int(raw[index + 2:end])
                except ValueError:
                    return None
                if not -32768 <= code_unit <= 65535:
                    return None
                code_unit %= 65536
                units.extend(code_unit.to_bytes(2, 'little'))
                index = end + 1
                continue
            return None
        if not 32 <= value <= 126 or value in (123, 125):
            return None
        units.extend(bytes((value, 0)))
        index += 1
    try:
        return units.decode('utf-16le', errors='surrogatepass')
    except UnicodeDecodeError:
        return None


def _writer_footer_template_matches(destination, story, raw, has_notice):
    paragraphs = story.get('paragraphs', [])
    notice_indices = [index for index, value in enumerate(paragraphs) if value.strip() == NOTICE]
    if has_notice and not notice_indices:
        return False
    notice_index = notice_indices[-1] if has_notice else len(paragraphs)
    footer_texts = [None, *(paragraphs[:notice_index] if has_notice else paragraphs), '__WPS_FOOTER_TEXT__']
    for footer_text in footer_texts:
        if footer_text == '':
            continue
        for page_numbering in (False, True):
            for official_typography in (False, True):
                document = RtfDocument(
                    footer_text=footer_text, page_numbering=page_numbering,
                    official_typography=official_typography,
                )
                document.ai_notice = has_notice
                expected = document.footer_group_rtf(destination)
                if expected is None:
                    continue
                expected_bytes = expected.encode('ascii')
                if expected_bytes == raw:
                    return True
                marker = escape_rtf_text('__WPS_FOOTER_TEXT__').encode('ascii')
                marker_start = expected_bytes.find(marker)
                if footer_text != '__WPS_FOOTER_TEXT__' or marker_start < 0:
                    continue
                prefix = expected_bytes[:marker_start]
                suffix = expected_bytes[marker_start + len(marker):]
                if not raw.startswith(prefix) or not raw.endswith(suffix):
                    continue
                slot_end = len(raw) - len(suffix) if suffix else len(raw)
                literal_text = _decode_writer_text_slot(raw[len(prefix):slot_end])
                visible_prefix = paragraphs[:notice_index] if has_notice else paragraphs
                if literal_text is not None and (
                        not literal_text.strip() or literal_text.strip() in [item.strip() for item in visible_prefix]):
                    return True
    return False


def verified_footer_groups(data):
    """Verify a WPS-generated notice and return its bounded footer group spans."""
    if not isinstance(data, (bytes, bytearray)):
        _fail('RTF notice verification requires raw bytes')
    payload = bytes(data)
    parsed, parser = _parse_rtf_bytes_with_parser(payload, include_related=True)
    if parser.stack or parser.omitted_related_groups:
        _fail('RTF notice footer structure is incomplete or exceeds the bounded group limit')
    if parser.section_break_count:
        _fail('RTF notice preservation does not support multi-section documents')
    if any(issue.get('code') in {'rtf_unclosed_groups', 'rtf_unmatched_group_end'}
           for issue in parser.geometry_issues):
        _fail('RTF notice document has unbalanced group structure')

    if len(parser.font_table_groups) != 1:
        _fail('RTF notice requires one canonical WPS font table')
    font_span = parser.font_table_groups[0]
    if font_span.get('group_level') != 2:
        _fail('RTF notice font table is not a root-level RTF destination')
    font_bytes = payload[font_span['group_start']:font_span['group_end']]
    if font_bytes != font_table_rtf().encode('ascii'):
        _fail('RTF notice font table does not map f10 to KaiTi_GB2312')

    stories = [story for story in parsed.get('related_stories', [])
               if story.get('type') in FOOTER_DESTINATIONS]
    if not stories:
        _fail('RTF notice is missing from active footer destinations')
    counts = {destination: 0 for destination in FOOTER_DESTINATIONS}
    required = {'footer'}
    if parser.titlepg:
        required.add('footerf')
    if parser.facingp:
        required.update(('footerl', 'footerr'))
    group_levels = {(group['group_start'], group['group_end']): group['group_level']
                    for group in parser.related_groups}
    groups = []
    canonical_paragraph = notice_paragraph_rtf().encode('ascii')
    for story in stories:
        destination = story['type']
        counts[destination] += 1
        if counts[destination] > 1:
            _fail('RTF notice preservation does not support duplicate footer destinations')
        if story.get('text') is None:
            _fail('RTF notice footer text could not be read')
        issues = story.get('issues', [])
        if any(issue.get('code') not in _ALLOWED_FOOTER_ISSUES for issue in issues):
            _fail('RTF notice footer contains unsupported formatting or visibility diagnostics')
        paragraphs = story.get('paragraphs', [])
        source = story.get('source', {})
        start, end = source.get('byte_start'), source.get('byte_end')
        if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(payload)
                or group_levels.get((start, end)) != 2):
            _fail('RTF notice footer has an invalid parser span')
        notice_matches = _top_level_matches(payload, start, end, canonical_paragraph)
        if len(notice_matches) > 1:
            _fail('RTF notice footer does not contain one canonical visible paragraph')
        has_notice = bool(notice_matches)
        if has_notice != (destination in required):
            _fail('Active footer variants must match the declared first/left/right page modes')
        notice_text_count = sum(item.strip() == NOTICE for item in paragraphs)
        if has_notice and notice_text_count < 1:
            _fail('Expected one visible notice paragraph in each active footer')
        raw = payload[start:end]
        try:
            raw.decode('ascii')
        except UnicodeDecodeError as exc:
            raise ValueError('RTF notice footer is not safely preservable as generated RTF') from exc
        if not _writer_footer_template_matches(destination, story, raw, has_notice):
            _fail('RTF notice footer prefix is outside the supported writer templates')
        groups.append({'destination': destination, 'raw': raw, 'text': story['text'],
                       'titlepg': parser.titlepg, 'facingp': parser.facingp})
    present = {group['destination'] for group in groups}
    if not required.issubset(present):
        _fail('RTF notice is missing an active default or mode-specific footer')
    return tuple(groups)


def verify_notice(data):
    """Verify raw RTF footer bytes, visible text, paragraph controls, and font evidence."""
    verified_footer_groups(data)


def clear_verified_footer_omissions(candidate, data):
    """Clear only footer-skip diagnostics after the exact footer groups verify."""
    groups = verified_footer_groups(data)
    destinations = {group['destination'] for group in groups}
    issues = candidate.get('issues', [])
    retained = [issue for issue in issues if not (
        issue.get('code') == 'rtf_destination_skipped'
        and issue.get('destination') in destinations
    )]
    if len(retained) != len(issues):
        candidate['issues'] = retained
        partial = bool(retained or candidate.get('geometry_issues_truncated'))
        candidate['status'] = 'partial' if partial else 'ok'
        candidate['partial'] = partial
        if isinstance(candidate.get('reading_assessment'), dict):
            from wps_diagnostics import summarize
            summarize(candidate)
    return groups


def preserve_verified_footer_groups(document, groups):
    """Attach already verified footer bytes to a reflow writer document."""
    if not groups or any(group.get('destination') not in FOOTER_DESTINATIONS
                         or not isinstance(group.get('raw'), bytes) for group in groups):
        raise ValueError('Only verified RTF footer groups may be preserved')
    flags = {(group.get('titlepg'), group.get('facingp')) for group in groups}
    if len(flags) != 1 or not all(type(value) is bool for value in next(iter(flags))):
        raise ValueError('Verified footer groups have inconsistent page-mode flags')
    document._verified_footer_groups = tuple(
        {'destination': group['destination'], 'raw': group['raw']} for group in groups
    )
    document.titlepg, document.facingp = next(iter(flags))
    document.ai_notice = True


def mark_private_docx(data):
    """Compatibility forwarding name for the separate OOXML footer adapter."""
    from wps_docx_footer import mark_private_docx as _mark_private_docx
    return _mark_private_docx(data)
