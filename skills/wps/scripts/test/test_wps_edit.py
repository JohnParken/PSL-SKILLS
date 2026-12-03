#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Unit tests for run_wps_edit operations and document mutations."""
import tempfile
import unittest
import sys
from pathlib import Path

# Test-only bootstrap: support discovery and direct execution with -I.
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from test_task_cli_support import task_api



from run_wps_task import create_document
from test_task_cli_support import run_main
from run_wps_edit import execute_edit_task, main
from read_wps import read_bytes


class TestWpsEditOperations(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.td = Path(self.temp_dir.name)
        self.base_file = self.td / "base.wps"
        spec = {
            "theme": "official",
            "page_numbering": False,
            "blocks": [
                {"type": "title", "text": "原始标题通知"},
                {"type": "heading", "level": 1, "text": "一、工作方案"},
                {"type": "paragraph", "text": "旧机构名称负责日常协调与推进。"},
                {"type": "table", "rows": [["人员", "岗位"], ["张三", "旧岗位"]]},
            ],
        }
        task_api(create_document, spec, self.base_file)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_text_replacement(self):
        out_file = self.td / "replaced_text.wps"
        ops = [{
            "operation": "replace_text",
            "find": "旧机构名称",
            "replace": "新办公室",
        }]
        res = task_api(execute_edit_task, self.base_file, out_file, ops)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["edit_stats"]["text_replacements"], 1)

        parsed = read_bytes(out_file.read_bytes(), reading_mode='standard')
        self.assertIn("新办公室负责日常协调与推进。", parsed["text"])
        self.assertNotIn("旧机构名称", parsed["text"])

    def test_paragraph_replace_and_delete(self):
        out_file = self.td / "mod_para.wps"
        ops = [
            {"operation": "replace_paragraph", "index": 3, "text": "全新替换的正文段落。"},
            {"operation": "append_blocks", "blocks": [{"type": "paragraph", "text": "结尾追加段落。"}]},
        ]
        res = task_api(execute_edit_task, self.base_file, out_file, ops)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["edit_stats"]["paragraphs_modified"], 1)

        parsed = read_bytes(out_file.read_bytes(), reading_mode='standard')
        self.assertIn("全新替换的正文段落。", parsed["text"])
        self.assertIn("结尾追加段落。", parsed["text"])

    def test_table_cell_update(self):
        out_file = self.td / "mod_table.wps"
        ops = [{
            "operation": "update_cell",
            "table_index": 0,
            "row": 1,
            "col": 1,
            "text": "新主任",
        }]
        res = task_api(execute_edit_task, self.base_file, out_file, ops)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["edit_stats"]["cells_updated"], 1)

        parsed = read_bytes(out_file.read_bytes(), reading_mode='standard')
        tbl = parsed.get("tables", [])[0]
        self.assertEqual(tbl["rows"][1][1]["text"], "新主任")

    def test_cli_subcommands(self):
        out_text = self.td / "cli_text.wps"
        code = run_main(main, [
            "text", str(self.base_file), str(out_text),
            "--find", "原始标题", "--replace", "修订后标题",
        ])
        self.assertEqual(code, 0)
        self.assertTrue(out_text.exists())

    def test_reflow_edit_preserves_official_alignments_headings_and_signature(self):
        src = self.td / "official_src.wps"
        out = self.td / "official_edited.wps"
        task_api(create_document, {
            "theme": "official",
            "page_numbering": False,
            "blocks": [
                {"type": "title", "text": "关于开展试点工作的通知"},
                {"type": "heading", "level": 1, "text": "一、总体要求"},
                {"type": "paragraph", "text": "旧机构名称负责推进各项任务。"},
                {"type": "paragraph", "text": "某某办公室", "align": "right", "indent_chars": 0},
            ],
        }, src)
        res = task_api(execute_edit_task, src, out, [
            {"operation": "replace_text", "find": "旧机构名称", "replace": "专项工作组"},
        ])
        self.assertEqual(res["status"], "success")
        parsed = read_bytes(out.read_bytes(), reading_mode="standard")
        paras = parsed["paragraphs"]
        self.assertEqual([p["text"] for p in paras], [
            "关于开展试点工作的通知",
            "一、总体要求",
            "专项工作组负责推进各项任务。",
            "某某办公室",
        ])
        self.assertEqual(paras[0]["format"].get("alignment"), "qc")
        self.assertEqual(paras[1]["format"].get("alignment"), "ql")
        self.assertEqual(paras[1]["outline_level"], 0)
        self.assertEqual(paras[2]["format"].get("alignment"), "qj")
        self.assertEqual(paras[2]["format"].get("fi"), 640)
        self.assertEqual(paras[3]["format"].get("alignment"), "qr")
        self.assertNotIn("fi", paras[3]["format"])
        for p in paras:
            self.assertEqual((p["format"].get("sl"), p["format"].get("slmult")), (-560, 0))

    def test_reflow_edit_preserves_page_break_outer_borders_and_callout(self):
        src = self.td / "rich_src.wps"
        out = self.td / "rich_edited.wps"
        task_api(create_document, {
            "theme": "official",
            "page_numbering": False,
            "blocks": [
                {"type": "title", "text": "关于测试保真的通知"},
                {"type": "heading", "level": 1, "text": "一、事项"},
                {"type": "paragraph", "text": "旧正文内容。"},
                {"type": "table", "borders": "outer", "rows": [["列A", "列B"], ["值1", "值2"]]},
                {"type": "callout", "text": "提示：保留批注样式。"},
                {"type": "page_break"},
                {"type": "heading", "level": 1, "text": "二、第二页"},
            ],
        }, src)
        res = task_api(execute_edit_task, src, out, [
            {"operation": "replace_paragraph", "index": 3, "text": "新正文内容。"},
        ])
        self.assertEqual(res["status"], "success")
        raw = out.read_text(encoding="ascii")
        self.assertIn(r"\page", raw)
        # Outer borders: interior horizontal border omitted between row 0 and row 1.
        self.assertIn(r"\clbrdrt\brdrs", raw)
        self.assertNotIn(r"\clbrdrt\brdrs\brdrw10\clbrdrl\brdrs\brdrw10\clbrdrb\brdrs\brdrw10\clbrdrr\brdrs", raw)
        # Callout keeps 11pt italic KaiTi (\f3\fs22\i).
        self.assertIn(r"\f3\fs22\i ", raw)

    def test_reflow_edit_preserves_rich_runs_and_signature_date_blocks(self):
        src = self.td / "runs_src.wps"
        out = self.td / "runs_edited.wps"
        task_api(create_document, {
            "theme": "official",
            "page_numbering": False,
            "blocks": [
                {"type": "title", "text": "关于测试富文本保留的通知"},
                {
                    "type": "paragraph",
                    "runs": [
                        {"text": "本段含"},
                        {"text": "加粗红字", "bold": True, "color": "red"},
                        {"text": "与"},
                        {"text": "斜体下划线", "italic": True, "underline": True},
                        {"text": "。"},
                    ],
                },
                {"type": "paragraph", "text": "待替换段。"},
                {"type": "signature", "text": "测试办公室"},
                {"type": "date", "text": "2026年11月28日"},
            ],
        }, src)
        res = task_api(execute_edit_task, src, out, [
            {"operation": "replace_paragraph", "index": 3, "text": "已替换段。"},
        ])
        self.assertEqual(res["status"], "success")
        raw = out.read_text(encoding="ascii")
        # Unedited paragraph 2 keeps bold+red (\b\cf2) and italic+underline (\i\ul).
        self.assertIn(r"\b\cf2 ", raw)
        self.assertIn(r"\i\ul ", raw)
        parsed = read_bytes(out.read_bytes(), reading_mode="standard")
        self.assertEqual(parsed["paragraphs"][3]["format"].get("alignment"), "qr")
        self.assertEqual(parsed["paragraphs"][4]["format"].get("alignment"), "qr")

    def test_replace_text_preserves_rich_runs_and_subtitle_size(self):
        src = self.td / "subtitle_runs_src.wps"
        out = self.td / "subtitle_runs_out.wps"
        task_api(create_document, {
            "theme": "official",
            "page_numbering": False,
            "blocks": [
                {"type": "title", "text": "关于年度工作安排的通知"},
                {"type": "subtitle", "text": "（2026年第一批）"},
                {
                    "type": "paragraph",
                    "runs": [
                        {"text": "请于"},
                        {"text": "12月15日", "bold": True},
                        {"text": "前提交"},
                        {"text": "最终材料", "italic": True},
                        {"text": "。"},
                    ],
                },
            ],
        }, src)
        res = task_api(execute_edit_task, src, out, [
            {"operation": "replace_text", "find": "12月15日", "replace": "12月31日"},
        ])
        self.assertEqual(res["status"], "success")
        raw = out.read_text(encoding="ascii")
        # Subtitle keeps 18pt (\fs36) instead of downgrading to 16pt (\fs32).
        self.assertIn(r"\fs36", raw)
        # Replaced text stays bold and sibling italic run in the same paragraph survives.
        self.assertIn(r"\b ", raw)
        self.assertIn(r"\i ", raw)
        parsed = read_bytes(out.read_bytes(), reading_mode="standard")
        self.assertIn("请于12月31日前提交最终材料。", parsed["text"])
        self.assertEqual(parsed["paragraphs"][1]["format"].get("alignment"), "qc")


if __name__ == "__main__":
    unittest.main()
