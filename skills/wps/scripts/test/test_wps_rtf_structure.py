"""Literal RTF expectations for supported outline/tab/table semantics."""
import sys
from pathlib import Path

# Test-only bootstrap: support discovery and direct execution with -I.
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

import unittest
import re
from itertools import pairwise
from wps_rtf_builder import build_document_from_spec
from read_wps import read_bytes


def render(blocks):
    return build_document_from_spec({'page_numbering': False, 'blocks': blocks}).render()


def table_grid(document):
    count = document.page_width_twips - document.margin_left_twips - document.margin_right_twips
    rows = [[int(boundary) for boundary in re.findall(r"\\cellx(\d+)", part)]
            for part in document.render().split(r"\trowd")[1:]]
    return count, rows


class StructureTests(unittest.TestCase):
    def test_heading_outline_levels(self):
        text = render([{'type': 'heading', 'level': n, 'text': str(n)} for n in (1, 2, 9)])
        for control in (r'\outlinelevel0', r'\outlinelevel1', r'\outlinelevel8'):
            self.assertIn(control, text)
        self.assertEqual([p['text'] for p in read_bytes(text.encode('ascii'), reading_mode='standard')['paragraphs']], ['1', '2', '9'])

    def test_hanging_indents_tabs_and_alignment(self):
        text = render([{'type': 'paragraph', 'text': '甲\t乙', 'align': 'right', 'left_indent_pt': 36,
                        'right_indent_pt': 12, 'first_line_indent_pt': -18, 'tabs_pt': [72, 144]}])
        for control in (r'\qr', r'\li720', r'\ri240', r'\fi-360', r'\tx1440\tx2880'):
            self.assertIn(control, text)
        self.assertEqual(read_bytes(text.encode('ascii'), reading_mode='standard')['paragraphs'][0]['text'], '甲\t乙')
        multiple = render([{'type': 'paragraph', 'text': '倍数', 'line_spacing_mult': 1.5}])
        self.assertIn(r'\sl360\slmult1', multiple)
        self.assertNotIn(r'\sl-560', multiple)

    def test_repeat_header_and_column_alignment(self):
        table = {'type': 'table', 'rows': [['头1', '头2'], ['值', '12']], 'col_widths': [72, 144], 'col_alignments': ['left', 'right']}
        text = render([table])
        self.assertEqual(text.count(r'\trhdr'), 1)
        self.assertIn(r'\cellx1440', text)
        self.assertIn(r'\cellx4320', text)
        table['repeat_header'] = False
        self.assertNotIn(r'\trhdr', render([table]))
        self.assertIn(r'\qr', text)
        self.assertIn(r'\trkeepfollow', text)
        self.assertIn(r'\trkeep', text)

    def test_inferred_grid_reserves_dates_and_money_and_favors_text(self):
        rows = [
            ["编号", "系统名称", "计划总投入（万元）", "核验状态", "到期日期", "备注"],
            ["S01", "企业客户一体化服务系统", "128,450.00", "已核验",
             "12月10日", "基础信息已经完成核验，附件由相关部门补充说明"],
            ["S02", "交易明细汇总和资料归集平台", "429,950,000.50", "核验中",
             "12月11日", "跨部门反馈情况须在报告内说明"],
        ]
        doc = build_document_from_spec({"blocks": [{"type": "table", "rows": rows}]})
        available, grid = table_grid(doc)
        self.assertTrue(all(edges == grid[0] for edges in grid))
        self.assertEqual(grid[0][-1], available)
        number, name, amount, status, date, remark = [b - a for a, b in pairwise([0, *grid[0]])]
        self.assertLessEqual(number / available, 0.11)
        self.assertGreater(name, number)
        self.assertGreater(remark, name)
        self.assertGreater(amount, 110 * 20)
        self.assertGreater(date, 80 * 20)
        self.assertGreater(status, 46 * 20)
        actual = read_bytes(doc.render().encode("ascii"), reading_mode="standard")["tables"][0]["rows"]
        self.assertEqual([[cell["text"] for cell in row] for row in actual], rows)

    def test_inferred_grid_ignores_merged_header_for_physical_column_sizing(self):
        rows = [["合并标题内容不应扩宽编号所在的物理列" * 5, "", ""],
                ["S01", "系统名称很长应给更宽", "12月10日"]]
        block = {"type": "table", "rows": rows, "merges": [[0, 0, 0, 2]]}
        doc = build_document_from_spec({"blocks": [block]})
        available, grid = table_grid(doc)
        self.assertEqual(grid[0], grid[1])
        self.assertEqual(grid[0][-1], available)
        self.assertLess(grid[0][0], grid[0][1] - grid[0][0])
        self.assertIn(r"\clmgf", doc.render())
        self.assertIn(r"\clmrg", doc.render())

    def test_tiny_grid_fallback_preserves_all_positive_exact_twips(self):
        doc = build_document_from_spec({"page": {"width_pt": 120.05, "margin_left_pt": 20, "margin_right_pt": 20},
            "blocks": [{"type": "table", "rows": [["备注内容很长需要换行", "1,000,000.00", "12月10日", "", "S01", "状态"]]}]})
        available, grid = table_grid(doc)
        widths = [b - a for a, b in pairwise([0, *grid[0]])]
        self.assertTrue(all(w > 0 for w in widths))
        self.assertLessEqual(max(widths) - min(widths), 1)
        self.assertEqual(sum(widths), available)

    def test_widow_control_uses_paragraph_scope(self):
        text = render([{'type': 'paragraph', 'text': '甲', 'widow_control': True},
                       {'type': 'paragraph', 'text': '乙', 'widow_control': False}])
        self.assertIn(r'\widctlpar', text)
        self.assertIn(r'\nowidctlpar', text)
        self.assertNotIn(r'\widowctrl', text)

    def test_literal_list_start_not_native_numbering(self):
        text = render([{'type': 'list', 'ordered': True, 'start': 3, 'items': ['甲', '乙']}])
        self.assertIn('3. ', text)
        self.assertIn('4. ', text)
        self.assertNotIn(r'\listtable', text)

    def test_unknown_style_option_warns_without_breaking_old_specs(self):
        doc = build_document_from_spec({'styles': {'Custom': {}}, 'blocks': [{'type': 'paragraph', 'text': '保留正文', 'style': 'Custom'}]})
        self.assertEqual(doc.spec_warning_count, 2)
        self.assertEqual([item['path'] for item in doc.spec_warnings], ['styles', 'blocks[0].style'])
        self.assertIn('保留正文', read_bytes(doc.render().encode('ascii'), reading_mode='standard')['text'])

    def test_invalid_or_unsupported_new_parameters(self):
        for block in [dict(type='heading', level=0), dict(type='heading', level=True),
                      dict(type='paragraph', tabs_pt=[72, 36]), dict(type='paragraph', tabs_pt=[float('nan')]),
                      dict(type='list', start=0), dict(type='list', list_level=2),
                      dict(type='table', rows=[['x']], col_alignments=['decimal']),
                      dict(type='table', rows=[['x']], repeat_header='yes')]:
            with self.subTest(block=block), self.assertRaises(ValueError):
                render([block])


if __name__ == '__main__':
    unittest.main()
