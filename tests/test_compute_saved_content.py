"""Cross-check compact, streaming and preview reads against producer-independent XML."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import test_compute_phase4 as base
from test_compute_phase10 import workbook


def sample(path, flag):
    """Write phonetics, mixed text runs, literal strings and a saved boolean."""
    workbook(path, {'明细': ([('单位', '业务', '通过', '编号'), ('甲', '乙', 1, '001')], {}, [])})
    with ZipFile(path) as archive:
        parts = {name: archive.read(name).decode() for name in archive.namelist()}
    sheet = 'xl/worksheets/sheet1.xml'
    first = parts[sheet].index('<c r="A2"')
    last = parts[sheet].index('<c r="D2"', first)
    parts[sheet] = (parts[sheet][:first] + '<c r="A2" t="s"><v>0</v></c>'
                    '<c r="B2" t="inlineStr"><is><r><t>银</t></r><t>行</t><r><t>转账</t></r></is></c>'
                    f'<c r="C2" t="b"><v>{flag}</v></c>' + parts[sheet][last:])
    parts['xl/sharedStrings.xml'] = (f'<sst xmlns="{base.MAIN}"><si><r><t>重</t></r><r><t>庆</t></r>'
                                     '<rPh sb="0" eb="2"><t>chongqing</t></rPh></si></sst>')
    rels = 'xl/_rels/workbook.xml.rels'
    parts[rels] = parts[rels].replace('</Relationships>', f'<Relationship Id="ss" Type="{base.REL}/sharedStrings" Target="sharedStrings.xml"/></Relationships>')
    types = '[Content_Types].xml'
    parts[types] = parts[types].replace('</Types>', '<Override PartName="/xl/sharedStrings.xml" '
                                        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/></Types>')
    with ZipFile(path, 'w') as archive:
        for name, data in parts.items():
            archive.writestr(name, data)


def formula_sheet(path, filtered):
    """Build a group, an out-of-span member and a saved filter."""
    rows = [('项目', '收入', '比例', '公式', '区间'), ('甲', 20, 2, 40, 15), ('乙', 30, 3, 90, 20), ('丙', 12, 1, 12, 5)]
    workbook(path, {'明细': (rows, {}, [4] if filtered else [])})
    with ZipFile(path) as book:
        parts = {part: book.read(part).decode() for part in book.namelist()}
    key = 'xl/worksheets/sheet1.xml'
    sheet = parts[key].replace('<c r="D2"><v>', '<c r="D2"><f t="shared" ref="D2:D3" si="7">B2*$C2</f><v>')
    sheet = sheet.replace('<c r="D3"><v>', '<c r="D3"><f t="shared" si="7"/><v>')
    sheet = sheet.replace('<c r="E2"><v>', '<c r="E2"><f t="array" ref="E2:E4">B2:B4-C2:C4</f><v>')
    sheet = sheet.replace('<c r="D4"><v>12</v>', '<c r="D4"><f t="shared" si="7"/>')
    if filtered:
        sheet = sheet.replace('<sheetData>', '<sheetPr filterMode="1"/><sheetData>')
        sheet = sheet.replace('</worksheet>', '<autoFilter ref="A1:E4"><filterColumn colId="0"><filters><filter val="甲"/></filters></filterColumn></autoFilter></worksheet>')
    parts[key] = sheet
    with ZipFile(path, 'w') as book:
        for part, data in parts.items():
            book.writestr(part, data)


class SavedContent(unittest.TestCase):
    """Ensure alternate lexical forms do not corrupt names, labels or IDs."""

    def read(self, path, cli, args, code):
        """Check the original file and machine-readable CLI contract."""
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        proc = subprocess.run([sys.executable, '-I', '-B', str(cli), *args], cwd=path.parent, capture_output=True, check=False, timeout=40)
        self.assertEqual(proc.returncode, code, proc.stdout[:400]+proc.stderr[:400])
        self.assertLessEqual(len(proc.stdout), 32768)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)
        result = json.loads(proc.stdout)
        self.assertEqual(result.get('source_sha256', result.get('sha256')), digest)
        return result

    def test_saved_values(self):
        """Ordinary and explicit streaming reads must agree with a literal expectation."""
        for skill, script, suffix in base.PROVIDERS:
            folder = base.ROOT/'skills'/skill/'scripts'
            for flag, expected in [('true', True), (' false ', False), ('1', True), ('0', False)]:
                with self.subTest(skill=skill, flag=flag), tempfile.TemporaryDirectory() as task:
                    path = Path(task)/('业务.'+suffix)
                    sample(path, flag)
                    args = ['compute', '--preview', path.name, '--sheet', '明细', '--range', 'A1:D2']
                    page = self.read(path, folder/script, args, 0)
                    values = {cell['coordinate']: cell['value'] for cell in page['cells']}
                    self.assertEqual([values[key] for key in ('A2', 'B2', 'D2')], ['重庆', '银行转账', '001'])
                    self.assertIs(values['C2'], expected)
                    if skill == 'et':
                        pages = [self.read(path, folder/script, ['run', path.name], 3)]
                        self.assertTrue(pages[0]['value_read_summary']['metadata_only_partial'])
                    else:
                        pages = [self.read(path, folder/'xlsx_cli.py', ['run', 'read', path.name, *extra], 0)
                                 for extra in ([], ['--streaming', '--sheet', '明细'])]
                    for page in pages:
                        row = next(item['cells'] for item in page['items'] if item.get('row') == 2)
                        self.assertEqual(row, {'A': '重庆', 'B': '银行转账', 'C': expected, 'D': '001'})
                        self.assertIs(row['C'], expected)

    def test_invalid_boolean_stays_a_gap(self):
        """Do not coerce an unknown flag to false or lose the surrounding strings."""
        for skill, script, suffix in base.PROVIDERS:
            with self.subTest(skill=skill), tempfile.TemporaryDirectory() as task:
                path = Path(task)/('异常.'+suffix)
                sample(path, 'yes')
                args = ['compute', '--preview', path.name, '--sheet', '明细', '--range', 'A1:D2']
                page = self.read(path, base.ROOT/'skills'/skill/'scripts'/script, args, 3)
                cells = {item['coordinate']: item for item in page['cells']}
                self.assertEqual(cells['C2']['reason'], 'invalid_boolean')
                self.assertIsNone(cells['C2']['value'])
                self.assertEqual(cells['B2']['value'], '银行转账')
                self.assertEqual(cells['D2']['value'], '001')

    def test_multiple_bad_values_keep_later_content(self):
        """Read through two independent bad scalars without presenting a partial prefix as complete."""
        for skill, script, suffix in base.PROVIDERS:
            with self.subTest(skill=skill), tempfile.TemporaryDirectory() as task:
                path = Path(task)/('损坏.'+suffix)
                workbook(path, {'业务': ([('编号', '金额', '备注', '机构'), ('001', 22, 33, '北京')], {}, [])})
                with ZipFile(path) as archive:
                    parts = {name: archive.read(name) for name in archive.namelist()}
                sheet = 'xl/worksheets/sheet1.xml'
                parts[sheet] = parts[sheet].replace(b'<v>22</v>', b'<v>2\x012</v>').replace(b'<v>33</v>', b'<v>3\x023</v>')
                with ZipFile(path, 'w') as archive:
                    for name, data in parts.items():
                        archive.writestr(name, data)
                folder = base.ROOT/'skills'/skill/'scripts'
                cli, args = (script, ['run', path.name]) if skill == 'et' else ('xlsx_cli.py', ['run', 'read', path.name])
                report = self.read(path, folder/cli, args, 3)
                self.assertTrue(report['omissions_affect_cell_values'])
                row = next(item for item in report['items'] if item.get('row') == 2)
                self.assertEqual(row['cells'], {'A': '001', 'D': '北京'})

    def test_encoded_labels_and_literal_escapes(self):
        """Use protected shared literals, an astral Chinese character and a line break."""
        for skill, script, suffix in base.PROVIDERS:
            with self.subTest(skill=skill), tempfile.TemporaryDirectory() as task:
                path = Path(task)/('转义.'+suffix)
                sample(path, '1')
                with ZipFile(path) as archive:
                    parts = {name: archive.read(name).decode() for name in archive.namelist()}
                key = 'xl/sharedStrings.xml'
                parts[key] = parts[key].replace('重', '_x91CD_').replace('庆', '_x5E86__x005F_x0041_')
                key = 'xl/worksheets/sheet1.xml'
                parts[key] = parts[key].replace('银', '_xD840__xDC00_').replace('转账', '_x000D_转账')
                with ZipFile(path, 'w') as archive:
                    for name, data in parts.items():
                        archive.writestr(name, data)
                folder = base.ROOT/'skills'/skill/'scripts'
                preview = self.read(path, folder/script, ['compute', '--preview', path.name, '--sheet', '明细', '--range', 'A1:D2'], 0)
                values = {item['coordinate']: item['value'] for item in preview['cells']}
                self.assertEqual((values['A2'], values['B2']), ('重庆_x0041_', '𠀀行\r转账'))
                if skill == 'et':
                    pages = [self.read(path, folder/script, ['run', path.name], 3)]
                else:
                    pages = [self.read(path, folder/'xlsx_cli.py', ['run', 'read', path.name, *extra], 0)
                             for extra in ([], ['--streaming', '--sheet', '明细'])]
                for page in pages:
                    row = next(item['cells'] for item in page['items'] if item.get('row') == 2)
                    self.assertEqual((row['A'], row['B']), ('重庆_x0041_', '𠀀行\r转账'))

    def test_nested_column_groups(self):
        """Keep the top-level years when every subgroup has its own merged label."""
        for skill, script, suffix in base.PROVIDERS:
            with self.subTest(skill=skill), tempfile.TemporaryDirectory() as task:
                path = Path(task)/('分行日报.'+suffix)
                rows = [('本年', None, None, None, '上年', None, None, None),
                        ('收入', None, '支出', None)*2, ('金额', '笔数')*4, (21, 3, 10, 2, 16, 4, 11, 3)]
                workbook(path, {'明细': (rows, {}, [])})
                with ZipFile(path) as archive:
                    parts = {name: archive.read(name).decode() for name in archive.namelist()}
                key = 'xl/worksheets/sheet1.xml'
                spans = ''.join(f'<mergeCell ref="{ref}"/>' for ref in ['A1:D1', 'E1:H1', 'A2:B2', 'C2:D2', 'E2:F2', 'G2:H2'])
                parts[key] = parts[key].replace('</worksheet>', f'<mergeCells count="6">{spans}</mergeCells></worksheet>')
                with ZipFile(path, 'w') as archive:
                    for name, data in parts.items():
                        archive.writestr(name, data)
                page = self.read(path, base.ROOT/'skills'/skill/'scripts'/script, ['compute', '--probe', path.name], 0)
                self.assertTrue(page['review_required'])
                self.assertFalse(page['safe_for_automatic_handoff'])
                candidate = page['candidates'][0]
                self.assertEqual(candidate['header_rows'], '1:3')
                self.assertEqual(candidate['first_data_row'], 4)
                self.assertEqual(candidate['columns'], [f'{year} / {group} / {field}' for year in ('本年', '上年')
                                                        for group in ('收入', '支出') for field in ('金额', '笔数')])

                cli = base.ROOT/'skills'/skill/'scripts'/script
                report = self.read(path, cli, ['compute', '--regions', path.name], 0)
                self.assertEqual(report['regions'][0]['header_rows'], '1:3')
                self.assertEqual(report['regions'][0]['columns'], candidate['columns'])
                selection = dict(range='A1:H4', marker=candidate['columns'][1], column='本年 / 收入 / 金额')
                plan = dict(file=path.name, sha256=page['sha256'], sheet='明细', regions=[selection])
                (path.parent/'plan.json').write_text(json.dumps(plan), encoding='utf-8')
                result = self.read(path, cli, ['compute', '--batch', 'plan.json'], 0)
                self.assertEqual(result['regions'][0]['sum'], '21')

    def test_formula_groups_and_saved_filters(self):
        """Preserve caches, separate derived references and expose only filter evidence."""
        for skill, script, suffix in base.PROVIDERS:
            with self.subTest(skill=skill), tempfile.TemporaryDirectory() as task:
                path = Path(task)/('账表.'+suffix)
                folder = base.ROOT/'skills'/skill/'scripts'
                cli = folder/(script if skill == 'et' else 'xlsx_cli.py')
                args = ['run', path.name] if skill == 'et' else ['run', 'read', path.name]
                for filtered in [False, True]:
                    formula_sheet(path, filtered)
                    page = self.read(path, cli, args, 3 if skill == 'et' else 0)
                    rows = {r['row']: r['cells'] for r in page['items'] if r['kind'] == 'row'}
                    self.assertEqual(rows[2]['E']['formula_meta']['group'], dict(kind='array', status='array_source', range='E2:E4'))
                    group = rows[3]['D']['formula_meta']['group']
                    self.assertEqual((group['source'], group['range']), ('D2', 'D2:D3'))
                    self.assertEqual((rows[3]['D']['v'], rows[3]['D']['cache']), ('90', 'unverified'))
                    self.assertFalse(rows[3]['D'].get('f'))
                    self.assertEqual(rows[4]['D']['cache'], 'missing')
                    self.assertEqual(rows[4]['D']['formula_meta']['group']['status'], 'unresolved')
                    if not filtered:
                        self.assertEqual(group['derived_text'], 'B3*$C3')
                        continue
                    meta = next(item['data'] for item in page['items'] if item['kind'] == 'worksheet')
                    self.assertEqual(meta['hidden_rows'], ['4'])
                    self.assertEqual(meta['hidden_cause'], 'not_determined_from_saved_flags')
                    info = meta['filter_info']
                    self.assertTrue(info['saved_filter_mode'])
                    self.assertEqual((info['range'], info['criteria_types']), ('A1:E4', ['filters']))
                    self.assertFalse(info['conditions_evaluated'])
                    visible = self.read(path, cli, args+['--visible-only'], 3 if skill == 'et' else 0)
                    self.assertNotIn(4, [item.get('row') for item in visible['items']])
