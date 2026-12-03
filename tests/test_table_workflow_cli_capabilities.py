"""Exercise the default subprocess transport and independently expected business results."""
import copy
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
WORKFLOW_SCRIPTS = HERE.parent / "skills" / "table-workflow" / "scripts"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(WORKFLOW_SCRIPTS))
import test_table_workflow as fixtures
from workflow_runtime import Dependencies
from workflow_cli_client import CapabilityError, Client
from table_workflow import Workflow, bounded_result
from table_workflow_cli_protocol import PROTOCOL, dumps, loads


class CliCapabilityTests(fixtures.WorkflowTests):
    # Deliberately replay existing expected-value tests across the actual process
    # boundary, rather than testing only an in-process compatibility adapter.
    @classmethod
    def setUpClass(cls):
        cls.api = Dependencies(str(fixtures.xlsx_root()), str(fixtures.ET_ROOT))

    @classmethod
    def tearDownClass(cls):
        cls.api.close()

    def tearDown(self):
        self.api.close()

    def test_names_cli_and_ninth_sheet(self):
        names = ['Sheet' + str(i) for i in range(40)]
        self.api.xlsx.Workbook.create({'sheets': [{'name': name, 'cells': {'A1': {'value': name}}} for name in names]}).save('many.xlsx')
        def run(command, request):
            child = subprocess.run([sys.executable, '-I', '-S', '-B', str(WORKFLOW_SCRIPTS/'table_workflow.py'),
                                    command, '--xlsx-root', str(fixtures.xlsx_root())],
                                   input=json.dumps(request), text=True, capture_output=True)
            self.assertEqual(child.returncode, 0, child.stderr + child.stdout)
            self.assertLessEqual(len(child.stdout.strip()), 24000)
            return json.loads(child.stdout)
        first = run('names', {'path': 'many.xlsx'})
        second = run('names', {'path': 'many.xlsx', 'offset': first['next_offset'], 'sha256': first['sha256']})
        self.assertEqual(first['names'] + second['names'], names)
        result = run('inspect', {'files': [{'path': 'many.xlsx', 'sheet': names[8]}]})
        self.assertEqual(result['files'][0]['sheets'][0]['name'], names[8])

    def test_inspect_batches_ten_thousand_addresses(self):
        self.api.xlsx.Workbook.create({'sheets': [{'name': 'Data', 'cells': {
            'A' + str(i): {'value': i} for i in range(1, 10001)}}]}).save('large.xlsx')
        before = self.api.client.metrics['requests']
        result = Workflow(self.api).inspect({'files': [{'path': 'large.xlsx'}]})
        count = self.api.client.metrics['requests'] - before
        self.assertLess(count, 100)
        self.assertEqual(result['files'][0]['sheets'][0]['last_row'], 10000)

    def test_actual_cli_archive_success_conflict_and_invalid_configuration(self):
        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'workflow-cli-test'}]})
        with patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': config}):
            result = Workflow(self.api).apply(self.plan, 'filled.xlsx', 'audit.json')
            self.assertFalse(result['delivery_incomplete'])
            self.assertTrue(result['archive_verified'])
            self.assertEqual(result['archive_message'], '归档完成')
            for name in ('filled.xlsx', 'audit.json'):
                self.assertEqual(result['delivery'][name]['archive_status'], 'success')
                self.assertEqual(Path(name).read_bytes(), (Path('output/workflow-cli-test')/name).read_bytes())
            conflict = Path('output/workflow-cli-test/second.xlsx')
            conflict.write_bytes(b'existing protected archive')
            result = Workflow(self.api).apply(self.plan, 'second.xlsx', 'second.json')
            self.assertTrue(result['delivery_incomplete'])
            self.assertEqual(result['archive_status'], 'partial')
            self.assertEqual(conflict.read_bytes(), b'existing protected archive')
            self.assertTrue(Path('second.xlsx').is_file())
        with patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': '{invalid'}):
            result = Workflow(self.api).apply(self.plan, 'third.xlsx', 'third.json')
            # Invalid host ID is a delivery failure, while verified main files survive.
            self.assertTrue(result['delivery_incomplete'])
            self.assertEqual(result['delivery']['third.xlsx']['archive_status'], 'failed')
            self.assertEqual(result['delivery']['third.xlsx']['fallback_reason'], 'invalid_router_config_json')
            self.assertTrue(result['output_written'])
            self.assertTrue(Path('third.xlsx').is_file())

    def test_tl_provider_requires_its_own_executable_before_check(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(Dependencies, 'run_process') as run:
            root = Path(temp)
            (root / 'SKILL.md').write_text('---\nname: tl-xlsx\n---\n', encoding='utf-8')
            slot = root / 'scripts/.venv/bin/python'
            slot.parent.mkdir(parents=True)
            for state in ('missing', 'nonexecutable'):
                if state == 'nonexecutable':
                    slot.touch(mode=0o600)
                with self.subTest(state=state), self.assertRaisesRegex(ValueError, 'tl-xlsx deployment interpreter'):
                    Dependencies(str(root))
                run.assert_not_called()

    def test_tl_xlsx_root_end_to_end_cli_interoperability(self):
        import importlib.util
        if importlib.util.find_spec('openpyxl') is None or importlib.util.find_spec('pandas') is None:
            self.skipTest('openpyxl/pandas not installed in current test interpreter')
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        tl_root = Path(temporary.name) / 'tl-xlsx'
        shutil.copytree(fixtures.REPO / 'skills' / 'tl-xlsx', tl_root,
                        ignore=shutil.ignore_patterns('.venv', '__pycache__', 'test'))
        (tl_root / 'scripts' / '.venv').symlink_to(sys.prefix, target_is_directory=True)
        deps = Dependencies(str(tl_root), str(fixtures.ET_ROOT))
        self.addCleanup(deps.close)
        self.assertEqual(deps.client.python_cmd[0], str(tl_root / 'scripts/.venv/bin/python'))
        caps = json.loads(
            subprocess.run(
                [sys.executable, '-I', '-B', str(tl_root / 'scripts' / 'xlsx_cli.py'), 'capabilities'],
                capture_output=True, text=True, check=True,
            ).stdout
        )
        self.assertEqual(caps['skill'], 'tl-xlsx')
        self.assertEqual(caps['interface_version'], 2)
        self.assertTrue(caps['delivery_expected_sha256'])
        self.assertTrue(caps['delivery_requires_publication_sha256'])

        wf = Workflow(deps)
        names_res = wf.names({'path': 'current.xlsx'})
        self.assertEqual(names_res['names'], ['Data'])
        insp = wf.inspect({'files': [{'path': 'current.xlsx'}, {'path': 'target.xlsx'}]})
        self.assertEqual(insp['status'], 'inspected')
        _candidate, planned_report = wf.prepare(self.plan)
        self.assertEqual(planned_report['status'], 'validated')
        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'bound-delivery'}]})
        with patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': config}):
            applied = wf.apply(self.plan, 'tl-filled.xlsx', 'tl-audit.json')
        self.assertEqual(applied['status'], 'validated')
        self.assertTrue(Path('tl-filled.xlsx').is_file())
        self.assertTrue(Path('tl-audit.json').is_file())
        for name in ('tl-filled.xlsx', 'tl-audit.json'):
            self.assertTrue(applied['delivery'][name]['archive_attempted'])
            self.assertEqual(applied['delivery'][name]['files'][0]['sha256'], self.digest(name))

        finish = deps.finish_delivery
        def replace_before_archive(result, path, protected):
            if path.endswith('.xlsx'):
                Path(path).write_bytes(b'changed after publication')
            finish(result, path, protected)

        with (patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': config}),
              patch.object(deps, 'finish_delivery', side_effect=replace_before_archive)):
            changed = wf.apply(self.plan, 'tl-changed.xlsx', 'tl-changed.json')
        self.assertTrue(changed['delivery_incomplete'])
        self.assertEqual(changed['delivery']['tl-changed.xlsx']['files'][0]['reason_code'], 'archive_digest_mismatch')
        self.assertFalse(Path('output/bound-delivery/tl-changed.xlsx').exists())
        self.assertEqual(changed['delivery']['tl-changed.json']['archive_status'], 'success')

    def test_provider_sha256_diagnostic_survives_receipt_compaction(self):
        expected = {'reason_code': 'archive_digest_mismatch',
                    'message': '文件内容与原始发布 SHA-256 不一致。', 'output': 'filled.xlsx'}
        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'provider-sha256-diagnostic'}]})
        finish = self.api.finish_delivery
        provider_receipts = {}

        def replace_before_archive(result, path, protected):
            if path.endswith('.xlsx'):
                Path(path).write_bytes(b'changed after publication')
            finish(result, path, protected)
            if Path(path).name == 'filled.xlsx':
                provider_receipts[Path(path).name] = copy.deepcopy(result['delivery'])

        with (patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': config}),
              patch.object(self.api, 'finish_delivery', side_effect=replace_before_archive)):
            result = Workflow(self.api).apply(self.plan, 'filled.xlsx', 'audit.json')

        provider = provider_receipts['filled.xlsx']
        self.assertEqual(provider['archive_status'], 'failed')
        self.assertEqual(provider['files'][0]['reason_code'], 'archive_digest_mismatch')
        self.assertEqual(provider['archive_diagnostics'], [expected])
        self.assertTrue(result['delivery_incomplete'])
        self.assertEqual(result['archive_status'], 'partial')
        self.assertEqual(result['delivery']['filled.xlsx']['archive_diagnostics'], [expected])
        self.assertEqual(result['archive_diagnostics'], [expected])

        result['budget_probe'] = 'x' * 5000
        compact = bounded_result(result, limit=3000)
        self.assertTrue(compact['details_omitted_due_to_budget'])
        self.assertEqual(compact['delivery']['filled.xlsx']['archive_diagnostics'], [expected])
        self.assertEqual(compact['archive_diagnostics'], [expected])

    def test_batch_rejects_receipt_for_a_different_digest(self):
        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'batch-digest-mismatch'}]})
        finish = self.api.finish_delivery

        def alter_receipt(result, path, protected):
            finish(result, path, protected)
            if path.endswith('.json'):
                result['delivery']['files'][0]['sha256'] = '0' * 64

        with (patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': config}),
              patch.object(self.api, 'finish_delivery', side_effect=alter_receipt)):
            result = Workflow(self.api).apply(self.plan, 'filled.xlsx', 'audit.json')
        self.assertTrue(result['delivery_incomplete'])
        self.assertEqual(result['archive_status'], 'partial')
        self.assertFalse(result['archive_verified'])
        self.assertEqual(result['delivery']['audit.json']['reason_code'], 'archive_receipt_mismatch')


# Tests requiring fixture mutation of ZIP internals remain in the compatibility
# suite. Every ordinary/public-operation case is replayed here.
EXCLUDE = {'test_archive_claim_requires_nonempty_verified_items', 'test_merged_multilevel_header_paths', 'test_source_multilevel_merge_and_duplicate_leaf_ambiguity',
           'test_preserve_untouched_zip_content_and_style', 'test_stale_chart_cache_and_shared_formula_preflight',
           'test_archive_success_and_failure_preserve_verified_outputs', 'test_archive_residual_report_does_not_claim_cleaned',
           'test_dependency_failure_preserves_both_channels_and_exit'}
for name in EXCLUDE:
    setattr(CliCapabilityTests, name, None)


import test_table_workflow_quality as quality_fixtures


class CliQualityTests(quality_fixtures.QualityTests):
    def setUp(self):
        super().setUp()
        self.api = Dependencies(str(fixtures.xlsx_root()), str(fixtures.ET_ROOT))
        self.case.api = self.api
        self.addCleanup(self.api.close)

    # Direct internal API immutability stays in its original low-level test.
    test_lookup_api_preserves_inputs_and_requires_header_schema = None


class WireTests(unittest.TestCase):
    def test_wire_lossless_and_rejects_unsafe_values(self):
        value = {('text', '000123'): Decimal('0.123456789012345678901234567890123456789'),
                 'binary': b'\x00\xff', 'boolean': True, 'none': None, 'unicode': '银行𠀀'}
        self.assertEqual(loads(dumps(value)), value)
        for raw in (b'{"$map":[],"$map":[]}', b'{"$decimal":"NaN"}', b'{"$object":"os.system"}', b'1.2'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                loads(raw)
        for skill, protocol in (('tl-xlsx', 'xlsx_cli_protocol.py'), ('et', 'et_cli_protocol.py')):
            self.assertEqual((fixtures.REPO/'skills'/skill/'scripts'/protocol).read_bytes(),
                             (WORKFLOW_SCRIPTS/'table_workflow_cli_protocol.py').read_bytes())

    def test_default_adapter_never_imports_dependency_python_modules(self):
        program = ('import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); '
                   'from workflow_runtime import Dependencies; d=Dependencies(sys.argv[2],sys.argv[3]); '
                   'assert "stdlib_xlsx" not in sys.modules and "read_et" not in sys.modules; d.close(); print("isolated-ok")')
        with tempfile.TemporaryDirectory() as task:
            child = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', program, str(WORKFLOW_SCRIPTS),
                                    str(fixtures.xlsx_root()), str(fixtures.ET_ROOT)], cwd=task, capture_output=True, text=True)
        self.assertEqual(child.returncode, 0, child.stderr + child.stdout)
        self.assertIn('isolated-ok', child.stdout)

    def test_protocol_unknown_operation_version_and_expired_handle(self):
        client = Client(fixtures.xlsx_root(), python_cmd=[sys.executable, '-I', '-B'])
        self.addCleanup(client.close)
        for operation, parameters in [('execute_python', {}), ('region', {'handle': 999, 'sheet': 'Data', 'range': 'A1'})]:
            with self.subTest(operation=operation), self.assertRaises(CapabilityError):
                client.call(operation, **parameters)
        bad = dumps({'protocol': 'v999', 'id': 17, 'operation': 'open', 'parameters': {}})
        child = subprocess.run([sys.executable, '-I', '-B', str(fixtures.xlsx_root()/'scripts'/'xlsx_cli.py'), 'serve'],
                               input=bad+b'\n', capture_output=True)
        reply = loads(child.stdout.strip())
        self.assertFalse(reply['ok'])
        self.assertEqual(reply['id'], 17)

    def test_missing_capability_stops_before_input_or_output(self):
        from workflow_runtime import DependencyCheckError
        result = subprocess.CompletedProcess([], 0, json.dumps({'status': 'ready', 'check_kind': 'environment',
                                                                'artifact_validation': 'not_run'}), '')
        bad = subprocess.CompletedProcess([], 0, json.dumps({'protocol': PROTOCOL, 'interface_version': 999, 'skill': 'tl-xlsx'}), '')
        with patch('workflow_runtime.Dependencies.run_process', side_effect=[result, bad]), self.assertRaisesRegex(ValueError, 'Incompatible'):
            Dependencies(str(fixtures.xlsx_root()))

    def test_old_or_unrestricted_xlsx_delivery_contract_is_rejected(self):
        child = subprocess.run([sys.executable, '-I', '-B', str(fixtures.xlsx_root()/'scripts/xlsx_cli.py'),
                                'capabilities'], capture_output=True, text=True, check=True)
        current = json.loads(child.stdout)
        self.assertEqual(current['interface_version'], 2)
        self.assertIs(current['delivery_filename_only'], True)
        ready = subprocess.CompletedProcess([], 0, json.dumps({'status': 'ready', 'check_kind': 'environment',
                                                             'artifact_validation': 'not_run'}), '')
        for changes in ({'interface_version': 1}, {'delivery_filename_only': False}, {'delivery_filename_only': None},
                        {'delivery_expected_sha256': False}, {'delivery_expected_sha256': None}):
            bad = subprocess.CompletedProcess([], 0, json.dumps(current | changes), '')
            with self.subTest(changes=changes), patch('workflow_runtime.Dependencies.run_process', side_effect=[ready, bad]):
                with self.assertRaises(ValueError):
                    Dependencies(str(fixtures.xlsx_root()))

    def test_missing_address_batch_capability_is_rejected(self):
        child = subprocess.run([sys.executable, '-I', '-B', str(fixtures.xlsx_root()/'scripts/xlsx_cli.py'),
                                'capabilities'], capture_output=True, text=True, check=True)
        capabilities = json.loads(child.stdout)
        capabilities['operations'].remove('address_many')
        ready = subprocess.CompletedProcess([], 0, json.dumps({'status': 'ready', 'check_kind': 'environment',
                                                             'artifact_validation': 'not_run'}), '')
        missing = subprocess.CompletedProcess([], 0, json.dumps(capabilities), '')
        with patch('workflow_runtime.Dependencies.run_process', side_effect=[ready, missing]):
            with self.assertRaisesRegex(ValueError, 'lacks required capabilities'):
                Dependencies(str(fixtures.xlsx_root()))

    def test_retired_xlsx_identity_is_refused_before_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'SKILL.md').write_text('---\nname: xlsx\n---\n', encoding='utf-8')
            with patch('workflow_runtime.Dependencies.run_process') as run_process:
                with self.assertRaisesRegex(ValueError, 'supply tl-xlsx or tll-xlsx'):
                    Dependencies(str(root))
                run_process.assert_not_called()

    def test_batch_contract_rejects_short_result_and_transport_failure(self):
        dependencies = Dependencies(str(fixtures.xlsx_root()))
        self.addCleanup(dependencies.close)
        with patch.object(dependencies.client, 'call', return_value=[]), self.assertRaisesRegex(ValueError, 'count mismatch'):
            dependencies.evaluate_many('A1', 'Metrics', [{'A1': Decimal(1)}])
        import queue
        with patch('workflow_cli_client.queue.Queue.get', side_effect=queue.Empty), self.assertRaises(CapabilityError) as caught:
            dependencies.client.call('address', ref='A1')
        self.assertEqual(caught.exception.diagnostics['state'], 'uncertain')
        self.assertIsNone(dependencies.client.process)

    def test_bound_formula_range_matches_legacy_without_regex_inference(self):
        dependencies = Dependencies(str(fixtures.xlsx_root()))
        self.addCleanup(dependencies.close)
        bindings = {'A1': Decimal('0.1'), 'B1': Decimal('0.2'), 'C1': Decimal('0.3')}
        self.assertEqual(dependencies.evaluate_bound('SUM(A1:C1)', 'Metrics', bindings), Decimal('0.6'))
        self.assertEqual(dependencies.evaluate_bound('IF("A2"="A2",A1,0)', 'Metrics', {'A1': Decimal(7)}), Decimal(7))

    def test_readonly_independent_roots_and_no_external_programs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, original in [('tl-xlsx', fixtures.XLSX_SOURCE), ('et', fixtures.ET_ROOT), ('table-workflow', fixtures.WORKFLOW_ROOT)]:
                shutil.copytree(original, root/name, ignore=shutil.ignore_patterns('__pycache__', '.venv'))
            fixtures.provision_xlsx(root/'tl-xlsx')
            task = root/'task'
            task.mkdir()
            paths = list((root/'tl-xlsx').rglob('*')) + list((root/'et').rglob('*')) + list((root/'table-workflow').rglob('*'))
            originals = {p: p.read_bytes() for p in paths if p.is_file() and not p.is_symlink()}
            try:
                for p in paths:
                    if not p.is_symlink():
                        p.chmod(0o555 if p.is_dir() else 0o444)
                program = ('import sys; sys.path.insert(0, sys.argv[1]); from workflow_runtime import Dependencies; '
                           'd=Dependencies(sys.argv[2],sys.argv[3]); b=d.xlsx.Workbook.create({"sheets":[{"name":"Data","cells":{"A1":{"value":"独立"}}}]}); '
                           'b.calculate(); b.save("independent.xlsx"); assert b.cells["Data"]["A1"]["value"]=="独立"; d.close()')
                child = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', program, str(root/'table-workflow'/'scripts'),
                                        str(root/'tl-xlsx'), str(root/'et')], cwd=task, env={**os.environ, 'PATH': ''}, capture_output=True, text=True)
                self.assertEqual(child.returncode, 0, child.stderr + child.stdout)
                self.assertTrue((task/'independent.xlsx').is_file())
                self.assertTrue(all(p.read_bytes() == content for p, content in originals.items()))
            finally:
                for p in paths:
                    if not p.is_symlink():
                        p.chmod(0o755 if p.is_dir() else 0o644)


if __name__ == '__main__':
    unittest.main()
