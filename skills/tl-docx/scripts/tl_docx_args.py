"""Read, create, edit and validate DOCX with python-docx."""

import re

from tl_contract import ContractParser, UsageError, draft_arguments, table_read_arguments, validate_table_read_arguments

MIN_BUDGET = 512
DEFAULT_OUTPUT_BUDGET = 32_768


def arguments(argv):
    """Parse the public command-line interface."""
    parser = ContractParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('check').add_argument('--write', action='store_true')
    actions.add_parser('capabilities')
    reader = actions.add_parser('read')
    reader.add_argument('source')
    view = reader.add_mutually_exclusive_group()
    view.add_argument('--summary', action='store_true', help='show document coverage and headings (32 KiB per stdout page)')
    view.add_argument('--headings', action='store_true', help='show outline only, without --details')
    view.add_argument('--paragraph-range', metavar='START:END')
    view.add_argument('--section', metavar='HEADING')
    reader.add_argument('--section-occurrence', type=int)
    reader.add_argument('--format', choices=('json', 'text', 'structure', 'xml'), default='json')
    reader.add_argument('--revisions', choices=('accepted', 'original', 'all'))
    related = reader.add_mutually_exclusive_group()
    related.add_argument('--include-related', dest='include_related', action='store_true', default=None)
    related.add_argument('--body-only', dest='include_related', action='store_false')
    reader.add_argument('--xml-part', action='append', default=[])
    report_view = reader.add_mutually_exclusive_group()
    report_view.add_argument('--report', action='store_true')
    report_view.add_argument('--compact-json', action='store_true')
    reader.add_argument('--tables', choices=('summary', 'rows'))
    table_read_arguments(reader)
    reader.add_argument('--table-header', action='append', default=[])
    reader.add_argument('-o', '--output')
    reader.add_argument('--delivery', action='store_true')
    reader.add_argument('--max-output-bytes', type=int)
    reader.add_argument('--cursor')
    reader.add_argument('--all-content', action='store_true')
    reader.add_argument('--fragment-records', action='store_true')
    content_view = reader.add_mutually_exclusive_group()
    content_view.add_argument('--content', action='store_true')
    content_view.add_argument('--full', action='store_true')
    reader.add_argument('--details', action='store_true', help='show locations and runs in the default JSON content view')
    cache = reader.add_mutually_exclusive_group()
    cache.add_argument('--cache', action='store_true')
    cache.add_argument('--cache-token')
    actions.add_parser('release-cache').add_argument('token')
    format_checker = actions.add_parser('verify-format')
    format_checker.add_argument('source')
    format_checker.add_argument('candidate')
    validator = actions.add_parser('validate')
    validator.add_argument('source')
    validator.add_argument('--strict-pagination', action='store_true')
    validator.add_argument('--strict-layout', action='store_true')
    validator.add_argument('--verbose', action='store_true')
    validator.add_argument('-o', '--output')
    validator.add_argument('--delivery', action='store_true')
    archiver = actions.add_parser('archive')
    archiver.add_argument('source')
    archiver.add_argument('--sha256', required=True)
    actions.add_parser('resume').add_argument('manifest')
    unpacker = actions.add_parser('unpack')
    unpacker.add_argument('source')
    unpacker.add_argument('-o', '--output')
    unpacker.add_argument('--delivery', action='store_true')
    draft_arguments(actions)
    for action in ('create', 'edit', 'comments', 'replace', 'repack'):
        writer = actions.add_parser(action)
        if action == 'create':
            writer.add_argument('--draft', help='consume a managed draft in place of stdin')
            writer.add_argument('--draft-bytes', type=int, help='expected final draft byte count')
        else:
            writer.add_argument('source')
            writer.add_argument('--expected-input-sha256', help='Require the input digest from the previous write receipt')
        writer.add_argument('output', nargs='?')
        writer.add_argument('--ai-notice', action='store_true', help='Ensure the final Word file has a visible AI generation notice')
        writer.add_argument('--exact-name', action='store_true')
        writer.add_argument('--task-id', help='optional unique 32-digit lowercase hexadecimal recovery identifier')
        writer.add_argument('--verbose', action='store_true')
        if action == 'replace':
            writer.add_argument('--parts', nargs='+')
            writer.add_argument('--require-no-placeholders', action='store_true')
    args = parser.parse_args(argv)
    if args.action == 'create' and (args.draft is None) != (args.draft_bytes is None):
        parser.error('--draft and --draft-bytes must be supplied together')
    if args.action == 'read':
        alternate_view = args.format != 'json' or any((args.report, args.compact_json, args.summary, args.headings, args.tables, args.tables_only))
        if args.content and alternate_view:
            parser.error('--content cannot be combined with another explicit output view')
        if args.full and alternate_view:
            parser.error('--full cannot be combined with another explicit output view')
        args.content = args.content or not (args.full or alternate_view)
        if args.details and not args.content:
            raise UsageError(
                '--details requires the default JSON content view. Remove --details to keep the selected view, '
                'or use --paragraph-range START:END --details to locate editable runs.',
                action='choose_read_view',
            )
        if args.fragment_records and (args.format not in ('json', 'structure') or args.max_output_bytes is None):
            parser.error('--fragment-records requires JSON/structure and an explicit --max-output-bytes')
        if (args.cache or args.cache_token) and (args.format != 'json' or args.output):
            parser.error('Parsing cache requires JSON stdout content/report output, without -o')
        if args.format == 'text' and (args.cursor is not None or args.max_output_bytes is not None or args.summary):
            parser.error('Text output cannot use cursors, a byte budget or summary mode')
        if args.max_output_bytes is not None and args.max_output_bytes < MIN_BUDGET:
            parser.error(f'Byte budget must be at least {MIN_BUDGET}')
        if args.all_content and (args.max_output_bytes is not None or args.cursor is not None
                                 or args.fragment_records or args.output is not None
                                 or args.format != 'json' or not args.content):
            parser.error('--all-content requires default JSON content stdout without paging or file output')
        if args.section_occurrence is not None and (not args.section or args.section_occurrence < 1):
            parser.error('--section-occurrence requires --section and a positive index')
        if args.xml_part and args.format not in ('structure', 'xml'):
            parser.error('--xml-part requires --format structure or xml')
        if args.format in ('structure', 'xml') and any((args.headings, args.summary, args.paragraph_range, args.section,
                                                       args.table_header, args.report, args.compact_json, args.tables)):
            parser.error('The XML views cannot be combined with report selectors')
        if args.format == 'xml' and (args.revisions or args.include_related is not None or args.cursor or args.max_output_bytes
                                     or len(args.xml_part) > 1):
            parser.error('The raw XML view returns one original part without revision or paging options')
        if args.format == 'text' and any((args.report, args.compact_json, args.tables, args.table_header)):
            parser.error('Report table options require JSON output')
        if args.tables and not args.compact_json:
            parser.error('--tables requires --compact-json')
        validate_table_read_arguments(args, parser)
        args._bounded_stdio = args.output is None
        if args._bounded_stdio and args.max_output_bytes is not None and args.max_output_bytes > DEFAULT_OUTPUT_BUDGET:
            parser.error('Stdout byte budget must be at most 32768')
    if getattr(args, 'delivery', False) and not args.output:
        parser.error('--delivery requires an explicit report output filename')
    if getattr(args, 'exact_name', False) and args.output is None:
        parser.error('--exact-name requires an explicit output filename')
    if getattr(args, 'task_id', None) is not None and not re.fullmatch(r'[0-9a-f]{32}', args.task_id):
        parser.error('--task-id requires 32 lowercase hexadecimal digits')
    return args
