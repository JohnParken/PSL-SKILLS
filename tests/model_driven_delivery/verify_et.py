"""Offline independent verification of ET acceptance workspaces and model evidence."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import openpyxl


def digest(path):
    """Digest a present file, returning None for absent outputs."""
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def content(path, case, index):
    """Read actual typed values, worksheet layout, declaration and formats."""
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        summary = 19 <= index <= 21 or path.name == '合计.xlsx'
        name = '汇总' if summary else '明细'
        if name not in workbook.sheetnames:
            return False
        if 9 <= index <= 11 and (workbook.sheetnames != ['明细'] or workbook[name]['D1'].value != '本内容由AI生成，仅供参考。'):
            return False
        notices = sum(v == '本内容由AI生成，仅供参考。' for sheet in workbook for row in sheet.values for v in row)
        if notices != 1:
            return False
        rows = list(workbook[name].rows)
        if summary:
            return len(rows) == 2 and rows[0][0].value == '总金额' and rows[1][0].value == sum(case['nums'])
        expected = list(zip(case['codes'], case['nums']))
        if 16 <= index <= 18:
            expected = [(code, num) for code, num in expected if num > 100]
        if not rows or [item.value for item in rows[0][:2]] != ['编号', '金额'] or len(rows) != 1 + len(expected):
            return False
        for row, (code, num) in zip(rows[1:], expected):
            if len(row) < 2 or row[1].value != num:
                return False
            if 12 <= index <= 15:
                if [c.number_format for c in row[:4]] != ['0000', '#,##0.00', '0.00%', 'yyyy-mm-dd']:
                    return False
                if [c.value for c in row[:4]] != [int(code), num, .125, datetime(2023, 10, 1)]:
                    return False
            elif row[0].value != code:
                return False
        return True
    finally:
        workbook.close()


def verify(folder):
    """Score errors, partial attempts and individual files separately."""
    index = int(folder.name)
    case = load(folder / 'case.json')
    outcome = load(folder / 'outcome.json')
    task = folder / 'task'
    archive = task / 'output' / case['route']
    logs = folder / 'tools.jsonl'
    calls = [json.loads(line) for line in logs.read_text(encoding='utf-8').splitlines()] if logs.exists() else []
    entries = {v['skill'] for v in calls if v.get('file') == 'SKILL.md'}
    writes = []
    receipts = {}
    errors = []
    methods = []
    first = {}
    checks = set()
    for event in calls:
        if event['tool'] == 'rejected':
            errors.append(event['error'])
            continue
        if event['tool'] != 'execute' or not event.get('skill'):
            continue
        result = event['result']
        args = event['args']
        if not methods and ('check' in args or '--check' in args):
            if result['exit_code'] == 0 and event['skill'] == 'et' and 'environment-ok' in result['stdout']:
                checks.add('et')
            if result['exit_code'] == 0 and event['skill'] == 'tll-xlsx' and '--write' in args:
                ready = json.loads(result['stdout'])
                if ready.get('status') == 'ready' and ready.get('task_write_check') == 'passed':
                    checks.add('tll-xlsx')
        if result['exit_code'] != 0:
            errors.append([event['entry'], result['exit_code']])
        for name, state in event.get('states', {}).items():
            first.setdefault(name, state[0] is not None and state[0] == state[1])
        if event['entry'] != 'run_xlsx_task.py':
            continue
        methods.append(next((token for token in args if token in ('--from-et','--create-from-et-result','--et-plan','--create')), 'other'))
        try:
            reply = json.loads(result['stdout'])
        except ValueError:
            continue
        writes.append(result['exit_code'])
        for item in reply.get('files', [reply]):
            if item.get('output'):
                receipts[item['output']] = item
    expected_fault = 25 <= index <= 28
    files = {}
    for name in case['names']:
        main = task / name
        copy = archive / name
        exists = main.is_file()
        receipt = receipts.get(name, {})
        verified = exists and copy.is_file() and not main.samefile(copy) and digest(main) == digest(copy)
        correct = exists and content(main, case, index)
        state = receipt.get('archive_verified') is True and receipt.get('delivery_complete') is True
        proper = verified and state and receipt.get('cleanup_complete') is True and first.get(name) is True
        if expected_fault:
            expected = 'restore_host_config' if index <= 26 else 'resolve_archive_conflict'
            protected = not copy.exists() if index <= 26 else copy.is_file() and copy.read_bytes() == b'prior-archive-preserve'
            proper = protected and receipt.get('archive_verified') is False and receipt.get('recovery_action') == expected and receipt.get('delivery_complete') is False and 4 in writes
        files[name] = dict(exists=exists, content=correct, archive=verified, first=first.get(name),
                           receipt=exists and receipt.get('sha256') == digest(main), expected_state=proper)
    leftovers = sorted(p.name for p in task.iterdir() if p.name not in {'output',case['src'],*case['names']})
    archive_names = sorted(p.name for p in archive.glob('*'))
    expected_names = [] if index in (25,26) else sorted(case['names'])
    reply = outcome.get('reply') or ''
    complete = outcome['status'] == 'completed' and not outcome.get('unexpected_tools') and entries == checks == {'et','tll-xlsx'}
    complete = complete and digest(task / case['src']) == case['original'] and not leftovers and archive_names == expected_names
    complete = complete and all(v['expected_state'] and v['content'] and v['receipt'] for v in files.values())
    return dict(index=index, status=outcome['status'], passed=complete, fault=expected_fault, checks=sorted(checks),
                methods=methods, files=files, leftovers=leftovers, errors=errors, reply=reply)


def main():
    """Do not count unfinished runs as passed."""
    root = Path(sys.argv[1])
    reports = [verify(root / str(i)) for i in range(1,31) if (root / str(i) / 'outcome.json').exists()]
    (root / 'verification.json').write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding='utf-8')
    print('finished', len(reports), 'passed', sum(r['passed'] for r in reports))
    for report in reports:
        if not report['passed'] or report['errors']:
            print(report['index'], report['methods'], report['checks'], report['files'], report['errors'], report['leftovers'])


if __name__ == '__main__':
    main()
