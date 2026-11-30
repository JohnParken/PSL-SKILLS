"""Regression tests for default new-workbook readability."""
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stdlib_xlsx import NS, Workbook, xml
from xlsx_appearance import HEADER_COLOR


class DefaultLayoutTests(unittest.TestCase):
    @staticmethod
    def _cell_xf(book, ref, sheet='Data'):
        styles = xml(book.parts['xl/styles.xml'])
        return styles, styles.find(NS + 'cellXfs')[int(book.cells[sheet][ref]['style'])]

    def _format_code(self, book, ref, sheet='Data'):
        styles, xf = self._cell_xf(book, ref, sheet)
        fmt_id = xf.get('numFmtId', '0')
        num_fmts = styles.find(NS + 'numFmts')
        if num_fmts is not None:
            for node in num_fmts.findall(NS + 'numFmt'):
                if node.get('numFmtId') == fmt_id:
                    return node.get('formatCode')
        return 'General' if fmt_id == '0' else None

    def test_sparse_text_lengths_styles_and_formula(self):
        spec = {'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': '名称'}, 'B1': {'value': 'Description'},
            'A2': {'value': '中文长文本' * 30}, 'B2': {'value': 'English words ' * 20},
            'A3': {'value': 'first\n第二行'}, 'B3': {'value': None},
            'A4': {'value': '用户指定', 'style': 0}, 'B4': {'formula': '1+2'},
        }}]}
        book = Workbook.create(spec)
        styles = xml(book.parts['xl/styles.xml'])
        sheet = xml(book.parts[book.sheets['Data']])
        header = styles.find(NS + 'cellXfs')[int(book.cells['Data']['A1']['style'])]
        fill = styles.find(NS + 'fills')[int(header.get('fillId'))]
        self.assertEqual(fill.find(NS + 'patternFill/' + NS + 'fgColor').get('rgb'), HEADER_COLOR)
        self.assertEqual(book.cells['Data']['A4']['style'], '0')
        self.assertEqual(book.cells['Data']['B4']['formula'], '1+2')
        self.assertEqual(book.cells['Data']['A2']['value'], '中文长文本' * 30)
        self.assertEqual(sheet.find(NS + 'cols/' + NS + 'col').get('width'), '40')
        self.assertGreater(float(sheet.find(NS + "sheetData/" + NS + "row[@r='2']").get('ht')), 15)
        self.assertGreater(float(sheet.find(NS + "sheetData/" + NS + "row[@r='3']").get('ht')), 15)
        self.assertEqual(book.cells['Data']['B3']['style'], '0')
        body = styles.find(NS + 'cellXfs')[int(book.cells['Data']['A2']['style'])]
        self.assertEqual(body.find(NS + 'alignment').get('wrapText'), '1')
        self.assertNotEqual(body.get('borderId'), '0')

    def _total_spec(self, blank=None):
        cells = {f'{col}1': {'value': val} for col, val in zip(
            'ABCDEF', ('编号', '项目', '日期', '状态', '金额', '备注'),
        )}
        cells.update({
            'H1': {'value': '旁边说明'}, 'H2': {'value': '不属于正文表'},
            'A2': {'value': '01'}, 'E2': {'value': 429950000.50},
            'A5': {'value': ' 合计： '}, 'E5': {'formula': 'SUM(E2:E4)', 'number_format': '#,##0.00'},
            'A6': {'value': '小计说明'}, 'E6': {'value': 25},
        })
        if blank is not None:
            cells['F5'] = blank
        return {'sheets': [{'name': 'Data', 'cells': cells}]}

    def test_total_row_border_reaches_header_without_consuming_outside_note(self):
        for blank in (None, {'value': None}, {'value': None, 'number_format': '0.00%'}):
            with self.subTest(blank=blank):
                book = Workbook.create(self._total_spec(blank))
                styles = xml(book.parts['xl/styles.xml'])
                cells = book.cells['Data']
                for ref in ('B5', 'E5', 'F5'):
                    style = styles.find(NS + 'cellXfs')[int(cells[ref]['style'])]
                    border = styles.find(NS + 'borders')[int(style.get('borderId'))]
                    self.assertEqual(border.find(NS + 'bottom').get('style'), 'thin')
                self.assertIsNone(cells['F5']['value'])
                self.assertIsNone(cells['F5']['formula'])
                self.assertEqual(cells['E5']['formula'], 'SUM(E2:E4)')
                self.assertEqual(cells['E5']['cache_status'], 'missing')
                formats = {node.get('numFmtId'): node.get('formatCode') for node in styles.find(NS + 'numFmts')}
                e5 = styles.find(NS + 'cellXfs')[int(cells['E5']['style'])]
                self.assertEqual(formats[e5.get('numFmtId')], '#,##0.00')
                if blank and 'number_format' in blank:
                    f5 = styles.find(NS + 'cellXfs')[int(cells['F5']['style'])]
                    self.assertEqual(formats[f5.get('numFmtId')], '0.00%')
                self.assertTrue({'F6', 'G5', 'H5'}.isdisjoint(cells))

    def test_total_tail_respects_explicit_style_and_remaining_budget(self):
        book = Workbook.create(self._total_spec({'value': None, 'style': 0}))
        self.assertEqual(book.cells['Data']['F5']['style'], '0')
        with patch('xlsx_default_layout.MAX_CELLS', len(book.cells['Data']) - 1):
            constrained = Workbook.create(self._total_spec())
        self.assertNotIn('F5', constrained.cells['Data'])
        self.assertIn('B5', constrained.cells['Data'])

    def test_eight_column_total_plain_or_after_a_single_title(self):
        for title_rows in (0, 1):
            with self.subTest(title_rows=title_rows):
                hrow, trow = 1 + title_rows, 6 + title_rows
                cells = {f'{c}{hrow}': {'value': f'表头{c}'} for c in 'ABCDEFGH'}
                if title_rows:
                    cells['A1'] = {'value': '经营分析表'}
                cells[f'A{trow}'] = {'value': '合 计'}
                cells[f'G{trow}'] = {'formula': f'SUM(G{hrow+1}:G{trow-1})'}
                cells['J4'] = {'value': '与表无关'}
                book = Workbook.create({'sheets': [{'name': 'Data', 'cells': cells}]})
                all_cells = book.cells['Data']
                tail = all_cells[f'H{trow}']
                self.assertIsNone(tail['value'])
                styles = xml(book.parts['xl/styles.xml'])
                xf = styles.find(NS + 'cellXfs')[int(tail['style'])]
                self.assertEqual(styles.find(NS + 'borders')[int(xf.get('borderId'))].find(NS + 'bottom').get('style'), 'thin')
                self.assertNotIn(f'I{trow}', all_cells)

    def test_explicit_appearance_and_merges_remain_separate(self):
        spec = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'Title'}, 'A2': {'value': 'value'}}}]}
        appearance = {'preset': 'readable', 'sheets': {'Data': {'range': 'A1:B2', 'merges': ['A1:B1'], 'column_widths': {'A': 18}}}}
        book = Workbook.create(spec, appearance=appearance)
        root = xml(book.parts[book.sheets['Data']])
        self.assertEqual(root.find(NS + 'mergeCells/' + NS + 'mergeCell').get('ref'), 'A1:B1')
        self.assertEqual(root.find(NS + 'cols/' + NS + 'col').get('width'), '18')
        self.assertEqual(book.cells['Data']['A1']['value'], 'Title')

    def test_single_text_and_empty_sheet_are_not_inferred_as_header(self):
        book = Workbook.create({'sheets': [
            {'name': 'Data', 'cells': {'A1': {'value': 'note'}}},
            {'name': 'Amount', 'cells': {'A1': {'value': '金额'}, 'A2': {'value': 12.5}}},
            {'name': 'Empty', 'cells': {}},
        ]})
        styles = xml(book.parts['xl/styles.xml'])
        style = styles.find(NS + 'cellXfs')[int(book.cells['Data']['A1']['style'])]
        fill = styles.find(NS + 'fills')[int(style.get('fillId'))]
        self.assertNotEqual(fill.find(NS + 'patternFill/' + NS + 'fgColor').get('rgb'), HEADER_COLOR)
        self.assertEqual(self._format_code(book, 'A2', 'Amount'), 'General')
        self.assertFalse(book.cells['Empty'])

    def test_formula_values_and_number_formats_widen_columns(self):
        spec = {
            'sheets': [{
                'name': 'Fin',
                'cells': {
                    'A1': {'value': '收入'}, 'B1': {'value': '成本'}, 'C1': {'value': '毛利'}, 'D1': {'value': '日期'},
                    'A2': {'value': 1250000.5, 'number_format': '¥#,##0.00'},
                    'B2': {'value': 780000.25, 'number_format': '¥#,##0.00'},
                    'C2': {'formula': 'A2-B2', 'number_format': '¥#,##0.00'},
                    'D2': {'value': 46113, 'number_format': 'yyyy-mm-dd'},
                },
            }]
        }
        book = Workbook.create(spec)
        root = xml(book.parts[book.sheets['Fin']])
        widths = {int(c.get('min')): int(c.get('width')) for c in root.findall(NS + 'cols/' + NS + 'col')}
        self.assertGreaterEqual(widths[1], 14)
        self.assertGreaterEqual(widths[3], 13)
        self.assertGreaterEqual(widths[4], 13)

    def test_interior_empty_cell_gets_bottom_border_and_percentage_gets_right_indent(self):
        spec = {
            'sheets': [{
                'name': 'Summary',
                'cells': {
                    'A1': {'value': '项目'}, 'B1': {'value': '占比'}, 'C1': {'value': '状态'},
                    'A2': {'value': '总计'}, 'C2': {'value': '正常'},
                    'A3': {'value': '分项'}, 'B3': {'value': 0.8, 'number_format': '0.00%'}, 'C3': {'value': '正常'},
                },
            }]
        }
        book = Workbook.create(spec)
        styles = xml(book.parts['xl/styles.xml'])
        sheet = xml(book.parts[book.sheets['Summary']])
        row2_cells = {c.get('r'): c for c in sheet.findall(NS + "sheetData/" + NS + "row[@r='2']/" + NS + "c")}
        self.assertIn('B2', row2_cells)
        gap_style = styles.find(NS + 'cellXfs')[int(row2_cells['B2'].get('s'))]
        self.assertNotEqual(gap_style.get('borderId'), '0')

        pct_xf = styles.find(NS + 'cellXfs')[int(book.cells['Summary']['B3']['style'])]
        pct_align = pct_xf.find(NS + 'alignment')
        self.assertEqual(pct_align.get('horizontal'), 'right')
        self.assertEqual(pct_align.get('indent'), '1')

    def test_default_amount_formats_and_adjacent_text_spacing(self):
        long_note = 'x' * 37
        spec = {'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': '项目'}, 'B1': {'value': '金额（亿元）'}, 'C1': {'value': '备注'},
            'D1': {'value': '年份'}, 'E1': {'value': '金额'}, 'F1': {'value': '公式说明'},
            'G1': {'value': '人数'}, 'H1': {'value': '占比'}, 'I1': {'value': '日期'},
            'J1': {'value': '金额万元'}, 'K1': {'value': '金额(美元)'}, 'L1': {'value': '基数'},
            'M1': {'value': '比例说明'}, 'N1': {'value': '金额( 万元 )'},
            'A2': {'value': '收入'}, 'B2': {'value': 123456789.5}, 'C2': {'value': long_note},
            'D2': {'value': 2026}, 'E2': {'formula': 'SUM(B2:B2)'}, 'F2': {'value': '计算结果说明'},
            'G2': {'value': 5}, 'H2': {'value': 0.25, 'number_format': '0.0%'},
            'I2': {'value': 46113, 'number_format': 'yyyy-mm-dd'}, 'J2': {'value': 90},
            'K2': {'value': 88}, 'N2': {'value': 12.5},
            'A3': {'value': '输入'}, 'B3': {'value': 987.5, 'style': 0},
            'E3': {'value': '1234.56'},
            'A4': {'value': '自定格式'}, 'B4': {'value': 6.25, 'number_format': '0'},
            'E4': {'formula': '1+2', 'number_format': 'General'},
            'A5': {'value': '布尔'}, 'B5': {'value': True},
            'L6': {'value': 10}, 'M6': {'value': 'p' * 10, 'number_format': '0.00%'},
        }}]}

        book = Workbook.create(spec)
        cells = book.cells['Data']
        self.assertEqual(self._format_code(book, 'B2'), '#,##0.00')
        self.assertEqual(self._format_code(book, 'E2'), '#,##0.00')
        self.assertEqual(self._format_code(book, 'N2'), '#,##0.00')
        self.assertEqual(self._format_code(book, 'B3'), 'General')
        self.assertEqual(cells['B3']['style'], '0')
        self.assertEqual(self._format_code(book, 'B4'), '0')
        self.assertEqual(self._format_code(book, 'E4'), 'General')
        self.assertEqual(self._format_code(book, 'E3'), 'General')
        self.assertEqual(self._format_code(book, 'B5'), 'General')
        self.assertEqual(self._format_code(book, 'J2'), 'General')
        self.assertEqual(self._format_code(book, 'K2'), 'General')
        self.assertEqual(self._format_code(book, 'D2'), 'General')
        self.assertEqual(self._format_code(book, 'G2'), 'General')
        self.assertEqual(self._format_code(book, 'H2'), '0.0%')
        self.assertEqual(self._format_code(book, 'I2'), 'yyyy-mm-dd')
        self.assertEqual(cells['B2']['value'], 123456789.5)
        self.assertIsNone(cells['E2']['value'])
        self.assertEqual(cells['E2']['formula'], 'SUM(B2:B2)')
        self.assertEqual(cells['E2']['cache_status'], 'missing')
        self.assertEqual(cells['E4']['formula'], '1+2')
        self.assertEqual(cells['E4']['cache_status'], 'missing')

        _, amount_xf = self._cell_xf(book, 'B2')
        amount_alignment = amount_xf.find(NS + 'alignment')
        self.assertIsNone(amount_alignment.get('horizontal'))
        self.assertIsNone(amount_alignment.get('indent'))
        _, formula_xf = self._cell_xf(book, 'E2')
        formula_alignment = formula_xf.find(NS + 'alignment')
        self.assertIsNone(formula_alignment.get('horizontal'))
        self.assertIsNone(formula_alignment.get('indent'))

        _, amount_text_xf = self._cell_xf(book, 'C2')
        amount_text_alignment = amount_text_xf.find(NS + 'alignment')
        self.assertEqual(amount_text_alignment.get('horizontal'), 'left')
        self.assertEqual(amount_text_alignment.get('indent'), '1')
        _, formula_text_xf = self._cell_xf(book, 'F2')
        formula_text_alignment = formula_text_xf.find(NS + 'alignment')
        self.assertEqual(formula_text_alignment.get('horizontal'), 'left')
        self.assertEqual(formula_text_alignment.get('indent'), '1')

        _, unrelated_text_xf = self._cell_xf(book, 'A2')
        unrelated_alignment = unrelated_text_xf.find(NS + 'alignment')
        self.assertIsNone(unrelated_alignment.get('horizontal'))
        self.assertIsNone(unrelated_alignment.get('indent'))
        _, non_adjacent_number_xf = self._cell_xf(book, 'D2')
        number_alignment = non_adjacent_number_xf.find(NS + 'alignment')
        self.assertIsNone(number_alignment.get('horizontal'))
        self.assertIsNone(number_alignment.get('indent'))
        styles = xml(book.parts['xl/styles.xml'])
        for ref in ('B2', 'C2', 'E2', 'F2'):
            xf = styles.find(NS + 'cellXfs')[int(cells[ref]['style'])]
            self.assertNotEqual(xf.get('borderId'), '0')

        sheet = xml(book.parts[book.sheets['Data']])
        widths = {int(node.get('min')): float(node.get('width')) for node in sheet.findall(NS + 'cols/' + NS + 'col')}
        self.assertEqual(widths[2], 17)
        self.assertEqual(widths[3], 40)
        self.assertEqual(widths[5], 15)
        self.assertEqual(widths[13], 14)
        row2 = sheet.find(NS + "sheetData/" + NS + "row[@r='2']")
        self.assertGreater(float(row2.get('ht')), 15)

        _, percent_text_xf = self._cell_xf(book, 'M6')
        percent_text_alignment = percent_text_xf.find(NS + 'alignment')
        self.assertEqual(percent_text_alignment.get('horizontal'), 'right')
        self.assertEqual(percent_text_alignment.get('indent'), '1')

    def test_explicit_appearance_takes_precedence_over_default_amount_inference(self):
        spec = {'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': '项目'}, 'B1': {'value': '金额'}, 'C1': {'value': '说明'},
            'A2': {'value': '收入'}, 'B2': {'value': 12.5}, 'C2': {'value': '数字说明'},
        }}]}
        appearance = {'preset': 'readable', 'sheets': {'Data': {
            'range': 'A1:C2', 'header_rows': '1', 'number_formats': {'B': '0'},
            'column_widths': {'B': 18},
        }}}

        book = Workbook.create(spec, appearance=appearance)
        self.assertEqual(self._format_code(book, 'B2'), '0')
        _, text_xf = self._cell_xf(book, 'C2')
        text_alignment = text_xf.find(NS + 'alignment')
        self.assertIsNone(text_alignment.get('indent'))
        sheet = xml(book.parts[book.sheets['Data']])
        widths = {int(node.get('min')): float(node.get('width')) for node in sheet.findall(NS + 'cols/' + NS + 'col')}
        self.assertEqual(widths[2], 18)


if __name__ == '__main__':
    unittest.main()
