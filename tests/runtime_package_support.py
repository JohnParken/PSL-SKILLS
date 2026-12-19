"""Shared setup for independent, read-only runtime acceptance.

Requires a non-root user, Python >=3.12.11 / Expat >=2.6 and -I -B.
Run tests/test_skill_runtime_packages.py to execute all synthetic cases.
"""
import json
import sys
import hashlib
import importlib.util
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import xml.parsers.expat as expat
import zipfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_ROOT = Path(os.environ.get('PSL_FIXTURE_SOURCE_ROOT', ROOT))
DOCUMENT_CASES = runpy.run_path(str(Path(__file__).with_name('runtime_package_document_cases.py')))
NAMES = ('document-navigation', 'dps', 'et', 'general-writing', 'ofd', 'pptx',
         'skill-development-standards', 'tl-docx', 'tl-pdf', 'tl-pptx', 'tll-xlsx', 'wps')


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


class RuntimePackageBase(unittest.TestCase):
    """Shared runtime package fixture and helpers."""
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
