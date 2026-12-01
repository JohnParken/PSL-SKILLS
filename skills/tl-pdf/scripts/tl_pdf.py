#!/usr/bin/env python3
"""Read local PDF content through a bounded, versioned JSON command line."""
import argparse
from contextlib import ExitStack
import importlib
from importlib.metadata import PackageNotFoundError, version
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys

# Python -I excludes the command's directory. Resolve only this installation.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pdf_input import (InputError, MAX_BATCH_BYTES, MAX_FILE_BYTES, MAX_FILES, batch_fingerprint,
                       read_batch, supports_safe_open, validate_names)
from pdf_paging import (DEFAULT_BUDGET, MAX_BUDGET, MAX_PAGES, MIN_BUDGET, PAGE_WORK, REVISION,
                        RequestError, add_fragment, cursor_for, encode, envelope, fits, parse_ranges,
                        read_cursor, view_fingerprint)

DEPENDENCIES = {'pdfplumber': ('pdfplumber', '0.11.9'),
                'pdfminer.six': ('pdfminer', '20251230'), 'pypdfium2': ('pypdfium2', '5.7.0')}
TIMEOUT_SECONDS = 30
LINUX_MEMORY_BYTES = 1024 * 1024 * 1024
ERROR_CODES = {'ok': 0, 'partial': 3, 'error': 1}


class Parser(argparse.ArgumentParser):
    """Avoid reflecting unbounded or private argument values into diagnostics."""

    def error(self, _message):
        raise RequestError('invalid_arguments')


def options(argv):
    parser = Parser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--check', action='store_true', help='Check deployed reader and dependencies')
    modes.add_argument('--capabilities', action='store_true', help='Print the supported CLI contract and limits')
    modes.add_argument('--summary', action='store_true', help='Return file names and page counts only')
    parser.add_argument('--view', choices=('standard', 'compact'), help='Table row representation for reads')
    parser.add_argument('--pages', metavar='RANGE', help='Physical pages for each input, e.g. 1,3-5')
    parser.add_argument('--cursor', metavar='TOKEN', help='Opaque next_cursor from the previous response')
    parser.add_argument('--max-output-bytes', type=int, metavar='N', help='UTF-8 response budget, including newline')
    parser.add_argument('files', nargs='*', metavar='PDF', help='Top-level task filenames, in requested order')
    separator = argv.index('--') if '--' in argv else len(argv)
    args = parser.parse_intermixed_args(argv[:separator])
    args.files.extend(argv[separator + 1:])
    custom_read = args.pages is not None or args.cursor is not None or args.max_output_bytes is not None
    view_selected = args.view is not None
    if args.check or args.capabilities:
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
    return args


def capabilities():
    return {
        'api_version': 1,
        'projection_revision': REVISION,
        'views': ['standard', 'compact'],
        'features': ['batch', 'summary', 'physical_page_ranges', 'tables', 'byte_cursor', 'compact_table_rows',
                     'compact_footer_numbers'],
        'limits': {'files': MAX_FILES, 'file_bytes': MAX_FILE_BYTES, 'batch_bytes': MAX_BATCH_BYTES,
                   'pdf_pages': MAX_PAGES, 'pages_per_call': PAGE_WORK,
                   'default_output_bytes': DEFAULT_BUDGET, 'min_output_bytes': MIN_BUDGET,
                   'max_output_bytes': MAX_BUDGET, 'timeout_seconds': TIMEOUT_SECONDS},
    }


def check_environment():
    if sys.version_info < (3, 10) or not supports_safe_open():
        raise InputError('unsupported_execution_environment')
    for package, (module, required) in DEPENDENCIES.items():
        try:
            if version(package) != required:
                raise InputError(f'{module}_version_mismatch')
            importlib.import_module(module)
        except PackageNotFoundError as exc:
            raise InputError(f'{module}_missing') from exc
        except (ImportError, OSError) as exc:
            raise InputError(f'{module}_unusable') from exc
    try:
        importlib.import_module('pdf_projection')
        importlib.import_module('pdf_visibility')
    except (ImportError, OSError) as exc:
        raise InputError('reader_unavailable') from exc


def limit_worker():
    if sys.platform == 'linux':
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        if soft == resource.RLIM_INFINITY or soft > LINUX_MEMORY_BYTES:
            resource.setrlimit(resource.RLIMIT_AS, (LINUX_MEMORY_BYTES, hard))


def issue(name, code):
    return {'file': name, 'issue': code}


def open_document(stack, snapshot):
    import pdfplumber
    from pdfminer.pdfdocument import PDFEncryptionError

    if snapshot.issue:
        return None, snapshot.issue
    try:
        source = stack.enter_context(BytesIO(snapshot.data))
        doc = pdfplumber.open(source)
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
    items = []
    for snapshot in snapshots:
        with ExitStack() as stack:
            doc, problem = open_document(stack, snapshot)
            items.append(issue(snapshot.name, problem) if problem else {'file': snapshot.name, 'pages': len(doc.pages)})
    return envelope(items)


def page_content(page, view):
    from pdf_projection import project_page_with_metadata
    from pdf_visibility import ContentPage

    content = ContentPage(page.pdf, page.page_obj, page.page_number, page.initial_doctop)
    try:
        blocks, issues, footer = project_page_with_metadata(content, separate_footer=view == 'compact')
        if content.hidden_text:
            issues = sorted({*issues, 'hidden_text_omitted'})
        return blocks, issues, footer
    except MemoryError:
        raise
    except Exception:  # A bad page is reported without echoing parser internals.
        return [], ['page_unreadable'], None
    finally:
        content.close()


def read_content(snapshots, args):
    fingerprint = batch_fingerprint(snapshots, args.ranges, REVISION)
    fingerprint = view_fingerprint(fingerprint, args.view)
    position = read_cursor(args.cursor, fingerprint, len(snapshots))
    work = PAGE_WORK
    items = []
    while work and position.document < len(snapshots):
        snapshot = snapshots[position.document]
        with ExitStack() as stack:
            doc, problem = open_document(stack, snapshot)
            if doc and args.ranges and args.ranges[-1] > len(doc.pages):
                problem = 'page_range_outside_document'
            if problem:
                if position.page or position.block or position.offset:
                    raise RequestError('invalid_cursor')
                problem_item = issue(snapshot.name, problem)
                if problem == 'page_range_outside_document':
                    problem_item['total_pages'] = len(doc.pages)
                if not fits([*items, problem_item], args.budget):
                    break
                items.append(problem_item)
                position = position.next_document()
                work -= 1
                continue
            selection = args.ranges or range(1, len(doc.pages) + 1)
            if position.page >= len(selection):
                raise RequestError('invalid_cursor')
            items, position, work = read_document(doc, selection, snapshot.name, args.budget, items,
                                                  position, work, args.view)
    token = cursor_for(fingerprint, position) if position.document < len(snapshots) else None
    return envelope(items, token)


def read_document(doc, selection, name, budget, items, position, work, view):
    while work:
        page_number = selection[position.page]
        page = {'file': name, 'page': page_number}
        if position.page == 0 and not (position.block or position.offset):
            page['total_pages'] = len(doc.pages)
        blocks, issues, footer = page_content(doc.pages[page_number - 1], view)
        if issues:
            page['issues'] = issues
        if footer is not None and not (position.block or position.offset):
            page['footer_number'] = footer
        fragment, next_position = add_fragment(items, page, blocks, position, budget, view)
        if fragment is None:
            if not items:
                raise InputError('output_item_too_large')
            return items, position, 0
        items.append(fragment)
        if next_position.page == position.page:
            return items, next_position, 0
        position = next_position
        work -= 1
        if position.page == len(selection):
            return items, position.next_document(), work
    return items, position, work


def write_json(value):
    sys.stdout.buffer.write(encode(value))


def worker(args):
    limit_worker()
    check_environment()
    if args.check:
        return b'environment-ok\n', 0
    snapshots = read_batch(args.files)
    response = summarize(snapshots) if args.summary else read_content(snapshots, args)
    return encode(response), ERROR_CODES[response['status']]


def fail(code, status):
    print(code, file=sys.stderr)
    return status


def isolated_worker(args):
    # A private pipe carries bounded results. Mute parser streams at fd level,
    # so neither native warnings nor repeated parser errors accumulate in memory.
    with os.fdopen(os.dup(sys.stdout.fileno()), 'wb') as output, open(os.devnull, 'wb') as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
        try:
            data, code = worker(args)
        except (RequestError, InputError) as exc:
            data, code = str(exc).encode('ascii'), 2
        except MemoryError:
            data, code = b'resource_limit', 2
        except OSError:
            data, code = b'runtime_unavailable', 2
        output.write(data)
        return code


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    child = bool(argv and argv[0] == '--_worker')
    if child:
        argv.pop(0)
    try:
        args = options(argv)
        if args.capabilities:
            write_json(capabilities())
            return 0
        if child:
            return isolated_worker(args)
    except (RequestError, InputError) as exc:
        return fail(str(exc), 2)
    try:
        process = subprocess.run([sys.executable, '-I', '-B', str(Path(__file__).resolve()), '--_worker', *argv],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 check=False, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return fail('pdf_read_timeout', 2)
    except OSError:
        return fail('pdf_worker_unavailable', 2)
    if process.returncode not in (0, 1, 2, 3) or len(process.stdout) > args.budget:
        return fail('pdf_worker_failed', 2)
    if process.returncode == 2:
        # Native parser messages and tracebacks can contain sensitive input.
        # Only a fixed diagnostic from this module may cross the worker boundary.
        codes = {b'unsupported_execution_environment', b'batch_size_limit', b'invalid_cursor',
                 b'cursor_scope_changed', b'output_item_too_large', b'resource_limit', b'runtime_unavailable',
                 b'reader_unavailable'}
        codes.update(f'{module}_{suffix}'.encode('ascii') for module, _version in DEPENDENCIES.values()
                     for suffix in ('version_mismatch', 'missing', 'unusable'))
        diagnostic = process.stdout
        return fail(diagnostic.decode('ascii') if diagnostic in codes else 'pdf_worker_failed', 2)
    if not process.stdout:
        return fail('pdf_worker_failed', 2)
    sys.stdout.buffer.write(process.stdout)
    return process.returncode


if __name__ == '__main__':
    raise SystemExit(main())
