"""BIFF discovery must be separate from a successful business read."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_wps_biff8 import cell, rec, synthetic_cfb, workbook


class ProbeTests(unittest.TestCase):
    """Exercise real CFB and BIFF framing, including a non-first worksheet."""

    def test_sheet_and_sparse_tail(self):
        """Index sparse cells after the sample and skip style-only blanks."""
        body = rec(0xFD, cell(2, 0)+struct.pack('<I', 0)) + rec(0xFD, cell(2, 1)+struct.pack('<I', 1))
        body += rec(0x203, cell(3, 1)+struct.pack('<d', 7))
        body += rec(0xFD, cell(65001, 0)+struct.pack('<I', 2))
        body += rec(0x203, cell(65000, 1)+struct.pack('<d', 8)) + rec(0x201, cell(65535, 1))
        with tempfile.TemporaryDirectory() as directory:
            data = synthetic_cfb({'Workbook': workbook([b'', body], strings=['机构', '金额', '合计'], names=['说明', '台账'])})
            path = Path(directory)/'业务.et'
            path.write_bytes(data)
            command = [sys.executable, '-I', '-S', '-B', str(HERE.parent/'et_cli.py'), 'compute', '--probe', path.name, '--sheet']
            result = subprocess.run([*command, '台账'], cwd=directory, capture_output=True, check=False)
            self.assertIn(result.returncode, (0, 3), result.stdout+result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report['sheet_names'], ['说明', '台账'])
            self.assertEqual(report['candidates'][0]['range'], 'A3:B65001')
            self.assertEqual(report['candidates'][0]['possible_footer_row'], 65002)
            self.assertFalse(report['safe_for_automatic_handoff'])
            failed = subprocess.run([*command, '不存在'], cwd=directory, capture_output=True, check=False)
            self.assertEqual(failed.returncode, 1)
            self.assertEqual(json.loads(failed.stdout)['status'], 'error')
            sample = [*command[:6], '--preview', path.name, '--sheet', '台账', '--range']
            preview = subprocess.run([*sample, 'B65001'], cwd=directory, capture_output=True, check=False)
            self.assertIn(preview.returncode, (0, 3), preview.stdout+preview.stderr)
            payload = json.loads(preview.stdout)
            self.assertEqual(payload['cells'][0]['coordinate'], 'B65001')
            self.assertEqual(payload['cells'][0]['value'], '8')
            self.assertEqual(payload['input_mode'], 'bounded_biff_index')
            self.assertFalse(payload['safe_for_automatic_handoff'])
            rejected = subprocess.run([*sample, 'IW1'], cwd=directory, capture_output=True, check=False)
            self.assertEqual(rejected.returncode, 1)
            self.assertEqual(path.read_bytes(), data)

    def test_limit_partial_only_on_ordinary_first_read(self):
        """Trigger the actual record guard with a smaller fixture budget in an isolated process."""
        body = rec(0xFD, cell(0, 0)+struct.pack('<I', 0)) + rec(0xFD, cell(0, 1)+struct.pack('<I', 1))
        body += b''.join(rec(0x203, cell(row, 1)+struct.pack('<d', row)) for row in range(1, 41))
        data = synthetic_cfb({'Workbook': workbook([body], strings=['机构', '金额'], names=['台账'])})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'费用.et'
            path.write_bytes(data)
            script = ('import sys; sys.path.insert(0, sys.argv.pop(1)); import read_et, wps_biff8; '
                      'wps_biff8.MAX_RECORDS = 30; sys.exit(read_et.main())')
            command = [sys.executable, '-I', '-S', '-B', '-c', script, str(HERE.parent), path.name]
            for flags in ([], ['--summary'], ['--search', '机构'], ['--visible-only'], ['--max-output-bytes', '512']):
                run = subprocess.run(command+flags, cwd=directory, capture_output=True, check=False)
                self.assertTrue(run.stdout, run.stderr)
                result = json.loads(run.stdout)
                if not flags or flags == ['--summary']:
                    self.assertEqual(run.returncode, 3, run.stdout[:500])
                    self.assertTrue(result['partial'])
                    self.assertFalse(result['safe_for_automatic_handoff'])
                    self.assertEqual(result['original_failure']['status'], 'resource_limit')
                    self.assertEqual(result['probe']['observed_last_row'], 41)
                    self.assertTrue(result['samples']['head']['cells'])
                    self.assertIn('B41', [entry['coordinate'] for entry in result['samples']['tail']['cells']])
                else:
                    self.assertNotIn('samples', result)
                    self.assertEqual(run.returncode, 1, run.stdout[:500])
                    if '512' in flags:
                        self.assertLessEqual(len(run.stdout), 512)
            self.assertEqual(path.read_bytes(), data)

    def test_binary_conditional_controls(self):
        """Transcribe and verify BIFF8 variable functions against typed cells."""
        from test_wps_biff8 import formula
        strings = ['网点编号', '贷款金额', '存款金额', '甲', '乙', '合计']
        body = b''.join(rec(0xfd, cell(0, col)+struct.pack('<I', col)) for col in range(3))
        for row, amounts in [(1, [10, 20]), (2, [0, 15])]:
            body += rec(0xfd, cell(row, 0)+struct.pack('<I', row+2))
            for col, amount in enumerate(amounts, 1):
                body += rec(0x203, cell(row, col)+struct.pack('<d', amount))
        body += rec(0xfd, cell(3, 0)+struct.pack('<I', 5))
        loans = b'\x25'+struct.pack('<4H', 1, 2, 1, 1)
        deposits = b'\x25'+struct.pack('<4H', 1, 2, 2, 2)
        subtotal = b'\x1e\x09\x00'+loans+b'\x22\x02'+struct.pack('<H', 344)
        conditional = loans+b'\x1e\x0a\x00'+deposits+b'\x22\x03'+struct.pack('<H', 345)
        body += formula(3, 1, struct.pack('<d', 10), tokens=subtotal)
        body += formula(3, 2, struct.pack('<d', 20), tokens=conditional)
        with tempfile.TemporaryDirectory() as folder:
            data = synthetic_cfb({'Workbook': workbook([body], strings=strings, names=['业务'])})
            path = Path(folder)/'业务.et'
            path.write_bytes(data)
            cmd = [sys.executable, '-I', '-S', '-B', str(HERE.parent/'et_cli.py'), 'compute']
            info = subprocess.run([*cmd, '--regions', path.name], cwd=folder, capture_output=True, check=True)
            plan = {'file': path.name, 'sheet': '业务', 'sha256': json.loads(info.stdout)['sha256'],
                    'regions': [{'range': 'A1:C4', 'marker': strings[0], 'columns': strings[1:3]}]}
            (Path(folder)/'plan.json').write_text(json.dumps(plan), encoding='utf-8')
            response = subprocess.run([*cmd, '--batch', 'plan.json'], cwd=folder, capture_output=True, check=False)
            self.assertEqual(response.returncode, 3, response.stdout)
            loan, deposit = json.loads(response.stdout)['regions'][0]['metrics']
            self.assertEqual((loan['sum'], deposit['sum']), ('10', '35'))
            for entry in (loan, deposit):
                self.assertEqual(entry['formula_checks']['matched'], 1, entry)
                self.assertEqual(entry['summary_checks']['balanced'], 1, entry)
            self.assertEqual(path.read_bytes(), data)

    def test_binary_batch_formula_ranges(self):
        """Flag a missing zero operand in BIFF8 tokens even though the cache agrees."""
        from test_wps_biff8 import formula
        strings = ['网点编号', '贷款金额', '存款金额', '甲', '乙', '合计']
        body = b''.join(rec(0xfd, cell(0, col)+struct.pack('<I', col)) for col in range(3))
        for row, amounts in [(1, [10, 20]), (2, [0, 15])]:
            body += rec(0xfd, cell(row, 0)+struct.pack('<I', row+2))
            for col, amount in enumerate(amounts, 1):
                body += rec(0x203, cell(row, col)+struct.pack('<d', amount))
        body += rec(0xfd, cell(3, 0)+struct.pack('<I', 5))
        for col, end, value in [(1, 1, 10), (2, 2, 35)]:
            tokens = b'\x25'+struct.pack('<4H', 1, end, col, col)+b'\x19\x10\x00\x00'
            body += formula(3, col, struct.pack('<d', value), tokens=tokens)
        with tempfile.TemporaryDirectory() as folder:
            data = synthetic_cfb({'Workbook': workbook([body], strings=strings, names=['业务'])})
            path = Path(folder)/'业务.et'
            path.write_bytes(data)
            cmd = [sys.executable, '-I', '-S', '-B', str(HERE.parent/'et_cli.py'), 'compute']
            info = subprocess.run([*cmd, '--regions', path.name], cwd=folder, capture_output=True, check=True)
            plan = {'file': path.name, 'sheet': '业务', 'sha256': json.loads(info.stdout)['sha256'],
                    'regions': [{'range': 'A1:C4', 'marker': strings[0], 'columns': strings[1:3]}]}
            (Path(folder)/'plan.json').write_text(json.dumps(plan), encoding='utf-8')
            response = subprocess.run([*cmd, '--batch', 'plan.json'], cwd=folder, capture_output=True, check=False)
            self.assertEqual(response.returncode, 3, response.stdout)
            loan, deposit = json.loads(response.stdout)['regions'][0]['metrics']
            self.assertEqual((loan['sum'], deposit['sum']), ('10', '35'))
            self.assertEqual(loan['summary_checks']['balanced'], 1)
            self.assertEqual(loan['formula_checks']['examples'][0]['diagnostics']['first_missing_row'], 3)
            self.assertEqual(deposit['formula_checks']['matched'], 1)
            self.assertEqual(path.read_bytes(), data)

    def test_binary_extension_and_shared_frame(self):
        """Bind a future function to the hidden name ordinal, then verify two sheets."""
        from test_wps_biff8 import formula
        strings = ['合同编号', '金额', '001', '002', '合计']
        body = b''.join(rec(0xfd, cell(row, col)+struct.pack('<I', index))
                        for row, col, index in [(0, 0, 0), (0, 1, 1), (1, 0, 2), (2, 0, 3), (3, 0, 4)])
        for row, amount in [(1, 10), (2, 20)]:
            body += rec(0x203, cell(row, 1)+struct.pack('<d', amount))
        name = b'_xlfn.SUMIFS'
        defined = struct.pack('<HBBH', 1, 0, len(name), 2)+bytes(9)+name+b'\x1c\x1d'
        amounts = b'\x25'+struct.pack('<4H', 1, 2, 1, 1)
        tokens = b'\x23'+struct.pack('<I', 1)+amounts+amounts+b'\x24'+struct.pack('<HH', 1, 1)+b'\x22\x04\xff\x00'
        body += formula(3, 1, struct.pack('<d', 10), tokens=tokens)
        names = ['总账', '分账']
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'业务.et'
            cmd = [sys.executable, '-I', '-S', '-B', str(HERE.parent/'et_cli.py'), 'compute']
            for placeholder, matched in [(defined, 1), (defined.replace(b'SUMIFS', b'MYFUNC'), 0)]:
                source = workbook([body, body], strings=strings, names=names, extra_global=rec(0x18, placeholder))
                path.write_bytes(synthetic_cfb({'Workbook': source}))
                refs = [dict(sheet=sheet, range='A1:B4', column='金额') for sheet in names]
                sheets = [dict(sheet=sheet, regions=[dict(range='A1:B4', column='金额', marker='合同编号')]) for sheet in names]
                plan = dict(file=path.name, sheets=sheets, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                            ledgers=[dict(total=refs[0], parts=[refs[1]], keys=['合同编号'])])
                (Path(folder)/'plan.json').write_text(json.dumps(plan), encoding='utf-8')
                response = subprocess.run([*cmd, '--batch', 'plan.json'], cwd=folder, capture_output=True, check=False)
                self.assertEqual(response.returncode, 3, response.stdout+response.stderr)
                result = json.loads(response.stdout)
                self.assertEqual(result['preflight']['biff_frames'], 1)
                self.assertEqual(result['preflight']['string_scans'], 1)
                self.assertEqual(result['preflight']['string_hits'], 5)
                self.assertEqual(result['ledgers'][0]['by_key']['matched'], 2)
                for sheet in result['sheets']:
                    check = sheet['regions'][0]['formula_checks']
                    self.assertEqual((check['matched'], check['unverified']), (matched, 1-matched), sheet)
