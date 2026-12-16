"""Bounded, content-identified WPS-family document and spreadsheet extraction."""
import argparse
import hashlib
import json
import zipfile
import zlib
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wps_cfb import CompoundFile, MAX_FILE_BYTES, MAX_STREAM_BYTES, SIGNATURE
from wps_access import ParseError, read_input, load_compound, resolve_chart_policy
from wps_binary_doc import (
    CLX_PAIR_INDEX,
    COMPRESSED_MAPPING,
    FC_LCB_START,
    FIB_LAYOUTS,
    MAX_CLX_BYTES,
    MAX_FIELD_DEPTH,
    MAX_FIELDS,
    MAX_OBJECT_MARKERS,
    MAX_PARAGRAPHS,
    MAX_PIECES,
    MAX_PRC_RECORDS,
    MAX_TEXTBOX_COPY_UNITS,
    MAX_UNITS,
    TEXTBOX_STORIES,
    Region,
    parse_streams,
    require,
)


def failure(status, location, message):
    from wps_access import diagnostic_context
    return {'status': status, 'location': location, 'message': message, 'diagnostic_context': diagnostic_context(status, location),
            'partial': False, 'text': None, 'producer_verified': False}


def _read_bytes(data, *, source=None, compatibility='data', chart_policy=None,
               field_policy=None, object_policy=None, revisions=None, include_related=False,
               hidden_text="include", binary_paragraph_sources=False, text_policy=None,
               reading_mode='content', include_image_bytes=False, _heading_selection=False, include_body_order=False,
               _footer_notice=None):
    """Identify content first; the suffix is provenance, never a format selector."""
    require(isinstance(data, bytes) and len(data) <= MAX_FILE_BYTES,
            {'stage': 'input'}, 'Input exceeds byte budget or is not bytes', 'resource_limit')
    require(compatibility in ('strict', 'legacy_excel_clsid', 'legacy_word_clsid', 'data'), {'stage': 'options'},
            'Unknown compatibility mode', 'unsupported')
    require(type(binary_paragraph_sources) is bool, {'stage': 'options'},
            'binary_paragraph_sources must be boolean', 'unsupported')
    require(text_policy in (None, 'strict', 'recover'), {'stage': 'options'}, 'Unknown binary text policy', 'unsupported')
    require(reading_mode in ('standard', 'content', 'maximum'), {'stage': 'options'},
            'Unknown reading mode', 'unsupported')
    require(revisions in (None, 'accepted', 'original', 'all'), {'stage': 'options'},
            'Unknown revisions policy', 'unsupported')
    maximum = reading_mode != 'standard'
    require(type(include_image_bytes) is bool and (not include_image_bytes or reading_mode == 'maximum'),
            {'stage': 'options'}, 'Image bytes require maximum reading', 'unsupported')
    if maximum:
        require(compatibility == 'data' and chart_policy in (None, 'reject'), {'stage': 'options'},
                'Maximum reading requires data compatibility without chart recovery', 'unsupported')
        require(field_policy in (None, 'cached_result') and object_policy in (None, 'placeholder'),
                {'stage': 'options'}, 'Maximum reading retains cached fields and object placeholders', 'unsupported')
        require(revisions in (None, 'accepted', 'all') and hidden_text == 'include' and text_policy in (None, 'recover'),
                {'stage': 'options'}, 'Maximum reading retains hidden text with accepted/all revision views and bounded recovery',
                'unsupported')
        include_related = True
        text_policy = 'recover'
        field_policy = 'cached_result'
        object_policy = 'placeholder'
    requested_field_policy, requested_object_policy = field_policy, object_policy
    field_policy = 'reject' if field_policy is None else field_policy
    object_policy = 'reject' if object_policy is None else object_policy
    requested_chart_policy = chart_policy
    chart_policy = resolve_chart_policy(chart_policy, 'strict')

    def finish(result):
        if maximum:
            from wps_maximum_view import complete_maximum
            result = complete_maximum(data, result, revisions=revisions, reading_mode=reading_mode)
        return result
    require(not include_image_bytes or data.startswith(SIGNATURE), {'stage': 'options'},
            'Image bytes are available only for binary MS-DOC', 'unsupported')
    if data.startswith((b'PK\x03\x04', b'PK\x05\x06')):
        require(text_policy is None or maximum, {'stage': 'options'},
                'Binary text policy does not apply to OOXML outside maximum reading', 'unsupported')
        require(not binary_paragraph_sources, {'stage': 'options'},
                'Binary paragraph sources do not apply to OOXML', 'unsupported')
        require(compatibility in ('strict', 'data') and chart_policy == 'reject'
                and (maximum or field_policy == 'reject' and object_policy == 'reject'), {'stage': 'options'},
                'Binary compatibility/field/chart options do not apply to OOXML', 'unsupported')
        from wps_ooxml import package_kind, read_bytes as read_ooxml_bytes
        try:
            family = package_kind(data)
        except (ValueError, KeyError, zipfile.BadZipFile, zlib.error) as exc:
            raise ParseError('invalid_or_unsupported', {'stage': 'OOXML package'}, str(exc)) from exc
        if family == 'spreadsheet':
            raise ParseError('unsupported', {'stage': 'OOXML package'},
                             'Spreadsheets (.et/.ett) require a spreadsheet skill supporting ET reading, regardless of its name. Locate its actual SKILL.md and resolve scripts from that skill root.')
        return finish(read_ooxml_bytes(data, revisions=revisions or 'accepted', include_related=include_related,
                                       hidden_text=hidden_text, recover_textboxes=maximum, include_body_order=include_body_order))
    if data.lstrip().startswith(b'{\\rtf'):
        require(hidden_text in ('include', 'exclude', 'annotate'), {'stage': 'options'},
                'Unknown RTF hidden-text policy', 'unsupported')
        require(not binary_paragraph_sources and text_policy in (None, 'recover'),
                {'stage': 'options'}, 'Requested option does not apply to RTF', 'unsupported')
        require(compatibility == 'data' and requested_chart_policy is None,
                {'stage': 'options'}, 'Requested compatibility or chart policy does not apply to RTF', 'unsupported')
        require(requested_object_policy in (None, 'reject', 'placeholder'), {'stage': 'options'},
                'Unknown RTF object policy', 'unsupported')
        require(requested_field_policy in (None, 'reject', 'cached_result'), {'stage': 'options'},
                'Unknown RTF field policy', 'unsupported')
        from wps_rtf_read import parse_rtf_bytes
        try:
            if maximum:
                from wps_maximum_view import read_rtf_maximum
                result = read_rtf_maximum(data, revisions)
            else:
                result = parse_rtf_bytes(data, hidden_text=hidden_text, revisions=revisions,
                                         object_policy=requested_object_policy or 'placeholder',
                                         include_related=include_related)
        except ParseError:
            raise
        except ValueError as exc:
            raise ParseError('corrupt', {'stage': 'RTF stream'}, str(exc)) from exc
        require(requested_field_policy != 'reject' or not result.get('field_count'), {'stage': 'RTF stream'},
                'RTF fields found; field-policy reject does not permit cached results', 'unsupported')
        return finish(result)
    require(data.startswith(SIGNATURE), {'stage': 'container'},
            'Unknown container; native private WPS/Works/ET formats unsupported', 'unsupported')
    require(hidden_text in ('include', 'annotate'), {'stage': 'options'}, 'Binary visibility is unknown; exclude unsupported', 'unsupported')
    compound = load_compound(data, compatibility, skip_large_optional=maximum)
    word = ('WordDocument',) in compound.streams
    workbooks = [path for path in compound.streams if len(path) == 1 and path[0].casefold() in ('workbook', 'book')]
    require(not (word and workbooks), {'stage': 'routing'},
            'Ambiguous document and workbook payloads; no branch chosen', 'unsupported')
    if word:
        require(compatibility in ('strict', 'legacy_word_clsid', 'data') and chart_policy == 'reject', {'stage': 'options'},
                'BIFF compatibility/chart options do not apply to MS-DOC', 'unsupported')
        require(revisions in (None, 'all'), {'stage': 'options'},
                'MS-DOC reads stored text; revision filtering unsupported', 'unsupported')
        effective_text_policy = text_policy or ('recover' if compatibility == 'data' else 'strict')
        if effective_text_policy == 'recover':
            field_policy = 'cached_result' if requested_field_policy is None else field_policy
            object_policy = 'placeholder' if requested_object_policy is None else object_policy
        result = parse_streams(compound.streams, field_policy=field_policy, object_policy=object_policy,
                               include_related=include_related, hidden_text=hidden_text,
                               binary_paragraph_sources=binary_paragraph_sources, text_policy=effective_text_policy,
                               maximum=maximum, include_image_bytes=include_image_bytes, content_only=reading_mode == 'content',
                               _heading_selection=_heading_selection, _footer_notice=_footer_notice)
        result['compatibility_mode'] = compatibility
        result['container_compatibility'] = compound.compatibility
        result['container_issues'] = compound.issues
        if compound.issues:
            result['issues'] = result.get('issues', []) + compound.issues
            result['status'] = 'partial'
            result['partial'] = True
        return finish(result)
    if workbooks:
        raise ParseError('unsupported', {'stage': 'routing'},
                         'Spreadsheets (.et/.ett) require a spreadsheet skill supporting ET reading, regardless of its name. Locate its actual SKILL.md and resolve scripts from that skill root.')
    raise ParseError('unsupported', {'stage': 'routing'},
                     'Require WordDocument payload; no supported document found')


def read_bytes(data, **options):
    """Read immutable bytes and add scope-limited confidence diagnostics."""
    from wps_diagnostics import summarize
    return summarize(_read_bytes(data, **options))


def read(path, **options):
    try:
        data = read_input(path)
        return read_bytes(data, source=str(path), **options)
    except (ParseError, OSError) as exc:
        from wps_diagnostics import summarize
        return summarize(failure(getattr(exc, 'status', 'io_error'),
                       getattr(exc, 'location', {'stage': 'input'}), str(exc)))


MAX_JSON_OUTPUT_BYTES = 16 * 1024 * 1024
DEFAULT_OUTPUT_BUDGET = 32768
DEFAULT_AUTO_PAGE_SIZE = DEFAULT_OUTPUT_BUDGET


def encode_result(result):
    # Retain the public limit and function used by existing callers/tests.
    from wps_result import encode_result as encode
    return encode(result, limit=MAX_JSON_OUTPUT_BYTES)


def text_output(result):
    """Render RTF's stored block order; keep the legacy JSON text field intact."""
    if result.get('format') != 'rtf' or not isinstance(result.get('blocks'), list):
        return result['text']
    chunks = []
    for block in result['blocks']:
        if block['type'] == 'paragraph':
            chunks.append(result['paragraphs'][block['index']]['text'])
        elif block['type'] == 'table':
            table = result['tables'][block['index']]
            chunks.extend('\t'.join(cell['text'] for cell in row) for row in table['rows'])
    return '\n'.join(chunks)


def check_environment():
    """Report import/runtime readiness; never read or accept a task document."""
    try:
        if sys.version_info < (3, 10):
            raise RuntimeError('Python >=3.10 required')
        import wps_cfb
        import wps_ooxml
        from xml.parsers import expat
        from wps_task_paths import TaskPaths
        access = TaskPaths()
        os.close(access.descriptor)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        print('check_kind=environment artifact_validation=not_run', file=sys.stderr)
        print('environment-failed: ' + str(exc), file=sys.stderr, flush=True)
        return 2 if sys.version_info < (3, 10) else 1
    print('check_kind=environment artifact_validation=not_run')
    print('ooxml-word=' + ('available' if expat.version_info >= (2, 6, 0)
                          else 'unavailable: Expat >=2.6 required'))
    print('ms-doc-chart-cache=' + ('available' if expat.version_info >= (2, 6, 0)
                                  else 'unavailable: Expat >=2.6 required'))
    print('environment-ok', flush=True)
    return 0


def _transport_page(result, data, options, args, *, max_chars, max_bytes, cache_token=None, selection=()):
    """Wire-only CLI metadata; keep canonical payload and cursor binding unchanged."""
    from wps_maximum_pages import project
    page_size = DEFAULT_AUTO_PAGE_SIZE if args.page_size is None else args.page_size
    replay = ['--page-size', str(page_size), '--max-output-chars', str(max_chars), '--max-output-bytes', str(max_bytes)]
    for key in ('reading_mode', 'compatibility', 'hidden_text', 'chart_policy',
                'object_policy', 'field_policy', 'text_policy', 'revisions'):
        value = options.get(key)
        if value is not None and (key, value) not in (
                ('reading_mode', 'content'), ('compatibility', 'data'), ('hidden_text', 'include')):
            replay.extend(['--' + key.replace('_', '-'), value])
    for key in ('include_related', 'binary_paragraph_sources', 'include_image_bytes'):
        if options.get(key):
            replay.append('--' + key.replace('_', '-'))
    default_profile = 'content' if args.reading_mode == 'content' and not args.binary_paragraph_sources else 'full'
    if args.profile != default_profile:
        replay.extend(['--profile', args.profile])
    if cache_token is not None:
        replay.append('--cache-token=' + cache_token)
    replay.extend(selection)
    binding = {**options, 'profile': args.profile}
    if selection:
        binding['selection'] = list(selection)
    return project(result, data, binding, page_size=page_size, cursor=args.cursor,
                   max_chars=max_chars, max_bytes=max_bytes, continuation_args=replay,
                   compact_envelope=bool(selection) or args.profile == args.reading_mode == 'content')



def _cached_content_cli(args, options, *, explicit_page):
    """Reuse only a verified content projection; ordinary cursor checks still run."""
    from wps_content_view import project_content
    from wps_maximum_pages import canonical
    from wps_read_cache import CacheError, ReadCache
    from wps_read_view import encoded, print_json_record
    from wps_result import encode_result as encode_content

    cache = ReadCache()
    entry = token = None
    default_budget = DEFAULT_OUTPUT_BUDGET
    max_chars = default_budget if args.max_output_chars is None else args.max_output_chars
    max_bytes = default_budget if args.max_output_bytes is None else args.max_output_bytes
    try:
        try:
            if args.release_cache is not None:
                snapshot = cache.read(args.release_cache, content_required=False)
                result = {'status': 'ok', 'cache_removed': bool(snapshot and cache.remove(snapshot[0]))}
                output = encoded(result)
            else:
                data = read_input(args.input)
                identity = [args.input, hashlib.sha256(data).hexdigest(), options, args.profile]
                binding = hashlib.sha256(canonical(identity).encode('utf-8')).hexdigest()
                snapshot = cache.read(args.cache_token, binding=binding) if args.cache_token is not None else None
                if snapshot is None:
                    result = project_content(read_bytes(data, source=args.input, **options))
                else:
                    entry, result = snapshot
                    token = args.cache_token
                output = None
                if result.get('status') in ('ok', 'partial') and not explicit_page:
                    try:
                        inline = {key: value for key, value in result.items() if key != 'scope'}
                        output = encode_content(inline, limit=max_bytes - 1, compact=True)
                    except ParseError:
                        pass
                if result.get('status') in ('ok', 'partial') and output is None:
                    # Store only pages which actually need a continuation. A cache
                    # token consumes the same fixed envelope budget as any option.
                    projection = result
                    result = _transport_page(projection, data, options, args, max_chars=max_chars,
                                             max_bytes=max_bytes, cache_token=token)
                    if args.cache and result['has_more']:
                        token = cache.store(binding, projection)
                        if token is not None:
                            try:
                                result = _transport_page(projection, data, options, args, max_chars=max_chars,
                                                         max_bytes=max_bytes, cache_token=token)
                            except ParseError:
                                cache.discard()  # The original uncached page still fits.
                    if entry is not None and not result['has_more']:
                        cache.remove(entry)
                if output is None:
                    output = encoded(result)
        except (CacheError, ParseError, OSError) as exc:
            result = failure(getattr(exc, 'status', 'read_cache_error'), {'stage': 'read_cache'}, str(exc))
            output = encoded(result)
            cache.discard()
        if 512 <= max_bytes and len(output.encode('utf-8')) + 1 > max_bytes:
            result = {'status': 'output_view_error', 'message': 'Result exceeds max-output-bytes'}
            output = encoded(result)
            cache.discard()
        print_json_record(output, max_bytes=max_bytes)
        sys.stdout.flush()
        cache.handoff()
        return 0 if result['status'] == 'ok' else 3 if result['status'] == 'partial' else 1
    finally:
        cache.close()


from wps_task_paths import cli_boundary, validate_argument


@cli_boundary
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', nargs='?', help='Read one WPS, RTF or DOC document per call')
    parser.add_argument('--profile', choices=('content', 'full', 'review', 'review-details'),
                        help='Content (default), full structure, format review or selected paragraph format details')
    parser.add_argument('--check-preset', choices=('official',), default=None,
                        help='Check saved formatting against the official preset (requires --profile review)')
    parser.add_argument('--format', choices=('json', 'text'), default='json')
    parser.add_argument('--reading-mode', choices=('standard', 'content', 'maximum'),
                        help='Defaults to content, or standard for summary, headings, paragraph range or section')
    parser.add_argument('--include-image-bytes', action='store_true', help='Include bounded base64 PNG bytes from binary MS-DOC in maximum mode')
    parser.add_argument('--compatibility', choices=('data', 'strict', 'legacy_excel_clsid', 'legacy_word_clsid'), default='data')
    parser.add_argument('--chart-policy', choices=('reject', 'opaque'), default=None)
    parser.add_argument('--object-policy', choices=('reject', 'placeholder'), default=None)
    parser.add_argument('--field-policy', choices=('reject', 'cached_result'), default=None)
    parser.add_argument('--text-policy', choices=('strict', 'recover'), default=None)
    parser.add_argument('--revisions', choices=('accepted', 'original', 'all'))
    parser.add_argument('--include-related', action='store_true')
    parser.add_argument('--binary-paragraph-sources', action='store_true')
    parser.add_argument('--hidden-text', choices=('include','exclude','annotate'), default='include')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--summary', action='store_true')
    parser.add_argument('--heading-only', action='store_true', help='Extract headings; implies standard unless a mode is specified')
    parser.add_argument('--paragraph-range', type=str)
    parser.add_argument('--section', type=str)
    selection_options = parser.add_mutually_exclusive_group()
    selection_options.add_argument('--compact-selection', action='store_true',
                                   help='Compatibility alias for default compact standard selection JSON')
    selection_options.add_argument('--verbose', action='store_true',
                                   help='Return detailed diagnostics and fields for standard selection JSON')
    parser.add_argument('--section-index', type=int, help='1-based paragraph index disambiguating a matching section heading')
    parser.add_argument('--sheet')
    parser.add_argument('--page-size', type=int)
    parser.add_argument('--cursor')
    parser.add_argument('--max-output-chars', type=int)
    parser.add_argument('--max-output-bytes', type=int)
    parser.add_argument('--all-content', action='store_true',
                        help='Return the complete content projection if it fits in 32 KiB; otherwise use default paging')
    parser.add_argument('--tables-only', action='store_true',
                        help='Return compact top-level body tables with physical and logical grid coordinates')
    parser.add_argument('--table-index', type=int,
                        help='Select one 0-based top-level body table; implies --tables-only')
    cache_options = parser.add_mutually_exclusive_group()
    cache_options.add_argument('--cache', action='store_true', help='Opt into task-local content pagination snapshots')
    cache_options.add_argument('--cache-token', help='Use the cache token from next_arguments only')
    cache_options.add_argument('--release-cache', help='Remove only this verified task-local snapshot')
    args, extra = parser.parse_known_args()
    if extra:
        if args.input and all(not value.startswith('-') for value in extra):
            parser.error('Read one input file per call. Run read_wps.py separately for each document.')
        parser.error('Unrecognized arguments. See --help for supported options.')
    if args.check_preset is not None and args.profile != 'review':
        parser.error('--check-preset requires --profile review')
    if args.profile in ('review', 'review-details'):
        from wps_review_cli import run_review
        return run_review(args, parser)
    selection_flags = [
        flag for flag, active in (
            ('--heading-only', args.heading_only), ('--summary', args.summary),
            ('--paragraph-range', args.paragraph_range is not None), ('--section', args.section is not None),
        ) if active
    ]
    if args.reading_mode is None:
        args.reading_mode = 'standard' if selection_flags else 'content'
    elif selection_flags and args.reading_mode != 'standard':
        parser.error(f'{selection_flags[0]} requires --reading-mode standard; omit --reading-mode to select it automatically')
    if ((args.tables_only or args.table_index is not None) and args.reading_mode == 'standard'
            and args.profile is None):
        args.profile = 'full'
    from wps_content_view import configure, project_content
    configure(args, parser)
    if args.include_image_bytes and (args.reading_mode != 'maximum' or args.check):
        parser.error('--include-image-bytes requires --reading-mode maximum and a binary document')
    if args.reading_mode != 'standard' and args.format != 'json':
        parser.error('Full content reading requires JSON to preserve separate recovered regions')
    if args.include_related and args.format == 'text':
        parser.error('--include-related requires --format json to preserve separate story regions')
    if args.binary_paragraph_sources and args.format == 'text':
        parser.error('--binary-paragraph-sources requires --format json to retain provenance ranges')
    if args.section_index is not None and (args.section is None or args.section_index < 1):
        parser.error('--section-index requires --section and a positive paragraph index')
    tables_only = args.tables_only or args.table_index is not None
    if tables_only:
        if args.table_index is not None and args.table_index < 0:
            parser.error('--table-index must be nonnegative')
        if args.format != 'json':
            parser.error('--tables-only and --table-index require JSON output')
        if (selection_flags or args.summary or args.sheet is not None or args.page_size is not None
                or args.cursor is not None or args.all_content or args.include_related
                or args.binary_paragraph_sources or args.include_image_bytes
                or args.cache or args.cache_token is not None or args.release_cache is not None):
            parser.error('Table-only reading cannot be combined with text selection, related stories, or cache options')
        if args.reading_mode == 'maximum':
            parser.error('Table-only reading uses standard table extraction; omit --reading-mode maximum')
        max_chars = DEFAULT_OUTPUT_BUDGET if args.max_output_chars is None else args.max_output_chars
        max_bytes = DEFAULT_OUTPUT_BUDGET if args.max_output_bytes is None else args.max_output_bytes
        if not 512 <= max_chars <= 2097152:
            parser.error('max-output-chars must be 512..2097152')
        if not 512 <= max_bytes <= DEFAULT_OUTPUT_BUDGET:
            parser.error('max-output-bytes must be 512..32768')
        table_options = dict(
            compatibility=args.compatibility, chart_policy=args.chart_policy,
            text_policy=args.text_policy, field_policy=args.field_policy,
            object_policy=args.object_policy, revisions=args.revisions,
            include_related=False, hidden_text=args.hidden_text,
            binary_paragraph_sources=False, reading_mode='standard', include_body_order=True,
        )
        try:
            data = read_input(args.input)
            table_result = read_bytes(data, source=str(args.input), **table_options)
            from wps_table_view import project_tables
            result = project_tables(table_result, args.table_index)
        except (ParseError, OSError) as exc:
            result = failure(getattr(exc, 'status', 'io_error'),
                             getattr(exc, 'location', {'stage': 'table_reading'}), str(exc))
            result['schema_version'] = 'wps_table_view_v1'
            result['tables'] = []
        from wps_read_view import encoded as encode_view, print_json_record
        encoded = encode_view(result)
        if len(encoded) + 1 > max_chars or len(encoded.encode('utf-8')) + 1 > max_bytes:
            # Prefer the original preview over optional editing metadata.
            for table in result.get('tables', []):
                for row in table['rows']:
                    for cell in row['cells']:
                        cell.pop('edit_target', None)
            encoded = encode_view(result)
        if len(encoded) + 1 > max_chars or len(encoded.encode('utf-8')) + 1 > max_bytes:
            result = {
                'schema_version': 'wps_table_view_v1', 'status': 'output_view_error',
                'partial': True, 'tables': [], 'table_count': result.get('table_count'),
                'requested_table_index': args.table_index, 'table_index_base': 0,
                'omitted_tables': result.get('table_count'),
                'diagnostics': [{
                    'code': 'table_view_exceeds_budget',
                    'message': 'Table preview exceeds this output budget; retry with --table-index N and a larger budget.',
                }],
            }
            encoded = encode_view(result)
        print_json_record(encoded, max_bytes=max_bytes)
        return 0 if result['status'] == 'ok' else 3 if result['status'] == 'partial' else 1
    standard_selection = (args.reading_mode == 'standard' and args.format == 'json' and not args.check
                          and bool(selection_flags))
    if (args.compact_selection or args.verbose) and not standard_selection:
        parser.error('--compact-selection and --verbose require standard JSON summary, heading, paragraph range or section output')
    compact_selection = standard_selection and not args.verbose
    if args.reading_mode != 'standard' and args.sheet is not None:
        parser.error('--sheet requires explicit --reading-mode standard')
    if args.check:
        if args.cache or args.cache_token is not None or args.release_cache is not None:
            parser.error('--check does not accept cache options')
        if any((args.summary, args.heading_only, args.paragraph_range is not None, args.section is not None,
                args.sheet is not None, args.page_size is not None, args.cursor is not None,
                args.max_output_chars is not None, args.max_output_bytes is not None, args.all_content)):
            parser.error('--check does not accept read-view options')
        return check_environment()
    if sys.version_info < (3, 10):
        parser.error('Python >=3.10 required')
    if args.release_cache is None:
        if not args.input:
            parser.error('input required')
        validate_argument(args.input)
    view_requested = any((args.summary, args.sheet is not None, args.page_size is not None, args.cursor is not None, args.max_output_chars is not None))
    selective_count = sum((args.heading_only, args.paragraph_range is not None, args.section is not None))
    if args.max_output_bytes is not None and not 512 <= args.max_output_bytes <= DEFAULT_OUTPUT_BUDGET:
        parser.error('max-output-bytes must be 512..32768')
    if selective_count > 1 or (selective_count and (args.summary or args.sheet is not None)):
        parser.error('Choose one selective mode; do not combine it with summary or sheet')
    if selective_count and args.format != 'json' and (view_requested or args.max_output_bytes is not None):
        parser.error('Selective pagination requires JSON output')
    view_requested = not selective_count and (view_requested or args.max_output_bytes is not None)
    if args.all_content and (view_requested or selective_count or args.format != 'json'
                             or args.profile != 'content' or args.reading_mode != 'content'):
        parser.error('--all-content requires default JSON content reading without view or selective options')
    if view_requested and (args.format != 'json' or args.reading_mode == 'standard' and (args.include_related or args.binary_paragraph_sources)):
        parser.error('Read views require JSON and main content only; use full reading for related stories or paragraph sources')
    options = dict(compatibility=args.compatibility, chart_policy=args.chart_policy, text_policy=args.text_policy,
                   field_policy=args.field_policy, object_policy=args.object_policy, revisions=args.revisions,
                   include_related=args.include_related, hidden_text=args.hidden_text,
                   binary_paragraph_sources=args.binary_paragraph_sources)
    options['reading_mode'] = args.reading_mode
    if args.include_image_bytes:
        options['include_image_bytes'] = True
    if args.cache or args.cache_token is not None or args.release_cache is not None:
        if (args.format != 'json' or args.profile != 'content' or args.reading_mode != 'content'
                or selective_count or args.all_content or args.include_related
                or args.binary_paragraph_sources or args.include_image_bytes):
            parser.error('Cache requires ordinary JSON content pagination')
        if args.release_cache is not None and (args.input or view_requested):
            parser.error('--release-cache is standalone')
        if (args.cache_token is not None) != (args.cursor is not None):
            parser.error('A resumed cache token must accompany its cursor; --cache starts on the first page')
        return _cached_content_cli(args, options, explicit_page=view_requested)
    effective_max_bytes = args.max_output_bytes or DEFAULT_OUTPUT_BUDGET
    encoded_content = None
    selected_data = None
    if view_requested:
        from wps_read_view import project
        try:
            data = read_input(args.input)
            result = read_bytes(data, source=str(args.input), **options)
            if args.reading_mode != 'standard':
                result = _transport_page(
                    project_content(result) if args.profile == 'content' else result, data, options, args,
                    max_chars=DEFAULT_OUTPUT_BUDGET if args.max_output_chars is None else args.max_output_chars,
                    max_bytes=DEFAULT_OUTPUT_BUDGET if args.max_output_bytes is None else args.max_output_bytes,
                )
            else:
                result = project(result, data, options, summary=args.summary, sheet=args.sheet,
                                 page_size=200 if args.page_size is None else args.page_size, cursor=args.cursor,
                                 max_chars=DEFAULT_OUTPUT_BUDGET if args.max_output_chars is None else args.max_output_chars,
                                 max_bytes=effective_max_bytes,
                                 compact_selection=compact_selection)
        except (ParseError, OSError) as exc:
            result = failure(getattr(exc, 'status', 'io_error'), getattr(exc, 'location', {'stage': 'input'}), str(exc))
    elif (not selective_count and args.format == 'json' and args.profile == 'content'
          and args.reading_mode == 'content' and not args.all_content):
        try:
            data = read_input(args.input)
            result = read_bytes(data, source=str(args.input), **options)
        except (ParseError, OSError) as exc:
            data = None
            result = failure(getattr(exc, 'status', 'io_error'), getattr(exc, 'location', {'stage': 'input'}), str(exc))
        result = project_content(result)
        if data is not None and result.get('status') in ('ok', 'partial'):
            from wps_result import encode_result as encode_content
            try:
                # Omit only the fixed help sentence in the inline CLI view, never
                # from the canonical paged result or --all-content export.
                inline = {key: value for key, value in result.items() if key != 'scope'}
                encoded_content = encode_content(inline, limit=DEFAULT_OUTPUT_BUDGET - 1, compact=True)
            except ParseError:
                try:
                    result = _transport_page(result, data, options, args,
                                             max_chars=DEFAULT_OUTPUT_BUDGET, max_bytes=DEFAULT_OUTPUT_BUDGET)
                except ParseError as exc:
                    result = failure(exc.status, exc.location, str(exc))
            effective_max_bytes = DEFAULT_OUTPUT_BUDGET
    elif selective_count:
        try:
            selected_data = read_input(args.input)
            result = read_bytes(selected_data, source=str(args.input),
                                _heading_selection=args.heading_only or args.section is not None, **options)
        except (ParseError, OSError) as exc:
            result = failure(getattr(exc, 'status', 'io_error'), getattr(exc, 'location', {'stage': 'input'}), str(exc))
    else:
        result = read(args.input, **options)
    if not view_requested and args.profile == 'content' and result.get('schema_version') not in ('wps_content_v1', 'wps_maximum_page_v1'):
        result = project_content(result)
    if selective_count and result.get('status') in ('ok', 'partial'):
        from wps_selective import project_headings, project_paragraph_range, project_section
        source_result = result
        try:
            if args.heading_only:
                result = project_headings(result)
            elif args.paragraph_range is not None:
                result = project_paragraph_range(result, args.paragraph_range)
            elif args.section is not None:
                result = project_section(result, args.section, args.section_index)
            if compact_selection:
                from wps_diagnostics import compact_selection_diagnostics
                result.pop('text', None)
                result = compact_selection_diagnostics(result, source_result)
        except ValueError as exc:
            result = failure('invalid_argument', {'stage': 'selective_reading'}, str(exc))
    if args.format == 'text' and result['status'] in ('ok', 'partial') and 'text' not in result:
        result = failure('unsupported', {'stage': 'output'}, 'Spreadsheet extraction requires JSON output')
    if args.format == 'text' and result['status'] in ('ok', 'partial'):
        text = text_output(result)
        if len(text.encode('utf-8')) <= effective_max_bytes:
            if hasattr(sys.stdout, 'buffer'):
                sys.stdout.buffer.write(text.encode('utf-8'))
            else:
                print(text, end='')
            if result['status'] == 'partial':
                issues = result.get('issues', result.get('diagnostics', []))
                diagnostic = json.dumps({'status': 'partial', 'issues': issues}, ensure_ascii=False)
                if len(diagnostic.encode('utf-8')) + 1 > DEFAULT_OUTPUT_BUDGET:
                    diagnostic = json.dumps({'status': 'partial', 'issues_omitted': len(issues)})
                print(diagnostic, file=sys.stderr)
            return 0 if result['status'] == 'ok' else 3
        result = failure('output_view_error', {'stage': 'output_view'}, 'Text exceeds 32 KiB; use JSON paging')
    if args.format == 'json' or result['status'] not in ('ok', 'partial'):
        try:
            if encoded_content is not None:
                encoded = encoded_content
            elif args.all_content:
                from wps_result import encode_result as encode_full
                encoded = encode_full(result, limit=effective_max_bytes - 1)
            elif selective_count and result['status'] in ('ok', 'partial'):
                from wps_read_view import encoded as encode_view
                encoded = encode_view(result) if compact_selection else encode_result(result)
                char_budget = args.max_output_chars or DEFAULT_OUTPUT_BUDGET
                if (args.cursor or args.page_size is not None or len(encoded) + 1 > char_budget
                        or len(encoded.encode('utf-8')) + 1 > effective_max_bytes):
                    selection = [selection_flags[0]]
                    if args.paragraph_range is not None:
                        selection.append(args.paragraph_range)
                    elif args.section is not None:
                        selection[0] = '--section=' + args.section
                    if args.section_index is not None:
                        selection.extend(['--section-index', str(args.section_index)])
                    if args.verbose:
                        selection.append('--verbose')
                    result = _transport_page(result, selected_data, options, args, max_chars=char_budget,
                                             max_bytes=effective_max_bytes, selection=selection)
                    encoded = encode_view(result)
            elif result.get('schema_version') in ('wps_read_view_v1', 'wps_maximum_page_v1'):
                from wps_read_view import encoded as encode_view
                encoded = encode_view(result)
            else:
                encoded = encode_result(result)
        except ParseError as exc:
            if args.all_content and exc.status == 'resource_limit':
                message = 'Complete content exceeds 32 KiB. Omit --all-content and follow next_arguments to read all pages.'
                result = failure('output_view_error', {'stage': 'output_view'}, message)
            else:
                result = failure(exc.status, exc.location, str(exc))
            encoded = json.dumps(result, ensure_ascii=False)
        if len(encoded.encode('utf-8')) + 1 > effective_max_bytes:
            result = failure('output_view_error', {'stage': 'output_view'}, 'Result exceeds UTF-8 budget; use bounded JSON reading or narrow the selection')
            encoded = json.dumps(result, ensure_ascii=False)
        from wps_read_view import print_json_record
        print_json_record(encoded, max_bytes=effective_max_bytes,
                          stream=sys.stderr if args.format == 'text' else sys.stdout)
    return 0 if result['status'] == 'ok' else 3 if result['status'] == 'partial' else 1


if __name__ == '__main__':
    sys.exit(main())
