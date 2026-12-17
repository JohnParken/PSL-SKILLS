"""Small fixtures exercise preflight limits without expensive allocations."""
import io
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stdlib_xlsx import Workbook
from tl_content import extract_workbook_content
from tl_openpyxl_write import CHART_TAG, attach_charts_to_created_book
from tl_streaming_read import batch_summarize_files, streaming_read_sheet_page


class AllocationBoundsTests(unittest.TestCase):
    @staticmethod
    def workbook_bytes():
        """Build a valid, small workbook entirely in memory."""
        with io.BytesIO() as output:
            book = openpyxl.Workbook()
            try:
                book.active.append(['机构', '金额'])
                book.active.append(['甲', 123])
                book.save(output)
                return output.getvalue()
            finally:
                book.close()

    def test_batch_closes_failed_load_and_continues_to_valid_workbook(self):
        """Loading one corrupt file must leave the next file readable."""
        data = self.workbook_bytes()
        original = openpyxl.load_workbook
        streams = []

        def load(stream, **options):
            streams.append(stream)
            if len(streams) == 1:
                raise KeyError('private part')
            return original(stream, **options)

        with patch('tl_streaming_read.snapshot', return_value=data), patch('openpyxl.load_workbook', side_effect=load):
            result = batch_summarize_files(['bad.xlsx', 'good.xlsx'])
        self.assertEqual(result['status'], 'partial')
        self.assertEqual([item['status'] for item in result['files']], ['failed', 'ok'])
        self.assertNotIn('private part', result['files'][0]['message'])
        self.assertEqual(len(streams), 2)
        self.assertTrue(all(stream.closed for stream in streams))

    def test_missing_package_part_does_not_abort_batch(self):
        """A real incomplete ZIP must not prevent inspection of a later workbook."""
        with io.BytesIO() as stream:
            with zipfile.ZipFile(stream, 'w') as package:
                package.writestr('xl/workbook.xml', '<workbook/>')
            snapshots = [stream.getvalue(), self.workbook_bytes()]
        with patch('tl_streaming_read.snapshot', side_effect=snapshots):
            result = batch_summarize_files(['broken.xlsx', 'valid.xlsx'])
        self.assertEqual(result['status'], 'partial')
        self.assertEqual((result['failed'], result['succeeded']), (1, 1))
        self.assertEqual(result['files'][1]['sheets'][0]['name'], 'Sheet')

    def test_row_close_failure_still_closes_workbook_and_snapshot(self):
        """Outer resources must close even if the iterator fails to close."""
        data = self.workbook_bytes()
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True)
        rows = Mock()
        rows.__iter__ = Mock(return_value=iter([]))
        rows.close.side_effect = OSError('row close failed')
        with patch('openpyxl.load_workbook', return_value=book) as load, patch('tl_streaming_read._worksheet_rows', return_value=rows):
            with patch.object(book, 'close', wraps=book.close) as close:
                with self.assertRaisesRegex(OSError, 'row close failed'):
                    streaming_read_sheet_page(data, 'source.xlsx', continuation_args=[])
                close.assert_called_once()
        self.assertTrue(load.call_args.args[0].closed)

    def test_chart_save_failure_releases_both_streams_without_mutating_source(self):
        """A failed chart save must release both buffers before returning."""
        data = self.workbook_bytes()
        source = Workbook.from_bytes(data, 'source.xlsx')
        before = source.parts.copy()
        workbook = Mock()
        workbook.save.side_effect = OSError('save failed')
        with patch('openpyxl.load_workbook', return_value=workbook) as load, patch('tl_openpyxl_write._add_native_charts'):
            with self.assertRaisesRegex(OSError, 'save failed'):
                attach_charts_to_created_book(source, {'sheets': [{'charts': [{}]}]})
        workbook.close.assert_called_once()
        self.assertTrue(load.call_args.args[0].closed)
        self.assertTrue(workbook.save.call_args.args[0].closed)
        self.assertEqual(before, source.parts)

    def test_merges_are_charged_before_openpyxl(self):
        original = openpyxl.Workbook()
        original.active.merge_cells('A1:B2')
        original.create_sheet('Second').merge_cells('A1:B2')
        buf = io.BytesIO()
        original.save(buf)
        original.close()
        with patch('tl_content.MAX_CELLS', 8):
            result = extract_workbook_content(buf.getvalue(), 'merged.xlsx')
        self.assertEqual([s['merges'] for s in result['sheets']], [['A1:B2'], ['A1:B2']])
        for limit in (3, 7):
            with self.subTest(limit=limit), patch('tl_content.MAX_CELLS', limit), patch('openpyxl.load_workbook') as load:
                with self.assertRaisesRegex(ValueError, 'Merged cell area'):
                    extract_workbook_content(buf.getvalue(), 'merged.xlsx')
                load.assert_not_called()

    def test_chart_budget_counts_every_series_and_sheet_before_creation(self):
        chart = {'type': 'column', 'data': 'B1:C3', 'categories': 'A1:A3', 'titles_from_data': False}
        spec = {'sheets': [{'name': name, 'cells': {'A1': {'value': 'one'}}, 'charts': [chart]}
                           for name in ('First', 'Second')]}
        with patch('tl_ooxml_charts.MAX_POINTS', 23), patch('openpyxl.load_workbook') as load:
            with self.assertRaisesRegex(ValueError, 'Chart cache references'):
                Workbook.create(spec)
            load.assert_not_called()
        with patch('tl_ooxml_charts.MAX_POINTS', 24):
            Workbook.create(spec)

    def test_sparse_cache_keeps_logical_count_and_relative_indices(self):
        spec = {'sheets': [{'name': 'Data', 'cells': {'B2': {'value': 10}, 'B5': {'value': 20}},
                            'charts': [{'type': 'line', 'data': 'B2:B6', 'titles_from_data': False}]}]}
        book = Workbook.create(spec)
        book.calculate()
        chart = ET.fromstring(book.parts['xl/charts/chart1.xml'])
        cache = chart.find('.//' + CHART_TAG + 'numCache')
        self.assertEqual(cache.find(CHART_TAG + 'ptCount').get('val'), '5')
        self.assertEqual([(p.get('idx'), p.find(CHART_TAG + 'v').text) for p in cache.findall(CHART_TAG + 'pt')],
                         [('0', '10'), ('3', '20')])
