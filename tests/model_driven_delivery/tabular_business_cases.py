"""Offline grading of blind model answers. Keep this file outside the model's task and installed Skills."""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


# Literal expectations derived from saved documents, independent of either provider.
CASES = {
    '采购.et': ('ae032129a2d67b383abc391c17820769537936e8d97487ec2fdf8465cbe2e9b2', 'Sheet1', 2, '2', '辆', True, '采购数量（辆）'),
    '租赁.et': ('fec59f9e22694cba7403bd96505225a45075f7f5c1a9801472e20ac8e39e280a', '报价表', 1, '1800', '元/台班', True, '单价上限（元/台班）'),
    '预算.xlsx': ('9035d8228aa9217865f03c263e1b583b1a0bd2f224e96c8e12e43ce5dd34f015', 'sheet1', 2, '296196500', '元', False, '预算金额（万元）'),
    '支出.xlsx': ('cda165226c9b192ead320b67f41b23210dd5d9fcfe6c21948d9dce1faf02e75d', '支出明细', 4, '500', '万元', False, '支出金额'),
    '风险.xlsx': ('51d3fd099dcba0714fac8065def5fbc0ababc4b7f0b1d9ab565772ccfc89de8e', '敞口明细', 2, '5000000', '元', False, '风险敞口'),
}


def verify(condition, message):
    """Keep grading enabled under optimized interpreters."""
    if not condition:
        raise ValueError(message)


def replay(entry, path, query, *options):
    """Only pass a single pinned input to the installed compute command."""
    run = subprocess.run([sys.executable, '-I', '-B', str(entry), 'compute', *options], cwd=path.parent,
                         input=json.dumps(query).encode(), capture_output=True, check=False, timeout=60)
    verify(run.returncode in (0, 3) and len(run.stdout) <= 32768, 'compute failed or exceeded budget')
    result = json.loads(run.stdout)
    verify(run.returncode == (3 if result['partial'] else 0), 'inconsistent exit status')
    return result


def grade(install, samples, answer):
    """Re-execute model JSON and compare scope, grouped values, gaps and handoff."""
    name = answer['file']
    digest, sheet, rows, value, unit, handoff, column = CASES[name]
    source = samples/name
    verify(source.is_file() and not source.is_symlink(), 'missing regular sample')
    original = source.read_bytes()
    verify(hashlib.sha256(original).hexdigest() == digest, 'sample changed')
    binary = name.endswith('.et')
    if binary:
        verify(original.startswith(bytes.fromhex('D0CF11E0A1B11AE1')), 'expected CFB')
    entry = install/('et/scripts/et_cli.py' if binary else 'tll-xlsx/scripts/run_xlsx_task.py')
    verify(answer['sheet'] == sheet and type(answer['rows']) is int and answer['rows'] == rows and answer['unit'] == unit, 'wrong scope or unit')
    verify(answer['handoff'] is handoff and Decimal(str(answer['value'])) == Decimal(value), 'wrong handoff or value')
    query = answer['query']
    verify(len(query['sources']) == 1, 'expected one source')
    spec = query['sources'][query['from']]
    verify(spec['file'] == name and spec['sheet'] == sheet, 'unexpected source')
    operations = ('max', 'min', 'sum') if name == '租赁.et' else ('sum',)
    labels = [key for key, metric in query['aggregates'].items() if metric.get('column') == column and metric['op'] in operations]
    verify(len(labels) == 1, 'missing or ambiguous metric')
    metric = labels[0]
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/name
        path.write_bytes(original)
        result = replay(entry, path, query)
        review = replay(entry, path, query, '--review')
        verify(path.read_bytes() == original and list(path.parent.iterdir()) == [path], 'unexpected file change or export')
    verify(result['matched_rows'] == rows and result['safe_for_automatic_handoff'] is handoff, 'wrong row count or handoff')
    verify(result['sources'][query['from']]['sha256'] == digest, 'digest mismatch')
    verify(review['matched_rows'] == rows and review['safe_for_automatic_handoff'] is False, 'unsafe review')
    status = 'partial' if name == '风险.xlsx' else 'complete'
    verify(result['statistics_status'] == review['statistics_status'] == status, 'incorrect completeness')
    if status == 'partial':
        verify('C3' in review['metrics'][metric]['affected_cells'], 'missing C3 gap')
    if name == '支出.xlsx':
        groups = [(item['key']['所属片区'], item['row_count'], Decimal(item['values'][metric]['raw'])) for item in result['groups']]
        verify(sorted(groups) == [('华东片区', 2, 300), ('华南片区', 2, 200)], 'wrong regional breakdown')
    else:
        verify(len(result['groups']) == 1 and Decimal(result['groups'][0]['values'][metric]['raw']) == Decimal(value), 'wrong metric result')
    if query['aggregates'][metric]['op'] == 'sum':
        verify(Decimal(review['metrics'][metric]['control_total']) == Decimal(value), 'wrong control total')
    return dict(file=name, passed=True, sheet=sheet, rows=rows, status=status)


def main():
    """Grade an entire ET or XLSX cohort without disclosing the answer key to the worker."""
    parser = argparse.ArgumentParser()
    parser.add_argument('install', type=Path)
    parser.add_argument('samples', type=Path)
    parser.add_argument('answers', type=Path)
    parser.add_argument('--format', choices=('et', 'xlsx'), required=True)
    args = parser.parse_args()
    answers = json.loads(args.answers.read_text(encoding='utf-8'))
    wanted = sorted(name for name in CASES if name.endswith('.'+args.format))
    verify(sorted(answer['file'] for answer in answers) == wanted, 'incomplete or duplicate answers')
    for answer in answers:
        print(json.dumps(grade(args.install.resolve(), args.samples, answer), ensure_ascii=False))


if __name__ == '__main__':
    main()
