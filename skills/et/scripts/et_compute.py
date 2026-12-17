"""ET worksheet adapter for the read-only calculation interface."""
from array import array
from contextlib import contextmanager
import struct
from collections import defaultdict

import controlled_cleanup
from et_content import summarize_source_context
from et_dependencies import dependency_status
from et_metric_quality import MetricQuality
from et_fields import field_coverage, required_columns
from et_table_data import bounds as table_bounds, extract_table, source_context, typed_cell
from wps_biff8_headers import address
from wps_biff8_records import simple_numeric_formula
from wps_biff8_values import number, rk_value
from wps_cfb import SIGNATURE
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
        cache_key = name, spec['sheet'], spec['range']
        if self.cached is None or self.cached[0] != cache_key:
            require(not recovery or optional_etree() is not None, '--recover-xml requires the optional lxml dependency')
            data, digest = snapshot(name, limit=MAX_FILE_BYTES)
            require(self.fingerprints.setdefault(name, digest) == digest, 'Workbook changed between source regions')
            token = RECOVERY.set(recovery)
            try:
                window = None
                if data.startswith(SIGNATURE):
                    window = BiffWindow(spec['sheet'], table_bounds(spec['range'], 'biff8_readonly_v1'), lazy=False)
                result = read_bytes(data, source=name, selected_sheet=spec['sheet'], _cell_window=window)
            finally:
                RECOVERY.reset(token)
            self.cached = cache_key, digest, result
        _, digest, result = self.cached
        require(spec.get('sha256', digest) == digest, 'ET source SHA-256 mismatch')
        require(result.get('status') in ('ok', 'partial'), 'ET parser refused source: ' + str(result.get('status')))
        table = extract_table(result, {'sheet': spec['sheet'], 'range': spec['range'],
                                       'header_rows': str(spec['header_rows']), 'formula_policy': 'cached'})
        sheet = next(item for item in result['sheets'] if item['name'] == spec['sheet'])
        required = required_columns(query, spec, table, self.audit.quality)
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
        return prepare_frame(table['header'], rows, spec, result.get('date_system'),
                             query=query if fact else None, gaps=self.audit.gaps, evidence=evidence), evidence


def _decode_formula_cache(payload):
    """Return a validated numeric formula cache without decoding its tokens."""
    if not simple_numeric_formula(payload, 0, len(payload)):
        return None, 'invalid_formula_record', True, None
    try:
        return number(payload[6:14]), None, True, payload[22:]
    except ValueError:
        return None, 'invalid_number', True, None


class BiffWindow:
    """Index fixed-layout BIFF8 records by row, without expanding MUL records into cell objects."""

    widths = {0x0203: 14, 0x027E: 10, 0x00FD: 10, 0x0201: 6}

    def __init__(self, name, bounds, *, lazy=True):
        self.book = None
        self.lazy = lazy
        self.name = name
        self.bounds = bounds
        self.rows = defaultdict(lambda: array('I'))
        self.data = b''
        self.wanted = bytearray()
        self.fixed_count = 0
        self.retained = 0
        self.strings = ()
        self.skipped = 0
        self.indexed = 0
        self.gaps = defaultdict(dict)

    def bind(self, records, limit):
        """Collect SST indices before decoding globals, conservatively covering all candidate sheets."""
        self.data = records.data
        self.fixed_count = records.fixed_count
        if self.book and self.book.biff_wanted is not None and self.book.biff_wanted[0] is records:
            self.wanted = self.book.biff_wanted[1]
            return
        self.wanted = bytearray(limit)
        top, left, bottom, right = self.bounds
        for offset in records.offsets:
            kind, length = struct.unpack_from('<HH', self.data, offset)
            if kind == 0x00FD and length == 10:
                row, col, _, index = struct.unpack_from('<HHHI', self.data, offset+4)
                if top <= row+1 <= bottom and left <= col+1 <= right and index < limit:
                    self.wanted[index] = 1
        if self.book:
            self.book.biff_wanted = (records, self.wanted)

    def defer(self, name, record, strings):
        """Leave malformed, formula, rich text and continuation records to the full decoder."""
        position, kind, payload = record
        if name != self.name or len(payload) < 6:
            return False
        if kind in (0x00BD, 0x00BE):
            width = 6 if kind == 0x00BD else 2
            last = struct.unpack_from('<H', payload, len(payload)-2)[0]
            row, first = struct.unpack_from('<HH', payload)
            if not (first < last < 256 and len(payload) == 6 + (last-first+1)*width):
                return False
        elif self.widths.get(kind) == len(payload):
            row, first = struct.unpack_from('<HH', payload)
            if first >= 256:
                return False
            last = first
        elif (kind == 0x0006 and self.lazy
              and simple_numeric_formula(payload, 0, len(payload))):
            row, first = struct.unpack_from('<HH', payload)
            last = first
        else:
            return False
        top, left, bottom, right = self.bounds
        if not top <= row+1 <= bottom or first >= right or last+1 < left:
            self.skipped += 1
            return True
        if not self.lazy:
            return False
        if kind == 0x00FD:
            index = struct.unpack_from('<I', payload, 6)[0]
            if index >= len(strings) or strings[index] is None:
                # A missing SST item is a value gap, never a valid blank in a total.
                return False
        self.rows[row+1].append(position)
        self.strings = strings
        self.indexed += 1
        return True

    def decode(self, kind, payload, offset):
        """Use the same exact binary-number decoders as the full BIFF8 reader."""
        if kind in (0x0201, 0x00BE):
            return None, None, False, None
        if kind == 0x0006:
            return _decode_formula_cache(payload)
        if kind == 0x00FD:
            index = struct.unpack_from('<I', payload, 6)[0]
            if index >= len(self.strings) or self.strings[index] is None:
                return None, 'invalid_shared_string', False, None
            return self.strings[index], None, False, None
        try:
            value = number(payload[6:]) if kind == 0x0203 else rk_value(payload[offset:offset+4])
        except ValueError:
            return None, 'invalid_number', False, None
        return value, None, False, None

    def iter_rows(self, sheet, *, capture=False):
        """Decode only requested coordinates, releasing each record list after use."""
        top, left, bottom, right = self.bounds
        retained = defaultdict(dict)
        for ref, source in sheet['cells'].items():
            row, col = address(ref)
            if top <= row <= bottom and left <= col <= right:
                cell = typed_cell(source, ref, 'cached')
                state = cell['analysis_state']
                formula = cell['formula']
                raw = source.get('formula')
                if capture and formula and isinstance(raw, dict) and not raw.get('flags_raw', 0) & 8:
                    formula = raw.get('formula_text') or True
                retained[row][col] = (cell['value'],
                                      None if state == 'usable' else state,
                                      formula, None)
        for row in sorted(self.rows.keys() | retained.keys() | self.gaps.keys()):
            cells = retained.pop(row, {})
            for position in self.rows.pop(row, ()):
                kind, size = struct.unpack_from('<HH', self.data, position)
                payload = self.data[position+4:position+4+size]
                first = struct.unpack_from('<H', payload, 2)[0]
                last = struct.unpack_from('<H', payload, size-2)[0] if kind in (0x00BD, 0x00BE) else first
                for col in range(max(left, first+1), min(right, last+1)+1):
                    value = self.decode(kind, payload, 6 + 6*(col-first-1))
                    if col in cells:
                        previous = cells[col]
                        if (value == (None, None, False, None)
                                or (type(previous[0]) is type(value[0])
                                    and previous == value)):
                            continue
                        if previous != (None, None, False, None):
                            value = (None, 'duplicate_cell_conflict',
                                     previous[2], previous[3])
                    cells[col] = value
            for column, reason in self.gaps.get(row, {}).items():
                if reason == 'missing_formula_cache' and cells.get(column, (None, None))[1] in ('missing_cache', 'missing_formula_cache'):
                    cells[column] = (None, reason, cells[column][2])
                    continue
                cells[column] = (None, reason, False)
            yield row, {col: value[:3] for col, value in cells.items()}


def _merge_ranges(sheet, bounds):
    top, left, bottom, right = bounds
    for merge in sheet.get('merges', []):
        first, last = merge.get('range', merge.get('ref', '')).split(':')
        start, low = address(first)
        end, high = address(last)
        if not (end < top or start > bottom or high < left or low > right):
            yield start, low, end, high


@contextmanager
def _binary_source(data, digest, spec, bounds):
    """Use the existing BIFF parser limits; never stream a truncated or unverifiable index."""
    from et_value_integrity import check_selection
    name = spec['sheet']
    if spec.get('_batch'):
        bounds = (1, 1, 65536, 256)
    from tabular_formula import STRICT
    capture = spec.get('formulas') in STRICT or spec.get('_trust')
    from tabular_units import is_business, format_code
    business = is_business(spec)
    window = BiffWindow(name, bounds, lazy=not (capture or business))
    window.book = spec.get('_book')
    result = read_bytes(data, source=spec['file'], selected_sheet=name, retain_metadata_payloads=False, _cell_window=window)
    grid = {'biff5_readonly_v1': 16384, 'biff8_readonly_v1': 65536}
    require(result.get('schema_version') in grid and result.get('status') in ('ok', 'partial'), 'Unreadable BIFF source')
    require(bounds[2] <= grid[result['schema_version']] and bounds[3] <= 256, 'Selection outside BIFF grid')
    matches = [sheet for sheet in result['sheets'] if sheet['name'] == name]
    require(len(matches) == 1, 'Missing or ambiguous BIFF worksheet')
    integrity = check_selection(result, matches[0], bounds)
    if integrity['status'] != 'complete':
        # Only parser-owned, fully located BIFF8 gaps can become individual unavailable operands.
        allowed = {'missing_formula_cache', 'sst_index_out_of_range_omitted', 'sst_index_unresolved_omitted'}
        entry = result.get('value_gap_index', {}).get(name, {})
        require(result['schema_version'] == 'biff8_readonly_v1' and not spec.get('_batch') and not entry.get('sheet_reasons')
                and set(integrity['reasons']) <= allowed, 'BIFF selection is incomplete: ' + str(integrity['reasons'][:4]))
        top, left, bottom, right = bounds
        remaining = 200000
        for reason, column, first, last in entry.get('intervals', []):
            if left <= column <= right:
                for row in range(max(first, top), min(last, bottom)+1):
                    remaining -= 1
                    require(remaining >= 0, 'BIFF gap coverage limit exceeded')
                    if column not in window.gaps[row] or reason != 'missing_formula_cache':
                        window.gaps[row][column] = reason
        require(window.gaps, 'BIFF gap index unavailable')
    evidence = dict(file=spec['file'], sha256=digest, sheet=name, range=spec['range'], coverage='selected_range_only',
                    source_status=result['status'], date_system=result['date_system'], input_mode='bounded_biff_index')
    if window.gaps and not capture:
        evidence['required_gap_policy'] = 'reject'
    if result['schema_version'] == 'biff8_readonly_v1':
        deferred_formulas = sum(
            struct.unpack_from('<H', window.data, position)[0] == 0x0006
            for positions in window.rows.values() for position in positions)
        evidence.update(biff_fixed_records=window.fixed_count, shared_strings_retained=window.retained,
                        biff_deferred_records=window.indexed, biff_skipped_records=window.skipped,
                        biff_deferred_formulas=deferred_formulas,
                        biff_materialized_cells=len(matches[0]['cells']))
    if spec.get('_batch'):
        from tabular_controls import Catalog
        catalog = Catalog()
        catalog.binary(matches[0])
        requested = catalog.requests(spec, evidence['date_system']).get(name)
        if requested:
            from copy import copy
            sample = copy(window)
            sample.rows = {row: window.rows[row] for row, _ in requested if row in window.rows}
            catalog.collect(name, requested, sample.iter_rows(matches[0], capture=True))
        evidence['_catalog'] = catalog
    if business:
        evidence['_formats'] = {address(ref): format_code(cell.get('number_format_id_raw'), cell.get('custom_format_raw'))
                                for ref, cell in matches[0]['cells'].items()}
    evidence['_merges'] = list(_merge_ranges(matches[0], bounds))
    yield window.iter_rows(matches[0], capture=bool(spec.get("_batch") or capture)), evidence


def stream_source(spec, bounds, *, probe=None):
    """Require the ET reader's own ZIP preflight and workbook content checks."""
    from tabular_package import worksheet_stream
    from wps_ooxml import fromstring
    from wps_ooxml_sheet import checked_package_kind, preflight_spreadsheet
    book = spec.get('_book')
    data, digest = book.snapshot(snapshot, spec, MAX_FILE_BYTES) if book else snapshot(spec['file'], limit=MAX_FILE_BYTES)
    require(spec.get('sha256', digest) == digest, 'ET source SHA-256 mismatch')
    if not data.startswith(b'PK'):
        if probe is not None:
            return _probe_binary(data, digest, spec, probe)
        return _binary_source(data, digest, spec, bounds)
    if book is None or book.package is None:
        preflight_spreadsheet(data)

    def validate(package):
        require(checked_package_kind(package) == 'spreadsheet', 'Streaming requires a spreadsheet')

    return worksheet_stream(data, digest, spec, bounds, fromstring, validate, probe=probe)


def main(argv):
    """Expose the common query CLI with ET format and recovery support."""
    sources = EtSources()
    return run_compute(sources.load, dependency_status, controlled_cleanup, argv, allow_recovery=True, pass_query=True, audit=sources.audit, stream_source=stream_source, probe=probe_source)


class ProbeWindow(BiffWindow):
    """Keep only sampled cells while counting later records by physical column."""

    def __init__(self, spec, extent):
        from tabular_probe import SAMPLE
        super().__init__(spec['sheet'], SAMPLE)
        self.extent = extent
        self.footer_indices = bytearray()

    def bind(self, records, limit):
        super().bind(records, limit)
        self.footer_indices = bytearray(limit)

    def note_shared(self, index, text):
        """Flag footer words during SST validation without retaining all text."""
        from tabular_probe import TOTAL
        if isinstance(text, str) and TOTAL.fullmatch(text.strip()):
            self.footer_indices[index] = 1

    def choose_sheet(self, bounds):
        """Resolve a single worksheet after the normal globals preflight."""
        self.extent.names = [item['name'] for item in bounds if item.get('substream_type', 'worksheet') == 'worksheet']
        require(self.extent.names, 'No BIFF8 worksheet')
        if self.name is None:
            self.name = self.extent.names[0]
        require(self.name in self.extent.names, 'Unknown BIFF8 sheet')
        return self.name

    def defer(self, name, record, strings):
        deferred = super().defer(name, record, strings)
        if deferred and record[1] not in (0x0201, 0x00BE):
            _, kind, payload = record
            row, first = struct.unpack_from('<HH', payload)
            last = struct.unpack_from('<H', payload, len(payload)-2)[0] if kind == 0x00BD else first
            if kind == 0x00FD:
                index = struct.unpack_from('<I', payload, 6)[0]
                if index < len(self.footer_indices) and self.footer_indices[index]:
                    self.extent.mark_footer(row+1, first+1)
            for col in range(first, last+1):
                self.extent.observe(row+1, col+1)
        return deferred


@contextmanager
def _probe_binary(data, digest, spec, probe):
    require(data.startswith(SIGNATURE), 'Probe requires BIFF8 or OOXML')
    window = ProbeWindow(spec, probe)
    result = read_bytes(data, source=spec['file'], selected_sheet=window.name, retain_metadata_payloads=False, _cell_window=window)
    require(result.get('schema_version') == 'biff8_readonly_v1' and result.get('status') in ('ok', 'partial'),
            'Cannot probe BIFF8 source: ' + str(result.get('status')))
    spec['sheet'] = window.name
    matches = [item for item in result['sheets'] if item['name'] == window.name]
    require(len(matches) == 1, 'Missing or ambiguous BIFF worksheet')
    sheet = matches[0]
    for ref, cell in sheet['cells'].items():
        if cell.get('value') is not None or cell.get('formula'):
            row, col = address(ref)
            probe.observe(row, col)
            probe.text_marker(row, col, cell.get('value'))
    yield window.iter_rows(sheet), dict(sha256=digest, input_mode='bounded_biff_index', source_status=result['status'],
                                        _merges=list(_merge_ranges(sheet, window.bounds)))


def probe_source(name, sheet):
    """Discover candidate headers and ranges using the provider's own preflight."""
    from tabular_probe import discover
    return discover(name, sheet, stream_source)
