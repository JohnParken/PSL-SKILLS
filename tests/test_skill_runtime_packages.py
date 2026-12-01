"""Repository-only acceptance of independently built runtime packages.

Run with Python >=3.12.11 / Expat >=2.6, -I -S -B, as a non-root user.
Every runtime is extracted separately, chmod read-only, and invoked from a fresh
outside task directory with an empty PATH. Runtime Python is never transformed.
Synthetic fixtures are not real WPS/ET samples or desktop visual acceptance.
The printed platform is the only tested platform; Linux/Windows, client rendering,
network isolation at OS level and host/model delivery are not certified here.
"""
import hashlib
from base64 import b64decode
from copy import copy
import importlib.util
import json
import os
from io import BytesIO
from pathlib import Path
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import sysconfig
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree
import xml.parsers.expat as expat
import zipfile

ROOT = Path(__file__).resolve().parents[1]
NAMES = ('bank-writing', 'document-navigation', 'docx', 'dps', 'et', 'ofd', 'pptx',
         'skill-development-standards', 'table-workflow', 'tl-docx', 'tl-pdf', 'tl-xlsx', 'tll-xlsx', 'wps', 'xlsx')


# A Python audit guard makes accidental repository reads and sibling-package
# imports fail in each directly tested runtime. This is not an OS security
# sandbox and is not inherited by workflow's explicitly addressed subprocesses.
RUNTIME_GUARD = """import json, os, runpy, sys
entry, denied_json, allowed_json = sys.argv[1:4]
denied = json.loads(denied_json)
allowed = json.loads(allowed_json)
sys.argv = [entry] + sys.argv[4:]
def audit(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes, os.PathLike)):
        path = os.path.realpath(os.fsdecode(args[0]))
        if not any(path == root or path.startswith(root + os.sep) for root in allowed):
            if any(path == root or path.startswith(root + os.sep) for root in denied):
                raise PermissionError('Independent runtime attempted undeclared source/package access: ' + path)
sys.addaudithook(audit)
runpy.run_path(entry, run_name='__main__')
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprints(root):
    # Private installation fonts must not be inspected or redistributed.
    return {p.relative_to(root).as_posix(): digest(p.read_bytes())
            for p in root.rglob('*') if p.is_file()
            and ('user_fonts' not in p.parts or p.name == 'NOTICE.txt') and '__pycache__' not in p.parts}


def builder():
    spec = importlib.util.spec_from_file_location('all_runtime_packager', ROOT / 'tools/package_skills.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SkillRuntimePackages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.version_info < (3, 12, 11) or expat.version_info < (2, 6, 0):
            raise RuntimeError('Acceptance requires Python >=3.12.11 and Expat >=2.6; not a skipped pass')
        if hasattr(os, 'geteuid') and os.geteuid() == 0:
            raise RuntimeError('Actual read-only enforcement requires a non-root user')
        print(json.dumps({'platform': sys.platform, 'python': ".".join(map(str, sys.version_info[:3])),
                          'expat': expat.EXPAT_VERSION, 'fixtures': 'synthetic only',
                          'not_verified': ['other operating systems', 'Office/WPS rendering', 'real native ET',
                                           'OS-level network/read sandbox', 'host/model result delivery']}, ensure_ascii=False))
        cls.temp = tempfile.TemporaryDirectory(prefix='all-skills-runtime-')
        cls.root = Path(cls.temp.name)
        cls.installs = {}
        cls.before = {}
        cls.sources = {}
        cls.archives = {}
        cls.packager = builder()
        for number, name in enumerate(NAMES):
            source = ROOT / 'skills' / name
            cls.sources[name] = fingerprints(source)
            archive = cls.root / (name + '.zip')
            cls.packager.build_package(source, archive)
            cls.archives[archive] = digest(archive.read_bytes())
            installation = cls.root / ('isolated-install-' + str(number))
            with zipfile.ZipFile(archive) as package:
                package.extractall(installation)
            skill = installation / name
            cls.installs[name] = skill
            cls.before[name] = fingerprints(skill)
            for path in installation.rglob('*'):
                path.chmod(0o555 if path.is_dir() else 0o444)
            installation.chmod(0o555)

    @classmethod
    def tearDownClass(cls):
        try:
            for name, installed in cls.installs.items():
                if fingerprints(installed) != cls.before[name]:
                    raise AssertionError('Runtime modified: ' + name)
                if fingerprints(ROOT / 'skills' / name) != cls.sources[name]:
                    raise AssertionError('Source changed while tests ran: ' + name)
            for archive, initial in cls.archives.items():
                if digest(archive.read_bytes()) != initial:
                    raise AssertionError('Archive changed: ' + archive.name)
        finally:
            for path in cls.root.rglob('*'):
                path.chmod(0o755 if path.is_dir() else 0o644)
            cls.temp.cleanup()

    def setUp(self):
        self.task = tempfile.TemporaryDirectory(prefix='task-', dir=self.root)
        self.addCleanup(self.task.cleanup)
        self.work = Path(self.task.name)
        self.env = {'PATH': '', 'HOME': str(self.work), 'TMPDIR': str(self.work),
                    'DOCX_DEBUG_ROUTER_CONFIG': '0', 'PYTHONIOENCODING': 'utf-8',
                    'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [{'name': 'questionId', 'value': 'package-test'}]})}

    def invoke(self, name, script, *args, payload=None, expected=0, site_packages=False, interpreter=None):
        allowed = {name}
        if name == 'table-workflow':
            allowed.update(('xlsx', 'tl-xlsx', 'tll-xlsx', 'et'))
        if name == 'skill-development-standards':
            allowed.update(NAMES)
        denied = [str(ROOT.resolve())] + [str(path.resolve()) for key, path in self.installs.items() if key not in allowed]
        allowed_paths = []
        if site_packages:
            allowed_paths = [os.path.realpath(p) for p in (sysconfig.get_path('purelib'), sysconfig.get_path('platlib'), sys.prefix) if p]
        flags = ['-I', '-B'] if site_packages else ['-I', '-S', '-B']
        result = subprocess.run([interpreter or sys.executable, *flags, '-c', RUNTIME_GUARD,
                                 str(self.installs[name] / 'scripts' / script), json.dumps(denied),
                                 json.dumps(allowed_paths), *map(str, args)], cwd=self.work, env=self.env, text=True,
                                input=None if payload is None else json.dumps(payload, ensure_ascii=False),
                                capture_output=True, timeout=90)
        self.assertIn(result.returncode, expected if isinstance(expected, tuple) else (expected,),
                      f'{name}/{script}: exit={result.returncode}\nstdout={result.stdout}\nstderr={result.stderr}')
        return result

    def write_json(self, name, value):
        (self.work / name).write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')

    def workbook(self, output='source.xlsx'):
        spec = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': '机构'}, 'B1': {'value': '金额'},
                'A2': {'value': '000123'}, 'B2': {'value': 12}, 'A3': {'value': '乙'}, 'B3': {'value': 8}}}]}
        self.write_json('spec.json', spec)
        self.invoke('xlsx', 'xlsx_cli.py', 'run', 'create', 'spec.json', output)
        return spec

    def test_all_packages_exact_untransformed_and_readonly(self):
        for name, skill in self.installs.items():
            with self.subTest(skill=name):
                selected = self.packager.collect_files(ROOT / 'skills' / name)
                self.assertEqual({p: digest(data) for p, data in selected.items()}, self.before[name])
                if name == 'skill-development-standards':
                    self.assertTrue((skill / 'scripts/test/test_check_skill.py').is_file())
                else:
                    self.assertFalse((skill / 'scripts/test').exists())
                self.assertFalse(list(skill.rglob('__pycache__')))
                for path in skill.rglob('*'):
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o222, 0)
                with self.assertRaises(PermissionError):
                    (skill / 'read-only-probe').write_bytes(b'not permitted')

    def test_docx_create_read_edit(self):
        self.invoke('docx', 'run_docx_task.py', 'check')
        self.invoke('docx', 'read_docx.py', '--check')
        created = self.invoke('docx', 'run_docx_task.py', 'create', 'source.docx',
                              payload={'blocks': [{'type': 'paragraph', 'text': '合同 ABC'}]})
        self.assertEqual(json.loads(created.stdout)['status'], 'verified')
        original = (self.work / 'source.docx').read_bytes()
        report = json.loads(self.invoke('docx', 'read_docx.py', 'source.docx', '--report').stdout)
        self.assertEqual(report['format'], 'docx-report')
        self.assertEqual([block['text'] for block in report['blocks'] if block['type'] == 'paragraph'], ['合同 ABC'])
        self.assertFalse(report['has_more'])
        self.invoke('docx', 'run_docx_edit.py', 'text', 'source.docx', 'edited.docx',
                    payload={'replacements': [{'old': 'ABC', 'new': 'XYZ', 'count': 1}]})
        self.assertIn('合同 XYZ', self.invoke('docx', 'read_docx.py', 'edited.docx').stdout)
        self.assertEqual((self.work / 'source.docx').read_bytes(), original)

    def test_docx_numbering_and_math_from_readonly_package(self):
        scripts = ROOT / 'skills/docx/scripts'
        code = (
            'import sys; from pathlib import Path; import zipfile\n'
            'sys.path[:0] = sys.argv[1:]\n'
            'from test_docx_report_content import numbered, numbering, table\n'
            'from test_docx_report import W\n'
            "body = numbered('Before') + table(numbered('Cell') + '<m:oMath><m:f><m:num><m:r><m:t>1</m:t></m:r></m:num>' "
            "+ '<m:den><m:r><m:t>2</m:t></m:r></m:den></m:f></m:oMath>') + numbered('After')\n"
            "with zipfile.ZipFile('elements.docx', 'w') as z:\n"
            " z.writestr('word/document.xml', '<w:document xmlns:w=\"' + W + '\" xmlns:m=\"http://schemas.openxmlformats.org/officeDocument/2006/math\"><w:body>' + body + '</w:body></w:document>')\n"
            " z.writestr('word/numbering.xml', numbering())\n"
        )
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(scripts / 'test'), str(scripts)],
                       cwd=self.work, env=self.env, check=True, capture_output=True, text=True)
        before = (self.work / 'elements.docx').read_bytes()
        report = json.loads(self.invoke('docx', 'read_docx.py', 'elements.docx', '--report', '--table-header', '1:0').stdout)
        paragraphs = [b for b in report['blocks'] if b['type'] == 'paragraph']
        self.assertEqual([b['numbering_label'] for b in paragraphs], ['1.', '3.'])
        row = next(b for b in report['blocks'] if b['type'] == 'table_row')
        self.assertEqual(row['cells'][0]['paragraph_numbering'][0]['numbering_label'], '2.')
        equation = next(b for b in report['blocks'] if b['type'] == 'equation')
        self.assertEqual(equation['text_runs'], ['1', '2'])
        visible = self.invoke('docx', 'read_docx.py', 'elements.docx', '--table-header', '1:0').stdout
        for content in ('Before', 'Cell', 'After', '公式文字片段', '"1" | "2"'):
            self.assertIn(content, visible)
        for internal in ('word/document.xml', 'schema_version', 'relationship', 'sha256'):
            self.assertNotIn(internal, visible)
        self.assertEqual(report['status'], 'partial')
        self.assertEqual((self.work / 'elements.docx').read_bytes(), before)

    def test_wps_native_chart_from_readonly_package(self):
        scripts = ROOT / 'skills/wps/scripts'
        code = ('import sys; from pathlib import Path\n'
                'sys.path[:0] = sys.argv[1:]\n'
                'from test_wps_ooxml_objects import native_package\n'
                "Path('chart.docx').write_bytes(native_package())\n")
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(scripts / 'test'), str(scripts)],
                       cwd=self.work, env=self.env, check=True, capture_output=True, text=True)
        before = (self.work / 'chart.docx').read_bytes()
        result = json.loads(self.invoke('wps', 'read_wps.py', 'chart.docx', '--profile', 'full', expected=3).stdout)
        chart = result['ooxml_charts']['charts'][0]
        self.assertEqual(chart['title']['rich_text'], ['Visible title'])
        points = chart['series'][0]['values']['caches'][0]['points']
        self.assertEqual([p['raw_value'] for p in points], ['0.1250', '0002.500'])
        self.assertFalse(chart['current_values_verified'])
        visible = json.loads(self.invoke('wps', 'read_wps.py', 'chart.docx', expected=3).stdout)
        self.assertEqual(visible['schema_version'], 'wps_content_v1')
        self.assertEqual(visible['charts'][0]['title']['text'], 'Visible title')
        values = visible['charts'][0]['series'][0]['values']['saved_data'][0]['points']
        self.assertEqual([p['value'] for p in values], ['0.1250', '0002.500'])
        for internal in ('word/charts/', 'relationship_id', 'source_sha256', 'ooxml_compatibility'):
            self.assertNotIn(internal, json.dumps(visible))
        self.assertEqual(result['status'], 'partial')
        self.assertEqual((self.work / 'chart.docx').read_bytes(), before)

    def test_xlsx_create_read_edit(self):
        self.invoke('xlsx', 'xlsx_cli.py', 'run', 'check')
        self.workbook()
        original = (self.work / 'source.xlsx').read_bytes()
        self.assertIn('000123', self.invoke('xlsx', 'xlsx_cli.py', 'run', 'read', 'source.xlsx').stdout)
        self.write_json('patch.json', {'sheets': [{'name': 'Data', 'cells': {'B2': {'value': 77}}}]})
        self.invoke('xlsx', 'xlsx_cli.py', 'run', 'edit', 'source.xlsx', 'patch.json', 'edited.xlsx')
        with zipfile.ZipFile(self.work / 'edited.xlsx') as package:
            self.assertIn(b'<v>77</v>', package.read('xl/worksheets/sheet1.xml'))
        self.assertIn('000123', self.invoke('xlsx', 'xlsx_cli.py', 'run', 'read', 'edited.xlsx').stdout)
        self.assertEqual((self.work / 'source.xlsx').read_bytes(), original)

    def test_wps_create_read_edit(self):
        self.invoke('wps', 'run_wps_task.py', 'check')
        self.invoke('wps', 'read_wps.py', '--check')
        self.invoke('wps', 'run_wps_task.py', 'create', 'source.wps',
                    payload={'blocks': [{'type': 'paragraph', 'text': '合同 ABC'}]})
        original = (self.work / 'source.wps').read_bytes()
        self.assertIn('合同 ABC', self.invoke('wps', 'read_wps.py', 'source.wps').stdout)
        self.invoke('wps', 'run_wps_edit.py', 'text', 'source.wps', 'edited.wps', '--find', 'ABC', '--replace', 'XYZ')
        self.assertIn('合同 XYZ', self.invoke('wps', 'read_wps.py', 'edited.wps').stdout)
        self.assertEqual((self.work / 'source.wps').read_bytes(), original)

    def test_wps_reads_stored_png_from_readonly_package(self):
        # Fixture builder belongs to the source tests. The runtime process
        # reads the resulting bytes from its task directory with no repository access.
        fixture_dir = str(ROOT / 'skills/wps/scripts/test')
        script_dir = str(ROOT / 'skills/wps/scripts')
        fixture_code = (
            'from base64 import b64encode\n'
            'from pathlib import Path\n'
            'import sys\n'
            'sys.path[:0] = sys.argv[1:3]\n'
            'from test_wps_binary_images import inline_fixture, png_bytes\n'
            "Path('binary.wps').write_bytes(inline_fixture())\n"
            'print(b64encode(png_bytes()).decode("ascii"))\n'
        )
        expected = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture_code, fixture_dir, script_dir],
                                  cwd=self.work, env=self.env, capture_output=True, text=True, check=True, timeout=10)
        original = (self.work / 'binary.wps').read_bytes()
        content = json.loads(self.invoke('wps', 'read_wps.py', 'binary.wps', expected=3).stdout)
        self.assertEqual(content['reading_mode'], 'content')
        self.assertEqual(content['text'], '\ufffcA\n')
        self.assertNotIn('binary_images', content)
        self.assertTrue(content['notes'])
        self.assertNotIn('diagnostics', content)
        response = self.invoke('wps', 'read_wps.py', 'binary.wps', '--reading-mode', 'maximum',
                               '--include-image-bytes', expected=3)
        images = json.loads(response.stdout)['binary_images']
        self.assertEqual((images['image_count'], images['unresolved_reference_count']), (1, 0))
        self.assertEqual(b64decode(images['images'][0]['data_base64']), b64decode(expected.stdout))
        self.assertEqual((self.work / 'binary.wps').read_bytes(), original)

    def test_wps_reads_grouped_merges_from_readonly_package(self):
        fixture_code = (
            'from pathlib import Path\n'
            'import sys\n'
            'sys.path[:0] = sys.argv[1:3]\n'
            'from test_wps_msdoc_table_groups import grouped_fixture\n'
            "Path('tables.doc').write_bytes(grouped_fixture())\n"
        )
        scripts = ROOT / 'skills/wps/scripts'
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture_code, str(scripts / 'test'), str(scripts)],
                       cwd=self.work, env=self.env, capture_output=True, check=True, timeout=10)
        original = (self.work / 'tables.doc').read_bytes()
        response = self.invoke('wps', 'read_wps.py', 'tables.doc', '--reading-mode', 'maximum', expected=3)
        structure = json.loads(response.stdout)['binary_table_structure']
        self.assertEqual((structure['table_grouping'], structure['grid_and_merges']), ('stored', 'stored'))
        self.assertEqual([table['row_count'] for table in structure['tables']], [2, 1])
        self.assertEqual(structure['tables'][0]['vertical_merges'][0]['row_count'], 2)
        self.assertEqual(structure['tables'][0]['horizontal_merges'][0]['cell_count'], 2)
        self.assertEqual((self.work / 'tables.doc').read_bytes(), original)

    def test_wps_reads_nested_ownership_from_readonly_package(self):
        fixture_code = (
            'from pathlib import Path\n'
            'import sys\n'
            'sys.path[:0] = sys.argv[1:3]\n'
            'from test_wps_nested_tables import props, papx_document, cfb_payload\n'
            "Path('nested.doc').write_bytes(cfb_payload(papx_document("
            "('P\\r', props(1)), ('A\\r', props(2, cell=True)), ('\\r', props(2, row=True)),"
            "('Q\\x07', props(1)), ('\\x07', props(1, row=True)), ('\\r', b''))))\n"
        )
        scripts = ROOT / 'skills/wps/scripts'
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture_code, str(scripts / 'test'), str(scripts)],
                       cwd=self.work, env=self.env, capture_output=True, check=True, timeout=10)
        original = (self.work / 'nested.doc').read_bytes()
        response = self.invoke('wps', 'read_wps.py', 'nested.doc', '--profile', 'full', expected=3)
        cell = json.loads(response.stdout)['binary_table_structure']['nested_row_evidence']['rows'][0]['cells'][0]
        table = cell['nested_tables'][0]['tables'][0]
        self.assertEqual(table['grouping_status'], 'stored')
        self.assertEqual(table['parent_cell_source'], cell['source'])
        self.assertEqual((self.work / 'nested.doc').read_bytes(), original)

    def test_wps_reads_chart_caches_from_readonly_package(self):
        fixture_code = (
            'from pathlib import Path\n'
            'import sys\n'
            'sys.path[:0] = sys.argv[1:3]\n'
            'from test_wps_binary_charts import chart_fixture, chart_package\n'
            "Path('charts.wps').write_bytes(chart_fixture(floating=chart_package(), inline=chart_package(values='')))\n"
        )
        scripts = ROOT / 'skills/wps/scripts'
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture_code, str(scripts / 'test'), str(scripts)],
                       cwd=self.work, env=self.env, capture_output=True, check=True, timeout=10)
        path = self.work / 'charts.wps'
        original = path.read_bytes()
        response = self.invoke('wps', 'read_wps.py', path.name, '--reading-mode', 'maximum', expected=3)
        report = json.loads(response.stdout)['binary_charts']
        self.assertEqual((report['status'], report['chart_count']), ('partial', 2))
        floating, inline = report['charts']
        self.assertEqual([chart['references'][0]['kind'] for chart in (floating, inline)], ['floating', 'inline'])
        self.assertEqual(floating['series'][0]['values']['points'], [{'index': 0, 'value': '9.1250'}, {'index': 1, 'value': '2.50E-2'}])
        self.assertEqual(inline['series'][0]['values']['status'], 'unavailable')
        visible = json.loads(self.invoke('wps', 'read_wps.py', path.name, expected=3).stdout)
        self.assertEqual(len(visible['charts']), 2)
        self.assertEqual([row['raw_value'] for row in visible['charts'][0]['series'][0]['rows']], ['9.1250', '2.50E-2'])
        self.assertNotIn('binary_charts', visible)
        self.assertEqual(path.read_bytes(), original)

    def test_et_synthetic_ooxml_read_and_analysis(self):
        self.invoke('et', 'et_cli.py', 'run', '--check')
        self.invoke('et', 'analyze_et.py', '--check')
        self.workbook()
        source = (self.work / 'source.xlsx').read_bytes()
        (self.work / 'synthetic.et').write_bytes(source)
        read = self.invoke('et', 'et_cli.py', 'run', 'synthetic.et', expected=(0, 3))
        self.assertIn('000123', read.stdout)
        page = json.loads(read.stdout)
        self.assertEqual(page['schema_version'], 'et_content_page_v1')
        self.assertLessEqual(len(read.stdout.encode('utf-8')), 32768)
        self.assertFalse(page['has_more'])
        content = json.loads(self.invoke('et', 'et_cli.py', 'run', 'synthetic.et', '--all-content', expected=(0, 3)).stdout)
        self.assertEqual(content['schema_version'], 'et_content_v1')
        full = json.loads(self.invoke('et', 'et_cli.py', 'run', 'synthetic.et', '--profile', 'full', expected=(0, 3)).stdout)
        self.assertEqual(content['source_schema_version'], full['schema_version'])
        self.assertNotEqual(full['schema_version'], 'et_content_v1')
        self.assertEqual({i['code'] for i in content['issues']}, {i['code'] for i in full['issues']})
        for old_sheet, new_sheet in zip(full['sheets'], content['sheets']):
            self.assertEqual(set(old_sheet['cells']), set(new_sheet['cells']))
            for ref, cell in old_sheet['cells'].items():
                self.assertEqual(cell['value'], new_sheet['cells'][ref]['value'])
                self.assertEqual(cell['type'], new_sheet['cells'][ref]['type'])
        result = self.invoke('et', 'analyze_et.py', 'synthetic.et', '--sheet', 'Data', '--range', 'A1:B3', '--header-rows', '1', expected=(0, 3))
        data = json.loads(result.stdout)
        self.assertEqual(data['schema_version'], 'et_table_analysis_v1')
        numeric = [value for value in data['profiles'].values() if value['numeric_count']]
        self.assertEqual(len(numeric), 1)
        self.assertEqual(str(numeric[0]['sum']), '20')
        self.assertEqual(numeric[0]['numeric_count'], 2)
        self.assertEqual((self.work / 'synthetic.et').read_bytes(), source)

    def test_et_default_chart_from_readonly_package(self):
        scripts = ROOT / 'skills/et/scripts'
        code = ('import sys; from pathlib import Path\n'
                'sys.path[:0] = sys.argv[1:]\n'
                'from test_et_visible_content import chart_package\n'
                "Path('chart.et').write_bytes(chart_package())\n")
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(scripts / 'test'), str(scripts)],
                       cwd=self.work, env=self.env, check=True, capture_output=True, text=True)
        before = (self.work / 'chart.et').read_bytes()
        result = json.loads(self.invoke('et', 'read_et.py', 'chart.et', expected=3).stdout)
        self.assertEqual(result['schema_version'], 'et_content_page_v1')
        self.assertFalse(result['has_more'])
        fragments = {tuple(item['path']): item['data'] for item in result['items'] if item['kind'] == 'chart_fragment'}
        self.assertEqual(fragments[('title',)]['text'], '收入')
        self.assertEqual(fragments[('series', 0, 'val', 'points', 0)]['value'], '1.2500')
        self.assertEqual(fragments[('series', 0, 'cat', 'cache_status')], 'incomplete')
        self.assertNotIn('xl/charts/', json.dumps(result))
        self.assertEqual((self.work / 'chart.et').read_bytes(), before)

    def test_et_synthetic_biff8_compatibility_in_readonly_package(self):
        fixture_root = ROOT / 'skills/et/scripts/test'
        with patch.object(sys, 'path', [str(fixture_root), *sys.path]):
            from test_wps_biff8 import cell, rec, workbook
            from test_wps_biff8_links import external_book
            from test_wps_cfb import synthetic_cfb
            from test_wps_embedded_charts import CHART, DRAWING, GROUP, OBJECT
        malformed_chart = CHART.replace(rec(0x1001, bytes(2)), rec(0x1001, b'x'))
        sheet = rec(0xEC, DRAWING) + rec(0x5D, OBJECT) + malformed_chart
        sheet += rec(0x0203, cell(1, 0) + struct.pack('<d', 42))
        xti = rec(0x0017, struct.pack('<HHhh', 1, 0, 0, 0))
        stream = workbook([sheet], extra_global=external_book() + xti + rec(0xEB, GROUP))
        source = synthetic_cfb({'Workbook': stream}) + b'\0' * 3
        path = self.work / 'synthetic.et'
        path.write_bytes(source)
        response = self.invoke('et', 'et_cli.py', 'run', path.name, expected=3)
        result = json.loads(response.stdout)
        self.assertEqual(result['schema_version'], 'et_content_page_v1')
        self.assertFalse(result['has_more'])
        self.assertLessEqual(len(response.stdout.encode('utf-8')), 32768)
        self.assertNotIn('uninterpreted_metadata', result)
        full = json.loads(self.invoke('et', 'et_cli.py', 'run', path.name, '--profile', 'full', expected=3).stdout)
        self.assertEqual(full['schema_version'], 'biff8_readonly_v1')
        self.assertIn('uninterpreted_metadata', full)
        self.assertEqual({i['code'] for i in result['issues']}, {i['code'] for i in full['issues']})
        self.assertEqual(sum(i['count'] for i in result['issues']), sum(i.get('count', 1) for i in full['issues']))
        row_item = next(item for item in result['items'] if item['kind'] == 'row' and item['row'] == 2)
        self.assertEqual((row_item['cells']['A']['t'], row_item['cells']['A']['v']), ('number', '42'))
        self.assertEqual(row_item['cells']['A']['ni']['status'], 'unknown')
        cell_mode = json.loads(self.invoke('et', 'et_cli.py', 'run', path.name, '--cell-items', expected=3).stdout)
        cell_result = next(item['data'] for item in cell_mode['items'] if item['kind'] == 'cell' and item['cell'] == 'A2')
        self.assertEqual(cell_result['value'], full['sheets'][0]['cells']['A2']['value'])
        self.assertEqual((cell_result['type'], cell_result['value']), ('number', '42'))
        self.assertEqual(result['cell_value_coverage'], 'complete_within_declared_sheets')
        codes = {item['code'] for item in result['issues']}
        self.assertTrue({'cfb_zero_trailing_padding_ignored', 'external_links_retained_opaque', 'embedded_chart_retained_opaque'} <= codes)
        self.assertEqual(path.read_bytes(), source)

    def test_ofd_read_only_package(self):
        self.invoke('ofd', 'read_ofd.py', '--check')
        installed = self.installs['ofd']
        for name in ('scripts/generate_ofd.py', 'scripts/check_generated_ofd.py',
                     'scripts/ofd_generation_assets.py', 'references/generation.md',
                     'references/bundled-fonts.md', 'assets/fonts/zhuque_fangsong/ZhuqueFangsong-Regular.ttf',
                     'scripts/archive_delivery.py', 'scripts/artifact_files.py', 'scripts/output_location.py',
                     'scripts/router_config.py', 'references/task-delivery.md', 'references/lifecycle-upstream.json'):
            self.assertFalse((installed / name).exists(), name)
        ns = 'http://www.ofdspec.org/2016'
        def xml(tag, content, attrs=''):
            return f'<ofd:{tag} xmlns:ofd="{ns}" {attrs}>{content}</ofd:{tag}>'
        with zipfile.ZipFile(self.work / 'input.ofd', 'w') as package:
            package.writestr('OFD.xml', xml('OFD', '<ofd:DocBody><ofd:DocRoot>Doc/Document.xml</ofd:DocRoot></ofd:DocBody>', 'Version="1.0" DocType="OFD"'))
            package.writestr('Doc/Document.xml', xml('Document', '<ofd:CommonData/><ofd:Pages><ofd:Page ID="1" BaseLoc="Pages/P.xml"/></ofd:Pages>'))
            page = ('<ofd:Content><ofd:Layer ID="2"><ofd:TextObject ID="3" Boundary="1 2 30 4" Size="3">'
                    '<ofd:TextCode X="0" Y="3">独立运行验收</ofd:TextCode></ofd:TextObject></ofd:Layer></ofd:Content>')
            package.writestr('Doc/Pages/P.xml', xml('Page', page))
        before = fingerprints(self.work)
        response = self.invoke('ofd', 'read_ofd.py', 'input.ofd', expected=0)
        result = json.loads(response.stdout)
        self.assertEqual(result['status'], 'complete')
        self.assertIn('独立运行验收', response.stdout)
        self.assertEqual(fingerprints(self.work), before)
        self.assertEqual({path.name for path in self.work.iterdir()}, {'input.ofd'})
        self.assertTrue({'archive_status', 'archive_attempted', 'final_deliverables'}.isdisjoint(result))

    def test_pptx_svg_generation_readback(self):
        self.invoke('pptx', 'pptx.py', 'check')
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><text x="80" y="100" font-size="32">独立演示验收</text></svg>'
        self.invoke('pptx', 'pptx.py', 'create', '-', 'deck.pptx', payload={
            'schema': 'psl.pptx.v1', 'width': 1280, 'height': 720, 'slides': [{'svg': svg, 'notes': '验收备注'}]})
        self.invoke('pptx', 'pptx.py', 'validate', 'deck.pptx')
        self.assertIn('独立演示验收', self.invoke('pptx', 'pptx.py', 'inspect', 'deck.pptx').stdout)
        with zipfile.ZipFile(self.work / 'deck.pptx') as package:
            members = {name: package.read(name) for name in package.namelist()}
        name = 'ppt/notesSlides/notesSlide1.xml'
        frame = (
            '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="4" name="Table"/>'
            '<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
            '<p:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></p:xfrm>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
            '<a:tbl><a:tblPr/><a:tblGrid><a:gridCol w="914400"/></a:tblGrid><a:tr h="914400">'
            '<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>独立备注表格</a:t></a:r></a:p>'
            '</a:txBody><a:tcPr/></a:tc></a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
        )
        members[name] = members[name].replace(b'</p:spTree>', frame.encode('utf-8') + b'</p:spTree>')
        with zipfile.ZipFile(self.work / 'notes-table.pptx', 'w', zipfile.ZIP_DEFLATED) as package:
            for member, data in members.items():
                package.writestr(member, data)
        result = json.loads(self.invoke('pptx', 'pptx.py', 'inspect', 'notes-table.pptx', '--max-output-bytes', '1500').stdout)
        self.assertEqual(result['slides'][0]['notes'], ['验收备注', '独立备注表格'])
        self.assertTrue(result['pagination']['complete'])
        # Literal third-party-style OMML, independent of the SVG converter.
        fraction = (
            '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
            '<m:f><m:num><m:r><m:t>12</m:t></m:r></m:num>'
            '<m:den><m:r><m:t>15</m:t></m:r></m:den></m:f></m:oMath>'
        )
        members[name] = members[name].replace('<a:r><a:t>独立备注表格</a:t></a:r>'.encode('utf-8'), fraction.encode('utf-8'))
        with zipfile.ZipFile(self.work / 'notes-math.pptx', 'w', zipfile.ZIP_DEFLATED) as package:
            for member, data in members.items():
                package.writestr(member, data)
        full = json.loads(self.invoke('pptx', 'pptx.py', 'inspect', 'notes-math.pptx').stdout)
        self.assertEqual(full['slides'][0]['notes'], ['验收备注', '1215'])
        # Additive content diagnostics require 1535 bytes for this fixture; retain them rather than truncating.
        for options in (('--summary',), ('--notes', 'omit', '--max-output-bytes', '2000')):
            result = json.loads(self.invoke('pptx', 'pptx.py', 'inspect', 'notes-math.pptx', *options).stdout)
            self.assertEqual(result['structural_validation'], 'passed')
            assessment = result['slides'][0]['text_assessment']
            self.assertEqual(assessment, full['slides'][0]['text_assessment'])
            self.assertEqual(assessment['status'], 'math_structure_not_preserved')
            self.assertEqual(assessment['math_paragraphs'], {'text': 0, 'notes': 1})
            self.assertEqual(result['slides'][0]['content_assessment'], full['slides'][0]['content_assessment'])

    def test_pptx_structured_content_and_fragment_reassembly(self):
        # Runtime reads only the standalone package; fixtures contain no user data.
        payload = json.loads((self.installs['pptx'] / 'assets/example.json').read_text(encoding='utf-8'))
        payload['slides'] = payload['slides'][1:3]
        payload['slides'][0]['notes'] = '长备注中文🙂"\\' * 160
        self.invoke('pptx', 'pptx.py', 'create', '-', 'structured.pptx', payload=payload)
        default_compact = json.loads(self.invoke('pptx', 'pptx.py', 'inspect', 'structured.pptx').stdout)
        self.assertEqual(default_compact['coverage']['view'], 'compact')
        self.assertEqual(default_compact['slides'][0]['charts'][0]['categories'], ['Q1', 'Q2', 'Q3', 'Q4'])
        self.assertEqual(default_compact['slides'][1]['tables'][0]['rows'][0], ['能力', '输出', '边界'])
        full = json.loads(self.invoke('pptx', 'pptx.py', 'inspect', 'structured.pptx', '--view', 'standard').stdout)
        chart = full['slides'][0]['charts'][0]
        self.assertEqual(chart['data_policy'], 'saved_xml_only_not_recalculated')
        series = chart['series'][0]
        self.assertEqual(series['values']['source'], 'saved_cache')
        self.assertEqual([point['value'] for point in series['values']['points']], ['18', '24', '29', '36'])
        self.assertEqual([point['value'] for point in series['categories']['points']], ['Q1', 'Q2', 'Q3', 'Q4'])
        table = full['slides'][1]['tables'][0]
        self.assertEqual((table['row_count'], table['column_count']), (4, 3))
        self.assertEqual([cell['text'] for cell in table['rows'][0]['cells']], ['能力', '输出', '边界'])
        chunks, totals, assembled = {}, {}, []
        cursor = None
        pages = 0
        while True:
            args = ['inspect', 'structured.pptx', '--view', 'standard', '--within-slide', '--max-output-bytes', '2400']
            if cursor:
                args.extend(['--cursor', cursor])
            response = self.invoke('pptx', 'pptx.py', *args)
            self.assertLessEqual(len(response.stdout.encode('utf-8')), 2400)
            page = json.loads(response.stdout)
            self.assertEqual(page['fragment_schema'], 'psl.pptx.fragments.v1')
            self.assertEqual(page['sha256'], full['sha256'])
            self.assertEqual(page['coverage']['validation'], 'all_package_parts')
            for fragment in page['fragments']:
                index = fragment['path'][1]
                self.assertEqual(fragment['path'][0], 'slides')
                self.assertEqual(fragment['source_slide'], full['slides'][index]['number'])
                prior = chunks.get(index, '')
                self.assertEqual(fragment['start'], len(prior))
                self.assertEqual(fragment['end'] - fragment['start'], len(fragment['text']))
                self.assertEqual(totals.setdefault(index, fragment['total']), fragment['total'])
                chunks[index] = prior + fragment['text']
            pages += 1
            self.assertLess(pages, 100)
            cursor = page['pagination']['next_cursor']
            if not cursor:
                self.assertTrue(page['pagination']['complete'])
                break
        for index in range(len(full['slides'])):
            self.assertEqual(len(chunks[index]), totals[index])
            assembled.append(json.loads(chunks[index]))
        self.assertGreater(pages, 2)
        self.assertEqual(assembled, full['slides'])

    def test_provider_archive_and_workflow_registered_cleanup(self):
        self.invoke('table-workflow', 'lifecycle.py', 'check')
        (self.work / 'input.txt').write_bytes(b'protected input')
        self.invoke('table-workflow', 'lifecycle.py', 'plan', 'task.cleanup.json', '--file', 'temporary.txt',
                    '--protect', 'input.txt', '--deliverable', 'final.txt')
        (self.work / 'temporary.txt').write_bytes(b'owned temporary')
        (self.work / 'final.txt').write_bytes(b'verified result')
        archived = self.invoke('xlsx', 'archive_delivery.py', 'final.txt', '--protect-input', 'input.txt')
        self.assertEqual(json.loads(archived.stdout)['archive_status'], 'success')
        self.invoke('table-workflow', 'lifecycle.py', 'seal', 'task.cleanup.json', '--outcome', 'success',
                    '--verified', '--archive-status', 'success')
        cleaned = json.loads(self.invoke('table-workflow', 'lifecycle.py', 'clean', 'task.cleanup.json').stdout)
        self.assertTrue(cleaned['cleanup_complete'])
        self.assertTrue(cleaned['manifest_removed'])
        self.assertFalse((self.work / 'temporary.txt').exists())
        self.assertEqual((self.work / 'input.txt').read_bytes(), b'protected input')
        self.assertEqual((self.work / 'output/package-test/final.txt').read_bytes(), b'verified result')

    def test_standards_checks_all_independent_packages(self):
        for name, installed in self.installs.items():
            with self.subTest(skill=name):
                self.invoke('skill-development-standards', 'check_skill.py', installed, '--strict')

    def test_bank_writing_complete_reference_closure(self):
        skill = self.installs['bank-writing']
        source = ROOT / 'skills/bank-writing'
        expected = {p.relative_to(source).as_posix() for p in (source / 'references').rglob('*') if p.is_file()}
        self.assertTrue(expected)
        self.assertTrue(expected.issubset(self.before['bank-writing']))
        for path in skill.rglob('*.md'):
            for relative in re.findall(r'<skill-root>/([A-Za-z_][A-Za-z0-9_./-]*)', path.read_text(encoding='utf-8')):
                self.assertTrue((skill / relative.rstrip('.')).exists(), f'{path.name}: missing {relative}')

    def test_dps_isolated_content_and_current_edit(self):
        fixture_path = ROOT / 'skills/dps/scripts/test/dps_fixtures.py'
        spec = importlib.util.spec_from_file_location('dps_package_fixtures', fixture_path)
        fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture)
        (self.work / 'history.dps').write_bytes(fixture.compound(fixture.presentation_streams()))
        (self.work / 'template.dpt').write_bytes(fixture.packed(fixture.xml_parts('表内“查询”')))
        before = fingerprints(self.work)
        self.assertEqual(self.invoke('dps', 'dps_cli.py', '--check').stdout.strip(), 'environment-ok')
        binary = json.loads(self.invoke('dps', 'dps_cli.py', 'history.dps').stdout)
        self.assertEqual([row['title'] for row in binary['slides']], ['首先显示', '保留的中文标题'])
        gone = json.loads(self.invoke('dps', 'dps_cli.py', 'history.dps', '--search', '已删除').stdout)
        self.assertEqual(gone['slides'], [])
        xml = json.loads(self.invoke('dps', 'dps_cli.py', 'template.dpt', '--slides', '1').stdout)
        self.assertEqual(xml['slides'], [{'slide_number': 1, 'title': '表内“查询”'}])
        self.assertEqual(fingerprints(self.work), before)
        self.assertFalse((self.installs['dps'] / 'scripts/test').exists())

    def test_document_navigation_single_file_repeated_read(self):
        """The complete guidance package is readable without a runtime or peers."""
        skill = self.installs['document-navigation']
        self.assertEqual(set(self.before['document-navigation']), {'SKILL.md'})
        initial_work = fingerprints(self.work)
        entry = skill / 'SKILL.md'
        for _ in range(2):
            self.assertEqual(digest(entry.read_bytes()), self.before['document-navigation']['SKILL.md'])
        self.assertEqual(fingerprints(self.work), initial_work)

    def test_tl_pdf_reads_contents_from_isolated_install(self):
        if any(importlib.util.find_spec(module) is None for module in ('pdfplumber', 'pypdfium2')):
            self.skipTest('TL-PDF package requires pinned pdfplumber and pypdfium2')
        fixture_path = ROOT / 'skills/tl-pdf/scripts/test/test_tl_pdf_cli.py'
        spec = importlib.util.spec_from_file_location('tl_pdf_package_fixtures', fixture_path)
        fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture)
        pdf = self.work / 'source.pdf'
        pdf.write_bytes(fixture.pdf_fixture([fixture.stream_text(b'Isolated PDF text', 720)]))
        before = fingerprints(self.work)
        self.work.chmod(0o555)
        self.addCleanup(self.work.chmod, 0o755)
        checked = self.invoke('tl-pdf', 'tl_pdf.py', '--check', site_packages=True)
        self.assertEqual(checked.stdout.strip(), 'environment-ok')
        data = json.loads(self.invoke('tl-pdf', 'tl_pdf.py', pdf.name, site_packages=True).stdout)
        self.assertEqual(data, {'status': 'ok', 'items': [
            {'file': 'source.pdf', 'page': 1, 'total_pages': 1, 'content': ['Isolated PDF text']},
        ], 'next_cursor': None})
        self.assertEqual(fingerprints(self.work), before)

    def test_tll_xlsx_legacy_dependency_read_write_and_profile_parity(self):
        entry = 'xlsx_cli.py'
        dependencies = json.loads(self.invoke('tll-xlsx', entry, 'capabilities').stdout)
        self.assertEqual(dependencies['skill'], 'tll-xlsx')
        self.assertEqual(dependencies['dependencies'], ['openpyxl==3.0.7', 'pandas==2.3.3'])
        missing = self.invoke('tll-xlsx', entry, 'run', 'check', expected=1)
        self.assertEqual(json.loads(missing.stdout)['status'], 'failed')
        legacy_python = os.environ.get('TLL_XLSX_TEST_PYTHON')
        if not legacy_python:
            self.skipTest('TLL_XLSX_TEST_PYTHON must identify a separate openpyxl 3.0.7 interpreter')
        self.assertTrue(Path(legacy_python).is_absolute())
        self.assertTrue(os.access(legacy_python, os.X_OK))

        def call(name, script, *args, **kwargs):
            response = self.invoke(name, script, *args, site_packages=True,
                                   interpreter=legacy_python if name == 'tll-xlsx' else None, **kwargs)
            return json.loads(response.stdout)

        checked = call('tll-xlsx', entry, 'run', 'check', '--write')
        self.assertEqual(checked['dependencies'], {'openpyxl': '3.0.7', 'pandas': '2.3.3'})
        self.assertEqual(checked['task_write_check'], 'passed')
        cells = {'A1': {'value': 'Code'}, 'B1': {'value': 'Actual'}, 'C1': {'value': 'Target'},
                 'D1': {'value': 'Rate'}, 'A2': {'value': '001'}, 'A3': {'value': '002'},
                 'B2': {'value': 78}, 'B3': {'value': -78}, 'C2': {'value': 100}, 'C3': {'value': 100},
                 'D2': {'formula': 'B2/C2', 'number_format': '0.##%'},
                 'D3': {'formula': 'B3/C3', 'number_format': '0.##%;[Red](0.00%);0%'}}
        chart = {'type': 'column', 'title': 'Performance', 'data': 'B1:B3', 'categories': 'A2:A3',
                 'titles_from_data': True, 'anchor': 'F2'}
        spec = {'sheets': [{'name': 'Data', 'cells': cells, 'charts': [chart]}]}
        results = {}
        for name in ('tl-xlsx', 'tll-xlsx'):
            output = name + '.xlsx'
            receipt = call(name, 'run_xlsx_task.py', '--create', output, payload=spec)
            self.assertEqual(receipt['archive_status'], 'success')
            self.assertTrue(receipt['archive_verified'])
            self.assertTrue(receipt['cleanup_complete'])
            self.assertEqual(receipt['sha256'], digest((self.work / output).read_bytes()))
            page = call(name, entry, 'run', 'read', output)
            self.assertEqual(page['status'], 'ok')
            rows = {item['row']: item['cells'] for item in page['items'] if item['kind'] == 'row'}
            self.assertEqual(rows[2]['A'], '001')
            self.assertEqual(rows[2]['D']['pct'], '78%')
            self.assertEqual(rows[3]['D']['pct'], '(78.00%)')
            self.assertTrue(any(item['kind'] == 'chart' for item in page['items']))
            profile = call(name, entry, 'run', 'pandas-profile', output, '--sheet', 'Data')
            self.assertEqual(profile['status'], 'ok')
            results[name] = profile['sheets']
        self.assertEqual(results['tll-xlsx'], results['tl-xlsx'])

        patch_payload = {'arguments': ['edit', 'tll-xlsx.xlsx', '@patch', 'tll-edited.xlsx'],
                         'configs': {'patch': {'sheets': [{'name': 'Data', 'cells': {'B2': {'value': 81}}}]}}}
        edited = call('tll-xlsx', 'run_xlsx_task.py', payload=patch_payload)
        self.assertTrue(edited['archive_verified'])
        page = call('tll-xlsx', entry, 'run', 'read', 'tll-edited.xlsx')
        changed = next(item['cells']['D'] for item in page['items'] if item['kind'] == 'row' and item['row'] == 2)
        self.assertEqual(changed['pct'], '81%')

        from openpyxl import Workbook
        from openpyxl.workbook.defined_name import DefinedName

        book = Workbook()
        book.active.title = 'Data'
        book.active['A1'] = '012'
        book.defined_names.add(DefinedName('GlobalRate', attr_text='0.5'))
        book.active.defined_names.add(DefinedName('LocalLabel', attr_text="'Data'!$A$1"))
        book.save(self.work / 'defined-names.xlsx')
        page = call('tll-xlsx', entry, 'run', 'read', 'defined-names.xlsx')
        scopes = {item['data']['name']: item['data']['scope'] for item in page['items'] if item['kind'] == 'defined_name'}
        self.assertEqual(scopes, {'GlobalRate': 'workbook', 'LocalLabel': 'Data'})

    def test_shared_xlsx_sheet_hints_report_widths_and_layout_check(self):
        legacy_python = os.environ.get('TLL_XLSX_TEST_PYTHON')
        if not legacy_python:
            self.skipTest('TLL_XLSX_TEST_PYTHON must identify a separate openpyxl 3.0.7 interpreter')
        from openpyxl import load_workbook

        values = {
            'A1': '基层信息公开事项汇总表', 'A2': '序号', 'B2': '公开事项', 'D2': '说明',
            'B3': '事项名称', 'C3': '金额（万元）', 'A4': '001', 'B4': '政府预算',
            'C4': 1234.5, 'D4': '具体公开要求详见事项说明。', 'A5': '说明：本表用于本期公开事项汇总。',
        }
        spec = {'sheets': [{'name': '进度', 'cells': {ref: {'value': value} for ref, value in values.items()}},
                           {'name': '附表', 'cells': {'A1': {'value': '保留默认宽度'}}}]}
        explicit = {**spec, 'column_widths': {'进度': {'A': 19, 'B': 31, 'D': 35.5}}}
        expected_layout = {'merges': ['A1:D1', 'A2:A3', 'B2:C2', 'D2:D3', 'A5:D5'],
                           'wrap_cells': ['A5'], 'black_grid': 'A2:D4',
                           'orientation': 'landscape', 'paper_size': 'A4'}

        for name, interpreter in (('tl-xlsx', sys.executable), ('tll-xlsx', legacy_python)):
            with self.subTest(skill=name):
                def run(script, *args, expected=0, payload=None):
                    return self.invoke(name, script, *args, interpreter=interpreter, site_packages=True,
                                       expected=expected, payload=payload)

                baseline, output = f'{name}-default.xlsx', f'{name}-wider.xlsx'
                for filename, create in ((baseline, spec), (output, explicit)):
                    receipt = json.loads(run('run_xlsx_task.py', '--create', filename, payload=create).stdout)
                    self.assertIs(receipt['archive_verified'], True)
                    self.assertIs(receipt['cleanup_complete'], True)
                default = load_workbook(self.work / baseline)
                wider = load_workbook(self.work / output)
                self.addCleanup(default.close)
                self.addCleanup(wider.close)
                self.assertEqual([wider['进度'].column_dimensions[col].width for col in 'ABD'], [19, 31, 35.5])
                self.assertEqual(wider['进度'].column_dimensions['C'].width, default['进度'].column_dimensions['C'].width)
                self.assertEqual(wider['附表'].column_dimensions['A'].width, default['附表'].column_dimensions['A'].width)
                self.assertEqual(wider['进度']['A4'].value, '001')
                raw_before = (self.work / output).read_bytes()
                report = json.loads(run('xlsx_cli.py', 'run', 'check-layout', output, '--sheet', '进度',
                                        payload=expected_layout).stdout)
                self.assertEqual((report['status'], report['source_sha256']), ('ok', digest(raw_before)))
                self.assertTrue(all(check['passed'] is True for check in report['checks']))
                failed = json.loads(run('xlsx_cli.py', 'run', 'check-layout', output, '--sheet', '进度',
                                        payload={'orientation': 'portrait'}, expected=1).stdout)
                self.assertEqual(failed['error_code'], 'layout_mismatch')
                self.assertEqual((self.work / output).read_bytes(), raw_before)
                invalid = {**spec, 'column_widths': {'进度': {'F': 24}}}
                rejected_name = f'{name}-invalid-width.xlsx'
                failure = json.loads(run('run_xlsx_task.py', '--create', rejected_name,
                                         payload=invalid, expected=1).stdout)
                self.assertIn('within populated worksheet columns', failure['message'])
                self.assertIs(failure['cleanup']['cleanup_complete'], True)
                self.assertFalse((self.work / rejected_name).exists())

                for action, options in (
                    ('read', ('--range', 'A1:D4', '--max-output-bytes', '512')),
                    ('read', ('--streaming', '--range', 'A1:D4')), ('read', ('--legacy-view',)),
                    ('read', ('--summary', '--streaming')), ('preview', ()), ('preview', ('--streaming',)),
                    ('pandas-profile', ()), ('audit-formulas', ()),
                ):
                    result = run('xlsx_cli.py', 'run', action, output, '--sheet', '进度表', *options, expected=1)
                    with self.subTest(action=action, options=options):
                        receipt = json.loads(result.stdout)
                        self.assertEqual(receipt['error_code'], 'unknown_worksheet')
                        self.assertEqual(receipt['suggested_sheet'], '进度')
                        self.assertEqual(receipt['available_sheets'], ['进度', '附表'])
                        self.assertNotIn('items', receipt)
                        if '512' in options:
                            self.assertLessEqual(len(result.stdout.encode('utf-8')), 512)

    def test_tll_xlsx_streaming_and_sparse_profile_match_standard_runtime(self):
        legacy_python = os.environ.get('TLL_XLSX_TEST_PYTHON')
        if not legacy_python:
            self.skipTest('TLL_XLSX_TEST_PYTHON must identify a separate openpyxl 3.0.7 interpreter')
        from openpyxl import Workbook
        from openpyxl.worksheet.formula import ArrayFormula

        book = Workbook()
        sheet = book.active
        sheet.title = 'Probe'
        sheet.append(['Elapsed', 'Missing cache', 'Saved cache', 'Literal'])
        sheet['A2'] = 1.5
        sheet['A2'].number_format = '[h]:mm:ss'
        sheet['B2'] = ArrayFormula(ref='B2', text='=SUM(1,2)')
        sheet['C2'] = ArrayFormula(ref='C2', text='=SUM(2,3)')
        sheet['D2'] = '=1+1'
        sheet['D2'].data_type = 's'
        source = self.work / 'stream-source.xlsx'
        book.save(source)
        namespace = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
        with zipfile.ZipFile(source) as original, zipfile.ZipFile(self.work / 'stream.xlsx', 'w') as updated:
            for member in original.infolist():
                data = original.read(member)
                if member.filename == 'xl/worksheets/sheet1.xml':
                    root = ElementTree.fromstring(data)
                    cache_cell = root.find(f".//{namespace}c[@r='C2']")
                    cache_cell.find(namespace + 'v').text = '5'
                    data = ElementTree.tostring(root, encoding='utf-8')
                updated.writestr(member, data)
        book.close()

        book = Workbook()
        sheet = book.active
        sheet['A1'] = 'Code'
        sheet['E40001'] = 42
        book.save(self.work / 'sparse.xlsx')
        sheet['E200001'] = 12
        book.save(self.work / 'sparse-oversized.xlsx')
        book.close()

        results = {}
        for name in ('tl-xlsx', 'tll-xlsx'):
            interpreter = legacy_python if name == 'tll-xlsx' else sys.executable

            def run(*args, expected=0):
                return json.loads(self.invoke(name, 'xlsx_cli.py', 'run', *args, expected=expected,
                                              interpreter=interpreter, site_packages=True).stdout)

            for option in ((), ('--streaming',)):
                page = run('read', 'stream.xlsx', '--sheet', 'Probe', '--range', 'A2:D2', *option)
                cells = next(item['cells'] for item in page['items'] if item['kind'] == 'row')
                self.assertEqual(cells['A'], {'t': 'n', 'v': '1.5', 'fmt': '[h]:mm:ss', 'dur': '36:00:00'})
                self.assertEqual(cells['B'], {'t': 'n', 'v': None, 'f': 'SUM(1,2)', 'cache': 'missing'})
                self.assertEqual(cells['C'], {'t': 'n', 'v': '5', 'f': 'SUM(2,3)', 'cache': 'unverified'})
                self.assertEqual(cells['D'], '=1+1')
            preview = run('preview', 'stream.xlsx', '--sheet', 'Probe', '--range', 'A2:D2', '--streaming')
            self.assertEqual(preview['rows'][0]['cells']['A'], '36:00:00')
            self.assertEqual([f['cache_status'] for f in preview['formula_cells']], ['missing', 'unverified'])
            profile = run('pandas-profile', 'sparse.xlsx')['sheets']['Sheet']
            self.assertEqual(profile['shape'], {'rows': 40000, 'cols': 5})
            self.assertEqual(profile['numeric_stats']['Unnamed: 4']['mean'], 42.0)
            self.assertEqual(profile['null_columns']['Unnamed: 4']['count'], 39999)
            self.assertIn({'type': 'duplicate_rows', 'count': 39998}, profile['quality_findings'])
            results[name] = profile
            if name == 'tll-xlsx':
                rejected = run('pandas-profile', 'sparse-oversized.xlsx', expected=1)
                self.assertIn('1000005 dense cells', rejected['message'])
        self.assertEqual(results['tl-xlsx'], results['tll-xlsx'])

    def test_tl_xlsx_reads_creates_and_edits_from_isolated_install(self):
        entry = 'xlsx_cli.py'
        without_dependency = self.invoke('tl-xlsx', entry, 'run', 'check', expected=1)
        self.assertEqual('failed', json.loads(without_dependency.stdout)['status'])
        available = subprocess.run([sys.executable, '-I', '-B', '-c', 'import openpyxl, pandas'],
                                   env=self.env, capture_output=True, check=False, timeout=20)
        if available.returncode:
            self.skipTest('openpyxl/pandas not available to the selected interpreter with site enabled')

        def call(*args, **kwargs):
            response = self.invoke('tl-xlsx', entry, *args, site_packages=True, **kwargs)
            return json.loads(response.stdout)

        checked = call('run', 'check')
        self.assertEqual(checked['status'], 'ready')
        self.assertEqual(checked['task_write_check'], 'not_run')
        self.assertEqual(call('run', 'check', '--write')['task_write_check'], 'passed')
        spec = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'Code'}, 'B1': {'value': 'Amt'},
                                                      'A2': {'value': '001'}, 'B2': {'value': 12}}}]}
        (self.work / 'tl_spec.json').write_text(json.dumps(spec), encoding='utf-8')
        created = call('run', 'create', 'tl_spec.json', 'tl_out.xlsx', '--verbose')
        self.assertEqual(created['status'], 'calculated_subset')
        self.assertTrue(created['output_written'])
        paged = call('run', 'read', 'tl_out.xlsx', '--page-size', '2')
        self.assertEqual(paged['schema_version'], 'tl_xlsx_content_page_v1')
        self.assertTrue(paged['has_more'])
        next_args = paged['next_arguments']
        self.assertNotIn('next_cursor', paged)
        page2 = call('run', 'read', 'tl_out.xlsx', *next_args)
        self.assertEqual(page2['schema_version'], 'tl_xlsx_content_page_v1')
        summary = call('run', 'read', 'tl_out.xlsx', '--summary')
        self.assertEqual(summary['coverage'], 'overview_only_no_cell_values')
        prof = call('run', 'pandas-profile', 'tl_out.xlsx')
        self.assertEqual(prof['schema_version'], 'tl_xlsx_pandas_profile_v1')

    def test_tl_docx_reads_creates_and_edits_from_isolated_install(self):
        entry = 'tl_docx.py'
        without_dependency = self.invoke('tl-docx', entry, 'check', expected=1)
        self.assertEqual('error', json.loads(without_dependency.stdout)['status'])
        available = subprocess.run([sys.executable, '-I', '-B', '-c', 'import docx; assert docx.__version__ == "1.2.0"'],
                                   env=self.env, capture_output=True, check=False, timeout=20)
        if available.returncode:
            self.skipTest('python-docx 1.2.0 not available to the selected interpreter with site enabled')

        def call(*args, **kwargs):
            response = self.invoke('tl-docx', entry, *args, site_packages=True, **kwargs)
            return json.loads(response.stdout)

        self.assertEqual('environment-ok', call('check', '--write')['status'])
        styled = call('create', 'styled.docx', '--verbose', payload={
            'profile': 'academic', 'styles': {'body': {'size_pt': 13}},
            'page': {'margin_mm': 20},
            'blocks': [{'type': 'heading', 'level': 1, 'text': 'Styled section'},
                       {'type': 'paragraph', 'text': 'Styled content'}]})
        self.assertEqual('verified', styled['status'])
        self.assertEqual('verified', styled['result']['content_verification']['status'])
        summary = call('read', 'styled.docx', '--summary')
        self.assertEqual('Styled section', summary['records'][0]['text'])
        created = call('create', 'source.docx', payload={'blocks': [{'type': 'paragraph', 'text': '月报原文'}]})
        self.assertEqual('verified', created['status'])
        self.assertEqual('success', created['archive_status'])
        original = (self.work / 'source.docx').read_bytes()
        formatted = call('edit', 'source.docx', 'formatted.docx', payload={'operations': [
            {'type': 'format_run', 'paragraph_index': 0, 'run_index': 0,
             'expected_text': '月报原文', 'expected_run_text': '月报原文',
             'format': {'font_ascii': 'Arial', 'font_east_asia': '黑体', 'bold': True}}]})
        self.assertEqual('edited', formatted['status'])
        self.assertEqual(original, (self.work / 'source.docx').read_bytes())
        check_request = {'operations': [{'type': 'format_run', 'paragraph_index': 0, 'run_index': 0,
                         'expected_text': '月报原文', 'expected_run_text': '月报原文',
                         'format': {'font_ascii': 'Arial', 'font_east_asia': '黑体', 'bold': True}}]}
        task_before = fingerprints(self.work)
        checked = call('verify-format', 'source.docx', 'formatted.docx', payload=check_request)
        self.assertEqual('format_checked', checked['status'])
        self.assertEqual('captured_input_bytes', checked['scope'])
        self.assertEqual(task_before, fingerprints(self.work))
        same = call('verify-format', 'source.docx', 'source.docx', payload=check_request, expected=1)
        self.assertEqual('format_check_inputs_not_distinct', same['error_code'])
        from docx import Document  # Synthetic multi-paragraph, multi-run cell fixture.
        cell_document = Document()
        cell = cell_document.add_table(rows=1, cols=1).cell(0, 0)
        cell.paragraphs[0].add_run('left')
        cell.paragraphs[0].add_run('right')
        cell.add_paragraph('second')
        cell_document.save(self.work / 'cells.docx')
        cell_source = (self.work / 'cells.docx').read_bytes()
        anchor = {'table_index': 0, 'row_index': 0, 'cell_index': 0, 'paragraph_index': 0,
                  'run_index': 0, 'expected_text': 'leftright', 'expected_run_text': 'left'}
        cell_edited = call('edit', 'cells.docx', 'cells-edited.docx', payload={'operations': [
            dict(anchor, type='format_cell_run', format={'bold': True}),
            dict(anchor, type='replace_cell_run_text', text='updated')]})
        self.assertEqual('edited', cell_edited['status'])
        self.assertEqual(cell_source, (self.work / 'cells.docx').read_bytes())
        cell_result = Document(self.work / 'cells-edited.docx').tables[0].cell(0, 0)
        self.assertEqual(['updatedright', 'second'], [paragraph.text for paragraph in cell_result.paragraphs])
        self.assertTrue(cell_result.paragraphs[0].runs[0].bold)
        merged_document = Document()
        merged_cell = merged_document.add_table(rows=2, cols=2).cell(0, 0)
        merged_cell.merge(merged_document.tables[0].cell(1, 1)).text = 'Merged origin'
        merged_document.save(self.work / 'merged.docx')
        merge_request = {'operations': [{'type': 'format_cell_run', 'table_index': 0, 'row_index': 0,
                         'cell_index': 0, 'paragraph_index': 0, 'run_index': 0,
                         'expected_text': 'Merged origin', 'expected_run_text': 'Merged origin',
                         'expected_merge': {'grid_column': 0, 'colspan': 2, 'rowspan': 2},
                         'format': {'bold': True}}]}
        self.assertEqual('edited', call('edit', 'merged.docx', 'merged-formatted.docx', payload=merge_request)['status'])
        self.assertEqual('format_checked', call('verify-format', 'merged.docx', 'merged-formatted.docx',
                                               payload=merge_request)['status'])
        unsafe_xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                      '<w:body>' + '<w:sdt>' * 260 + '<w:p/>' + '</w:sdt>' * 260 + '</w:body></w:document>')
        with zipfile.ZipFile(BytesIO(original)) as before, zipfile.ZipFile(self.work / 'deep.docx', 'w') as after:
            for member in before.namelist():
                after.writestr(member, unsafe_xml.encode() if member == 'word/document.xml' else before.read(member))
        deep = call('read', 'deep.docx', '--max-output-bytes', '12000', expected=1)
        self.assertEqual('resource_limit_exceeded', deep['error_code'])
        self.assertFalse(deep['retryable'])
        story_document = Document()
        story_document.add_paragraph('Body')
        story_header = story_document.sections[0].header
        story_footer = story_document.sections[0].footer
        story_header.paragraphs[0].text = 'Header'
        story_footer.paragraphs[0].text = 'Footer'
        story_part = str(story_header.part.partname).lstrip('/')
        footer_part = str(story_footer.part.partname).lstrip('/')
        story_document.save(self.work / 'stories.docx')
        story_source = (self.work / 'stories.docx').read_bytes()
        story_anchor = {'part': story_part, 'paragraph_index': 0, 'run_index': 0,
                        'expected_text': 'Header', 'expected_run_text': 'Header'}
        story_edited = call('edit', 'stories.docx', 'stories-edited.docx', payload={'operations': [
            dict(story_anchor, type='format_story_run', format={'bold': True}),
            dict(story_anchor, type='replace_story_run_text', text='Updated header'),
            dict(story_anchor, type='replace_story_run_text', part=footer_part,
                 expected_text='Footer', expected_run_text='Footer', text='Updated footer')]})
        self.assertEqual('edited', story_edited['status'])
        self.assertEqual(story_source, (self.work / 'stories.docx').read_bytes())
        story_result = Document(self.work / 'stories-edited.docx')
        self.assertEqual('Updated header', story_result.sections[0].header.paragraphs[0].text)
        self.assertTrue(story_result.sections[0].header.paragraphs[0].runs[0].bold)
        self.assertEqual('Updated footer', story_result.sections[0].footer.paragraphs[0].text)
        with zipfile.ZipFile(BytesIO(story_source)) as before, zipfile.ZipFile(self.work / 'stories-edited.docx') as after:
            self.assertEqual(before.namelist(), after.namelist())
            self.assertEqual({story_part, footer_part}, {name for name in before.namelist() if before.read(name) != after.read(name)})
        call('edit', 'stories.docx', 'story-refused.docx', payload={'operations': [
            dict(story_anchor, type='format_story_run', format={'bold': True}),
            {'type': 'format_run', 'paragraph_index': 0, 'run_index': 0,
             'expected_text': 'Body', 'expected_run_text': 'Body', 'format': {'bold': True}}]}, expected=1)
        self.assertFalse((self.work / 'story-refused.docx').exists())
        paragraphs = ['Page row ' + str(index) + ' ' + 'x' * 80 for index in range(24)]
        call('create', 'paged report.docx', payload={'blocks': [{'type': 'paragraph', 'text': text} for text in paragraphs]})
        response = self.invoke('tl-docx', entry, 'read', 'paged report.docx', '--cache', '--max-output-bytes', '2500', site_packages=True)
        collected = []
        for _ in range(100):
            self.assertLessEqual(len(response.stdout.encode('utf-8')), 2500)
            page = json.loads(response.stdout)
            collected.extend(record['text'] for record in page['records'] if record['type'] == 'paragraph')
            self.assertNotIn('continuation', page)
            self.assertNotIn('next_cursor', page)
            options = page['next_arguments']
            if not page['has_more']:
                self.assertIsNone(options)
                self.assertEqual('released', page['cache']['status'])
                break
            self.assertIsInstance(options, list)
            self.assertNotIn('paged report.docx', options)
            response = self.invoke('tl-docx', entry, 'read', *options, '--', 'paged report.docx', site_packages=True)
        else:
            self.fail('Continuation did not terminate')
        self.assertEqual(paragraphs, collected)
        self.assertFalse(list(self.work.glob('.tl-docx-read-*.cache')))
        small = call('read', 'paged report.docx', '--max-output-bytes', '512', expected=1)
        self.assertEqual('output_budget_exceeded', small['error_code'])
        self.assertTrue(small['retryable'])
        self.assertIn('action', small['next_action'])
        usage = call('read', 'source.docx', '--content', '--full', expected=2)
        self.assertEqual('invalid_arguments', usage['error_code'])
        result = call('read', 'source.docx')
        self.assertEqual('content', result['view'])
        self.assertIn('月报原文', [item.get('text') for item in result['records']])
        detailed = call('read', 'source.docx', '--full')
        self.assertNotEqual('content', detailed['view'])
        self.assertTrue(any('path' in item for item in detailed['records']))
        content = call('read', 'source.docx', '--content')
        self.assertEqual('content', content['view'])
        self.assertIn('月报原文', [item.get('text') for item in content['records']])
        self.assertFalse(content['has_more'])
        spec = {'operations': [{'type': 'replace_run_text', 'paragraph_index': 0, 'run_index': 0,
                                'expected_text': '月报原文', 'expected_run_text': '月报原文', 'text': '月报修订'}]}
        edited = call('edit', 'source.docx', 'result.docx', '--verbose', payload=spec)
        self.assertEqual('edited', edited['status'])
        self.assertEqual('success', edited['archive_status'])
        self.assertTrue(edited['cleanup']['manifest_removed'])
        self.assertEqual(original, (self.work / 'source.docx').read_bytes())
        with zipfile.ZipFile(BytesIO(original)) as source, zipfile.ZipFile(self.work / 'result.docx') as target:
            self.assertEqual(source.namelist(), target.namelist())
            self.assertEqual(['word/document.xml'], [name for name in source.namelist() if source.read(name) != target.read(name)])
        comment = {'action': 'add', 'paragraph_index': 0, 'expected_text': '月报原文', 'anchor_text': '月报原文',
                   'text': '请核对', 'author': '复核人'}
        annotated = call('comments', 'source.docx', payload=comment)
        self.assertEqual('source_批注版.docx', annotated['output'])
        listed = call('comments', annotated['output'], payload={'action': 'list'})
        self.assertEqual('modern', listed['mode'])
        self.assertEqual('请核对', listed['comments'][0]['text'])
        # Exercise the three parity paths together through the installed public CLI.
        official = call('create', 'notice.docx', payload={'profile': 'official-basic', 'heading_numbering': 'chinese',
            'blocks': [{'type': 'heading', 'level': 1, 'text': '办理事项'},
                       {'type': 'list', 'ordered': True, 'list_id': 'steps', 'start': 3, 'items': ['复核']},
                       {'type': 'official_signature', 'issuer': '办公室', 'date': '2026年11月19日'},
                       {'type': 'section_break', 'break_type': 'next_page', 'page': {'orientation': 'landscape'}},
                       {'type': 'paragraph', 'text': '附件'}]})
        self.assertEqual('verified', official['status'])
        rows = call('read', 'notice.docx', '--full')['records']
        labels = {r['text']: r['numbering']['label'] for r in rows if r.get('type') == 'paragraph'
                  and 'label' in r.get('numbering', {})}
        self.assertEqual({'办理事项': '一、', '复核': '3.'}, labels)
        for word in ('办公室', '2026年11月19日', '附件'):
            self.assertTrue(any(r.get('text') == word for r in rows))
        state_request = {'id': listed['comments'][0]['id'], 'expected_text': '请核对'}
        closed = call('comments', annotated['output'], 'closed.docx', payload=dict(state_request, action='resolve'))
        self.assertTrue(call('comments', closed['output'], payload={'action': 'list'})['comments'][0]['resolved'])
        opened = call('comments', closed['output'], 'reopened.docx', payload=dict(state_request, action='reopen'))
        self.assertFalse(call('comments', opened['output'], payload={'action': 'list'})['comments'][0]['resolved'])
        risk = call('create', 'risks.docx', payload={'blocks': [{'type': 'page_break'}]})
        self.assertEqual('verified', risk['status'])
        audit = call('validate', 'risks.docx', '--strict-pagination', expected=2)
        self.assertTrue(audit['layout']['pagination_warnings'])
        structure = call('read', 'source.docx', '--format', 'structure', '--revisions', 'all', '--xml-part', 'word/document.xml')
        self.assertEqual(['word/document.xml'], [record['part'] for record in structure['records']])
        export = call('read', 'source.docx', '--report', '-o', 'report.json', '--delivery')
        self.assertEqual('exported', export['status'])
        self.assertEqual('success', export['archive_status'])
        self.assertEqual('report', json.loads((self.work / 'report.json').read_bytes())['view'])
        substituted = call('replace', 'source.docx', 'filled.docx', '--verbose',
                           payload={'replacements': [{'old': '月报原文', 'new': '月报填写'}]})
        self.assertEqual([1], substituted['result']['rule_counts'])
        self.assertEqual(original, (self.work / 'source.docx').read_bytes())

    def test_workflow_explicit_independent_providers_and_missing_refusal(self):
        workflow = 'table_workflow.py'
        roots = ['--xlsx-root', self.installs['xlsx'], '--et-root', self.installs['et']]
        self.invoke('table-workflow', workflow, 'check', *roots)
        self.workbook()
        (self.work / 'synthetic.et').write_bytes((self.work / 'source.xlsx').read_bytes())
        before = fingerprints(self.work)
        result = self.invoke('table-workflow', workflow, 'inspect', *roots,
                             payload={'files': [{'path': 'source.xlsx'}, {'path': 'synthetic.et'}]}, expected=3)
        data = json.loads(result.stdout)
        self.assertEqual(data['status'], 'partial')
        self.assertEqual(data['source_partial_count'], 1)
        self.assertEqual(data['files'][1]['source_status'], 'partial')
        self.assertTrue(data['files'][1]['source_issues'])
        self.assertEqual(len(data['files']), 2)
        self.assertEqual([item['sheets'][0]['name'] for item in data['files']], ['Data', 'Data'])
        missing = self.invoke('table-workflow', workflow, 'check', '--xlsx-root', self.work / 'missing-provider', expected=1)
        self.assertNotEqual(json.loads(missing.stdout)['status'], 'environment-ok')
        self.invoke('table-workflow', workflow, 'check', '--xlsx-root', self.installs['xlsx'],
                    '--et-root', self.work / 'missing-et-provider', expected=1)
        self.assertEqual(fingerprints(self.work), before)

    def test_table_workflow_explicit_tll_xlsx_provider_applies_and_delivers(self):
        legacy_python = os.environ.get('TLL_XLSX_TEST_PYTHON')
        if not legacy_python:
            self.skipTest('TLL_XLSX_TEST_PYTHON must identify a separate openpyxl 3.0.7 interpreter')
        missing = self.invoke('table-workflow', 'table_workflow.py', 'check', '--xlsx-root',
                              self.installs['tll-xlsx'], expected=1)
        self.assertIn('tll-xlsx deployment interpreter missing', missing.stdout)
        installation = tempfile.TemporaryDirectory(prefix='provisioned-', dir=self.root)
        self.addCleanup(installation.cleanup)
        provider = Path(installation.name) / 'tll-xlsx'
        shutil.copytree(self.installs['tll-xlsx'], provider)
        scripts = provider / 'scripts'
        scripts.chmod(0o755)
        slot = scripts / '.venv' / 'bin' / 'python'
        slot.parent.mkdir(parents=True)
        slot.write_text(f'#!/bin/sh\nexec {shlex.quote(legacy_python)} "$@"\n', encoding='utf-8')
        slot.chmod(0o555)
        scripts.chmod(0o555)
        self.addCleanup(scripts.chmod, 0o755)
        self.addCleanup(provider.chmod, 0o755)
        before = fingerprints(provider)

        def workflow(command, *args, payload=None):
            return json.loads(self.invoke('table-workflow', 'table_workflow.py', command,
                                          '--xlsx-root', provider, *args, payload=payload).stdout)

        checked = workflow('check', '--write')
        self.assertEqual(checked['status'], 'environment-ok')
        self.assertTrue(checked['task_writable'])
        self.assertEqual(checked['dependencies']['xlsx']['interface']['skill'], 'tll-xlsx')
        self.assertTrue(checked['dependencies']['xlsx']['interface']['verify_number_formats'])
        self.workbook()
        template = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': '机构'}, 'B1': {'value': '余额'},
                     'A2': {'value': '000123'}, 'B2': {'value': None, 'style': 4}, 'A3': {'value': '乙'}}}]}
        self.write_json('template.json', template)
        self.invoke('xlsx', 'xlsx_cli.py', 'run', 'create', 'template.json', 'target.xlsx')

        def region(filename):
            return {'path': filename, 'sha256': digest((self.work / filename).read_bytes()),
                    'sheet': 'Data', 'range': 'A1:B3', 'header_rows': '1', 'keys': [{'path': ['机构']}]}

        plan = {'schema_version': 'table_workflow_plan_v1',
                'sources': {'current': {**region('source.xlsx'), 'unit': '元', 'period': '2026-12',
                                        'repeated_keys': 'aggregate'}},
                'target': {**region('target.xlsx'), 'columns': [
                    {'column': {'path': ['余额']}, 'metric': 'current', 'unit': '元',
                     'period': '2026-12', 'decimals': 2, 'number_format': '0.00'}]},
                'metrics': [{'id': 'current', 'source': 'current', 'operation': 'sum',
                             'measure': {'path': ['金额']}, 'basis': '按机构汇总'}]}
        applied = workflow('apply', '--output', 'filled.xlsx', '--audit', 'audit.json', payload=plan)
        self.assertEqual(applied['verification'], 'written_package_and_inputs_passed')
        self.assertIs(applied['cleanup_complete'], True)
        for filename in ('filled.xlsx', 'audit.json'):
            self.assertEqual(applied['delivery'][filename]['archive_status'], 'success')
            self.assertIs(applied['delivery'][filename]['archive_verified'], True)
            self.assertEqual((self.work / filename).read_bytes(),
                             (self.work / 'output' / 'package-test' / filename).read_bytes())
        filled = json.loads(self.invoke('tll-xlsx', 'xlsx_cli.py', 'run', 'read', 'filled.xlsx',
                                        interpreter=legacy_python, site_packages=True).stdout)
        rows = [item['cells'] for item in filled['items'] if item['kind'] == 'row']
        self.assertEqual([rows[1]['A'], rows[1]['B']['v'], rows[2]['B']['v']], ['000123', '12.00', '8.00'])
        self.assertEqual([row['B']['fmt'] for row in rows[1:]], ['0.00', '0.00'])
        audit = json.loads((self.work / 'audit.json').read_bytes())
        self.assertEqual([write['number_format'] for write in audit['writes']], ['0.00', '0.00'])
        from openpyxl import load_workbook
        original = load_workbook(self.work / 'target.xlsx')
        generated = load_workbook(self.work / 'filled.xlsx')
        self.addCleanup(original.close)
        self.addCleanup(generated.close)
        before_cell, after_cell = original['Data']['B2'], generated['Data']['B2']
        for attr in ('font', 'fill', 'border', 'alignment', 'protection'):
            self.assertEqual(copy(getattr(before_cell, attr)), copy(getattr(after_cell, attr)), attr)
        for region in (plan['sources']['current'], plan['target']):
            self.assertEqual(digest((self.work / region['path']).read_bytes()), region['sha256'])
        self.assertEqual(fingerprints(provider), before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
