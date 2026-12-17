"""Grade the 60-task business round offline. Never distribute the answer keys with the prompts."""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tabular_business_cases import CASES, grade, replay, verify
from tabular_round import EXTRA, additional

DETAIL = json.loads(Path(__file__).with_name('tabular_detail_cases.json').read_text(encoding='utf-8'))


# The direct source cells and the business predicates are separate controls.
NATIVE = {
    '安溪县医院价格表.et': ('I4:J8', 4, '价格', None),
    '安溪县中医院价格表.et': ('H4:I7', 4, '价格', None),
    '张掖普通高中招生计划.et': ('C4:D19', '4:6', '总计划', None),
    '宁夏乡村振兴绩效目标表.et': ('D8:E24', 8, '三级指标', None),
    '深圳服务报价表.et': ('B8:E15', 8, '年清洗总量', '床'),
    '深圳服务需求明细表.et': ('B2:E9', 2, '年清洗总量', '个'),
    '宁夏乡村振兴资金分配表.et': ('A4:D19', '4:5', '提前下达\n总规模', None),
}


def native_controls(entry, path, expected):
    """Validate two compute paths without using a model-selected range as ground truth."""
    area, header, field, unit = NATIVE[path.name]
    source = dict(file=path.name, sheet=expected['sheet'], range=area, header_rows=header, sha256=expected['sha256'])
    query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'sources': {'f': source}, 'quality': {'required_fields': [field]},
             'aggregates': {'target': {'op': expected['op'], 'column': field}}}
    if unit:
        query['where'] = dict(column='单位', op='eq', value=unit)
    counties = path.name == '宁夏乡村振兴资金分配表.et'
    if counties:
        query['where'] = {'or': [dict(column='col:C', op='eq', value=value) for value in ('盐池县', '隆德县', '泾源县', '彭阳县')]}
    for streaming in (False, True):
        query['streaming'] = streaming
        if counties and streaming:
            source['fill_merged'] = ['col:A', 'col:B']
        result = replay(entry, path, query)
        review = replay(entry, path, dict(query, verification=dict(detail_rows=expected['rows'])), '--review')
        verify(result['matched_rows'] == review['matched_rows'] == expected['rows'], 'native count mismatch')
        verify(result['statistics_status'] == review['statistics_status'] == 'complete', 'native metric incomplete')
        verify(review['detail_check']['comparison'] == 'matched', 'unconfirmed detail rows')
        verify(len(result['groups']) == 1 and Decimal(result['groups'][0]['values']['target']['raw']) == Decimal(expected['value']), 'native value mismatch')


def saved_cells(entry, path, expected):
    """Replay ordinary reads with independently selected arguments and bounded pagination."""
    options = []
    cells = {}
    for _ in range(64):
        run = subprocess.run([sys.executable, '-I', '-B', str(entry), 'run', path.name, *options], cwd=path.parent, capture_output=True, timeout=60, check=False)
        verify(run.returncode in (0, 3) and len(run.stdout) <= 32768, 'read failed or oversized output')
        page = json.loads(run.stdout)
        verify(page['source_sha256'] == expected['sha256'], 'different source')
        for item in page['items']:
            if item['kind'] == 'row' and item['sheet'] == expected['sheet']:
                for column, cell in item['cells'].items():
                    ref = column + str(item['row'])
                    if ref in expected['refs']:
                        verify(ref not in cells, 'duplicate evidence')
                        cells[ref] = cell.get('v') if isinstance(cell, dict) else cell
        options = page.get('next_arguments')
        if not options:
            verify(set(cells) == set(expected['refs']) and all(value not in (None, '') for value in cells.values()), 'missing operands')
            return cells
    raise ValueError('unconfirmed pagination')


def read_case(entry, path, answer, expected):
    """An empty quotation is not an invoiced amount. Require exact evidence locations."""
    query = answer['query']
    verify(sorted(query['refs']) == sorted(expected['refs']) and answer['handoff'] is False, 'wrong evidence or handoff')
    verify(query['args'][0] == 'run' and path.name in query['args'], 'expected ordinary read')
    native_controls(entry, path, expected)
    cells = saved_cells(entry, path, expected)
    if expected['op'] == 'count':
        actual = len(cells)
    else:
        operation = {'sum': sum, 'max': max}[expected['op']]
        actual = operation(Decimal(str(value)) for value in cells.values())
    verify(Decimal(actual) == Decimal(expected['value']), 'source evidence differs')


def compute_case(entry, path, answer, expected):
    """Check the declared metric and scope in the full result and its compact review."""
    query = answer['query']
    spec = query['sources'][query['from']]
    verify(len(query['sources']) == 1 and spec['file'] == path.name and spec['sheet'] == expected['sheet'], 'wrong source')
    if expected['condition']:
        field, value = expected['condition']
        condition = query.get('where', {})
        verify(dict(column=field, op='eq', value=value) in condition.get('and', [condition]), 'missing business filter')
    labels = [key for key, metric in query['aggregates'].items() if metric['op'] == expected['op'] and metric.get('column') == expected['column']]
    if not labels and expected['op'] == 'count':
        labels = [key for key, metric in query['aggregates'].items() if metric == {'op': 'count'}]
    verify(len(labels) == 1, 'missing or ambiguous metric')
    label = labels[0]
    result = replay(entry, path, query)
    report = replay(entry, path, query, '--review')
    verify(result['safe_for_automatic_handoff'] is answer['handoff'] and report['safe_for_automatic_handoff'] is False, 'handoff mismatch')
    verify(result['sources'][query['from']]['sha256'] == expected['sha256'], 'source changed')
    verify(result['matched_rows'] == report['matched_rows'] == report['summary_row_check']['inspected_rows'] == expected['rows'], 'scope mismatch')
    verify(report['detail_check']['counts']['candidate'] == expected['rows'], 'unconfirmed row classification')
    verify(result['statistics_status'] == report['statistics_status'] == 'complete', 'incomplete statistics')
    metric = report['metrics'][label]
    verify(metric['status'] == 'complete' and metric['valid_rows'] == expected['rows'], 'unexpected operand coverage')
    verify(Decimal(metric['control_total']) == Decimal(expected['value']), 'control mismatch')
    verify(len(result['groups']) == 1 and Decimal(result['groups'][0]['values'][label]['raw']) == Decimal(expected['value']), 'unexpected aggregate')


def evaluate(install, samples, answer):
    """Retain all previous checks and add 30 cases on distinct pinned inputs."""
    name = answer['file']
    if name in CASES:
        grade(install, samples, answer)
        return
    if name in EXTRA:
        additional(install, samples, answer)
        return
    expected = DETAIL[name]
    original = (samples/name).read_bytes()
    verify(hashlib.sha256(original).hexdigest() == expected['sha256'], 'unexpected sample')
    verify(answer['sheet'] == expected['sheet'] and type(answer['rows']) is int and answer['rows'] == expected['rows'], 'sheet or row mismatch')
    verify(Decimal(str(answer['value'])) == Decimal(expected['value']), 'answer mismatch')
    entry = install/('et/scripts/et_cli.py' if name.endswith('.et') else 'tll-xlsx/scripts/run_xlsx_task.py')
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/name
        path.write_bytes(original)
        method = read_case if 'refs' in expected else compute_case
        method(entry, path, answer, expected)
        verify(path.read_bytes() == original and list(path.parent.iterdir()) == [path], 'unexpected export or mutation')


def main():
    """Fail on incomplete or duplicate cohorts. First attempts need separate log checks."""
    parser = argparse.ArgumentParser()
    parser.add_argument('install', type=Path)
    parser.add_argument('samples', type=Path)
    parser.add_argument('answers', type=Path)
    parser.add_argument('--format', choices=['et', 'xlsx'], required=True)
    args = parser.parse_args()
    answers = json.loads(args.answers.read_text(encoding='utf-8'))
    names = [name for name in {**CASES, **EXTRA, **DETAIL} if name.endswith('.'+args.format)]
    verify(len(names) == 30 and sorted(names) == sorted(answer['file'] for answer in answers), 'incomplete cohort')
    passed = 0
    for answer in answers:
        try:
            evaluate(args.install.resolve(), args.samples, answer)
        except (ValueError, TypeError, KeyError, IndexError, ArithmeticError) as error:
            print(answer['file'], 'failed', str(error)[:120], flush=True)
            continue
        passed += 1
        print(answer['file'], 'passed', flush=True)
    print('passed', passed, 'of', len(names))
    return int(passed != len(names))


if __name__ == '__main__':
    sys.exit(main())
