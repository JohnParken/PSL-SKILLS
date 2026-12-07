"""Keep current and stored revision views separate in maximum reading results."""
from wps_access import ParseError

CONTENT_FIELDS = ('text', 'paragraphs', 'tables', 'blocks', 'related_stories', 'ooxml_charts', 'body_blocks')


def _partial(result, code, message, *, stage='revision_view'):
    result['status'] = 'partial'
    result['partial'] = True
    field = 'diagnostics' if result.get('format') == 'ooxml-word' else 'issues'
    result.setdefault(field, []).append({'code': code, 'message': message, 'stage': stage})


def complete_maximum(data, result, *, revisions, reading_mode='maximum'):
    """Return accepted text when supported; never present mixed revisions as current."""
    result['reading_mode'] = reading_mode
    result['maximum_reading'] = {
        'stored_text_view': 'accepted-plus-separate-stored-revision-content',
        'related_content': 'requested', 'field_policy': 'cached_result-not-executed',
        'object_policy': 'placeholder-not-decoded', 'layout_verified': False,
        'producer_profile_verified': False,
    }
    if result.get('status') not in ('ok', 'partial'):
        result['content_view'] = 'unavailable'
        return result
    if 'ooxml_charts' in result:
        result['maximum_reading'].update(chart_policy='stored_native_chart_xml_only',
                                         object_policy='stored_native_charts_and_textboxes_not_rendered')
    if result.get('format') == 'ms_doc_subset':
        result['maximum_reading'].update(chart_policy='officeart_cache_only',
                                         object_policy='placeholder-with-optional-stored-png',
                                         stored_text_view='stored-text-revisions-unresolved')
        if reading_mode == 'content':
            result['maximum_reading'].update(chart_policy='officeart_cache_only', object_policy='placeholder-with-stored-object-text')
            result['content_reading'] = {
                'scope': 'supported_stored_text_tables_related_and_object_text',
                'not_requested': ['binary_image_payloads', 'paragraph_layout_only'],
                'embedded_object_contents_complete': False,
                'upgrade': '--reading-mode maximum',
            }
            _partial(result, 'binary_optional_content_not_requested',
                     'Image payloads were not inspected; image-only text or unsupported chart values may be missing. '
                     'Supported chart caches were requested; use maximum for media evidence; neither mode performs OCR or renders layout', stage='reading_scope')
        result['content_view'] = 'stored_text_not_verified_current'
        result['current_view_available'] = False
        _partial(result, 'current_revision_view_unresolved',
                 'Stored MS-DOC text may include deleted or inserted revisions; current wording cannot be verified')
        return result
    if result.get('current_view_available') is False:
        result['content_view'] = 'stored_text_not_verified_current'
        result['maximum_reading']['stored_text_view'] = 'stored-text-revisions-unresolved'
        _partial(result, 'current_revision_view_unresolved',
                 'Current wording could not be verified; only clearly labeled stored text is available')
        return result
    if revisions == 'all':
        result['content_view'] = 'all_stored_revisions_not_current'
        result['current_view_available'] = False
        result['maximum_reading']['stored_text_view'] = 'all-stored-revisions-not-current'
        _partial(result, 'all_revision_text_not_current',
                 'Explicit all view includes deleted and inserted text together; do not interpret it as current wording')
        return result
    result['content_view'] = 'accepted_supported_revision_view'
    result['current_view_available'] = True
    stored = {}
    try:
        if result.get('format') == 'ooxml-word':
            from wps_ooxml import read_bytes
            stored = read_bytes(data, revisions='all', include_related=True, recover_textboxes=True)
        elif result.get('format') == 'rtf':
            from wps_rtf_read import parse_rtf_bytes
            stored = parse_rtf_bytes(data, revisions='all', hidden_text='include',
                                     object_policy='placeholder', include_related=True)
        else:
            return result
        if stored.get('status') not in ('ok', 'partial'):
            raise ValueError('Stored revision view unavailable: ' + str(stored.get('status')))
    except (ParseError, ValueError) as exc:
        result['revision_content'] = {'status': 'unavailable', 'view': 'all_stored_not_current',
                                      'reason': str(exc),
                                      'source_status': getattr(exc, 'status', stored.get('status')),
                                      'location': getattr(exc, 'location', None),
                                      'diagnostics': stored.get('diagnostics', stored.get('issues', []))}
        _partial(result, 'stored_revision_content_unreadable',
                 'Current supported text was retained; the separate stored revision view could not be read')
        return result
    changed = any(result.get(key) != stored.get(key) for key in CONTENT_FIELDS)
    if changed:
        result['revision_content'] = {
            'status': stored['status'], 'view': 'all_stored_revisions_not_current',
            'interpretation': 'Separate complete stored view, not a list of changes or current wording',
            'content': {key: stored[key] for key in CONTENT_FIELDS if key in stored},
            'diagnostics': stored.get('diagnostics', stored.get('issues', [])),
        }
        _partial(result, 'separate_stored_revision_content',
                 'Current text and the separate stored revision view differ; deleted content is not part of current text')
    else:
        result['revision_content'] = {'status': 'partial' if stored['status'] == 'partial' else 'no_content_difference',
                                      'diagnostics': stored.get('diagnostics', stored.get('issues', [])),
                                      'view': 'all_stored_revisions_not_current',
                                      'claim': 'Compared supported content only; not a full revision inventory'}
        if stored['status'] == 'partial':
            _partial(result, 'stored_revision_view_partial',
                     'The stored revision view has known gaps even where supported text matches')
    return result


def read_rtf_maximum(data, revisions=None):
    """Keep stored text when the default current revision view cannot be verified."""
    from wps_rtf_read import parse_rtf_bytes
    from wps_rtf_visibility import UNSUPPORTED_FILTER_CONTROL
    try:
        return parse_rtf_bytes(data, revisions=revisions or 'accepted', hidden_text='include',
                               object_policy='placeholder', include_related=True)
    except ParseError as exc:
        recoverable = {
            'Incomplete RTF style reference',
            'RTF stylesheet revision properties are not reconstructed',
            'Unknown or historical RTF style properties are not reconstructed',
            'RTF historical/default properties or alternate view are unsupported',
            'Simultaneous deleted and revised RTF text is ambiguous',
        }
        reason = str(exc)
        if revisions is not None or exc.status != 'unsupported':
            raise
        if reason not in recoverable and not reason.startswith(UNSUPPORTED_FILTER_CONTROL):
            raise
        result = parse_rtf_bytes(data, revisions='all', hidden_text='include',
                                 object_policy='placeholder', include_related=True)
        result['current_view_available'] = False
        result['revision_view_reason'] = reason
        return result
