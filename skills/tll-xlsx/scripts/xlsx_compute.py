"""Native XLSX/XLSM typed input adapter for the shared calculation interface."""
from collections import Counter
from decimal import Decimal

from _artifact_runtime import controlled_cleanup

from stdlib_xlsx import MAX_BYTES, NS, address, xml
from tabular_quality import MetricQuality, _condition_names, _source_names
from xlsx_scope import ScopeBook, gap_report, validate_package
from xlsx_headers import header_bounds
from xlsx_tabular import column_name
from xlsx_business_values import convert_business
from tabular_compute_query import column_names, labels, prepare_frame, require
from tabular_compute_result import main as run_compute, snapshot
from tl_pandas_tabular import check_tl_dependencies
from xlsx_analysis import region_from_book


def zero_masks(book):
    """Expose explicit style number-format codes without value coercion."""
    if 'xl/styles.xml' not in book.parts:
        return {}
    styles = xml(book.parts['xl/styles.xml'])
    formats = {item.get('numFmtId'): item.get('formatCode') for item in styles.findall(f'{NS}numFmts/{NS}numFmt')}
    return {str(index): formats.get(item.get('numFmtId'))
            for index, item in enumerate(styles.findall(f'{NS}cellXfs/{NS}xf'))
            if item.get('applyNumberFormat') != '0'}


BUSINESS_TYPES = {'yuan': 'decimal', 'percent': 'decimal', 'date_cn': 'date', 'period_cn': 'text', 'identifier': 'text'}
TOTALS = {'合计', '小计', '总计', '汇总', '本页小计', '本月合计', '本年累计'}


class NativeAudit(MetricQuality):
    """Resolve native source options before common validation."""

    def __init__(self):
        super().__init__()
        self.options = {}
        self.caches = set()
        self.active_caches = set()

    def configure(self, query):
        super().configure(query)
        keys = ('business_types', 'visible_only', 'exclude_totals', 'fill_merged')
        misplaced = set(keys).intersection(query)
        if misplaced:
            require(len(query['sources']) == 1, 'For multiple sources put '+str(sorted(misplaced))+' inside each applicable sources entry')
            source = query['sources'][query['from']]
            require(isinstance(source, dict) and not misplaced.intersection(source), 'Duplicate business option in query and source')
            for key in misplaced:
                source[key] = query.pop(key)
        for alias, spec in query['sources'].items():
            require(isinstance(spec, dict), 'Invalid XLSX source')
            options = {key: spec.pop(key) for key in keys if key in spec}
            self.options[alias] = options
            require(type(options.get('visible_only', False)) is bool, 'visible_only must be boolean')
            if spec.get('formulas') == 'calculate':
                options['calculate'] = True
                spec['formulas'] = 'cached'
            require(isinstance(options.get('business_types', {}), dict), 'business_types must be an object')
            for label, mode in options.get('business_types', {}).items():
                require(mode in BUSINESS_TYPES and label not in spec.get('types', {}), 'Unknown or conflicting business type')
                spec.setdefault('types', {})[label] = BUSINESS_TYPES[mode]

    def assess(self, query, rows, metrics, diagnostics, columns):
        """Only retained formula operands count towards the unverified cache gate."""
        super().assess(query, rows, metrics, diagnostics, columns)
        if not self.caches or any(join['source'] == query['from'] for join in query.get('lookups', [])):
            return
        fields = set(query.get('group_by', []))
        for axis in ('rows', 'columns'):
            fields.update(query.get('pivot', {}).get(axis, []))
        for names in self.quality.values():
            fields.update(names)
        shared = self._columns(fields)
        for row in rows:
            number = self.positions[id(row)]
            needed = shared.copy()
            for label, (_, field, condition, _) in metrics.items():
                needed.update(self._columns(_condition_names(query['aggregates'][label].get('where'))))
                if condition is None or condition(row):
                    needed.update(self._columns([field]))
            self.active_caches.update((number, col) for col in needed if (number, col) in self.caches)
        fact = diagnostics[query['from']]
        fact['formula_caches_used'] -= len(self.caches - self.active_caches)

    def select(self, query, rows, physical, predicate, diagnostics):
        unconditional = _condition_names(query.get('where'))
        unconditional.update(pair['left'] for lookup in query.get('lookups', []) for pair in lookup['on'])
        selected = super().select(query, rows, physical, predicate, diagnostics)
        always = self._columns(unconditional)
        self.active_caches.update(key for key in self.caches if key[1] in always)
        grouping = self._columns(query.get('group_by', []))
        known = [row for row in selected if not grouping.intersection(self.gaps.get(self.positions[id(row)], {}))]
        if len(known) != len(selected):
            self.base.add('unknown_group_key')
            self.report['business_quality'].update(group_unknown_rows=len(selected)-len(known), selected_rows=len(known))
            for row in selected:
                number = self.positions[id(row)]
                for col in grouping.intersection(self.gaps.get(number, {})):
                    if len(self.examples) < 4:
                        self.examples.append(col+str(number))
        summary = self.report['business_quality']
        if self.unknown:
            summary['filter_unknown_row_examples'] = sorted(self.unknown)[:8]
            summary['matched_row_examples'] = [self.positions[id(row)] for row in known[:8]]
        return known

    def finish(self, query, result):
        super().finish(query, result)
        if not self.unknown:
            return
        summary = result['business_quality']
        unknown = summary['filter_unknown_row_examples']
        matched = summary['matched_row_examples']
        summary['message'] += (f'筛选条件无法判断的行共 {len(self.unknown)} 行，行号示例 {unknown}，已排除。'
                               f'确认匹配的行号示例 {matched}。待核行数只取 filter_unknown_rows，不能用匹配行计数替代。')


def inherit_text(book, names, fields, first):
    """Only expand declared vertical text merges with an unambiguous anchor."""
    selected = labels(fields, names.values())
    columns = {col for col, label in names.items() if label in selected}
    inherited = {}
    if not columns:
        return inherited
    sheet = book.spec['sheet']
    for merge in book.wps_merges[sheet]:
        start, end = merge.get('ref').split(':')
        top, left = address(start)
        bottom, right = address(end)
        column = column_name(left)
        if bottom < first or top > book.bounds[2] or column not in columns:
            continue
        require(left == right and first <= top < bottom <= book.bounds[2], 'Select complete vertical text merge: '+start)
        anchor = book.cells[sheet].get(start, {})
        value = anchor.get('value')
        require(start not in book.gaps and isinstance(value, str) and value and anchor.get('formula') is None, 'Invalid text anchor: '+start)
        for row in range(top+1, bottom+1):
            ref = column+str(row)
            cell = book.cells[sheet].get(ref, {})
            require(ref not in inherited and ref not in book.gaps and cell.get('value') is None and cell.get('formula') is None, 'Merged data conflict: '+ref)
            inherited[ref] = value
    return inherited


def scan_rows(book, typed, names, options, masks, required, audit, *, fact):
    spec = book.spec
    sheet = book.cells[spec['sheet']]
    required = set(required)
    totals = options.get('exclude_totals')
    if 'exclude_totals' in options:
        require(totals in names.values(), 'Unknown subtotal label column')
    visible = options.get('visible_only', False)
    require(not visible or not (book.hidden_sheet or book.visibility_uncertain), 'Hidden worksheet or ambiguous hidden row')
    if visible:
        hidden = {column_name(col) for col in book.hidden_columns}
        require(not hidden.intersection(required) and all(names.get(col) != totals for col in hidden if col in names), 'Required column is hidden')
    inherited = inherit_text(book, names, options.get('fill_merged', []), typed[0][0] if typed else book.bounds[2]+1)
    counts = Counter()
    rows = []
    omitted = []
    affected = {}
    blocks = []
    for row, values in typed:
        if row in book.hidden:
            counts['hidden_rows'] += 1
            if visible:
                continue
        cells = []
        skip = False
        occupied = False
        for col, (_, value) in zip(names, values):
            label = names[col]
            ref = col+str(row)
            value = inherited.get(ref, value)
            occupied |= value is not None or ref in book.gaps
            if totals == label:
                require(ref not in book.gaps and sheet.get(ref, {}).get('formula') is None, 'Uncertain total label at '+ref)
                skip = isinstance(value, str) and value.strip() in TOTALS
            cells.append((value, masks.get(sheet.get(ref, {}).get('style'))))
        if skip:
            counts['excluded_total_rows'] += 1
            if len(omitted) < 16:
                omitted.append(row)
            continue
        if occupied:
            if blocks and blocks[-1][1] == row-1:
                blocks[-1][1] = row
            else:
                blocks.append([row, row])
        for index, col in enumerate(names):
            ref = col+str(row)
            value, mask = cells[index]
            cell = sheet.get(ref, {})
            if cell.get('formula') is not None and col in required:
                require(spec.get('formulas') != 'reject', 'Formula rejected at '+ref)
            if ref in book.gaps:
                value = None
                if fact:
                    audit.gaps[row][col] = book.gaps[ref]
                    audit.states[row, col] = book.gaps[ref]
                if col in required:
                    affected[ref] = book.gaps[ref]
            elif cell.get('formula') is not None and col in required:
                counts['formula_operands'] += 1
                if fact and not options.get('calculate'):
                    audit.caches.add((row, col))
            mode = options.get('business_types', {}).get(names[col])
            if mode and value is not None and not (mode == 'date_cn' and isinstance(value, Decimal)):
                try:
                    if mode == 'identifier' and isinstance(value, Decimal):
                        require(not book.warnings.get('styles_unreadable'), 'Numeric identifier style is unknown')
                    value = convert_business(value, mode, mask if mode == 'identifier' and isinstance(value, Decimal) else None)
                except ValueError as exc:
                    raise ValueError('Business type failed at '+ref+': '+str(exc)) from exc
            cells[index] = value, mask
        rows.append((row, cells))
    summary = dict(counts, inherited_cells=len(inherited), excluded_total_examples=omitted,
                   nonempty_row_blocks=blocks[:16], block_count=len(blocks), visible_only=visible)
    return rows, affected, summary


class XlsxSources:
    """Reuse immutable bytes, with independent scope evidence for every selection."""

    def __init__(self):
        self.cached = None
        self.fingerprints = {}
        self.audit = NativeAudit()

    def load(self, spec, _recovery, query):
        name = spec['file']
        alias = next(key for key, value in query['sources'].items() if value is spec)
        options = self.audit.options[alias]
        fact = alias == query['from']
        if self.cached is None or self.cached[0] != name:
            raw, digest = snapshot(name, limit=MAX_BYTES)
            require(self.fingerprints.setdefault(name, digest) == digest, 'Workbook changed between source regions')
            self.cached = name, digest, raw
        _, digest, raw = self.cached
        require(spec.get('sha256', digest) == digest, 'XLSX source SHA-256 mismatch')
        book = ScopeBook.read(raw, spec)
        sheet = book.cells[spec['sheet']]
        recalculated = book.recalculate() if options.get('calculate') else 0
        start, end = header_bounds(str(spec['header_rows']), book.bounds[0], book.bounds[2])
        for ref in book.gaps:
            require(not start <= address(ref)[0] <= end, 'Uncertain header at '+ref)
        _, _, typed, meta = region_from_book(book, spec['sheet'], spec['range'], header_rows=str(spec['header_rows']), formulas='cached', allow_unavailable=True)
        names = column_names(meta['header_schema'])
        if fact:
            self.audit.names = names
            self.audit.dependencies = {label: {col} for col, label in names.items()}
        fields = _source_names(query, alias)
        if alias == query['from'] and any(lookup['source'] == alias for lookup in query.get('lookups', [])):
            require(not book.gaps, 'Self lookup requires a complete source')
        if fact:
            for key in ('business_key', 'required_fields'):
                fields.update(self.audit.quality.get(key, []))
        required = [col for col, label in names.items() if label in fields]
        try:
            masks = zero_masks(book)
        except ValueError as exc:
            if not str(exc).startswith('Invalid XML'):
                raise
            masks = {}
            book.warnings['styles_unreadable'] += 1
        rows, affected, summary = scan_rows(book, typed, names, options, masks, required, self.audit, fact=fact)
        header_formulas = sum(1 for ref, cell in sheet.items() if cell.get('formula') is not None and start <= address(ref)[0] <= end)
        require(not header_formulas or spec.get('formulas') != 'reject', 'Formula rejected in headers')
        caches = 0 if options.get('calculate') else summary.get('formula_operands', 0) + header_formulas
        incomplete = bool(affected)
        if not fact:
            require(not incomplete, 'Uncertain lookup source: '+alias+' '+str(list(affected)[:4]))
        examples = []
        for ref, reason in book.gaps.items():
            row, col = address(ref)
            letter = column_name(col)
            examples.append({'cell': ref, 'row': row, 'field': names[letter][:80], 'reason': reason,
                             'in_required_columns': letter in required})
            if len(examples) == 8:
                break
        report = {'gap_examples': examples, 'formula_caches_in_range': meta['unverified_formula_caches'] if not options.get('calculate') else 0,
                  'warnings': dict(book.warnings), 'gaps': gap_report(book.gaps), 'unchecked_sheet_count': len(book.sheets)-1,
                  'scope': 'selected cells only', 'rows': summary, 'sheet_hidden': book.hidden_sheet,
                  'saved_filter_present': book.filter_present, 'business_types': options.get('business_types', {}),
                  'ignored_objects': 'drawings, charts, themes and non-cell parts not evaluated'}
        evidence = {'status': 'partial' if incomplete else 'ok', 'partial': incomplete, 'file': name,
                    'sha256': digest, 'sheet': spec['sheet'], 'range': spec['range'],
                    'range_status': 'partial' if book.gaps else 'ok',
                    'date_system': meta['date_system'], 'formula_caches_used': caches,
                    'formula_cache_basis': 'recalculated within selection' if options.get('calculate') else 'stored; freshness unverified',
                    'recalculated_formula_cells': recalculated, 'unavailable': dict(Counter(affected.values())),
                    'field_integrity': {'required_columns': required, 'status': 'unverified' if incomplete else 'complete'},
                    'recovery_summary': report}
        return prepare_frame(meta['header_schema'], rows, spec, meta['date_system']), evidence


def stream_source(spec, bounds):
    """Use the native archive limits while omitting unrelated worksheet payloads."""
    from pathlib import Path
    from tabular_package import worksheet_stream
    require(Path(spec['file']).suffix.lower() in ('.xlsx', '.xlsm'), 'Expected native XLSX/XLSM')
    data, digest = snapshot(spec['file'], limit=MAX_BYTES)
    return worksheet_stream(data, digest, spec, bounds, xml, validate_package)


def main(argv):
    sources = XlsxSources()
    return run_compute(sources.load, check_tl_dependencies, controlled_cleanup, argv, pass_query=True, audit=sources.audit, stream_source=stream_source)
