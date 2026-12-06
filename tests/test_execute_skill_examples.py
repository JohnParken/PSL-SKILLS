"""Regression checks for runtime skill execute examples; repository maintenance only."""
import ast
import json
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / 'skills'
BUSINESS = ('dps', 'et', 'ofd', 'pptx', 'wps')
EXECUTE_FENCE_SKILLS = (*BUSINESS, 'tl-docx', 'tl-pdf')


class ExecuteExampleTests(unittest.TestCase):
    def test_file_deliveries_use_bare_name_in_main_entry(self):
        """Keep the output and archive rule visible before loading optional references."""
        skills = ('et', 'general-writing', 'pptx',
                  'tl-docx', 'tl-pptx', 'wps')
        for name in skills:
            with self.subTest(skill=name):
                text = (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8')
                notes = [line for line in text.splitlines() if '**交付与归档文件名**' in line]
                self.assertEqual(len(notes), 1)
                self.assertIn('只传裸文件名', notes[0])
                self.assertIn('禁止拼接 `./` 或目录', notes[0])
                self.assertIn('任务目录 `./` 写入', notes[0])

    def test_tl_xlsx_profiles_keep_bare_delivery_and_archive_names(self):
        for name in ('tl-xlsx', 'tll-xlsx'):
            with self.subTest(skill=name):
                text = (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8')
                notes = [line for line in text.splitlines() if '输出和归档重试只传裸文件名' in line]
                self.assertEqual(len(notes), 1)
                self.assertIn('任务目录 `./`', notes[0])
                self.assertIn('禁止通过绝对数据路径、父目录、符号链接', notes[0])

    def test_runtime_command_fences_use_execute(self):
        for name in EXECUTE_FENCE_SKILLS:
            for path in (SKILLS / name).rglob('*.md'):
                text = path.read_text(encoding='utf-8')
                self.assertNotRegex(text, r'(?m)^\s*```(?:console|sh|bash|shell)\s*$', str(path))
                for call in re.findall(r'(?m)^\s*(execute\(command=.*\))\s*$', text):
                    expr = ast.parse(call, mode='eval').body
                    self.assertIsInstance(expr, ast.Call, str(path))
                    self.assertEqual([arg.arg for arg in expr.keywords], ['command'], str(path))
                    command = ast.literal_eval(expr.keywords[0].value)
                    self.assertTrue(command.strip(), str(path))
                    result = subprocess.run(['/bin/sh', '-n'], input=command, text=True,
                                            capture_output=True, check=False)
                    self.assertEqual(result.returncode, 0, f'{path}: {result.stderr}')

    def test_production_python_uses_own_deployment_slot(self):
        """Check shell payloads and inline examples; maintenance commands use the local Python."""
        slot = '"<skill-root>/scripts/.venv/bin/python"'
        for name in (*BUSINESS, 'tl-docx', 'tl-pdf', 'tl-pptx', 'tl-xlsx'):
            directory = SKILLS / name
            flags = ' -I -B' if name == 'et' or name.startswith('tl-') else ' -I -S -B'
            seen = 0
            for path in directory.rglob('*.md'):
                text = path.read_text(encoding='utf-8').replace('\\"', '"')
                for line in text.splitlines():
                    self.assertNotRegex(line, r'\bpython3?\s+-I[^"`]*"<skill-root>/scripts/[^"]+\.py"', str(path))
                    for match in re.finditer(re.escape(slot) + r'( -[A-Z](?: -[A-Z])*) (- )?"<skill-root>/([^"]+)"', line):
                        self.assertEqual(match[1], flags, str(path))
                        self.assertTrue((directory / match[3]).exists(), f'{path}: {match[3]}')
                        seen += 1
            self.assertGreater(seen, 0, name)

    def test_complete_stdin_and_safe_subshell(self):
        plan = (SKILLS / 'tl-xlsx/references/plan-contract.md').read_text(encoding='utf-8')
        self.assertIn('run workflow', plan)
        assessment = (SKILLS / 'et/references/reading-assessment.md').read_text(encoding='utf-8')
        self.assertNotIn('Path(__file__).resolve()', assessment)
        self.assertIn('Path(sys.argv[1])', assessment)
        pptx = (SKILLS / 'pptx/SKILL.md').read_text(encoding='utf-8')
        self.assertNotRegex(pptx, r'execute\(command=.*create - report\.pptx"\)')

    def test_wps_keyed_fill_example_feeds_batch_stdin(self):
        text = (SKILLS / 'wps/references/editing.md').read_text(encoding='utf-8')
        section = text.split('### 5. 按业务键填充表格', 1)[1].split('\n## ', 1)[0]
        examples = re.findall(r'(?m)^execute\(command=(.*)\)$', section)
        self.assertEqual(len(examples), 1)
        command = ast.literal_eval(examples[0])
        header, payload = command.split(" <<'JSON'\n", 1)
        self.assertIn('run_wps_edit.py" batch ', header)
        self.assertIn('--ai-notice', header)
        self.assertNotIn('--spec', header)
        self.assertTrue(payload.endswith('\nJSON\n'))
        operations = json.loads(payload.removesuffix('\nJSON\n'))['operations']
        self.assertEqual(len(operations), 1)
        self.assertEqual(operations[0]['type'], 'fill_table_by_key')
        self.assertEqual(operations[0]['table_index'], 0)

    def test_execution_instructions_preserve_paths_and_result_checks(self):
        for name in EXECUTE_FENCE_SKILLS:
            text = (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8')
            self.assertIn('execute(command=', text, name)
            self.assertIn('<skill-root>', text, name)
            self.assertIn('退出', text, name)
        for name in ('et', 'tl-docx', 'wps', 'tl-xlsx'):
            text = (SKILLS / name / 'SKILL.md').read_text(encoding='utf-8')
            self.assertIn('顶层', text, name)


if __name__ == '__main__':
    unittest.main()
