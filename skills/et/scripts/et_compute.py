"""ET worksheet adapter for the read-only calculation interface."""
import controlled_cleanup
from et_content import summarize_source_context
from et_dependencies import dependency_status
from et_table_data import extract_table, source_context
from read_et import read_bytes
from tabular_compute_query import prepare_frame, require
from tabular_compute_result import main as run_compute, snapshot
from wps_access import MAX_FILE_BYTES
from wps_ooxml_lxml import RECOVERY, optional_etree


class EtSources:
    """Reuse the last parsed immutable workbook for neighboring sheet specifications."""

    def __init__(self):
        self.cached = None
        self.fingerprints = {}

    def load(self, spec, recovery):
        """Read declared cells and carry through ET coverage and cache state."""
        name = spec['file']
        if self.cached is None or self.cached[0] != name:
            require(not recovery or optional_etree() is not None, '--recover-xml requires the optional lxml dependency')
            data, digest = snapshot(name, limit=MAX_FILE_BYTES)
            require(self.fingerprints.setdefault(name, digest) == digest, 'Workbook changed between source regions')
            token = RECOVERY.set(recovery)
            try:
                result = read_bytes(data, source=name)
            finally:
                RECOVERY.reset(token)
            self.cached = name, digest, result
        _, digest, result = self.cached
        require(spec.get('sha256', digest) == digest, 'ET source SHA-256 mismatch')
        require(result.get('status') in ('ok', 'partial'), 'ET parser refused source: ' + str(result.get('status')))
        table = extract_table(result, {'sheet': spec['sheet'], 'range': spec['range'],
                                       'header_rows': str(spec['header_rows']), 'formula_policy': 'cached'})
        sheet = next(item for item in result['sheets'] if item['name'] == spec['sheet'])
        cached = 0
        rows = []
        for row in table['rows']:
            cells = []
            for cell in row['cells'].values():
                if cell['formula']:
                    require(spec.get('formulas', 'cached') == 'cached', 'Formula rejected at ' + cell['coordinate'])
                    cached += cell['analysis_state'] == 'usable'
                value = cell['value'] if cell['analysis_state'] == 'usable' else None
                hint = sheet['cells'].get(cell['coordinate'], {}).get('custom_format_raw')
                cells.append((value, hint))
            rows.append((row['source_row'], cells))
        evidence = summarize_source_context(source_context(result))
        unavailable = {state: count for state, count in table['state_counts'].items()
                       if state != 'formula_cache_used' and count}
        recovered = any(issue.get('code') == 'worksheet_xml_recovered_partial'
                        for issue in result.get('issues', []) if isinstance(issue, dict))
        values_complete = (result.get('cell_value_coverage') == 'complete_within_declared_sheets'
                           and result.get('omissions_affect_cell_values') is False)
        source_incomplete = (result['status'] == 'partial'
                             and (not values_complete or (recovery and result.get('issues_truncated'))))
        evidence.update(source_status=result['status'],
                        status='partial' if source_incomplete or recovered or unavailable or table['merge_issues'] else 'ok')
        evidence.update(file=name, sha256=digest, sheet=spec['sheet'], range=spec['range'],
                        formula_caches_used=cached, formula_cache_basis='stored; freshness unverified',
                        unavailable=unavailable, merge_issues=table['merge_issues'])
        return prepare_frame(table['header'], rows, spec, result.get('date_system')), evidence


def main(argv):
    """Expose the common query CLI with ET format and recovery support."""
    return run_compute(EtSources().load, dependency_status, controlled_cleanup, argv, allow_recovery=True)
