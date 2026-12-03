"""Repository contracts and read-check behavior, not production host enforcement."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from xml.parsers import expat

ROOT = Path(__file__).resolve().parents[1]
READERS = ("dps", "tl-docx", "et", "ofd", "pptx", "tl-pptx", "wps", "table-workflow")
AUDIT = r"""
import os, runpy, sys
script, *args = sys.argv[1:]
sys.path.insert(0, os.path.dirname(script))
def guard(event, args):
    if event == 'open':
        flags = args[2] or 0
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            raise RuntimeError('read check attempted filesystem write')
    if event in {'os.mkdir', 'os.remove', 'os.rmdir', 'os.rename', 'os.link', 'os.symlink'}:
        raise RuntimeError('read check attempted filesystem mutation')
    if event in {'os.system', 'subprocess.Popen'}:
        raise RuntimeError('read check attempted external command')
sys.addaudithook(guard)
sys.argv = [script] + args
runpy.run_path(script, run_name='__main__')
"""


class MinimalRuntimeChecks(unittest.TestCase):
    """Guard guidance without presenting string checks as semantic enforcement."""

    def test_reading_entries_keep_bounded_diagnostics(self):
        """Keep read-first guidance in each executable document entry."""
        for name in READERS:
            with self.subTest(skill=name):
                text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
                marker = "**最小必要检查：**"
                self.assertIn(marker, text, f"{name}: 缺少最小必要检查段落标题")
                section = text.split(marker, 1)[1].split("\n", 1)[0]
                for phrase in ("不先测试写入", "mount", "安全", "实际"):
                    self.assertIn(phrase, section)
                self.assertTrue("`ro`" in section or "根挂载只读" in section)
                self.assertTrue("不倾倒系统日志" in section or "不倾倒日志" in section)
                self.assertIn("顶层", section)

    def test_workbook_profiles_scope_write_probes_and_diagnostics(self):
        for name in ("tl-xlsx", "tll-xlsx"):
            with self.subTest(skill=name):
                text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
                for phrase in ("仅读先确认目标可读", "写文件或创建缓存时加 `--write` 做独占写入探针",
                               "`task_write_check=passed`", "失败做一次有界定位", "条件未变无需重复探测",
                               "避免用系统全量侦察推断权限", "只查上传文件和产物的顶层"):
                    self.assertIn(phrase, text)

    def test_scriptless_and_lifecycle_are_not_misclassified(self):
        """Do not force execution on guidance or remove lifecycle write checks."""
        bank = (ROOT / "skills/general-writing/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("纯对话写作无需目录探针或执行环境自检", bank)
        navigation = (ROOT / "skills/document-navigation/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("导航无脚本，不创建文件或写入探针", navigation)
        self.assertLess(navigation.index("`ls -la`"), navigation.index("禁止用 `read_file`"))
        for rule in ("当前可用入口的描述", "确认支持该文件格式及所需的读取、创建、编辑或导出操作",
                     "多个入口均满足要求时，选用一个可用入口", "缺少所需能力时说明缺口",
                     "禁止用 `read_file` 直接读取 DOCX、ET、PDF", "也禁止改后缀、自行解包或用通用读取工具回退",
                     "不递归", "不保证宿主的实际加载顺序"):
            self.assertIn(rule, navigation)
        self.assertFalse((ROOT / "skills/artifact-lifecycle").exists())
        for skill, reference in (("tl-pptx", "workflows.md"), ("table-workflow", "plan-contract.md")):
            lifecycle = (ROOT / "skills" / skill / "references" / reference).read_text(encoding="utf-8")
            for marker in ('/scripts/lifecycle.py" check', "status=environment-ok", "task_writable=true"):
                self.assertIn(marker, lifecycle)

    def test_project_and_development_standard_keep_rule(self):
        """Keep the maintenance rule synchronized."""
        for relative in ("AGENTS.md", "skills/skill-development-standards/SKILL.md"):
            with self.subTest(path=relative):
                text = (ROOT / relative).read_text(encoding="utf-8")
                for phrase in ("最小必要自检与有界环境诊断", "根挂载", "实际", "真实 DeepAgents", "安全门槛"):
                    self.assertIn(phrase, text)

    def test_read_checks_do_not_mutate_files_or_probe_system(self):
        """Reject filesystem mutations and external commands during read checks."""
        if sys.version_info < (3, 10) or expat.version_info < (2, 6, 0):
            self.skipTest("Reading gates require Python >=3.10 and Expat >=2.6")
        commands = [
            ("dps", "dps_cli.py", ["--check"], "environment-ok"),
            ("et", "et_cli.py", ["run", "--check"], "environment-ok"),
            ("wps", "read_wps.py", ["--check"], "environment-ok"),
            ("ofd", "read_ofd.py", ["--check"], "environment-ok"),
            ("pptx", "pptx.py", ["check"], "environment-ok"),
        ]
        with tempfile.TemporaryDirectory() as directory:
            for name, script, args, marker in commands:
                with self.subTest(skill=name):
                    command = [sys.executable, "-I", "-S", "-B", "-c", AUDIT,
                               str(ROOT / "skills" / name / "scripts" / script), *args]
                    result = subprocess.run(command, cwd=directory, capture_output=True, text=True, check=False, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn(marker, result.stdout)
                    self.assertEqual(list(Path(directory).iterdir()), [])

    def assert_write_probe_not_requested(self, directory, name, script, args, key, value):
        result = subprocess.run([sys.executable, "-I", "-S", "-B",
                                 str(ROOT / "skills" / name / "scripts" / script), *args],
                                cwd=directory, capture_output=True, text=True, check=False, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)[key], value)
        self.assertEqual(list(Path(directory).iterdir()), [])

    def test_pptx_write_probe_remains_not_requested(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assert_write_probe_not_requested(directory, "pptx", "pptx.py", ["check"], "write_probe", "not_run")

    def test_workflow_write_probe_remains_not_requested(self):
        if sys.version_info < (3, 12) or expat.version_info < (2, 6, 0):
            self.skipTest("Workflow requires Python >=3.12 and Expat >=2.6")
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory(prefix="tl-xlsx-provider-") as installation:
            probe = ("from importlib.util import find_spec; import sys; "
                     "sys.exit(3) if not all(find_spec(name) for name in ('openpyxl', 'pandas')) else print(sys.prefix)")
            interpreter = subprocess.run(
                [sys.executable, "-I", "-B", "-c", probe], capture_output=True, text=True, timeout=20,
            )
            if interpreter.returncode == 3:
                self.skipTest("Workflow requires the TL-XLSX test interpreter with openpyxl and pandas")
            self.assertEqual(interpreter.returncode, 0, interpreter.stderr)
            provider = Path(installation) / "tl-xlsx"
            shutil.copytree(ROOT / "skills/tl-xlsx", provider,
                            ignore=shutil.ignore_patterns("__pycache__", ".venv", "test"))
            (provider / "scripts" / ".venv").symlink_to(Path(interpreter.stdout.strip()).resolve())
            self.assert_write_probe_not_requested(
                directory, "table-workflow", "table_workflow.py",
                ["check", "--xlsx-root", str(provider), "--et-root", str(ROOT / "skills/et")],
                "task_writable", "not_checked",
            )


if __name__ == "__main__":
    unittest.main()
