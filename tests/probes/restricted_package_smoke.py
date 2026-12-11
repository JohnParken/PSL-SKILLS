"""Exercise assembled ET and legacy XLSX packages in one restricted process."""
import concurrent.futures
from contextlib import ExitStack, redirect_stdout
from io import BytesIO, TextIOWrapper
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch


def main(package_root):
    """Run create and two calculations without process creation or uname."""
    root = Path(package_root).resolve()
    xlsx = root / 'tll-xlsx' / 'scripts'
    et = root / 'et' / 'scripts'
    calls = []

    def forbidden(*_args, **_kwargs):
        calls.append('forbidden')
        raise PermissionError('Forbidden by host policy')

    def execute(scripts, script, arguments, payload):
        # Packaged skills have same-named modules; avoid importing the previous provider.
        for name, module in list(sys.modules.items()):
            filename = getattr(module, '__file__', None)
            if filename and (str(filename).startswith(str(xlsx) + os.sep) or str(filename).startswith(str(et) + os.sep)):
                del sys.modules[name]
        sys.path.insert(0, str(scripts))
        raw_output = BytesIO()
        output = TextIOWrapper(raw_output, encoding='utf-8', write_through=True)
        try:
            with patch.object(sys, 'argv', [str(scripts / script), *arguments]), \
                    patch.object(sys, 'stdin', TextIOWrapper(BytesIO(json.dumps(payload).encode()), encoding='utf-8')), redirect_stdout(output):
                try:
                    runpy.run_path(str(scripts / script), run_name='__main__')
                except SystemExit as exc:
                    if exc.code not in (None, 0):
                        raise AssertionError(f'{script} exited {exc.code}: {raw_output.getvalue()!r}') from exc
        finally:
            sys.path.remove(str(scripts))
        assert not calls, 'A forbidden host operation was attempted'
        assert 'numpy' not in sys.modules and 'pandas' not in sys.modules
        return json.loads(raw_output.getvalue())

    payload = {'sheets': [{'name': 'Data', 'cells': {
        'A1': {'value': 'ID'}, 'B1': {'value': 'Amount'},
        'A2': {'value': 'one'}, 'B2': {'value': 12},
    }}]}
    query = {'schema_version': 'tabular_compute_v1',
             'sources': {'fact': {'file': 'sample.xlsx', 'sheet': 'Data', 'range': 'A1:B2', 'header_rows': 1}},
             'from': 'fact', 'group_by': ['ID'], 'aggregates': {'total': {'op': 'sum', 'column': 'Amount'}},
             'output': {'layout': 'keyed', 'key_by': ['ID']}}
    with TemporaryDirectory(prefix='restricted-package-smoke-') as work:
        previous = os.getcwd()
        os.chdir(work)
        try:
            with ExitStack() as stack:
                stack.enter_context(patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': json.dumps(
                    {'commonParam': [{'name': 'questionId', 'value': 'restricted-smoke'}]})}))
                for module, attribute in ((os, 'uname'), (subprocess, 'Popen'), (subprocess, 'run'),
                                          (concurrent.futures, 'ProcessPoolExecutor')):
                    if hasattr(module, attribute):
                        stack.enter_context(patch.object(module, attribute, side_effect=forbidden))
                receipt = execute(xlsx, 'run_xlsx_task.py', ['--create', 'sample.xlsx', '--ai-notice'], payload)
                assert receipt['status'] in ('success', 'calculated_subset') and receipt['archive_verified'] and Path('sample.xlsx').is_file(), receipt
                result = execute(xlsx, 'run_xlsx_task.py', ['compute'], query)
                assert result['by_key']['["one"]']['values']['total']['raw'] == '12', result
                Path('sample.et').write_bytes(Path('sample.xlsx').read_bytes())
                query['sources']['fact']['file'] = 'sample.et'
                result = execute(et, 'et_cli.py', ['compute'], query)
                assert result['by_key']['["one"]']['values']['total']['raw'] == '12', result
        finally:
            os.chdir(previous)
    print('restricted packaged smoke: OK')


if __name__ == '__main__':
    main(sys.argv[1])
