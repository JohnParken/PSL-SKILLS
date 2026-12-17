"""Offline replay of the 30-file round. Keep this module and the answer key outside the blind task."""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tabular_business_cases import CASES, grade, replay, verify

EXTRA = json.loads(Path(__file__).with_name('tabular_extended_cases.json').read_text(encoding='utf-8'))


def historical_samples(directory):
    """Recreate three binary boundary cases in an empty test directory, without changing any source."""
    scripts = Path(__file__).resolve().parents[2]/'skills/et/scripts'
    sys.path[:0] = [str(scripts), str(scripts/'test')]
    from test_wps_biff8 import synthetic_cfb, rec, workbook, cell
    directory.mkdir()
    for name, heading, values in [('历史拨付.et', '拨付额', [25, 75, 140]), ('历史库存.et', '库存件数', [3, 14, 18]), ('历史保费.et', '实收保费', [15.5, 70, 6.75])]:
        labels = ['编号', heading, '001', '002', '003', '总计']
        records = b''.join(rec(253, cell(0, i)+struct.pack('<I', i)) for i in range(2))
        for i, value in enumerate(values+[sum(values)], 1):
            records += rec(253, cell(i, 0)+struct.pack('<I', i+1))+rec(515, cell(i, 1)+struct.pack('<d', value))
        data = synthetic_cfb({'Workbook': workbook([records], labels, names=['业务明细'])})
        verify(hashlib.sha256(data).hexdigest() == EXTRA[name][4], 'unexpected binary fixture')
        with (directory/name).open('xb') as output:
            output.write(data)


def additional(install, samples, answer):
    """Check source, independent row count and decimal sum, both entrypoints and handoff transmission."""
    name = answer['file']
    sheet, column, rows, expected, digest, field, condition = EXTRA[name]
    original = (samples/name).read_bytes()
    verify(hashlib.sha256(original).hexdigest() == digest, 'source mismatch')
    verify(answer['sheet'] == sheet and answer['rows'] == rows and Decimal(str(answer['value'])) == Decimal(expected), 'unexpected answer')
    query = answer['query']
    source = query['sources'][query['from']]
    verify(len(query['sources']) == 1 and source['file'] == name and source['sheet'] == sheet, 'unexpected input')
    if field and not name.startswith('历史'):
        predicate = query.get('where', {})
        verify(predicate == dict(column=field, op='eq', value=condition), 'check filter against task')
    labels = [key for key, metric in query['aggregates'].items() if metric.get('op') == 'sum' and metric.get('column') == column]
    verify(len(labels) == 1, 'missing or ambiguous sum')
    label = labels[0]
    entry = install/('et/scripts/et_cli.py' if name.endswith('.et') else 'tll-xlsx/scripts/run_xlsx_task.py')
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/name
        path.write_bytes(original)
        result = replay(entry, path, query)
        report = replay(entry, path, query, '--review')
        verify(path.read_bytes() == original and list(path.parent.iterdir()) == [path], 'source changed or export created')
    verify(result['safe_for_automatic_handoff'] is answer['handoff'] and report['safe_for_automatic_handoff'] is False, 'handoff mismatch')
    verify(result['sources'][query['from']]['sha256'] == digest, 'unverified input')
    verify(result['matched_rows'] == report['matched_rows'] == report['summary_row_check']['inspected_rows'] == rows, 'scope mismatch')
    verify(report['summary_row_check']['possible_summary_rows'] == 0, 'summary retained')
    verify(result['statistics_status'] == report['statistics_status'] == 'complete', 'incomplete statistic')
    verify(report['metrics'][label]['status'] == 'complete' and Decimal(report['metrics'][label]['control_total']) == Decimal(expected), 'unexpected control')
    verify(len(result['groups']) == 1 and Decimal(result['groups'][0]['values'][label]['raw']) == Decimal(expected), 'unexpected total')


def main():
    """Fail the cohort on missing, duplicate, incorrect or unreplayable answers."""
    parser = argparse.ArgumentParser()
    parser.add_argument('install', type=Path)
    parser.add_argument('samples', type=Path)
    parser.add_argument('answers', type=Path)
    parser.add_argument('--format', choices=['et', 'xlsx'], required=True)
    args = parser.parse_args()
    answers = json.loads(args.answers.read_text(encoding='utf-8'))
    names = [name for name in {**CASES, **EXTRA} if name.endswith('.'+args.format)]
    verify(len(names) == 15 and sorted(names) == sorted(answer['file'] for answer in answers), 'incomplete cohort')
    passed = 0
    for answer in answers:
        name = answer['file']
        check = grade if name in CASES else additional
        try:
            check(args.install.resolve(), args.samples, answer)
            passed += 1
        except (ValueError, KeyError, ArithmeticError, TypeError, IndexError) as error:
            print(name, 'failed', str(error)[:160])
            continue
        first = answer['first_query'] == answer['query'] and answer['first_rc'] == answer['rc']
        print(name, 'passed', 'unchanged' if first else 'inspect first attempt separately')
    print('passed', passed, 'of', len(names))
    return int(passed != len(names))


if __name__ == '__main__':
    sys.exit(main())
