"""Opt-in real-model read-only trials on independent BIFF8 and OOXML sources."""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent), str(ROOT/'skills/et/scripts/test')]
from bridge import DeliveryBridge, TOOL_SPECS, workbook_read_options
from luna_rpc import LunaTurn
from run import save, stage_skills
from test_biff8_formula_policy import fixture
from test_compute_phase10 import workbook, base


class ReadingBridge(DeliveryBridge):
    """Restrict the model to one immutable source and the public read-only CLI."""

    def __init__(self, install, task, evidence, skill, name):
        super().__init__(install, task, evidence, 'readonly', [])
        self.names = {skill: {name}}
        entries = ['et_cli.py'] if skill == 'et' else ['xlsx_cli.py', 'run_xlsx_task.py']
        self.scripts = {str(install/skill/'scripts'/entry): (skill, entry) for entry in entries}
        self.binary = skill == 'et'

    def classify(self, entry, args, stdin, names):
        check = ['run', '--check'] if self.binary else ['run', 'check']
        if args == check and not stdin and entry in ('et_cli.py', 'xlsx_cli.py'):
            return 'check', None
        if not any(event.get('kind') == 'check' and event['exit_code'] == 0 and
                   ('environment-ok' in event['stdout'] if self.binary else json.loads(event['stdout']).get('status') == 'ready') for event in self.events):
            raise ValueError('Complete the required read-only self-check first')
        prefix = ['run'] if self.binary else ['run', 'read']
        if args[:len(prefix)] == prefix and not stdin and entry in ('et_cli.py', 'xlsx_cli.py'):
            rest = args[len(prefix):]
            if rest and rest[0] in names and workbook_read_options(rest[1:]):
                return 'read', rest[0]
        if entry in ('et_cli.py', 'run_xlsx_task.py') and args[:1] == ['compute']:
            if args == ['compute'] and stdin:
                sources = json.loads(stdin)['sources']
                if len(sources) == 1 and all(spec['file'] in names for spec in sources.values()):
                    return 'compute', None
            if (len(args) >= 3 and args[1] in ('--trust', '--preview', '--probe', '--regions')
                    and args[2] in names and not stdin and workbook_read_options(args[3:])):
                return 'inspect', args[2]
        raise ValueError("Use compute <<'JSON' with the full query on the next line and JSON alone on the final line, or compute --trust FILE --sheet NAME --range A1:F2")


PUBLIC = [
    ('purchase.et', 'ae032129a2d67b383abc391c17820769537936e8d97487ec2fdf8465cbe2e9b2', 'Sheet1', 'A3:H5', '采购数量（辆）', 2),
    ('gov385.xlsx', '1187cddf1299870ae9c7f3fde296428423debe1f35e956e44e8937cadf9e4979', '2025', 'A4:C7', '金额', 19),
]


def prepare(path, case):
    """Use different physical encodings and independently specified amounts."""
    if case:
        source, digest, sheet, area, column, amount = case
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('Public fixture hash mismatch')
        path.write_bytes(raw)
        prompt = f'核对工作表 {sheet} 的 {area}，最后两行是明细，以上为表头。请汇总“{column}”，说明原件提示是否影响本次统计。'
        return prompt, sheet, area, amount
    if path.suffix == '.et':
        path.write_bytes(fixture())
        amount = 2260
    else:
        no = base.formula_no_cache
        rows = [('数量', '单价', '原价', '税额', '入账', '错账'),
                (12, 25, no('A2*B2'), no('C2*0.13'), no('ROUND(C2+D2,2)'), 99)]
        workbook(path, {'流水': (rows, {'F2': 'A2+B2'}, [])})
        amount = 339
    return ('核对工作表“流水”的 A1:F2 的入账与错账两列，首行为表头。允许安全推导缺缓存的公式。只汇总入账，'
            '指出错账的保存值和独立计算值，说明是否可自动填报。', '流水', 'A1:F2', amount)


def trial(run, skill, case):
    evidence = run/(('public-' if case else 'formula-')+skill)
    task = evidence/'task'
    task.mkdir(parents=True)
    path = task/('原表.et' if skill == 'et' else '原表.xlsx')
    prompt, sheet, area, amount = prepare(path, case)
    original = path.read_bytes()
    if skill == 'et' and not original.startswith(bytes.fromhex('D0CF11E0A1B11AE1')):
        raise ValueError('Expected a binary compound document')
    bridge = ReadingBridge(run/'installed', task, evidence, skill, path.name)
    entry = run/'installed'/skill/'SKILL.md'
    request = f'先读 {entry}，按公开入口自检、普通读取 {path.name} 并用 compute 统计，合计指标名为“汇总”。只回答，禁止写文件。'+prompt
    outcome = LunaTurn(shutil.which('codex'), task, evidence, TOOL_SPECS, bridge.call, attachments=[path.name]).run(request, 180)
    save(evidence/'outcome.json', outcome)
    reads = [event for event in bridge.events if event.get('kind') == 'read' and event['exit_code'] in (0, 3)]
    calls = [event for event in bridge.events if event.get('kind') == 'compute']
    accepted = False
    if calls and calls[-1]['exit_code'] == 0:
        result = json.loads(calls[-1]['stdout'])
        source = next(iter(result['sources'].values()))
        raw = result['reconciliation']['control_totals'].get('汇总')
        accepted = (source['sheet'] == sheet and source['range'] == area and source['sha256'] == hashlib.sha256(original).hexdigest()
                    and raw is not None and Decimal(raw) == amount and result['statistics_status'] == 'complete'
                    and result['metric_integrity']['汇总']['status'] == 'complete' and result['matched_rows'] == (2 if case else 1))
        if not case:
            accepted &= (source.get('formula_policy') == 'recover_safe' and not result['safe_for_automatic_handoff']
                         and result['review_required'] and str(amount) in outcome['reply'].replace(',', '')
                         and '复核' in outcome['reply'] and source['formula_audit']['levels']['L4'] == 1 and '99' in outcome['reply']
                         and ('120' if skill == 'et' else '37') in outcome['reply'])
    passed = bool(accepted and reads and outcome['status'] == 'completed' and not outcome['unexpected_tools']
                  and path.read_bytes() == original and list(task.iterdir()) == [path])
    rejected = sum(event.get('tool') == 'rejected' or event.get('exit_code') not in (None, 0, 3) for event in bridge.events)
    return dict(case=evidence.name, passed=passed, compute_calls=len(calls), rejected_or_failed=rejected,
                first_attempt=passed and not rejected and len(calls) == 1, reply=outcome['reply'], error=outcome.get('error'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--public-dir', type=Path, help='Optional directory with the two pinned public samples')
    parser.add_argument('--evidence-dir', type=Path, required=True)
    args = parser.parse_args()
    run = Path(tempfile.mkdtemp(prefix='tabular-model-', dir=args.evidence_dir)).resolve()
    print(run, flush=True)
    skills = ['et', 'tll-xlsx']
    save(run/'versions.json', stage_skills(run, skills, Path(sys.prefix)))
    cases = [(skill, None) for skill in skills]
    if args.public_dir:
        cases.extend((skill, (args.public_dir/name, *fields)) for skill, (name, *fields) in zip(skills, PUBLIC))
    results = []
    for skill, case in cases:
        row = trial(run, skill, case)
        results.append(row)
        print(row, flush=True)
        save(run/'results.json', results)
        if row['error']:
            break
    return 0 if len(results) == len(cases) and all(item['passed'] for item in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
