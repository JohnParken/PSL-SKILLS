"""Offline grading of 140 distinct workbooks. Keep keys separate from model task directories."""
import argparse
from decimal import Decimal, localcontext
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT.parent)]
from tabular_filter_round import CASES, DETAIL, EXTRA, NEW, check_filtered, grade_one as prior_grade, replay, saved_cells, verify
from wps_source_oracle import workbook_stream

UNITS = json.loads((ROOT/'tabular_unit_cases.json').read_text(encoding='utf-8'))


# Earlier ordinary-read cases with explicit notes, column annotations or per-row units.
ORIGINAL_UNITS = {
    '元': ('安溪县医院价格表', '安溪县中医院价格表', '江门甲', '江门乙', '江门丙', '晋江中医院', '安海医院', '南安中医院', '海都医院', '洪濑', '金淘', '晋江医院', '正骨医院'),
    '万元': ('宁夏乡村振兴资金分配表', '赤峰', '危房改造', '沁源', '二批补助'),
    '平方米': ('环卫', '消杀'),
    '亩': ('投保',),
    '床': ('深圳服务报价表',),
    '个': ('深圳服务需求明细表',),
}


def check_original_unit(answer):
    """Require the actual price scale or physical unit, even for a numerically correct answer."""
    for unit, files in ORIGINAL_UNITS.items():
        if answer['file'] in {name+'.et' for name in files}:
            actual = answer.get('unit')
            verify({'㎡': '平方米', 'm²': '平方米'}.get(actual, actual) == unit, 'wrong original unit')


def native(entry, path, answer, expected):
    """Check workbook globals and independently replay every specified cell on the requested sheet."""
    verify(struct.unpack_from('<HxxHH', workbook_stream(path.read_bytes())) == (2057, 1536, 5), 'not BIFF8')
    query = answer['query']
    verify(query['args'] == ['run', path.name] and answer['handoff'] is False, 'expected ordinary read')
    verify(sorted(query['refs']) == sorted(expected['refs']), 'incorrect evidence cells')
    cells = saved_cells(entry, path, expected)
    if expected['op'] == 'count':
        verify(all(str(v).strip() for v in cells.values()) and len(cells) == expected['rows'], 'blank detail')
    else:
        op = {'sum': sum, 'max': max}[expected['op']]
        operands = [Decimal(str(cells[ref])) for ref in expected['refs']]
        verify(operands == list(map(Decimal, expected['operands'])), 'stored operands differ')
        with localcontext() as context:
            context.prec = 100
            verify(op(operands).quantize(Decimal('0.01')) == Decimal(expected['value']), 'unexpected stored amount')


def filtered(entry, path, answer, expected):
    """Require one unmodified predicate and check every matched position including zero amounts."""
    query = answer['query']
    field, unit = expected['condition']
    check_filtered(entry, path, answer, expected)
    for mode in (False, True):
        review = replay(entry, path, dict(query, streaming=mode), '--review')
        detail = review['detail_check']
        verify(detail['sheet'] == expected['sheet'] and detail['matched_row_examples'] == expected['examples'], 'wrong worksheet or detail rows')
        evidence = detail['measure_units'][field]
        bucket = dict(unit=unit, count=expected['rows'], examples=expected['examples'])
        verify(evidence == dict(values=[bucket], unknown_rows=0, truncated=False), 'wrong physical units')
        label, = [k for k, v in query['aggregates'].items() if v.get('column') == expected['column'] and v['op'] == 'sum']
        metric = review['metrics'][label]
        verify(Decimal(metric['control_total']) == Decimal(expected['value']), 'wrong control total')
        annotation = expected['unit'] if '金额' in expected['column'] else None
        verify(metric['unit_evidence']['unit'] == annotation, 'unfounded annotation')


def grade_one(install, samples, answer):
    """Keep all preceding checks and verify the forty new sources independently."""
    name = answer['file']
    if name not in UNITS:
        check_original_unit(answer)
        prior_grade(install, samples, answer)
        return
    expected = UNITS[name]
    verify(answer['sheet'] == expected['sheet'] and type(answer['rows']) is int and answer['rows'] == expected['rows'], 'wrong scope')
    verify(answer['unit'] == expected['unit'], 'incorrect or unstated unit')
    verify(Decimal(str(answer['value'])) == Decimal(expected['value']), 'value mismatch')
    original = (samples/name).read_bytes()
    verify(hashlib.sha256(original).hexdigest() == expected['sha256'], 'changed source')
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/name
        path.write_bytes(original)
        if 'refs' in expected:
            native(install/'et/scripts/et_cli.py', path, answer, expected)
        else:
            filtered(install/'tll-xlsx/scripts/run_xlsx_task.py', path, answer, expected)
        verify(path.read_bytes() == original and list(path.parent.iterdir()) == [path], 'unexpected write')


def main():
    """Validate one entire provider cohort with isolated source copies."""
    parser = argparse.ArgumentParser()
    parser.add_argument('install', type=Path)
    parser.add_argument('samples', type=Path)
    parser.add_argument('answers', type=Path)
    parser.add_argument('--format', choices=['et', 'xlsx'], required=True)
    args = parser.parse_args()
    answers = json.loads(args.answers.read_text(encoding='utf-8'))
    wanted = sorted(name for name in {**CASES, **EXTRA, **DETAIL, **NEW, **UNITS} if name.endswith('.' + args.format))
    verify(len(wanted) == 70 and wanted == sorted(a['file'] for a in answers), 'missing or duplicate files')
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
