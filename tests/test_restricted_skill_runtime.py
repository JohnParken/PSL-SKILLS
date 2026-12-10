"""Run production entry points with both host restrictions armed before imports."""

import concurrent.futures
from contextlib import ExitStack, redirect_stdout
from decimal import Decimal
import hashlib
from io import BytesIO, TextIOWrapper
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / 'skills'
THIS_FILE = Path(__file__).resolve()
QUESTION = 'restricted-runtime'
FACT = {
    'sheets': [
        {'name': 'Data', 'cells': {
            'A1': {'value': 'ID'}, 'B1': {'value': 'Amount'}, 'C1': {'value': 'Date'},
            'A2': {'value': '001'}, 'B2': {'value': 10}, 'C2': {'value': '2025-02-01'},
            'A3': {'value': '001'}, 'B3': {'value': 15}, 'C3': {'value': '2026-01-01'},
            'A4': {'value': '001'}, 'B4': {'value': 20}, 'C4': {'value': '2026-02-01'},
        }},
        {'name': 'Dimension', 'cells': {
            'A1': {'value': 'ID'}, 'B1': {'value': 'Region'},
            'A2': {'value': '001'}, 'B2': {'value': 'East'},
        }},
    ],
}


def invoke_entry(entry, arguments):
    """Invoke the CLI with fresh arguments and preserve its exit status."""
    with patch.object(sys, 'argv', [entry, *arguments]):
        try:
            namespace = runpy.run_path(entry, run_name='__main__')
            if Path(entry).name == 'apply_template.py':
                # The template adapter exposes main() to its callers.
                return namespace['main'](arguments)
        except SystemExit as exc:
            return exc.code
    return 0


def docx_workflow(entry):
    """Run DOCX creation, bounded reading, editing and readback in one restricted interpreter."""
    budget = 4096

    def call(*args, payload=None):
        with BytesIO() as raw_output:
            with (
                TextIOWrapper(BytesIO(json.dumps(payload).encode('utf-8')), encoding='utf-8') as stdin,
                TextIOWrapper(raw_output, encoding='utf-8', write_through=True) as stdout,
                patch.object(sys, 'stdin', stdin),
                redirect_stdout(stdout),
            ):
                code = invoke_entry(entry, args)
                output = raw_output.getvalue()
        if code not in (None, 0):
            raise AssertionError((args[0], code, output[:1800]))
        if {'numpy', 'pandas'}.intersection(sys.modules):
            raise AssertionError(f'Unexpected NumPy or pandas import during DOCX {args[0]}')
        if args[0] == 'read' and len(output) > budget:
            raise AssertionError(f'DOCX read exceeded its {budget}-byte budget')
        return json.loads(output)

    spec = {'blocks': [{'type': 'paragraph', 'text': 'Initial'},
                       {'type': 'table', 'rows': [['Code', 'Amount'], ['001', '12']]}]}
    created = call('create', 'created.docx', '--ai-notice', payload=spec)
    table = call('read', created['output'], '--tables-only', '--table-index', '0', '--max-output-bytes', str(budget))
    operation = {'type': 'replace_run_text', 'paragraph_index': 0, 'run_index': 0, 'expected_text': 'Initial',
                 'expected_run_text': 'Initial', 'text': 'Updated', 'expected_paragraph_after': 'Updated'}
    edited = call('edit', created['output'], 'edited.docx', '--exact-name', '--ai-notice',
                  '--expected-input-sha256', created['sha256'], payload={'operations': [operation]})
    readback = call('read', edited['output'], '--max-output-bytes', str(budget))
    return {'created': created, 'table': table, 'edited': edited, 'readback': readback}


def restricted_entry(marker, entry, arguments, *, run_docx_workflow=False):
    """Fresh interpreter with a durable marker for even a caught forbidden call."""
    def forbidden(*_args, **_kwargs):
        Path(marker).touch()
        raise PermissionError('Forbidden by host policy')

    sys.path.insert(0, str(Path(entry).parent))
    with ExitStack() as stack:
        for module, attr in ((os, 'uname'), (os, 'fork'), (os, 'system'), (os, 'popen'),
                             (subprocess, 'Popen'), (subprocess, 'run'), (concurrent.futures, 'ProcessPoolExecutor')):
            if hasattr(module, attr):
                stack.enter_context(patch.object(module, attr, side_effect=forbidden))
        if run_docx_workflow:
            print(json.dumps(docx_workflow(entry)))
            return 0
        exit_code = invoke_entry(entry, arguments)
        if Path(entry).name in {'et_cli.py', 'xlsx_cli.py', 'run_xlsx_task.py', 'xlsx_workflow.py'} and 'pandas-profile' not in arguments:
            if 'numpy' in sys.modules or 'pandas' in sys.modules:
                raise AssertionError('Unexpected NumPy or pandas import in core command')
            numbers = sys.modules.get('openpyxl.compat.numbers')
            if numbers is not None and numbers.NUMPY:
                raise AssertionError('Unexpected openpyxl NumPy adapters')
        return exit_code


def pdf_fixture():
    """Write a one-page text PDF with an independent cross-reference table."""
    content = b'BT /F1 12 Tf 30 150 Td (Restricted PDF) Tj ET'
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        b'<< /Length %d >>\nstream\n%s\nendstream' % (len(content), content),
    ]
    output = BytesIO()
    output.write(b'%PDF-1.4\n')
    offsets = []
    for index, value in enumerate(objects, 1):
        offsets.append(output.tell())
        output.write(b'%d 0 obj\n%s\nendobj\n' % (index, value))
    xref = output.tell()
    output.write(b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1))
    for offset in offsets:
        output.write(b'%010d 00000 n \n' % offset)
    output.write(b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objects) + 1, xref))
    return output.getvalue()


def write_docx_fixture(path):
    """Create a plain OOXML Word input without theme or template formatting."""
    with ZipFile(path, 'w') as archive:
        archive.writestr('[Content_Types].xml',
                         '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                         'wordprocessingml.document.main+xml"/></Types>')
        archive.writestr('_rels/.rels',
                         '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                         '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                         'Target="word/document.xml"/></Relationships>')
        archive.writestr('word/document.xml',
                         '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         '<w:body><w:p><w:r><w:t>Export source</w:t></w:r></w:p></w:body></w:document>')


class RestrictedSkillRuntimeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(prefix='psl-restricted-runtime-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.work = self.root / 'task'
        self.work.mkdir()
        self.guard = self.root / 'forbidden-call'
        self.env = {name: value for name, value in os.environ.items() if name != 'PYTHONPATH'}
        self.env['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': QUESTION}]})
        self._tll_xlsx_interpreter = None

    def tll_xlsx_python(self):
        """Select and verify the pinned TLL-XLSX interpreter."""
        if self._tll_xlsx_interpreter is not None:
            return self._tll_xlsx_interpreter
        interpreter = os.environ.get('TLL_XLSX_TEST_PYTHON') or sys.executable
        if not Path(interpreter).is_absolute() or not os.access(interpreter, os.X_OK):
            self.skipTest('A usable interpreter with openpyxl==3.0.7 and pandas==2.3.3 is unavailable')
        probe = subprocess.run(
            [interpreter, '-I', '-B', '-c',
             'import json, openpyxl, pandas\n'
             'print(json.dumps('
             '{"openpyxl": openpyxl.__version__, "pandas": pandas.__version__}))'],
            env=self.env, capture_output=True, check=False, text=True, timeout=20,
        )
        if probe.returncode:
            self.skipTest('The selected interpreter cannot import the pinned TLL-XLSX dependencies')
        if json.loads(probe.stdout) != {'openpyxl': '3.0.7', 'pandas': '2.3.3'}:
            self.skipTest('The selected interpreter does not provide openpyxl==3.0.7 and pandas==2.3.3')
        self._tll_xlsx_interpreter = interpreter
        return interpreter

    def run_entry(self, skill, script, *args, payload=None, python=sys.executable, code=0, expect_forbidden=False,
                  entry_mode='--restricted-entry'):
        scripts = (SKILLS / skill if isinstance(skill, str) else skill) / 'scripts'
        option = ['-S'] if skill == 'wps' else []
        data = json.dumps(payload).encode() if payload is not None else None
        result = subprocess.run([python, '-I', '-B', *option, str(THIS_FILE), entry_mode,
                                 str(self.guard), str(scripts / script), *args],
                                cwd=self.work, env=self.env, input=data, capture_output=True, check=False, timeout=60)
        self.assertEqual(self.guard.exists(), expect_forbidden, (script, args, result.stdout[:1000], result.stderr[:1000]))
        self.assertEqual(result.returncode, code, (script, args, result.stdout[:1800], result.stderr[:1800]))
        return result.stdout

    def create_xlsx(self, name, contents=FACT, skill='tll-xlsx', python=None):
        python = python or self.tll_xlsx_python()
        receipt = json.loads(self.run_entry(skill, 'run_xlsx_task.py', '--create', name, '--ai-notice',
                                            payload=contents, python=python))
        self.assert_delivery(name, receipt)
        return (self.work / name).read_bytes()

    def assert_delivery(self, filename, receipt):
        self.assertTrue(receipt['archive_verified'], receipt)
        self.assertTrue(receipt['cleanup_complete'], receipt)
        self.assertEqual((self.work / filename).read_bytes(), (self.work / 'output' / QUESTION / filename).read_bytes())

    def assert_compute(self, skill, file, script, python=None):
        python = python or (self.tll_xlsx_python() if skill == 'tll-xlsx' else sys.executable)
        source = {'file': file, 'header_rows': 1}
        period = {'op': 'period_change', 'metric': 'total', 'period': 'Month', 'partition_by': ['ID', 'Region'], 'on_missing': 'blank'}
        query = {
            'schema_version': 'tabular_compute_v1',
            'sources': {
                'fact': {**source, 'sheet': 'Data', 'range': 'A1:C4', 'types': {'ID': 'text', 'Date': 'date'}},
                'dimension': {**source, 'sheet': 'Dimension', 'range': 'A1:B2', 'types': {'ID': 'text'}},
            },
            'from': 'fact',
            'lookups': [{'source': 'dimension', 'on': [{'left': 'ID', 'right': 'ID'}],
                         'cardinality': 'many_to_one', 'on_missing': 'reject', 'select': {'Region': 'Region'}}],
            'date_buckets': [{'column': 'Date', 'as': 'Month', 'unit': 'month'}],
            'group_by': ['ID', 'Region', 'Month'],
            'aggregates': {'total': {'op': 'sum', 'column': 'Amount'}},
            'derived': {'yoy': {**period, 'offset': 12}, 'mom': {**period, 'offset': 1}},
            'formats': {'mom': {'decimals': 2, 'percent': True}},
            'output': {'layout': 'keyed', 'key_by': ['ID', 'Region', 'Month']},
        }
        result = json.loads(self.run_entry(skill, script, 'compute', payload=query, python=python))
        values = result['by_key']['["001","East","2026-02"]']['values']
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(values['total']['raw'], '20')
        self.assertEqual(values['yoy']['raw'], '1')
        self.assertEqual(values['mom']['display'], '33.33%')

    def assert_apply(self, skill, python):
        def digest(name):
            return hashlib.sha256((self.work / name).read_bytes()).hexdigest()

        input_hashes = {name: digest(name) for name in ('source.xlsx', 'template.xlsx')}
        plan = {
            'schema_version': 'table_workflow_plan_v1',
            'sources': {'fact': {'path': 'source.xlsx', 'sha256': input_hashes['source.xlsx'], 'sheet': 'Data',
                                 'range': 'A1:B4', 'header_rows': '1', 'keys': ['A'],
                                 'unit': '元', 'period': '2026-02', 'repeated_keys': 'aggregate'}},
            'target': {'path': 'template.xlsx', 'sha256': input_hashes['template.xlsx'], 'sheet': 'Data',
                       'range': 'A1:B2', 'header_rows': '1', 'keys': ['A'],
                       'columns': [{'column': 'B', 'metric': 'total', 'unit': '元', 'period': '2026-02', 'decimals': 2}]},
            'metrics': [{'id': 'total', 'source': 'fact', 'operation': 'sum', 'measure': 'B', 'basis': 'sum source rows'}],
        }
        report = json.loads(self.run_entry(skill, 'xlsx_workflow.py', 'plan', payload=plan, python=python))
        self.assertEqual(report['status'], 'validated')
        receipt = json.loads(self.run_entry(skill, 'run_xlsx_task.py', '--apply-plan', 'filled.xlsx', '--audit', 'audit.json',
                                            '--ai-notice', payload=plan, python=python))
        self.assert_delivery('filled.xlsx', receipt)
        self.assert_delivery('audit.json', receipt)
        self.assertTrue(receipt['same_turn_edit_ready'])
        self.assertEqual(receipt['final_deliverables'], ['filled.xlsx', 'audit.json'])
        with ZipFile(self.work / 'filled.xlsx') as workbook:
            sheet = ElementTree.fromstring(workbook.read('xl/worksheets/sheet1.xml'))
        amount = sheet.findtext(".//{*}c[@r='B2']/{*}v")
        self.assertEqual(Decimal(amount), Decimal(45))
        self.assertEqual({name: digest(name) for name in input_hashes}, input_hashes)

    def make_spreadsheet_inputs(self):
        original = self.create_xlsx('source.xlsx')
        template = {'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': 'ID'}, 'B1': {'value': 'Total'}, 'A2': {'value': '001'},
        }}]}
        self.create_xlsx('template.xlsx', template)
        return original

    def create_dirty_xlsx(self):
        return self.create_xlsx('dirty.xlsx', {'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': 'Code'}, 'B1': {'value': 'Amount'},
            'A2': {'value': 'G01 '}, 'B2': {'value': '￥50,000.00'},
        }}]})

    def assert_cleaning(self, skill, file, script, python=sys.executable):
        types = {'Code': 'text', 'Amount': 'decimal'}
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                 'sources': {'f': {'file': file, 'sheet': 'Data', 'range': 'A1:B2', 'header_rows': 1, 'types': types}},
                 'group_by': ['Code'], 'aggregates': {'total': {'op': 'sum', 'column': 'Amount'}}}
        error = json.loads(self.run_entry(skill, script, 'compute', payload=query, python=python, code=1))
        self.assertEqual(error['diagnostics']['sample_invalid_cells'][0]['cell'], 'B2')
        types.update(Code={'type': 'text', 'trim': True}, Amount={'type': 'decimal', 'allow_thousands': True, 'strip_prefix': '￥'})
        result = json.loads(self.run_entry(skill, script, 'compute', payload=query, python=python))
        self.assertEqual(result['groups'][0]['key'], {'Code': 'G01'})
        self.assertEqual(result['groups'][0]['values']['total']['raw'], '50000.00')
        self.assertEqual(result['sources']['f']['cleaning_applied'], {'trimmed_text_cells': 1, 'cleaned_decimal_cells': 1})

    def test_dirty_tables_require_authorization_under_host_bans(self):
        (self.work / 'dirty.et').write_bytes(self.create_dirty_xlsx())
        self.assert_cleaning('tll-xlsx', 'dirty.xlsx', 'run_xlsx_task.py', self.tll_xlsx_python())
        self.assert_cleaning('et', 'dirty.et', 'et_cli.py')

    def test_et_read_compute_joins_and_both_period_offsets(self):
        original = self.create_xlsx('workbook.xlsx')
        fact = self.work / 'workbook.et'
        fact.write_bytes(original)
        check = self.run_entry('et', 'et_cli.py', 'run', '--check')
        self.assertIn(b'environment-ok', check)
        self.assertIn(b'pandas=not_required', check)
        read = json.loads(self.run_entry('et', 'et_cli.py', 'run', 'workbook.et', '--profile', 'full', code=3))
        self.assertEqual(read['sheets'][0]['name'], 'Data')
        self.assertEqual(read['cell_value_coverage'], 'complete_within_declared_sheets')
        self.assertFalse(read['omissions_affect_cell_values'])
        self.assert_compute('et', 'workbook.et', 'et_cli.py')
        self.assertEqual(fact.read_bytes(), original)

    def test_tll_xlsx_check_create_edit_apply_and_compute(self):
        tll_python = self.tll_xlsx_python()
        check = json.loads(self.run_entry('tll-xlsx', 'xlsx_cli.py', 'run', 'check', python=tll_python))
        self.assertEqual(check['status'], 'ready')
        self.assertEqual(check['dependencies'], {'openpyxl': '3.0.7', 'pandas': '2.3.3'})
        original = self.make_spreadsheet_inputs()
        read = json.loads(self.run_entry('tll-xlsx', 'xlsx_cli.py', 'run', 'read', 'source.xlsx',
                                         '--sheet', 'Data', '--range', 'A1:C4', python=tll_python))
        self.assertEqual(read['schema_version'], 'tl_xlsx_content_page_v1')
        preview = json.loads(self.run_entry('tll-xlsx', 'xlsx_cli.py', 'run', 'preview', 'source.xlsx',
                                            '--sheet', 'Data', '--range', 'A1:C4', '--streaming', python=tll_python))
        self.assertEqual(preview['schema_version'], 'tl_xlsx_table_preview_v1')
        patch_data = {'sheets': [{'name': 'Data', 'cells': {'E2': {'value': 'updated'}}}]}
        receipt = json.loads(self.run_entry('tll-xlsx', 'run_xlsx_task.py', '--edit', 'source.xlsx',
                                            '--output', 'updated.xlsx', '--ai-notice', payload=patch_data,
                                            python=tll_python))
        self.assert_delivery('updated.xlsx', receipt)
        self.assertEqual((self.work / 'source.xlsx').read_bytes(), original)
        self.assert_apply('tll-xlsx', tll_python)
        self.assert_compute('tll-xlsx', 'source.xlsx', 'run_xlsx_task.py', tll_python)
        self.assertEqual({item.name for item in self.work.iterdir()},
                         {'output', 'source.xlsx', 'template.xlsx', 'updated.xlsx', 'filled.xlsx', 'audit.json'})

    def test_packaged_tll_xlsx_applies_plan_and_computes(self):
        python = self.tll_xlsx_python()
        release_dir = self.root / 'release'
        package = subprocess.run([sys.executable, '-I', '-S', '-B', str(ROOT / 'tools' / 'package_skills.py'),
                                  'tll-xlsx', '--output-dir', str(release_dir)], capture_output=True, check=True)
        with ZipFile(json.loads(package.stdout)['packages'][0]['output']) as archive:
            archive.extractall(self.root)
        skill = self.root / 'tll-xlsx'
        check = json.loads(self.run_entry(skill, 'xlsx_cli.py', 'run', 'check', python=python))
        self.assertEqual(check['dependencies']['openpyxl'], '3.0.7')
        self.make_spreadsheet_inputs()
        self.assert_apply(skill, python)
        self.assert_compute(skill, 'source.xlsx', 'run_xlsx_task.py', python)
        self.create_dirty_xlsx()
        self.assert_cleaning(skill, 'dirty.xlsx', 'run_xlsx_task.py', python)

    def test_pandas_profile_reports_denied_runtime_with_readonly_alternatives(self):
        self.create_xlsx('source.xlsx')
        result = json.loads(self.run_entry('tll-xlsx', 'xlsx_cli.py', 'run', 'pandas-profile', 'source.xlsx',
                                           python=self.tll_xlsx_python(), code=1, expect_forbidden=True))
        self.assertEqual(result['error_code'], 'pandas_profile_unavailable')
        self.assertIn('compute or workflow inspect', result['message'])
        self.assertNotIn(str(self.root), result['message'])

    def test_wps_create_edit_job_and_rtf_export(self):
        spec = {'page_numbering': False, 'blocks': [{'type': 'paragraph', 'text': 'Initial'}]}
        created = json.loads(self.run_entry('wps', 'run_wps_task.py', 'create', 'created.wps', '--ai-notice', payload=spec))
        self.assert_delivery('created.wps', created)
        original = (self.work / 'created.wps').read_bytes()
        edited = json.loads(self.run_entry('wps', 'run_wps_edit.py', 'text', 'created.wps', 'edited.wps',
                                           '--find', 'Initial', '--replace', 'Updated', '--ai-notice'))
        self.assert_delivery('edited.wps', edited)
        self.assertEqual((self.work / 'created.wps').read_bytes(), original)
        job = {'script': 'run_wps_task.py', 'arguments': ['create', 'job.wps', '--spec', '@spec', '--ai-notice'],
               'output': 'job.wps', 'configs': {'spec': spec}}
        result = json.loads(self.run_entry('wps', 'run_wps_job.py', payload=job))
        self.assertEqual(result['child_execution']['exit_code'], 0)
        self.assertTrue(result['job_cleanup']['cleanup_complete'])
        self.assertIsNone(result['task_manifest'])
        self.assertFalse(list(self.work.glob('wps-job-*')))
        self.assert_delivery('job.wps', {**result['delivery'], 'cleanup_complete': result['cleanup_complete']})
        write_docx_fixture(self.work / 'source.docx')
        original_docx = (self.work / 'source.docx').read_bytes()
        check = json.loads(self.run_entry('wps', 'export_wps.py', 'check'))
        self.assertEqual(check['backends_available'], ['rtf'])
        export = json.loads(self.run_entry('wps', 'export_wps.py', 'convert', 'source.docx', '-o', 'export.wps',
                                           '--verify-read', '--ai-notice', '--verbose'))
        self.assertEqual(export['backend'], 'rtf')
        self.assertEqual(export['readback']['status'], 'readback-ok')
        self.assert_delivery('export.wps', {**export['delivery'], 'cleanup_complete': export['cleanup_complete']})
        self.assertEqual((self.work / 'source.docx').read_bytes(), original_docx)

    def test_pptx_applies_template_without_process_creation(self):
        project = self.work / 'project'
        (project / 'templates').mkdir(parents=True)
        template = self.work / 'style' / 'templates'
        template.mkdir(parents=True)
        fixture = SKILLS / 'tl-pptx' / 'scripts' / 'test' / 'template_style_fixture.txt'
        shutil.copyfile(fixture, template / 'design_spec.md')
        receipt = self.run_entry('tl-pptx', 'apply_template.py', str(project), '--root', str(template.parent))
        installed = project / 'templates' / 'design_spec.style.incident-postmortem.md'
        self.assertIn(installed.name.encode(), receipt)
        content = installed.read_bytes()
        provenance = f'\n> **Installed from**: `{template.parent.resolve()}/` (explicit)\n'.encode()
        self.assertEqual(content.count(provenance), 1)
        self.assertEqual(content.replace(provenance, b'', 1), fixture.read_bytes())

    def test_docx_creates_reads_and_edits_in_one_restricted_interpreter(self):
        result = json.loads(self.run_entry('tl-docx', 'tl_docx.py', entry_mode='--restricted-docx'))
        for name, receipt, status in (('created.docx', result['created'], 'verified'), ('edited.docx', result['edited'], 'edited')):
            self.assertEqual(receipt['status'], status)
            self.assertEqual(receipt['final_deliverables'], [name])
            self.assertEqual(receipt['archive_status'], 'success')
            self.assertTrue(receipt['ai_notice_verified'])
            self.assertTrue(receipt['same_turn_edit_ready'])
            self.assert_delivery(name, receipt)
            self.assertEqual(hashlib.sha256((self.work / name).read_bytes()).hexdigest(), receipt['sha256'])

        table, = result['table']['records']
        self.assertEqual(result['table']['view'], 'tables')
        self.assertFalse(result['table']['has_more'])
        self.assertEqual(table['table_index'], 0)
        self.assertEqual([[cell['text'] for cell in row['cells']] for row in table['rows']],
                         [['Code', 'Amount'], ['001', '12']])
        self.assertFalse(result['readback']['has_more'])
        paragraphs = [(record.get('story_kind', 'main'), record['text'])
                      for record in result['readback']['records'] if record['type'] == 'paragraph']
        self.assertEqual(paragraphs, [('main', 'Updated'), ('footer', '本内容由AI生成，仅供参考。')])
        from docx import Document
        footer = Document(self.work / 'edited.docx').sections[0].footer
        self.assertEqual([p.text for p in footer.paragraphs], ['本内容由AI生成，仅供参考。'])
        self.assertEqual({item.name for item in self.work.iterdir()}, {'created.docx', 'edited.docx', 'output'})

    def test_pdf_check_read_summary_and_render_without_worker_flag(self):
        path = self.work / 'single.pdf'
        content = pdf_fixture()
        path.write_bytes(content)
        for flag in ('--check', '--check-render'):
            self.assertEqual(self.run_entry('tl-pdf', 'tl_pdf.py', flag), b'environment-ok\n')
        read = json.loads(self.run_entry('tl-pdf', 'tl_pdf.py', 'single.pdf'))
        self.assertIn('Restricted PDF', read['items'][0]['content'])
        summary = json.loads(self.run_entry('tl-pdf', 'tl_pdf.py', '--summary', 'single.pdf'))
        self.assertEqual(summary['items'], [{'file': 'single.pdf', 'pages': 1}])
        png = self.run_entry('tl-pdf', 'tl_pdf.py', '--render', '--pages', '1', 'single.pdf')
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(path.read_bytes(), content)


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] in ('--restricted-entry', '--restricted-docx'):
        raise SystemExit(restricted_entry(sys.argv[2], sys.argv[3], sys.argv[4:], run_docx_workflow=sys.argv[1] == '--restricted-docx'))
    unittest.main()
