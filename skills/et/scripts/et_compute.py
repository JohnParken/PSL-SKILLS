"""ET worksheet adapter for the read-only calculation interface."""
from contextlib import contextmanager

import controlled_cleanup
from et_content import summarize_source_context
from et_dependencies import dependency_status
from et_metric_quality import MetricQuality
from et_fields import field_coverage, required_columns
from et_table_data import extract_table, source_context
from read_et import read_bytes
from tabular_compute_query import prepare_frame, require
from tabular_compute_result import main as run_compute, snapshot
from wps_access import MAX_FILE_BYTES
from wps_ooxml_lxml import RECOVERY, optional_etree


class EtSources:
    """Reuse the last parsed immutable workbook for neighboring sheet specifications."""

    def __init__(self):
        self.audit = MetricQuality()
        self.cached = None
        self.fingerprints = {}

    def load(self, spec, recovery, query=None):
        """Read declared cells and carry through ET coverage and cache state."""
        name = spec['file']
        if self.cached is None or self.cached[0] != (name, spec['sheet']):
            require(not recovery or optional_etree() is not None, '--recover-xml requires the optional lxml dependency')
            data, digest = snapshot(name, limit=MAX_FILE_BYTES)
            require(self.fingerprints.setdefault(name, digest) == digest, 'Workbook changed between source regions')
            token = RECOVERY.set(recovery)
            try:
                result = read_bytes(data, source=name, selected_sheet=spec['sheet'])
            finally:
                RECOVERY.reset(token)
            self.cached = (name, spec['sheet']), digest, result
        _, digest, result = self.cached
        require(spec.get('sha256', digest) == digest, 'ET source SHA-256 mismatch')
        require(result.get('status') in ('ok', 'partial'), 'ET parser refused source: ' + str(result.get('status')))
        table = extract_table(result, {'sheet': spec['sheet'], 'range': spec['range'],
                                       'header_rows': str(spec['header_rows']), 'formula_policy': 'cached'})
        sheet = next(item for item in result['sheets'] if item['name'] == spec['sheet'])
        required = required_columns(query, spec, table)
        fields, unavailable = field_coverage(result, sheet, table, spec, required)
        fact = query and spec is query['sources'][query['from']]
        if fact:
            self.audit.capture(result, sheet, table, spec, recovery)
        cached = 0
        rows = []
        for row in table['rows']:
            cells = []
            for column, cell in row['cells'].items():
                if cell['formula']:
                    require(column not in required or spec.get('formulas', 'cached') == 'cached', 'Formula rejected at ' + cell['coordinate'])
                    cached += column in required and cell['analysis_state'] == 'usable'
                value = cell['value'] if cell['analysis_state'] == 'usable' else None
                if fact and column in self.audit.gaps.get(row['source_row'], {}):
                    # Preserve conflicting candidates in the reader, never allocate a disputed amount.
                    value = None
                hint = sheet['cells'].get(cell['coordinate'], {}).get('custom_format_raw')
                cells.append((value, hint))
            rows.append((row['source_row'], cells))
        evidence = summarize_source_context(source_context(result))
        integrity = table['range_integrity']
        source_incomplete = fields['status'] != 'complete' or (recovery and result.get('issues_truncated'))
        incomplete = bool(source_incomplete or unavailable or table['merge_issues'])
        evidence.update(source_status=result['status'], source_partial=result['status'] == 'partial',
                        range_integrity=integrity, field_integrity=fields, partial=incomplete, status='partial' if incomplete else 'ok')
        if 'recovery_summary' in evidence:
            if incomplete:
                message = '统计涉及未核实的数据，请核对缺口位置、公式缓存或合并区域。'
            elif evidence.get('omissions_affect_cell_values'):
                message = '缺口在本次统计所用字段或范围之外。结果仅适用于本次查询。'
            else:
                message = '已核对本次统计使用的保存值，原件仍有恢复记录。'
            evidence['recovery_summary'] = dict(evidence['recovery_summary'], calculation_message=message)
        evidence.update(file=name, sha256=digest, sheet=spec['sheet'], range=spec['range'],
                        formula_caches_used=cached, formula_cache_basis='stored; freshness unverified',
                        unavailable=unavailable, merge_issues=table['merge_issues'])
        return prepare_frame(table['header'], rows, spec, result.get('date_system')), evidence


def _binary_rows(sheet, bounds):
    """Expand only one sparse row at a time from a bounded BIFF saved-value index."""
    from et_table_data import typed_cell
    from wps_biff8_headers import address, column_name
    top, left, bottom, right = bounds
    for merge in sheet.get('merges', []):
        first, last = merge.get('range', merge.get('ref', '')).split(':')
        start, low = address(first)
        end, high = address(last)
        require(end < top or start > bottom or high < left or low > right, 'Streaming does not support merged ranges')
    columns = [(i, column_name(i)) for i in range(left, right+1)]
    for number in range(top, bottom+1):
        cells = {}
        for index, letter in columns:
            ref = letter + str(number)
            if ref in sheet['cells']:
                cell = typed_cell(sheet['cells'][ref], ref, 'cached')
                state = cell['analysis_state']
                cells[index] = cell['value'], None if state == 'usable' else state, cell['formula']
        if cells:
            yield number, cells


@contextmanager
def _binary_source(data, digest, spec, bounds):
    """Use the existing BIFF parser limits; never stream a truncated or unverifiable index."""
    from et_value_integrity import check_selection
    name = spec['sheet']
    result = read_bytes(data, source=spec['file'], selected_sheet=name, retain_metadata_payloads=False)
    grid = {'biff5_readonly_v1': 16384, 'biff8_readonly_v1': 65536}
    require(result.get('schema_version') in grid and result.get('status') in ('ok', 'partial'), 'Unreadable BIFF source')
    require(bounds[2] <= grid[result['schema_version']] and bounds[3] <= 256, 'Selection outside BIFF grid')
    matches = [sheet for sheet in result['sheets'] if sheet['name'] == name]
    require(len(matches) == 1, 'Missing or ambiguous BIFF worksheet')
    integrity = check_selection(result, matches[0], bounds)
    require(integrity['status'] == 'complete', 'BIFF selection is incomplete: ' + str(integrity['reasons'][:4]))
    evidence = dict(file=spec['file'], sha256=digest, sheet=name, range=spec['range'], coverage='selected_range_only',
                    source_status=result['status'], date_system=result['date_system'], input_mode='bounded_biff_index')
    yield _binary_rows(matches[0], bounds), evidence


def stream_source(spec, bounds):
    """Require the ET reader's own ZIP preflight and workbook content checks."""
    from tabular_package import worksheet_stream
    from wps_ooxml import check_archive, fromstring
    from wps_ooxml_sheet import package_kind
    data, digest = snapshot(spec['file'], limit=MAX_FILE_BYTES)
    require(spec.get('sha256', digest) == digest, 'ET source SHA-256 mismatch')
    if not data.startswith(b'PK'):
        return _binary_source(data, digest, spec, bounds)
    require(package_kind(data) == 'spreadsheet', 'Streaming requires a spreadsheet')
    return worksheet_stream(data, digest, spec, bounds, fromstring, check_archive)


def main(argv):
    """Expose the common query CLI with ET format and recovery support."""
    sources = EtSources()
    return run_compute(sources.load, dependency_status, controlled_cleanup, argv, allow_recovery=True, pass_query=True, audit=sources.audit, stream_source=stream_source)
