"""Wire the explicit review profiles to the existing bounded JSON transport."""
from wps_access import ParseError, read_input
from wps_maximum_pages import canonical, project
from wps_read_view import print_json_record
from wps_review import read_format_review
from wps_task_paths import validate_argument


def _arguments(args, parser):
    from read_wps import DEFAULT_OUTPUT_BUDGET

    incompatible = (args.reading_mode is not None, args.check, args.format != 'json',
                    args.summary, args.heading_only, args.section is not None, args.section_index is not None,
                    args.sheet is not None, args.verbose, args.compact_selection, args.all_content, args.cache,
                    args.cache_token is not None, args.release_cache is not None,
                    args.tables_only, args.table_index is not None, args.include_related,
                    args.binary_paragraph_sources, args.include_image_bytes, args.chart_policy is not None,
                    args.object_policy is not None, args.field_policy is not None, args.text_policy is not None,
                    args.revisions is not None, args.hidden_text != 'include', args.compatibility == 'legacy_excel_clsid')
    if any(incompatible):
        parser.error('Review profiles use their own stored format view and support JSON, paragraph range and pagination options')
    if not args.input:
        parser.error('input required')
    if args.check_preset is not None and args.profile != 'review':
        parser.error('--check-preset requires --profile review')
    if (args.paragraph_range is None) != (args.profile == 'review'):
        parser.error('--profile review-details requires --paragraph-range START:END; --profile review covers the body')
    for name, value, maximum in (('max-output-chars', args.max_output_chars, 2097152),
                                 ('max-output-bytes', args.max_output_bytes, DEFAULT_OUTPUT_BUDGET)):
        if value is not None and not 512 <= value <= maximum:
            parser.error(f'{name} must be 512..{maximum}')
    if args.page_size is not None and not 1 <= args.page_size <= 262144:
        parser.error('page-size must be 1..262144 canonical JSON characters')


def _wire(data, result, args, max_chars, max_bytes):
    encoded = canonical(result)
    if args.cursor is None and args.page_size is None and len(encoded) + 1 <= max_chars and len(encoded.encode('utf-8')) + 1 <= max_bytes:
        return encoded
    # Every payload character requires at least one UTF-8 byte on the wire.
    # project() fits escaping and the continuation envelope within both budgets.
    size = min(max_chars, max_bytes) if args.page_size is None else args.page_size
    replay = ['--profile', args.profile, '--page-size', str(size),
              '--max-output-chars', str(max_chars), '--max-output-bytes', str(max_bytes)]
    if args.paragraph_range is not None:
        replay.extend(['--paragraph-range', args.paragraph_range])
    if args.compatibility != 'data':
        replay.extend(['--compatibility', args.compatibility])
    binding = {'profile': args.profile, 'selection': args.paragraph_range or 'whole_body_format',
               'compatibility': args.compatibility}
    if args.check_preset is not None:
        binding['check_preset'] = args.check_preset
        replay.extend(['--check-preset', args.check_preset])
    page = project(result, data, binding, page_size=size, cursor=args.cursor,
                   max_chars=max_chars, max_bytes=max_bytes, continuation_args=replay, compact_envelope=True)
    return canonical(page)


def run_review(args, parser):
    """Run an explicit JSON-only profile under the caller's task path boundary."""
    from read_wps import DEFAULT_OUTPUT_BUDGET, failure
    import sys

    _arguments(args, parser)
    if sys.version_info < (3, 10):
        parser.error('Python >=3.10 required')
    max_chars = args.max_output_chars or DEFAULT_OUTPUT_BUDGET
    max_bytes = args.max_output_bytes or DEFAULT_OUTPUT_BUDGET
    validate_argument(args.input)
    try:
        data = read_input(args.input)
        result = read_format_review(data, profile=args.profile, paragraph_range=args.paragraph_range,
                                    source=args.input, compatibility=args.compatibility, check_preset=args.check_preset)
        encoded = _wire(data, result, args, max_chars, max_bytes) if result['status'] in ('ok', 'partial') else canonical(result)
    except (ParseError, OSError) as exc:
        result = failure(getattr(exc, 'status', 'io_error'), getattr(exc, 'location', {'stage': 'input'}), str(exc))
        encoded = canonical(result)
    if len(encoded) + 1 > max_chars or len(encoded.encode('utf-8')) + 1 > max_bytes:
        encoded = canonical({'status': result['status'], 'partial': result['partial'],
                             'message': 'Review diagnostic exceeds the selected output budget'})
    print_json_record(encoded, max_bytes=max_bytes)
    return 0 if result['status'] == 'ok' else 3 if result['status'] == 'partial' else 1
