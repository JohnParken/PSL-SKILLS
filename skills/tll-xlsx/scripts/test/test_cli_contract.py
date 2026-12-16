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
from xml.etree import ElementTree as ET

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from xlsx_cli_protocol import PROTOCOL, dumps, loads
sys.path.insert(0, str(Path(__file__).resolve().parent))
from task_directory import TaskDirectory
from stdlib_xlsx import NS, Workbook, encoded_xml, xml
from formula_engine import FormulaError
from xlsx_cli import Session, capabilities, verify
from _artifact_runtime import archive_delivery as archive_runtime


class ContractTests(unittest.TestCase):
    def test_capability_alias_has_identical_versioned_contract(self):
        command = [sys.executable, '-I', '-B', str(SCRIPTS / 'xlsx_cli.py')]
        for version in ('2', '3'):
            args = ['capabilities', '--interface-version', version]
            direct = subprocess.check_output(command + args, timeout=15)
            self.assertEqual(subprocess.check_output(command + ['run'] + args, timeout=15), direct)

    def test_capabilities_and_documented_operations_match(self):
        doc = (SCRIPTS.parent/'references'/'cli-contract.md').read_text(encoding='utf-8')
        self.assertEqual(capabilities()['protocol'], PROTOCOL)
        for operation in capabilities()['operations']:
            self.assertIn(operation, doc)

    def test_creation_requires_notice_and_retries_only_archive(self):
        self.assertEqual(capabilities()['interface_version'], 3)
        self.assertTrue(capabilities()['publish_auto_delivery'])
        self.assertTrue(capabilities()['publish_requires_notice'])
        session = Session()
        spec = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': '0001'}}}]}
        handle = session.execute('create', {'spec': spec})['handle']
        request = {'handle': handle, 'output': 'new.xlsx'}
        with TaskDirectory(), patch.dict(os.environ):
            os.environ.pop('ROUTER_CONFIG_VARIABLES', None)
            for extra in ({}, {'ai_notice': False}, {'ai_notice_cell': ['Data', 'A1']},
                          {'ai_notice': True, 'skip_archive': True}, {'ai_notice': True, 'protected_inputs': 'bad'}):
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    session.execute('publish', request | extra)
                self.assertFalse(Path('new.xlsx').exists())
            receipt = session.execute('publish', request | {'ai_notice': True})
            self.assertTrue(receipt['delivery_required'])
            self.assertFalse(receipt['delivery_complete'])
            self.assertEqual(receipt['archive_status'], 'failed')
            self.assertEqual(receipt['delivery']['reason_code'], 'current_question_id_unavailable')
            before = Path('new.xlsx').read_bytes()
            os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'retry'}]})
            retry = Session().execute('delivery', {'output': 'new.xlsx', 'protected_inputs': [], 'expected_sha256': receipt['sha256']})
            self.assertTrue(retry['delivery_complete'])
            self.assertFalse(retry['delivery_required'])
            self.assertEqual(Path('output/retry/new.xlsx').read_bytes(), before)
            self.assertEqual(Path('new.xlsx').read_bytes(), before)
            book = Workbook.create(spec)
            with self.assertRaisesRegex(ValueError, 'ai-notice'):
                book.save('direct.xlsx')
            self.assertFalse(Path('direct.xlsx').exists())
            digest = book.save('direct.xlsx', ai_notice=True)
            self.assertTrue(book.delivery_receipt['archive_verified'])
            self.assertEqual(digest, hashlib.sha256(Path('output/retry/direct.xlsx').read_bytes()).hexdigest())
            self.assertEqual(Workbook.load('direct.xlsx').cells['AI生成声明']['A1']['value'], '本内容由AI生成，仅供参考。')

    def test_failed_creation_calculation_blocks_publication(self):
        with TaskDirectory():
            book = Workbook.create({'sheets': [{'name': 'Data', 'cells': {'A1': {'formula': '1/0'}}}]})
            self.assertEqual(book.calculate()['status'], 'failed')
            with self.assertRaises(ValueError):
                book.publish_delivery('bad.xlsx', ai_notice=True)
            self.assertFalse(Path('bad.xlsx').exists())

    def test_publish_is_pending_until_explicit_delivery_and_missing_id_is_retryable(self):
        self.assertFalse(capabilities(2)['publish_auto_delivery'])
        session = Session(interface_version=2)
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
            request = {'output': 'final.xlsx', 'protected_inputs': []}
            with self.assertRaisesRegex(ValueError, 'original publication SHA-256'):
                session.execute('delivery', request)
            failed = session.execute('delivery', request | {'expected_sha256': published['sha256']})
            self.assertEqual(failed['delivery']['archive_status'], 'failed')
            self.assertEqual(failed['delivery']['reason_code'], 'current_question_id_unavailable')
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
        session = Session(interface_version=2)
        original = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'final'}}}]}
        replacement = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'replacement'}}}]}
        current = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'current'}]})
        with TaskDirectory(), patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': current}):
            created = session.execute('create', {'spec': original})
            published = session.execute('publish', {'handle': created['handle'], 'output': 'final.xlsx'})
            original_bytes = Path('final.xlsx').read_bytes()
            self.assertEqual(published['sha256'], hashlib.sha256(original_bytes).hexdigest())
            Workbook.create(replacement)._save_for_delivery('replacement.xlsx')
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

    def test_edited_protocol_publication_archives_before_reply_and_can_continue(self):
        """A real protocol client can stop after publish without losing its archive."""
        self.assertTrue(capabilities()['edit_publish_auto_delivery'])
        self.assertTrue(capabilities()['edit_publish_requires_notice'])
        spec = {'sheets': [{'name': '清单', 'cells': {'A1': {'value': '0012'}, 'B1': {'value': 10}}}]}
        update = {'sheets': [{'name': '清单', 'cells': {'B1': {'value': 74}}}]}
        current = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'current'}]})
        with TaskDirectory(), patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': current}):
            source = Path('原件.xlsx')
            Workbook.create(spec)._save_for_delivery(source)
            before = source.read_bytes()
            for opening, options in [('open', {'ai_notice': True}), ('open_metadata', {'ai_notice_cell': ['清单', 'D1']})]:
                target = Path(opening + '.xlsx')
                archived = Path('output/current') / target
                requests = [(opening, {'raw': before, 'source': source.name}),
                            ('patch', {'handle': 0, 'spec': update}), ('calculate', {'handle': 0}),
                            ('publish', {'handle': 0, 'output': target.name, **options})]
                raw = b''.join(dumps({'protocol': PROTOCOL, 'id': index, 'operation': op, 'parameters': params}) + b'\n'
                               for index, (op, params) in enumerate(requests))
                child = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'xlsx_cli.py'), 'serve'],
                                       input=raw, capture_output=True, check=True)
                replies = [loads(line) for line in child.stdout.splitlines()]
                self.assertEqual(len(replies), len(requests))
                self.assertTrue(all(item['ok'] for item in replies), replies[-1])
                receipt = replies[-1]['result']
                self.assertTrue(receipt['archive_attempted'])
                self.assertTrue(receipt['archive_verified'])
                self.assertTrue(receipt['same_turn_edit_ready'])
                self.assertFalse(receipt['delivery_required'])
                self.assertEqual(receipt['archive_status'], 'success')
                self.assertEqual(receipt['sha256'], hashlib.sha256(target.read_bytes()).hexdigest())
                self.assertEqual(archived.read_bytes(), target.read_bytes())
                result = Workbook.load(archived)
                self.assertEqual(result.cells['清单']['A1']['value'], '0012')
                self.assertEqual(result.cells['清单']['B1']['value'], 74)
                sheet, cell = options.get('ai_notice_cell', ('AI生成声明', 'A1'))
                self.assertEqual(result.cells[sheet][cell]['value'], '本内容由AI生成，仅供参考。')
                args = ['--ai-notice-cell', sheet, cell, '--continue-edit', target.name, receipt['sha256']]
                child = subprocess.run([sys.executable, '-I', '-B', str(SCRIPTS/'run_xlsx_task.py'), *args],
                                       input=json.dumps(spec), text=True, capture_output=True, check=True)
                self.assertTrue(json.loads(child.stdout)['archive_verified'])
                self.assertEqual(archived.read_bytes(), target.read_bytes())
                self.assertEqual(Workbook.load(archived).cells['清单']['B1']['value'], 10)
                self.assertEqual(source.read_bytes(), before)

    def test_edited_publish_requires_notice_and_blocks_unguarded_save(self):
        """A patch on a created book is also an edit. Never silently fall back to pending publication."""
        session = Session()
        spec = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 1}}}]}
        handle = session.execute('create', {'spec': spec})['handle']
        session.execute('patch', {'handle': handle, 'spec': spec})
        with TaskDirectory():
            with self.assertRaisesRegex(ValueError, 'run_xlsx_task'):
                session.book(handle).save('copy.xlsx', ai_notice=True)
            request = {'handle': handle, 'output': 'copy.xlsx'}
            for extra in ({}, {'ai_notice': False}, {'ai_notice_cell': ['Data', 'A1']},
                          {'ai_notice': True, 'skip_archive': True}, {'ai_notice': True, 'output': '../copy.xlsx'}):
                with self.subTest(extra=extra), self.assertRaises(ValueError):
                    session.execute('publish', request | extra)
                self.assertFalse(Path('copy.xlsx').exists())
                self.assertFalse(Path('output').exists())

    def test_edit_archive_failure_keeps_original_digest_for_delivery_only_retry(self):
        """Missing host context must be visible to protocol callers after successful writing."""
        spec = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 1}}}]}
        with TaskDirectory(), patch.dict(os.environ, {}, clear=False):
            os.environ.pop('ROUTER_CONFIG_VARIABLES', None)
            Workbook.create(spec).save('source.xlsx')
            session = Session()
            session.execute('open', {'source': 'source.xlsx', 'raw': Path('source.xlsx').read_bytes()})
            session.execute('patch', {'handle': 0, 'spec': spec})
            receipt = session.execute('publish', {'output': 'copy.xlsx', 'handle': 0, 'ai_notice': True})
            self.assertTrue(receipt['output_written'])
            self.assertTrue(receipt['archive_attempted'])
            self.assertFalse(receipt['archive_verified'])
            self.assertTrue(receipt['delivery_required'])
            self.assertEqual(receipt['archive_status'], 'failed')
            self.assertEqual(receipt['archive_diagnostics'][0]['reason_code'], 'missing_router_config')
            self.assertFalse(Path('output').exists())
            before = Path('copy.xlsx').read_bytes()
            self.assertEqual(receipt['sha256'], hashlib.sha256(before).hexdigest())
            os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'retry'}]})
            verified = Session().execute('delivery', {'output': 'copy.xlsx', 'protected_inputs': ['source.xlsx'],
                                                      'expected_sha256': receipt['sha256']})
            self.assertTrue(verified['archive_verified'])
            self.assertEqual(Path('output/retry/copy.xlsx').read_bytes(), before)
            self.assertEqual(Path('copy.xlsx').read_bytes(), before)

    def test_failed_patch_or_calculation_cannot_publish_even_after_diagnostics(self):
        """No failed mutation can leave an apparently deliverable file."""
        with TaskDirectory():
            book = Workbook.create({'sheets': [{'name': 'Data', 'cells': {}}]})
            with self.assertRaises(ValueError):
                book.patch({'sheets': [{'name': 'Missing', 'cells': {'A1': {'value': 2}}}]})
            book.patch({'sheets': [{'name': 'Data', 'cells': {'B1': {'value': 3}}}]})
            book.calculate()
            with self.assertRaises(ValueError):
                book.publish_edit('rejected.xlsx', ai_notice=True)
            book = Workbook.create({'sheets': [{'name': 'Data', 'cells': {}}]})
            book.patch({'sheets': [{'name': 'Data', 'cells': {'A1': {'formula': '1/0'}}}]})
            self.assertEqual(book.calculate()['status'], 'failed')
            with self.assertRaises(ValueError):
                book.publish_edit('rejected.xlsx', ai_notice=True)
            self.assertFalse(Path('rejected.xlsx').exists())
            self.assertFalse(Path('output').exists())

    def test_recalculated_input_and_archive_conflict(self):
        """Recalculation alone is a write on an opened workbook. Never replace an unrelated archive."""
        current = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'current'}]})
        with TaskDirectory(), patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': current}):
            Workbook.create({'sheets': [{'name': 'Data', 'cells': {'A1': {'formula': '2+3'}}}]})._save_for_delivery('source.xlsx')
            book = Workbook.load('source.xlsx')
            book.calculate()
            with self.assertRaisesRegex(ValueError, 'run_xlsx_task'):
                book.save('copy.xlsx')
            self.assertFalse(Path('copy.xlsx').exists())
            archive = Path('output/current/copy.xlsx')
            archive.parent.mkdir(parents=True)
            archive.write_bytes(b'original')
            receipt = book.publish_edit('copy.xlsx', ai_notice=True)
            self.assertFalse(receipt['archive_verified'])
            self.assertTrue(receipt['delivery_required'])
            self.assertEqual(receipt['archive_diagnostics'][0]['reason_code'], 'archive_conflict')
            self.assertEqual(archive.read_bytes(), b'original')
            self.assertEqual(Workbook.load('copy.xlsx').cells['Data']['A1']['value'], 5)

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

    def test_verify_checks_declared_number_format_without_permitting_other_style_changes(self):
        spec = {'sheets': [{'name': 'Data', 'cells': {'B2': {'value': None, 'style': 1}}}]}
        source = Workbook.create(spec)
        writes = {('Data', 'B2'): Decimal('9.50')}
        formats = {('Data', 'B2'): '0.00'}
        for extra, expected_format, error in (
            ({}, '0.00', None),
            ({}, '0.000', 'Target number format differs'),
            ({'style': 4}, '0.00', 'Non-number target style changed'),
        ):
            with self.subTest(extra=extra, expected_format=expected_format):
                candidate = Workbook.create(spec)
                candidate.patch({'sheets': [{'name': 'Data', 'cells': {
                    'B2': {'value': Decimal('9.50'), 'number_format': expected_format, **extra},
                }}]})
                if error is None:
                    verify(source, candidate, writes, formats)
                    with self.assertRaisesRegex(ValueError, 'Target style changed'):
                        verify(source, candidate, writes)
                else:
                    with self.assertRaisesRegex(ValueError, error):
                        verify(source, candidate, writes, formats)

    def test_formatting_new_target_cells_keeps_unambiguous_column_and_row_styles(self):
        source = Workbook.create({'sheets': [{'name': 'Data', 'cells': {'A3': {'value': 'keep'}}}]})
        part = source.sheets['Data']
        tree = xml(source.parts[part])
        data = tree.find(NS + 'sheetData')
        row = data.find(NS + 'row')
        row.set('s', '3')
        row.set('customFormat', '1')
        cols = tree.find(NS + 'cols')
        ET.SubElement(cols, NS + 'col', {'min': '2', 'max': '2', 'style': '4'})
        source = Workbook(dict(source.parts) | {part: encoded_xml(tree)})
        candidate = Workbook(dict(source.parts))
        candidate.patch({'sheets': [{'name': 'Data', 'cells': {
            ref: {'value': Decimal('9.50'), 'number_format': '0.00'} for ref in ('B2', 'C3')
        }}]})
        writes = {('Data', ref): Decimal('9.50') for ref in ('B2', 'C3')}
        verify(source, candidate, writes, dict.fromkeys(writes, '0.00'))
        base_xfs = xml(source.parts['xl/styles.xml']).find(NS + 'cellXfs')
        new_xfs = xml(candidate.parts['xl/styles.xml']).find(NS + 'cellXfs')
        for ref, base in (('B2', 4), ('C3', 3)):
            index = int(candidate.cells['Data'][ref]['style'])
            self.assertEqual(new_xfs[index].get('fontId'), base_xfs[base].get('fontId'))
            self.assertEqual(new_xfs[index].get('fillId'), base_xfs[base].get('fillId'))
        with self.assertRaisesRegex(ValueError, 'Conflicting row and column styles'):
            candidate.patch({'sheets': [{'name': 'Data', 'cells': {
                'B3': {'value': 1, 'number_format': '0.00'},
            }}]})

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
