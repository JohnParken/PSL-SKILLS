# SPDX-License-Identifier: MIT
"""Cross-skill handoff tests: et (--profile full --output) -> tll-xlsx workflow."""
from contextlib import closing
from decimal import Decimal
from io import BytesIO
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ET_ROOT = ROOT / 'skills' / 'et'
XLSX_SCRIPTS = ROOT / 'skills' / 'tll-xlsx' / 'scripts'
sys.path[:0] = [str(ET_ROOT / 'scripts' / 'test'), str(XLSX_SCRIPTS)]

from stdlib_xlsx import Workbook
from xlsx_cli_protocol import PROTOCOL, dumps, loads
from test_wps_biff5 import formula, label, number, synthetic_cfb as biff5_cfb, workbook as biff5_workbook
from test_wps_biff8 import cell as biff8_cell, rec as biff8_rec, workbook as biff8_workbook
from test_wps_cfb import synthetic_cfb as biff8_cfb


class EtXlsxWorkflowHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        interpreter = os.environ.get('TLL_XLSX_TEST_PYTHON') or sys.executable
        if not Path(interpreter).is_absolute() or not os.access(interpreter, os.X_OK):
            raise unittest.SkipTest('A usable interpreter with the pinned TLL-XLSX dependencies is unavailable')
        probe = subprocess.run(
            [interpreter, '-I', '-B', '-c',
             'import json, openpyxl, pandas\n'
             'print(json.dumps('
             '{"openpyxl": openpyxl.__version__, "pandas": pandas.__version__}))'],
            capture_output=True, check=False, text=True, timeout=20,
        )
        if probe.returncode:
            raise unittest.SkipTest('The selected interpreter cannot import the pinned TLL-XLSX dependencies')
        dependencies = json.loads(probe.stdout)
        if dependencies != {'openpyxl': '3.0.7', 'pandas': '2.3.3'}:
            raise unittest.SkipTest('The selected interpreter does not provide openpyxl==3.0.7 and pandas==2.3.3')
        cls.tll_python = interpreter

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='et-xlsx-handoff-')
        self.previous = Path.cwd()
        os.chdir(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(os.chdir, self.previous)

    @staticmethod
    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    @staticmethod
    def run_et(*args):
        return subprocess.run(
            [sys.executable, '-I', '-B', str(ET_ROOT / 'scripts' / 'et_cli.py'), *args],
            capture_output=True, text=True, timeout=60, check=False,
        )

    def run_tll_xlsx(self, script, *args, stdin=None, env=None):
        return subprocess.run(
            [self.tll_python, '-I', '-B', str(XLSX_SCRIPTS / script), *args],
            input=stdin, env=env, capture_output=True, text=True, timeout=60, check=False,
        )

    def _amount_data(self):
        from openpyxl import Workbook as Native
        book = Native()
        book.active.title = 'S'
        for row in [['Key', 'Amount', 'Quarter', 'Quantity'], ['0001', 10000, 'Q1', 2], ['0001', 20000, 'Q2', 3], ['0002', 0, 'Q1', 4]]:
            book.active.append(row)
        dim = book.create_sheet('D')
        for row in [['Key', 'Area'], ['0001', 'North'], ['0002', 'South']]:
            dim.append(row)
        book.save('amount.et')
        book.close()
        book = Native()
        book.active.title = 'Target'
        for row in [['Key', 'Amount', 'Prior'], ['0002'], ['0001']]:
            book.active.append(row)
        book.save('target.xlsx')
        book.close()

    def _deliver(self, *args, spec=None, success=True):
        env = dict(os.environ, ROUTER_CONFIG_VARIABLES=json.dumps({'commonParam': [{'name': 'questionId', 'value': 'reports'}]}))
        result = self.run_tll_xlsx('run_xlsx_task.py', *args, stdin=json.dumps(spec) if spec else None, env=env)
        if not success:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            return result.stdout
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        self.assertTrue(receipt['delivery_complete'])
        for item in receipt.get('files', [receipt]):
            path = Path(item['output'])
            self.assertEqual(path.read_bytes(), (Path('output/reports') / path).read_bytes())
            self.assertTrue(item['archive_verified'])
        return receipt

    def _with_missing_auxiliary(self):
        from openpyxl import load_workbook
        self._amount_data()
        with open('amount.et', 'rb') as stream, closing(load_workbook(stream)) as book:
            book['S']['D2'] = '=1+1'
            book.save('scoped.et')

    def test_scoped_original_never_waives_relevant_gaps_or_full_copy(self):
        self._with_missing_auxiliary()
        before = self.digest('scoped.et')
        args = ['--ai-notice', '--et-plan', 'scoped.et']
        item = dict(output='selected.xlsx', sheet='S', columns=['Key', 'Amount'])
        receipt = self._deliver(*args, spec={'outputs': [item]})
        transfer = receipt['files'][0]['et_transfer']
        self.assertEqual(transfer['source_status'], 'partial')
        self.assertEqual(transfer['verified_regions'][0]['required_columns'], ['A', 'B'])
        cells = Workbook.load('selected.xlsx').cells['S']
        self.assertEqual([cells[k]['value'] for k in ('A2', 'B2', 'B3', 'B4')], ['0001', 10000, 20000, 0])
        item.update(output='filtered.xlsx', filters=[dict(column='Quantity', op='>', value=0)])
        failure = self._deliver(*args, '--accept-metadata-partial', spec={'outputs': [item]}, success=False)
        self.assertIn('D2', failure)
        self.assertFalse(Path('filtered.xlsx').exists())
        self._deliver('--ai-notice', '--from-et', 'scoped.et', 'full.xlsx', '--accept-metadata-partial', success=False)
        self.assertFalse(Path('full.xlsx').exists())
        self.assertEqual(self.digest('scoped.et'), before)

    def test_scoped_excel_error_does_not_taint_amount(self):
        from openpyxl import load_workbook
        self._amount_data()
        with open('amount.et', 'rb') as stream, closing(load_workbook(stream)) as book:
            book['S']['D2'] = '#DIV/0!'
            book.save('error.et')
        args = ['--ai-notice', '--et-plan', 'error.et']
        ok = self._deliver(*args, spec={'outputs': [dict(output='sum.xlsx', sheet='S', sum='Amount')]})
        self.assertEqual(ok['files'][0]['et_transfer']['verified_regions'][0]['required_columns'], ['B'])
        self.assertEqual(Workbook.load('sum.xlsx').cells['S']['A2']['value'], 30000)
        self._deliver(*args, '--accept-metadata-partial', spec={'outputs': [dict(output='bad.xlsx', sheet='S', sum='Quantity')]}, success=False)
        self.assertFalse(Path('bad.xlsx').exists())

    def test_explicit_filter_excludes_missing_measure_before_handoff(self):
        self._with_missing_auxiliary()
        item = dict(output='only.xlsx', sheet='S', sum='Quantity', filters=[dict(column='Quarter', op='=', value='Q2')])
        args = ['--ai-notice', '--et-plan', 'scoped.et']
        result = self._deliver(*args, spec={'outputs': [item]})
        self.assertEqual(Workbook.load('only.xlsx').cells['S']['A2']['value'], 3)
        self.assertEqual(result['files'][0]['et_transfer']['verified_regions'][0]['excluded_rows'], 2)
        item.update(output='bad.xlsx', filters=[dict(column='Amount', op='=', value=10000)])
        self._deliver(*args, spec={'outputs': [item]}, success=False)
        self.assertFalse(Path('bad.xlsx').exists())

    def test_unverified_pivot_axes_cannot_be_exported(self):
        self._with_missing_auxiliary()
        for axes in [('Quantity', 'Key'), ('Key', 'Quantity')]:
            query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                     'sources': {'f': dict(file='scoped.et', sheet='S', range='A1:D4', header_rows=1)},
                     'pivot': dict(rows=[axes[0]], columns=[axes[1]], metrics=['合计']),
                     'aggregates': {'合计': dict(op='sum', column='Amount')}}
            run = subprocess.run([sys.executable, '-I', '-B', str(ET_ROOT / 'scripts/et_cli.py'), 'compute'],
                                 input=json.dumps(query), text=True, capture_output=True, timeout=60, check=False)
            self.assertEqual(run.returncode, 3, run.stdout)
            data = json.loads(run.stdout)
            self.assertEqual(data['pivot_integrity']['status'], 'unverified')
            self.assertEqual(data['metric_integrity']['合计']['status'], 'complete')
            Path('pivot.json').write_text(run.stdout, encoding='utf-8')
            self._deliver('--ai-notice', '--from-compute', 'pivot.json', '--expected-sha256', self.digest('pivot.json'),
                          '--pivot-result', '--output', 'risk.xlsx', success=False)
            self.assertFalse(Path('risk.xlsx').exists())

    def test_scoped_lookup_and_template_sum(self):
        self._with_missing_auxiliary()
        lookup = dict(sheet='S', dimension='D', on={'Key': 'Key'}, select={'Area': 'Region'})
        item = dict(output='group.xlsx', sheet='S', sum='Amount', group_by=['Region'])
        self._deliver('--ai-notice', '--et-plan', 'scoped.et', spec={'outputs': [item], 'lookups': [lookup]})
        cells = Workbook.load('group.xlsx').cells['S']
        self.assertEqual([cells[k]['value'] for k in ('A2', 'B2', 'B3')], ['North', 30000, 0])
        plan = dict(schema_version='et_sum_fill_v1', unit='元',
                    target=dict(path='target.xlsx', sheet='Target', range='A1:C3', key='A'),
                    sources=[dict(path='scoped.et', sheet='S', range='A1:D4', key='A', measure='B', column='B', period='当期')])
        args = ['--ai-notice-cell', 'Target', 'D1', '--apply-plan']
        result = self._deliver(*args, 'fill.xlsx', spec=plan)
        self.assertEqual(result['verified_region_count'], 1)
        self.assertFalse(result['accepted_metadata_only'])
        cells = Workbook.load('fill.xlsx').cells['Target']
        self.assertEqual([cells[k]['value'] for k in ('B2', 'B3')], [0, 30000])
        plan['sources'][0]['measure'] = 'D'
        self._deliver(*args, 'denied.xlsx', spec=plan, success=False)
        self.assertFalse(Path('denied.xlsx').exists())

    def test_verified_compute_scope_and_conflicting_evidence(self):
        self._with_missing_auxiliary()
        query = {'schema_version': 'tabular_compute_v1', 'from': 'fact',
                 'sources': {'fact': dict(file='scoped.et', sheet='S', range='A1:D4', header_rows=1)},
                 'group_by': ['Key'], 'aggregates': {'Amount': {'op': 'sum', 'column': 'Amount'}}}
        run = subprocess.run([sys.executable, '-I', '-B', str(ET_ROOT / 'scripts/et_cli.py'), 'compute'],
                             input=json.dumps(query), text=True, capture_output=True, check=False, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        data = json.loads(run.stdout)
        Path('scope.json').write_text(run.stdout, encoding='utf-8')
        args = ['--ai-notice', '--from-compute', 'scope.json', '--expected-sha256']
        result = self._deliver(*args, self.digest('scope.json'), '--output', 'confirmed.xlsx')
        self.assertEqual(result['et_transfer']['verified_regions'][0]['required_columns'], ['A', 'B'])
        data['sources']['fact']['field_integrity']['status'] = 'unverified'
        Path('scope.json').write_text(json.dumps(data), encoding='utf-8')
        self._deliver(*args, self.digest('scope.json'), '--output', 'forged.xlsx', success=False)
        self.assertFalse(Path('forged.xlsx').exists())

    def test_isolated_officeart_and_scoped_template_edit(self):
        from test_drawing_isolation import drawing_workbook, malformed_shape_drawing, value_record
        stream = drawing_workbook(malformed_shape_drawing(), value_record(1, 42))
        Path('shape.et').write_bytes(biff8_cfb({'Workbook': stream}))
        receipt = self._deliver('--ai-notice', '--from-et', 'shape.et', 'shape.xlsx')
        self.assertTrue(receipt['et_transfer']['accepted_metadata_only'])
        self.assertEqual(receipt['et_transfer']['source_status'], 'partial')
        self.assertEqual(Workbook.load('shape.xlsx').cells['中文表1']['A2']['value'], 42)
        self._with_missing_auxiliary()
        args = ['--ai-notice-cell', 'Target', 'D1', '--from-et-edit', 'scoped.et', '--edit', 'target.xlsx', '--output', 'updated.xlsx']
        from openpyxl import load_workbook
        with BytesIO(Path('target.xlsx').read_bytes()) as snapshot, closing(load_workbook(snapshot)) as book:
            book.active['B2'] = 10
            book.active['B3'] = 20
            book.save('target.xlsx')
        plan = dict(sheet='S', target='Target', key='Key', columns={'Amount': 'Amount'}, mode='group_sum', overwrite='add_values')
        receipt = self._deliver(*args, spec=plan)
        self.assertEqual(receipt['et_transfer']['verified_regions'][0]['required_columns'], ['A', 'B'])
        self.assertEqual(Workbook.load('updated.xlsx').cells['Target']['B3']['value'], 30020)

    def test_direct_increment_requires_explicit_grouping(self):
        from openpyxl import load_workbook
        self._amount_data()
        with BytesIO(Path('target.xlsx').read_bytes()) as snapshot, closing(load_workbook(snapshot)) as book:
            book.active['B2'] = 17
            book.active['B3'] = 32
            book.save('target.xlsx')
        args = ['--ai-notice-cell', 'Target', 'D1', '--from-et-edit', 'amount.et', '--edit', 'target.xlsx', '--output', 'added.xlsx']
        plan = dict(sheet='S', target='Target', key='Key', columns={'Amount': 'Amount'}, overwrite='add_values')
        self.assertIn('group_sum', self._deliver(*args, spec=plan, success=False))
        plan['mode'] = 'group_sum'
        for change in [dict(overwrite='replace_values'), dict(columns={'Quarter': 'Amount'}), dict(on_missing_source='skip')]:
            self._deliver(*args, spec={**plan, **change}, success=False)
            self.assertFalse(Path('added.xlsx').exists())
        receipt = self._deliver(*args, spec=plan)
        self.assertEqual(receipt['content_summary']['source_data_rows'], 3)
        self.assertEqual(receipt['content_summary']['source_groups'], 2)
        cells = Workbook.load('added.xlsx').cells['Target']
        self.assertEqual([cells[ref]['value'] for ref in ('B2', 'B3')], [17, 30032])

    def test_sum_short_plan(self):
        self._amount_data()
        plan = dict(schema_version='et_sum_fill_v1', unit='元',
                    target=dict(path='target.xlsx', sheet='Target', range='A1:C3', key='A'),
                    sources=[dict(path='amount.et', sheet='S', range='A1:C4', key='A', measure='B', column=col, period=col)
                             for col in ('B', 'C')])
        receipt = self._deliver('--ai-notice-cell', 'Target', 'D1', '--apply-plan', 'sum.xlsx', spec=plan)
        self.assertTrue(receipt['accepted_metadata_only'])
        cells = Workbook.load('sum.xlsx').cells['Target']
        self.assertEqual([cells[ref]['value'] for ref in ('B2', 'C2', 'B3', 'C3')], [0, 0, 30000, 30000])
        plan['sources'][0]['range'] = 'A1:C3'
        plan['missing_target'] = 'keep_blank'
        receipt = self._deliver('--ai-notice-cell', 'Target', 'D1', '--accept-metadata-partial', '--apply-plan', 'sparse.xlsx', spec=plan)
        self.assertTrue(receipt['accepted_metadata_only'])
        cells = Workbook.load('sparse.xlsx').cells['Target']
        self.assertIsNone(cells.get('B2', {}).get('value'))
        self.assertEqual(cells['C2']['value'], 0)
        plan['sources'][0]['sha256'] = '0' * 64
        self._deliver('--ai-notice-cell', 'Target', 'D1', '--apply-plan', 'bad.xlsx', spec=plan, success=False)
        self.assertFalse(Path('bad.xlsx').exists())

    def test_direct_lookup_and_exact_rows(self):
        self._amount_data()
        lookup = dict(sheet='S', dimension='D', on={'Key': 'Key'}, select={'Area': 'Region'})
        plan = dict(lookups=[lookup], outputs=[dict(output='joined.xlsx', sheet='S', columns=['Key', 'Region', 'Amount'])])
        args = ['--ai-notice', '--et-plan', 'amount.et', '--expected-data-rows']
        self.assertIn('row_count_mismatch', self._deliver(*args, '2', spec=plan, success=False))
        self.assertFalse(Path('joined.xlsx').exists())
        self._deliver(*args, '3', spec=plan)
        cells = Workbook.load('joined.xlsx').cells['S']
        self.assertEqual([cells[ref]['value'] for ref in ('B2', 'B3', 'B4')], ['North', 'North', 'South'])
        plan['outputs'][0]['output'] = 'duplicate.xlsx'
        lookup.update(dimension='S', select={'Amount': 'Region'})
        self.assertIn('Repeated dimension', self._deliver(*args, '3', spec=plan, success=False))
        self.assertFalse(Path('duplicate.xlsx').exists())

    def test_lookup_sum_conversion_before_ordering(self):
        self._amount_data()
        lookup = dict(sheet='S', dimension='D', on={'Key': 'Key'}, select={'Area': 'Region'}, file='dimension.et')
        Path('dimension.et').write_bytes(Path('amount.et').read_bytes())
        plan = dict(lookups=[lookup], outputs=[dict(output='regions.xlsx', sheet='S', target='Summary', group_by=['Region'],
                                                   sum='Amount', label='Amount', units={'Amount': dict(from_unit='元', to_unit='万元', decimals=2)},
                                                   order_by=[dict(field='Amount（万元）', descending=True), dict(field='Region')])])
        self._deliver('--ai-notice', '--et-plan', 'amount.et', spec=plan)
        cells = Workbook.load('regions.xlsx').cells['Summary']
        self.assertEqual([cells[k]['value'] for k in ('B1', 'A2', 'B2', 'A3', 'B3')], ['Amount（万元）', 'North', 3, 'South', 0])
        self.assertEqual(self.digest('amount.et'), self.digest('dimension.et'))

    def test_compute_views(self):
        self._amount_data()
        original = self.digest('target.xlsx')
        for mode in ('keyed', 'pivot', 'units', 'add'):
            query = {'schema_version': 'tabular_compute_v1', 'from': 'fact',
                     'sources': {'fact': dict(file='amount.et', sheet='S', range='A1:C4', header_rows=1, types={'Key': 'text', 'Amount': 'decimal'})},
                     'group_by': ['Key'], 'aggregates': {'Amount': {'op': 'sum', 'column': 'Amount'}}}
            if mode == 'add':
                query['row_products'] = {'Product': ['Amount', 'Quantity']}
                query['aggregates'] = {'Increase': {'op': 'sum', 'column': 'Product'}}
                query['sources']['fact']['range'] = 'A1:D4'
                query['sources']['fact']['types']['Quantity'] = 'decimal'
                query['output'] = dict(layout='keyed', key_by=['Key'])
            if mode == 'keyed':
                query['output'] = dict(layout='keyed', key_by=['Key'])
            if mode == 'pivot':
                query['pivot'] = dict(rows=['Key'], columns=['Quarter'], metrics=['Amount'])
            result = subprocess.run([sys.executable, '-I', '-B', str(ET_ROOT / 'scripts/et_cli.py'), 'compute', '--output-temp', 'data.json'],
                                    input=json.dumps(query), text=True, capture_output=True, check=False, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            meta = json.loads(result.stdout)
            args = ['--from-compute', 'data.json', '--expected-sha256', meta['sha256'], '--cleanup-manifest', meta['cleanup_manifest'],
                    '--output', mode + '.xlsx', '--result-sheet', 'Report']
            if mode == 'keyed':
                self._deliver(*args, '--ai-notice-cell', 'Target', 'D1', '--edit', 'target.xlsx',
                              spec=dict(sheet='Report', target='Target', key='Key', columns={'Amount': 'Amount'}))
                cells = Workbook.load('keyed.xlsx').cells['Target']
                self.assertEqual([cells[k]['value'] for k in ('A2', 'B2', 'B3')], ['0002', 0, 30000])
                self.assertEqual(self.digest('target.xlsx'), original)
            elif mode == 'add':
                from openpyxl import load_workbook
                with BytesIO(Path('target.xlsx').read_bytes()) as snapshot, closing(load_workbook(snapshot)) as book:
                    book.active['B2'] = 9
                    book.active['B3'] = 1000
                    book.save('prior.xlsx')
                self._deliver(*args, '--ai-notice-cell', 'Target', 'D1', '--edit', 'prior.xlsx',
                              spec=dict(sheet='Report', target='Target', key='Key', columns={'Increase': 'Amount'}, overwrite='add_values'))
                cells = Workbook.load('add.xlsx').cells['Target']
                self.assertEqual([cells[k]['value'] for k in ('B2', 'B3')], [9, 81000])
            elif mode == 'pivot':
                self._deliver(*args, '--ai-notice', '--pivot-result')
                cells = Workbook.load('pivot.xlsx').cells['Report']
                self.assertEqual([cells[k]['value'] for k in ('B1', 'B2', 'C2', 'B3')], ['Q1 / Amount', 10000, 20000, 0])
                self.assertIsNone(cells.get('C3', {}).get('value'))
            else:
                self._deliver(*args, '--ai-notice', '--metric-unit', 'Amount', '元', '吨', success=False)
                self.assertFalse(Path('units.xlsx').exists())
                self._deliver(*args, '--ai-notice', '--metric-unit', 'Amount', '元', '万元')
                cells = Workbook.load('units.xlsx').cells['Report']
                self.assertEqual([cells[k]['value'] for k in ('B1', 'B2', 'B3')], ['Amount（万元）', 3, 0])
            self.assertFalse(Path('data.json').exists())
            self.assertFalse(Path(meta['cleanup_manifest']).exists())

    def test_direct_metadata_and_registered_handoff(self):
        """Use actual OOXML extraction and reject conflicting coverage or altered ownership."""
        from openpyxl import Workbook as Native
        self._create_target()
        source = Native()
        source.active.title = 'S'
        source.active.append(['Key', 'Amount'])
        source.active.append(['0001', 12])
        source.save('original.et')
        source.close()
        env = dict(os.environ, ROUTER_CONFIG_VARIABLES=json.dumps({'commonParam': [{'name': 'questionId', 'value': 'verified'}]}))
        spec = dict(path='original.et', sha256=self.digest('original.et'), et_transfer=True, sheet='S', range='A1:B2',
                    header_rows='1', keys=['A'], unit='元', period='本期', repeated_keys='reject')
        target = dict(path='target.xlsx', sha256=self.digest('target.xlsx'), sheet='Target', range='A1:B2', header_rows='1', keys=['A'],
                      columns=[dict(column='B', metric='amount', unit='元', period='本期', decimals=2)])
        plan = dict(schema_version='table_workflow_plan_v1', sources={'first': spec, 'second': spec}, target=target,
                    metrics=[dict(id='amount', source='first', operation='sum', measure='B', basis='本期')])

        def apply(name, *options):
            return self.run_tll_xlsx('run_xlsx_task.py', '--ai-notice-cell', 'Target', 'E1', '--apply-plan', name,
                                     *options, stdin=json.dumps(plan), env=env)

        for step in ('inspect', 'plan'):
            payload = {'files': [{'path': 'original.et', 'et_transfer': True}]} if step == 'inspect' else plan
            proc = self.run_tll_xlsx('xlsx_cli.py', 'run', 'workflow', step, stdin=json.dumps(payload))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        offline = self.run_tll_xlsx('run_xlsx_task.py', '--ai-notice-cell', 'Target', 'E1', '--apply-plan', 'offline.xlsx',
                                    stdin=json.dumps(plan), env={k: v for k, v in os.environ.items() if k != 'ROUTER_CONFIG_VARIABLES'})
        self.assertEqual(offline.returncode, 4, offline.stdout + offline.stderr)
        pending = json.loads(offline.stdout)
        self.assertTrue(pending['business_complete'])
        self.assertFalse(pending['delivery_complete'])
        self.assertEqual(Workbook.load('offline.xlsx').cells['Target']['B2']['value'], Decimal(12))
        direct = apply('direct.xlsx')
        self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
        receipt = json.loads(direct.stdout)
        self.assertEqual(receipt['warning_count'], 1)
        for key in ('business_complete', 'delivery_complete', 'accepted_metadata_only', 'archive_verified', 'cleanup_complete'):
            self.assertTrue(receipt[key])
        self.assertEqual(Path('direct.xlsx').read_bytes(), Path('output/verified/direct.xlsx').read_bytes())
        self.assertEqual(Workbook.load('direct.xlsx').cells['Target']['B2']['value'], Decimal(12))
        raw = self.run_et('run', 'original.et', '--profile', 'full', '--output-temp', 'temporary.json')
        self.assertEqual(raw.returncode, 3, raw.stdout + raw.stderr)
        temporary = json.loads(raw.stdout)
        manifest = temporary['cleanup_manifest']
        spec.pop('et_transfer')
        spec.update(path='other.json', accept_partial=True)
        source_data = json.loads(Path('temporary.json').read_text(encoding='utf-8'))
        for index, extra in enumerate([{'truncated': True}, {'has_more': True}, {'omitted_cell_records': 1},
                                       {'cell_count': 12}, {'sheet_coverage': {'read': 0, 'declared': 1}}]):
            Path('other.json').write_text(json.dumps({**source_data, **extra}), encoding='utf-8')
            spec.update(sha256=self.digest('other.json'))
            output = f'bad{index}.xlsx'
            self.assertEqual(apply(output).returncode, 1)
            self.assertFalse(Path(output).exists())
        self.assertNotEqual(apply('wrong.xlsx', '--cleanup-manifest', manifest).returncode, 0)
        self.assertTrue(Path('temporary.json').exists())
        spec.update(path='temporary.json', sha256=temporary['sha256'])
        exported = apply('exported.xlsx', '--cleanup-manifest', manifest)
        self.assertEqual(exported.returncode, 0, exported.stdout + exported.stderr)
        self.assertTrue(json.loads(exported.stdout)['source_cleanup_complete'])
        for name in ('temporary.json', manifest):
            self.assertFalse(Path(name).exists())
        self.assertTrue(Path('original.et').exists())
        self.assertTrue(Path('other.json').exists())

    def test_sorted_groups_to_verified_workbook(self):
        """A calculation receipt owns exactly one temporary source."""
        from openpyxl import Workbook as Native
        book = Native()
        sheet = book.active
        sheet.title = 'S'
        for row in [['编号', '金额'], ['003', 3200], ['001', 3200], ['002', 1800]]:
            sheet.append(row)
        book.save('balances.et')
        book.close()
        query = {'schema_version': 'tabular_compute_v1', 'from': 'fact',
                 'sources': {'fact': dict(file='balances.et', sheet='S', range='A1:B4', header_rows=1, types={'编号': 'text', '金额': 'decimal'})},
                 'group_by': ['编号'], 'aggregates': {'合计': {'op': 'sum', 'column': '金额'}},
                 'formats': {'合计': {'scale': '0.01', 'decimals': 2}},
                 'order_by': [{'field': '合计', 'descending': True}, {'field': '编号'}]}
        result = subprocess.run([sys.executable, '-I', '-B', str(ET_ROOT / 'scripts/et_cli.py'), 'compute', '--output-temp', 'sorted.json'],
                                input=json.dumps(query), text=True, capture_output=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = json.loads(result.stdout)
        env = dict(os.environ, ROUTER_CONFIG_VARIABLES=json.dumps({'commonParam': [{'name': 'questionId', 'value': 'groups'}]}))
        malformed = self.run_tll_xlsx('run_xlsx_task.py', '--ai-notice', '--from-compute', 'sorted.json',
                                      '--expected-sha256', receipt['sha256'][:-3], '--cleanup-manifest', receipt['cleanup_manifest'],
                                      '--output', 'report.xlsx', env=env)
        self.assertNotEqual(malformed.returncode, 0)
        self.assertIn('64-character', malformed.stdout)
        self.assertTrue(Path(receipt['cleanup_manifest']).exists())
        self.assertTrue(Path('sorted.json').exists())
        for scale in ([], ['--metric-scale', '合计', '0.001']):
            rejected = self.run_tll_xlsx('run_xlsx_task.py', '--ai-notice', '--from-compute', 'sorted.json',
                                         '--expected-sha256', receipt['sha256'], '--output', 'report.xlsx', *scale,
                                         '--cleanup-manifest', receipt['cleanup_manifest'], env=env)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn('--metric-scale', rejected.stdout)
            self.assertFalse(Path('report.xlsx').exists())
            self.assertTrue(Path('sorted.json').exists())
        for valid in (False, True):
            exported = self.run_tll_xlsx('run_xlsx_task.py', '--ai-notice', '--from-compute', 'sorted.json',
                                         '--expected-sha256', receipt['sha256'] if valid else '0' * 64,
                                         '--output', 'report.xlsx', '--metric-scale', '合计', '0.01',
                                         '--cleanup-manifest', receipt['cleanup_manifest'], env=env)
            if not valid:
                self.assertNotEqual(exported.returncode, 0)
                self.assertFalse(Path('report.xlsx').exists())
                self.assertTrue(Path('sorted.json').exists())
        self.assertEqual(exported.returncode, 0, exported.stdout + exported.stderr)
        self.assertTrue(json.loads(exported.stdout)['delivery_complete'])
        from openpyxl import load_workbook
        with BytesIO(Path('report.xlsx').read_bytes()) as snapshot, closing(load_workbook(snapshot)) as exported_book:
            self.assertEqual(exported_book['统计结果']['B2'].number_format, '0.00')
        rows = Workbook.load('report.xlsx').cells['统计结果']
        self.assertEqual([rows[ref]['value'] for ref in ('A2', 'A3', 'A4', 'B2', 'B4')], ['001', '003', '002', Decimal(32), Decimal(18)])
        self.assertEqual(Path('report.xlsx').read_bytes(), Path('output/groups/report.xlsx').read_bytes())
        self.assertFalse(Path('sorted.json').exists())
        self.assertFalse(Path(receipt['cleanup_manifest']).exists())

    def _create_target(self):
        Workbook.create({'sheets': [{'name': 'Target', 'cells': {
            'A1': {'value': 'Key'}, 'B1': {'value': 'Amount'},
            'A2': {'value': '0001'},
        }}]}).save('target.xlsx')

    def test_et_blank_mapping_keeps_blank_with_real_provider(self):
        records = b''.join([
            biff8_rec(0x00FD, biff8_cell(0, 0) + struct.pack('<I', 0)),
            biff8_rec(0x00FD, biff8_cell(0, 1) + struct.pack('<I', 1)),
            biff8_rec(0x00FD, biff8_cell(1, 0) + struct.pack('<I', 2)),
            biff8_rec(0x0203, biff8_cell(1, 1) + struct.pack('<d', 12.5)),
            biff8_rec(0x00FD, biff8_cell(2, 0) + struct.pack('<I', 3)),
        ])
        source = biff8_workbook([records], strings=['Key', 'Amount', '0001', '0002'], names=['S'])
        Path('source.et').write_bytes(biff8_cfb({'Workbook': source}))
        Workbook.create({'sheets': [{'name': 'Target', 'cells': {
            'A1': {'value': 'Key'}, 'B1': {'value': 'Amount'},
            'A2': {'value': '0001'}, 'A3': {'value': '0002'},
        }}]}).save('target.xlsx')
        mapping = {'sheet': 'S', 'target': 'Target', 'key': 'Key', 'columns': {'Amount': 'Amount'}}
        args = ['--ai-notice-cell', 'Target', 'D1', '--from-et-edit', 'source.et', '--edit', 'target.xlsx', '--output', 'filled.xlsx']
        env = dict(os.environ, ROUTER_CONFIG_VARIABLES=json.dumps({'commonParam': [{'name': 'questionId', 'value': 'blank'}]}))
        rejected = self.run_tll_xlsx('run_xlsx_task.py', *args, stdin=json.dumps(mapping), env=env)
        self.assertEqual(rejected.returncode, 1, rejected.stdout + rejected.stderr)
        self.assertEqual(json.loads(rejected.stdout)['reason_code'], 'missing_source_value')
        mapping['on_missing_source'] = 'keep_blank'
        accepted = self.run_tll_xlsx('run_xlsx_task.py', *args, stdin=json.dumps(mapping), env=env)
        self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
        receipt = json.loads(accepted.stdout)
        self.assertTrue(receipt['delivery_complete'])
        self.assertEqual(receipt['content_summary']['missing_source_cells'], 1)
        result = Workbook.load('filled.xlsx').cells['Target']
        self.assertEqual(result['B2']['value'], Decimal('12.5'))
        self.assertIsNone(result.get('B3', {}).get('value'))
        self.assertEqual(self.digest('filled.xlsx'), self.digest('output/blank/filled.xlsx'))

    def test_et_full_json_ooxml_biff8_biff5_handoff_and_cleanup(self):
        self._create_target()

        # 1. BIFF5 synthetic .et -> et_cli.py run --profile full --output biff5.json
        biff5_cells = label(b'Key', 0, 0) + label(b'Amount', 0, 1) + label(b'0001', 1, 0) + number(12.5, 1, 1)
        Path('biff5.et').write_bytes(biff5_cfb({'Book': biff5_workbook(biff5_cells, codepages=(1252,))}))

        # Register temp intermediate JSON via xlsx_lifecycle.py before creating it.
        reg = self.run_tll_xlsx(
            'xlsx_lifecycle.py', 'plan', 'cleanup.json',
            '--file', 'biff5.json', '--protect', 'biff5.et', '--protect', 'target.xlsx',
            '--deliverable', 'filled.xlsx', '--deliverable', 'audit.json',
        )
        self.assertEqual(reg.returncode, 0, reg.stdout + reg.stderr)

        exp = self.run_et('run', 'biff5.et', '--profile', 'full', '--output', 'biff5.json')
        self.assertIn(exp.returncode, (0, 3), exp.stdout + exp.stderr)
        manifest = json.loads(exp.stdout)
        self.assertEqual(manifest['schema_version'], 'et_output_manifest_v1')
        self.assertEqual(manifest['source_schema_version'], 'biff5_readonly_v1')

        # Partial BIFF5 source must require accept_partial=True; once accepted, apply succeeds.
        plan = {
            'schema_version': 'table_workflow_plan_v1',
            'sources': {'old': {
                'path': 'biff5.json',
                'sha256': self.digest('biff5.json'),
                'sheet': 'S',
                'range': 'A1:B2',
                'header_rows': '1',
                'keys': ['A'],
                'unit': '元',
                'period': '2026-12',
                'repeated_keys': 'reject',
                'accept_partial': True,
            }},
            'target': {
                'path': 'target.xlsx',
                'sha256': self.digest('target.xlsx'),
                'sheet': 'Target',
                'range': 'A1:B2',
                'header_rows': '1',
                'keys': ['A'],
                'columns': [{'column': 'B', 'metric': 'total', 'unit': '元', 'period': '2026-12', 'decimals': 2}],
            },
            'metrics': [{'id': 'total', 'source': 'old', 'operation': 'sum', 'measure': 'B', 'basis': 'sum ET BIFF5'}],
        }

        env = {**os.environ, 'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [{'name': 'questionId', 'value': 'et-handoff'}]})}
        apply_res = self.run_tll_xlsx(
            'run_xlsx_task.py', '--ai-notice-cell', 'Target', 'D1',
            '--apply-plan', 'filled.xlsx', '--audit', 'audit.json',
            stdin=json.dumps(plan, ensure_ascii=False), env=env,
        )
        self.assertEqual(apply_res.returncode, 3, apply_res.stdout + apply_res.stderr)
        receipt = json.loads(apply_res.stdout)
        self.assertEqual(receipt['status'], 'partial')
        self.assertTrue(receipt['archive_verified'])
        self.assertTrue(receipt['cleanup_complete'])
        self.assertEqual(Workbook.load('filled.xlsx').cells['Target']['B2']['value'], Decimal('12.50'))

        # Seal and clean up the intermediate biff5.json.
        seal = self.run_tll_xlsx('xlsx_lifecycle.py', 'seal', 'cleanup.json', '--outcome', 'success', '--verified', '--archive-status', 'success')
        self.assertEqual(seal.returncode, 0, seal.stdout + seal.stderr)
        clean = self.run_tll_xlsx('xlsx_lifecycle.py', 'clean', 'cleanup.json')
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
        self.assertFalse(Path('biff5.json').exists())
        self.assertTrue(Path('biff5.et').is_file())
        self.assertTrue(Path('filled.xlsx').is_file())

    def _verify_new_delivery(self):
        raw = Path('biff8.json').read_bytes()
        sheet = json.loads(raw)['sheets'][0]
        cells = sheet['cells']
        spec = {'sheets': [{'name': sheet['name'], 'cells': {
            'A2': {'value': cells['A2']['value']}, 'B2': {'value': Decimal(cells['B2']['value'])}}}]}
        name = '新建报表.xlsx'
        requests = [('extract', {'raw': raw}), ('create', {'spec': spec}), ('calculate', {'handle': 1}),
                    ('publish', {'handle': 1, 'output': name, 'ai_notice_cell': ['S', 'D1'],
                                 'protected_inputs': ['biff8.ett', 'biff8.json']})]
        frames = b''.join(dumps({'protocol': PROTOCOL, 'id': index, 'operation': op, 'parameters': params}) + b'\n'
                          for index, (op, params) in enumerate(requests))
        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'created'}]})
        child = self.run_tll_xlsx('xlsx_cli.py', 'serve', stdin=frames.decode(),
                                  env=dict(os.environ, ROUTER_CONFIG_VARIABLES=config))
        self.assertEqual(child.returncode, 0, child.stderr)
        replies = [loads(line) for line in child.stdout.encode().splitlines()]
        self.assertEqual(len(replies), len(requests))
        self.assertTrue(all(reply['ok'] for reply in replies), replies[-1])
        receipt = replies[-1]['result']
        self.assertTrue(receipt['delivery_complete'])
        self.assertTrue(receipt['archive_verified'])
        self.assertFalse(receipt['delivery_required'])
        self.assertEqual(receipt['final_deliverables'], [name])
        archive = Path('output/created')
        self.assertEqual(list(archive.iterdir()), [archive / name])
        self.assertEqual(self.digest(name), receipt['sha256'])
        self.assertEqual(self.digest(archive / name), receipt['sha256'])
        self.assertEqual(Path('biff8.json').read_bytes(), raw)
        # This fixture amount (99.5) is exactly representable as a JSON number.
        spec['sheets'][0]['cells']['B2']['value'] = float(cells['B2']['value'])
        runner = self.run_tll_xlsx('run_xlsx_task.py', '--ai-notice', '--create', 'report.xlsx',
                                   stdin=json.dumps(spec), env=dict(os.environ, ROUTER_CONFIG_VARIABLES=config))
        self.assertEqual(runner.returncode, 0, runner.stdout + runner.stderr)
        self.assertTrue(json.loads(runner.stdout)['archive_verified'])
        self.assertEqual(self.digest('report.xlsx'), self.digest(archive / 'report.xlsx'))
        self.assertEqual(Workbook.load(archive / 'report.xlsx').cells['AI生成声明']['A1']['value'], '本内容由AI生成，仅供参考。')
        from openpyxl import load_workbook
        with (archive / name).open('rb') as stream, closing(load_workbook(stream, read_only=True)) as book:
            self.assertEqual(book.sheetnames, ['S'])
            self.assertEqual(book['S']['A2'].value, '0001')
            self.assertEqual(book['S']['B2'].value, 99.5)
            self.assertEqual(book['S']['D1'].value, '本内容由AI生成，仅供参考。')

    def _verify_xls_transfer(self, data):
        path = Path('旧表.XLS')
        path.write_bytes(data)
        inspect = {'files': [{'path': path.name, 'et_transfer': True}]}
        proc = self.run_tll_xlsx('xlsx_cli.py', 'run', 'workflow', 'inspect', stdin=json.dumps(inspect))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self._deliver('--ai-notice-cell', 'S', 'D1', '--from-et', path.name, 'copied.xlsx')
        self.assertEqual(Workbook.load('copied.xlsx').cells['S']['A2']['value'], '0001')
        plan = dict(schema_version='et_sum_fill_v1', unit='元',
                    target=dict(path='target.xlsx', sheet='Target', range='A1:B2', key='A'),
                    sources=[dict(path=path.name, sheet='S', range='A1:B2', key='A', measure='B', column='B', period='本期')])
        self._deliver('--ai-notice-cell', 'Target', 'D1', '--apply-plan', 'filled.xlsx', spec=plan)
        self.assertEqual(Workbook.load('filled.xlsx').cells['Target']['B2']['value'], Decimal('99.5'))
        self.assertEqual(path.read_bytes(), data)
        for invalid in ('./旧表.XLS', '旧表.xlsb'):
            self._deliver('--ai-notice', '--from-et', invalid, 'rejected.xlsx', success=False)
            self.assertFalse(Path('rejected.xlsx').exists())

    def test_et_biff8_and_content_page_rejection(self):
        self._create_target()
        records = b''.join([
            biff8_rec(0x00FD, biff8_cell(0, 0) + struct.pack('<I', 0)),
            biff8_rec(0x00FD, biff8_cell(0, 1) + struct.pack('<I', 1)),
            biff8_rec(0x00FD, biff8_cell(1, 0) + struct.pack('<I', 2)),
            biff8_rec(0x0203, biff8_cell(1, 1) + struct.pack('<d', 99.5)),
        ])
        Path('biff8.ett').write_bytes(biff8_cfb({'Workbook': biff8_workbook([records], strings=['Key', 'Amount', '0001'], names=['S'])}))

        self._verify_xls_transfer(Path('biff8.ett').read_bytes())

        # Full JSON export succeeds and is accepted by the sole XLSX workflow provider.
        original = self.digest('biff8.ett')
        exp = self.run_et('run', 'biff8.ett', '--profile', 'full', '--output', 'biff8.json')
        self.assertEqual(exp.returncode, 0, exp.stdout + exp.stderr)
        digest = json.loads(exp.stdout)['output']['sha256']
        args = ['--ai-notice-cell', 'S', 'D1', '--from-et', 'biff8.ett', 'direct.xlsx', '--expected-sha256']
        rejected = self.run_tll_xlsx('run_xlsx_task.py', *args, '0' * 64)
        self.assertEqual(rejected.returncode, 1)
        self.assertFalse(Path('direct.xlsx').exists())
        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'direct'}]})
        direct = self.run_tll_xlsx('run_xlsx_task.py', *args, original, env=dict(os.environ, ROUTER_CONFIG_VARIABLES=config))
        self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
        receipt = json.loads(direct.stdout)
        self.assertTrue(receipt['business_content_verified'])
        self.assertTrue(receipt['delivery_complete'])
        self.assertEqual(receipt['et_transfer']['values'], 4)
        self.assertEqual(self.digest('direct.xlsx'), self.digest('output/direct/direct.xlsx'))
        copied = Workbook.load('output/direct/direct.xlsx').cells['S']
        self.assertEqual(copied['A2']['value'], '0001')
        self.assertEqual(copied['B2']['value'], Decimal('99.5'))
        self.assertEqual(self.digest('biff8.json'), digest)
        self._verify_new_delivery()
        self.assertEqual(self.digest('biff8.ett'), original)
        plan = {
            'schema_version': 'table_workflow_plan_v1',
            'sources': {'b8': {
                'path': 'biff8.json', 'sha256': self.digest('biff8.json'),
                'sheet': 'S', 'range': 'A1:B2', 'header_rows': '1', 'keys': ['A'],
                'unit': '元', 'period': '2026-12', 'repeated_keys': 'reject',
            }},
            'target': {
                'path': 'target.xlsx', 'sha256': self.digest('target.xlsx'),
                'sheet': 'Target', 'range': 'A1:B2', 'header_rows': '1', 'keys': ['A'],
                'columns': [{'column': 'B', 'metric': 'total', 'unit': '元', 'period': '2026-12', 'decimals': 2}],
            },
            'metrics': [{'id': 'total', 'source': 'b8', 'operation': 'sum', 'measure': 'B', 'basis': 'sum BIFF8'}],
        }
        plan_res = self.run_tll_xlsx('xlsx_cli.py', 'run', 'workflow', 'plan', stdin=json.dumps(plan))
        self.assertEqual(plan_res.returncode, 0, plan_res.stdout + plan_res.stderr)
        self.assertEqual(json.loads(plan_res.stdout)['write_count'], 1)

        # Paged content JSON (et_content_page_v1) must be rejected by the XLSX workflow.
        page_res = self.run_et('run', 'biff8.ett')
        self.assertEqual(page_res.returncode, 0)
        Path('paged.json').write_text(page_res.stdout, encoding='utf-8')
        plan['sources']['b8'].update(path='paged.json', sha256=self.digest('paged.json'))
        bad = self.run_tll_xlsx('xlsx_cli.py', 'run', 'workflow', 'plan', stdin=json.dumps(plan))
        self.assertEqual(bad.returncode, 1)
        self.assertEqual(json.loads(bad.stdout)['status'], 'failed')

        # BIFF5 missing formula cache is still rejected even with accept_partial=True.
        b5_formula = label(b'Key', 0, 0) + label(b'Amount', 0, 1) + label(b'0001', 1, 0) + formula(b'\x00\x00\x00\x00\x00\x00\xff\xff', 1, 1)
        Path('b5f.et').write_bytes(biff5_cfb({'Book': biff5_workbook(b5_formula, codepages=(1252,))}))
        self.assertIn(self.run_et('run', 'b5f.et', '--profile', 'full', '--output', 'b5f.json').returncode, (0, 3))
        plan['sources']['b8'].update(path='b5f.json', sha256=self.digest('b5f.json'), accept_partial=True, formulas='cached')
        bad_cache = self.run_tll_xlsx('xlsx_cli.py', 'run', 'workflow', 'plan', stdin=json.dumps(plan))
        self.assertEqual(bad_cache.returncode, 1)


if __name__ == '__main__':
    unittest.main()
