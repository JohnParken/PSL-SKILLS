# SPDX-License-Identifier: MIT
"""Evidence for selecting a spreadsheet operation and checking its results."""
from decimal import Decimal
import re

from tabular_compute_query import fields, require
from tabular_sheet_rows import _range_reference
from tabular_stream import _letter

MEASURE = re.compile('金额|余额|数量|单价|成本|发生额|支出额|收入额|笔数|户数')
STOP = re.compile('合计|小计|总计|汇总|^注[:：]|^说明|^备注')
EMPTY = (None, None, False)


class SelectionError(ValueError):
    """Preserve failure semantics alongside bounded, non-executable advice."""

    def __init__(self, message, details):
        super().__init__(message)
        self.diagnostics = details


def _label(cells, column):
    value, reason, formula = cells.get(column, EMPTY)
    return value.strip() if isinstance(value, str) and not reason and not formula else ''


def _ref(area):
    top, left, bottom, right = area
    return f'{_letter(left)}{top}:{_letter(right)}{bottom}'


def _intersects(area, top, left, bottom, right):
    return area[0] <= bottom and area[2] >= top and area[1] <= right and area[3] >= left


def _block(rows, first, col, bottom, merges):
    names = [_label(rows[first], index) for index in (col, col+1)]
    if not all(names) or names[0] == names[1] or not MEASURE.search(names[1]) or any(STOP.search(name) for name in names):
        return None
    end = first
    for number in range(first+1, bottom+1):
        cells = rows.get(number, {})
        label = _label(cells, col)
        value, reason, formula = cells.get(col+1, EMPTY)
        if reason or formula or cells.get(col, EMPTY)[1] or cells.get(col, EMPTY)[2]:
            return None
        if not label or STOP.search(label):
            return None
        if _label(cells, col+1) == names[1]:
            if label == names[0]:
                return None
            break
        if not label or not isinstance(value, (Decimal, int)) or isinstance(value, bool):
            return None
        end = number
    # Require an observed boundary. Neither the end of a sample nor the edge
    # of an invalid user selection constitutes evidence of a table end.
    if end == first or end == bottom or any(_intersects(area, first, col, end, col+1) for area in merges):
        return None
    return dict(range=_ref((first, col, end, col+1)), header_rows=first, columns=[name[:64] for name in names],
                boundary_row=end+1, evidence='label_and_numeric_run', confirmation_required=True)


def blocks(rows, merges, bounds, header=None):
    """Find small unmerged label/measure blocks within a larger report."""
    top, left, bottom, right = bounds
    found = []
    attempts = 0
    for first, cells in rows.items():
        if not top <= first < bottom or (header is not None and first != header):
            continue
        for col in sorted(cells):
            if not left <= col < right or not MEASURE.search(_label(cells, col+1)):
                continue
            attempts += 1
            if attempts > 64 or len(found) == 4:
                return found
            candidate = _block(rows, first, col, bottom, merges)
            if candidate:
                found.append(candidate)
    return found


def selection_error(message, spec, bounds, rows, merges, meta):
    """Suggest only an observed subrange of the failed request. Never retry it."""
    first, last = meta['header_rows']
    invalid = [area for area in merges if area[2] >= first and
               (area[0] < first or area[1] < bounds[1] or area[2] > bounds[2] or area[3] > bounds[3] or area[0] <= last < area[2])]
    reason = 'clipped_merge' if message.startswith('Clipped') else 'merge_crosses_header'
    choices = blocks(rows, merges, bounds, first) if first == last else []
    right = bounds[3]
    excluded = []
    while not choices and first == last and right > bounds[1] and invalid:
        if _label(rows.get(first, {}), right) not in ('备注', '说明', '附注', '备注说明'):
            break
        if any(low < right <= high and end >= first for _, low, end, high in merges):
            break
        excluded.insert(0, _letter(right))
        if all(right <= low == high <= bounds[3] and last < start <= bounds[2] < end for start, low, end, high in invalid):
            choices.append(dict(range=_ref((*bounds[:3], right-1)), header_rows=first, excluded_note_columns=excluded,
                                evidence='trailing_note_crosses_boundary', confirmation_required=True))
            if len(excluded) == 1:
                choices[0]['excluded_note_column'] = excluded[0]
        right -= 1
    info = dict(reason_code=reason, requested_range=spec['range'], sheet=spec['sheet'], sha256=meta['sha256'],
                conflicting_merges=[_ref(area) for area in invalid[:6]], conflict_count=len(invalid),
                candidates=choices, confirmation_required=True, safe_for_automatic_handoff=False)
    if len(choices) == 1:
        info.update(suggested_range=choices[0]['range'], suggested_header_rows=first)
    info['next_step'] = 'confirm_fields_and_boundary' if choices else 'inspect_merges_in_ordinary_read'
    return SelectionError(message, info)


def recommend(report, intent, selection, explicit_sheet):
    """Route a declared intent. No generated commands or filenames are executed."""
    area = _range_reference(selection, allow_single=True) if selection else None
    route = dict(intent=intent, confirmation_required=True, safe_for_automatic_handoff=False)
    if not explicit_sheet and report['sheet_count'] > 1:
        route.update(entry='ordinary_summary', reason='choose_sheet')
    elif intent == 'content':
        route.update(entry='ordinary_range' if area else 'ordinary_read', reason='include_saved_notes')
    elif area:
        top, left, bottom, right = area
        count = (bottom-top+1)*(right-left+1)
        if intent == 'statistics':
            if right-left >= 256 or count > 16000000 or top == bottom:
                route.update(entry='regions', reason='recheck_selection')
            elif count > 200000:
                route.update(entry='compute', reason='confirm_large_selection', streaming_recommended=True)
            else:
                route.update(entry='business', reason='check_headers_and_units')
        elif intent == 'trust':
            route.update(entry='trust' if count <= 200000 and right-left < 256 else 'split_range', reason='check_operands')
        else:
            route.update(entry='preview' if count <= 256 else 'ordinary_range', reason='inspect_cells')
        route['range'] = _ref(area)
    elif intent == 'statistics' and (report.get('detail_blocks') or len(report['candidates']) == 1):
        route.update(entry='business', reason='confirm_candidate')
        choices = report.get('detail_blocks') or report['candidates']
        if len(choices) == 1:
            candidate = choices[0]
            route.update(candidate_range=candidate['range'], header_rows=candidate['header_rows'])
            if candidate.get('excluded_merged_note_columns'):
                route['excluded_note_columns'] = candidate['excluded_merged_note_columns']
    else:
        route.update(entry='regions', reason='locate_table')
    if intent == 'statistics' and any(candidate.get('possible_total_rows_in_sample') for candidate in report['candidates']):
        route['check_total_labels_across_columns'] = True
    report['recommendation'] = route


def expectations(query):
    """Remove the optional review-only controls before validating the standard query."""
    require(isinstance(query, dict), 'Expected calculation query')
    expected = query.pop('verification', {})
    fields(expected, (), ('matched_rows', 'control_totals', 'equations', 'detail_rows'))
    if 'detail_rows' in expected:
        quality = query.get('quality')
        require(isinstance(quality, dict) and quality.get('required_fields'), 'detail_rows requires quality.required_fields')
        require(type(expected['detail_rows']) is int and expected['detail_rows'] >= 0, 'Invalid expected detail_rows')
    if 'matched_rows' in expected:
        require(type(expected['matched_rows']) is int and expected['matched_rows'] >= 0, 'Invalid expected matched_rows')
    totals = expected.get('control_totals', {})
    metrics = query.get('aggregates')
    require(isinstance(metrics, dict) and 1 <= len(metrics) <= 16 and isinstance(totals, dict), 'Review requires 1 to 16 metrics')
    derived = query.get('derived', {})
    require(isinstance(derived, dict) and len(derived)+len(metrics) <= 16, 'Review supports at most 16 metrics including derived')
    for name, value in totals.items():
        metric = metrics.get(name)
        require(isinstance(metric, dict) and metric.get('op') in ('sum', 'count'), 'Expected totals require a sum or count metric')
        require(type(value) in (str, int, Decimal) and len(str(value)) <= 128 and Decimal(value).is_finite(), 'Invalid control total')
    equations = expected.get('equations', [])
    require(isinstance(equations, list) and len(equations) <= 8, 'Expected up to eight equations')
    for equation in equations:
        fields(equation, ('total', 'parts'), ())
        parts = equation['parts']
        require(isinstance(parts, list) and 2 <= len(parts) < 16, 'Expected two to fifteen parts')
        names = [equation['total'], *parts]
        require(all(isinstance(name, str) and isinstance(metrics.get(name), dict) and metrics[name].get('op') == 'sum' for name in names)
                and len(set(names)) == len(names), 'Equation requires distinct sum metrics')
    return expected


def _key_check(query, result, quality):
    keys = quality.get('key_fields', [])
    if not keys:
        return 'not_requested'
    if quality.get('filter_unknown_rows') or quality.get('group_unknown_rows'):
        return 'incomplete'
    if quality.get('key_unknown_rows') or quality.get('key_blank_rows'):
        return 'incomplete'
    if len(keys) == 1 and not query.get('group_by') and len(result.get('groups', [])) == 1:
        for name, metric in query['aggregates'].items():
            if metric.get('op') == 'count_distinct' and metric.get('column') == keys[0] and 'where' not in metric:
                if result['metric_integrity'][name]['status'] != 'complete':
                    return 'incomplete'
                count = result['groups'][0]['values'][name]['raw']
                return 'unique_in_selection' if count == result['matched_rows'] else 'duplicate_in_selection'
    return 'uniqueness_unverified'


def _unit_evidence(query, metric, evidence):
    from tabular_units import ANNOTATION
    if metric.get('op') not in ('sum', 'min', 'max', 'avg', 'mean', 'average'):
        return None
    field = metric.get('column')
    source = query['sources'][query['from']]
    policy = source.get('types', {}).get(field)
    if isinstance(policy, dict) and policy.get('type') == 'amount':
        confirmed = evidence['status'] == 'complete' and evidence.get('valid_rows')
        return dict(unit=policy['target_unit'] if confirmed else None, basis='conversion_target' if confirmed else 'unverified')
    if isinstance(field, str) and len(query['sources']) == 1 and not source.get('columns'):
        match = ANNOTATION.search(field)
        if match and match.end() == len(field) and not re.search(r'[()（）/／:：]', field[:match.start()]):
            return dict(unit=match[1], basis='field_annotation', review_required=True)
    return dict(unit=None, basis='not_declared', review_required=True)


class SummaryRows:
    """Observe selected rows once before grouping, including groups outside the output page."""

    def __init__(self, query):
        self.operands = {metric['column'] for metric in query['aggregates'].values()
                         if isinstance(metric, dict) and isinstance(metric.get('column'), str) and 'where' not in metric and metric.get('op') != 'count_distinct'}
        self.counts = dict(candidate=0, possible_summary=0, repeated_header=0, possible_note=0, blank=0, missing_fields=0, unknown=0)
        self.samples = []
        self.group_fields = set()
        self.examples = []
        self.checked = 0
        self.hits = 0

    def classify(self, row, audit, hits, required, letters):
        """Use only selected-row evidence. Missing is distinct from known blank or zero."""
        number = audit.positions[id(row)]
        texts = [value.strip() for value in row.values() if isinstance(value, str) and value.strip()]
        absent = [key for key in required if row[key] is None or isinstance(row[key], str) and not row[key].strip()]
        if letters.intersection(audit.gaps.get(number, {})):
            kind = 'unknown'
        elif hits:
            kind = 'possible_summary'
        elif sum(isinstance(value, str) and value.strip() == key for key, value in row.items()) >= 2:
            kind = 'repeated_header'
        elif not texts and all(value is None or isinstance(value, str) for value in row.values()):
            kind = 'blank'
        elif (absent or not required) and any(re.match(r'^(?:(?:备注|说明|注|附注|注释|注意事项|报价日期|联系人)\s*[:：]|(?:报价单位|投标人|经办人|填报人|审核人|制表人)(?:盖章|签字|签章|\s*[:：])|综合报价[（(]元[）)])', text) for text in texts):
            kind = 'possible_note'
        elif absent:
            kind = 'missing_fields'
        else:
            kind = 'candidate'
        self.counts[kind] += 1
        if kind != 'candidate' and len(self.samples) < 8:
            self.samples.append(dict(row=number, reason=kind, missing_fields=[key[:48] for key in absent[:3]]))

    def detail(self, quality, expected):
        declared = bool(quality.get('required_fields'))
        candidates = self.counts['candidate']
        uncertain = bool(self.counts['unknown'] or quality.get('filter_unknown_rows') or quality.get('group_unknown_rows'))
        report = dict(basis='required_fields' if declared else 'unconditional_operands' if self.operands else 'observed_rows',
                      counts=self.counts, examples=self.samples, truncated=self.checked-candidates > len(self.samples),
                      valid_business_rows=candidates if declared and not uncertain else None, row_count_review_required=uncertain or candidates != self.checked)
        if 'detail_rows' in expected:
            report['comparison'] = 'unverified' if uncertain or candidates != self.checked else 'matched' if expected['detail_rows'] == candidates else 'mismatch'
            report['row_count_review_required'] |= report['comparison'] != 'matched'
        return report

    def __call__(self, rows, groups, audit):
        required = audit.quality.get('required_fields') or sorted(self.operands)
        letters = {col for key in required for col in audit.dependencies.get(key, ())}
        for row in rows:
            self.checked += 1
            hits = [name for name, value in row.items() if isinstance(value, str)
                    and re.search(r'(?:合\s*计|小\s*计|总\s*计|汇\s*总|本页合计|累计金额)(?:[（(][^()（）]{1,16}[）)])?[：:]?$', value.strip())]
            self.classify(row, audit, hits, required, letters)
            if hits:
                self.hits += 1
                self.group_fields.update(name for name in hits if name in groups)
                if len(self.examples) < 8:
                    self.examples.append(dict(row=audit.positions.get(id(row)) if audit else None, fields=[name[:64] for name in hits[:4]],
                                              fields_truncated=len(hits) > 4 or any(len(name) > 64 for name in hits)))


def _equations(expected, controls, metrics):
    from tabular_compute import exact_sum
    checks = []
    for index, equation in enumerate(expected.get('equations', [])):
        names = [equation['total'], *equation['parts']]
        status = 'unverified'
        if all(metrics[name]['status'] == 'complete' and controls.get(name) is not None for name in names):
            parts = exact_sum([Decimal(controls[name]) for name in equation['parts']])
            status = 'matched' if Decimal(controls[equation['total']]) == parts else 'mismatch'
        checks.append(dict(index=index, comparison=status))
    return checks


def review(query, result, expected, scan):
    """Produce a compact audit, intentionally unusable as a deliverable statistics file."""
    quality = result.get('business_quality', {})
    reconciliation = result['reconciliation']
    controls = reconciliation['control_totals']
    metrics = {}
    mismatches = []
    requested = expected.get('control_totals', {})
    for name, evidence in result['metric_integrity'].items():
        item = {key: evidence[key] for key in ('status', 'valid_rows', 'blank_rows', 'unavailable_rows', 'filter_unknown_rows', 'reasons',
                                                          'condition_excluded_rows', 'upstream_cell_examples') if key in evidence}
        if evidence.get('affected_cell_examples'):
            item['affected_cells'] = evidence['affected_cell_examples'][:4]
        if name in controls:
            item['control_total'] = controls[name]
        if name in requested:
            if evidence['status'] != 'complete' or controls.get(name) is None:
                item['comparison'] = 'unverified'
            elif Decimal(controls[name]) == Decimal(requested[name]):
                item['comparison'] = 'matched'
            else:
                item['comparison'] = 'mismatch'
            if item['comparison'] != 'matched':
                mismatches.append(name)
        units = _unit_evidence(query, query['aggregates'].get(name, {}), evidence)
        if units:
            item['unit_evidence'] = units
        metrics[name] = item
    key = _key_check(query, result, quality)
    reasons = list(result['review_reasons'])
    if any(item['status'] != 'complete' for item in metrics.values()):
        reasons.append('unverified_metrics')
    equations = _equations(expected, controls, metrics)
    if any(check['comparison'] != 'matched' for check in equations):
        reasons.append('equations_not_confirmed')
    detail = scan.detail(quality, expected)
    detail.update(sheet=result['sources'][query['from']].get('sheet'), **result.get('selection_evidence', {}))
    if not result['matched_rows']:
        detail.update(valid_business_rows=None, row_count_review_required=True)
        if 'detail_rows' in expected:
            detail['comparison'] = 'unverified'
    if detail['row_count_review_required']:
        reasons.append('check_detail_rows')
    if scan.hits:
        reasons.append('possible_summary_row')
    if scan.group_fields:
        reasons.append('possible_summary_group')
    if mismatches:
        reasons.append('control_totals_not_confirmed')
    if expected.get('matched_rows', result['matched_rows']) != result['matched_rows']:
        reasons.append('matched_rows_mismatch')
    if key not in ('not_requested', 'unique_in_selection'):
        reasons.append(key)
    sources = {alias: {field: source.get(field) for field in ('sha256', 'sheet', 'range', 'workbook_status', 'selected_range_status')}
               for alias, source in result['sources'].items()}
    coverage = {field: quality[field] for field in ('physical_rows', 'excluded_rows', 'filter_unknown_rows', 'group_unknown_rows',
                                                   'key_valid_rows', 'key_blank_rows', 'key_unknown_rows', 'required_blank_rows', 'required_unknown_rows') if field in quality}
    require(scan.checked == result['matched_rows'], 'Incomplete row inspection')
    group_check = dict(possible_summary_fields=sorted(scan.group_fields), inspected_groups=reconciliation['groups_checked'], all_groups_inspected=True)
    summary = dict(inspected_rows=scan.checked, possible_summary_rows=scan.hits, examples=scan.examples, truncated=scan.hits > len(scan.examples))
    return dict(filter_check=result.get("filter_check"), detail_check=detail, equations=equations, summary_row_check=summary,
                schema_version='tabular_review_v1', row_coverage=coverage, group_label_check=group_check,
                status='partial' if reasons else 'ok', partial=bool(reasons),
                statistics_status=result['statistics_status'], matched_rows=result['matched_rows'], sources=sources,
                metrics=metrics, groups_checked=reconciliation['groups_checked'], reconciliation_status=reconciliation['status'],
                scope='before_top_n', key_check=key, review_required=bool(reasons), review_reasons=reasons,
                safe_for_automatic_handoff=False, coverage='selected_statistics_only')
