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
from zipfile import ZipFile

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
