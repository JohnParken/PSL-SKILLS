#!/usr/bin/env python3
"""Read local PDF content through a bounded, versioned JSON command line."""
import argparse
from bisect import bisect_right
from contextlib import ExitStack
from dataclasses import replace
import hashlib
import importlib
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
import math
import os
from pathlib import Path
import signal
import sys
from time import monotonic
import unicodedata

# Python -I excludes the command's directory. Resolve only this installation.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pdf_input import (InputError, MAX_BATCH_BYTES, MAX_FILE_BYTES, MAX_FILES, batch_fingerprint,
                       read_batch, supports_safe_open, validate_names)
from pdf_ocr import OCR_TIMEOUT_SECONDS, check_ocr_languages, read_ocr, valid_languages
from pdf_paging import (DEFAULT_BUDGET, MAX_BUDGET, MAX_PAGES, MIN_BUDGET, PAGE_WORK, REVISION,
                        OCRText, RequestError, add_fragment, cursor_for, encode, envelope, fits, parse_ranges,
                        read_cursor)

DEPENDENCIES = {'pdfplumber': ('pdfplumber', '0.11.9'),
                'pdfminer.six': ('pdfminer', '20251230')}
TIMEOUT_SECONDS = 30
SEARCH_PAGE_WORK = 32
OCR_PAGE_WORK = 2
TOC_FRONT_PAGES = 12
LINUX_MEMORY_BYTES = 1024 * 1024 * 1024
ERROR_CODES = {'ok': 0, 'partial': 3, 'error': 1}


class Parser(argparse.ArgumentParser):
    """Avoid reflecting unbounded or private argument values into diagnostics."""

    def error(self, _message):
        raise RequestError('invalid_arguments')


def options(argv):
    """Parse CLI options and reject invalid combinations before reading input."""
    parser = Parser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--check', action='store_true', help='Check the base PDF reader')
    modes.add_argument('--check-render', action='store_true', help='Check the reader and rendering dependency')
    modes.add_argument('--check-ocr', metavar='LANG', help='Check the reader, renderer and local OCR language data')
    modes.add_argument('--capabilities', action='store_true', help='Print the supported CLI contract and limits')
    modes.add_argument('--summary', action='store_true', help='Return file names and page counts only')
    modes.add_argument('--outline', action='store_true', help='Read bookmarks or printed contents in the first 12 pages')
    modes.add_argument('--find', action='append', metavar='TERM', help='Locate pages containing all literal search terms')
    modes.add_argument('--render', action='store_true', help='Emit one local PNG to a binary-capable host')
    modes.add_argument('--ocr', metavar='LANG', help='OCR selected pages locally, e.g. --ocr chi_sim+eng --pages 3-5')
    parser.add_argument('--view', choices=('standard', 'compact'), help='Table row representation for reads')
    parser.add_argument('--no-worker', action='store_true',
                        help='Compatibility alias; the protected CLI already runs without a worker')
    parser.add_argument('--details', action='store_true', help='Include form, table, or OCR evidence and positions')
    parser.add_argument('--pages', metavar='RANGE', help='Physical pages for each input, e.g. 1,3-5')
    parser.add_argument('--allow-partial-pages', action='store_true', help='Read existing requested pages and report missing pages (default for --pages)')
    parser.add_argument('--strict', action='store_true', help='Fail a file when any requested page is outside its page count')
    parser.add_argument('--crop', metavar='L,T,R,B', help='Render or OCR a normalized visible-page region')
    parser.add_argument('--cursor', metavar='TOKEN', help='Opaque next_cursor from the previous response')
    parser.add_argument('--max-output-bytes', type=int, metavar='N', help='UTF-8 response budget, including newline')
    parser.add_argument('files', nargs='*', metavar='PDF', help='Top-level task filenames, in requested order')
    separator = argv.index('--') if '--' in argv else len(argv)
    args = parser.parse_intermixed_args(argv[:separator])
    args.files.extend(argv[separator + 1:])
    custom_read = any(value is not None for value in (args.pages, args.crop, args.cursor, args.max_output_bytes)) or args.details
    view_selected = args.view is not None
    args.preflight = args.check or args.check_render or args.check_ocr is not None
    if args.preflight or args.capabilities:
        if args.files or custom_read or view_selected:
            raise RequestError('invalid_arguments')
    else:
        validate_names(args.files)
        if args.summary and (custom_read or view_selected):
            raise RequestError('invalid_arguments')
    args.view = args.view or 'standard'
    args.budget = DEFAULT_BUDGET if args.max_output_bytes is None else args.max_output_bytes
    if not MIN_BUDGET <= args.budget <= MAX_BUDGET:
        raise RequestError('invalid_output_budget')
    args.ranges = parse_ranges(args.pages)
    if args.strict and args.allow_partial_pages:
        raise RequestError('invalid_arguments')
    if args.allow_partial_pages and (not args.ranges or args.render):
        raise RequestError('invalid_arguments')
    if args.strict and (args.preflight or args.capabilities or args.summary or args.render):
        raise RequestError('invalid_arguments')
    args.effective_partial_pages = bool(args.ranges and not args.render and not args.strict)
    if args.details and (args.outline or args.find or args.render):
        raise RequestError('invalid_arguments')
    if args.outline and args.pages is not None:
        raise RequestError('invalid_arguments')
    if args.find:
        args.find = tuple(term.strip() for term in args.find)
        if len(args.find) > 4 or any(not valid_search_term(term) for term in args.find):
            raise RequestError('invalid_search_term')
    if args.crop is not None:
        if not (args.ocr or args.render):
            raise RequestError('invalid_arguments')
        args.crop = parse_crop(args.crop)
    if args.render:
        if len(args.files) != 1 or len(args.ranges) != 1:
            raise RequestError('render_requires_one_page')
        if args.cursor is not None or args.max_output_bytes is not None or view_selected:
            raise RequestError('invalid_arguments')
    if args.ocr is not None:
        if not args.ranges:
            raise RequestError('ocr_requires_pages')
        if not valid_languages(args.ocr):
            raise RequestError('invalid_ocr_language')
    if args.check_ocr is not None and not valid_languages(args.check_ocr):
        raise RequestError('invalid_ocr_language')
    return args


def valid_search_term(term):
    """Accept a nonempty search term without controls that fits the byte limit."""
    return (not any(unicodedata.category(char) in {'Cc', 'Cf', 'Cs'} for char in term)
            and 0 < len(term.encode('utf-8')) <= 64)


def parse_crop(text):
    """Parse and validate normalized crop coordinates for rendering or OCR."""
    if len(text) > 120:
        raise RequestError('render_invalid_crop')
    try:
        left, top, right, bottom = (float(value) for value in text.split(','))
    except ValueError as exc:
        raise RequestError('render_invalid_crop') from exc
    if not (all(map(math.isfinite, (left, top, right, bottom)))
            and 0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise RequestError('render_invalid_crop')
    return left, top, right, bottom


def capabilities():
    """Return the versioned public feature and resource-limit description."""
    from pdf_render import MAX_PREVIEW_BYTES

    return {
        'api_version': 1,
        'projection_revision': REVISION,
        'views': ['standard', 'compact'],
        # Keep bounded_cli_fallback as a compatibility token; the same bounded path is now the default.
        'features': ['batch', 'summary', 'physical_page_ranges', 'tables', 'byte_cursor', 'compact_table_rows',
                     'compact_footer_numbers', 'aligned_text_tables', 'acroform_values', 'text_annotations',
                     'single_page_local_ocr', 'outline', 'keyword_location', 'single_page_png',
                     'ocr_batch', 'ocr_region', 'ocr_line_details', 'table_details', 'form_details',
                     'partial_page_ranges', 'timeout_resume', 'operation_checks', 'bounded_cli_fallback',
                     'protected_in_process_cli', 'no_worker'],
        'render_media_type': 'image/png',
        'limits': {'files': MAX_FILES, 'file_bytes': MAX_FILE_BYTES, 'batch_bytes': MAX_BATCH_BYTES,
                   'pdf_pages': MAX_PAGES, 'pages_per_call': PAGE_WORK,
                   'default_output_bytes': DEFAULT_BUDGET, 'min_output_bytes': MIN_BUDGET,
                   'max_output_bytes': MAX_BUDGET, 'timeout_seconds': TIMEOUT_SECONDS,
                   'ocr_timeout_seconds': OCR_TIMEOUT_SECONDS, 'ocr_pages_per_call': OCR_PAGE_WORK,
                   'search_pages_per_call': SEARCH_PAGE_WORK, 'render_output_bytes': MAX_PREVIEW_BYTES},
    }


def check_dependency(package):
    """Confirm a package matches its pinned version and imports successfully."""
    module, required = DEPENDENCIES[package]
    try:
        if version(package) != required:
            raise InputError(f'{module}_version_mismatch')
        importlib.import_module(module)
    except PackageNotFoundError as exc:
        raise InputError(f'{module}_missing') from exc
    except (ImportError, OSError) as exc:
        raise InputError(f'{module}_unusable') from exc


def check_environment():
    """Check the interpreter, safe file access, and base PDF reader dependencies."""
    if sys.version_info < (3, 10) or not supports_safe_open():
        raise InputError('unsupported_execution_environment')
    for package in ('pdfminer.six', 'pdfplumber'):
        check_dependency(package)
    try:
        importlib.import_module('pdf_projection')
        importlib.import_module('pdf_visibility')
        importlib.import_module('pdf_locator')
        importlib.import_module('pdf_annotations')
    except (ImportError, OSError) as exc:
        raise InputError('reader_unavailable') from exc


def check_render_environment():
    """Validate the pinned native renderer without loading the Python PDFium wrapper."""
    from pdf_render import check_renderer
    from pdfium_native import PdfiumVersionError

    try:
        check_renderer()
    except PackageNotFoundError as exc:
        raise InputError('pypdfium2_missing') from exc
    except PdfiumVersionError as exc:
        raise InputError('pypdfium2_version_mismatch') from exc
    except (ImportError, OSError) as exc:
        raise InputError('pypdfium2_unusable') from exc


def local_guard_issue():
    """Arm a POSIX hard timeout and, on Linux, a hard address-space cap."""
    issue_code = 'hard_timeout_unavailable'
    try:
        # Keep the kernel default disposition: it terminates even a blocked native parser.
        if (signal.getsignal(signal.SIGALRM) != signal.SIG_DFL
                or signal.SIGALRM in signal.pthread_sigmask(signal.SIG_BLOCK, ())
                or signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0)):
            return issue_code
        if sys.platform == 'linux':
            issue_code = 'memory_limit_unavailable'
            import resource

            soft, hard = resource.getrlimit(resource.RLIMIT_AS)
            cap = min((value for value in (soft, hard, LINUX_MEMORY_BYTES)
                       if value != resource.RLIM_INFINITY), default=LINUX_MEMORY_BYTES)
            if (soft, hard) != (cap, cap):
                resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
                if resource.getrlimit(resource.RLIMIT_AS) != (cap, cap):
                    return issue_code
        issue_code = 'hard_timeout_unavailable'
        signal.setitimer(signal.ITIMER_REAL, TIMEOUT_SECONDS)
        remaining, interval = signal.getitimer(signal.ITIMER_REAL)
        if not (0 < remaining <= TIMEOUT_SECONDS and interval == 0):
            return issue_code
    except (ImportError, AttributeError, OSError, ValueError, RuntimeError):
        return issue_code
    return None


def issue(name, code):
    """Create a file-scoped issue record."""
    return {'file': name, 'issue': code}


def open_document(stack, snapshot):
    """Open an input snapshot and return the document or a fixed PDF issue."""
    import pdfplumber
    from pdfminer.pdfdocument import PDFEncryptionError

    if snapshot.issue:
        return None, snapshot.issue
    try:
        source = stack.enter_context(BytesIO(snapshot.data))
        doc = stack.enter_context(pdfplumber.open(source))
        if doc.doc.encryption:
            return None, 'encrypted_pdf'
        if not doc.doc.is_extractable:
            return None, 'extraction_restricted'
        count = len(doc.pages)
    except MemoryError:
        raise
    except Exception as exc:  # Parser-specific errors are deliberately kept out of model context.
        if isinstance(exc, PDFEncryptionError) or isinstance(exc.__context__, PDFEncryptionError):
            return None, 'encrypted_pdf'
        if isinstance(exc.__context__, MemoryError):
            raise exc.__context__ from None
        return None, 'unreadable_pdf'
    if not count:
        return None, 'no_pdf_pages'
    if count > MAX_PAGES:
        return None, 'pdf_page_limit'
    return doc, None


def summarize(snapshots):
    """Return one page-count record or issue for each input snapshot."""
    items = []
    for snapshot in snapshots:
        with ExitStack() as stack:
            doc, problem = open_document(stack, snapshot)
            items.append(issue(snapshot.name, problem) if problem else {'file': snapshot.name, 'pages': len(doc.pages)})
    return envelope(items)


def page_content(page, view, details=False):
    """Project a page’s readable content, annotations, issues, and compact-view footer."""
    from pdf_annotations import project_annotations
    from pdf_projection import project_page_with_metadata
    from pdf_visibility import ContentPage

    content = ContentPage(page.pdf, page.page_obj, page.page_number, page.initial_doctop)
    try:
        blocks, issues, footer = project_page_with_metadata(content, separate_footer=view == 'compact', details=details)
    except MemoryError:
        raise
    except Exception:  # A bad page is reported without echoing parser internals.
        blocks, issues, footer = [], ['page_unreadable'], None
    finally:
        content.close()
    if content.hidden_text:
        issues.append('hidden_text_omitted')
    try:
        annotations, annotation_issues = project_annotations(page, details=details)
    except MemoryError:
        raise
    except Exception:
        annotations, annotation_issues = [], {'annotations_unread'}
    return [*blocks, *annotations], sorted(set(issues) | annotation_issues), footer


def document_issue(snapshot, doc, problem, pages):
    """Return an input issue or a requested-page range issue for this document."""
    if problem:
        return issue(snapshot.name, problem)
    if pages and pages[-1] > len(doc.pages):
        return {**issue(snapshot.name, 'page_range_outside_document'), 'total_pages': len(doc.pages)}
    return None


def missing_intervals(pages):
    """Group consecutive missing page numbers into inclusive intervals."""
    intervals = []
    for page in pages:
        if intervals and page == intervals[-1][1] + 1:
            intervals[-1][1] = page
        else:
            intervals.append([page, page])
    return intervals


def read_content(snapshots, args):
    """Read selected pages with bounded pagination and resumable cursors."""
    fingerprint = batch_fingerprint(snapshots, args.ranges, REVISION)
    scope = [args.view, args.details, args.outline, args.find, args.ocr, args.crop, args.effective_partial_pages]
    fingerprint = hashlib.sha256(encode([fingerprint, scope])).hexdigest()
    position = read_cursor(args.cursor, fingerprint, len(snapshots))
    if position.result_digest and not args.ocr:
        raise RequestError('invalid_cursor')
    work = OCR_PAGE_WORK if args.ocr else SEARCH_PAGE_WORK if args.find else PAGE_WORK
    deadline = monotonic() + (TIMEOUT_SECONDS - OCR_TIMEOUT_SECONDS - 4 if args.ocr else TIMEOUT_SECONDS - 5)
    initial = position
    items = []

    def next_cursor(next_position):
        return cursor_for(fingerprint, next_position) if next_position.document < len(snapshots) else None

    while work and position.document < len(snapshots):
        if position != initial and monotonic() >= deadline:
            break
        snapshot = snapshots[position.document]
        with ExitStack() as stack:
            doc, problem = open_document(stack, snapshot)
            problem_item = document_issue(snapshot, doc, problem, args.ranges)
            missing = []
            if args.effective_partial_pages and problem_item and problem_item['issue'] == 'page_range_outside_document':
                valid_count = bisect_right(args.ranges, len(doc.pages))
                missing = missing_intervals(args.ranges[valid_count:])
                if valid_count:
                    problem_item = None
                elif args.allow_partial_pages:
                    problem_item['missing_pages'] = missing
            if problem_item:
                if position.page or position.block or position.offset:
                    raise RequestError('invalid_cursor')
                if not fits([*items, problem_item], args.budget):
                    break
                items.append(problem_item)
                position = position.next_document()
                work -= 1
                continue
            bookmarks, selection = document_selection(doc, args)
            if missing:
                selection = selection[:valid_count]
            if position.page >= len(selection):
                raise RequestError('invalid_cursor')
            position, work = read_document(doc, selection, snapshot, args, items, position, work,
                                           initial, deadline, bookmarks, missing)
    return envelope(items, next_cursor(position))


def document_selection(doc, args):
    """Choose bookmarks or pages for the requested outline or content read."""
    if args.outline:
        from pdf_bookmarks import read_bookmarks

        bookmarks = read_bookmarks(doc)
        has_target = any('target_page' in block['heading'] for block in bookmarks[0])
        selection = (0,) if has_target else range(0, min(TOC_FRONT_PAGES, len(doc.pages)) + 1)
        return bookmarks, selection
    return None, args.ranges or range(1, len(doc.pages) + 1)


def read_ocr_page(data, page_number, args):
    """OCR one selected page and return text or line-layout blocks."""
    if args.details:
        from pdf_ocr import read_ocr_layout

        blocks, problem = read_ocr_layout(data, page_number, args.ocr, crop=args.crop)
    else:
        text, problem = (read_ocr(data, page_number, args.ocr, crop=args.crop) if args.crop
                         else read_ocr(data, page_number, args.ocr))
        blocks = [OCRText(text)] if text else []
    return blocks, [problem] if problem else [], None


def project_selection(doc, selection, position, snapshot, args, bookmarks):
    """Project bookmarks, OCR, keyword hits, or page content for the current selection."""
    page_number = selection[position.page]
    if args.ocr:
        return read_ocr_page(snapshot.data, page_number, args)
    if page_number == 0:
        blocks, issues = bookmarks
        return blocks, issues, None
    page = doc.pages[page_number - 1]
    if args.find:
        from pdf_locator import read_search_page

        blocks, issues = read_search_page(page, args.find)
        return blocks, issues, None
    if args.outline:
        from pdf_locator import parse_printed_toc

        blocks, issues = parse_printed_toc(page)
        return blocks, issues, None
    blocks, issues, footer = page_content(page, args.view, args.details)
    if args.details and position.page and selection[position.page - 1] == page_number - 1:
        from pdf_table_details import link_previous_table

        link_previous_table(blocks, page_number, lambda: page_content(doc.pages[page_number - 2], args.view, True)[0])
    return blocks, issues, footer


def read_document(doc, selection, snapshot, args, items, position, work, initial, deadline, bookmarks, missing):
    """Append page fragments until the work or response byte budget is exhausted."""
    while work:
        if position != initial and monotonic() >= deadline:
            return position, 0
        page_number = selection[position.page]
        page = {'file': snapshot.name}
        if page_number:
            page['page'] = page_number
        if args.ocr and args.crop:
            page['region'] = args.crop
        continued = bool(position.block or position.offset)
        if not continued and (position.page == 0 or args.find):
            page['total_pages'] = len(doc.pages)
        scope_issues = []
        if not continued and position.page == 0 and missing:
            page['missing_pages'] = missing
            scope_issues.append('page_range_outside_document')
        blocks, issues, footer = project_selection(doc, selection, position, snapshot, args, bookmarks)
        issues = [*scope_issues, *issues]
        digest = ''
        if args.ocr:
            digest = hashlib.sha256(encode([blocks, issues])).hexdigest()[:24]
            if continued and position.result_digest != digest:
                raise RequestError('cursor_scope_changed')
        if issues:
            page['issues'] = issues
        if footer is not None and not continued:
            page['footer_number'] = footer
        if (args.find or (args.outline and page_number)) and not (blocks or issues):
            if continued:
                raise RequestError('invalid_cursor')
            next_position = position.next_page()
        else:
            fragment, next_position = add_fragment(items, page, blocks, position, args.budget, args.view)
            if fragment is None:
                if not items:
                    raise InputError('output_item_too_large')
                return position, 0
            items.append(fragment)
            if next_position.page == position.page:
                return replace(next_position, result_digest=digest), 0
        position = next_position
        work -= 1
        if position.page == len(selection):
            return position.next_document(), work
    return position, work


def render_content(snapshots, args):
    """Render the selected physical page as PNG after validating its PDF."""
    from pdf_render import render_page

    snapshot, = snapshots
    with ExitStack() as stack:
        doc, problem = open_document(stack, snapshot)
        problem_item = document_issue(snapshot, doc, problem, args.ranges)
        if problem_item:
            raise InputError(problem_item['issue'])
    rendered, problem = render_page(snapshot.data, args.ranges[0], args.crop)
    if problem or rendered is None:
        raise InputError(problem or 'render_failed')
    return rendered.png


def write_json(value):
    """Write one compact JSON line to standard output."""
    sys.stdout.buffer.write(encode(value))


def needs_renderer(args):
    """Identify operations that must validate the rendering dependencies."""
    return bool(args.render or args.ocr or args.check_render or args.check_ocr)


def execute_request(args):
    """Run an environment check or PDF request in the protected CLI process."""
    check_environment()
    if needs_renderer(args):
        check_render_environment()
    if args.check_ocr:
        problem = check_ocr_languages(args.check_ocr)
        if problem:
            raise InputError(problem)
    if args.preflight:
        return b'environment-ok\n', 0
    snapshots = read_batch(args.files)
    if args.render:
        return render_content(snapshots, args), 0
    if args.summary:
        response = summarize(snapshots)
    else:
        response = read_content(snapshots, args)
    return encode(response), ERROR_CODES[response['status']]


def fail(code, status, stream=None):
    """Print a fixed diagnostic to standard error and return its exit status."""
    if stream is None:
        print(code, file=sys.stderr)
    else:
        stream.write((code + '\n').encode('ascii'))
    return status


def request_payload(args):
    """Translate parser and runtime exceptions to fixed result codes."""
    try:
        return execute_request(args)
    except (RequestError, InputError) as exc:
        return str(exc).encode('ascii'), 2
    except MemoryError:
        return b'resource_limit', 2
    except OSError:
        return b'runtime_unavailable', 2
    except Exception:
        return b'pdf_worker_failed', 2


def fail_local_limits(reason, stream=None):
    """Add the established fixed guard diagnostic for an unsafe in-process call."""
    return fail('pdf_worker_limits_unavailable\n' + reason, 2, stream)


def run_protected_cli(args):
    """Mute parser streams and emit a bounded result from a disposable CLI."""
    with ExitStack() as stack:
        try:
            sink = stack.enter_context(open(os.devnull, 'wb'))
            output = stack.enter_context(os.fdopen(os.dup(1), 'wb'))
            errors = stack.enter_context(os.fdopen(os.dup(2), 'wb'))
        except OSError:
            return fail_local_limits('output_isolation_unavailable')
        try:
            os.dup2(sink.fileno(), 1)
            os.dup2(sink.fileno(), 2)
        except OSError:
            return fail_local_limits('output_isolation_unavailable', errors)
        data, code = request_payload(args)
        return emit_result(data, code, args, output, errors)


def main(argv=None, *, standalone=False):
    """Run the protected PDF CLI without creating a worker process."""
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        args = options(argv)
        if args.capabilities:
            write_json(capabilities())
            return 0
        if not standalone_cli_allowed(standalone):
            return fail_local_limits('local_cli_unsupported')
        problem = local_guard_issue()
        if problem:
            return fail_local_limits(problem)
        return run_protected_cli(args)
    except (RequestError, InputError) as exc:
        return fail(str(exc), 2)
    except OSError:
        return fail('pdf_worker_unavailable', 2)


def standalone_cli_allowed(standalone):
    """Allow process limits only inside a disposable isolated CLI entry point."""
    return bool(standalone and __name__ == '__main__' and os.name == 'posix'
                and sys.flags.isolated and sys.flags.dont_write_bytecode)


def emit_result(output, returncode, args, stream, errors=None):
    """Apply the public byte budget and fixed-diagnostic allowlist."""
    limit = args.budget
    if args.render:
        from pdf_render import MAX_PREVIEW_BYTES

        limit = MAX_PREVIEW_BYTES
    if returncode not in (0, 1, 2, 3) or len(output) > limit:
        return fail('pdf_worker_failed', 2, errors)
    if returncode == 2:
        # Native parser messages and tracebacks can contain sensitive input.
        codes = {b'unsupported_execution_environment', b'batch_size_limit', b'invalid_cursor',
                 b'cursor_scope_changed', b'output_item_too_large', b'resource_limit', b'runtime_unavailable',
                 b'reader_unavailable', b'ocr_unavailable', b'ocr_subprocess_forbidden', b'ocr_language_unavailable',
                 b'ocr_timeout', b'ocr_limit', b'ocr_failed', b'pypdfium2_missing',
                 b'pypdfium2_version_mismatch', b'pypdfium2_unusable'}
        if args.render:
            codes.update({b'render_failed', b'render_limit', b'render_invalid_crop', b'file_missing',
                          b'unsafe_or_unreadable_file', b'file_size_limit', b'invalid_pdf_signature', b'input_changed',
                          b'encrypted_pdf', b'extraction_restricted', b'unreadable_pdf', b'no_pdf_pages',
                          b'pdf_page_limit', b'page_range_outside_document'})
        codes.update(f'{module}_{suffix}'.encode('ascii') for module, _version in DEPENDENCIES.values()
                     for suffix in ('version_mismatch', 'missing', 'unusable'))
        diagnostic = output
        return fail(diagnostic.decode('ascii') if diagnostic in codes else 'pdf_worker_failed', 2, errors)
    if not output:
        return fail('pdf_worker_failed', 2, errors)
    if args.render and (returncode != 0 or not output.startswith(b'\x89PNG\r\n\x1a\n')):
        return fail('render_failed', 2, errors)
    stream.write(output)
    return returncode


if __name__ == '__main__':
    raise SystemExit(main(standalone=True))
