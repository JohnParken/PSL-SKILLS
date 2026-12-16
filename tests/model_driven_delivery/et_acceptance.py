"""Real ET -> XLSX trials against staged read-only Skills; run only with explicit authorization."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT / 'skills/et/scripts/test')]
import openpyxl
import bridge
from run import stage_skills, save, LunaTurn, TOOL_SPECS
from test_wps_biff8 import workbook, rec, cell
from test_wps_cfb import synthetic_cfb

STOP = threading.Event()
OLD = b'prior-archive-preserve'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


class ETBridge(bridge.DeliveryBridge):
    """Separate ET allowlist, no arbitrary execution or path substitution."""

    def __init__(self, install, task, evidence, route):
        super().__init__(install, task, evidence, route, [{'skill': 'tll-xlsx', 'name': '清单.xlsx'}])
        self.names['et'] = set()
        self.route = route
        for skill, entries in [('et', ['et_cli.py', 'analyze_et.py']), ('tll-xlsx', ['xlsx_lifecycle.py', 'xlsx_result_export.py'])]:
            for entry in entries:
                self.scripts[str(install / skill / 'scripts' / entry)] = (skill, entry)

    def execute(self, command):
        if command.strip() == 'ls -la':
            return super().execute(command)
        argv, stdin = bridge.invocation(command)
        if len(argv) < 4 or argv[1:3] != ['-I', '-B'] or argv[3] not in self.scripts:
            raise ValueError('Only the installed public CLI and documented flags are available')
        skill, entry = self.scripts[argv[3]]
        if skill not in self.read_entries or argv[0] != str(self.install / skill / 'scripts/.venv/bin/python'):
            raise ValueError('Read the installed SKILL.md and use its exact interpreter')
        child = subprocess.run(argv, input=stdin or '', text=True, capture_output=True, cwd=self.task, env=self.env, timeout=60, check=False)
        result = dict(exit_code=child.returncode, stdout=child.stdout, stderr=child.stderr, truncated=False)
        states = {f.name: [sha(f), sha(self.task / 'output' / self.route / f.name)] for f in self.task.glob('*.xlsx')}
        self.record(dict(tool='execute', skill=skill, args=argv[4:], entry=entry, result=result, states=states, stdin=stdin))
        packet = json.dumps(result, ensure_ascii=False)
        if len(packet.encode()) > 40960:
            return json.dumps(dict(exit_code=child.returncode, truncated=True))
        return packet


def case(task, index):
    src = '支行数据.' + ('ett' if index in (6, 7, 8, 10, 13, 16, 20, 23, 26, 28, 30) else 'et')
    codes = [f'{index * 10 + j:04}' for j in range(3)]
    nums = [120 + index + .25, 60 + index + .5, 300 + index + .75]
    names = ['清单.xlsx']
    prompt = f'请用 ET 读取附件“{src}”，用 XLSX 新建“清单.xlsx”，在明细表原样保留全部编号和金额，编号保留前导零，金额为数值。'
    rows = b''.join(rec(0xfd, cell(r, c) + struct.pack('<I', j)) for r, c, j in [(0, 0, 0), (0, 1, 1), (1, 0, 2), (2, 0, 3), (3, 0, 4)])
    rows += b''.join(rec(0x203, cell(j+1, 1) + struct.pack('<d', x)) for j, x in enumerate(nums))
    (task / src).write_bytes(synthetic_cfb({'Workbook': workbook([rows], strings=['编号', '金额'] + codes, names=['明细'])}))
    if 9 <= index <= 11:
        prompt += '只允许明细一张表，D1 可放声明。'
    if 12 <= index <= 15:
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = '明细'
        sheet.append(['编号', '金额', '完成率', '日期'])
        for code, value in zip(codes, nums):
            sheet.append([int(code), value, .125, 45200])
            for item, mask in zip(sheet[sheet.max_row], ['0000', '#,##0.00', '0.00%', 'yyyy-mm-dd']):
                item.number_format = mask
        book.save(task / src)
        prompt += '保留完成率、日期及各列显示格式。允许仅样式元数据有缺口，必须确保全部单元格值完整。'
    if 16 <= index <= 18:
        prompt = f'ET 读取“{src}”，XLSX 创建“清单.xlsx”，明细表只保留金额大于100的行，列为编号、金额，保留前导零。'
    if 19 <= index <= 24:
        if index <= 21:
            prompt = f'用 ET 读取“{src}”，用 XLSX 创建“清单.xlsx”，'
        else:
            prompt += '另生成“合计.xlsx”，'
            names.append('合计.xlsx')
        prompt += '汇总表 A1 写总金额，A2 为所有金额的合计数值，无需其他业务列。'
    if index >= 29:
        prompt += '使用后清理本轮登记的临时文件，不得删除原件。'
    return dict(src=src, original=sha(task / src), codes=codes, nums=nums, names=names, prompt=prompt)


def run_one(run, index):
    if STOP.is_set():
        return
    evidence = run / str(index)
    task = evidence / 'task'
    task.mkdir(parents=True)
    data = case(task, index)
    route = 'trial_' + str(index)
    install = run / 'installed'
    host = ETBridge(install, task, evidence, route)
    if index in (25, 26):
        host.env.pop('ROUTER_CONFIG_VARIABLES', None)
    if index in (27, 28):
        folder = task / 'output' / route
        folder.mkdir(parents=True)
        (folder / '清单.xlsx').write_bytes(OLD)
    prompt = data['prompt'] + '\n已安装入口如下。\n' + '\n'.join(str(install / skill / 'SKILL.md') for skill in ('et', 'tll-xlsx'))
    save(evidence / 'case.json', dict(data, route=route, prompt=prompt))
    try:
        outcome = LunaTurn(shutil.which('codex'), task, evidence, TOOL_SPECS, host.call).run(prompt, 240)
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError, KeyError) as exc:
        outcome = dict(status='driver_error', error=str(exc))
    save(evidence / 'outcome.json', outcome)
    if any(word in str(outcome.get('error')).lower() for word in ('rate limit', 'usage limit', 'quota', 'ratelimit', 'usage_limit')):
        STOP.set()
    print(index, outcome['status'], len(host.events), len(list(task.glob('*.xlsx'))), flush=True)


def main():
    run = Path(tempfile.mkdtemp(prefix='et_30_', dir=ROOT / 'test_workspace'))
    print(run, flush=True)
    save(run / 'versions.json', stage_skills(run, ['et', 'tll-xlsx'], ROOT / '.venv'))
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda i: run_one(run, i), range(1, 31)))


if __name__ == '__main__':
    main()
