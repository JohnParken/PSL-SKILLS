"""Repository-only guidance checks, not host behavior or runtime enforcement."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ("dps", "et", "general-writing", "ofd", "pptx", "table-workflow", "tl-docx", "tl-pptx", "wps")


class UserFileDiscoveryTests(unittest.TestCase):
    def test_navigation_owns_full_discovery(self):
        text = (ROOT / "skills/document-navigation/SKILL.md").read_text(encoding="utf-8")
        for fragment in (
            "`ls -la`", "附件映射", "指定的文件名", "待查交付物", "顶层", "不递归",
            "不查子目录", "历史文件", "歧义", "报告", "不猜路径", "跳过此步",
            "禁止用 `read_file`", "核实的文件名", "`/large_tool_results/`",
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, text)

    def test_business_entries_keep_direct_call_boundary(self):
        for name in SKILLS:
            with self.subTest(skill=name):
                text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
                self.assertTrue(any(
                    all(fragment in line for fragment in (
                        "上传文件", "待查交付物", "`./` 顶层", "不递归", "不查子目录", "澄清", "不猜路径",
                    ))
                    for line in text.splitlines()
                ))
                self.assertNotIn("**用户文件定位：**", text)

    def test_workbook_entries_use_top_level_discovery_and_confirmed_inputs(self):
        for name in ("tl-xlsx", "tll-xlsx"):
            with self.subTest(skill=name):
                text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
                for fragment in ("只查上传文件和产物的顶层", "目标不明先澄清", "输入使用任务内相对路径",
                                 "禁止通过绝对数据路径、父目录、符号链接"):
                    self.assertIn(fragment, text)

    def test_other_paths_keep_their_own_contracts(self):
        text = (ROOT / "skills/tl-docx/SKILL.md").read_text(encoding="utf-8")
        for fragment in ("输入用任务内相对路径", "默认不读取历史归档", "普通业务文件和 Skill 资源",
                         "由宿主实际读取主入口 `SKILL.md` 的真实 `file_path`"):
            self.assertIn(fragment, text)


if __name__ == "__main__":
    unittest.main()
