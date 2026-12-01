"""Repository-source guard against direct or indirect platform probes."""
import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLATFORM_PROBES = {'uname', 'system', 'node', 'release', 'version', 'machine',
                   'processor', 'platform', 'architecture', 'libc_ver'}


def probe_references(source):
    """Resolve simple imports/aliases/getattr without executing inspected code.

    Conservative regression guard, not arbitrary dynamic-code analysis. Shell
    and non-Python sources still require the documented manual repository scan.
    """
    tree = ast.parse(source)
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                aliases[item.asname or item.name] = item.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            for item in node.names:
                aliases[item.asname or item.name] = node.module + '.' + item.name

    def resolve(node):
        if isinstance(node, ast.Name):
            return aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            return resolve(node.value) + '.' + node.attr
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == 'getattr' and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)):
            return resolve(node.args[0]) + '.' + node.args[1].value
        return ''

    for _ in range(3):
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        aliases[target.id] = resolve(node.value)
    forbidden = {'os.uname', *('platform.' + name for name in PLATFORM_PROBES)}
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Attribute, ast.Call, ast.Name)) and resolve(node) in forbidden:
            found.append((node.lineno, resolve(node)))
        if isinstance(node, ast.Import) and any(item.name == 'uuid' for item in node.names):
            found.append((node.lineno, 'uuid import may probe uname on older Python'))
        if isinstance(node, ast.ImportFrom) and node.module in ('uuid', 'os', 'platform'):
            for item in node.names:
                if node.module == 'uuid' or item.name == '*' or node.module + '.' + item.name in forbidden:
                    found.append((node.lineno, node.module + '.' + item.name))
    return sorted(set(found))


class UnameSandboxTests(unittest.TestCase):
    """Detect platform probes in maintained Python sources."""

    def test_guard_recognizes_aliases_and_indirect_probes(self):
        """Keep positive alias fixtures and an inert-string negative control."""
        for source in ('import os as posix\nposix.uname()',
                       'from os import uname as probe\nprobe()',
                       'import platform as p\np.system()',
                       'from platform import machine as cpu\ncpu()',
                       'import os\nf = getattr(os, "uname")\nf()',
                       'import uuid', 'from uuid import uuid4'):
            with self.subTest(source=source):
                self.assertTrue(probe_references(source))
        self.assertEqual(probe_references('import sys\nx = sys.platform\ntext = "os.uname()"'), [])

    def test_repository_python_sources_do_not_probe_uname(self):
        """Scan maintained source, including tests, without reading user samples."""
        failures = []
        count = 0
        for directory in ('skills', 'tools', 'tests'):
            for path in sorted((ROOT / directory).rglob('*.py')):
                if path.is_symlink() or any(parent.is_symlink() for parent in path.parents if parent != ROOT):
                    continue
                count += 1
                failures.extend((str(path.relative_to(ROOT)), *item)
                                for item in probe_references(path.read_text(encoding='utf-8')))
        self.assertGreater(count, 100)
        self.assertEqual(failures, [])


if __name__ == '__main__':
    unittest.main()
