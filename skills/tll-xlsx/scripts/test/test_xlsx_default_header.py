#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Unit tests for sparse grouped-header geometry inference."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xlsx_default_header import grouped_header


class GroupedHeaderTests(unittest.TestCase):
    def test_two_level_header_returns_sorted_horizontal_and_vertical_merges(self):
        rows = {
            1: {2: '存款', 4: '客户'},
            2: {2: '活期', 3: '定期', 4: '个人', 5: '公司'},
        }
        self.assertEqual(
            grouped_header(rows, 1, set()),
            (2, 2, 5, ((1, 2, 1, 3), (1, 4, 1, 5))),
        )

    def test_three_level_header_uses_deepest_valid_candidate(self):
        rows = {
            1: {1: '本年', 5: '上年'},
            2: {1: '收入', 3: '支出', 5: '收入', 7: '支出'},
            3: {1: '金额', 2: '笔数', 3: '金额', 4: '笔数',
                5: '金额', 6: '笔数', 7: '金额', 8: '笔数'},
        }
        self.assertEqual(
            grouped_header(rows, 1, set()),
            (3, 1, 8, (
                (1, 1, 1, 4), (1, 5, 1, 8),
                (2, 1, 2, 2), (2, 3, 2, 4),
                (2, 5, 2, 6), (2, 7, 2, 8),
            )),
        )

    def test_competing_non_text_row_falls_back_to_two_levels(self):
        rows = {
            1: {1: '收入', 3: '支出'},
            2: {1: '金额', 2: '笔数', 3: '金额', 4: '笔数'},
            3: {1: None, 2: '备注', 3: '合计'},
        }
        self.assertEqual(
            grouped_header(rows, 1, set()),
            (2, 1, 4, ((1, 1, 1, 2), (1, 3, 1, 4))),
        )

    def test_body_text_below_vertical_leaf_does_not_become_third_header(self):
        rows = {
            1: {1: '日期', 2: '指标'},
            2: {2: '金额', 3: '笔数'},
            3: {1: '2026 年 1 月', 2: '本期', 3: '同比'},
        }
        self.assertEqual(
            grouped_header(rows, 1, set()),
            (2, 1, 3, ((1, 1, 2, 1), (1, 2, 1, 3))),
        )

    def test_lower_label_left_of_band_rejects_candidate(self):
        rows = {
            1: {2: '分类', 4: '金额'},
            2: {1: '越界', 2: '甲', 3: '乙', 4: '本期', 5: '上期'},
        }
        self.assertIsNone(grouped_header(rows, 1, set()))

    def test_missing_left_child_rejects_candidate(self):
        rows = {
            1: {2: '分类', 5: '金额'},
            2: {3: '甲', 4: '乙', 5: '本期', 6: '上期'},
        }
        self.assertIsNone(grouped_header(rows, 1, set()))

    def test_protected_blank_inside_merge_rejects_but_standalone_anchor_is_allowed(self):
        rows = {1: {2: '类别', 4: '数量'}, 2: {2: '甲', 3: '乙', 4: '个数', 5: '户数'}}
        self.assertIsNone(grouped_header(rows, 1, {(1, 3)}))
        self.assertEqual(
            grouped_header(rows, 1, {(2, 2)}),
            (2, 2, 5, ((1, 2, 1, 3), (1, 4, 1, 5))),
        )

    def test_protected_merge_anchor_rejects_candidate(self):
        rows = {1: {1: '业务', 3: '区域'}, 2: {1: '金额', 2: '笔数', 3: '省', 4: '市'}}
        self.assertIsNone(grouped_header(rows, 1, {(1, 1)}))

    def test_plain_header_and_body_or_non_text_header_are_not_grouped(self):
        self.assertIsNone(grouped_header({1: {1: '名称', 2: '金额'}, 2: {1: '甲', 2: None}}, 1, set()))
        self.assertIsNone(grouped_header({1: {1: '名称', 2: '金额'}, 2: {1: None, 2: '100'}}, 1, set()))

    def test_short_literal_validation_and_first_row_offset(self):
        valid = {2: {1: '附注', 4: '指标'}, 3: {1: ' 共享 ', 2: '列二', 3: '金额'}}
        self.assertEqual(
            grouped_header(valid, 2, set()),
            (3, 1, 4, ((2, 1, 2, 3), (2, 4, 3, 4))),
        )
        invalid_rows = [
            {1: {1: '名称', 2: '类别'}, 2: {1: ' ', 2: '甲'}},
            {1: {1: 'x' * 65, 2: '类别'}, 2: {1: '甲', 2: '乙'}},
            {1: {1: 'a\nb\nc\nd', 2: '类别'}, 2: {1: '甲', 2: '乙'}},
        ]
        for rows in invalid_rows:
            with self.subTest(rows=rows):
                self.assertIsNone(grouped_header(rows, 1, set()))

    def test_input_mappings_are_not_mutated(self):
        rows = {1: {2: '总额', 4: '数量'}, 2: {2: '个人', 3: '单位', 4: '个', 5: '户'}}
        protected = {(2, 5)}
        before_rows = {number: dict(cells) for number, cells in rows.items()}
        before_protected = set(protected)
        grouped_header(rows, 1, protected)
        self.assertEqual(rows, before_rows)
        self.assertEqual(protected, before_protected)


if __name__ == '__main__':
    unittest.main()
