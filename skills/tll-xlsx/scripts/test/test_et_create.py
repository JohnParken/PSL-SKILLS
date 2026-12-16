"""ET value transfer and host-facing delivery state regression tests."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO, TextIOWrapper
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SCRIPTS), str(SCRIPTS / 'test')]
from task_directory import TaskDirectory
from stdlib_xlsx import Workbook
import run_xlsx_task
import xlsx_et_batch


class TransferTests(unittest.TestCase):
    """Use the public runner and a separate working directory for each test."""

    def setUp(self):
        task = TaskDirectory()
        self.addCleanup(task.cleanup)
        self.source = {'schema_version': 'biff8_readonly_v1', 'status': 'ok', 'partial': False,
                       'date_system': '1904', 'biff_parsed': True, 'cell_count': 5,
                       'cell_value_coverage': 'complete_within_declared_sheets', 'omissions_affect_cell_values': False,
                       'sheets': [{'name': '业务', 'cells': {
                           'A1': {'type': 'text', 'value': '编号'},
                           'A2': {'type': 'text', 'value': '000012'},
                           'B2': {'type': 'number', 'value': '123.450000000000001'},
                           'C2': {'type': 'number', 'value': '30', 'numeric_interpretation': {'status': 'interpreted', 'kind': 'date'}}}},
                                  {'name': '其他', 'cells': {'B3': {'type': 'boolean', 'value': False}}}]}

    def store(self):
        """Bind a new snapshot to its SHA-256."""
        raw = json.dumps(self.source).encode()
        Path('source.et').write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    def invoke(self, *args, hosted=True, spec=None):
        """Inject only the ET provider response. Exercise the production parser, writer and receipt."""
        argv = ['run_xlsx_task.py', '--ai-notice', *args]
        output = StringIO()
        data = json.dumps(spec).encode() if spec else b''
        with TextIOWrapper(BytesIO(data)) as stream, patch.object(sys, 'stdin', stream), patch.object(sys, 'argv', argv), patch.dict(os.environ):
            os.environ.pop('ROUTER_CONFIG_VARIABLES', None)
            if hosted:
                os.environ['ROUTER_CONFIG_VARIABLES'] = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'route'}]})
            with patch('xlsx_et_batch._extract', return_value=json.dumps(self.source).encode()), redirect_stdout(output):
                code = run_xlsx_task.main()
        return code, json.loads(output.getvalue())

    def transfer(self, *args, hosted=True):
        """Use the ET entry without a stdin specification."""
        return self.invoke('--from-et', 'source.et', 'copy.xlsx', '--expected-sha256', self.store(), *args, hosted=hosted)

    def test_untrusted_or_incompatible_pair_stops(self):
        """Reject a task-local or linked provider and a mismatched public contract."""
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            provider = root / 'et'
            scripts = provider / 'scripts'
            scripts.mkdir(parents=True)
            (provider / 'SKILL.md').write_text('---\nname: et\n---\n', encoding='utf-8')
            (scripts / 'read_et.py').write_text('ET_TRANSFER_VERSION = 2\ndef transfer_values(*args):\n    raise AssertionError()\n', encoding='utf-8')
            with patch.object(xlsx_et_batch, '__file__', str(root / 'tll-xlsx/scripts/xlsx_et_batch.py')):
                with self.assertRaisesRegex(ValueError, 'transfer v1'):
                    xlsx_et_batch._extract(b'input', 'a.et')
                with patch.object(Path, 'cwd', return_value=root), self.assertRaisesRegex(ValueError, 'Unsafe'):
                    xlsx_et_batch._extract(b'input', 'a.et')
                if os.name == 'posix':
                    (scripts / 'other.py').symlink_to(scripts / 'read_et.py')
                    with self.assertRaisesRegex(ValueError, 'Linked'):
                        xlsx_et_batch._extract(b'input', 'a.et')

    def test_saved_types_dates_and_formula_opt_in(self):
        """Verify typed values and require explicit cache acceptance."""
        self.source['sheets'][0]['cells']['B2'].update(formula={}, cache_status='unverified')
        self.assertEqual(self.transfer()[0], 1)
        self.assertFalse(Path('copy.xlsx').exists())
        code, receipt = self.transfer('--use-cached-values')
        self.assertEqual(code, 0, receipt)
        self.assertTrue(receipt['delivery_complete'])
        self.assertEqual(receipt['et_transfer']['cached_formulas_unverified'], 1)
        book = Workbook.load('output/route/copy.xlsx')
        self.assertTrue(book.date1904)
        self.assertIs(book.cells['其他']['B3']['value'], False)
        self.assertEqual(book.cells['业务']['A2']['value'], '000012')
        self.assertEqual(book.cells['业务']['B2']['value'], Decimal('123.450000000000001'))
        self.assertIsNone(book.cells['业务']['B2'].get('formula'))
        self.assertEqual(book.cells['业务']['C2']['value'], Decimal(30))

    def test_incomplete_input_never_publishes(self):
        """Metadata opt-in must not waive value completeness."""
        for change in ({'cell_count': 9}, {'truncated': True}, {'sheet_coverage': {'declared': 3, 'read': 2}},
                       {'schema_version': 'et_content_page_v1'}, {'omissions_affect_cell_values': True},
                       {'status': 'partial', 'partial': True, 'cell_value_coverage': 'missing_formula_caches', 'omissions_affect_cell_values': True}):
            with self.subTest(change=change), patch.dict(self.source, change):
                self.assertEqual(self.transfer('--accept-metadata-partial')[0], 1)
                self.assertFalse(Path('copy.xlsx').exists())
        self.source['sheets'][0]['hidden_state'] = 1
        self.assertEqual(self.transfer()[0], 1)
        self.assertFalse(Path('output').exists())

    def test_header_only_candidate_is_rejected_before_publication(self):
        """Simulate loss of all detail rows in the writer."""
        original = Workbook.create
        def drop_detail(spec, **kwargs):
            spec['sheets'][0]['cells'] = {'A1': {'value': '编号'}}
            return original(spec, **kwargs)
        with patch.object(Workbook, 'create', side_effect=drop_detail):
            code, result = self.transfer()
        self.assertEqual(code, 1)
        self.assertIn('value mismatch', result['message'])
        self.assertFalse(Path('copy.xlsx').exists())
        self.assertFalse(Path('output').exists())

    def test_missing_config_and_legacy_exit_contract(self):
        """Keep the primary file and distinguish legacy exit codes."""
        spec = {'sheets': [{'name': '表格', 'cells': {'A1': {'value': '0001'}}}]}
        cases = [('default.xlsx', self.invoke('--create', 'default.xlsx', hosted=False, spec=spec), 4),
                 ('copy.xlsx', self.transfer(hosted=False), 4),
                 ('strict.xlsx', self.invoke('--require-delivery', '--create', 'strict.xlsx', hosted=False, spec=spec), 4),
                 ('legacy.xlsx', self.invoke('--legacy-exit', '--verbose', '--create', 'legacy.xlsx', hosted=False, spec=spec), 0)]
        for name, (code, result), expected in cases:
            self.assertEqual(code, expected, result)
            self.assertTrue(result['business_complete'])
            self.assertTrue(result['retry_archive_only'])
            self.assertFalse(result['delivery_complete'])
            self.assertEqual(result['archive_diagnostics'][0]['reason_code'], 'missing_router_config')
            self.assertEqual(hashlib.sha256(Path(name).read_bytes()).hexdigest(), result['sha256'])
        self.assertFalse(Path('output').exists())

    def test_require_data_and_minimum_rows(self):
        """Allow an empty template only when detail is not requested."""
        self.source['sheets'] = [{'name': '模板', 'cells': {'A1': {'type': 'text', 'value': '编号'}}}]
        self.source['cell_count'] = 1
        for opts in (('--require-data',), ('--header-rows', '0', '--min-data-rows', '2')):
            code, result = self.transfer(*opts)
            self.assertEqual(code, 1)
            self.assertIn('Insufficient business', result['message'])
            self.assertFalse(Path('copy.xlsx').exists())
        self.assertEqual(self.transfer('--header-rows', '1', '--allow-empty-data')[0], 0)

    def test_formats_and_fallback_are_inspected_in_archive(self):
        """Compare actual formats independently of the writer."""
        from openpyxl import load_workbook
        masks = ['000000', '0.00%', '#,##0.00', '0.00', 'yyyy年m月d日', '[Red]0;[Blue]0']
        self.source['cell_count'] = len(masks)
        self.source['sheets'] = [{'name': '明细', 'cells': {
            'A' + str(i): {'type': 'number', 'value': '12', 'numeric_interpretation': {'format_code': mask}}
            for i, mask in enumerate(masks, 1)}}]
        code, result = self.transfer()
        self.assertEqual(code, 0, result)
        self.assertEqual(result['et_transfer']['unsupported_formats'], 1)
        book = load_workbook('output/route/copy.xlsx', read_only=True)
        try:
            self.assertEqual([row[0].number_format for row in book.active.rows], masks[:-1] + ['General'])
        finally:
            book.close()

    def test_conflict_is_not_immediately_retryable(self):
        """A different archive is never overwritten or treated as a successful delivery."""
        archived = Path('output/route/copy.xlsx')
        archived.parent.mkdir(parents=True)
        archived.write_bytes(b'prior')
        code, result = self.transfer()
        self.assertEqual(code, 4, result)
        self.assertEqual(result['recovery_action'], 'resolve_archive_conflict')
        self.assertFalse(result['retry_allowed_now'])
        self.assertEqual(archived.read_bytes(), b'prior')
        self.assertTrue(Path('copy.xlsx').is_file())

    def test_batch_projection_sum_and_partial_conflict(self):
        """One conflict must not prevent other deliveries; preserve typed keys and Decimal."""
        cells = {'A1': {'type': 'text', 'value': '编号'}, 'B1': {'type': 'text', 'value': '金额'}}
        for row, key, amount in [(2, '001', '0.1'), (3, '001', '0.2'), (4, '002', '0.3')]:
            cells['A' + str(row)] = {'type': 'text', 'value': key}
            cells['B' + str(row)] = {'type': 'number', 'value': amount}
        self.source.update(cell_count=len(cells), sheets=[{'name': '明细', 'cells': cells}])
        archived = Path('output/route/conflict.xlsx')
        archived.parent.mkdir(parents=True)
        archived.write_bytes(b'prior')
        plan = {'outputs': [
            {'output': 'conflict.xlsx'},
            {'output': '筛选.xlsx', 'sheet': '明细', 'columns': ['编号'], 'filters': [{'column': '金额', 'op': '>', 'value': 0.2}]},
            {'output': '合计.xlsx', 'sheet': '明细', 'sum': '金额', 'group_by': ['编号']}]}
        code, result = self.invoke('--et-plan', 'source.et', '--expected-sha256', self.store(), spec=plan)
        self.assertEqual(code, 4, result)
        self.assertEqual(result['generated_count'], 3)
        self.assertEqual(result['archived_count'], 2)
        self.assertFalse(result['delivery_complete'])
        self.assertEqual(archived.read_bytes(), b'prior')
        self.assertEqual(Workbook.load('output/route/筛选.xlsx').cells['明细']['A2']['value'], '002')
        grouped = Workbook.load('output/route/合计.xlsx').cells['明细']
        self.assertEqual(grouped['A2']['value'], '001')
        self.assertEqual(grouped['B2']['value'], Decimal('0.3'))
        self.assertEqual(grouped['B3']['value'], Decimal('0.3'))

    def test_zero_matches_isolate_batch_and_require_authorization(self):
        cells = {'A1': {'type': 'text', 'value': '金额'}, 'A2': {'type': 'number', 'value': '10'}}
        self.source.update(cell_count=2, sheets=[{'name': '明细', 'cells': cells}])
        request = {'output': 'empty.xlsx', 'sheet': '明细', 'columns': ['金额'], 'filters': [{'column': '金额', 'op': '>', 'value': 20}]}
        args = ('--et-plan', 'source.et', '--expected-sha256', self.store())
        code, result = self.invoke(*args, spec={'outputs': [request, {'output': 'copy.xlsx'}]})
        self.assertEqual(code, 1, result)
        self.assertEqual(result['files'][0]['reason_code'], 'no_matching_rows')
        self.assertEqual(result['archived_count'], 1)
        self.assertFalse(Path('empty.xlsx').exists())
        self.assertFalse(Path('output/route/empty.xlsx').exists())
        self.assertEqual(Workbook.load('output/route/copy.xlsx').cells['明细']['A2']['value'], 10)
        code, result = self.invoke(*args, '--allow-empty-data', spec={'outputs': [request]})
        self.assertEqual(code, 0, result)
        self.assertEqual(result['files'][0]['et_transfer']['matched_rows'], 0)

    def test_sum_reports_source_cache_even_when_formula_disappears(self):
        """A derived sum remains subject to unverified source cache risk."""
        cells = self.source['sheets'][0]['cells']
        cells['B1'] = {'type': 'text', 'value': '金额'}
        cells['B2'].update(formula={}, cache_status='unverified')
        self.source['cell_count'] += 1
        plan = {'outputs': [{'output': 'sum.xlsx', 'sheet': '业务', 'sum': '金额'}]}
        args = ('--et-plan', 'source.et', '--expected-sha256', self.store())
        self.assertEqual(self.invoke(*args, spec=plan)[0], 1)
        code, result = self.invoke(*args, '--use-cached-values', spec=plan)
        self.assertEqual(code, 0, result)
        metrics = result['files'][0]['et_transfer']
        self.assertEqual(metrics['source_cached_formulas_unverified'], 1)
        self.assertEqual(metrics['cached_formulas_unverified'], 0)

    def test_incompatible_inputs_are_rejected(self):
        """Reject mixed legacy flags, duplicate targets, ambiguous source and nonfinite filters."""
        digest = self.store()
        for outputs in ([{'output': 'a.xlsx'}, {'output': 'A.xlsx'}],
                        [{'output': '../a.xlsx'}], [{'output': 'a.xlsx', 'sheet': 'unknown', 'sum': 'bad'}],
                        [{'output': 'a.xlsx', 'sheet': '业务', 'filters': [{'column': '编号', 'op': '=', 'value': float('inf')}]}]):
            code, result = self.invoke('--et-plan', 'source.et', '--expected-sha256', digest, spec={'outputs': outputs})
            self.assertEqual(code, 1, result)
        self.assertEqual(self.transfer('--legacy-exit')[0], 1)
        self.assertFalse(list(Path('.').glob('*.xlsx')))
