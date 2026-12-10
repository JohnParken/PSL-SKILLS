"""Small fixtures exercise preflight limits without expensive allocations."""
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stdlib_xlsx import Workbook
from tl_content import extract_workbook_content
from tl_openpyxl_write import CHART_TAG


class AllocationBoundsTests(unittest.TestCase):
    def test_merges_are_charged_before_openpyxl(self):
        import openpyxl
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
