"""Cross-Skill acceptance of actual CLI stdout and lossless continuation."""
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from tempfile import TemporaryDirectory
import unittest
from xml.sax.saxutils import escape
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 32768
WORD_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
OO_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
TYPES = 'http://schemas.openxmlformats.org/package/2006/content-types'
LONG_TEXT = '起点' + '中"\\🙂' * 10000 + '终点'


def load_fixture(path, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    return fixture


def docx_fixture(path, text):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml', f'<Types xmlns="{TYPES}">'
                        '<Override PartName="/word/document.xml" '
                        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr('_rels/.rels', f'<Relationships xmlns="{PKG_REL}"><Relationship Id="rId1" '
                        f'Type="{OO_REL}/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr('word/document.xml', f'<w:document xmlns:w="{WORD_NS}"><w:body>'
                        '<w:p><w:r><w:t>BEFORE</w:t></w:r></w:p>'
                        f'<w:p><w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'
                        '<w:p><w:r><w:t>AFTER</w:t></w:r></w:p></w:body></w:document>')


class ModelReadBudgetTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix='psl-budget-contract-')
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def command(self, skill, entry, args, stdin=None):
        flags = ['-I', '-B'] if skill.startswith('tl-') else ['-I', '-S', '-B']
        result = subprocess.run([sys.executable, *flags, str(ROOT / 'skills' / skill / 'scripts' / entry), *args],
                                input=stdin, cwd=self.work, capture_output=True, timeout=30, check=False)
        self.assertLessEqual(len(result.stdout), LIMIT)
        return result

    def pages(self, skill, entry, base, parse, initial=()):
        replay = list(initial)
        seen = set()
        for _ in range(100):
            result = self.command(skill, entry, [*base, *replay])
            self.assertIn(result.returncode, (0, 3), (result.stdout[:600], result.stderr))
            value, continuation = parse(result.stdout)
            yield value
            if not continuation:
                return
            key = tuple(continuation)
            self.assertNotIn(key, seen)
            seen.add(key)
            replay = continuation
        self.fail('read did not finish')

    def reject_over_limit(self, skill, entry, base):
        result = self.command(skill, entry, [*base, '--max-output-bytes', '65536'])
        self.assertNotIn(result.returncode, (0, 3))

    def workbook(self, name, cells):
        spec = {'sheets': [{'name': 'Data', 'cells': {key: {'value': value} for key, value in cells.items()}}]}
        code = ('import json, sys; sys.path.insert(0, sys.argv[1]); '
                'from stdlib_xlsx import Workbook; Workbook.create(json.load(sys.stdin)).save(sys.argv[2])')
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(ROOT / 'skills/tl-xlsx/scripts'), name],
                       cwd=self.work, input=json.dumps(spec).encode('utf-8'), check=True, capture_output=True, timeout=20)

    def test_workflow_inspection_budgets_the_whole_multifile_result(self):
        if sys.version_info < (3, 12):
            self.skipTest('table-workflow requires Python 3.12 or newer')
        probe = ("from importlib.util import find_spec; import sys; "
                 "sys.exit(3) if not all(find_spec(name) for name in ('openpyxl', 'pandas')) else print(sys.prefix)")
        interpreter = subprocess.run(
            [sys.executable, '-I', '-B', '-c', probe], capture_output=True, text=True, timeout=20,
        )
        if interpreter.returncode == 3:
            self.skipTest('Workflow requires the TL-XLSX test interpreter with openpyxl and pandas')
        self.assertEqual(interpreter.returncode, 0, interpreter.stderr)
        cells = {f'{column}{row}': '中' * 100 for column in 'ABCDEFGH' for row in range(1, 5)}
        self.workbook('data.xlsx', cells)
        for name in ('copy-a.xlsx', 'copy-b.xlsx'):
            (self.work / name).write_bytes((self.work / 'data.xlsx').read_bytes())
        request = {'files': [{'path': name} for name in ('data.xlsx', 'copy-a.xlsx', 'copy-b.xlsx')]}
        with tempfile.TemporaryDirectory(prefix='tl-xlsx-budget-provider-') as installation:
            provider = Path(installation) / 'tl-xlsx'
            shutil.copytree(ROOT / 'skills/tl-xlsx', provider,
                            ignore=shutil.ignore_patterns('__pycache__', '.venv', 'test'))
            (provider / 'scripts/.venv').symlink_to(Path(interpreter.stdout.strip()).resolve())
            result = self.command('table-workflow', 'table_workflow.py',
                                  ['inspect', '--xlsx-root', str(provider)], json.dumps(request).encode())
        self.assertEqual(result.returncode, 0, result.stderr)
        view = json.loads(result.stdout)
        self.assertTrue(view['projection_truncated'])
        self.assertEqual([item['path'] for item in view['files']], [spec['path'] for spec in request['files']])
        self.assertEqual([item['sheets'][0]['preview_omitted_due_to_budget'] for item in view['files']], [32, 32, 32])

    def test_ofd_cjk_uses_wire_bytes(self):
        fixture = load_fixture('skills/ofd/scripts/test/test_ofd.py', 'ofd_budget_fixture')
        fixture.write_package(self.work / 'report.ofd', fixture.fixture(text=escape(LONG_TEXT)))

        def parse(raw):
            view = json.loads(raw)
            cursor = view.get('next_cursor')
            return view, ['--cursor', cursor] if cursor else None

        chunks = list(self.pages('ofd', 'read_ofd.py', ['report.ofd'], parse))
        self.assertGreater(len(chunks), 1)
        self.assertTrue(chunks[-1]['done'])
        self.assertEqual(''.join(record['text'] for page in chunks for record in page['records']), LONG_TEXT)
        self.reject_over_limit('ofd', 'read_ofd.py', ['report.ofd'])

    def test_dps_oversized_slide_resumes_and_keeps_following_slide(self):
        fixture = load_fixture('skills/dps/scripts/test/dps_fixtures.py', 'dps_budget_fixture')
        (self.work / 'deck.dps').write_bytes(fixture.packed(fixture.xml_parts(LONG_TEXT)))

        def parse(raw):
            view = json.loads(raw)
            cursor = view['next_cursor']
            return view, ['--cursor', cursor] if cursor else None

        pages = list(self.pages('dps', 'dps_cli.py', ['deck.dps'], parse))
        parts = [page['slide_fragment'] for page in pages if 'slide_fragment' in page]
        self.assertGreater(len(parts), 1)
        text = ''.join(part['text'] for part in parts)
        self.assertEqual(json.loads(text)['title'], LONG_TEXT)
        self.assertEqual([page['slides'][0]['title'] for page in pages if page['slides']], ['末页'])
        self.reject_over_limit('dps', 'dps_cli.py', ['deck.dps'])

    def test_wps_oversized_selection_automatically_resumes(self):
        paragraph = 'Quoted " data ' * 3000
        (self.work / 'report.wps').write_bytes(b'{\\rtf1 ' + paragraph.rstrip().encode('ascii') + b'}')

        def parse(raw):
            view = json.loads(raw)
            self.assertEqual(view['coverage'], 'selected_result_json_transport')
            return view, view['next_arguments']

        chunks = list(self.pages('wps', 'read_wps.py', ['report.wps'], parse, ['--paragraph-range', '1:1']))
        self.assertGreater(len(chunks), 1)
        result = json.loads(''.join(chunk['payload_fragment'] for chunk in chunks))
        self.assertEqual([item['text'] for item in result['paragraphs']], [paragraph.rstrip()])
        self.assertEqual([part['start'] for part in chunks], [0, *[part['end'] for part in chunks[:-1]]])
        self.reject_over_limit('wps', 'read_wps.py', ['report.wps'])

    def test_tl_docx_automatic_fragment_and_tail(self):
        available = subprocess.run([sys.executable, '-I', '-B', '-c', 'import docx'], capture_output=True, check=False)
        if available.returncode:
            self.skipTest('CLI requires the declared TL-DOCX dependencies')
        docx_fixture(self.work / 'report.docx', LONG_TEXT)

        def parse(raw):
            view = json.loads(raw)
            return view, view['next_arguments']

        base = ['read', 'report.docx']
        pages = list(self.pages('tl-docx', 'tl_docx.py', base, parse))
        records = [record for page in pages for record in page['records']]
        parts = [record for record in records if record['type'] == 'record_fragment']
        self.assertGreater(len(parts), 1)
        self.assertEqual(json.loads(''.join(part['json_fragment'] for part in parts))['text'], LONG_TEXT)
        self.assertEqual([record['text'] for record in records if record['type'] == 'paragraph'], ['BEFORE', 'AFTER'])
        self.reject_over_limit('tl-docx', 'tl_docx.py', base)
