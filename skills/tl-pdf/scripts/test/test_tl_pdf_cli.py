"""Independent PDF inputs exercise the deployed read command and its envelope."""
import base64
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ENTRY = Path(__file__).resolve().parents[1] / 'tl_pdf.py'


def stream_text(text, y, x=38, mode=0, size=10):
    return b'BT /F1 %d Tf %d Tr %d %d Td (%s) Tj ET\n' % (size, mode, x, y, text)


def pdf_fixture(streams):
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
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tl-pdf-task-')
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, '-I', '-B', str(ENTRY), *args], cwd=self.work,
                              env={**os.environ, 'PATH': ''}, capture_output=True, timeout=36, check=False)

    def read(self, *args, status=0):
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, status, (result.stdout[:1000], result.stderr))
        self.assertEqual(result.stderr, b'')
        return json.loads(result.stdout)

    def write(self, filename, *streams):
        (self.work / filename).write_bytes(pdf_fixture(streams))

    def test_check_capabilities_and_invalid_request(self):
        check = self.run_cli('--check')
        self.assertEqual((check.returncode, check.stdout, check.stderr), (0, b'environment-ok\n', b''))
        capabilities = self.read('--capabilities')
        self.assertEqual(capabilities['limits']['default_output_bytes'], 16384)
        self.assertEqual(capabilities['projection_revision'], 2)
        for args in (('--pages', '1-0', 'a.pdf'), ('../a.pdf',), ('a.pdf', 'a.pdf'),
                     ('--max-output-bytes', '4000', 'a.pdf')):
            with self.subTest(args=args):
                failed = self.run_cli(*args)
                self.assertEqual((failed.returncode, failed.stdout), (2, b''))
                self.assertTrue(failed.stderr)

    def test_batch_summary_ranges_source_order_and_no_metadata(self):
        self.write('甲 报告.pdf', stream_text(b'FIRST', 720), stream_text(b'SECOND', 720))
        self.write('B.Pdf', stream_text(b'THIRD', 720), stream_text(b'FOURTH', 720))
        inventory = self.read('--summary', '甲 报告.pdf', 'B.Pdf')
        self.assertEqual(inventory['items'], [{'file': '甲 报告.pdf', 'pages': 2}, {'file': 'B.Pdf', 'pages': 2}])
        result = self.read('甲 报告.pdf', 'B.Pdf', '--pages', '2,2')
        self.assertEqual(result['items'], [{'file': '甲 报告.pdf', 'page': 2, 'content': ['SECOND']},
                                           {'file': 'B.Pdf', 'page': 2, 'content': ['FOURTH']}])
        self.assertIsNone(result['next_cursor'])

    def test_malformed_file_and_out_of_range_do_not_drop_other_files(self):
        (self.work / 'bad.pdf').write_bytes(b'%PDF-1.4\nnot a document\n')
        self.write('short.pdf', stream_text(b'NOT SELECTED', 720))
        self.write('good.pdf', b'', stream_text(b'KEPT', 720))
        result = self.read('--pages', '2', 'bad.pdf', 'short.pdf', 'good.pdf', status=3)
        self.assertEqual(result, {'status': 'partial', 'items': [
            {'file': 'bad.pdf', 'issue': 'unreadable_pdf'},
            {'file': 'short.pdf', 'issue': 'page_range_outside_document'},
            {'file': 'good.pdf', 'page': 2, 'content': ['KEPT']},
        ], 'next_cursor': None})

    def test_hidden_render_modes_and_scan_gap(self):
        content = (stream_text(b'secret-invisible', 730, mode=3)
                   + stream_text(b'secret-clipping-only', 710, mode=7)
                   + stream_text(b'painted text', 690)
                   + b'q 20 0 0 20 80 600 cm BI /W 1 /H 1 /BPC 8 /CS /RGB ID \x00\x00\x00 EI Q\n')
        self.write('hidden.pdf', content)
        result = self.read('hidden.pdf', status=3)
        self.assertEqual(result['items'], [{'file': 'hidden.pdf', 'page': 1, 'content': ['painted text'],
                                           'issues': ['hidden_text_omitted', 'images_unread']}])

    def test_byte_pagination_preserves_multibyte_text_and_checks_scope(self):
        lines = [f'{index:02d} café '.encode('cp1252') + b'A' * 52 for index in range(62)]
        self.write('甲.pdf', b''.join(stream_text(line, 757 - 11 * index) for index, line in enumerate(lines)))
        self.write('后.pdf', stream_text(b'BATCH END', 720))
        args = ('甲.pdf', '后.pdf')
        first = self.run_cli(*args, '--max-output-bytes', '4096')
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertLessEqual(len(first.stdout), 4096)
        data = json.loads(first.stdout)
        start_token = data['next_cursor']
        self.assertIsInstance(start_token, str)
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
                if item['file'] == '甲.pdf':
                    self.assertTrue(item.get('text_continued'))
                    pieces.extend(item['content'])
            token = data['next_cursor']
        self.assertEqual(''.join(pieces), '\n'.join(l.decode('cp1252') for l in lines))
        self.assertEqual(data['items'][-1]['content'], ['BATCH END'])
        changed_scope = self.run_cli(*reversed(args), '--cursor', start_token)
        self.assertEqual((changed_scope.returncode, changed_scope.stderr), (2, b'cursor_scope_changed\n'))
        self.write('后.pdf', stream_text(b'CHANGED', 720))
        changed_bytes = self.run_cli(*args, '--cursor', start_token)
        self.assertEqual((changed_bytes.returncode, changed_bytes.stderr), (2, b'cursor_scope_changed\n'))

    def test_page_work_limit_resumes_the_next_physical_page(self):
        self.write('long.pdf', *(stream_text(f'PAGE {i}'.encode(), 720) for i in range(1, 10)))
        data = self.read('long.pdf')
        self.assertEqual([item['page'] for item in data['items']], list(range(1, 9)))
        final = self.read('long.pdf', '--cursor', data['next_cursor'])
        self.assertEqual(final['items'], [{'file': 'long.pdf', 'page': 9, 'content': ['PAGE 9']}])
        self.assertIsNone(final['next_cursor'])

        digest = hashlib.sha256((self.work / 'long.pdf').read_bytes()).hexdigest()
        old_scope = json.dumps([1, [], [['long.pdf', digest]]], separators=(',', ':')).encode()
        old_fingerprint = hashlib.sha256(old_scope).hexdigest()
        old_token = base64.urlsafe_b64encode(f'["{old_fingerprint}",0,8,0,0]\n'.encode()).decode().rstrip('=')
        stale = self.run_cli('long.pdf', '--cursor', old_token)
        self.assertEqual((stale.returncode, stale.stdout, stale.stderr), (2, b'', b'cursor_scope_changed\n'))

    def test_budget_splits_a_table_on_rows_with_stable_positions(self):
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

    def test_links_fifo_and_special_files_are_rejected_without_touching_original(self):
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
