"""Repository-only acceptance of independently built runtime packages.

Run with Python >=3.12.11 / Expat >=2.6, -I -B, as a non-root user.
Every runtime is extracted separately, chmod read-only, and invoked from a fresh
outside task directory with an empty PATH. Runtime Python is never transformed.
Synthetic fixtures are not real WPS/ET samples or desktop visual acceptance.
The printed platform is the only tested platform; Linux/Windows, client rendering,
network isolation at OS level and host/model delivery are not certified here.
"""
import hashlib
from base64 import b64decode
import importlib.util
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree
import xml.parsers.expat as expat
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_ROOT = Path(os.environ.get('PSL_FIXTURE_SOURCE_ROOT', ROOT))
DOCUMENT_CASES = runpy.run_path(str(Path(__file__).with_name('runtime_package_document_cases.py')))
NAMES = ('document-navigation', 'dps', 'et', 'general-writing', 'ofd', 'pptx',
         'skill-development-standards', 'tl-docx', 'tl-pdf', 'tl-pptx', 'tll-xlsx', 'wps')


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
    """Fingerprint source, archives and installed package bytes with SHA-256."""
    return hashlib.sha256(data).hexdigest()


def fingerprints(root):
    """Snapshot eligible files below a directory without reading private fonts."""
    # Private installation fonts must not be inspected or redistributed.
    return {p.relative_to(root).as_posix(): digest(p.read_bytes())
            for p in root.rglob('*') if p.is_file()
            and ('user_fonts' not in p.parts or p.name == 'NOTICE.txt') and '__pycache__' not in p.parts}


def builder():
    """Load the repository packager used to construct our installation fixtures."""
    spec = importlib.util.spec_from_file_location('all_runtime_packager', ROOT / 'tools/package_skills.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SkillRuntimePackages(unittest.TestCase):
    """Accept separate read-only runtime packages using synthetic task fixtures."""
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
                if not path.is_symlink():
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
                if not path.is_symlink():
                    path.chmod(0o755 if path.is_dir() else 0o644)
            cls.temp.cleanup()

    def setUp(self):
        self.task = tempfile.TemporaryDirectory(prefix='task-', dir=self.root)
        self.addCleanup(self.task.cleanup)
        self.work = Path(self.task.name)
        self.env = {'PATH': '', 'HOME': str(self.work), 'TMPDIR': str(self.work),
                    'PYTHONIOENCODING': 'utf-8',
                    'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [{'name': 'questionId', 'value': 'package-test'}]})}
        self._python_roots = {}
        self._tll_xlsx_interpreter = None

    def tll_xlsx_python(self):
        """Select an interpreter that has the pinned TLL-XLSX dependencies."""
        if self._tll_xlsx_interpreter is not None:
            return self._tll_xlsx_interpreter
        interpreter = os.environ.get('TLL_XLSX_TEST_PYTHON') or sys.executable
        if not Path(interpreter).is_absolute() or not os.access(interpreter, os.X_OK):
            self.skipTest('A usable interpreter with openpyxl==3.0.7 and pandas==2.3.3 is unavailable')
        probe = subprocess.run(
            [interpreter, '-I', '-B', '-c',
             'import json, openpyxl, pandas, sys, sysconfig\n'
             'print(json.dumps({"python": sys.version.split()[0], '
             '"openpyxl": openpyxl.__version__, "pandas": pandas.__version__, '
             '"site_paths": [sysconfig.get_path(key) for key in ("purelib", "platlib")] + [sys.prefix]}))'],
            capture_output=True, check=False, text=True, timeout=20, env=self.env,
        )
        if probe.returncode:
            self.skipTest('The selected interpreter cannot import the pinned TLL-XLSX dependencies')
        info = json.loads(probe.stdout)
        if (info['openpyxl'], info['pandas']) != ('3.0.7', '2.3.3'):
            self.skipTest('The selected interpreter does not provide openpyxl==3.0.7 and pandas==2.3.3')
        self._tll_xlsx_interpreter = interpreter
        self._python_roots[interpreter] = [path for path in info['site_paths'] if path]
        return interpreter

    def run_tll_python(self, code, *args):
        """Run test fixture code in the pinned TLL-XLSX interpreter."""
        result = subprocess.run(
            [self.tll_xlsx_python(), '-I', '-B', '-c', code, *map(str, args)], cwd=self.work,
            env=self.env, capture_output=True, check=False, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def site_roots(self, interpreter):
        """Return only site paths belonging to the subprocess interpreter."""
        if interpreter not in self._python_roots:
            probe = subprocess.run(
                [interpreter, '-I', '-B', '-c',
                 'import json, sys, sysconfig\n'
                 'print(json.dumps('
                 '[sysconfig.get_path(key) for key in ("purelib", "platlib")] + [sys.prefix]))'],
                capture_output=True, check=False, text=True, timeout=20, env=self.env,
            )
            self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)
            self._python_roots[interpreter] = [path for path in json.loads(probe.stdout) if path]
        return self._python_roots[interpreter]

    def invoke(self, name, script, *args, payload=None, expected=0, site_packages=False, interpreter=None):
        """Run one installed command with an isolated task directory and verify its exit code."""
        site_packages = site_packages or name == 'et'
        allowed = {name}
        if name == 'skill-development-standards':
            allowed.update(NAMES)
        if name == 'tll-xlsx' and script == 'run_xlsx_task.py' and ('--from-et' in args or '--et-plan' in args or '--from-et-edit' in args):
            if self.installs['et'].parent == self.installs[name].parent:
                allowed.add('et')
        denied = [str(ROOT.resolve())] + [str(path.resolve()) for key, path in self.installs.items() if key not in allowed]
        allowed_paths = []
        selected_interpreter = interpreter or sys.executable
        if site_packages:
            allowed_paths = [os.path.realpath(p) for p in self.site_roots(selected_interpreter)]
        flags = ['-I', '-B'] if site_packages else ['-I', '-S', '-B']
        result = subprocess.run([selected_interpreter, *flags, '-c', RUNTIME_GUARD,
                                 str(self.installs[name] / 'scripts' / script), json.dumps(denied),
                                 json.dumps(allowed_paths), *map(str, args)], cwd=self.work, env=self.env, text=True,
                                input=None if payload is None else json.dumps(payload, ensure_ascii=False),
                                capture_output=True, timeout=90, check=False)
        self.assertIn(result.returncode, expected if isinstance(expected, tuple) else (expected,),
                      f'{name}/{script}: exit={result.returncode}\nstdout={result.stdout}\nstderr={result.stderr}')
        return result

    def write_json(self, name, value):
        """Write a UTF-8 JSON fixture in this test’s fresh task directory."""
        (self.work / name).write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')

    def workbook(self, output='source.xlsx'):
        """Create a small installed TLL-XLSX workbook with text identifiers and amounts."""
        spec = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': '机构'}, 'B1': {'value': '金额'},
                'A2': {'value': '000123'}, 'B2': {'value': 12}, 'A3': {'value': '乙'}, 'B3': {'value': 8}}}]}
        self.write_json('spec.json', spec)
        self.invoke('tll-xlsx', 'stdlib_xlsx.py', 'create', 'spec.json', output,
                    interpreter=self.tll_xlsx_python(), site_packages=True)
        return spec

    def test_report_context_from_readonly_packages(self):
        """Both independent packages must expose saved report notes through ordinary reads."""
        self.workbook()
        with zipfile.ZipFile(self.work/'source.xlsx') as original:
            parts = {name: original.read(name) for name in original.namelist()}
        key = 'xl/worksheets/sheet1.xml'
        sheet = ElementTree.fromstring(parts[key])
        namespace = sheet.tag.split('}')[0]+'}'
        footer = ElementTree.SubElement(sheet, namespace+'headerFooter')
        ElementTree.SubElement(footer, namespace+'oddFooter').text = '按万元列报'
        parts[key] = ElementTree.tostring(sheet, encoding='utf-8')
        for skill, suffix in [('et', 'et'), ('tll-xlsx', 'xlsx')]:
            path = self.work/('report.'+suffix)
            with zipfile.ZipFile(path, 'w') as package:
                for name, raw in parts.items():
                    package.writestr(name, raw)
            before = hashlib.sha256(path.read_bytes()).digest()
            if suffix == 'et':
                result = self.invoke(skill, 'et_cli.py', 'run', path.name, expected=(0, 3))
            else:
                result = self.invoke(skill, 'xlsx_cli.py', 'run', 'read', path.name, interpreter=self.tll_xlsx_python(), site_packages=True, expected=(0, 3))
            items = json.loads(result.stdout)['items']
            self.assertEqual([item['data']['text'] for item in items if item['kind'] == 'print_text'], ['按万元列报'])
            self.assertEqual(before, hashlib.sha256(path.read_bytes()).digest())

    def test_business_conversion_from_readonly_packages(self):
        """Check isolated providers, source fingerprints and explicit unit conversions."""
        self.workbook()
        data = (self.work/'source.xlsx').read_bytes()
        (self.work/'source.et').write_bytes(data)
        for name, filename, script in [('et', 'source.et', 'et_cli.py'), ('tll-xlsx', 'source.xlsx', 'run_xlsx_task.py')]:
            options = {'site_packages': True, 'interpreter': self.tll_xlsx_python()} if name == 'tll-xlsx' else {}
            report = self.invoke(name, script, 'compute', '--business', filename, '--sheet', 'Data', '--range', 'A1:B3', '--header-rows', '1', expected=3, **options)
            self.assertEqual(json.loads(report.stdout)['items'][1]['counts']['unknown_unit'], 2)
            source = dict(file=filename, sheet='Data', range='A1:B3', header_rows=1, sha256=json.loads(report.stdout)['sha256'],
                          types={'金额': dict(type='amount', default_unit='万元', target_unit='元')})
            query = {'schema_version': 'tabular_compute_v1', 'sources': {'f': source}, 'from': 'f', 'aggregates': {'金额': dict(op='sum', column='金额')}}
            result = json.loads(self.invoke(name, script, 'compute', payload=query, **options).stdout)
            self.assertEqual(result['reconciliation']['control_totals']['金额'], '200000')
            check = dict(query, verification=dict(matched_rows=2, control_totals={'金额': '200000'}))
            review = self.invoke(name, script, 'compute', '--review', payload=check, expected=3, **options)
            self.assertEqual(json.loads(review.stdout)['metrics']['金额']['comparison'], 'matched')
            probe = self.invoke(name, script, 'compute', '--probe', filename, '--intent', 'cells', '--range', 'B2', expected=(0, 3), **options)
            self.assertEqual(json.loads(probe.stdout)['recommendation']['entry'], 'preview')
            self.assertFalse(result['safe_for_automatic_handoff'])
            self.assertEqual((self.work/filename).read_bytes(), data)

    def test_tll_xlsx_sort_from_readonly_package(self):
        """Deliver a sorted copy without the source tree or another Skill."""
        self.workbook()
        source = (self.work / 'source.xlsx').read_bytes()
        result = self.invoke('tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--sort', 'source.xlsx', '--output', 'sorted.xlsx',
                             payload={'sheet': 'Data', 'range': 'A1:B3', 'sort': [{'header': '金额'}]},
                             interpreter=self.tll_xlsx_python(), site_packages=True)
        receipt = json.loads(result.stdout)
        self.assertTrue(receipt['business_content_verified'])
        self.assertTrue(receipt['format_preservation']['verified'])
        self.assertEqual(receipt['content_summary']['moved_rows'], 2)
        filtered = self.invoke('tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--rows', 'source.xlsx', '--output', 'selected.xlsx',
                               payload={'sheet': 'Data', 'range': 'A1:B3', 'filters': [{'column': 'B', 'op': 'lt', 'value': 10}]},
                               interpreter=self.tll_xlsx_python(), site_packages=True)
        self.assertTrue(json.loads(filtered.stdout)['format_preservation']['verified'])
        self.assertEqual((self.work / 'selected.xlsx').read_bytes(), (self.work / 'output/package-test/selected.xlsx').read_bytes())
        self.run_tll_python('from openpyxl import load_workbook\n'
                           'assert list(load_workbook("selected.xlsx")["Data"].values) == [("机构","金额"),("乙",8)]')
        self.assertEqual(source, (self.work / 'source.xlsx').read_bytes())
        self.assertEqual((self.work / 'sorted.xlsx').read_bytes(), (self.work / 'output/package-test/sorted.xlsx').read_bytes())
        self.run_tll_python('from openpyxl import load_workbook\n'
                            'assert list(load_workbook("sorted.xlsx")["Data"].values) == [("机构","金额"),("乙",8),("000123",12)]')

    def test_presentation_notice_runtime_copies_match(self):
        relative = Path('scripts/pptx_ai_notice.py')
        self.assertEqual((self.installs['pptx'] / relative).read_bytes(),
                         (self.installs['tl-pptx'] / relative).read_bytes())

    def test_all_packages_exact_untransformed_and_readonly(self):
        """Verify manifest bytes, test exclusion and enforced read-only installations."""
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

    def test_wps_native_chart_from_readonly_package(self):
        """Read saved native chart data through the isolated WPS entry."""
        fixture_dir = FIXTURE_ROOT / 'skills/wps/scripts/test'
        scripts = ROOT / 'skills/wps/scripts'
        code = ('import sys; from pathlib import Path\n'
                'sys.path[:0] = sys.argv[1:]\n'
                'from test_wps_ooxml_objects import native_package\n'
                "Path('chart.docx').write_bytes(native_package())\n")
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(fixture_dir), str(scripts)],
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

    def test_wps_create_read_edit(self):
        """Create, read and reflow an RTF-backed WPS document through installed commands."""
        self.invoke('wps', 'run_wps_task.py', 'check')
        self.invoke('wps', 'read_wps.py', '--check')
        created = self.invoke('wps', 'run_wps_task.py', 'create', 'source.wps', '--ai-notice',
                              payload={'blocks': [{'type': 'paragraph', 'text': '合同 ABC'}]})
        self.assertTrue(json.loads(created.stdout)['ai_notice_verified'])
        original = (self.work / 'source.wps').read_bytes()
        self.assertIn('合同 ABC', self.invoke('wps', 'read_wps.py', 'source.wps', expected=3).stdout)
        preset = json.loads(self.invoke('wps', 'read_wps.py', 'source.wps', '--profile', 'review',
                                        '--check-preset', 'official', expected=3).stdout)['preset_check']
        self.assertEqual(preset['status'], 'incomplete')
        self.assertEqual(preset['violations'], [])
        self.assertGreater(preset['summary']['categories']['sections']['passed'], 0)
        edited = self.invoke('wps', 'run_wps_edit.py', 'text', 'source.wps', 'edited.wps', '--find', 'ABC', '--replace', 'XYZ', '--ai-notice')
        self.assertTrue(json.loads(edited.stdout)['ai_notice_verified'])
        recovered = json.loads(self.invoke('wps', 'read_wps.py', 'edited.wps', '--include-related', '--profile', 'full',
                                           '--reading-mode', 'standard', expected=3).stdout)
        self.assertEqual(recovered['text'], '合同 XYZ')
        self.assertIn('本内容由AI生成，仅供参考。', recovered['related_stories'][0]['text'])
        self.assertEqual((self.work / 'source.wps').read_bytes(), original)

    def test_wps_reads_stored_png_from_readonly_package(self):
        """Retrieve stored PNG bytes from an installed WPS reader without rendering."""
        # Fixture builder belongs to the source tests. The runtime process
        # reads the resulting bytes from its task directory with no repository access.
        fixture_dir = str(FIXTURE_ROOT / 'skills/wps/scripts/test')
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
        """Check that WPS-table merge groups survive isolated readback."""
        fixture_code = (
            'from pathlib import Path\n'
            'import sys\n'
            'sys.path[:0] = sys.argv[1:3]\n'
            'from test_wps_msdoc_table_groups import grouped_fixture\n'
            "Path('tables.doc').write_bytes(grouped_fixture())\n"
        )
        fixture_dir = FIXTURE_ROOT / 'skills/wps/scripts/test'
        scripts = ROOT / 'skills/wps/scripts'
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture_code, str(fixture_dir), str(scripts)],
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
        """Preserve the owning parent row and cell for a nested WPS table."""
        fixture_code = (
            'from pathlib import Path\n'
            'import sys\n'
            'sys.path[:0] = sys.argv[1:3]\n'
            'from test_wps_nested_tables import props, papx_document, cfb_payload\n'
            "Path('nested.doc').write_bytes(cfb_payload(papx_document("
            "('P\\r', props(1)), ('A\\r', props(2, cell=True)), ('\\r', props(2, row=True)),"
            "('Q\\x07', props(1)), ('\\x07', props(1, row=True)), ('\\r', b''))))\n"
        )
        fixture_dir = FIXTURE_ROOT / 'skills/wps/scripts/test'
        scripts = ROOT / 'skills/wps/scripts'
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture_code, str(fixture_dir), str(scripts)],
                       cwd=self.work, env=self.env, capture_output=True, check=True, timeout=10)
        original = (self.work / 'nested.doc').read_bytes()
        response = self.invoke('wps', 'read_wps.py', 'nested.doc', '--profile', 'full', expected=3)
        cell = json.loads(response.stdout)['binary_table_structure']['nested_row_evidence']['rows'][0]['cells'][0]
        table = cell['nested_tables'][0]['tables'][0]
        self.assertEqual(table['grouping_status'], 'stored')
        self.assertEqual(table['parent_cell_source'], cell['source'])
        self.assertEqual((self.work / 'nested.doc').read_bytes(), original)

    def test_wps_reads_chart_caches_from_readonly_package(self):
        """Read saved OOXML chart values and text from its WPS document container."""
        fixture_code = (
            'from pathlib import Path\n'
            'import sys\n'
            'sys.path[:0] = sys.argv[1:3]\n'
            'from test_wps_binary_charts import chart_fixture, chart_package\n'
            "Path('charts.wps').write_bytes(chart_fixture(floating=chart_package(), inline=chart_package(values='')))\n"
        )
        fixture_dir = FIXTURE_ROOT / 'skills/wps/scripts/test'
        scripts = ROOT / 'skills/wps/scripts'
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture_code, str(fixture_dir), str(scripts)],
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
        """Use the installed ET reader and analyzer on a synthetic OOXML workbook."""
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
        """Return accessible chart caches through the default ET content view."""
        fixture_dir = FIXTURE_ROOT / 'skills/et/scripts/test'
        scripts = ROOT / 'skills/et/scripts'
        code = ('import sys; from pathlib import Path\n'
                'sys.path[:0] = sys.argv[1:]\n'
                'from test_et_visible_content import chart_package\n'
                "Path('chart.et').write_bytes(chart_package())\n")
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(fixture_dir), str(scripts)],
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
        """Read synthetic BIFF8 content and report compatibility gaps in isolation."""
        fixture_root = FIXTURE_ROOT / 'skills/et/scripts/test'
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
        """Extract selected OFD text from a read-only installation and leave task files intact."""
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
        """Create a native PPTX from SVG and verify the saved slide via the installed reader."""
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
        """Reassemble bounded slide fragments and compare them with the full structured result."""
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

    def test_tll_xlsx_archive_and_protected_input(self):
        """Archive a verified workbook in TLL-XLSX while protecting source inputs."""
        (self.work / 'input.txt').write_bytes(b'protected input')
        (self.work / 'final.txt').write_bytes(b'verified result')
        archived = self.invoke('tll-xlsx', 'archive_delivery.py', 'final.txt', '--protect-input', 'input.txt',
                               '--sha256', digest(b'verified result'))
        self.assertEqual(json.loads(archived.stdout)['archive_status'], 'success')
        self.assertEqual((self.work / 'input.txt').read_bytes(), b'protected input')
        self.assertEqual((self.work / 'output/package-test/final.txt').read_bytes(), b'verified result')

    def test_standards_checks_all_independent_packages(self):
        """Apply the strict Skill structure check to every installed package."""
        for name, installed in self.installs.items():
            with self.subTest(skill=name):
                self.invoke('skill-development-standards', 'check_skill.py', installed, '--strict')

    def test_bank_writing_complete_reference_closure(self):
        """Ensure the writing runtime distributes the complete documented set of references."""
        skill = self.installs['general-writing']
        source = ROOT / 'skills/general-writing'
        expected = {p.relative_to(source).as_posix() for p in (source / 'references').rglob('*') if p.is_file()}
        self.assertTrue(expected)
        self.assertTrue(expected.issubset(self.before['general-writing']))
        for path in skill.rglob('*.md'):
            for relative in re.findall(r'<skill-root>/([A-Za-z_][A-Za-z0-9_./-]*)', path.read_text(encoding='utf-8')):
                self.assertTrue((skill / relative.rstrip('.')).exists(), f'{path.name}: missing {relative}')

    def test_dps_isolated_content_and_current_edit(self):
        """Read DPS content in isolation and follow the current legacy presentation edit."""
        fixture_path = FIXTURE_ROOT / 'skills/dps/scripts/test/dps_fixtures.py'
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
        """Read synthetic PDF content without modifying the isolated task inputs."""
        DOCUMENT_CASES['exercise_pdf_package'](self, fingerprints, fixture_root=FIXTURE_ROOT)

    def test_tll_xlsx_pinned_dependency_read_write_and_profile(self):
        """Check workbook creation, readback and profiles with the pinned dependencies."""
        entry = 'xlsx_cli.py'
        dependencies = json.loads(self.invoke('tll-xlsx', entry, 'capabilities').stdout)
        self.assertEqual(dependencies['skill'], 'tll-xlsx')
        self.assertEqual(dependencies['dependencies'], ['openpyxl==3.0.7', 'pandas==2.3.3'])
        missing = self.invoke('tll-xlsx', entry, 'run', 'check', expected=1)
        self.assertEqual(json.loads(missing.stdout)['status'], 'failed')
        tll_python = self.tll_xlsx_python()

        def call(script, *args, **kwargs):
            response = self.invoke('tll-xlsx', script, *args, site_packages=True,
                                   interpreter=tll_python, **kwargs)
            return json.loads(response.stdout)

        checked = call(entry, 'run', 'check', '--write')
        self.assertEqual(checked['dependencies'], {'openpyxl': '3.0.7', 'pandas': '2.3.3'})
        self.assertEqual(checked['task_write_check'], 'passed')
        legacy_cells = {f'A{row}': {'value': 'data中' * 70} for row in range(1, 80)}
        call('run_xlsx_task.py', '--ai-notice', '--create', 'long-legacy.xlsx',
             payload={'sheets': [{'name': 'Data', 'cells': legacy_cells}]})
        legacy_view = self.invoke('tll-xlsx', entry, 'run', 'read', 'long-legacy.xlsx', '--legacy-view',
                                  site_packages=True, interpreter=tll_python)
        self.assertGreater(len(legacy_view.stdout), 12000)
        self.assertLessEqual(len(legacy_view.stdout.encode('utf-8')), 32768)
        self.assertEqual('xlsx_read_view_v1', json.loads(legacy_view.stdout)['schema_version'])
        cells = {'A1': {'value': 'Code'}, 'B1': {'value': 'Actual'}, 'C1': {'value': 'Target'},
                 'D1': {'value': 'Rate'}, 'A2': {'value': '001'}, 'A3': {'value': '002'},
                 'B2': {'value': 78}, 'B3': {'value': -78}, 'C2': {'value': 100}, 'C3': {'value': 100},
                 'D2': {'formula': 'B2/C2', 'number_format': '0.##%'},
                 'D3': {'formula': 'B3/C3', 'number_format': '0.##%;[Red](0.00%);0%'}}
        chart = {'type': 'column', 'title': 'Performance', 'data': 'B1:B3', 'categories': 'A2:A3',
                 'titles_from_data': True, 'anchor': 'F2'}
        spec = {'sheets': [{'name': 'Data', 'cells': cells, 'charts': [chart]}]}
        output = 'tll-xlsx.xlsx'
        receipt = call('run_xlsx_task.py', '--ai-notice', '--create', output, payload=spec)
        self.assertEqual(receipt['archive_status'], 'success')
        self.assertTrue(receipt['archive_verified'])
        self.assertTrue(receipt['cleanup_complete'])
        self.assertEqual(receipt['sha256'], digest((self.work / output).read_bytes()))
        self.assertTrue(receipt['same_turn_edit_ready'])
        main = self.work / output
        archive_dir = self.work / 'output' / 'package-test'
        archived = archive_dir / output
        original = main.read_bytes()
        before = {path.name for path in archive_dir.iterdir()}
        repeated = call('run_xlsx_task.py', '--ai-notice', '--create', output, payload=spec, expected=1)
        self.assertIn('already exists', repeated['message'])
        self.assertEqual(main.read_bytes(), original)
        self.assertEqual(archived.read_bytes(), original)
        self.assertEqual({path.name for path in archive_dir.iterdir()}, before)
        self.assertEqual(list(self.work.glob(main.stem + '_第*版.xlsx')), [])
        page = call(entry, 'run', 'read', output)
        self.assertEqual(page['status'], 'ok')
        notice_check = self.run_tll_python(
            'import json\n'
            'from openpyxl import load_workbook\n'
            'book = load_workbook("tll-xlsx.xlsx", data_only=True)\n'
            'notice = book["AI生成声明"]\n'
            'values = [str(value) for row in notice.iter_rows(values_only=True) '
            'for value in row if value is not None]\n'
            'print(json.dumps(values, ensure_ascii=False))\n'
            'book.close()\n'
        )
        self.assertIn('本内容由AI生成，仅供参考。', json.loads(notice_check.stdout))
        rows = {item['row']: item['cells'] for item in page['items'] if item['kind'] == 'row'}
        self.assertEqual(rows[2]['A'], '001')
        self.assertEqual(rows[2]['D']['pct'], '78%')
        self.assertEqual(rows[3]['D']['pct'], '(78.00%)')
        self.assertTrue(any(item['kind'] == 'chart' for item in page['items']))
        profile = call(entry, 'run', 'pandas-profile', output, '--sheet', 'Data')
        self.assertEqual(profile['status'], 'ok')
        self.assertEqual(profile['sheets']['Data']['shape'], {'rows': 2, 'cols': 4})

        patch_payload = {'arguments': ['edit', 'tll-xlsx.xlsx', '@patch', 'tll-edited.xlsx'],
                         'configs': {'patch': {'sheets': [{'name': 'Data', 'cells': {'B2': {'value': 81}}}]}}}
        edited = call('run_xlsx_task.py', '--ai-notice', payload=patch_payload)
        self.assertTrue(edited['archive_verified'])
        page = call(entry, 'run', 'read', 'tll-edited.xlsx')
        changed = next(item['cells']['D'] for item in page['items'] if item['kind'] == 'row' and item['row'] == 2)
        self.assertEqual(changed['pct'], '81%')
        continued = call('run_xlsx_task.py', '--ai-notice', '--continue-edit',
                         edited['output'], edited['sha256'],
                         payload={'sheets': [{'name': 'Data', 'cells': {'B2': {'value': 82}}}]})
        self.assertEqual(continued['output'], edited['output'])
        self.assertTrue(continued['same_turn_edit_ready'])
        self.assertTrue(continued['archive_verified'])
        latest = (self.work / edited['output']).read_bytes()
        self.assertEqual(continued['sha256'], digest(latest))
        self.assertEqual((self.work / 'output' / 'package-test' / edited['output']).read_bytes(), latest)
        self.assertFalse(list(self.work.glob('tll-edited_第*版.xlsx')))

        self.write_json('defined-names-spec.json', {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': '012'}}}]})
        call('stdlib_xlsx.py', 'create', 'defined-names-spec.json', 'defined-names.xlsx')
        with zipfile.ZipFile(self.work / 'defined-names.xlsx') as source:
            members = {member.filename: source.read(member) for member in source.infolist()}
        workbook_xml = ElementTree.fromstring(members['xl/workbook.xml'])
        workbook_ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
        defined_names = ElementTree.SubElement(workbook_xml, workbook_ns + 'definedNames')
        global_name = ElementTree.SubElement(defined_names, workbook_ns + 'definedName', {'name': 'GlobalRate'})
        global_name.text = '0.5'
        local_name = ElementTree.SubElement(defined_names, workbook_ns + 'definedName',
                                            {'name': 'LocalLabel', 'localSheetId': '0'})
        local_name.text = "'Data'!$A$1"
        members['xl/workbook.xml'] = ElementTree.tostring(workbook_xml, encoding='utf-8', xml_declaration=True)
        with zipfile.ZipFile(self.work / 'defined-names.xlsx', 'w', zipfile.ZIP_DEFLATED) as destination:
            for member, content in members.items():
                destination.writestr(member, content)
        page = call(entry, 'run', 'read', 'defined-names.xlsx')
        scopes = {item['data']['name']: item['data']['scope'] for item in page['items'] if item['kind'] == 'defined_name'}
        self.assertEqual(scopes, {'GlobalRate': 'workbook', 'LocalLabel': 'Data'})

    def test_shared_xlsx_sheet_hints_report_widths_and_layout_check(self):
        """Verify worksheet hints, report widths and layout checks in TLL-XLSX."""
        tll_python = self.tll_xlsx_python()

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

        def run(script, *args, expected=0, payload=None):
            return self.invoke('tll-xlsx', script, *args, interpreter=tll_python, site_packages=True,
                               expected=expected, payload=payload)

        baseline, output = 'tll-default.xlsx', 'tll-wider.xlsx'
        for filename, create in ((baseline, spec), (output, explicit)):
            receipt = json.loads(run('run_xlsx_task.py', '--ai-notice-cell', '附表', 'C1', '--create', filename,
                                     payload=create).stdout)
            self.assertIs(receipt['archive_verified'], True)
            self.assertIs(receipt['cleanup_complete'], True)
        inspect_code = (
            'import json, sys\n'
            'from openpyxl import load_workbook\n'
            'reports = {}\n'
            'for filename in sys.argv[1:]:\n'
            '    book = load_workbook(filename)\n'
            '    progress = book["进度"]\n'
            '    appendix = book["附表"]\n'
            '    reports[filename] = {"widths": [progress.column_dimensions[col].width for col in "ABD"], '
            '"progress_c": progress.column_dimensions["C"].width, '
            '"appendix_a": appendix.column_dimensions["A"].width, "a4": progress["A4"].value, '
            '"notice_cell": appendix["C1"].value}\n'
            '    book.close()\n'
            'print(json.dumps(reports, ensure_ascii=False))\n'
        )
        inspect = self.run_tll_python(inspect_code, baseline, output)
        layouts = json.loads(inspect.stdout)
        self.assertEqual(layouts[output]['widths'], [19, 31, 35.5])
        self.assertEqual(layouts[output]['progress_c'], layouts[baseline]['progress_c'])
        self.assertEqual(layouts[output]['appendix_a'], layouts[baseline]['appendix_a'])
        self.assertEqual(layouts[output]['a4'], '001')
        self.assertEqual(layouts[output]['notice_cell'], '本内容由AI生成，仅供参考。')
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
        rejected_name = 'tll-invalid-width.xlsx'
        failure = json.loads(run('run_xlsx_task.py', '--ai-notice', '--create', rejected_name,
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

    def test_tll_xlsx_streaming_and_sparse_profiles(self):
        """Verify formula caches, streaming reads and sparse-profile bounds in TLL-XLSX."""
        tll_python = self.tll_xlsx_python()
        self.run_tll_python(
            'from openpyxl import Workbook\n'
            'book = Workbook()\n'
            'sheet = book.active\n'
            'sheet.title = "Probe"\n'
            'sheet.append(["Elapsed", "Missing cache", "Saved cache", "Literal"])\n'
            'sheet["A2"] = 1.5\n'
            'sheet["A2"].number_format = "[h]:mm:ss"\n'
            'sheet["B2"] = "=SUM(1,2)"\n'
            'sheet["C2"] = "=SUM(2,3)"\n'
            'sheet["D2"] = "=1+1"\n'
            'sheet["D2"].data_type = "s"\n'
            'book.save("stream-source.xlsx")\n'
            'book.close()\n'
        )
        source = self.work / 'stream-source.xlsx'
        namespace = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
        with zipfile.ZipFile(source) as original, zipfile.ZipFile(self.work / 'stream.xlsx', 'w') as updated:
            for member in original.infolist():
                data = original.read(member)
                if member.filename == 'xl/worksheets/sheet1.xml':
                    root = ElementTree.fromstring(data)
                    for coordinate, formula in (('B2', 'SUM(1,2)'), ('C2', 'SUM(2,3)')):
                        cell = root.find(f".//{namespace}c[@r='{coordinate}']")
                        formula_element = cell.find(namespace + 'f')
                        formula_element.attrib.update({'t': 'array', 'ref': coordinate})
                        formula_element.text = formula
                    missing_cache = root.find(f".//{namespace}c[@r='B2']/{namespace}v")
                    missing_cache.text = None
                    cache_cell = root.find(f".//{namespace}c[@r='C2']")
                    cache_cell.find(namespace + 'v').text = '5'
                    data = ElementTree.tostring(root, encoding='utf-8')
                updated.writestr(member, data)
        self.run_tll_python(
            'from openpyxl import Workbook\n'
            'book = Workbook()\n'
            'sheet = book.active\n'
            'sheet["A1"] = "Code"\n'
            'sheet["E40001"] = 42\n'
            'book.save("sparse.xlsx")\n'
            'sheet["E200001"] = 12\n'
            'book.save("sparse-oversized.xlsx")\n'
            'book.close()\n'
        )

        def run(*args, expected=0):
            return json.loads(self.invoke('tll-xlsx', 'xlsx_cli.py', 'run', *args, expected=expected,
                                          interpreter=tll_python, site_packages=True).stdout)

        for option in ((), ('--streaming',)):
            page = run('read', 'stream.xlsx', '--sheet', 'Probe', '--range', 'A2:D2', *option)
            cells = next(item['cells'] for item in page['items'] if item['kind'] == 'row')
            self.assertEqual(cells['A'], {'t': 'n', 'v': '1.5', 'fmt': '[h]:mm:ss', 'dur': '36:00:00'})
            status = 'unresolved' if option else 'array_source'
            self.assertEqual(cells['B'], {
                't': 'n', 'v': None, 'f': 'SUM(1,2)', 'cache': 'missing',
                'formula_meta': {'group': {'kind': 'array', 'range': 'B2', 'status': status}},
            })
            self.assertEqual(cells['C'], {
                't': 'n', 'v': '5', 'f': 'SUM(2,3)', 'cache': 'unverified',
                'formula_meta': {'group': {'kind': 'array', 'range': 'C2', 'status': status}},
            })
            self.assertEqual(cells['D'], '=1+1')
        preview = run('preview', 'stream.xlsx', '--sheet', 'Probe', '--range', 'A2:D2', '--streaming')
        self.assertEqual(preview['rows'][0]['cells']['A'], '36:00:00')
        self.assertEqual([f['cache_status'] for f in preview['formula_cells']], ['missing', 'unverified'])
        profile = run('pandas-profile', 'sparse.xlsx')['sheets']['Sheet']
        self.assertEqual(profile['shape'], {'rows': 40000, 'cols': 5})
        self.assertEqual(profile['numeric_stats']['Unnamed: 4']['mean'], 42.0)
        self.assertEqual(profile['null_columns']['Unnamed: 4']['count'], 39999)
        self.assertIn({'type': 'duplicate_rows', 'count': 39998}, profile['quality_findings'])
        rejected = run('pandas-profile', 'sparse-oversized.xlsx', expected=1)
        self.assertIn('1000005 dense cells', rejected['message'])

    def test_tll_xlsx_reads_creates_and_edits_from_isolated_install(self):
        """Exercise installed TLL-XLSX creation, controlled edits and content paging."""
        entry = 'xlsx_cli.py'
        without_dependency = self.invoke('tll-xlsx', entry, 'run', 'check', expected=1)
        self.assertEqual('failed', json.loads(without_dependency.stdout)['status'])
        tll_python = self.tll_xlsx_python()

        def call(*args, **kwargs):
            response = self.invoke('tll-xlsx', entry, *args, interpreter=tll_python, site_packages=True, **kwargs)
            return json.loads(response.stdout)

        checked = call('run', 'check')
        self.assertEqual(checked['status'], 'ready')
        self.assertEqual(checked['dependencies'], {'openpyxl': '3.0.7', 'pandas': '2.3.3'})
        self.assertEqual(checked['task_write_check'], 'not_run')
        self.assertEqual(call('run', 'check', '--write')['task_write_check'], 'passed')
        spec = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'Code'}, 'B1': {'value': 'Amt'},
                                                      'A2': {'value': '001'}, 'B2': {'value': 12}}}]}
        (self.work / 'tl_spec.json').write_text(json.dumps(spec), encoding='utf-8')
        created = call('run', 'create', 'tl_spec.json', 'tl_out.xlsx', '--ai-notice', '--verbose')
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
        """Exercise installed DOCX drafting, creation, reading, editing and verification."""
        DOCUMENT_CASES['exercise_docx_package'](self, fingerprints)

    def test_renamed_et_transfer_and_conflicts(self):
        """Change only the two public names per package. Never search the task for candidates."""
        self.installs = self.installs.copy()
        paired = self.root / 'alias-install'
        for original, alias in [('et', 'data-reader'), ('tll-xlsx', 'office-writer')]:
            root = shutil.copytree(self.installs[original], paired / alias)
            marker = root / 'SKILL.md'
            marker.chmod(0o644)
            marker.write_bytes(marker.read_bytes().replace(b'name: ' + original.encode(), b'name: ' + alias.encode(), 1))
            marker.chmod(0o444)
            self.installs[original] = root
        paired.chmod(0o555)
        self.workbook()
        (self.work / 'input.et').write_bytes((self.work / 'source.xlsx').read_bytes())
        options = {'interpreter': self.tll_xlsx_python(), 'site_packages': True}
        caps = json.loads(self.invoke('tll-xlsx', 'xlsx_cli.py', 'capabilities', **options).stdout)
        self.assertEqual(caps['skill'], 'office-writer')
        args = ['tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--from-et', 'input.et']
        receipt = json.loads(self.invoke(*args, 'alias.xlsx', **options).stdout)
        self.assertTrue(receipt['delivery_complete'])
        self.assertEqual(receipt['et_transfer']['data_rows'], {'Data': 2})
        self.assertEqual((self.work / 'alias.xlsx').read_bytes(), (self.work / 'output/package-test/alias.xlsx').read_bytes())
        paired.chmod(0o755)
        other = paired / 'another-reader'
        (other / 'scripts').mkdir(parents=True)
        declaration = 'scripts/skill_identity.json'
        shutil.copyfile(self.installs['et'] / declaration, other / declaration)
        (other / 'SKILL.md').write_text('---\nname: another-reader\n---\n', encoding='utf-8')
        (other / 'scripts/read_et.py').write_text('raise AssertionError("do not execute")', encoding='utf-8')
        paired.chmod(0o555)
        self.assertIn('Ambiguous ET providers', self.invoke(*args, 'conflict.xlsx', expected=1, **options).stdout)
        self.assertFalse((self.work / 'conflict.xlsx').exists())
        metadata = json.loads((other / declaration).read_text(encoding='utf-8'))
        metadata['capabilities']['spreadsheet.et.transfer'] = True
        (other / declaration).write_text(json.dumps(metadata), encoding='utf-8')
        self.assertIn('ET transfer v1 required', self.invoke(*args, 'invalid.xlsx', expected=1, **options).stdout)
        self.assertFalse((self.work / 'invalid.xlsx').exists())

    def test_paired_et_in_memory_without_intermediates(self):
        """Only a paired ET installation may supply the in-memory transfer API."""
        interpreter = self.tll_xlsx_python()
        self.workbook()
        (self.work / 'input.et').write_bytes((self.work / 'source.xlsx').read_bytes())
        before = set(self.work.iterdir())
        args = ['tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--accept-metadata-partial', '--from-et', 'input.et', 'direct.xlsx']
        options = {'interpreter': interpreter, 'site_packages': True}
        self.assertIn('provider unavailable', self.invoke(*args, expected=1, **options).stdout)
        edit = ['tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--accept-metadata-partial', '--from-et-edit', 'input.et',
                '--edit', 'source.xlsx', '--output', 'edited.xlsx']
        mapping = {'sheet': 'Data', 'target': 'Data', 'key': '机构', 'columns': {'金额': '金额'}, 'overwrite': 'replace_values'}
        self.assertIn('provider unavailable', self.invoke(*edit, expected=1, payload=mapping, **options).stdout)
        self.env['PSL_ET_SKILL_ROOT'] = str(self.installs['et'])
        self.assertIn('provider unavailable', self.invoke(*args, expected=1, **options).stdout)
        self.assertEqual(before, set(self.work.iterdir()))
        self.env.pop('PSL_ET_SKILL_ROOT')
        self.installs = self.installs.copy()
        paired = self.root / 'paired-install'
        for name in ('et', 'tll-xlsx'):
            self.installs[name] = shutil.copytree(self.installs[name], paired / name)
        paired.chmod(0o555)
        caps = json.loads(self.invoke('tll-xlsx', 'xlsx_cli.py', 'capabilities', **options).stdout)
        self.assertEqual((caps['from_et'], caps['et_plan'], caps['et_transfer_required']), (1, 2, 1))
        self.assertNotIn('create_from_et_result', caps)
        self.assertNotIn('et_provider_configured', caps)
        receipt = json.loads(self.invoke(*args, **options).stdout)
        self.assertTrue(receipt['delivery_complete'])
        self.assertEqual(receipt['et_transfer']['nonempty_rows'], 3)
        self.assertEqual(receipt['et_transfer']['header_rows'], 1)
        self.assertEqual(receipt['et_transfer']['data_rows'], {'Data': 2})
        self.assertEqual(receipt['content_summary']['source_data_rows'], 2)
        self.assertEqual(receipt['content_summary']['output_data_rows'], 2)
        self.assertEqual(set(self.work.iterdir()) - before, {self.work / 'direct.xlsx'})
        self.assertEqual((self.work / 'direct.xlsx').read_bytes(), (self.work / 'output/package-test/direct.xlsx').read_bytes())

        self.assertEqual(caps['from_et_edit'], 1)
        self.write_json('target.json', {'sheets': [{'name': 'Data', 'rows': [['机构', '金额'], ['乙'], ['000123']]}]})
        self.invoke('tll-xlsx', 'stdlib_xlsx.py', 'create', 'target.json', 'target.xlsx', **options)
        edit[edit.index('source.xlsx')] = 'target.xlsx'
        mapping.pop('overwrite')
        before = set(self.work.iterdir())
        receipt = json.loads(self.invoke(*edit, payload=mapping, **options).stdout)
        self.assertTrue(receipt['delivery_complete'])
        self.assertEqual(receipt['content_summary']['matched_rows'], 2)
        self.assertEqual(set(self.work.iterdir()) - before, {self.work / 'edited.xlsx'})
        self.assertEqual((self.work / 'edited.xlsx').read_bytes(), (self.work / 'output/package-test/edited.xlsx').read_bytes())
        read = self.invoke('tll-xlsx', 'xlsx_cli.py', 'run', 'read', 'edited.xlsx', '--sheet', 'Data', '--range', 'A1:B3', **options)
        self.assertIn('000123', read.stdout)

    def test_et_full_json_handoff_to_tll_xlsx_workflow_in_readonly_packages(self):
        """Export full ET JSON from et and consume it via TLL-XLSX in isolated packages."""
        tll_python = self.tll_xlsx_python()
        self.workbook()
        (self.work / 'synthetic.et').write_bytes((self.work / 'source.xlsx').read_bytes())
        manifest = json.loads(self.invoke(
            'et', 'et_cli.py', 'run', 'synthetic.et', '--profile', 'full', '--output', 'synthetic.json', expected=(0, 3),
        ).stdout)
        self.assertEqual(manifest['schema_version'], 'et_output_manifest_v1')
        self.assertEqual(manifest['source_schema_version'], 'ooxml_spreadsheet_readonly_v1')
        options = {'interpreter': tll_python, 'site_packages': True}
        self.invoke('tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--create-from-et-result',
                    'synthetic.json', 'copied.xlsx', expected=2, **options)
        self.invoke('tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--et-plan', 'synthetic.json',
                    '--expected-sha256', manifest['output']['sha256'], payload={'outputs': [{'output': 'copied.xlsx'}]}, expected=1, **options)
        self.assertFalse((self.work / 'copied.xlsx').exists())
        inspect_res = json.loads(self.invoke(
            'tll-xlsx', 'xlsx_cli.py', 'run', 'workflow', 'inspect',
            payload={'files': [{'path': 'synthetic.json'}]}, interpreter=tll_python,
            site_packages=True, expected=(0, 3),
        ).stdout)
        self.assertEqual(inspect_res['files'][0]['sheets'][0]['name'], 'Data')

        template = {'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': '机构'}, 'B1': {'value': '余额'},
            'A2': {'value': '000123'}, 'A3': {'value': '乙'},
        }}]}
        self.write_json('template.json', template)
        self.invoke('tll-xlsx', 'stdlib_xlsx.py', 'create', 'template.json', 'target.xlsx',
                    interpreter=tll_python, site_packages=True)
        plan = {
            'schema_version': 'table_workflow_plan_v1',
            'sources': {'et_src': {
                'path': 'synthetic.json', 'sha256': digest((self.work / 'synthetic.json').read_bytes()),
                'sheet': 'Data', 'range': 'A1:B3', 'header_rows': '1', 'keys': [{'path': ['机构']}],
                'unit': '元', 'period': '2026-12', 'repeated_keys': 'aggregate', 'accept_partial': True,
            }},
            'target': {
                'path': 'target.xlsx', 'sha256': digest((self.work / 'target.xlsx').read_bytes()),
                'sheet': 'Data', 'range': 'A1:B3', 'header_rows': '1', 'keys': [{'path': ['机构']}],
                'columns': [{'column': {'path': ['余额']}, 'metric': 'current', 'unit': '元', 'period': '2026-12', 'decimals': 2}],
            },
            'metrics': [{'id': 'current', 'source': 'et_src', 'operation': 'sum', 'measure': {'path': ['金额']}, 'basis': 'ET汇总'}],
        }
        applied = json.loads(self.invoke(
            'tll-xlsx', 'run_xlsx_task.py', '--ai-notice-cell', 'Data', 'D1',
            '--apply-plan', 'filled.xlsx', '--audit', 'audit.json',
            payload=plan, interpreter=tll_python, site_packages=True, expected=(0, 3),
        ).stdout)
        self.assertTrue(applied['archive_verified'])
        self.assertTrue(applied['cleanup_complete'])
        self.assertTrue(applied['same_turn_edit_ready'])
        self.assertTrue(applied['format_preservation']['verified'])
        for filename in ('filled.xlsx', 'audit.json'):
            self.assertEqual((self.work / filename).read_bytes(), (self.work / 'output' / 'package-test' / filename).read_bytes())

        before = set(self.work.iterdir())
        single = json.loads(self.invoke(
            'tll-xlsx', 'run_xlsx_task.py', '--ai-notice-cell', 'Data', 'D1',
            '--apply-plan', 'single.xlsx', payload=plan, interpreter=tll_python,
            site_packages=True, expected=(0, 3),
        ).stdout)
        output = self.work / 'single.xlsx'
        self.assertEqual(set(self.work.iterdir()) - before, {output})
        self.assertEqual(single['final_deliverables'], ['single.xlsx'])
        self.assertIs(single['audit_written'], False)
        self.assertTrue(single['cleanup_complete'])
        self.assertTrue(single['archive_verified'])
        self.assertTrue(single['same_turn_edit_ready'])
        self.assertTrue(single['format_preservation']['verified'])
        self.assertEqual(output.read_bytes(), (self.work / 'output' / 'package-test' / output.name).read_bytes())

    def test_tll_xlsx_workflow_applies_and_delivers_with_pinned_dependencies(self):
        """Apply a workflow through installed TLL-XLSX and verify style and format preservation."""
        tll_python = self.tll_xlsx_python()
        self.workbook()
        template = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': '机构'}, 'B1': {'value': '余额'},
                     'A2': {'value': '000123'}, 'B2': {'value': None, 'style': 4}, 'A3': {'value': '乙'}}}]}
        self.write_json('template.json', template)
        self.invoke('tll-xlsx', 'stdlib_xlsx.py', 'create', 'template.json', 'target.xlsx',
                    interpreter=tll_python, site_packages=True)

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
        invalid = self.invoke(
            'tll-xlsx', 'xlsx_cli.py', 'run', 'workflow', 'plan',
            payload={**plan, 'unions': {'projects': {}}}, interpreter=tll_python, site_packages=True, expected=1,
        )
        error = json.loads(invalid.stdout)
        self.assertEqual(error['error_type'], 'ValueError')
        self.assertIn('unions must be a JSON list of objects', error['message'])
        self.assertNotIn('projects', error['message'])
        applied = json.loads(self.invoke(
            'tll-xlsx', 'run_xlsx_task.py', '--ai-notice-cell', 'Data', 'D1',
            '--apply-plan', 'filled.xlsx', '--audit', 'audit.json',
            payload=plan, interpreter=tll_python, site_packages=True,
        ).stdout)
        self.assertEqual(applied['verification'], 'written_package_and_inputs_passed')
        self.assertIs(applied['cleanup_complete'], True)
        self.assertIs(applied['archive_verified'], True)
        self.assertIs(applied['same_turn_edit_ready'], True)
        self.assertTrue(applied['format_preservation']['verified'])
        for filename in ('filled.xlsx', 'audit.json'):
            self.assertEqual((self.work / filename).read_bytes(),
                             (self.work / 'output' / 'package-test' / filename).read_bytes())
        before = set(self.work.iterdir())
        single = json.loads(self.invoke(
            'tll-xlsx', 'run_xlsx_task.py', '--ai-notice-cell', 'Data', 'D1',
            '--apply-plan', 'single.xlsx', payload=plan, interpreter=tll_python, site_packages=True,
        ).stdout)
        output = self.work / 'single.xlsx'
        self.assertEqual(set(self.work.iterdir()) - before, {output})
        self.assertEqual(single['final_deliverables'], ['single.xlsx'])
        self.assertIs(single['audit_written'], False)
        self.assertTrue(single['archive_verified'])
        self.assertTrue(single['cleanup_complete'])
        self.assertTrue(single['same_turn_edit_ready'])
        self.assertTrue(single['format_preservation']['verified'])
        self.assertEqual(output.read_bytes(), (self.work / 'output' / 'package-test' / output.name).read_bytes())
        filled = json.loads(self.invoke('tll-xlsx', 'xlsx_cli.py', 'run', 'read', 'filled.xlsx',
                                        interpreter=tll_python, site_packages=True).stdout)
        rows = [item['cells'] for item in filled['items'] if item['kind'] == 'row']
        self.assertEqual([rows[1]['A'], rows[1]['B']['v'], rows[2]['B']['v']], ['000123', '12.00', '8.00'])
        self.assertEqual([row['B']['fmt'] for row in rows[1:]], ['0.00', '0.00'])
        audit = json.loads((self.work / 'audit.json').read_bytes())
        self.assertEqual([write['number_format'] for write in audit['writes']], ['0.00', '0.00'])
        style_check = self.run_tll_python(
            'import json\n'
            'from copy import copy\n'
            'from openpyxl import load_workbook\n'
            'original = load_workbook("target.xlsx")\n'
            'generated = load_workbook("filled.xlsx")\n'
            'before_cell = original["Data"]["B2"]\n'
            'after_cell = generated["Data"]["B2"]\n'
            'attributes = ("font", "fill", "border", "alignment", "protection")\n'
            'styles = {name: copy(getattr(before_cell, name)) == copy(getattr(after_cell, name)) '
            'for name in attributes}\n'
            'print(json.dumps({"styles": styles, "notice": generated["Data"]["D1"].value}, '
            'ensure_ascii=False))\n'
            'original.close()\n'
            'generated.close()\n'
        )
        workflow_checks = json.loads(style_check.stdout)
        self.assertEqual(workflow_checks['styles'], {
            'font': True, 'fill': True, 'border': True, 'alignment': True, 'protection': True,
        })
        self.assertEqual(workflow_checks['notice'], '本内容由AI生成，仅供参考。')
        for region_item in (plan['sources']['current'], plan['target']):
            self.assertEqual(digest((self.work / region_item['path']).read_bytes()), region_item['sha256'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
