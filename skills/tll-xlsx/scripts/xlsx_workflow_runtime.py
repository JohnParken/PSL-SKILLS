# SPDX-License-Identifier: MIT
"""In-process runtime, bounded JSON I/O, and safe task-path access for workflow."""
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import formula_engine as formula
import stdlib_xlsx as core
from tabular_result_input import diagnostic_name
import xlsx_advanced as math_ops
import xlsx_analysis as analysis
import xlsx_cli as cli_mod
import xlsx_headers as headers
import xlsx_lookup as lookup_mod
import xlsx_match as match_mod
from xlsx_provider import public_name
import xlsx_wps_result as wps_result

SCHEMA = 'table_workflow_plan_v1'
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_REQUEST_BYTES = 2 * 1024 * 1024
ET_SOURCE_SUFFIXES = ('.et', '.ett', '.xls')
MAX_WRITES = 10000
MAX_REPORT_BYTES = 16 * 1024 * 1024
ARCHIVE_RECEIPT_FIELDS = (
    'archive_status', 'archive_attempted', 'archive_verified',
    'archive_message', 'archive_user_notice',
)
ARCHIVE_DIAGNOSTIC_FIELD = 'archive_diagnostics'


class WorkflowError(ValueError):
    """A refusal with actionable, bounded diagnostics."""

    def __init__(self, message, diagnostics=None):
        super().__init__(message)
        self.diagnostics = diagnostics or {}


def safe_calculation_failure(calculation):
    """Report formula issues by location and class, excluding formula/error text."""
    issues = []
    for entry in calculation['issues'][:20]:
        row, col = core.address(entry['cell'])
        issues.append({'sheet': diagnostic_name(entry['sheet']), 'row': row - 1, 'col': col - 1, 'code': entry['code']})
    return {**calculation, 'issues': issues, 'issues_omitted': max(0, len(calculation['issues']) - len(issues))}


def require_readable_region(reader, book, sheet, area, **settings):
    """Turn source value errors into coordinates without returning the source text."""
    try:
        return reader(book, sheet, area, **settings)
    except ValueError as exc:
        if str(exc).startswith('Invalid cell address:'):
            raise ValueError('sources[].range must use valid A1 or A1:C10 cell coordinates') from None
        issue = re.match(r'^(Missing formula cache|Excel error) at ([A-Z]{1,3}[1-9][0-9]{0,6})(?::|$)', str(exc))
        if issue is None:
            raise
        reason, ref = issue.groups()
        row, col = core.address(ref)
        raise ValueError(
            f'{reason} at sheet {diagnostic_name(sheet)}, row {row - 1}, col {col - 1} (0-based). '
            'Stop publication and verify the source value or report the gap to the user'
        ) from None


def require(condition, message):
    if not condition:
        raise ValueError(message)


def workflow_source_stages(plan, raw_names):
    """Resolve bounded derived-source dependencies, keeping original order when possible."""
    pending = {}
    for field, limit_message in (('lookups', 'At most 16 dimension lookups'), ('unions', 'At most 16 source unions')):
        specs = plan.get(field, [])
        require(isinstance(specs, list), f'{field} must be a JSON list of objects. Supply an array or omit {field}')
        require(len(specs) <= 16, f'{limit_message}. Reduce the number of {field}')
        for index, spec in enumerate(specs):
            path = f'{field}[{index}]'
            require(isinstance(spec, dict), f'{path} must be a JSON object')
            name = text_field(spec.get('id'), f'{path}.id')
            require(name not in raw_names and name not in pending, f'{path}.id must be unique across sources, lookups and unions')
            if field == 'lookups':
                left, right = spec.get('left'), spec.get('right')
                require(isinstance(left, str) and left, f'{path}.left must name a source or derived table')
                require(isinstance(right, str) and right in raw_names, f'{path}.right must name a raw dimension source')
                dependencies = [left]
            else:
                dependencies = spec.get('sources')
                require(isinstance(dependencies, list) and 2 <= len(dependencies) <= 16
                        and all(isinstance(item, str) and item for item in dependencies)
                        and len(set(dependencies)) == len(dependencies),
                        f'{path}.sources must name 2..16 distinct raw or derived sources')
            pending[name] = field, index, spec, dependencies
    available = set(raw_names)
    known = available | pending.keys()
    for field, index, _, dependencies in pending.values():
        require(all(item in known for item in dependencies), f'{field}[{index}] references an unknown source or stage ID')
    stages = []
    while pending:
        ready = next((name for name, stage in pending.items() if available.issuperset(stage[3])), None)
        require(ready is not None, 'Cyclic lookup/union dependencies. Remove self-references or dependencies that form a cycle')
        field, index, spec, _ = pending.pop(ready)
        stages.append((field, index, spec))
        available.add(ready)
    return stages


def membership(api, table, keys, unions):
    """Trace grouped rows back through any union inherited by a row-preserving lookup."""
    cols, _, rows, metadata = table
    union = unions.get(metadata.get('union_source'))
    side = {'rows': rows, 'indices': [cols.index(key) for key in keys]}
    index, _, _ = api.match.index_rows(side, 'never')
    result = []
    for key, records in index.items():
        group = {'key': [{'type': kind, 'value': value} for kind, value in key]}
        if union:
            group['source_rows'] = [union['row_sources'][row] for row, _ in records]
        else:
            group['physical_rows'] = [row for row, _ in records]
        result.append(group)
    return result


def fields(value, required, optional=()):
    require(
        isinstance(value, dict) and set(required) <= set(value)
        and not set(value) - set(required) - set(optional),
        'Expected fields: ' + ', '.join(required) + '; optional: ' + ', '.join(optional),
    )


def text_field(value, label):
    require(
        isinstance(value, str) and 0 < len(value.strip()) <= 1000,
        label + ' must be nonempty text within 1000 characters',
    )
    return value


def task_path(value, *, output=False):
    require(isinstance(value, str) and bool(value) and '\\' not in value and '\0' not in value, 'Invalid task path')
    if output:
        require(
            '/' not in value and ':' not in value and value not in ('.', '..'),
            'Output must be a filename only in the task working directory',
        )
    path = Path(value)
    require(
        not path.is_absolute() and '..' not in path.parts and bool(path.parts),
        'Use task-relative paths without parent traversal',
    )
    current = Path('.')
    for part in path.parts:
        current = current / part
        require(not current.is_symlink(), 'Symlink task paths are refused')
    require(path.parent.is_dir(), 'Task parent directory is missing')
    if output:
        require(not path.exists(), 'Output already exists; choose a new name')
    else:
        require(path.is_file(), 'Input must be an accessible regular file')
    return path


def snapshot(value):
    path = task_path(value)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(descriptor)
        require(
            stat.S_ISREG(before.st_mode) and before.st_size <= MAX_FILE_BYTES,
            'Input is not regular or exceeds 64 MiB',
        )
        with os.fdopen(descriptor, 'rb', closefd=False) as stream:
            raw = stream.read(before.st_size + 1)
        after = os.fstat(descriptor)
        require(
            len(raw) == before.st_size
            and (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
            == (after.st_size, after.st_mtime_ns, after.st_ctime_ns),
            'Input changed while reading',
        )
    finally:
        os.close(descriptor)
    return raw, hashlib.sha256(raw).hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'Duplicate JSON key: ' + diagnostic_name(key))
        result[key] = value
    return result


def read_request(stream):
    raw = stream.read(MAX_REQUEST_BYTES + 1)
    require(len(raw) <= MAX_REQUEST_BYTES, 'Request exceeds 2 MiB')

    def reject(value):
        raise ValueError('Nonfinite JSON value: ' + value)

    result = json.loads(raw, object_pairs_hook=unique_object, parse_float=Decimal, parse_constant=reject)
    pending = [(result, 0)]
    while pending:
        value, depth = pending.pop()
        require(depth <= 32, 'Request nesting exceeds 32')
        if isinstance(value, dict):
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)
    return result


def probe(directory):
    path = Path(directory) / ('workflow-probe-' + secrets.token_hex(16))
    task_path(path.as_posix(), output=True)
    created = False
    try:
        with path.open('xb') as stream:
            created = True
            stream.write(b'workflow-write-check')
        require(path.read_bytes() == b'workflow-write-check', 'Write probe readback failed')
    finally:
        if created:
            path.unlink()


def encode_plan(value):
    """Keep JSON-number filter/path selectors replayable without binary floats."""
    if isinstance(value, Decimal):
        require(value.is_finite(), 'Nonfinite plan number')
        return str(value)
    if isinstance(value, list):
        return '[' + ','.join(encode_plan(item) for item in value) + ']'
    if isinstance(value, dict):
        require(all(isinstance(key, str) for key in value), 'Plan object keys must be strings')
        return '{' + ','.join(
            json.dumps(key, ensure_ascii=False) + ':' + encode_plan(item)
            for key, item in value.items()
        ) + '}'
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def encode(value):
    if isinstance(value, dict) and value.get('schema_version') == SCHEMA:
        return encode_plan(value)
    if isinstance(value, dict) and 'plan' in value:
        return '{' + ','.join(
            json.dumps(key, ensure_ascii=False) + ':'
            + (encode_plan(item) if key == 'plan' else encode(item))
            for key, item in value.items()
        ) + '}'
    return json.dumps(value, ensure_ascii=False, allow_nan=False, default=str)


def bounded_result(result, limit=24000, *, max_bytes=None):
    """Bound stdout without pretending a projection is full computation evidence."""
    def fits(value):
        text = encode(value)
        return len(text) <= limit and (max_bytes is None or len(text.encode('utf-8')) + 1 <= max_bytes)

    if fits(result):
        return result
    original = len(encode(result))
    result = dict(result)
    if len(result.get('message', '')) > 4000:
        result['message_original_characters'] = len(result['message'])
        result['message'] = result['message'][:4000]
        result['message_truncated'] = True
    if 'files' in result:
        result['files'] = [{**file, 'sheets': [dict(sheet) for sheet in file['sheets']]} for file in result['files']]
        for file in result['files']:
            for sheet in file['sheets']:
                sheet['preview_omitted_due_to_budget'] = len(sheet.pop('preview', []))
            file['source_diagnostics_omitted_due_to_budget'] = True
            file.pop('source_coverage', None)
            file.pop('source_issues', None)
    else:
        for key in ('writes_preview', 'warnings_preview', 'checks_preview', 'diagnostics'):
            if key in result:
                result[key + '_omitted_due_to_budget'] = True
                result.pop(key)
    result['projection_truncated'] = True
    result['original_characters'] = original
    if fits(result):
        return result
    core_keys = (
        'schema_version', 'status', 'operation', 'verification', 'output', 'sha256', 'audit', 'audit_sha256',
        'output_written', 'audit_written', 'ai_notice', 'same_turn_edit_ready', 'delivery_incomplete',
        'delivery_batch_status', 'final_deliverables', 'cleanup', 'cleanup_complete',
        *ARCHIVE_RECEIPT_FIELDS, ARCHIVE_DIAGNOSTIC_FIELD,
        'write_count', 'warning_count', 'source_partial_count', 'verified_region_count', 'accepted_metadata_only', 'business_content_verified', 'format_preservation',
        'lookup_count', 'check_count', 'checks_failed', 'checks_unassessed',
        'complete_data_for_computation', 'error_type', 'check_kind', 'artifact_validation', 'task_writable',
    )
    compact = {key: result[key] for key in core_keys if key in result}
    next_step = 'Use the audit for full calculation provenance; inspect individual files/sheets for omitted source details'
    if (
        result.get('schema_version') == 'table_workflow_receipt_v1'
        and result.get('status') in ('validated', 'partial')
        and result.get('output_written') is True
        and result.get('audit_written') is False
        and 'audit' not in result
        and 'audit_sha256' not in result
        and isinstance(result.get('output'), str)
        and result.get('final_deliverables') == [result['output']]
        and result.get('delivery_incomplete') is False
        and result.get('delivery_batch_status') == 'complete'
        and result.get('cleanup_complete') is True
    ):
        next_step = 'Use read-only plan mode for calculation details. Inspect source files/sheets for omitted details.'
    compact.update(
        projection_truncated=True,
        original_characters=original,
        details_omitted_due_to_budget=True,
        next=next_step,
    )
    if 'message' in result:
        compact['message'] = result['message'][:1000]
        compact['message_truncated'] = True
    if 'delivery' in result and isinstance(result['delivery'], dict):
        compact['delivery'] = {
            'archive_status': result['delivery'].get('archive_status', 'unknown'),
            'archive_verified': result['delivery'].get('archive_verified'),
            'archive_attempted': result['delivery'].get('archive_attempted'),
            'archive_message': result['delivery'].get('archive_message'),
            'archive_user_notice': result['delivery'].get('archive_user_notice'),
            'temporary_residual_count': len(result['delivery'].get('temporary_residuals', [])),
            'details_omitted_due_to_budget': True,
        }
        if result['delivery'].get(ARCHIVE_DIAGNOSTIC_FIELD):
            compact['delivery'][ARCHIVE_DIAGNOSTIC_FIELD] = result['delivery'][ARCHIVE_DIAGNOSTIC_FIELD]
    if 'files' in result:
        compact['files'] = [
            {key: item[key] for key in ('path', 'sha256', 'source_status')}
            for item in result['files'][:3]
        ]
        compact['files_omitted_due_to_budget'] = max(0, len(result['files']) - 3)
    require(fits(compact), 'Core result identities exceed output budget')
    return compact


def write_read_result(result):
    text = encode(bounded_result(result, max_bytes=32768)) + '\n'
    if hasattr(sys.stdout, 'buffer'):
        sys.stdout.buffer.write(text.encode('utf-8'))
        sys.stdout.buffer.flush()
    else:
        sys.stdout.write(text)
        sys.stdout.flush()


class WorkflowBackend:
    """In-process XLSX and ET-JSON backend for declarative workflow execution."""

    def __init__(self):
        self.xlsx = core
        self.analysis = analysis
        self.headers = headers
        self.wps = wps_result
        self.match = match_mod
        self.math = math_ops
        self.formula = formula
        self.skill_name = public_name(Path(__file__).resolve().parents[1])

    def load_et_selection(self, path, raw, digest, request):
        """Validate one exact original region, independent of other uses of this workbook."""
        from xlsx_et_batch import _extract
        requests = [request]
        data = _extract(raw, path, requests)
        return self.wps.load_result_bytes(data, self.xlsx.address, for_workflow=True, expected_selection=(digest, requests))

    def load_et(self, path, raw):
        """Use the paired provider without ever publishing a temporary data file."""
        from xlsx_et_batch import _extract
        return self.wps.load_result_bytes(_extract(raw, path), self.xlsx.address, for_workflow=True)

    def load(self, path, raw):
        suffix = Path(path).suffix.lower()
        if suffix in ('.xlsx', '.xlsm'):
            return self.xlsx.Workbook.from_bytes(raw, path)
        if suffix == '.json':
            return self.wps.load_result_bytes(raw, self.xlsx.address, for_workflow=True)
        if suffix in ('.et', '.ett'):
            raise WorkflowError(
                'Direct .et/.ett parsing is not performed in ' + self.skill_name
                + '; export full read-only JSON via et_cli.py run <file.et> --profile full --output <temp.json> first',
                {'source_path': path, 'source_error_type': 'DirectETInputUnsupported'},
            )
        raise ValueError('Unsupported source format: ' + path)

    def metadata(self, path, raw):
        book = self.load(path, raw)
        native = self.is_native(book)
        return {
            'schema_version': 'workbook_metadata_v1',
            'sheet_names': list(book.cells),
            'native': native,
            'source_status': 'ok' if native else getattr(book, 'wps_source_status', 'ok'),
            'source_issues': [] if native else getattr(book, 'wps_issues', []),
            'source_coverage': {} if native else getattr(book, 'wps_source_coverage', {}),
            'input_schema': None if native else getattr(book, 'wps_input_schema', None),
        }

    def open_snapshot(self, raw, source):
        return self.xlsx.Workbook.from_bytes(raw, source)

    def is_native(self, book):
        return isinstance(book, self.xlsx.Workbook)

    def merges(self, book, name):
        if hasattr(book, 'wps_merges'):
            return [node['ref'] for node in book.wps_merges[name]]
        tree = self.xlsx.xml(book.parts[book.sheets[name]])
        return [node.get('ref') for node in tree.findall(self.xlsx.NS + 'mergeCells/' + self.xlsx.NS + 'mergeCell')]

    def target_headers(self, book, sheet, bounds, header_rows, read_cell):
        return self.headers.reconstruct(book, sheet, bounds, header_rows, read_cell)

    @staticmethod
    def lookup(left, right, config):
        return lookup_mod.lookup_regions(left, right, config)

    def addresses(self, refs):
        return [self.xlsx.address(ref) for ref in refs]

    def typed_values(self, cells):
        return [self.analysis.typed_value(cell) for cell in cells]

    def evaluate_bound(self, expression, sheet, bindings):
        def resolve(actual_sheet, ref):
            require(actual_sheet == sheet and ref in bindings, 'Formula reference outside declared bindings')
            return bindings[ref]
        return self.formula.evaluate(expression, sheet, resolve)

    def evaluate_many(self, expression, sheet, bindings):
        return [self.evaluate_bound(expression, sheet, item) for item in bindings]

    def select_rows(self, rows, excluded, filters):
        return [(number, row) for number, row in rows if number not in excluded and self.analysis.matches(row, filters)]

    @staticmethod
    def verify_preserved(original, candidate, writes, *, number_formats=None):
        return cli_mod.verify(original, candidate, writes, number_formats=number_formats)

    def assert_written(self, candidate, output):
        require(
            self.xlsx.Workbook.load(output).parts == candidate.parts,
            'Written package does not match validated package',
        )

    @staticmethod
    def skill_fingerprint():
        skill_md = Path(__file__).resolve().parents[1] / 'SKILL.md'
        if skill_md.is_file():
            return hashlib.sha256(skill_md.read_bytes()).hexdigest()
        return None
