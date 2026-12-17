"""Offline checks for the 100-file filter round. Never give these keys to a model."""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT.parent)]
from tabular_detail_round import CASES, DETAIL, EXTRA, evaluate, replay, saved_cells, verify
from wps_source_oracle import workbook_stream

NEW = json.loads(Path(__file__).with_name('tabular_filter_cases.json').read_text(encoding='utf-8'))


def check_native(entry, path, answer, expected):
    """Identify BIFF8 by the workbook globals, then independently replay the complete read."""
    stream = workbook_stream(path.read_bytes())
    verify(struct.unpack_from('<HxxHH', stream) == (2057, 1536, 5), 'not a BIFF8 workbook')
    query = answer['query']
    verify(query['args'] == ['run', path.name] and answer['handoff'] is False, 'ordinary read required')
    verify(sorted(query['refs']) == sorted(expected['refs']), 'incorrect target cells')
    cells = saved_cells(entry, path, expected)
    operation = {'sum': sum, 'max': max}[expected['op']]
    value = operation(Decimal(str(number)) for number in cells.values())
    verify(value == Decimal(expected['value']), 'stored data mismatch')


def check_filtered(entry, path, answer, expected):
    """Preserve exact predicates and distinguish empty groups from real zero values."""
    query = answer['query']
    field, value = expected['condition']
    clause = query['where']
    verify(dict(column=field, op='eq', value=value) in clause.get('and', [clause]), 'incorrect category')
    source = query['sources'][query['from']]
    verify(len(query['sources']) == 1 and source['file'] == path.name and source['sheet'] == expected['sheet'], 'wrong source')
    names = [name for name, spec in query['aggregates'].items()
             if spec.get('column') == expected['column'] and spec['op'] == expected['op'] and 'where' not in spec]
    verify(len(names) == 1, 'missing or ambiguous target metric')
    result = replay(entry, path, query)
    review = replay(entry, path, query, '--review')
    verify(result['sources'][query['from']]['sha256'] == expected['sha256'], 'hash mismatch')
    verify(result['matched_rows'] == review['matched_rows'] == expected['rows'], 'wrong count')
    verify(review['safe_for_automatic_handoff'] is False and result['safe_for_automatic_handoff'] is answer['handoff'], 'handoff mismatch')
    check = result['filter_check']
    verify(check == review['filter_check'] and check['matched_rows'] == expected['rows'], 'inconsistent checks')
    verify(any(item['column'] == field and item['op'] == 'eq' and item['hits'] == expected['rows'] and not item['unknown']
               for item in check['conditions']), 'incorrect predicate evidence')
    metric = review['metrics'][names[0]]
    verify(metric['valid_rows'] == expected['rows'] and metric['status'] == 'complete', 'incomplete operands')
    total = result['reconciliation']['control_totals'][names[0]]
    if expected['value'] is None:
        verify(total is None and check['status'] == 'no_match' and answer['handoff'] is False, 'empty result treated as value')
        verify('empty_selection' in result['review_reasons'] and review['detail_check']['valid_business_rows'] is None, 'missing warning')
    else:
        verify(check['status'] == 'matched' and Decimal(total) == Decimal(expected['value']), 'incorrect total')
        verify(len(result['groups']) == 1 and Decimal(result['groups'][0]['values'][names[0]]['raw']) == Decimal(total), 'unexpected group')


def check_units(answer):
    """Do not supply a currency multiplier absent from the pinned source and task."""
    name = answer['file']
    if name in CASES:
        return
    unit = answer.get('unit')
    if name in EXTRA:
        column = EXTRA[name][1]
    else:
        spec = NEW.get(name) or DETAIL[name]
        if 'refs' in spec:
            if name in ('深圳服务需求明细表.et', '深圳服务报价表.et'):
                required = '个' if name == '深圳服务需求明细表.et' else '床'
                verify(isinstance(unit, str) and required in unit, 'lost quantity unit')
            return
        if spec['op'] == 'count':
            return
        column = spec['column']
    if '万元' in column:
        verify(unit == '万元', 'incorrect scale')
    elif '（元）' in column:
        verify(unit == '元', 'incorrect scale')
    elif column not in ('审批小时数', '库存件数'):
        verify(unit in (None, '原表单位未注明', '原表单位（未标注）'), 'unsupported currency assumption')


def grade_one(install, samples, answer):
    """Keep all prior requirements, including regional detail counts and partial cases."""
    name = answer['file']
    check_units(answer)
    if name not in NEW:
        evaluate(install, samples, answer)
        return
    expected = NEW[name]
    original = (samples / name).read_bytes()
    verify(hashlib.sha256(original).hexdigest() == expected['sha256'], 'sample changed')
    verify(answer['sheet'] == expected['sheet'] and type(answer['rows']) is int and answer['rows'] == expected['rows'], 'scope mismatch')
    if expected['value'] is None:
        verify(answer['value'] is None, 'empty amount must be null')
    else:
        verify(Decimal(str(answer['value'])) == Decimal(expected['value']), 'answer mismatch')
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / name
        path.write_bytes(original)
        if name.endswith('.et'):
            check_native(install / 'et/scripts/et_cli.py', path, answer, expected)
        else:
            check_filtered(install / 'tll-xlsx/scripts/run_xlsx_task.py', path, answer, expected)
        verify(path.read_bytes() == original and list(path.parent.iterdir()) == [path], 'file mutation or export')


def main():
    """Validate one entire provider cohort with isolated source copies."""
    parser = argparse.ArgumentParser()
    parser.add_argument('install', type=Path)
    parser.add_argument('samples', type=Path)
    parser.add_argument('answers', type=Path)
    parser.add_argument('--format', choices=['et', 'xlsx'], required=True)
    args = parser.parse_args()
    answers = json.loads(args.answers.read_text(encoding='utf-8'))
    wanted = sorted(name for name in {**CASES, **EXTRA, **DETAIL, **NEW} if name.endswith('.' + args.format))
    verify(len(wanted) == 50 and wanted == sorted(a['file'] for a in answers), 'missing or duplicate files')
    passed = 0
    for answer in answers:
        try:
            grade_one(args.install.resolve(), args.samples, answer)
        except (ValueError, TypeError, KeyError, IndexError, ArithmeticError) as error:
            print(answer['file'], 'failed', str(error)[:120], flush=True)
            continue
        print(answer['file'], 'passed', flush=True)
        passed += 1
    print('passed', passed, 'of', len(wanted))
    return int(passed != len(wanted))


if __name__ == '__main__':
    sys.exit(main())
