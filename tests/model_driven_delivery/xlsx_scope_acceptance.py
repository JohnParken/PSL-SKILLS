"""Opt-in real model acceptance of the packaged XLSX read-only business workflow."""
from decimal import Decimal
from io import BytesIO
import json
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZipFile

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import DeliveryBridge, TOOL_SPECS, classify
from luna_rpc import LunaTurn
from run import save, stage_skills


class ReadBridge(DeliveryBridge):
    """Allow only the native reader and stdin compute for the generated fixture."""

    def classify(self, entry, args, stdin, names):
        if entry == 'run_xlsx_task.py' and args == ['compute'] and stdin:
            sources = json.loads(stdin)['sources']
            if all(item['file'] in names for item in sources.values()):
                if not any(event.get('arguments') == ['run', 'check'] and event['exit_code'] == 0 for event in self.events):
                    raise ValueError('Complete the read-only self-check first')
                return 'compute', None
        if entry == 'xlsx_cli.py' and args[:2] in (['run', 'check'], ['run', 'read']):
            return classify(entry, args, stdin, names)
        raise ValueError('Use read-only check, read or stdin compute')


CASES = [
    ('bank', '银行贷款明细 A1:C3，按金额列求和。附表和备注可能有问题，说明是否影响本次金额。', '30', 2, 0),
    ('blank', '银行贷款明细 A1:C3，筛选备注为空，汇总金额。说明能确定的金额、待核行数与原因。', '20', 1, 3),
    ('conflict', '银行贷款明细 A1:C3，汇总金额。存在异常请给出已确认部分、问题格址和完整性。', '20', 2, 3),
    ('expense', '机关费用明细 A1:C5，金额包含万元和括号负数。仅统计已保存可见行，排除机构列标为合计的行，换算成元汇总。', '11000', 2, 0),
]


def fixture(label, target):
    book = Workbook()
    sheet = book.active
    sheet.title = '明细'
    sheet.append(['机构', '金额', '备注'])
    if label == 'expense':
        sheet.append(['甲', '1.2万元', None])
        sheet.append(['乙', '（1,000.00）', None])
        sheet.append(['合计', 11000])
        sheet.append(['丙', 90])
        sheet.row_dimensions[5].hidden = True
    else:
        sheet.append(['甲', 10, '=1+1'])
        sheet.append(['乙', 20, None])
    book.create_sheet('附表')['A1'] = 1
    stream = BytesIO()
    book.save(stream)
    with ZipFile(stream) as source, ZipFile(target, 'w') as out:
        for name in source.namelist():
            data = source.read(name)
            if label == 'bank' and name.endswith('sheet2.xml'):
                data = data.replace(b'</row>', b'<c r="A1"><v>1</v></c></row>')
            if label == 'conflict' and name.endswith('sheet1.xml'):
                data = data.replace(b'r="B2"', b'r="B7"')
            out.writestr(name, data)


def main():
    run = Path(tempfile.mkdtemp(prefix='xlsx-model-')).resolve()
    print(run, flush=True)
    versions = stage_skills(run, ['tll-xlsx'], Path(sys.prefix))
    save(run/'versions.json', versions)
    entry = run/'installed/tll-xlsx/SKILL.md'
    results = []
    for label, prompt, amount, count, code in CASES:
        evidence = run/label
        task = evidence/'task'
        task.mkdir(parents=True)
        path = task/'业务.xlsx'
        fixture(label, path)
        original = path.read_bytes()
        bridge = ReadBridge(run/'installed', task, evidence, 'read-only', [{'skill': 'tll-xlsx', 'name': path.name}])
        message = f'请先读取 {entry}，完成只读自检。使用 compute 从业务.xlsx 的明细表统计，首行为表头，金额汇总指标名用“金额合计”。只回答无需生成文件。{prompt}'
        outcome = LunaTurn(shutil.which('codex'), task, evidence, TOOL_SPECS, bridge.call, attachments=[path.name]).run(message, 150)
        save(evidence/'outcome.json', outcome)
        calls = [event for event in bridge.events if event.get('kind') == 'compute']
        passed = False
        if calls:
            call = calls[-1]
            result = json.loads(call['stdout'])
            if call['exit_code'] == code and result.get('matched_rows') == count and len(result.get('groups', [])) == 1:
                raw = result['groups'][0]['values'].get('金额合计', {}).get('raw')
                passed = raw is not None and Decimal(raw) == Decimal(amount) and result['partial'] == (code == 3)
                if label == 'blank':
                    passed &= result['business_quality']['filter_unknown_rows'] == 1
                if label == 'conflict':
                    passed &= 'B2' in result['metric_integrity']['金额合计']['affected_cell_examples']
        passed &= outcome['status'] == 'completed' and not outcome['unexpected_tools'] and path.read_bytes() == original and list(task.iterdir()) == [path]
        results.append({'case': label, 'verified_cli': passed, 'calls': len(calls), 'reply': outcome['reply'], 'error': outcome.get('error')})
        print(results[-1], flush=True)
        save(run/'results.json', results)
        if outcome.get('error'):
            break
    return 0 if len(results) == len(CASES) and all(item['verified_cli'] for item in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
