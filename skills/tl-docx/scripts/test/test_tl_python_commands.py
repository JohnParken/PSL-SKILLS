"""Static command-contract regression; does not certify a deployed environment."""
import ast
from pathlib import Path
import re
import shutil
import subprocess
import unittest

SKILL_ROOT = Path(__file__).resolve().parents[2]
PYTHON = '"<skill-root>/scripts/.venv/bin/python"'


def extract_execute_commands(text):
    """Parse execute(command=...) wrapper calls and return decoded shell payloads."""
    commands = []
    for call in re.findall(r'(?m)^\s*(execute\(command=.*\))\s*$', text):
        expr = ast.parse(call, mode='eval').body
        if not isinstance(expr, ast.Call) or [arg.arg for arg in expr.keywords] != ['command']:
            raise AssertionError(f'Invalid execute wrapper: {call}')
        command = ast.literal_eval(expr.keywords[0].value)
        if not isinstance(command, str) or not command.strip():
            raise AssertionError(f'Empty execute command: {call}')
        commands.append(command)
    return commands


def command_lines(text):
    """Select complete TL CLI invocation examples, unpacking execute(...) wrappers."""
    lines = []
    for line in text.splitlines():
        if re.match(r'^\s*execute\(command=.*\)\s*$', line):
            lines.extend(extract_execute_commands(line))
        elif ' -I -B ' in line and 'scripts/tl_docx.py' in line:
            lines.append(line)
    return lines


class PythonCommandTests(unittest.TestCase):
    """Keep public commands explicit without relying on shell activation."""

    def test_all_cli_examples_choose_skill_python(self):
        count = 0
        for path in [SKILL_ROOT / 'SKILL.md', *sorted((SKILL_ROOT / 'references').glob('*.md'))]:
            text = path.read_text(encoding='utf-8')
            self.assertNotRegex(text, r'(?m)^\s*```(?:console|sh|bash|shell)\s*$', str(path))
            for command in extract_execute_commands(text):
                if shutil.which('/bin/sh'):
                    result = subprocess.run(['/bin/sh', '-n'], input=command, text=True,
                                            capture_output=True, check=False)
                    self.assertEqual(result.returncode, 0, f'{path}: {result.stderr}')
            for line in command_lines(text):
                count += 1
                self.assertIn(PYTHON + ' -I -B ', line, str(path))
                self.assertNotRegex(line, r'(?<![/\w])python3? -I', str(path))
        self.assertGreaterEqual(count, 22)

    def test_entry_documents_fail_closed_deployment(self):
        text = (SKILL_ROOT / 'SKILL.md').read_text(encoding='utf-8')
        for fragment in ('缺失时停止并报告', '不自动创建环境或安装组件', '不回退', '禁止 `-S`', '不是源码或运行 ZIP'):
            self.assertIn(fragment, text)

    def test_reject_bare_example(self):
        line = 'python -I -B "<skill-root>/scripts/tl_docx.py" check'
        self.assertEqual(command_lines(line), [line])
        self.assertNotIn(PYTHON + ' -I -B ', line)

    def test_keep_dependency_name_out_of_command_scan(self):
        self.assertEqual(command_lines('python-docx==1.2.0'), [])

    def test_benchmark_example_uses_explicit_interpreter(self):
        text = Path(__file__).with_name('benchmark_page_budget.py').read_text(encoding='utf-8')
        self.assertIn(PYTHON + ' -I -B ', text)
        self.assertIsNone(re.search(r'Usage: python3? ', text))


if __name__ == '__main__':
    unittest.main()
