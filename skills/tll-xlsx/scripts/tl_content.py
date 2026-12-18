#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Visible-content extraction for tll-xlsx using openpyxl + Decimal core + XML security gate."""
from collections import Counter
from decimal import Decimal
import io
from pathlib import Path

from tl_content_numbers import _interpret_number
from stdlib_xlsx import MAX_CELLS, Workbook, address, read_csv
from tabular_sheet_rows import saved_text
from tabular_sumrefs import formula_group, resolve_groups
from tabular_formula import sheet_levels
from tl_ooxml_charts import extract_workbook_drawings_all
from xlsx_runtime_profile import USES_LEGACY_OPENPYXL
from xlsx_openpyxl import managed_workbook
from tabular_context import ReportContext, private_pivot_view, context_records
from xlsx_xml import parse_xml, reader_bytes, reader_part

MAX_COMMENT_CHARS = 4096
MAX_HYPERLINK_CHARS = 2048
MAX_COMMENTS_PER_SHEET = 10000
MAX_HYPERLINKS_PER_SHEET = 10000
MAX_MERGES_PER_SHEET = 20000
MAX_DEFINED_NAMES = 1000
MAX_TABLES_PER_SHEET = 256
MAX_CF_PER_SHEET = 256
MAX_DV_PER_SHEET = 256


def _column_name(col_index):
    name = ''
    value = col_index
    while value > 0:
        value, rem = divmod(value - 1, 26)
        name = chr(65 + rem) + name
    return name


def _col_index(letters):
    value = 0
    for char in letters.upper():
        value = value * 26 + ord(char) - 64
    return value


def _compact_int_ranges(numbers):
    if not numbers:
        return []
    ordered = sorted(set(numbers))
    ranges = []
    start = prev = ordered[0]
    for num in ordered[1:]:
        if num == prev + 1:
            prev = num
        else:
            ranges.append(str(start) if start == prev else f'{start}:{prev}')
            start = prev = num
    ranges.append(str(start) if start == prev else f'{start}:{prev}')
    return ranges


def _compact_col_ranges(col_indices):
    if not col_indices:
        return []
    ordered = sorted(set(col_indices))
    ranges = []
    start = prev = ordered[0]
    for num in ordered[1:]:
        if num == prev + 1:
            prev = num
        else:
            s_name = _column_name(start)
            e_name = _column_name(prev)
            ranges.append(s_name if start == prev else f'{s_name}:{e_name}')
            start = prev = num
    s_name = _column_name(start)
    e_name = _column_name(prev)
    ranges.append(s_name if start == prev else f'{s_name}:{e_name}')
    return ranges


def compress_blank_ranges(cells):
    """Losslessly compress pure explicit blank cells into rectangular ranges."""
    rows = {}
    blank_refs = set()
    for ref, cell in cells.items():
        if (cell.get('value') is not None or cell.get('formula') is not None
                or cell.get('type') == 'e' or cell.get('hidden')):
            continue
        row, col = address(ref)
        rows.setdefault(row, []).append(col)
        blank_refs.add(ref)
    rectangles = []
    active = {}
    for row, cols in sorted(rows.items()):
        spans = []
        for col in sorted(cols):
            if spans and col == spans[-1][1] + 1:
                spans[-1][1] = col
            else:
                spans.append([col, col])
        next_active = {}
        for first, last in spans:
            old = active.get((first, last))
            if old is not None and old[1] == row - 1:
                old[1] = row
                rect = old
            else:
                rect = [row, row, first, last]
                rectangles.append(rect)
            next_active[first, last] = rect
        active = next_active
    ranges = []
    for r1, r2, c1, c2 in rectangles:
        start = _column_name(c1) + str(r1)
        end = _column_name(c2) + str(r2)
        ranges.append(start if start == end else f'{start}:{end}')
    return blank_refs, ranges


def _group_issues(issues):
    """Group diagnostic issues by code with counts and at most 2 sample locations."""
    grouped = {}
    for raw in issues:
        issue = raw if isinstance(raw, dict) else {'code': 'reader_diagnostic', 'message': str(raw)}
        code = str(issue.get('code', 'reader_diagnostic'))
        entry = grouped.setdefault(code, {'code': code, 'count': 0})
        count = issue.get('count', 1)
        entry['count'] += count if isinstance(count, int) and count > 0 else 1
        if issue.get('message') and 'message' not in entry:
            entry['message'] = str(issue['message'])[:240]
        location = {k: issue[k] for k in ('sheet', 'cell', 'range', 'stage') if k in issue}
        if location:
            locs = entry.setdefault('locations', [])
            if location not in locs and len(locs) < 2:
                locs.append(location)
    return list(grouped.values())


def validate_openpyxl_input(book, *, replacements=None):
    """Gate XML and bound the cells that openpyxl materializes for merges."""
    from xlsx_read_view import bounds

    worksheet_uses = Counter(book.sheets.values())
    remaining = MAX_CELLS
    for name, raw in book.parts.items():
        if name not in worksheet_uses and not name.lower().endswith(('.xml', '.rels')):
            continue
        root = parse_xml(raw)
        if replacements is not None:
            adapted = private_pivot_view(name, root) or reader_part(root)
            if adapted is not None:
                replacements[name] = adapted
        if name not in worksheet_uses:
            continue
        for group in root.iter('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}mergeCells'):
            for merge in group:
                if merge.tag.rsplit('}', 1)[-1] != 'mergeCell':
                    continue
                ref = merge.get('ref', '').replace('$', '').upper()
                top, left, bottom, right = bounds(ref)
                remaining -= (bottom - top + 1) * (right - left + 1) * worksheet_uses[name]
                if remaining < 0:
                    raise ValueError(f'Merged cell area exceeds workbook limit of {MAX_CELLS}')


def _openpyxl_defined_names(workbook, sheet_names):
    if USES_LEGACY_OPENPYXL:
        # openpyxl 3.0 keeps both global and sheet-local names in a single list.
        by_scope = {}
        for name in workbook.defined_names.definedName:
            by_scope.setdefault(name.localSheetId, {})[name.name] = name
        yield 'workbook', by_scope.get(None, {}).values()
        for index, sheet in enumerate(sheet_names):
            yield sheet, by_scope.get(index, {}).values()
        return
    yield 'workbook', workbook.defined_names.values()
    for sheet in sheet_names:
        yield sheet, workbook[sheet].defined_names.values()


def _normalize_sqref(value):
    """Keep sqref range text intact while making its unordered areas deterministic."""
    ranges = (value or '').split()
    return ' '.join(sorted(ranges, key=lambda item: (item.casefold(), item)))


def _extract_xml_data_validations(book, sheet_names, issues):
    """Read bounded data-validation rules from their checked worksheet XML parts."""
    main_namespaces = {
        'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
        'http://purl.oclc.org/ooxml/spreadsheetml/main',
    }
    output = {}
    for sheet_name in sheet_names:
        part = book.sheets.get(sheet_name)
        raw = book.parts.get(part) if part else None
        if raw is None:
            issues.append({
                'code': 'data_validation_part_missing',
                'sheet': sheet_name,
                'message': 'Worksheet part for data-validation metadata is missing',
            })
            output[sheet_name] = []
            continue

        # validate_openpyxl_input has already checked this worksheet XML through
        # the shared DTD-free parser. Parse it once here for its original rules;
        # openpyxl normalizes these aliases differently across supported versions.
        root = parse_xml(raw)
        groups = [
            child for child in root
            if child.tag.startswith('{')
            and child.tag[1:].split('}', 1)[0] in main_namespaces
            and child.tag.rsplit('}', 1)[-1] == 'dataValidations'
        ]
        if len(groups) > 1:
            issues.append({
                'code': 'data_validation_structure_unsupported',
                'sheet': sheet_name,
                'message': 'Repeated dataValidations containers were read in worksheet order',
            })

        validations = []
        for group in groups:
            for node in group:
                if (not node.tag.startswith('{')
                        or node.tag[1:].split('}', 1)[0] not in main_namespaces
                        or node.tag.rsplit('}', 1)[-1] != 'dataValidation'):
                    issues.append({
                        'code': 'data_validation_structure_unsupported',
                        'sheet': sheet_name,
                        'message': 'Unsupported child in dataValidations was omitted',
                    })
                    continue
                if len(validations) >= MAX_DV_PER_SHEET:
                    issues.append({
                        'code': 'data_validation_limit_reached',
                        'sheet': sheet_name,
                        'message': f'Data validations capped at {MAX_DV_PER_SHEET}',
                    })
                    break

                sqref = _normalize_sqref(node.get('sqref', ''))
                entry = {
                    'sqref': sqref[:256],
                    'type': node.get('type', '')[:128],
                }
                raw_allow_blank = node.get('allowBlank')
                if raw_allow_blank is None or raw_allow_blank in ('0', 'false'):
                    entry['allow_blank'] = False
                elif raw_allow_blank in ('1', 'true'):
                    entry['allow_blank'] = True
                else:
                    issues.append({
                        'code': 'data_validation_allow_blank_invalid',
                        'sheet': sheet_name,
                        'message': 'Malformed allowBlank value omitted from data-validation metadata',
                    })
                if node.get('operator'):
                    entry['operator'] = node.get('operator')[:128]
                for formula_name in ('formula1', 'formula2'):
                    formula = next((child for child in node
                                    if child.tag.startswith('{')
                                    and child.tag[1:].split('}', 1)[0] in main_namespaces
                                    and child.tag.rsplit('}', 1)[-1] == formula_name), None)
                    if formula is not None and formula.text is not None:
                        entry[formula_name] = formula.text[:256]
                validations.append(entry)
            if len(validations) >= MAX_DV_PER_SHEET:
                break
        output[sheet_name] = validations
    return output


def _extract_openpyxl_metadata(
    data, sheet_names, issues, *, visible_only=False, xml_data_validations,
):
    """Read visible sheet/workbook metadata (visibility, merges, comments, hyperlinks, tables, defined_names, formats)."""

    meta = {}
    defined_names = []
    options = {} if USES_LEGACY_OPENPYXL else {'rich_text': False}
    with io.BytesIO(data) as stream, managed_workbook(stream, data_only=False, keep_links=False, **options) as wb:
        wb_sheetnames = list(wb.sheetnames)
        for fallback_scope, names in _openpyxl_defined_names(wb, wb_sheetnames):
            for dn in names:
                if getattr(dn, 'hidden', False):
                    continue
                dn_name = getattr(dn, 'name', '') or ''
                if dn_name.startswith('_xlnm.'):
                    continue
                if len(defined_names) >= MAX_DEFINED_NAMES:
                    issues.append({'code': 'defined_name_limit_reached',
                                   'message': f'Defined names capped at {MAX_DEFINED_NAMES}'})
                    break
                local_id = getattr(dn, 'localSheetId', None)
                scope = (
                    wb_sheetnames[local_id]
                    if isinstance(local_id, int) and 0 <= local_id < len(wb_sheetnames)
                    else fallback_scope
                )
                defined_names.append({
                    'name': str(dn_name)[:256],
                    'value': str(getattr(dn, 'attr_text', '') or '')[:1024],
                    'scope': scope,
                })

        for name in sheet_names:
            if name not in wb.sheetnames:
                issues.append({'code': 'openpyxl_sheet_missing', 'sheet': name,
                               'message': 'Worksheet present in OOXML index but unavailable in openpyxl'})
                continue
            ws = wb[name]
            hidden_rows = set()
            for row_idx, dim in ws.row_dimensions.items():
                if getattr(dim, 'hidden', False) and isinstance(row_idx, int) and row_idx >= 1:
                    hidden_rows.add(row_idx)
            hidden_cols = set()
            for key, dim in ws.column_dimensions.items():
                if not getattr(dim, 'hidden', False):
                    continue
                min_c = getattr(dim, 'min', None)
                max_c = getattr(dim, 'max', None)
                if isinstance(min_c, int) and isinstance(max_c, int) and 1 <= min_c <= max_c <= 16384:
                    hidden_cols.update(range(min_c, min(max_c, min_c + 16384) + 1))
                elif isinstance(key, str) and key.isalpha():
                    hidden_cols.add(_col_index(key))

            merges = []
            for rng in ws.merged_cells.ranges:
                if len(merges) >= MAX_MERGES_PER_SHEET:
                    issues.append({'code': 'merge_limit_reached', 'sheet': name,
                                   'message': f'Merged ranges capped at {MAX_MERGES_PER_SHEET}'})
                    break
                merges.append(str(rng))
            merges.sort(key=lambda r: address(r.split(':')[0]))

            tables = []
            for tbl in ws.tables.values():
                if len(tables) >= MAX_TABLES_PER_SHEET:
                    issues.append({'code': 'table_limit_reached', 'sheet': name,
                                   'message': f'Excel tables capped at {MAX_TABLES_PER_SHEET}'})
                    break
                tables.append({
                    'name': str(tbl.name or '')[:128],
                    'display_name': str(tbl.displayName or tbl.name or '')[:128],
                    'ref': str(tbl.ref or ''),
                    'header_row_count': int(tbl.headerRowCount if tbl.headerRowCount is not None else 1),
                    'totals_row_count': int(tbl.totalsRowCount or 0),
                    'columns': [str(col.name or '')[:128] for col in (tbl.tableColumns or ())],
                })

            comments = []
            hyperlinks = []
            number_formats = {}
            for (row_idx, col_idx), cell in ws._cells.items():
                ref = _column_name(col_idx) + str(row_idx)
                cell_hidden = row_idx in hidden_rows or col_idx in hidden_cols
                fmt = cell.number_format
                if isinstance(fmt, str) and fmt and fmt != 'General':
                    number_formats[ref] = fmt
                if cell.comment is not None and not (visible_only and cell_hidden):
                    if len(comments) < MAX_COMMENTS_PER_SHEET:
                        raw_text = saved_text(cell.comment.text or '')
                        truncated = len(raw_text) > MAX_COMMENT_CHARS
                        entry = {
                            'cell': ref,
                            'author': saved_text(cell.comment.author or '')[:256],
                            'text': raw_text[:MAX_COMMENT_CHARS],
                        }
                        if truncated:
                            entry['text_truncated'] = True
                        comments.append(entry)
                    else:
                        issues.append({'code': 'comment_limit_reached', 'sheet': name,
                                       'message': f'Comments capped at {MAX_COMMENTS_PER_SHEET}'})
                if cell.hyperlink is not None and not (visible_only and cell_hidden):
                    if len(hyperlinks) < MAX_HYPERLINKS_PER_SHEET:
                        hl = cell.hyperlink
                        entry = {'cell': ref, 'followed': False}
                        if hl.display:
                            entry['display'] = str(hl.display)[:MAX_HYPERLINK_CHARS]
                        if hl.target:
                            entry['target'] = str(hl.target)[:MAX_HYPERLINK_CHARS]
                        if hl.location:
                            entry['location'] = str(hl.location)[:MAX_HYPERLINK_CHARS]
                        if hl.tooltip:
                            entry['tooltip'] = str(hl.tooltip)[:MAX_HYPERLINK_CHARS]
                        hyperlinks.append(entry)
                    else:
                        issues.append({'code': 'hyperlink_limit_reached', 'sheet': name,
                                       'message': f'Hyperlinks capped at {MAX_HYPERLINKS_PER_SHEET}'})

            comments.sort(key=lambda item: address(item['cell']))
            hyperlinks.sort(key=lambda item: address(item['cell']))

            conditional_formats = []
            for cf in getattr(ws, 'conditional_formatting', ()):
                if len(conditional_formats) >= MAX_CF_PER_SHEET:
                    issues.append({'code': 'conditional_format_limit_reached', 'sheet': name,
                                   'message': f'Conditional formats capped at {MAX_CF_PER_SHEET}'})
                    break
                rules_out = []
                for rule in getattr(cf, 'rules', ()):
                    rule_entry = {'type': str(getattr(rule, 'type', '') or '')}
                    if getattr(rule, 'operator', None):
                        rule_entry['operator'] = str(rule.operator)
                    formulas = [str(f)[:256] for f in (getattr(rule, 'formula', None) or ()) if f is not None][:4]
                    if formulas:
                        rule_entry['formulas'] = formulas
                    rules_out.append(rule_entry)
                conditional_formats.append({
                    'sqref': str(getattr(cf, 'sqref', '') or '')[:256],
                    'rules': rules_out,
                })

            data_validations = xml_data_validations.get(name, [])

            auto_filter_ref = None
            if ws.auto_filter is not None and ws.auto_filter.ref:
                auto_filter_ref = str(ws.auto_filter.ref)
            frozen_panes = str(ws.freeze_panes) if ws.freeze_panes else None
            try:
                dimension = ws.calculate_dimension()
            except ValueError:
                dimension = None

            meta[name] = {
                'hidden_state': ws.sheet_state or 'visible',
                'frozen_panes': frozen_panes,
                'auto_filter': auto_filter_ref,
                'filter_info': _filter_info(ws, auto_filter_ref),
                'dimension': dimension,
                'hidden_rows': hidden_rows,
                'hidden_cols': hidden_cols,
                'merges': merges,
                'tables': tables,
                'conditional_formats': conditional_formats,
                'data_validations': data_validations,
                'comments': comments,
                'hyperlinks': hyperlinks,
                'number_formats': number_formats,
            }
    return meta, defined_names


def _filter_info(ws, ref):
    """Describe saved filter evidence without executing it or exposing the criteria values."""
    mode = getattr(ws.sheet_properties, 'filterMode', None)
    if not ref and not mode:
        return None
    columns = ws.auto_filter.filterColumn if ws.auto_filter is not None else ()
    kinds = ('filters', 'customFilters', 'dynamicFilter', 'top10', 'colorFilter', 'iconFilter')
    return dict(range=ref, saved_filter_mode=mode, filter_column_count=len(columns), conditions_evaluated=False,
                criteria_types=sorted({key for column in columns for key in kinds if getattr(column, key, None) is not None}))


def _visible_drawings(objects, hidden_rows, hidden_cols):
    """Omit objects whose saved starting cell is outside the visible rows or columns."""
    for item in objects:
        if item.get('anchor_cell'):
            row, col = address(item['anchor_cell'])
            if row in hidden_rows or col in hidden_cols:
                continue
        yield item


def extract_workbook_content(data, source, *, visible_only=False):
    """Extract user-visible content projection (tl_xlsx_content_v1) from XLSX/XLSM bytes."""
    book = Workbook.from_bytes(data, source)
    replacements = {}
    validate_openpyxl_input(book, replacements=replacements)
    issues = []

    def read_context(path):
        return parse_xml(book.parts[path])

    context = ReportContext(read_context('xl/workbook.xml'), 'xl/workbook.xml', read_context, lambda code, sheet: issues.append(dict(code=code, sheet=sheet)))
    xml_data_validations = _extract_xml_data_validations(book, list(book.sheets), issues)
    meta_by_sheet, defined_names = _extract_openpyxl_metadata(
        reader_bytes(data, replacements), list(book.sheets), issues, visible_only=visible_only,
        xml_data_validations=xml_data_validations,
    )
    charts_by_sheet, textboxes_by_sheet, images_by_sheet, drawing_issues = extract_workbook_drawings_all(book)
    issues.extend(drawing_issues)

    visible_sheet_names = None
    if visible_only:
        visible_sheet_names = {
            name for name in book.sheets
            if meta_by_sheet.get(name, {}).get('hidden_state', 'visible') == 'visible'
        }
        defined_names = [
            dn for dn in defined_names
            if dn['scope'] == 'workbook' or dn['scope'] in visible_sheet_names
        ]

    sheets_out = []
    omitted_hidden = {'sheets': 0, 'rows': 0, 'columns': 0, 'cells': 0}
    total_cells = 0

    for name, raw_cells in book.cells.items():
        sheet_meta = meta_by_sheet.get(name, {})
        hidden_state = sheet_meta.get('hidden_state', 'visible')
        if visible_only and hidden_state != 'visible':
            omitted_hidden['sheets'] += 1
            omitted_hidden['cells'] += len(raw_cells)
            continue

        hidden_rows = sheet_meta.get('hidden_rows', set())
        hidden_cols = sheet_meta.get('hidden_cols', set())
        number_formats = sheet_meta.get('number_formats', {})
        if visible_only:
            omitted_hidden['rows'] += len(hidden_rows)
            omitted_hidden['columns'] += len(hidden_cols)

        projected_cells = {}
        for ref, cell in raw_cells.items():
            row_idx, col_idx = address(ref)
            is_hidden = (row_idx in hidden_rows) or (col_idx in hidden_cols)
            if visible_only and is_hidden:
                omitted_hidden['cells'] += 1
                continue
            item = {
                'type': cell['type'],
                'value': str(cell['value']) if isinstance(cell['value'], Decimal) else cell['value'],
            }
            if cell['type'] in ('s', 'str', 'inlineStr'):
                item['value'] = saved_text(item['value'])
            if cell.get('formula') is not None:
                item['formula'] = {
                    'text': cell['formula'],
                    'cache_may_be_stale': True,
                }
                item['cache_status'] = cell['cache_status']
                group = formula_group(cell.get('formula_attributes') or {})
                if group:
                    item['formula']['group'] = group
            fmt = number_formats.get(ref)
            if fmt:
                item['number_format'] = fmt
                interp = _interpret_number(cell['value'], fmt, book.date1904)
                if interp is not None:
                    item['numeric_interpretation'] = interp
            if is_hidden:
                item['hidden'] = True
            projected_cells[ref] = item

        resolve_groups(projected_cells)
        blank_refs, blank_ranges = compress_blank_ranges(projected_cells)
        non_blank_cells = {ref: val for ref, val in projected_cells.items() if ref not in blank_refs}
        total_cells += len(projected_cells)

        sheet_entry = {
            'name': name,
            'hidden_state': hidden_state,
            'cells': non_blank_cells,
            'charts': charts_by_sheet.get(name, []),
            'textboxes': textboxes_by_sheet.get(name, []),
            'images': images_by_sheet.get(name, []),
            'tables': sheet_meta.get('tables', []),
            'conditional_formats': sheet_meta.get('conditional_formats', []),
            'data_validations': sheet_meta.get('data_validations', []),
            'merges': sheet_meta.get('merges', []),
            'comments': sheet_meta.get('comments', []),
            'hyperlinks': sheet_meta.get('hyperlinks', []),
        }
        if visible_only:
            for key in ('textboxes', 'images', 'charts'):
                sheet_entry[key] = list(_visible_drawings(sheet_entry[key], hidden_rows, hidden_cols))
        if sheet_meta.get('filter_info'):
            sheet_entry['filter_info'] = sheet_meta['filter_info']
        if hidden_rows or hidden_cols or sheet_entry.get('filter_info'):
            sheet_entry['hidden_cause'] = 'not_determined_from_saved_flags'
        if sheet_meta.get('dimension'):
            sheet_entry['dimension'] = sheet_meta['dimension']
        if sheet_meta.get('frozen_panes'):
            sheet_entry['frozen_panes'] = sheet_meta['frozen_panes']
        if sheet_meta.get('auto_filter'):
            sheet_entry['auto_filter'] = sheet_meta['auto_filter']
        if hidden_rows and not visible_only:
            sheet_entry['hidden_rows'] = _compact_int_ranges(hidden_rows)
        if hidden_cols and not visible_only:
            sheet_entry['hidden_columns'] = _compact_col_ranges(hidden_cols)
        if blank_refs:
            sheet_entry['stored_blank_cells'] = {'count': len(blank_refs), 'ranges': blank_ranges}
        part = book.sheets[name]
        notes = context.sheet_items(name, part, read_context(part), include_tables=False)
        if visible_only:
            notes = list(context_records(notes, None, None, visible=lambda ref, rows=hidden_rows, cols=hidden_cols: address(ref)[0] not in rows and address(ref)[1] not in cols))
        if notes:
            sheet_entry['report_items'] = notes
        sheet_levels(sheet_entry, issues)
        sheets_out.append(sheet_entry)

    grouped_issues = _group_issues(issues)
    partial = bool(grouped_issues)
    suffix = Path(source).suffix.lower().lstrip('.') or 'xlsx'
    result = {
        'schema_version': 'tl_xlsx_content_v1',
        'status': 'partial' if partial else 'ok',
        'partial': partial,
        'format': suffix,
        'date_system': '1904' if book.date1904 else '1900',
        'cell_value_coverage': 'visible_only_filtered' if visible_only else 'complete_within_declared_sheets',
        'omissions_affect_cell_values': bool(visible_only and omitted_hidden['cells'] > 0),
        'cell_count': total_cells,
        'issues': grouped_issues,
        'sheets': sheets_out,
        'content_scope': {
            'cells': (
                'visible_sheets_rows_and_columns_only; hidden_omitted_counts_in_omitted_hidden'
                if visible_only
                else 'saved_cells_including_hidden_sheets_rows_and_columns; explicit_blanks_in_stored_blank_cells_ranges'
            ),
            'charts': 'referenced_worksheet_OOXML_chart_titles_series_and_saved_caches',
            'drawings': 'referenced_visible_worksheet_shape_and_textbox_paragraphs',
            'tables_and_names': 'worksheet_list_objects_and_non_hidden_defined_names',
            'not_rendered': True,
            'formula_cache_freshness': 'unverified',
            'not_extracted': [
                'image_ocr_text',
                'standalone_chart_sheets',
                'chart_layout_and_extensions',
                'pivot_cache_records_and_refresh',
                'external_link_targets',
            ],
        },
        'output_projection': {
            'kind': 'visible_spreadsheet_content',
            'revision': 2,
            'diagnostics': 'codes_counts_and_bounded_locations',
            'omitted': 'raw_xml_structure_and_style_table_internals',
            'retrieve_full': '--profile full',
        },
    }
    if defined_names:
        result['defined_names'] = defined_names
    if visible_only:
        result['omitted_hidden'] = omitted_hidden
    return result


def extract_csv_content(path, *, encoding='utf-8-sig', delimiter=',', data=None):
    """Extract a CSV/TSV file into tl_xlsx_content_v1 preserving exact text values."""
    parsed = read_csv(path, encoding=encoding, delimiter=delimiter, data=data)
    rows = parsed['rows']
    cells = {}
    max_cols = 0
    for row_idx, row in enumerate(rows, 1):
        if len(row) > max_cols:
            max_cols = len(row)
        for col_idx, text in enumerate(row, 1):
            if col_idx > 16384 or row_idx > 1048576:
                raise ValueError('CSV/TSV exceeds XLSX coordinate bounds')
            if len(cells) >= MAX_CELLS:
                raise ValueError('CSV/TSV exceeds cell limit: ' + str(MAX_CELLS))
            ref = _column_name(col_idx) + str(row_idx)
            cells[ref] = {'type': 's', 'value': text}
    sheet_name = Path(path).stem[:31] or 'Sheet1'
    dimension = f'A1:{_column_name(max_cols)}{len(rows)}' if rows and max_cols else None
    sheet = {
        'name': sheet_name,
        'hidden_state': 'visible',
        'cells': cells,
        'charts': [],
        'textboxes': [],
        'tables': [],
        'merges': [],
        'comments': [],
        'hyperlinks': [],
    }
    if dimension:
        sheet['dimension'] = dimension
    return {
        'schema_version': 'tl_xlsx_content_v1',
        'status': 'ok',
        'partial': False,
        'format': 'tsv' if delimiter == '\t' else 'csv',
        'encoding': encoding,
        'date_system': 'not_applicable',
        'cell_value_coverage': 'complete_within_declared_sheets',
        'omissions_affect_cell_values': False,
        'cell_count': len(cells),
        'issues': [],
        'sheets': [sheet],
        'content_scope': {
            'cells': 'raw_text_fields_without_type_inference',
            'not_rendered': True,
            'formula_cache_freshness': 'not_applicable',
            'not_extracted': [],
        },
        'output_projection': {
            'kind': 'visible_spreadsheet_content',
            'revision': 2,
            'retrieve_full': '--profile full',
        },
    }
