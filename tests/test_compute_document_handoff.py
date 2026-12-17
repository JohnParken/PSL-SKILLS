"""Run packaged public compute and document commands on an isolated task."""
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from docx.shared import Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PACKAGE_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
CONTENT_TYPE = 'http://schemas.openxmlformats.org/package/2006/content-types'
SHEET_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml'
BOOK_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'


def workbook(path):
    """Build an independent minimal workbook accepted by both format readers."""
    parts = {
        '[Content_Types].xml': (f'<Types xmlns="{CONTENT_TYPE}"><Override PartName="/xl/workbook.xml" ContentType="{BOOK_TYPE}"/>'
                                f'<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{SHEET_TYPE}"/></Types>'),
        '_rels/.rels': (f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" Type="{REL}/officeDocument" '
                       'Target="xl/workbook.xml"/></Relationships>'),
        'xl/workbook.xml': (f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><workbookPr date1904="0"/>'
                            '<sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>'),
        'xl/_rels/workbook.xml.rels': (f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" Type="{REL}/worksheet" '
                                      'Target="worksheets/sheet1.xml"/></Relationships>'),
        'xl/worksheets/sheet1.xml': (f'<worksheet xmlns="{MAIN}"><sheetData>'
                                     '<row r="1"><c r="A1" t="inlineStr"><is><t>Code</t></is></c>'
                                     '<c r="B1" t="inlineStr"><is><t>Amount</t></is></c></row>'
                                     '<row r="2"><c r="A2" t="inlineStr"><is><t>001</t></is></c>'
                                     '<c r="B2"><f>1/10</f><v>0.10</v></c></row>'
                                     '<row r="3"><c r="A3" t="inlineStr"><is><t>001</t></is></c><c r="B3"><v>0.20</v></c></row>'
                                     '</sheetData></worksheet>'),
    }
    with ZipFile(path, 'w') as archive:
        for name, contents in parts.items():
            archive.writestr(name, contents)


class TestComputeDocumentHandoff(unittest.TestCase):
    """Verify provider/consumer interoperability and preserved originals."""

    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='compute-document-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.sandbox = Path(cls.temporary.name)
        packager_spec = spec_from_file_location('compute_package_builder', ROOT / 'tools/package_skills.py')
        packager = module_from_spec(packager_spec)
        packager_spec.loader.exec_module(packager)
        for skill in ('et', 'tll-xlsx', 'tl-docx', 'wps'):
            archive_path = cls.sandbox / (skill + '.zip')
            packager.build_package(ROOT / 'skills' / skill, archive_path)
            with ZipFile(archive_path) as archive:
                archive.extractall(cls.sandbox / 'install')

    def run_command(self, skill, script, *args, payload=None, expected=0):
        flags = ['-I', '-S', '-B'] if skill == 'wps' else ['-I', '-B']
        entry = self.sandbox / 'install' / skill / 'scripts' / script
        env = {**os.environ, 'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [
            {'name': 'questionId', 'value': 'compute-document-handoff'}]})}
        run = subprocess.run([sys.executable, *flags, str(entry), *args], cwd=self.task, env=env,
                             input=None if payload is None else json.dumps(payload), text=True, capture_output=True,
                             timeout=40, check=False)
        self.assertEqual(run.returncode, expected, run.stdout + run.stderr)
        if expected == 1 and not run.stdout.strip():
            self.assertTrue(run.stderr.strip())
            return {'stderr': run.stderr}
        return json.loads(run.stdout)

    def setUp(self):
        task = tempfile.TemporaryDirectory(dir=self.sandbox)
        self.addCleanup(task.cleanup)
        self.task = Path(task.name)

    def templates(self):
        doc = Document()
        doc.add_paragraph('Template paragraph')
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = 'Code'
        table.cell(0, 1).text = 'Amount'
        table.cell(1, 0).text = '001'
        run = table.cell(1, 1).paragraphs[0].add_run('old')
        run.bold = True
        run.font.size = Pt(14)
        run.font.color.rgb = RGBColor.from_string('112233')
        doc.save(self.task / 'template.docx')
        self.run_command('wps', 'run_wps_task.py', 'create', 'template.wps', '--ai-notice', payload={
            'theme': 'official', 'blocks': [
                {'type': 'paragraph', 'text': 'Template paragraph'},
                {'type': 'table', 'rows': [['Code', 'Amount'], ['001', 'old']]},
            ],
        })

    def test_et_and_xlsx_to_docx_and_wps(self):
        self.templates()
        originals = {name: (self.task / name).read_bytes() for name in ('template.docx', 'template.wps')}
        for skill, script, fmt in (('et', 'et_cli.py', 'et'), ('tll-xlsx', 'run_xlsx_task.py', 'xlsx')):
            with self.subTest(provider=skill):
                workbook(self.task / ('fact.' + fmt))
                query = {'schema_version': 'tabular_compute_v1', 'from': 'detail',
                         'sources': {'detail': {'file': 'fact.' + fmt, 'sheet': 'Data', 'range': 'A1:B3', 'header_rows': 1}},
                         'group_by': ['Code'], 'aggregates': {'total': {'op': 'sum', 'column': 'Amount'}},
                         'formats': {'total': {'decimals': 2}}, 'output': {'layout': 'keyed', 'key_by': ['Code']}}
                result = self.run_command(skill, script, 'compute', '--output-temp', 'values.json', payload=query)
                raw = (self.task / 'values.json').read_bytes()
                self.assertEqual(result['sha256'], hashlib.sha256(raw).hexdigest())
                evidence = json.loads(raw)['sources']['detail']
                self.assertEqual(evidence['formula_caches_used'], 1)
                self.assertEqual(evidence['unavailable'], {})
                if skill == 'et':
                    self.assertEqual(evidence['source_status'], 'partial')
                action = {'type': 'fill_table_by_key', 'table_index': 0, 'header_rows': [0],
                          'row_key_columns': {'Code': ['Code']}, 'columns': [{'header': ['Amount'], 'metric': 'total', 'use': 'display'}],
                          'result_file': result['result_file'], 'expected_result_sha256': result['sha256']}
                self.assertFalse(result['safe_for_automatic_handoff'])
                self.assertIn('formula_cache_freshness_unverified', result['review_reasons'])
                for consumer, entry, args, target in (
                        ('tl-docx', 'tl_docx.py', ('edit', 'template.docx'), 'cached.docx'),
                        ('wps', 'run_wps_edit.py', ('batch', 'template.wps'), 'cached.wps')):
                    failure = self.run_command(consumer, entry, *args, target, '--ai-notice', payload={'operations': [action]}, expected=1)
                    self.assertIn('review required', json.dumps(failure))
                    self.assertFalse((self.task / target).exists())
                self.run_command(skill, script, 'compute', '--cleanup', result['cleanup_manifest'])
                # Check the successful path separately on independently supplied literal values.
                original = self.task / ('fact.' + fmt)
                literal = self.task / ('literal.' + fmt)
                with ZipFile(original) as source, ZipFile(literal, 'w') as target_book:
                    for member in source.namelist():
                        target_book.writestr(member, source.read(member).replace(b'<f>1/10</f>', b''))
                query['sources']['detail']['file'] = literal.name
                result = self.run_command(skill, script, 'compute', '--output-temp', 'values.json', payload=query)
                self.assertTrue(result['safe_for_automatic_handoff'])
                action['expected_result_sha256'] = result['sha256']
                docx_name, wps_name = f'{skill}.docx', f'{skill}.wps'
                self.run_command('tl-docx', 'tl_docx.py', 'read', 'template.docx', '--tables-only', '--table-index', '0')
                wps_template = self.run_command('wps', 'read_wps.py', 'template.wps', '--tables-only', '--table-index', '0', expected=3)
                self.assertEqual(wps_template['status'], 'partial')
                doc_out = self.run_command('tl-docx', 'tl_docx.py', 'edit', 'template.docx', docx_name,
                                           '--exact-name', '--ai-notice', payload={'operations': [action]})
                self.assertTrue(doc_out['ai_notice_verified'])
                self.assertTrue(doc_out['archive_verified'])
                candidate = Document(self.task / docx_name)
                self.assertEqual([p.text for p in candidate.paragraphs], ['Template paragraph'])
                footer, = candidate.sections[0].footer.paragraphs
                self.assertEqual(footer.text, '本内容由AI生成，仅供参考。')
                self.assertEqual(candidate.tables[0].cell(1, 0).text, '001')
                wanted = candidate.tables[0].cell(1, 1).paragraphs[0].runs[0]
                self.assertEqual(wanted.text, '0.30')
                self.assertTrue(wanted.bold)
                self.assertEqual(wanted.font.size, Pt(14))
                self.assertEqual(str(wanted.font.color.rgb), '112233')
                wps_out = self.run_command('wps', 'run_wps_edit.py', 'batch', 'template.wps', wps_name,
                                           '--ai-notice', payload={'operations': [action]})
                self.assertTrue(wps_out['ai_notice_verified'])
                self.assertTrue(wps_out['archive_verified'])
                wps_view = self.run_command('wps', 'read_wps.py', wps_name, '--tables-only', '--table-index', '0', expected=3)
                rendered = json.dumps(wps_view, ensure_ascii=False)
                self.assertIn('0.30', rendered)
                self.assertIn('001', rendered)
                self.assertNotIn('"old"', rendered)
                for name, original in originals.items():
                    self.assertEqual((self.task / name).read_bytes(), original)
                cleanup = self.run_command(skill, script, 'compute', '--cleanup', result['cleanup_manifest'])
                self.assertTrue(cleanup['cleanup_complete'])
                self.assertFalse((self.task / 'values.json').exists())

    def test_required_blank_blocks_automatic_handoff(self):
        """A balanced sum may still be unfit to publish or fill into the three consumers."""
        self.templates()
        for skill, script, name in (('et', 'et_cli.py', 'facts.et'), ('tll-xlsx', 'run_xlsx_task.py', 'facts.xlsx')):
            with self.subTest(skill=skill):
                query = self.create_detail(name, size=2)
                path = self.task / name
                with ZipFile(path) as archive:
                    parts = {entry: archive.read(entry) for entry in archive.namelist()}
                key = 'xl/worksheets/sheet1.xml'
                parts[key] = parts[key].replace(b'<v>0.25</v>', b'')
                with ZipFile(path, 'w') as archive:
                    for entry, content in parts.items():
                        archive.writestr(entry, content)
                query.update(quality={'required_fields': ['Amount']}, output={'layout': 'keyed', 'key_by': ['Code']})
                result = self.run_command(skill, script, 'compute', '--output-temp', f'{skill}-review.json', payload=query)
                self.assertEqual(result['reconciliation_status'], 'balanced')
                self.assertTrue(result['review_required'])
                self.assertFalse(result['safe_for_automatic_handoff'])
                action = {'type': 'fill_table_by_key', 'table_index': 0, 'header_rows': [0], 'row_key_columns': {'Code': ['Code']},
                          'columns': [{'header': ['Amount'], 'metric': 'total', 'use': 'display'}],
                          'result_file': result['result_file'], 'expected_result_sha256': result['sha256']}
                for consumer, entry, args, target in (
                        ('tl-docx', 'tl_docx.py', ('edit', 'template.docx'), 'blocked.docx'),
                        ('wps', 'run_wps_edit.py', ('batch', 'template.wps'), 'blocked.wps')):
                    failure = self.run_command(consumer, entry, *args, target, '--ai-notice', payload={'operations': [action]}, expected=1)
                    self.assertIn('review required', json.dumps(failure))
                    self.assertFalse((self.task / target).exists())
                failure = self.run_command('tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--from-compute', f'{skill}-review.json',
                                           '--expected-sha256', result['sha256'], '--output', 'blocked.xlsx', expected=1)
                self.assertIn('review required', json.dumps(failure))
                self.assertFalse((self.task / 'blocked.xlsx').exists())
                self.run_command(skill, script, 'compute', '--cleanup', result['cleanup_manifest'])

    def create_detail(self, name, *, size=6, damaged=False, incomplete=False, broken_strings=False):
        """Store two independent sheets, including one intentionally broken XML body."""
        path = self.task / name
        workbook(path)
        with ZipFile(path) as archive:
            parts = {part: archive.read(part) for part in archive.namelist()}
        parts['xl/workbook.xml'] = parts['xl/workbook.xml'].replace(
            b'</sheets>', b'<sheet name="Broken" sheetId="2" r:id="rId2"/></sheets>')
        parts['xl/_rels/workbook.xml.rels'] = parts['xl/_rels/workbook.xml.rels'].replace(
            b'</Relationships>', f'<Relationship Id="rId2" Type="{REL}/worksheet" Target="worksheets/sheet2.xml"/></Relationships>'.encode())
        parts['xl/worksheets/sheet2.xml'] = b'<worksheet><sheetData>malformed'
        if broken_strings:
            parts['xl/_rels/workbook.xml.rels'] = parts['xl/_rels/workbook.xml.rels'].replace(
                b'</Relationships>', f'<Relationship Id="rId3" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/></Relationships>'.encode())
            parts['xl/sharedStrings.xml'] = f'<sst xmlns="{MAIN}"><si><t>untrusted</t></si>'.encode()
        header = parts.pop('xl/worksheets/sheet1.xml').split(b'<row r="2">')[0]
        with ZipFile(path, 'w', compression=ZIP_DEFLATED) as archive:
            for part, data in parts.items():
                archive.writestr(part, data)
            with archive.open('xl/worksheets/sheet1.xml', 'w') as sheet:
                sheet.write(header)
                for number in range(2, size+2):
                    if damaged and number == 4:
                        continue
                    code = '001' if number % 2 == 0 else '002'
                    amount = '<v>0.10</v>' if number % 2 == 0 else '<v>0.25</v>'
                    if damaged and number == 3:
                        amount = '<f>1+2</f>'
                    key = 't="s"><v>0</v>' if broken_strings and number == 3 else f't="inlineStr"><is><t>{code}</t></is>'
                    sheet.write((f'<row r="{number}"><c r="A{number}" {key}</c>'
                                 f'<c r="B{number}">{amount}</c></row>').encode())
                if not incomplete:
                    sheet.write(b'</sheetData></worksheet>')
        return {'schema_version': 'tabular_compute_v1', 'from': 'detail',
                'sources': {'detail': {'file': name, 'sheet': 'Data', 'range': f'A1:B{size+1}', 'header_rows': 1}},
                'group_by': ['Code'], 'aggregates': {'total': {'op': 'sum', 'column': 'Amount'},
                                                     'mean': {'op': 'mean', 'column': 'Amount'},
                                                     'rows': {'op': 'count'}, 'valid': {'op': 'count', 'column': 'Amount'}}}

    def test_large_stream_exact_controls_and_top_n(self):
        """Exceed 200000 positions with real rows and reconcile before trimming groups."""
        for skill, script, name in (('et', 'et_cli.py', 'facts.et'), ('tll-xlsx', 'run_xlsx_task.py', 'facts.xlsx')):
            with self.subTest(skill=skill):
                query = self.create_detail(name, size=100003)
                original = hashlib.sha256((self.task / name).read_bytes()).hexdigest()
                query['top_n'] = {'metric': 'total', 'n': 1}
                query['aggregates']['positive'] = {'op': 'sum', 'column': 'Amount', 'where': {'op': 'gt', 'column': 'Amount', 'value': 0}}
                result = self.run_command(skill, script, 'compute', payload=query)
                self.assertEqual(result['sources']['detail']['execution'], 'streaming')
                self.assertEqual(result['business_quality']['physical_rows'], 100003)
                self.assertEqual(result['reconciliation']['groups_checked'], 2)
                self.assertEqual(result['reconciliation']['control_totals'], {'total': '17500.45', 'positive': '17500.45', 'rows': 100003, 'valid': 100003})
                self.assertEqual(len(result['groups']), 1)
                self.assertEqual(result['groups'][0]['key']['Code'], '002')
                self.assertEqual(result['groups'][0]['values']['mean']['raw'], '0.25')
                self.assertEqual(original, hashlib.sha256((self.task / name).read_bytes()).hexdigest())

    def test_stream_isolation_and_incomplete_source(self):
        """Compare the two engines, reject bad XML, and separate blank and unknown rows."""
        for skill, script, name in (('et', 'et_cli.py', 'facts.et'), ('tll-xlsx', 'run_xlsx_task.py', 'facts.xlsx')):
            with self.subTest(skill=skill):
                query = self.create_detail(name)
                normal = self.run_command(skill, script, 'compute', payload=query)
                streamed = self.run_command(skill, script, 'compute', payload=dict(query, streaming=True))
                self.assertEqual(normal['groups'], streamed['groups'])
                self.assertEqual(normal['reconciliation'], streamed['reconciliation'])
                query = self.create_detail(name, damaged=True)
                query.update(streaming=True, where={'column': 'Amount', 'op': 'not_blank'})
                result = self.run_command(skill, script, 'compute', payload=query, expected=3)
                self.assertEqual(result['reconciliation']['status'], 'unverified')
                self.assertEqual(result['sources']['detail']['absent_rows'], 1)
                self.assertEqual(result['business_quality']['filter_unknown_rows'], 1)
                self.assertEqual(result['matched_rows'], 4)
                self.assertEqual(result['reconciliation']['control_totals']['total'], '0.70')
                query = self.create_detail(name, size=5000, incomplete=True)
                error = self.run_command(skill, script, 'compute', '--output-temp', 'bad.json', payload=dict(query, streaming=True), expected=1)
                self.assertEqual(error['status'], 'error')
                self.assertFalse((self.task / 'bad.json').exists())

    def test_broken_strings_only_block_dependent_groups(self):
        """Discard partial shared text while preserving independent numeric columns."""
        for skill, script, name in (('et', 'et_cli.py', 'facts.et'), ('tll-xlsx', 'run_xlsx_task.py', 'facts.xlsx')):
            with self.subTest(skill=skill):
                query = self.create_detail(name, broken_strings=True)
                query['streaming'] = True
                result = self.run_command(skill, script, 'compute', payload=query, expected=3)
                self.assertEqual(result['business_quality']['group_unknown_rows'], 1)
                self.assertEqual(result['reconciliation']['status'], 'unverified')
                self.assertEqual(result['matched_rows'], 5)
                query.pop('group_by')
                result = self.run_command(skill, script, 'compute', payload=query)
                self.assertEqual(result['reconciliation']['control_totals']['total'], '1.05')
                self.assertTrue(result['sources']['detail']['unreadable_shared_strings'])
                self.assertEqual(result['sources']['detail']['gap_examples'][0]['cell'], 'A3')

    def test_uneven_batches_and_unsupported_measure(self):
        """The last short block must use its operand count, even without group keys."""
        for skill, script, name in (('et', 'et_cli.py', 'facts.et'), ('tll-xlsx', 'run_xlsx_task.py', 'facts.xlsx')):
            with self.subTest(skill=skill):
                query = self.create_detail(name, size=4097)
                query.pop('group_by')
                query['aggregates'].update(low={'op': 'min', 'column': 'Amount'}, high={'op': 'max', 'column': 'Amount'})
                query['quality'] = {'business_key': ['Code'], 'required_fields': ['Amount']}
                normal = self.run_command(skill, script, 'compute', payload=query)
                query['streaming'] = True
                result = self.run_command(skill, script, 'compute', payload=query)
                self.assertEqual(result['groups'], normal['groups'])
                self.assertEqual(result['business_quality']['key_valid_rows'], 4097)
                self.assertEqual(result['business_quality']['required_valid_rows'], 4097)
                self.assertEqual(result['reconciliation']['control_totals']['total'], '716.90')
                query['aggregates']['unique'] = {'op': 'count_distinct', 'column': 'Code'}
                distinct = self.run_command(skill, script, 'compute', payload=query)
                self.assertEqual(distinct['groups'][0]['values']['unique']['raw'], 2)
                query['aggregates']['median'] = {'op': 'median', 'column': 'Amount'}
                error = self.run_command(skill, script, 'compute', payload=query, expected=1)
                self.assertIn('Streaming supports', error['error'])

    def test_merged_headers_and_cross_block_distinct(self):
        """Each group retains independent typed keys across blocks, even for inherited rows."""
        for skill, script, name in (('et', 'et_cli.py', 'facts.et'), ('tll-xlsx', 'run_xlsx_task.py', 'facts.xlsx')):
            with self.subTest(skill=skill):
                query = self.create_detail(name, size=1)
                path = self.task / name
                with ZipFile(path) as archive:
                    parts = {part: archive.read(part) for part in archive.namelist()}
                rows = ['<row r="1"><c r="A1" t="str"><v>部门</v></c><c r="B1" t="str"><v>贷款</v></c></row>',
                        '<row r="2"><c r="B2" t="str"><v>金额</v></c><c r="C2" t="str"><v>客户</v></c></row>']
                for row in range(3, 3007):
                    anchor = {3: '甲', 3005: '乙'}.get(row)
                    first = f'<c r="A{row}" t="str"><v>{anchor}</v></c>' if anchor else ''
                    key = '001' if row%2 else '1'
                    rows.append(f'<row r="{row}">{first}<c r="B{row}"><v>1</v></c><c r="C{row}" t="str"><v>{key}</v></c></row>')
                merges = ''.join(f'<mergeCell ref="{ref}"/>' for ref in ('A1:A2', 'B1:C1', 'A3:A3004', 'A3005:A3006'))
                body = f'<worksheet xmlns="{MAIN}"><sheetData>{"".join(rows)}</sheetData><mergeCells count="4">{merges}</mergeCells></worksheet>'
                parts['xl/worksheets/sheet1.xml'] = body.encode()
                with ZipFile(path, 'w', compression=ZIP_DEFLATED) as archive:
                    for part, data in parts.items():
                        archive.writestr(part, data)
                source = query['sources']['detail']
                source.update(header_rows='1:2', range='A1:C3006', fill_merged=['部门'])
                query.update(streaming=True, group_by=['部门'], aggregates={'客户数': {'op': 'count_distinct', 'column': '贷款 / 客户'},
                                                                        '合计': {'op': 'sum', 'column': '贷款 / 金额'}})
                result = self.run_command(skill, script, 'compute', payload=query)
                self.assertEqual(result['sources']['detail']['inherited_cells'], 3002)
                self.assertEqual([(r['values']['客户数']['raw'], r['values']['合计']['raw']) for r in result['groups']], [(2, '3002'), (2, '2')])
                query.pop('group_by')
                result = self.run_command(skill, script, 'compute', payload=query)
                self.assertEqual(result['groups'][0]['values']['客户数']['raw'], 2)
                source['range'] = 'A1:C3000'
                error = self.run_command(skill, script, 'compute', payload=query, expected=1)
                self.assertIn('Clipped merge', error['error'])

    def test_packaged_compute_components_match(self):
        source = self.sandbox / 'install' / 'tll-xlsx' / 'scripts'
        packaged = self.sandbox / 'install' / 'et'
        provenance = json.loads((packaged / 'references/compute-upstream.json').read_text())
        for name, info in provenance['files'].items():
            self.assertEqual(hashlib.sha256((packaged / 'scripts' / name).read_bytes()).hexdigest(), info['sha256'])
            self.assertEqual(hashlib.sha256((ROOT / info['source']).read_bytes()).hexdigest(), info['sha256'])
        for dest in ('et', 'tl-docx', 'wps'):
            target = self.sandbox / 'install' / dest / 'scripts'
            names = ('tabular_result_input.py',) if dest != 'et' else (
                'tabular_result_input.py', 'tabular_compute.py', 'tabular_compute_query.py', 'tabular_compute_result.py')
            for name in names:
                self.assertEqual((source / name).read_bytes(), (target / name).read_bytes())


if __name__ == '__main__':
    unittest.main()
