"""Maintenance-only before/after benchmarks on identical synthetic workbook bytes.

Run from a confirmed repository root with --before-root and --after-root pointing
at complete source snapshots. Inputs are created once; no model tokens measured.
"""
import argparse
from contextlib import contextmanager
from decimal import Decimal
import hashlib
from importlib import import_module
import json
import os
from pathlib import Path
import pyexpat
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

XLSX_SCRIPTS = Path('skills/tll-xlsx/scripts')
LEGACY_SCRIPTS = Path('skills/table-workflow/scripts')


def workflow_sources(root):
    current = XLSX_SCRIPTS / 'xlsx_workflow.py'
    if (root / current).is_file():
        return [current, XLSX_SCRIPTS / 'xlsx_workflow_runtime.py']
    return [LEGACY_SCRIPTS / 'table_workflow.py', LEGACY_SCRIPTS / 'workflow_runtime.py']


@contextmanager
def workflow_factory(root):
    entry, runtime = workflow_sources(root)
    if not all((root / path).is_file() for path in (entry, runtime)):
        raise ValueError('Expected a complete source snapshot with an integrated or legacy workbook workflow')
    sys.path.insert(0, str(root / entry.parent))
    workflow = import_module(entry.stem).Workflow
    if entry.parent == XLSX_SCRIPTS:
        yield workflow, None
        return

    with tempfile.TemporaryDirectory(prefix='tll-xlsx-benchmark-provider-') as installation:
        provider = Path(installation) / 'tll-xlsx'
        shutil.copytree(root / 'skills/tll-xlsx', provider,
                        ignore=shutil.ignore_patterns('__pycache__', '.venv', 'test'))
        (provider / 'scripts/.venv').symlink_to(Path(sys.prefix).resolve())
        dependency = import_module(runtime.stem).Dependencies(str(provider))
        try:
            yield lambda: workflow(dependency), dependency.client.metrics
        finally:
            dependency.close()


def worker(root, scenario, rows, task):
    os.chdir(task)
    with workflow_factory(root) as (make_flow, transport):
        started = time.perf_counter()
        flow = make_flow()
        if scenario == 'names':
            result = flow.names({'path': 'names.xlsx'})
            assert result['names'] == ['Data'] and result['source_status'] == 'native_loaded'
        else:
            spec = {'path': 'target.xlsx', 'sha256': hashlib.sha256(Path('target.xlsx').read_bytes()).hexdigest(),
                    'sheet': 'Data', 'range': 'A1:C' + str(rows + 1), 'header_rows': '1', 'keys': ['A', 'B'],
                    'columns': [{'column': 'C', 'metric': 'amount', 'unit': '元', 'period': '2026-10', 'decimals': 2}]}
            _, _, keys, _ = flow.target(spec)
            assert len(keys) == rows and keys[2] == (('text', '000000'), ('number', Decimal('0.125')))
            assert keys[rows + 1] == (('text', str(rows - 1).zfill(6)), ('number', Decimal('0.125')))
        elapsed = time.perf_counter() - started
        print(json.dumps({'seconds': elapsed, 'transport': transport}))


def generate(root, rows, names_rows, task):
    os.chdir(task)
    sys.path.insert(0, str(root / XLSX_SCRIPTS))
    from stdlib_xlsx import Workbook
    cells = {'A1': {'value': '编号'}, 'B1': {'value': '类别'}, 'C1': {'value': '金额'}}
    for i in range(rows):
        cells['A' + str(i + 2)] = {'value': str(i).zfill(6)}
        cells['B' + str(i + 2)] = {'value': Decimal('0.125')}
    Workbook.create({'sheets': [{'name': 'Data', 'cells': cells}]}).save('target.xlsx')
    cells = {col + str(i): {'value': i} for i in range(1, names_rows + 1) for col in ('A', 'B')}
    Workbook.create({'sheets': [{'name': 'Data', 'cells': cells}]}).save('names.xlsx')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--before-root', type=Path)
    parser.add_argument('--after-root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--rows', type=int, default=3000)
    parser.add_argument('--names-rows', type=int, default=10000)
    parser.add_argument('--worker', choices=('names', 'target', 'generate'))
    parser.add_argument('--task', type=Path)
    args = parser.parse_args()
    if args.worker:
        if args.worker == 'generate':
            generate(args.after_root, args.rows, args.names_rows, args.task)
        else:
            worker(args.after_root, args.worker, args.rows, args.task)
        return
    if not args.before_root or not 1 <= args.repeats <= 20 or not 1 <= args.rows <= 10000:
        parser.error('Supply baseline root; repeats=1..20 and rows=1..10000')
    roots = {'before': args.before_root.resolve(), 'after': args.after_root.resolve()}
    script = Path(__file__).resolve()
    result = {'platform': sys.platform, 'python': sys.version.split()[0], 'expat': pyexpat.EXPAT_VERSION,
              'repeats': args.repeats, 'target_rows': args.rows, 'target_key_columns': 2, 'names_stored_cells': args.names_rows * 2,
              'scope': 'Workflow.names/target: immutable input snapshot, parsing and result validation; includes provider IPC where applicable; '
                       'excludes dependency self-check/capability startup, fixture generation, ZIP writing and model/host usage',
              'source_hashes': {}, 'scenarios': {}}
    for label, root in roots.items():
        files = [XLSX_SCRIPTS / 'stdlib_xlsx.py', XLSX_SCRIPTS / 'xlsx_cli.py', *workflow_sources(root)]
        result['source_hashes'][label] = {path.as_posix(): hashlib.sha256((root / path).read_bytes()).hexdigest() for path in files}
    with tempfile.TemporaryDirectory(prefix='psl-large-benchmark-') as task:
        command = [sys.executable, '-I', '-B', str(script), '--task', task, '--rows', str(args.rows), '--names-rows', str(args.names_rows)]
        subprocess.run([*command, '--worker', 'generate', '--after-root', str(roots['after'])], check=True, capture_output=True)
        result['input_sha256'] = {name: hashlib.sha256((Path(task) / name).read_bytes()).hexdigest() for name in ('target.xlsx', 'names.xlsx')}
        for scenario in ('target', 'names'):
            result['scenarios'][scenario] = {}
            for label, root in roots.items():
                records = []
                for _ in range(args.repeats):
                    child = subprocess.run([*command, '--worker', scenario, '--after-root', str(root)], check=True, capture_output=True, text=True)
                    records.append(json.loads(child.stdout))
                result['scenarios'][scenario][label] = {'runs': records, 'median_seconds': statistics.median(record['seconds'] for record in records)}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
