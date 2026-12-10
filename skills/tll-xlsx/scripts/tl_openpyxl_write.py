#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""openpyxl-backed write enhancements for tll-xlsx: cell number_format & native charts.

Preserves exact Decimal cell values, untouched ZIP members on edit, and XML DTD
security gates while adding direct cell `number_format` registration and native
editable OOXML chart generation (with populated numCache/strCache points).
"""
from bisect import bisect_left, bisect_right
from copy import deepcopy
from decimal import Decimal
import io
import warnings
from xml.etree import ElementTree as ET
import zipfile

from stdlib_xlsx import CT, MAIN, NS, PKG, REL, address, clean_text, encoded_xml, xml
from xlsx_read_view import bounds as parse_range_bounds
from tl_ooxml_charts import MAX_POINTS
from xlsx_openpyxl import require_openpyxl

CHART_NS_URI = 'http://schemas.openxmlformats.org/drawingml/2006/chart'
CHART_TAG = '{' + CHART_NS_URI + '}'
SUPPORTED_CHART_TYPES = ('bar', 'column', 'line', 'pie', 'area', 'scatter')
MAX_STYLE_COUNT = 4096


def validate_chart_specs(charts, remaining_points):
    """Validate optional sheets[].charts list in create specifications."""
    if not isinstance(charts, list) or len(charts) > 32:
        raise ValueError('charts must be a list of at most 32 chart definitions')
    allowed = {
        'type', 'title', 'anchor', 'data', 'categories',
        'titles_from_data', 'x_title', 'y_title',
    }
    for item in charts:
        if not isinstance(item, dict) or set(item) - allowed or 'type' not in item or 'data' not in item:
            raise ValueError('Each chart requires type and data, with optional title/anchor/categories/titles_from_data/x_title/y_title')
        if item['type'] not in SUPPORTED_CHART_TYPES:
            raise ValueError('Unsupported chart type: ' + str(item['type']))
        if 'anchor' in item:
            address(item['anchor'])
        if 'titles_from_data' in item and type(item['titles_from_data']) is not bool:
            raise ValueError('titles_from_data must be boolean')
        for key in ('title', 'x_title', 'y_title'):
            if key in item and item[key] is not None:
                if not isinstance(item[key], str) or len(item[key]) > 255:
                    raise ValueError(f'{key} must be a string up to 255 characters')
                clean_text(item[key])
        _, top, left, bottom, right = _parse_sheet_range(item['data'], default_sheet='Sheet1')
        series_count = right - left + 1
        remaining_points -= (bottom - top + 1) * series_count
        if item.get('categories') is not None:
            _, top, left, bottom, right = _parse_sheet_range(item['categories'], default_sheet='Sheet1')
            # Each generated series gets a separate cache, even for shared categories.
            remaining_points -= (bottom - top + 1) * (right - left + 1) * series_count
        if remaining_points < 0:
            raise ValueError(f'Chart cache references exceed workbook limit of {MAX_POINTS} points')
    return remaining_points


def _parse_sheet_range(range_expr, default_sheet):
    if not isinstance(range_expr, str) or not range_expr.strip():
        raise ValueError('Chart range must be a nonempty A1:B10 or Sheet!A1:B10 string')
    text = range_expr.strip()
    if '!' in text:
        raw_sheet, cell_part = text.rsplit('!', 1)
        sheet_name = raw_sheet[1:-1].replace("''", "'") if raw_sheet.startswith("'") and raw_sheet.endswith("'") else raw_sheet
    else:
        sheet_name, cell_part = default_sheet, text
    clean_part = cell_part.replace('$', '').upper()
    r1, c1, r2, c2 = parse_range_bounds(clean_part)
    return sheet_name, r1, c1, r2, c2


def inherited_number_format_bases(book, targets):
    """Resolve row/column defaults for targets not yet allocated in the cell table."""
    missing = {}
    for sheet, ref in targets:
        if ref not in book.cells[sheet]:
            missing.setdefault(sheet, []).append(ref)
    bases = {}
    for sheet, refs in missing.items():
        tree = xml(book.parts[book.sheets[sheet]])
        positions = {ref: address(ref) for ref in refs}
        wanted_columns = sorted({col for _, col in positions.values()})
        row_styles = {row.get('r'): int(row.get('s', '0')) for row in tree.findall(NS + 'sheetData/' + NS + 'row')
                      if row.get('customFormat') in ('1', 'true')}
        column_styles = {}
        for node in tree.findall(NS + 'cols/' + NS + 'col'):
            style = int(node.get('style', '0'))
            if style:
                first = bisect_left(wanted_columns, int(node.get('min')))
                end = bisect_right(wanted_columns, int(node.get('max')))
                for col in wanted_columns[first:end]:
                    if column_styles.setdefault(col, style) != style:
                        raise ValueError('Conflicting default styles in worksheet column')
        for ref, (row, col) in positions.items():
            row_style, col_style = row_styles.get(str(row), 0), column_styles.get(col, 0)
            if row_style and col_style and row_style != col_style:
                raise ValueError('Conflicting row and column styles at ' + sheet + '!' + ref)
            bases[sheet, ref] = row_style or col_style
    return bases


def apply_cell_number_formats(book, spec, inherited=None):
    """Apply cell-level `number_format` strings while preserving existing font/fill/border/alignment."""
    requests = []
    for sheet in spec['sheets']:
        sheet_name = sheet['name']
        for ref, entry in sheet['cells'].items():
            fmt = entry.get('number_format')
            if fmt is not None:
                requests.append((sheet_name, ref.upper(), fmt))
    if not requests:
        return

    styles_root = xml(book.parts['xl/styles.xml'])
    cell_xfs = styles_root.find(NS + 'cellXfs')
    if cell_xfs is None or len(cell_xfs) == 0:
        raise ValueError('Workbook styles.xml has no cellXfs')
    num_fmts = styles_root.find(NS + 'numFmts')
    if num_fmts is None:
        num_fmts = ET.Element(NS + 'numFmts', {'count': '0'})
        styles_root.insert(0, num_fmts)

    fmt_ids = {}
    max_id = 163
    for node in num_fmts.findall(NS + 'numFmt'):
        code = node.get('formatCode')
        raw_id = node.get('numFmtId', '0')
        if raw_id.isdigit():
            max_id = max(max_id, int(raw_id))
            if code is not None:
                fmt_ids[code] = raw_id

    xf_cache = {}
    indexes = {}
    for sheet_name, ref, fmt_code in requests:
        if fmt_code not in fmt_ids:
            max_id += 1
            fmt_id = str(max_id)
            ET.SubElement(num_fmts, NS + 'numFmt', {'numFmtId': fmt_id, 'formatCode': fmt_code})
            num_fmts.set('count', str(len(num_fmts)))
            fmt_ids[fmt_code] = fmt_id
        else:
            fmt_id = fmt_ids[fmt_code]

        doc, cell_node = book._write_cell_node(sheet_name, ref, indexes)
        base_idx = int(cell_node.getAttribute('s') or (inherited or {}).get((sheet_name, ref), 0))
        if not 0 <= base_idx < len(cell_xfs):
            base_idx = 0
        cache_key = (base_idx, fmt_id)
        if cache_key not in xf_cache:
            if len(cell_xfs) >= MAX_STYLE_COUNT:
                raise ValueError('Workbook exceeds 4096 cellXfs styles')
            cloned = deepcopy(cell_xfs[base_idx])
            cloned.set('numFmtId', fmt_id)
            cloned.set('applyNumberFormat', '1')
            cell_xfs.append(cloned)
            cell_xfs.set('count', str(len(cell_xfs)))
            xf_cache[cache_key] = len(cell_xfs) - 1
        cell_node.setAttribute('s', str(xf_cache[cache_key]))

    book.parts['xl/styles.xml'] = encoded_xml(styles_root)
    book.changed.add('xl/styles.xml')
    book.flush()
    book._index()


def verify_cell_number_formats(original, candidate, formats):
    """Check requested formats and preserve every existing style definition."""
    def signature(node):
        return (node.tag, node.attrib, node.text, tuple(signature(child) for child in node))

    old = xml(original.parts['xl/styles.xml'])
    new = xml(candidate.parts['xl/styles.xml'])
    style_tables = {NS + 'cellXfs', NS + 'numFmts'}
    if (old.attrib != new.attrib
            or [signature(node) for node in old if node.tag not in style_tables]
            != [signature(node) for node in new if node.tag not in style_tables]):
        raise ValueError('Unrelated workbook style definitions changed')

    for tag in style_tables:
        previous = old.find(tag)
        updated = new.find(tag)
        if previous is not None and (updated is None
                or [signature(node) for node in previous] != [signature(node) for node in updated[:len(previous)]]
                or {k: v for k, v in previous.attrib.items() if k != 'count'}
                != {k: v for k, v in updated.attrib.items() if k != 'count'}):
            raise ValueError('Existing workbook style definitions changed')

    old_xfs = old.find(NS + 'cellXfs')
    new_xfs = new.find(NS + 'cellXfs')
    codes = {node.get('numFmtId'): node.get('formatCode')
             for node in new.findall(NS + 'numFmts/' + NS + 'numFmt')}
    inherited = inherited_number_format_bases(original, formats)
    for (sheet, ref), expected in formats.items():
        before = int(original.cells[sheet].get(ref, {}).get('style') or inherited.get((sheet, ref), 0))
        after = int(candidate.cells[sheet].get(ref, {}).get('style') or '0')
        if not (0 <= before < len(old_xfs) and 0 <= after < len(new_xfs)):
            raise ValueError('Invalid target style index: ' + sheet + '!' + ref)
        style = deepcopy(new_xfs[after])
        if codes.get(style.get('numFmtId')) != expected or style.get('applyNumberFormat') != '1':
            raise ValueError('Target number format differs: ' + sheet + '!' + ref)
        base = old_xfs[before]
        for key in ('numFmtId', 'applyNumberFormat'):
            if key in base.attrib:
                style.set(key, base.attrib[key])
            else:
                style.attrib.pop(key, None)
        if signature(style) != signature(base):
            raise ValueError('Non-number target style changed: ' + sheet + '!' + ref)


def _col_name(col_index):
    name = ''
    value = col_index
    while value > 0:
        value, rem = divmod(value - 1, 26)
        name = chr(65 + rem) + name
    return name


def _saved_points(sheet_cells, top, left, bottom, right):
    """Visit the smaller of the stored cell set and the chart range."""
    width = right - left + 1
    if (bottom - top + 1) * width > len(sheet_cells):
        points = []
        for ref, cell in sheet_cells.items():
            row, col = address(ref)
            if top <= row <= bottom and left <= col <= right and cell['value'] is not None:
                points.append(((row - top) * width + col - left, cell['value']))
        return sorted(points)
    points = []
    for row in range(top, bottom + 1):
        for col in range(left, right + 1):
            cell = sheet_cells.get(f'{_col_name(col)}{row}')
            if cell is not None and cell['value'] is not None:
                points.append(((row - top) * width + col - left, cell['value']))
    return points


def _populate_chart_caches(chart_xml_bytes, book):
    """Populate <c:numCache> / <c:strCache> from calculated Workbook.cells for immediate readback."""
    ET.register_namespace('c', CHART_NS_URI)
    ET.register_namespace('a', 'http://schemas.openxmlformats.org/drawingml/2006/main')
    ET.register_namespace('r', REL)
    root = xml(chart_xml_bytes)

    for ref_tag, cache_tag, is_num in (
        ('numRef', 'numCache', True),
        ('strRef', 'strCache', False),
    ):
        for ref_node in list(root.iter(CHART_TAG + ref_tag)):
            f_node = ref_node.find(CHART_TAG + 'f')
            if f_node is None or not (f_node.text or '').strip():
                continue
            if ref_node.find(CHART_TAG + cache_tag) is not None:
                continue
            try:
                sheet_name, r1, c1, r2, c2 = _parse_sheet_range(f_node.text, next(iter(book.sheets)))
            except ValueError:
                continue
            sheet_cells = book.cells.get(sheet_name)
            if sheet_cells is None:
                continue
            width = c2 - c1 + 1
            point_count = (r2 - r1 + 1) * width
            points = _saved_points(sheet_cells, r1, c1, r2, c2)
            actual_is_num = is_num
            cache_tag_actual = cache_tag
            if is_num and points and all(isinstance(val, str) for _, val in points):
                actual_is_num = False
                ref_node.tag = CHART_TAG + 'strRef'
                cache_tag_actual = 'strCache'
            cache_el = ET.SubElement(ref_node, CHART_TAG + cache_tag_actual)
            ET.SubElement(cache_el, CHART_TAG + 'ptCount', {'val': str(point_count)})
            for idx, val in points:
                if actual_is_num and not isinstance(val, (Decimal, int, float)):
                    continue
                pt_el = ET.SubElement(cache_el, CHART_TAG + 'pt', {'idx': str(idx)})
                v_el = ET.SubElement(pt_el, CHART_TAG + 'v')
                v_el.text = str(val)
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding='utf-8')


def _nearby_chart_columns(ws, charts, default_width_px):
    """Estimate same-row chart lanes using sheet columns without moving anchors."""
    from openpyxl.utils.cell import column_index_from_string

    if len(charts) < 2:
        return {}, set()
    lanes = {}
    for chart in charts:
        row, col = address(chart.get('anchor', 'E2'))
        lanes.setdefault(row, set()).add(col)

    rightmost = max(max(cols) for cols in lanes.values())
    default_chars = ws.sheet_format.defaultColWidth or 8.43
    widths = [default_chars] * rightmost
    for key, dim in ws.column_dimensions.items():
        left = dim.min or column_index_from_string(key)
        stop = min(dim.max or left, rightmost)
        if left <= stop:
            widths[left-1:stop] = [0 if dim.hidden else dim.width] * (stop-left+1)
    for col in range(1, rightmost):
        widths[col] += widths[col-1]

    width_limits, nearby = {}, set()
    for row, cols in lanes.items():
        ordered = sorted(cols)
        for left, right in zip(ordered, ordered[1:]):
            chars = widths[right-2] - (widths[left-2] if left > 1 else 0)
            # Excel's column units are based on the standard font digit width.
            # Keep a gutter to absorb font/rounding differences between viewers.
            available_px = int(chars * 7) - 12
            if available_px < default_width_px:
                nearby.update(((row, left), (row, right)))
                if available_px >= 240:
                    width_limits[row, left] = available_px
    return width_limits, nearby


def attach_charts_to_created_book(book, spec):
    """Build native editable OOXML charts via openpyxl and merge drawing/chart parts into book."""
    has_charts = any(sheet.get('charts') for sheet in spec['sheets'])
    if not has_charts:
        return

    openpyxl = require_openpyxl()
    from openpyxl.chart import AreaChart, BarChart, LineChart, PieChart, Reference, ScatterChart, Series
    from openpyxl.utils.units import cm_to_EMU, EMU_to_pixels, pixels_to_EMU
    from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
    from openpyxl.drawing.xdr import XDRPositiveSize2D

    from tl_content import validate_openpyxl_input
    validate_openpyxl_input(book)

    # Serialize current book to ZIP in memory so openpyxl sees exact sheets & dimensions
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zout:
        for name, data in book.parts.items():
            zout.writestr(name, data)
    buf.seek(0)

    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        wb = openpyxl.load_workbook(buf)

    for sheet_spec in spec['sheets']:
        charts = sheet_spec.get('charts') or []
        if not charts:
            continue
        sheet_name = sheet_spec['name']
        ws = wb[sheet_name]
        width_limits, nearby = _nearby_chart_columns(ws, charts, EMU_to_pixels(cm_to_EMU(LineChart.width)))
        for chart_def in charts:
            kind = chart_def['type']
            if kind in ('bar', 'column'):
                chart_obj = BarChart()
                chart_obj.type = 'bar' if kind == 'bar' else 'col'
            elif kind == 'line':
                chart_obj = LineChart()
            elif kind == 'pie':
                chart_obj = PieChart()
            elif kind == 'area':
                chart_obj = AreaChart()
            else:
                chart_obj = ScatterChart()

            if chart_def.get('title'):
                chart_obj.title = chart_def['title']
            if chart_def.get('x_title') and hasattr(chart_obj, 'x_axis'):
                chart_obj.x_axis.title = chart_def['x_title']
            if chart_def.get('y_title') and hasattr(chart_obj, 'y_axis'):
                chart_obj.y_axis.title = chart_def['y_title']

            d_sheet, dr1, dc1, dr2, dc2 = _parse_sheet_range(chart_def['data'], sheet_name)
            if d_sheet not in wb.sheetnames:
                wb.close()
                raise ValueError('Chart data references unknown worksheet: ' + d_sheet)
            titles_from_data = chart_def.get('titles_from_data', True)

            if kind == 'scatter':
                if not chart_def.get('categories'):
                    wb.close()
                    raise ValueError('scatter chart requires categories (X values) range')
                chart_obj.scatterStyle = 'marker'
                c_sheet, cr1, cc1, cr2, cc2 = _parse_sheet_range(chart_def['categories'], sheet_name)
                if c_sheet not in wb.sheetnames:
                    wb.close()
                    raise ValueError('Chart categories reference unknown worksheet: ' + c_sheet)
                xvalues = Reference(wb[c_sheet], min_col=cc1, min_row=cr1, max_col=cc2, max_row=cr2)
                start_row = dr1 + 1 if titles_from_data else dr1
                marker_colors = ('4F81BD', 'C0504D', '9BBB59', '8064A2', '4BACC6', 'F79646')
                for idx, col_i in enumerate(range(dc1, dc2 + 1)):
                    yvalues = Reference(wb[d_sheet], min_col=col_i, min_row=start_row, max_row=dr2)
                    title_val = wb[d_sheet].cell(row=dr1, column=col_i).value if titles_from_data else None
                    series_obj = Series(yvalues, xvalues, title=str(title_val) if title_val is not None else None)
                    series_obj.marker.symbol = 'circle'
                    series_obj.marker.size = 7
                    color = marker_colors[idx % len(marker_colors)]
                    series_obj.marker.graphicalProperties.solidFill = color
                    series_obj.marker.graphicalProperties.line.solidFill = color
                    series_obj.graphicalProperties.line.noFill = True
                    chart_obj.series.append(series_obj)
            else:
                data_ref = Reference(wb[d_sheet], min_col=dc1, min_row=dr1, max_col=dc2, max_row=dr2)
                chart_obj.add_data(data_ref, titles_from_data=titles_from_data)
                if kind in ('bar', 'column'):
                    for series_obj in chart_obj.series:
                        series_obj.invertIfNegative = False
                if chart_def.get('categories'):
                    c_sheet, cr1, cc1, cr2, cc2 = _parse_sheet_range(chart_def['categories'], sheet_name)
                    if c_sheet not in wb.sheetnames:
                        wb.close()
                        raise ValueError('Chart categories reference unknown worksheet: ' + c_sheet)
                    cats_ref = Reference(wb[c_sheet], min_col=cc1, min_row=cr1, max_col=cc2, max_row=cr2)
                    chart_obj.set_categories(cats_ref)

            origin = chart_def.get('anchor', 'E2').upper()
            row, col = address(origin)
            if (row, col) in nearby and chart_obj.legend is not None:
                chart_obj.legend.position = 'b'
                chart_obj.legend.overlay = False
            width_px = width_limits.get((row, col))
            if width_px is not None:
                chart_obj.anchor = OneCellAnchor(
                    _from=AnchorMarker(row=row-1, col=col-1),
                    ext=XDRPositiveSize2D(cx=pixels_to_EMU(width_px), cy=cm_to_EMU(chart_obj.height)),
                )
                ws.add_chart(chart_obj)
            else:
                ws.add_chart(chart_obj, origin)

    out_buf = io.BytesIO()
    wb.save(out_buf)
    wb.close()

    # Copy only drawing/chart parts, worksheet _rels, <drawing/> links, and Content_Types overrides
    with zipfile.ZipFile(io.BytesIO(out_buf.getvalue()), 'r') as zin:
        gen_parts = {name: zin.read(name) for name in zin.namelist()}

    for name, raw in gen_parts.items():
        if name.startswith('xl/charts/') and name.endswith('.xml'):
            book.parts[name] = _populate_chart_caches(raw, book)
            book.changed.add(name)
        elif name.startswith(('xl/drawings/', 'xl/charts/_rels/', 'xl/worksheets/_rels/')):
            book.parts[name] = raw
            book.changed.add(name)
        elif name == 'xl/theme/theme1.xml' and name not in book.parts:
            book.parts[name] = raw
            book.changed.add(name)

    if 'xl/theme/theme1.xml' in book.parts:
        wb_rels = xml(book.parts['xl/_rels/workbook.xml.rels'])
        theme_type = REL + '/theme'
        if not any(node.get('Type') == theme_type for node in wb_rels):
            existing_ids = {node.get('Id') for node in wb_rels}
            theme_id = 'theme1'
            suffix = 1
            while theme_id in existing_ids:
                suffix += 1
                theme_id = f'theme{suffix}'
            ET.SubElement(wb_rels, '{' + PKG + '}Relationship', {
                'Id': theme_id,
                'Type': theme_type,
                'Target': 'theme/theme1.xml',
            })
            book.parts['xl/_rels/workbook.xml.rels'] = encoded_xml(wb_rels)
            book.changed.add('xl/_rels/workbook.xml.rels')

    # Inject <drawing r:id="..."/> into our exact Decimal worksheet XML
    for sheet_name, part_path in book.sheets.items():
        if part_path not in gen_parts:
            continue
        gen_ws = xml(gen_parts[part_path])
        drawing_nodes = gen_ws.findall(NS + 'drawing')
        if not drawing_nodes:
            continue
        doc = book.document(part_path)
        if not doc.documentElement.hasAttributeNS('http://www.w3.org/2000/xmlns/', 'r') and not doc.documentElement.hasAttribute('xmlns:r'):
            doc.documentElement.setAttributeNS('http://www.w3.org/2000/xmlns/', 'xmlns:r', REL)
        for existing in list(doc.getElementsByTagNameNS(MAIN, 'drawing')):
            existing.parentNode.removeChild(existing)
        first_drawing = None
        for d_node in drawing_nodes:
            rid = d_node.get('{' + REL + '}id')
            if rid:
                el = book.element(doc, 'drawing')
                el.setAttributeNS(REL, 'r:id', rid)
                doc.documentElement.appendChild(el)
                if first_drawing is None:
                    first_drawing = el
        if first_drawing is not None:
            sheet_prs = doc.getElementsByTagNameNS(MAIN, 'sheetPr')
            if sheet_prs:
                sheet_pr = sheet_prs[0]
            else:
                sheet_pr = book.element(doc, 'sheetPr')
                doc.documentElement.insertBefore(sheet_pr, doc.documentElement.firstChild)
            setup_prs = sheet_pr.getElementsByTagNameNS(MAIN, 'pageSetUpPr')
            if setup_prs:
                setup_prs[0].setAttribute('fitToPage', '1')
            else:
                psu = book.element(doc, 'pageSetUpPr')
                psu.setAttribute('fitToPage', '1')
                sheet_pr.appendChild(psu)
            if not doc.getElementsByTagNameNS(MAIN, 'pageSetup'):
                ps = book.element(doc, 'pageSetup')
                ps.setAttribute('paperSize', '9')
                ps.setAttribute('orientation', 'landscape')
                ps.setAttribute('fitToWidth', '1')
                ps.setAttribute('fitToHeight', '0')
                doc.documentElement.insertBefore(ps, first_drawing)
        book.changed.add(part_path)
    book.flush()

    # Merge drawing & chart content types into [Content_Types].xml
    orig_ct = xml(book.parts['[Content_Types].xml'])
    gen_ct = xml(gen_parts['[Content_Types].xml'])
    known_parts = {node.get('PartName') for node in orig_ct.findall('{' + CT + '}Override')}
    known_exts = {node.get('Extension') for node in orig_ct.findall('{' + CT + '}Default')}
    for node in gen_ct:
        if node.tag == '{' + CT + '}Default' and node.get('Extension') not in known_exts:
            orig_ct.append(deepcopy(node))
            known_exts.add(node.get('Extension'))
        elif node.tag == '{' + CT + '}Override' and node.get('PartName') not in known_parts:
            part_name = node.get('PartName', '')
            if part_name.startswith(('/xl/charts/', '/xl/drawings/', '/xl/theme/')):
                orig_ct.append(deepcopy(node))
                known_parts.add(part_name)
    book.parts['[Content_Types].xml'] = encoded_xml(orig_ct)
    book.changed.add('[Content_Types].xml')
