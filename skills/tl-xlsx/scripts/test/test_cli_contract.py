"""Public CLI compatibility, typed transport and independent template verification."""
from decimal import Decimal
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from xlsx_cli_protocol import PROTOCOL, dumps, loads
sys.path.insert(0, str(Path(__file__).resolve().parent))
from task_directory import TaskDirectory
from stdlib_xlsx import Workbook
from formula_engine import FormulaError
from xlsx_cli import Session, capabilities, verify
from _artifact_runtime import archive_delivery as archive_runtime


class ContractTests(unittest.TestCase):
    def test_capabilities_and_documented_operations_match(self):
        doc = (SCRIPTS.parent/'references'/'cli-contract.md').read_text(encoding='utf-8')
        self.assertEqual(capabilities()['protocol'], PROTOCOL)
        for operation in capabilities()['operations']:
            self.assertIn(operation, doc)

    def test_publish_is_pending_until_explicit_delivery_and_missing_id_is_retryable(self):
        session = Session()
        created = session.execute('create', {'spec': {'sheets': [
            {'name': 'Data', 'cells': {'A1': {'value': 'final'}}}]}})
        with TaskDirectory(), patch.dict(os.environ, {}, clear=False):
            os.environ.pop('ROUTER_CONFIG_VARIABLES', None)
            published = session.execute('publish', {'handle': created['handle'], 'output': 'final.xlsx'})
            self.assertTrue(published['delivery_required'])
            self.assertFalse(published['archive_attempted'])
            self.assertEqual(published['archive_status'], 'not_attempted')
            self.assertEqual(published['final_deliverables'], ['final.xlsx'])
            self.assertFalse(Path('output').exists())
            before = Path('final.xlsx').read_bytes()
            failed = session.execute('delivery', {'output': 'final.xlsx', 'protected_inputs': []})
            self.assertEqual(failed['delivery']['archive_status'], 'failed')
            for question in ('current', 'current', 'latest'):
                os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [
                    {'name': 'questionId', 'value': question}]})
                delivered = session.execute('delivery', {'output': 'final.xlsx', 'protected_inputs': [],
                                                          'expected_sha256': published['sha256']})
                self.assertEqual(delivered['delivery']['archive_status'], 'success')
                self.assertTrue(delivered['archive_attempted'])
            self.assertEqual(Path('final.xlsx').read_bytes(), before)
            self.assertEqual(Path('output/latest/final.xlsx').read_bytes(), before)

    def test_digest_bound_delivery_refuses_replacement_before_and_during_copy(self):
        session = Session()
        original = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'final'}}}]}
        replacement = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'replacement'}}}]}
        current = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'current'}]})
        with TaskDirectory(), patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': current}):
            created = session.execute('create', {'spec': original})
            published = session.execute('publish', {'handle': created['handle'], 'output': 'final.xlsx'})
            original_bytes = Path('final.xlsx').read_bytes()
            self.assertEqual(published['sha256'], hashlib.sha256(original_bytes).hexdigest())
            Workbook.create(replacement).save('replacement.xlsx')
            other = Path('replacement.xlsx').read_bytes()
            request = {'output': 'final.xlsx', 'protected_inputs': [], 'expected_sha256': published['sha256']}
            Path('final.xlsx').write_bytes(other)
            failed = Session().execute('delivery', request)['delivery']
            self.assertEqual(failed['files'][0]['reason_code'], 'archive_digest_mismatch')
            self.assertFalse(Path('output').exists())
            self.assertEqual(Path('final.xlsx').read_bytes(), other)

            Path('final.xlsx').write_bytes(original_bytes)
            copy_archive = archive_runtime._copy_main_to_archive

            def change_after_snapshot(*args, **kwargs):
                Path('final.xlsx').write_bytes(other)
                return copy_archive(*args, **kwargs)

            with patch.object(archive_runtime, '_copy_main_to_archive', side_effect=change_after_snapshot):
                failed = Session().execute('delivery', request)['delivery']
            self.assertEqual(failed['archive_status'], 'failed')
            self.assertEqual(failed['files'][0]['reason_code'], 'archive_digest_mismatch')
            self.assertFalse(Path('output/current/final.xlsx').exists())
            self.assertFalse(list(Path('.').glob('.archive-*.tmp')))

    def test_address_many_reuses_scalar_validation_and_order(self):
        session = Session()
        refs = ['B2', 'a1', 'XFD1048576', 'B2']
        self.assertEqual(session.execute('address_many', {'refs': refs}),
                         [session.execute('address', {'ref': ref}) for ref in refs])
        self.assertEqual(session.execute('address_many', {'refs': []}), [])
        self.assertEqual(len(session.execute('address_many', {'refs': ['A1'] * 10000})), 10000)
        for refs in (['A1'] * 10001, 'A1', None, ['A1', 'A0'], ['A1', 12], ['XFE1']):
            with self.subTest(refs=str(refs)[:40]), self.assertRaises(ValueError):
                session.execute('address_many', {'refs': refs})

    def test_address_many_wire_failure_and_recovery(self):
        requests = [('address_many', {'refs': ['A1', 'B2']}),
                    ('address_many', {'refs': ['A0']}), ('address', {'ref': 'C3'})]
        raw = b''.join(dumps({'protocol': PROTOCOL, 'id': number, 'operation': operation,
                              'parameters': parameters}) + b'\n'
                       for number, (operation, parameters) in enumerate(requests))
        child = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'xlsx_cli.py'), 'serve'],
                               input=raw, capture_output=True)
        self.assertEqual(child.returncode, 0, child.stderr)
        replies = [loads(line) for line in child.stdout.splitlines()]
        self.assertEqual(replies[0]['result'], [(1, 1), (2, 2)])
        self.assertFalse(replies[1]['ok'])
        self.assertEqual(replies[2]['result'], (3, 3))

    def test_document_wire_example_is_executable(self):
        import re
        doc = (SCRIPTS.parent/'references'/'cli-contract.md').read_text(encoding='utf-8')
        raw = re.search(r'```json\n([^`]+)\n```', doc).group(1).encode('utf-8')
        child = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'xlsx_cli.py'), 'call'], input=raw+b'\n', capture_output=True)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(loads(child.stdout.strip())['result'], (1, 1))

    def test_run_reuses_legacy_success_and_failure_streams(self):
        with TaskDirectory() as task:
            book = Workbook.create({'sheets': [{'name': 'Data', 'cells': {'A1': {'value': '000123'}, 'B1': {'value': 1}}}]})
            book.save(Path(task)/'source.xlsx')
            for arguments in (['read', 'source.xlsx'], ['read', 'missing.xlsx'], ['unknown-command'], ['--help']):
                old = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'stdlib_xlsx.py'), *arguments],
                                     cwd=task, capture_output=True)
                new = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'xlsx_cli.py'), 'run', *arguments],
                                     cwd=task, capture_output=True)
                self.assertEqual((new.returncode, new.stdout, new.stderr), (old.returncode, old.stdout, old.stderr))

    def test_mutation_failure_invalidates_handle_before_any_publication(self):
        requests = [
            ('create', {'spec': {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'original'}}}]}}),
            ('patch', {'handle': 0, 'spec': {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'changed'}}},
                                                       {'name': 'Unknown', 'cells': {'A1': {'value': 'bad'}}}]}}),
            ('publish', {'handle': 0, 'output': 'must-not-exist.xlsx'})]
        raw = b''.join(dumps({'protocol': PROTOCOL, 'id': number, 'operation': operation, 'parameters': parameters})+b'\n'
                       for number, (operation, parameters) in enumerate(requests, 1))
        with TaskDirectory() as task:
            child = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'xlsx_cli.py'), 'serve'],
                                   input=raw, cwd=task, capture_output=True)
            replies = [loads(line) for line in child.stdout.splitlines()]
            self.assertTrue(replies[0]['ok'])
            self.assertFalse(replies[1]['ok'])
            self.assertFalse(replies[2]['ok'])
            self.assertIn('expired', replies[2]['error']['message'])
            self.assertFalse((Path(task)/'must-not-exist.xlsx').exists())

    def test_verify_rejects_plausible_but_wrong_values_or_non_target_change(self):
        for changes, message in [({'B2': {'value': 999}}, 'Target value differs'),
                                 ({'B2': {'value': 200}, 'A2': {'value': 'Changed'}}, 'Non-target cell changed')]:
            source = Workbook.create({'sheets': [{'name': 'Data', 'cells': {'A2': {'value': '甲'}}}]})
            candidate = Workbook.create({'sheets': [{'name': 'Data', 'cells': {'A2': {'value': '甲'}}}]})
            candidate.patch({'sheets': [{'name': 'Data', 'cells': changes}]})
            with self.assertRaisesRegex(ValueError, message):
                verify(source, candidate, {('Data', 'B2'): Decimal(200)})

    def test_formula_range_and_text_literal_use_explicit_bindings(self):
        session = Session()
        self.assertEqual(session.execute('evaluate', {'formula': 'SUM(A1:C1)', 'sheet': 'Metrics',
                                                      'bindings': {'A1': Decimal(1), 'B1': Decimal(2), 'C1': Decimal(3)}}), Decimal(6))
        self.assertEqual(session.execute('evaluate', {'formula': 'IF("A2"="A2",A1,0)', 'sheet': 'Metrics',
                                                      'bindings': {'A1': Decimal(7)}}), Decimal(7))
        with self.assertRaisesRegex(FormulaError, 'outside declared bindings'):
            session.execute('evaluate', {'formula': 'A1+B1', 'sheet': 'Metrics', 'bindings': {'A1': Decimal(1)}})

    def test_cell_snapshot_cannot_modify_remote_state_or_expose_package(self):
        session = Session()
        view = session.execute('create', {'spec': {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'Protected'}}}]}})
        # View serialization must not expose mutable backing references even to
        # direct callers of this format-owner API.
        view['cells']['Data']['A1']['value'] = 'local'
        self.assertEqual(session.book(view['handle']).cells['Data']['A1']['value'], 'Protected')
        self.assertNotIn('parts', view)
        self.assertNotIn('sheets', view)
        session.execute('release', {'handle': view['handle']})
        with self.assertRaises(ValueError):
            session.execute('calculate', {'handle': view['handle']})


if __name__ == '__main__':
    unittest.main()
