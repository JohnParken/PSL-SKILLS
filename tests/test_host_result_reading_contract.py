"""Repository-only regression for the host-result reading instructions.

This checks independently packaged guidance and its reference routing, not actual
host tool behavior or model routing.
"""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPLIT_REFERENCES = {
    'table-workflow': ('references/cli-contract.md', '现场恢复、预算与整批交付',
                       ('names', 'SHA', 'apply')),
    'tl-pptx': ('references/usage.md', '预算、回执与恢复', ('inspect', '应用游标', '重跑写入')),
}


def contract_issues(text, *, navigation=False, writing=False, workbook=False):
    """Check the independently loaded common result-reference instruction."""
    if workbook:
        lines = [line for line in text.splitlines() if '/large_tool_results/' in line]
        if len(lines) != 1:
            return ['expected one host result instruction']
        required = ('只用宿主 `read_file`', '真实引用', '续读', '覆盖', '截断',
                    '引用不完整或工具缺失', '停止依赖操作')
        return [fragment for fragment in required if fragment not in lines[0]]
    marker = '宿主返回 `/large_tool_results/`' if navigation or writing else '**宿主大结果读取：**'
    paragraphs = [part for part in text.split('\n\n') if marker in part]
    if len(paragraphs) != 1:
        return ['expected one host result paragraph']
    value = paragraphs[0]
    required = (
        '/large_tool_results/', '宿主结果路径', '仅用宿主提供的 `read_file`', '真实 schema',
        '准确引用', '覆盖', '截断', '`execute`', '`cat`', 'Shell', 'Python', '不猜测映射',
        '路径掩码', '缺少 `read_file`', '报告具体缺口', '停止依赖', '普通业务文件', '原有的读取及路径边界',
    )
    if navigation:
        # The guidance-only navigator uses its own concise handoff paragraph.
        required = (
            '/large_tool_results/', '工具结果引用', '只用宿主 `read_file`', '真实 schema',
            '准确引用', '续读', '覆盖', '截断', '执行器', 'Shell', 'Python', '不猜映射',
            '缺少读取能力', '报告缺口', '停止依赖',
        )
    if writing:
        # Pure writing still protects host references without requiring execution rules.
        required = (
            '/large_tool_results/', '仅用宿主 `read_file`', '实际 schema', '准确引用',
            '续读覆盖', '截断', '不是普通文件路径', '不猜映射或改用其他方式',
            '缺少 `read_file`', '报告具体缺口', '停止依赖', '普通业务文件', '顶层附件规则',
        )
    return [fragment for fragment in required if fragment not in value]


def reference_issues(entry, reference, route):
    """Require an on-demand, packaged-section route without pinning whole sentences."""
    path, heading, specific = route
    anchor = heading.replace('、', '')
    token = f'`<skill-root>/{path}#{anchor}`'
    paragraphs = [part for part in entry.split('\n\n') if '**宿主大结果读取：**' in part]
    if not any(token in part and '转存' in part and '截断' in part and '才读' in part for part in paragraphs):
        return ['missing conditional reference route from the host-result paragraph']
    marker = f'## {heading}\n'
    if marker not in reference:
        return ['missing referenced section']
    section = reference.split(marker, 1)[1].split('\n## ', 1)[0]
    # Require coverage and the distinction from application projections; allow
    # the two skills to describe the same boundary using their own vocabulary.
    requirements = (
        ('分段', '续读'), ('顺序',), ('覆盖',), ('结束标记',), ('预览',),
        ('partial', '省略'), ('完整',), ('业务 JSON', '业务结果'), *[(label,) for label in specific],
    )
    return [choices for choices in requirements if not any(label in section for label in choices)]


class HostResultReadingContractTests(unittest.TestCase):
    def test_all_current_entries_have_independent_contract(self):
        entries = sorted((ROOT / 'skills').glob('*/SKILL.md'))
        manifests = (ROOT / 'packaging/runtime-manifests').glob('*.json')
        self.assertEqual({entry.parent.name for entry in entries}, {manifest.stem for manifest in manifests})
        for entry in entries:
            with self.subTest(skill=entry.parent.name):
                self.assertEqual(contract_issues(entry.read_text(encoding='utf-8'),
                                                 navigation=entry.parent.name == 'document-navigation',
                                                 writing=entry.parent.name == 'general-writing',
                                                 workbook=entry.parent.name in ('tl-xlsx', 'tll-xlsx')), [])

    def test_split_guidance_routes_to_a_bundled_recovery_section(self):
        for skill, route in SPLIT_REFERENCES.items():
            with self.subTest(skill=skill):
                root = ROOT / 'skills' / skill
                manifest = ROOT / 'packaging/runtime-manifests' / f'{skill}.json'
                self.assertIn(route[0], json.loads(manifest.read_text(encoding='utf-8'))['files'])
                entry = (root / 'SKILL.md').read_text(encoding='utf-8')
                reference = (root / route[0]).read_text(encoding='utf-8')
                self.assertEqual(reference_issues(entry, reference, route), [])
                self.assertTrue(reference_issues(entry.replace('才读', ''), reference, route))
                self.assertTrue(reference_issues(entry, reference.replace('结束标记', ''), route))
                self.assertTrue(reference_issues(entry, '', route))
                self.assertTrue(contract_issues(entry.replace('缺少 `read_file`', '')))
                self.assertTrue(contract_issues(entry.replace('停止依赖', '')))

    def test_missing_safety_or_scope_requirements_are_detected(self):
        source = (ROOT / 'skills/tl-docx/SKILL.md').read_text(encoding='utf-8')
        for fragment in ('仅用宿主提供的 `read_file`', '`execute`', '不猜测映射',
                         '缺少 `read_file`', '停止依赖', '普通业务文件'):
            with self.subTest(fragment=fragment):
                self.assertTrue(contract_issues(source.replace(fragment, '')))
        navigation = (ROOT / 'skills/document-navigation/SKILL.md').read_text(encoding='utf-8')
        for fragment in ('只用宿主 `read_file`', '执行器', '不猜映射', '缺少读取能力', '停止依赖'):
            with self.subTest(skill='document-navigation', fragment=fragment):
                self.assertTrue(contract_issues(navigation.replace(fragment, ''), navigation=True))

    def test_writing_reference_contract_detects_missing_boundaries(self):
        source = (ROOT / 'skills/general-writing/SKILL.md').read_text(encoding='utf-8')
        self.assertEqual(contract_issues(source, writing=True), [])
        for fragment in ('仅用宿主 `read_file`', '准确引用', '续读覆盖', '截断',
                         '不猜映射或改用其他方式', '缺少 `read_file`', '停止依赖', '顶层附件规则'):
            with self.subTest(fragment=fragment):
                self.assertTrue(contract_issues(source.replace(fragment, ''), writing=True))

    def test_workbook_reference_contract_detects_missing_boundaries(self):
        for name in ('tl-xlsx', 'tll-xlsx'):
            source = (ROOT / 'skills' / name / 'SKILL.md').read_text(encoding='utf-8')
            for fragment in ('只用宿主 `read_file`', '真实引用', '覆盖', '工具缺失', '停止依赖操作'):
                with self.subTest(skill=name, fragment=fragment):
                    self.assertTrue(contract_issues(source.replace(fragment, ''), workbook=True))


if __name__ == '__main__':
    unittest.main()
