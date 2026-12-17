"""Read the same independent CFB bytes through all ET formula paths."""
from decimal import Decimal
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

import test_wps_biff8 as biff
from test_wps_cfb import synthetic_cfb


def fixture():
    """Use actual BIFF Formula and SST records, including one missing STRING result."""
    labels = ['数量', '单价', '原价', '税额', '入账', '错账']
    header = b''.join(biff.rec(0xfd, biff.cell(0, col)+struct.pack('<I', col)) for col in range(len(labels)))
    operands = b''.join(biff.rec(0x203, biff.cell(1, col)+struct.pack('<d', value)) for col, value in enumerate((100, 20)))
    refs = [b'\x44'+struct.pack('<HH', 1, 0xc000+col) for col in range(4)]
    product = biff.formula(1, 2, struct.pack('<d', 2000), tokens=refs[0]+refs[1]+b'\x05')
    tax = biff.formula(1, 3, struct.pack('<d', 260), tokens=refs[2]+b'\x1f'+struct.pack('<d', 0.13)+b'\x05')
    total = biff.formula(1, 4, biff.special(0), tokens=refs[2]+refs[3]+b'\x03\x1e\x02\x00\x21\x1b\x00')
    conflict = biff.formula(1, 5, struct.pack('<d', 99), tokens=refs[0]+refs[1]+b'\x03')
    data = biff.workbook([header+operands+product+tax+total+conflict], names=['流水'], strings=labels)
    return synthetic_cfb({'Workbook': data}, major=4)


class NativePolicy(unittest.TestCase):
    """A conflict is not a safe recovery, even when its operands are readable."""

    def test_sst_gap_is_local(self):
        def label(row, col, index):
            return biff.rec(0xfd, biff.cell(row, col)+struct.pack('<I', index))

        sheet = label(0, 0, 0)+label(0, 1, 1)+biff.rec(0x203, biff.cell(1, 0)+struct.pack('<d', 600))+label(1, 1, 88)
        data = biff.workbook([sheet], names=['流水'], strings=['收入', '备注'])
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/'账.et'
            original = synthetic_cfb({'Workbook': data}, major=4)
            source.write_bytes(original)
            cmd = [sys.executable, '-I', '-B', str(Path(__file__).resolve().parents[1]/'et_cli.py'), 'compute']
            spec = dict(file=source.name, sheet='流水', range='A1:B2', header_rows=1)
            for mode in (False, True):
                query = {'schema_version': 'tabular_compute_v1', 'sources': {'f': spec}, 'from': 'f', 'streaming': mode,
                         'formulas': 'verified', 'aggregates': {'实收': dict(op='sum', column='收入'), '已注': dict(op='count', column='备注')}}
                proc = subprocess.run(cmd, cwd=folder, input=json.dumps(query).encode(), capture_output=True, timeout=30, check=False)
                self.assertEqual(proc.returncode, 3, proc.stdout[:800]+proc.stderr)
                result = json.loads(proc.stdout)
                self.assertEqual(result['metric_integrity']['实收']['status'], 'complete')
                self.assertEqual(result['reconciliation']['control_totals']['实收'], '600')
                self.assertEqual(result['metric_integrity']['已注']['affected_cell_examples'], ['B2'])
                self.assertFalse(result['safe_for_automatic_handoff'])
                self.assertEqual(source.read_bytes(), original)

    def test_native(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/'报账.et'
            original = fixture()
            source.write_bytes(original)
            cmd = [sys.executable, '-I', '-B', str(Path(__file__).resolve().parents[1]/'et_cli.py')]

            def call(args, expected, query=None):
                proc = subprocess.run(cmd+args, cwd=folder, input=json.dumps(query).encode() if query else None,
                                      capture_output=True, timeout=30, check=False)
                self.assertEqual(proc.returncode, expected, proc.stdout[:800]+proc.stderr)
                self.assertEqual(original, source.read_bytes())
                return json.loads(proc.stdout)

            page = call(['run', source.name], 3)
            self.assertEqual(page['original_schema_version'], 'biff8_readonly_v1')
            preview = call(['compute', '--preview', source.name, '--sheet', '流水', '--range', 'E2:F2'], 3)
            self.assertTrue(preview['cells'][0]['reason'])
            self.assertEqual(Decimal(preview['cells'][1]['value']), Decimal(99))
            items = call(['compute', '--trust', source.name, '--sheet', '流水', '--range', 'A1:F2'], 3)['items']
            self.assertEqual([item['level'] for item in items], ['L1', 'L1', 'L3', 'L4'])
            for mode in (False, True):
                spec = dict(file=source.name, sheet='流水', range='A1:F2', header_rows=1, formulas='recover_safe')
                query = {'schema_version': 'tabular_compute_v1', 'sources': {'f': spec}, 'from': 'f', 'streaming': mode,
                         'aggregates': {'实收': dict(op='sum', column='入账')}}
                report = call(['compute'], 0, query)
                self.assertEqual(Decimal(report['reconciliation']['control_totals']['实收']), Decimal('2260.00'))
                self.assertFalse(report['safe_for_automatic_handoff'])
                query['aggregates']['争议'] = dict(op='sum', column='错账')
                result = call(['compute'], 3, query)
                self.assertEqual(result['metric_integrity']['争议']['affected_cell_examples'], ['F2'])
                self.assertEqual(result['metric_integrity']['实收']['status'], 'complete')
