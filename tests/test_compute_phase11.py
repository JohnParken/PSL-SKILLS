"""Cross-provider checks for typed ledger keys, shared snapshots and dynamic controls."""
from datetime import date
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

import test_compute_phase4 as base
from test_compute_phase10 import workbook


def ledger_book(path, totals, parts):
    """Use independent order and a shared physical string table."""
    header = ('合同编号', '机构', '金额')
    workbook(path, {name: ([header, *rows], {}, []) for name, rows in [('总账', totals), ('分账', parts)]})
    with ZipFile(path) as archive:
        data = {key: archive.read(key).decode() for key in archive.namelist()}
    for item in ('xl/worksheets/sheet1.xml', 'xl/worksheets/sheet2.xml'):
        data[item] = data[item].replace('t="inlineStr"><is><t>金额</t></is>', 't="s"><v>0</v>')
    data['xl/sharedStrings.xml'] = f'<sst xmlns="{base.MAIN}"><si><t>金额</t></si></sst>'
    rels = 'xl/_rels/workbook.xml.rels'
    link = f'<Relationship Id="sst" Type="{base.REL}/sharedStrings" Target="sharedStrings.xml"/>'
    data[rels] = data[rels].replace('</Relationships>', link+'</Relationships>')
    with ZipFile(path, 'w', compression=ZIP_DEFLATED) as archive:
        for name, text in data.items():
            archive.writestr(name, text)


def formula_book(path, broken=False):
    """Two independent selectors and a date boundary, with a potentially broken source."""
    serial = (date(2025, 1, 1)-date(1899, 12, 30)).days
    rows = [('编号', '地区', '日期', '金额'), ('001', '华东', serial-1, 10), ('002', '华西', serial, 20), ('003', '华东', serial+1, 30),
            ('合计', None, None, 40), ('汇总', None, None, 50), ('总计', None, None, 30), ('合计', None, None, 60)]
    formulas = {'D5': 'SUMIF(B2:B4,$B$2,D2:D4)', 'D6': 'SUMIF(C2:C4,">="&DATE(2025,1,1),D2:D4)',
                'D7': """_xlfn.SUMIFS(D2:D4,B2:B4,'条件表'!$A$2,C2:C4,">="&'条件表'!B2)""", 'D8': 'SUMIF(B2:B4,"华?",D2:D4)'}
    settings = None if broken else ([('地区', '起始日期'), ('华东', serial)], {}, [])
    workbook(path, {'明细': (rows, formulas, []), '条件表': settings})


def keyed(count, other):
    """Build the public multi-sheet request with a compound identity."""
    refs = [dict(sheet=sheet, range=f'A1:C{size+1}', column='金额') for sheet, size in [('总账', count), ('分账', other)]]
    sheets = [dict(sheet=ref['sheet'], regions=[dict(range=ref['range'], marker='合同编号', column='金额')]) for ref in refs]
    return dict(sheets=sheets, ledgers=[dict(total=refs[0], parts=[refs[1]], keys=['合同编号', '机构'])])


class CrossChecks(unittest.TestCase):
    """Assert JSON, process status, source integrity and private index cleanup."""
    def execute(self, path, provider, plan, code=3):
        """Use the same output budget and exit checks as ordinary streaming."""
        plan = dict(plan, file=path.name)
        plan.setdefault('sha256', hashlib.sha256(path.read_bytes()).hexdigest())
        (path.parent/'plan.json').write_text(json.dumps(plan), encoding='utf-8')
        cli = base.ROOT/'skills'/provider[0]/'scripts'/provider[1]
        result = subprocess.run([sys.executable, '-I', '-B', str(cli), 'compute', '--batch', 'plan.json'],
                                cwd=path.parent, capture_output=True, timeout=60, check=False)
        self.assertEqual(result.returncode, code, result.stdout[:500]+result.stderr)
        self.assertLessEqual(len(result.stdout), 32768)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), plan['sha256'])
        self.assertFalse(list(path.parent.glob('compute_work_*')))
        return json.loads(result.stdout)

    def test_offsets(self):
        """Equal totals must not hide offsetting errors, leading zeroes or order changes."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/('台账.'+provider[2])
                total = [('001', '甲', 100), ('1', '甲', 200), ('001', '乙', 20)]
                ledger_book(path, total, [('001', '乙', 20), ('1', '甲', 150), ('001', '甲', 150)])
                result = self.execute(path, provider, keyed(3, 3), 3)
                report = result['ledgers'][0]
                self.assertEqual(report['difference'], '0')
                self.assertEqual(report['status'], 'mismatch')
                self.assertEqual(report['by_key']['amount_mismatch'], 2)
                self.assertEqual(report['by_key']['matched'], 1)
                stats = result['preflight']
                self.assertEqual([stats[n] for n in ('snapshots', 'package_checks', 'directory_reads', 'string_scans', 'string_hits')], [1]*5)
                ledger_book(path, total, total[::-1])
                self.assertEqual(self.execute(path, provider, keyed(3, 3), 0)['ledgers'][0]['by_key']['matched'], 3)

    def test_invalid_keys(self):
        """Duplicate, blank and missing identities cannot become exact matches."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/('业务.'+provider[2])
                total = [('001', '甲', 10), ('002', '乙', 5), ('003', '甲', 0)]
                ledger_book(path, total, [('001', '甲', 6), ('001', '甲', 4), (None, '乙', 5), ('004', '乙', 0)])
                result = self.execute(path, provider, keyed(3, 4), 3)['ledgers'][0]['by_key']
                self.assertEqual(result['status'], 'unverified')
                self.assertEqual([result[n] for n in ('duplicate_keys', 'invalid_keys', 'missing_in_parts', 'missing_in_total')], [1, 1, 2, 1])
                plan = keyed(3, 4)
                plan['ledgers'][0]['keys'] = ['不存在']
                data = self.execute(path, provider, plan, 3)
                self.assertEqual(data['sheets'][0]['regions'][0]['sum'], '15')
                self.assertEqual(data['ledgers'][0]['by_key']['status'], 'unverified')

    def test_dynamic(self):
        """Cross-sheet literals, local references, date functions and wildcard matching."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/('条件.'+provider[2])
                region = dict(range='A1:D8', marker='编号', column='金额')
                plan = dict(sheet='明细', regions=[region])
                formula_book(path)
                data = self.execute(path, provider, plan, 3)['regions'][0]
                self.assertEqual(data['formula_checks']['matched'], 4, data)
                self.assertEqual(data['summary_checks']['balanced'], 4)
                region['expected_formulas'] = {'D7': 'SUMIFS(D2:D4,B2:B4,"华西",C2:C4,">="&DATE(2025,1,1))'}
                result = self.execute(path, provider, plan, 3)['regions'][0]
                example = result['formula_checks']['examples'][0]
                self.assertEqual((example['actual_formula_amount'], example['intended_amount']), ('30', '20'))
                formula_book(path, broken=True)
                result = self.execute(path, provider, plan, 3)['regions'][0]
                self.assertEqual(result['sum'], '60')
                self.assertEqual(result['formula_checks']['unverified'], 1)
                self.assertEqual(result['summary_checks']['unverified'], 1)
