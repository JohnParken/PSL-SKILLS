"""Independent PDF inputs exercise the deployed read command and its envelope."""
import base64
from contextlib import ExitStack
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

ENTRY = Path(__file__).resolve().parents[1] / 'tl_pdf.py'
sys.path.insert(0, str(ENTRY.parent))
from pdf_input import Snapshot
from pdf_paging import Position, RequestError, add_fragment, encode
from tl_pdf import options, read_content


def restore_sparse_rows(rows):
    """Decode sparse rows while preserving null, empty, and omitted cells."""
    restored = []
    for mask, *values in rows:
        values = iter(values)
        restored.append([next(values) if state == 'v' else {'-': None, 'e': ''}[state] for state in mask])
        if next(values, None) is not None:
            raise AssertionError('Sparse row has values without columns')
    return restored


def stream_text(text, y, x=38, mode=0, size=10):
    """Create a text drawing command for a synthetic PDF page."""
    return b'BT /F1 %d Tf %d Tr %d %d Td (%s) Tj ET\n' % (size, mode, x, y, text)


def pdf_fixture(streams):
    """Build a minimal PDF from the supplied page content streams."""
    kids = ' '.join(f'{4 + 2 * index} 0 R' for index in range(len(streams)))
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        f'<< /Type /Pages /Count {len(streams)} /Kids [{kids}] >>'.encode(),
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>',
    ]
    for index, stream in enumerate(streams):
        objects.extend([
            (f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]'
             f' /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + index * 2} 0 R >>').encode(),
            b'<< /Length %d >>\nstream\n%s\nendstream' % (len(stream), stream),
        ])
    objects.append(b'<< /Title (private-metadata) /Author (private-author) >>')
    output = BytesIO()
    output.write(b'%PDF-1.4\n')
    offsets = []
    for index, body in enumerate(objects, 1):
        offsets.append(output.tell())
        output.write(b'%d 0 obj\n%s\nendobj\n' % (index, body))
    xref = output.tell()
    output.write(b'xref\n0 %d\n0000000000 65535 f \n' % (len(offsets) + 1))
    for offset in offsets:
        output.write(b'%010d 00000 n \n' % offset)
    output.write(b'trailer\n<< /Root 1 0 R /Size %d /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n'
                 % (len(offsets) + 1, len(offsets), xref))
    return output.getvalue()


class PDFCommandTests(unittest.TestCase):
    """End-to-end CLI tests for PDF reading, pagination, rendering, and input safety."""

    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        work_dir = resources.enter_context(tempfile.TemporaryDirectory(prefix='tl-pdf-task-'))
        self.work = Path(work_dir)

    def run_cli(self, *args, entry=ENTRY):
        """Run the CLI in the isolated task directory and capture its result."""
        return subprocess.run([sys.executable, '-I', '-B', str(entry), *args], cwd=self.work,
                              env={**os.environ, 'PATH': ''}, capture_output=True, timeout=36, check=False)

    def run_instrumented_cli(self, setup, *args, before_import=''):
        """Run setup code before invoking the CLI entry point in a subprocess."""
        entry = self.work / 'instrumented.py'
        entry.write_text(f'import sys\nsys.path.insert(0, {str(ENTRY.parent)!r})\n{before_import}\nimport tl_pdf\n'
                         f'tl_pdf.__file__ = __file__\n{setup}\nraise SystemExit(tl_pdf.main())\n', encoding='utf-8')
        return self.run_cli(*args, entry=entry)

    def read(self, *args, status=0):
        """Run the CLI and decode its successful JSON response."""
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, status, (result.stdout[:1000], result.stderr))
        self.assertEqual(result.stderr, b'')
        return json.loads(result.stdout)

    def write(self, filename, *streams):
        """Write a named synthetic PDF built from the supplied content streams."""
        (self.work / filename).write_bytes(pdf_fixture(streams))

    def test_check_capabilities_and_invalid_request(self):
        """Verify capability output and rejection of invalid CLI requests."""
        check = self.run_cli('--check')
        self.assertEqual((check.returncode, check.stdout, check.stderr), (0, b'environment-ok\n', b''))
        capabilities = self.read('--capabilities')
        self.assertEqual(capabilities['limits']['default_output_bytes'], 32768)
        self.assertEqual(capabilities['projection_revision'], 7)
        self.assertEqual(capabilities['views'], ['standard', 'compact'])
        self.assertIn('compact_table_rows', capabilities['features'])
        self.assertIn('compact_footer_numbers', capabilities['features'])
        self.assertIn('single_page_local_ocr', capabilities['features'])
        self.assertIn('timeout_resume', capabilities['features'])
        for args in (('--pages', '1-0', 'a.pdf'), ('../a.pdf',), ('a.pdf', 'a.pdf'),
                     ('--max-output-bytes', '4000', 'a.pdf')):
            with self.subTest(args=args):
                failed = self.run_cli(*args)
                self.assertEqual((failed.returncode, failed.stdout), (2, b''))
                self.assertTrue(failed.stderr)
        for args in (('--check', '--view', 'compact'), ('--capabilities', '--view', 'standard'),
                     ('--summary', '--view', 'compact', 'a.pdf')):
            with self.subTest(args=args):
                failed = self.run_cli(*args)
                self.assertEqual((failed.returncode, failed.stdout, failed.stderr),
                                 (2, b'', b'invalid_arguments\n'))

    def test_operation_checks_isolate_pdfium_and_ocr_failures(self):
        """Verify that operation checks isolate PDFium and OCR failures."""
        from test_pdf_locator import _pdf_fixture as outline_pdf

        self.write('sheet.pdf', stream_text(b'Confirmed text', 720))
        (self.work / 'outline.pdf').write_bytes(outline_pdf(outlines=({'title': '核对位置', 'page': 0},)))
        disabled_pdfium = '''
import pdf_render
def unavailable_renderer():
    raise tl_pdf.PackageNotFoundError('pypdfium2')
pdf_render.check_renderer = unavailable_renderer
'''
        plain = self.run_instrumented_cli(disabled_pdfium, 'sheet.pdf')
        self.assertEqual((plain.returncode, plain.stderr), (0, b''))
        self.assertEqual(json.loads(plain.stdout)['items'][0]['content'], ['Confirmed text'])
        outline = self.run_instrumented_cli(disabled_pdfium, '--outline', 'outline.pdf')
        self.assertEqual((outline.returncode, outline.stderr), (0, b''))
        heading, = json.loads(outline.stdout)['items'][0]['content']
        self.assertEqual(heading['heading'], {'title': '核对位置', 'level': 0, 'source': 'bookmark', 'target_page': 1})
        blocked = self.run_instrumented_cli(disabled_pdfium, '--check-render')
        self.assertEqual((blocked.returncode, blocked.stdout, blocked.stderr), (2, b'', b'pypdfium2_missing\n'))
        ready = self.run_cli('--check-render')
        self.assertEqual((ready.returncode, ready.stdout, ready.stderr), (0, b'environment-ok\n', b''))
        missing = self.run_cli('--check-ocr', 'eng')
        self.assertEqual((missing.returncode, missing.stdout, missing.stderr), (2, b'', b'ocr_unavailable\n'))

    def test_base_check_and_read_do_not_load_rendering_modules(self):
        """Keep base PDF reads available without the renderer or its wrappers."""
        self.write('sheet.pdf', stream_text(b'Confirmed text', 720))
        guarded = '''
class ForbiddenRendering:
    def find_spec(self, fullname, path=None, target=None):
        if fullname.partition('.')[0] in ('pdf_render', 'pdfium_native', 'pypdfium2', 'pypdfium2_raw'):
            raise SystemExit('Rendering dependency was imported')
sys.meta_path.insert(0, ForbiddenRendering())
'''
        check = self.run_instrumented_cli('', '--check', before_import=guarded)
        self.assertEqual((check.returncode, check.stdout, check.stderr), (0, b'environment-ok\n', b''))
        read = self.run_instrumented_cli('', 'sheet.pdf', before_import=guarded)
        self.assertEqual((read.returncode, read.stderr), (0, b''))
        self.assertEqual(json.loads(read.stdout)['items'][0]['content'], ['Confirmed text'])

    def test_render_and_ocr_preflight_work_without_platform_probe(self):
        """Forbid attempts before imports in the parent and the isolated worker."""
        self.write('sheet.pdf', stream_text(b'Confirmed text', 720))
        guarded = '''
import os
def blocked_probe():
    raise AssertionError('workspace disallows platform probing')
os.uname = blocked_probe
class ForbiddenPdfium:
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in ('pypdfium2', 'pypdfium2_raw'):
            raise AssertionError('Python PDFium wrapper was imported')
sys.meta_path.insert(0, ForbiddenPdfium())
'''
        rendered = self.run_instrumented_cli('', '--render', '--pages', '1', 'sheet.pdf', before_import=guarded)
        self.assertEqual((rendered.returncode, rendered.stderr), (0, b''))
        self.assertTrue(rendered.stdout.startswith(b'\x89PNG\r\n\x1a\n'))
        check = self.run_instrumented_cli('', '--check-ocr', 'eng', before_import=guarded)
        self.assertEqual((check.returncode, check.stdout, check.stderr), (2, b'', b'ocr_unavailable\n'))

    def test_denied_worker_keeps_the_isolation_boundary(self):
        """Return a fixed diagnostic when the host disallows worker creation."""
        self.write('sheet.pdf', stream_text(b'Confirmed text', 720))
        blocked = '''
def denied(*args, **kwargs):
    raise PermissionError('private diagnostic')
tl_pdf.subprocess.Popen = denied
'''
        for args in (('--check',), ('--summary', 'sheet.pdf'), ('sheet.pdf',)):
            with self.subTest(args=args):
                result = self.run_instrumented_cli(blocked, *args)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (2, b'', b'pdf_worker_unavailable\n'))

    def test_aligned_financial_rows_and_header_are_emitted_once_in_both_views(self):
        """Verify that aligned financial rows and header are emitted once in both views."""
        content = stream_text(b'Before the table', 744)
        content += stream_text(b'Item', 280) + stream_text(b'Balance', 280, x=240)
        for row, name, number in ((0, b'Fees', b'1,234'), (1, b'Refunds', b'-45'), (2, b'Net', b'1,189')):
            y = 266 - row * 16
            content += stream_text(name, y) + stream_text(number, y, x=240)
        content += stream_text(b'After the table', 180)
        self.write('aligned.pdf', content)
        for view in ('standard', 'compact'):
            with self.subTest(view=view):
                page, = self.read('--view', view, 'aligned.pdf')['items']
                before, table, after = page['content']
                self.assertEqual((before, after), ('Before the table', 'After the table'))
                self.assertEqual((table['table'], table['row'], table['source']), (1, 1, 'aligned_text'))
                self.assertEqual(table['rows'], [['Item', 'Balance'], ['Fees', '1,234'], ['Refunds', '-45'], ['Net', '1,189']])

    def test_prose_columns_and_short_pairs_remain_text(self):
        """Verify that prose columns and short pairs remain text."""
        content = b''.join(stream_text(left, y) + stream_text(right, y, x=300) for y, left, right in (
            (720, b'Left text one', b'Right text one'), (700, b'Left text two', b'Right text two'),
            (680, b'Left text three', b'Right text three'), (650, b'One numeric line', b'123'),
            (630, b'Second numeric line', b'456'),
        ))
        self.write('prose.pdf', content)
        page, = self.read('prose.pdf')['items']
        self.assertTrue(all(isinstance(block, str) for block in page['content']))
        self.assertIn('Right text three', '\n'.join(page['content']))

    def test_separate_ruled_strips_keep_the_same_row_label(self):
        """Verify that separate ruled strips keep the same row label."""
        content = b''.join(b'%d %d 74 18 re S\n' % (x, y) for x in (35, 115, 195) for y in (630, 648, 666))
        for row, items in enumerate(((b'Sales', b'12,346', b'9,876'), (b'Fees', b'1,020', b'908'),
                                     (b'Total', b'13,366', b'10,784'))):
            content += b''.join(stream_text(value, 672 - 18 * row, x=x) for x, value in zip((38, 119, 199), items))
        self.write('strips.pdf', content)
        page, = self.read('strips.pdf')['items']
        table, = page['content']
        self.assertEqual(table['source'], 'aligned_text')
        self.assertEqual(table['rows'], [['Sales', '12,346', '9,876'], ['Fees', '1,020', '908'],
                                         ['Total', '13,366', '10,784']])

    def test_ocr_is_opt_in_and_validates_page_and_language_scope(self):
        """Verify OCR is opt-in and validates requested page and language scope."""
        self.write('page.pdf', stream_text(b'Native text', 720))
        for extra, error in ((('--ocr', 'eng'), b'ocr_requires_pages\n'),
                             (('--ocr', '../lang', '--pages', '1'), b'invalid_ocr_language\n')):
            result = self.run_cli('page.pdf', *extra)
            self.assertEqual((result.returncode, result.stdout, result.stderr), (2, b'', error))
        failure = self.read('page.pdf', '--ocr', 'chi_sim+eng', '--pages', '2', status=1)
        self.assertEqual(failure['items'][0]['issue'], 'page_range_outside_document')
        result = self.read('page.pdf', '--ocr', 'eng', '--pages', '1', status=3)
        self.assertEqual(result['items'][0]['issues'], ['ocr_unavailable'])
        self.assertEqual(result['items'][0]['content'], [])
        self.assertEqual(self.read('page.pdf')['items'][0]['content'], ['Native text'])

    def test_ocr_batch_is_resumable_and_keeps_independent_page_issues(self):
        """Verify that OCR batch is resumable and keeps independent page issues."""
        snapshots = [Snapshot('pages.pdf', pdf_fixture([b'', b'', b'']))]
        args = options(['pages.pdf', '--ocr', 'eng', '--pages', '1-3'])
        with patch('tl_pdf.read_ocr', side_effect=[('first', None), ('', 'ocr_timeout'), ('third', None)]):
            first = read_content(snapshots, args)
            self.assertEqual(first['status'], 'partial')
            self.assertEqual([item['page'] for item in first['items']], [1, 2])
            self.assertEqual(first['items'][1]['issues'], ['ocr_timeout'])
            args.cursor = first['next_cursor']
            self.assertTrue(args.cursor)
            rest = read_content(snapshots, args)
        self.assertEqual(rest['items'][0]['content'], [{'ocr': 'third'}])
        self.assertEqual(rest['items'][0]['page'], 3)
        self.assertIsNone(rest['next_cursor'])

    def test_find_uses_all_terms_and_returns_bounded_page_hits(self):
        """Verify keyword search requires all terms and returns bounded page hits."""
        self.write('find.pdf', stream_text(b'Annual Report', 720), stream_text(b'Parent Revenue', 730)
                   + stream_text(b'Operating Income', 715), stream_text(b'Consolidated Operating Income', 740))
        result = self.read('--find', 'parent revenue', '--find', 'operating income',
                           '--max-output-bytes', '4096', 'find.pdf')
        item, = result['items']
        self.assertEqual((item['page'], item['total_pages']), (2, 3))
        self.assertIn('Operating Income', str(item['content']))
        self.assertIsNone(result['next_cursor'])

    def test_find_cursor_moves_across_empty_batches_and_binds_terms(self):
        """Verify that find cursor moves across empty batches and binds terms."""
        self.write('find.pdf', *([stream_text(b'Irrelevant', 720)] * 32), stream_text(b'Far Away', 720))
        first = self.read('--find', 'Far Away', 'find.pdf')
        self.assertEqual(first['items'], [])
        self.assertTrue(first['next_cursor'])
        token = first['next_cursor']
        second = self.read('--find', 'Far Away', '--cursor', token, 'find.pdf')
        self.assertEqual(second['items'][0]['page'], 33)
        self.assertIsNone(second['next_cursor'])
        changed = self.run_cli('--find', 'Elsewhere', '--cursor', token, 'find.pdf')
        self.assertEqual((changed.returncode, changed.stdout, changed.stderr), (2, b'', b'cursor_scope_changed\n'))

    def test_render_outputs_local_binary_png_and_refuses_multiple_pages(self):
        """Verify that render outputs local binary PNG and refuses multiple pages."""
        self.write('picture.pdf', b'1 0 0 rg 0 0 612 792 re f\n')
        result = self.run_cli('--render', '--pages', '1', '--crop', '0.25,0.25,0.75,0.75', 'picture.pdf')
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        self.assertTrue(result.stdout.startswith(b'\x89PNG\r\n\x1a\n'))
        with Image.open(BytesIO(result.stdout)) as thumbnail:
            self.assertEqual(thumbnail.size, (612, 792))
            self.assertEqual(thumbnail.convert('RGB').getpixel((100, 100)), (255, 0, 0))
        invalid = self.run_cli('--render', '--pages', '1-2', 'picture.pdf')
        self.assertEqual((invalid.returncode, invalid.stdout, invalid.stderr), (2, b'', b'render_requires_one_page\n'))

    def test_ocr_fragments_keep_provenance_and_invalidate_if_recognition_changes(self):
        """Verify that OCR fragments keep provenance and invalidate if recognition changes."""
        snapshots = [Snapshot('page.pdf', pdf_fixture([b'']))]
        args = options(['page.pdf', '--ocr', 'chi_sim+eng', '--pages', '1', '--max-output-bytes', '4096'])
        body = '中文扫描\n金额 12,345\n' * 300
        with patch('tl_pdf.read_ocr', return_value=(body, None)) as recognizer:
            first = read_content(snapshots, args)
            token = first['next_cursor']
            self.assertTrue(token)
            rebuilt = []
            result = first
            while True:
                self.assertLessEqual(len(encode(result)), 4096)
                page, = result['items']
                if rebuilt:
                    self.assertTrue(page['text_continued'])
                    self.assertNotIn('total_pages', page)
                fragment, = page['content']
                rebuilt.append(fragment['ocr'])
                args.cursor = result['next_cursor']
                if not args.cursor:
                    break
                result = read_content(snapshots, args)
            self.assertEqual(''.join(rebuilt), body)
            recognizer.assert_called_with(snapshots[0].data, 1, 'chi_sim+eng')
            args.cursor = token
            recognizer.return_value = (body + 'changed', None)
            with self.assertRaisesRegex(RequestError, 'cursor_scope_changed'):
                read_content(snapshots, args)

    def test_batch_summary_ranges_source_order_and_no_metadata(self):
        """Verify batched summaries return per-file page ranges in source order without PDF metadata."""
        self.write('甲 报告.pdf', stream_text(b'FIRST', 720), stream_text(b'SECOND', 720))
        self.write('B.Pdf', stream_text(b'THIRD', 720), stream_text(b'FOURTH', 720))
        inventory = self.read('--summary', '甲 报告.pdf', 'B.Pdf')
        self.assertEqual(inventory['items'], [{'file': '甲 报告.pdf', 'pages': 2}, {'file': 'B.Pdf', 'pages': 2}])
        result = self.read('甲 报告.pdf', 'B.Pdf', '--pages', '2,2')
        self.assertEqual(result['items'], [{'file': '甲 报告.pdf', 'page': 2, 'total_pages': 2,
                                            'content': ['SECOND']},
                                           {'file': 'B.Pdf', 'page': 2, 'total_pages': 2,
                                            'content': ['FOURTH']}])
        self.assertIsNone(result['next_cursor'])

    def test_malformed_file_and_out_of_range_do_not_drop_other_files(self):
        """Verify that malformed file and out of range do not drop other files."""
        (self.work / 'bad.pdf').write_bytes(b'%PDF-1.4\nnot a document\n')
        self.write('short.pdf', stream_text(b'NOT SELECTED', 720))
        self.write('good.pdf', b'', stream_text(b'KEPT', 720))
        result = self.read('--pages', '2', 'bad.pdf', 'short.pdf', 'good.pdf', status=3)
        self.assertEqual(result, {'status': 'partial', 'items': [
            {'file': 'bad.pdf', 'issue': 'unreadable_pdf'},
            {'file': 'short.pdf', 'issue': 'page_range_outside_document', 'total_pages': 1},
            {'file': 'good.pdf', 'page': 2, 'total_pages': 2, 'content': ['KEPT']},
        ], 'next_cursor': None})
        single = self.read('--pages', '2', 'short.pdf', status=1)
        self.assertEqual(single, {'status': 'error', 'items': [
            {'file': 'short.pdf', 'issue': 'page_range_outside_document', 'total_pages': 1},
        ], 'next_cursor': None})

    def test_mixed_page_ranges_keep_requested_pages_and_report_missing_intervals(self):
        """Verify that mixed page ranges keep requested pages and report missing intervals."""
        self.write('short.pdf', stream_text(b'SHORT ONE', 720), stream_text(b'SHORT TWO', 720))
        self.write('long.pdf', *(stream_text(f'LONG {page}'.encode(), 720) for page in range(1, 7)))
        base = ['--pages', '1-3,5-6', 'short.pdf', 'long.pdf']
        strict = self.read('--strict', *base, status=3)
        self.assertEqual(strict['items'][0]['issue'], 'page_range_outside_document')
        default_partial = self.read(*base, status=3)
        partial = self.read('--allow-partial-pages', *base, status=3)
        self.assertEqual(default_partial, partial)
        first, second, *later = partial['items']
        self.assertEqual((first['page'], first['content'], first['missing_pages']), (1, ['SHORT ONE'], [[3, 3], [5, 6]]))
        self.assertEqual(first['issues'], ['page_range_outside_document'])
        self.assertEqual((second['page'], second['content']), (2, ['SHORT TWO']))
        self.assertNotIn('missing_pages', second)
        self.assertEqual([item['page'] for item in later], [1, 2, 3, 5, 6])
        all_missing = self.read('--allow-partial-pages', '--pages', '4-5', 'short.pdf', status=1)
        self.assertEqual(all_missing['items'][0]['missing_pages'], [[4, 5]])
        no_hit = self.read('--allow-partial-pages', '--find', 'ABSENT', '--pages', '1-3', 'short.pdf', status=3)
        item, = no_hit['items']
        self.assertEqual((item['page'], item['content'], item['missing_pages']), (1, [], [[3, 3]]))

    def test_timeout_preserves_prior_page_and_resumes_after_the_omission(self):
        """Verify that timeout preserves prior page and resumes after the omission."""
        self.write('three.pdf', *(stream_text(text, 720) for text in (b'FIRST', b'SLOW', b'THIRD')))
        stall_page_two = '''
from time import sleep
tl_pdf.TIMEOUT_SECONDS = 7
project = tl_pdf.project_selection
def slow_projection(doc, selection, position, *args):
    if selection[position.page] == 2:
        sleep(12)
    return project(doc, selection, position, *args)
tl_pdf.project_selection = slow_projection
'''
        args = ['--max-output-bytes', '4096', 'three.pdf']
        result = self.run_instrumented_cli(stall_page_two, *args)
        self.assertEqual((result.returncode, result.stderr), (3, b''))
        self.assertLessEqual(len(result.stdout), 4096)
        reply = json.loads(result.stdout)
        self.assertEqual(reply['status'], 'partial')
        self.assertEqual([(item['page'], item['content']) for item in reply['items']], [(1, ['FIRST']), (2, [])])
        self.assertEqual(reply['items'][1]['issues'], ['page_timeout'])
        follow = self.read('--cursor', reply['next_cursor'], *args)
        self.assertEqual([(item['page'], item['content']) for item in follow['items']], [(3, ['THIRD'])])
        self.assertIsNone(follow['next_cursor'])

    def test_input_budget_returns_earlier_and_later_pdf_content(self):
        """Verify that input budget returns earlier and later PDF content."""
        self.write('first.pdf', stream_text(b'FIRST PDF', 720))
        self.write('omitted.pdf', stream_text(b'EXTRA PDF', 720) + b'%' + b' ' * 1500 + b'\n')
        self.write('last.pdf', stream_text(b'LAST PDF', 720))
        limit = (self.work / 'first.pdf').stat().st_size + (self.work / 'last.pdf').stat().st_size
        result = self.run_instrumented_cli(f'import pdf_input\npdf_input.MAX_BATCH_BYTES = {limit}',
                                           'first.pdf', 'omitted.pdf', 'last.pdf')
        self.assertEqual((result.returncode, result.stderr), (3, b''))
        first, omitted, last = json.loads(result.stdout)['items']
        self.assertEqual(first['content'], ['FIRST PDF'])
        self.assertEqual(omitted, {'file': 'omitted.pdf', 'issue': 'batch_size_limit'})
        self.assertEqual(last['content'], ['LAST PDF'])

    def test_excess_inline_images_keep_the_visible_text_layer(self):
        """Verify that excess inline images keep the visible text layer."""
        image = b'q 10 0 0 10 100 300 cm BI /W 1 /H 1 /BPC 8 /CS /RGB ID \x00\x00\x00 EI Q\n'
        self.write('images.pdf', stream_text(b'VERIFIABLE TITLE', 720) + image * 1001)
        item, = self.read('images.pdf', status=3)['items']
        self.assertEqual(item['content'], ['VERIFIABLE TITLE'])
        self.assertEqual(item['issues'], ['image_limit', 'images_unread'])

    def test_hidden_render_modes_and_scan_gap(self):
        """Verify invisible text is omitted and unsupported inline images report a scan gap."""
        content = (stream_text(b'secret-invisible', 730, mode=3)
                   + stream_text(b'secret-clipping-only', 710, mode=7)
                   + stream_text(b'painted text', 690)
                   + b'q 20 0 0 20 80 600 cm BI /W 1 /H 1 /BPC 8 /CS /RGB ID \x00\x00\x00 EI Q\n')
        self.write('hidden.pdf', content)
        result = self.read('hidden.pdf', status=3)
        self.assertEqual(result['items'], [{'file': 'hidden.pdf', 'page': 1, 'total_pages': 1,
                                            'content': ['painted text'],
                                           'issues': ['hidden_text_omitted', 'images_unread']}])

    def test_byte_pagination_preserves_multibyte_text_and_checks_scope(self):
        """Verify that byte pagination preserves multibyte text and checks scope."""
        lines = [f'{index:02d} café '.encode('cp1252') + b'A' * 52 for index in range(62)]
        self.write('甲.pdf', b''.join(stream_text(line, 757 - 11 * index) for index, line in enumerate(lines)))
        self.write('后.pdf', stream_text(b'BATCH END', 720))
        args = ('甲.pdf', '后.pdf')
        first = self.run_cli(*args, '--max-output-bytes', '4096')
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertLessEqual(len(first.stdout), 4096)
        explicit_standard = self.run_cli(*args, '--max-output-bytes', '4096', '--view', 'standard')
        self.assertEqual((explicit_standard.returncode, explicit_standard.stdout), (0, first.stdout))
        data = json.loads(first.stdout)
        self.assertEqual(data['items'][0]['total_pages'], 1)
        total_pages = {'甲.pdf': [item['total_pages'] for item in data['items'] if 'total_pages' in item]}
        start_token = data['next_cursor']
        self.assertIsInstance(start_token, str)
        compact = self.run_cli(*args, '--max-output-bytes', '4096', '--view', 'compact')
        self.assertEqual(compact.returncode, 0, compact.stderr)
        compact_token = json.loads(compact.stdout)['next_cursor']
        self.assertNotEqual(compact_token, start_token)
        for view, token in (('compact', start_token), ('standard', compact_token)):
            switched = self.run_cli(*args, '--max-output-bytes', '4096', '--view', view, '--cursor', token)
            self.assertEqual((switched.returncode, switched.stdout, switched.stderr),
                             (2, b'', b'cursor_scope_changed\n'))
        pieces = [data['items'][0]['content'][0]]
        token = start_token
        repeated = set()
        while token:
            self.assertNotIn(token, repeated)
            repeated.add(token)
            step = self.run_cli(*args, '--max-output-bytes', '4096', '--cursor', token)
            self.assertEqual(step.returncode, 0, step.stderr)
            self.assertLessEqual(len(step.stdout), 4096)
            data = json.loads(step.stdout)
            for item in data['items']:
                if 'total_pages' in item:
                    total_pages.setdefault(item['file'], []).append(item['total_pages'])
                if item['file'] == '甲.pdf':
                    self.assertTrue(item.get('text_continued'))
                    pieces.extend(item['content'])
            token = data['next_cursor']
        self.assertEqual(''.join(pieces), '\n'.join(l.decode('cp1252') for l in lines))
        self.assertEqual(data['items'][-1]['content'], ['BATCH END'])
        self.assertEqual(total_pages, {'甲.pdf': [1], '后.pdf': [1]})
        changed_scope = self.run_cli(*reversed(args), '--cursor', start_token)
        self.assertEqual((changed_scope.returncode, changed_scope.stderr), (2, b'cursor_scope_changed\n'))
        self.write('后.pdf', stream_text(b'CHANGED', 720))
        changed_bytes = self.run_cli(*args, '--cursor', start_token)
        self.assertEqual((changed_bytes.returncode, changed_bytes.stderr), (2, b'cursor_scope_changed\n'))

    def test_page_work_limit_resumes_the_next_physical_page(self):
        """Verify that page work limit resumes the next physical page."""
        self.write('long.pdf', *(stream_text(f'PAGE {i}'.encode(), 720) for i in range(1, 10)))
        data = self.read('long.pdf')
        self.assertEqual([item['page'] for item in data['items']], list(range(1, 9)))
        self.assertEqual([item['total_pages'] for item in data['items'] if 'total_pages' in item], [9])
        final = self.read('long.pdf', '--cursor', data['next_cursor'])
        self.assertEqual(final['items'], [{'file': 'long.pdf', 'page': 9, 'content': ['PAGE 9']}])
        self.assertIsNone(final['next_cursor'])

        digest = hashlib.sha256((self.work / 'long.pdf').read_bytes()).hexdigest()
        old_scope = json.dumps([2, [], [['long.pdf', digest]]], separators=(',', ':')).encode()
        old_fingerprint = hashlib.sha256(old_scope).hexdigest()
        old_token = base64.urlsafe_b64encode(f'["{old_fingerprint}",0,8,0,0]\n'.encode()).decode().rstrip('=')
        stale = self.run_cli('long.pdf', '--cursor', old_token)
        self.assertEqual((stale.returncode, stale.stdout, stale.stderr), (2, b'', b'cursor_scope_changed\n'))

    def test_budget_splits_a_table_on_rows_with_stable_positions(self):
        """Verify that budget splits a table on rows with stable positions."""
        row_count = 49
        rows = []
        grid = [b'0.65 w\n']
        for height in range(700, 700 - 12 * (row_count + 1), -12):
            grid.append(b'32 %d m 580 %d l S\n' % (height, height))
        for x in (32, 306, 580):
            grid.append(b'%d 700 m %d %d l S\n' % (x, x, 700 - 12 * row_count))
        for index in range(row_count):
            left = f'L{index:02d}' + 'A' * 42
            right = f'R{index:02d}' + 'B' * 40
            rows.append([left, right])
            grid.append(stream_text(left.encode(), 692 - 12 * index, x=39, size=8))
            grid.append(stream_text(right.encode(), 692 - 12 * index, x=314, size=8))
        self.write('ledger.pdf', b''.join(grid))
        base = ('--max-output-bytes', '4096', 'ledger.pdf')
        first = self.read(*base)
        explicit_standard = self.read(*base, '--view', 'standard')
        self.assertEqual(explicit_standard, first)
        self.assertTrue(first['next_cursor'])
        second = self.read(*base, '--cursor', first['next_cursor'])
        self.assertIsNone(second['next_cursor'])
        initial_table = first['items'][0]['content'][0]
        remaining_table = second['items'][0]['content'][0]
        self.assertEqual(initial_table['table'], 1)
        self.assertEqual(remaining_table['table'], 1)
        self.assertEqual(initial_table['row'], 1)
        self.assertEqual(remaining_table['row'], 1 + len(initial_table['rows']))
        self.assertEqual(initial_table['rows'] + remaining_table['rows'], rows)

    def test_compact_sparse_rows_round_trip_nulls_empty_cells_and_ragged_widths(self):
        """Verify compact sparse rows round-trip nulls, empty cells, and ragged widths."""
        first = [None] * 15
        first[0], first[5], first[14] = '起', '', '終'
        second = [None] * 11
        second[2], second[6] = '中', ''
        original = [first, second]
        fragment, next_position = add_fragment([], {'file': 'x.pdf', 'page': 1}, [original], Position(),
                                               16384, 'compact')
        table = fragment['content'][0]
        self.assertIn('sparse_rows', table)
        self.assertNotIn('rows', table)
        self.assertEqual(restore_sparse_rows(table['sparse_rows']), original)
        self.assertEqual(table['sparse_rows'], [['v----e--------v', '起', '終'], ['--v---e----', '中']])
        self.assertEqual(next_position.page, 1)

    def test_compact_dense_table_uses_standard_rows(self):
        """Verify that compact dense table uses standard rows."""
        rows = [[f'{index:02d}-dense-cell' for index in range(8)] for _ in range(3)]
        fragment, _ = add_fragment([], {'file': 'x.pdf', 'page': 1}, [rows], Position(), 16384, 'compact')
        table = fragment['content'][0]
        self.assertEqual(table['rows'], rows)
        self.assertNotIn('sparse_rows', table)

    def test_compact_footer_is_returned_only_on_first_page_fragment(self):
        """Verify that compact footer is returned only on first page fragment."""
        grid = [b'0.65 w\n']
        for y in range(700, 99, -12):
            grid.append(b'32 %d m 580 %d l S\n' % (y, y))
        for x in (32, 306, 580):
            grid.append(b'%d 700 m %d 100 l S\n' % (x, x))
        for index in range(50):
            for x, character in ((39, b'A'), (315, b'B')):
                grid.append(stream_text(character * 60, 692 - 12 * index, x=x, size=6))
        self.write('footer.pdf', b''.join(grid) + stream_text(b'007', 30, x=299))
        args = ('footer.pdf', '--max-output-bytes', '4096')
        first = self.read(*args, '--view', 'compact')
        self.assertEqual(first['items'][0]['footer_number'], '007')
        self.assertTrue(first['next_cursor'])
        second = self.read(*args, '--view', 'compact', '--cursor', first['next_cursor'])
        self.assertIsNone(second['next_cursor'])
        self.assertNotIn('footer_number', second['items'][0])
        self.assertNotIn('007', second['items'][0]['content'])
        standard = self.read(*args)
        last = self.read(*args, '--cursor', standard['next_cursor'])
        self.assertEqual(last['items'][0]['content'][-1], '007')

    def test_compact_table_budget_and_page_cursor_preserve_all_content(self):
        """Verify that compact table budget and page cursor preserve all content."""
        row_count = 49
        rows = []
        grid = [b'0.65 w\n']
        for height in range(700, 700 - 12 * (row_count + 1), -12):
            grid.append(b'32 %d m 580 %d l S\n' % (height, height))
        for x in (32, 306, 580):
            grid.append(b'%d 700 m %d %d l S\n' % (x, x, 700 - 12 * row_count))
        for index in range(row_count):
            left = f'L{index:02d}' + 'A' * 42
            right = f'R{index:02d}' + 'B' * 40
            rows.append([left, right])
            grid.append(stream_text(left.encode(), 692 - 12 * index, x=39, size=8))
            grid.append(stream_text(right.encode(), 692 - 12 * index, x=314, size=8))
        self.write('ledger.pdf', b''.join(grid), stream_text(b'PAGE TWO', 720))

        output_rows = []
        pages = []
        table_fragments = 0
        token = None
        seen_cursors = set()
        while True:
            args = ('--view', 'compact', '--max-output-bytes', '4096', 'ledger.pdf')
            if token:
                self.assertNotIn(token, seen_cursors)
                seen_cursors.add(token)
                args += ('--cursor', token)
            result = self.run_cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertLessEqual(len(result.stdout), 4096)
            data = json.loads(result.stdout)
            for item in data['items']:
                pages.append(item['page'])
                for block in item['content']:
                    if not isinstance(block, dict) or block.get('table') != 1:
                        continue
                    table_fragments += 1
                    self.assertEqual(block['row'], len(output_rows) + 1)
                    if 'sparse_rows' in block:
                        output_rows.extend(restore_sparse_rows(block['sparse_rows']))
                    else:
                        output_rows.extend(block['rows'])
            token = data['next_cursor']
            if token is None:
                break
        self.assertGreater(table_fragments, 1)
        self.assertEqual(output_rows, rows)
        self.assertIn(2, pages)
        self.assertIn('PAGE TWO', [item['content'][0] for item in data['items'] if item['page'] == 2])

    def test_links_fifo_and_special_files_are_rejected_without_touching_original(self):
        """Verify that links FIFO and special files are rejected without touching original."""
        self.write('original.pdf', stream_text(b'ORIGINAL', 720))
        original = self.work / 'original.pdf'
        before = hashlib.sha256(original.read_bytes()).hexdigest()
        os.symlink('original.pdf', self.work / 'symlink.pdf')
        os.link(original, self.work / 'hardlink.pdf')
        os.mkfifo(self.work / 'pipe.pdf')
        result = self.read('symlink.pdf', 'hardlink.pdf', 'pipe.pdf', status=1)
        self.assertEqual([entry['issue'] for entry in result['items']], ['unsafe_or_unreadable_file'] * 3)
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), before)


if __name__ == '__main__':
    unittest.main()
