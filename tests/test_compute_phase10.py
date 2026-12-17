"""Exercise independent ledger controls through both public providers."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

import test_compute_phase4 as base


def workbook(path, tables):
    """Write independent worksheet parts, including intentionally broken XML."""
    sheets = []
    links = []
    types = []
    with ZipFile(path, 'w', compression=ZIP_DEFLATED) as book:
        for number, (name, table) in enumerate(tables.items(), 1):
            part = f'worksheets/sheet{number}.xml'
            sheets.append(f'<sheet name="{escape(name)}" sheetId="{number}" r:id="rId{number}"/>')
            links.append(f'<Relationship Id="rId{number}" Type="{base.REL}/worksheet" Target="{part}"/>')
            types.append(f'<Override PartName="/xl/{part}" ContentType="{base.SHEET_TYPE}"/>')
            if table is None:
                book.writestr('xl/'+part, f'<worksheet xmlns="{base.MAIN}"><sheetData><row r="1">')
                continue
            rows, formulas, hidden = table
            with book.open('xl/'+part, 'w') as stream:
                stream.write(f'<worksheet xmlns="{base.MAIN}"><sheetData>'.encode())
                for row, values in enumerate(rows, 1):
                    flag = ' hidden="1"' if row in hidden else ''
                    cells = []
                    for col, value in enumerate(values, 1):
                        ref = base.column_name(col)+str(row)
                        xml = base.cell_xml(ref, value)
                        if ref in formulas:
                            xml = xml.replace('<v>', '<f>'+escape(formulas[ref])+'</f><v>')
                        cells.append(xml)
                    stream.write(f'<row r="{row}"{flag}>{"".join(cells)}</row>'.encode())
                stream.write(b'</sheetData></worksheet>')
        book.writestr('xl/workbook.xml', f'<workbook xmlns="{base.MAIN}" xmlns:r="{base.REL}"><sheets>{"".join(sheets)}</sheets></workbook>')
        book.writestr('xl/_rels/workbook.xml.rels', f'<Relationships xmlns="{base.PACKAGE_REL}">{"".join(links)}</Relationships>')
        book.writestr('_rels/.rels', f'<Relationships xmlns="{base.PACKAGE_REL}"><Relationship Id="rId1" Type="{base.REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        book.writestr('[Content_Types].xml', f'<Types xmlns="{base.CONTENT_TYPE}"><Override PartName="/xl/workbook.xml" ContentType="{base.BOOK_TYPE}"/>{"".join(types)}</Types>')


def ledgers(path):
    """A failed middle sheet must not hide a later difference."""
    header = ('机构', '金额')
    rows = [header, ('001', 10), ('网点小计', 10), ('002', 20), ('网点小计', 20), ('支行合计', 30), ('总计', 30)]
    workbook(path, {'总账': ([header, ('甲', 30), ('乙', 70), ('合计', 100)], {}, []),
                    '故障表': None, '甲分行': (rows, {}, []), '乙分行': ([header, ('003', 30), ('004', 41), ('合计', 71)], {}, [])})


def conditions(path):
    """Cached formulas deliberately distinguish visibility and business intent."""
    rows = [('编号', '地区', '数量', '金额'), ('甲', '华东', 2, 10), ('乙', '华西', 1, 20), ('丙', '华东', 3, 30),
            ('合计', None, None, 40), ('汇总', None, None, 30), ('总计', None, None, 40), ('合计', None, None, 60)]
    workbook(path, {'业务': (rows, {'D5': 'SUMIF(B2:B4,"华东",D2:D4)', 'D6': 'SUMIFS(D2:D4,B2:B4,"华东",C2:C4,">=3")',
                                     'D7': 'SUBTOTAL(109,D2:D4)', 'D8': 'SUBTOTAL(9,D2:D4)'}, [3])})


class WorkbookTests(unittest.TestCase):
    """Check signed differences, sheet isolation and independent formula intent."""

    def execute(self, path, provider, plan, code=3):
        """Use the same output budget and exit checks as ordinary streaming."""
        plan.update(file=path.name)
        plan.setdefault('sha256', hashlib.sha256(path.read_bytes()).hexdigest())
        (path.parent/'plan.json').write_text(json.dumps(plan), encoding='utf-8')
        cli = base.ROOT/'skills'/provider[0]/'scripts'/provider[1]
        result = subprocess.run([sys.executable, '-I', '-B', str(cli), 'compute', '--batch', 'plan.json'],
                                cwd=path.parent, capture_output=True, timeout=60, check=False)
        self.assertEqual(result.returncode, code, result.stdout[:500]+result.stderr)
        self.assertLessEqual(len(result.stdout), 32768)
        self.assertFalse(list(path.parent.glob('compute_work_*')))
        return json.loads(result.stdout)

    def test_isolation(self):
        """Preserve unaffected totals and identify the missing ledger."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/('银行.'+provider[2])
                ledgers(path)
                refs = [dict(sheet=name, range='A1:B7' if name == '甲分行' else 'A1:B4', column='金额') for name in ('总账', '故障表', '甲分行', '乙分行')]
                sheets = [dict(sheet=ref['sheet'], regions=[dict(range=ref['range'], marker='机构', column='金额')]) for ref in refs]
                sheets[2]['regions'][0]['levels'] = [['网点小计'], ['支行合计']]
                plan = dict(sheets=sheets, ledgers=[dict(total=refs[0], parts=refs[2:]), dict(total=refs[0], parts=refs[1:])])
                data = self.execute(path, provider, plan)
                self.assertEqual([sheet['status'] for sheet in data['sheets']], ['ok', 'error', 'ok', 'ok'], data)
                counts = data['sheets'][2]['regions'][0]['summary_checks']['by_level']
                self.assertEqual([counts[level]['balanced'] for level in ('1', '2', 'cumulative')], [2, 1, 1])
                self.assertEqual(data['ledgers'][0]['difference'], '-1')
                self.assertEqual(data['ledgers'][1]['status'], 'unverified')
                self.assertEqual(data['ledgers'][1]['unavailable'], [refs[1]])
                plan['sha256'] = '0'*64
                self.assertEqual(self.execute(path, provider, plan, 1)['status'], 'error')

    def test_formula_intent(self):
        """A valid cached result may use a different condition than requested."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/('条件.'+provider[2])
                conditions(path)
                region = dict(range='A1:D8', marker='编号', column='金额')
                plan = dict(sheet='业务', regions=[region])
                result = self.execute(path, provider, plan)['regions'][0]
                self.assertEqual(result['formula_checks']['matched'], 4)
                self.assertEqual(result['summary_checks']['balanced'], 4)
                self.assertEqual(result['sum'], '60')
                region['expected_formulas'] = {'D6': 'SUMIFS(D2:D4,B2:B4,"华西",C2:C4,">=3")'}
                result = self.execute(path, provider, plan)['regions'][0]
                self.assertEqual(result['formula_checks']['mismatch'], 1)
                self.assertEqual(result['formula_checks']['examples'][0]['reason'], 'unexpected_formula_or_condition')
                example = result['formula_checks']['examples'][0]
                self.assertEqual((example['intended_amount'], example['actual_formula_amount']), ('0', '30'))
                self.assertEqual(result['summary_checks']['balanced'], 4)

    def test_nested_controls(self):
        """Verify nested subtotal exclusion, incorrect caches, unsupported codes and ranges."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/('分层.'+provider[2])
                rows = [('机构', '金额'), ('甲', 1), ('小计', 1), ('乙', 2), ('小计', 2), ('合计', 4), ('总计', 3), ('汇总', 3)]
                formulas = {'B3': 'SUBTOTAL(9,B2:B2)', 'B5': 'SUBTOTAL(9,B4:B4)', 'B6': 'SUBTOTAL(9,B2:B5)',
                            'B7': 'SUBTOTAL(1,B2:B5)', 'B8': 'SUMIF(B2:B3,">0",B2:B4)'}
                workbook(path, {'业务': (rows, formulas, [])})
                region = dict(range='A1:B8', marker='机构', column='金额')
                result = self.execute(path, provider, dict(sheet='业务', regions=[region]))['regions'][0]
                self.assertEqual(result['sum'], '3')
                self.assertEqual(result['summary_checks']['mismatch'], 1)
                self.assertEqual(result['summary_checks']['examples'][0]['difference'], '1')
                checks = result['formula_checks']
                self.assertEqual([checks[key] for key in ('matched', 'mismatch', 'unverified')], [3, 1, 1])
                self.assertIn('misaligned_criteria', checks['examples'][1]['reason'])

    def test_no_silent_zero(self):
        """Check complete, duplicated and incomplete components against an apparent balance."""
        for provider in base.PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/('缺口.'+provider[2])
                header = ('机构', '金额')
                refs = [dict(sheet=name, range='A1:B3', column='金额') for name in ('总账', '明细')]
                sheets = [dict(sheet=ref['sheet'], regions=[dict(range=ref['range'], marker='机构', column='金额')]) for ref in refs]
                plan = dict(sheets=sheets, ledgers=[dict(total=refs[0], parts=[refs[1]])])
                for value, code in [(0, 0), (None, 3)]:
                    workbook(path, {'总账': ([header, ('甲', 10), ('乙', 0)], {}, []),
                                    '明细': ([header, ('甲', 10), ('乙', value)], {}, [])})
                    data = self.execute(path, provider, dict(plan), code)
                    self.assertEqual(data['ledgers'][0]['status'], 'balanced' if value == 0 else 'unverified')
                plan['ledgers'][0]['parts'].append(refs[1])
                self.assertEqual(self.execute(path, provider, plan, 1)['status'], 'error')
