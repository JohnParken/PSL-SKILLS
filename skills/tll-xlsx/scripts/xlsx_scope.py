# SPDX-License-Identifier: MIT
"""Read a bounded worksheet without making a damaged package editable."""
from collections import Counter
from decimal import Decimal
import hashlib
import io
from pathlib import Path
import re
from zipfile import ZipFile
from xml.parsers import expat
from xml.etree.ElementTree import SubElement

from formula_engine import evaluate, FormulaError
from stdlib_xlsx import MAX_BYTES, MAX_MEMBERS, MAX_CELLS, NS, REL, Workbook, address, numeric, relation_target, xml
from tabular_compute_query import require
from xlsx_recover_cells import recover_cells
from tabular_sumrefs import formula_group, resolve_groups
from xlsx_xml import spreadsheet_text
from xlsx_tabular import column_name


def rectangle(value):
    parts = value.split(':')
    require(len(parts) <= 2, 'Expected an A1 range')
    top, left = address(parts[0])
    bottom, right = address(parts[-1])
    require(top <= bottom and left <= right and (bottom-top+1)*(right-left+1) <= MAX_CELLS,
            'Reversed range or region exceeds 200000 cells')
    return top, left, bottom, right


def _closed_prefix(data, expected, warnings):
    """The declaration-free XML gate already reached EOF. Use only fully closed rows or items."""
    from xml.etree.ElementTree import Element, XMLPullParser
    parser = XMLPullParser(events=('start', 'end'))
    target = Element(NS+expected)
    container = SubElement(target, NS+'sheetData') if expected == 'worksheet' else target
    direct = (NS+expected, NS+'sheetData') if expected == 'worksheet' else (NS+expected,)
    record = NS+('row' if expected == 'worksheet' else 'si')
    stack = []
    seen = False
    for offset in range(0, len(data), 65536):
        parser.feed(data[offset:offset+65536])
        for event, node in parser.read_events():
            if event == 'start':
                stack.append(node.tag)
                if len(stack) == len(direct) and tuple(stack) == direct:
                    require(not seen, 'Invalid XML duplicate data section')
                    seen = True
                if len(stack) == len(direct)+1 and tuple(stack[:-1]) == direct:
                    require(node.tag == record, 'Invalid XML record order')
            else:
                if len(stack) == len(direct)+1 and tuple(stack[:-1]) == direct and node.tag == record:
                    container.append(node)
                stack.pop()
    require(len(container), 'Invalid XML without any closed records')
    warnings['truncated_'+expected] += 1
    return target


def scalar_xml(data, expected, warnings, *, allow_prefix=False):
    """Only quarantine invalid control bytes inside scalar text. Never guess tag boundaries."""
    try:
        root = xml(data)
    except ValueError as exc:
        if not isinstance(exc.__cause__, expat.ExpatError) or b'\x00' in data:
            raise
        if expected == 'worksheet' and getattr(exc.__cause__, 'code', None) == 7:
            from tabular_xml_isolation import isolate
            repaired, notes = isolate(data)
            if notes:
                root = xml(repaired)
                require(root.tag == NS+expected, 'Invalid XML root')
                warnings['unclosed_cells_isolated'] += len(notes)
                lost = {ref for ref, _ in notes}
                for cell in root.iter(NS+'c'):
                    if cell.get('r') in lost:
                        cell.set('_damaged_scalar', '1')
                return root
        end = b'</'+expected.encode('ascii')+b'>'
        closed_data = b'</sheetData>' if expected == 'worksheet' else b'</si>'
        if data.rstrip().endswith(closed_data):
            root = xml(data+end)
            require(root.tag == NS+expected, 'Invalid XML root')
            warnings['missing_final_xml_tag'] += 1
            return root
        if allow_prefix and getattr(exc.__cause__, 'code', None) in (3, 5, 6):
            return _closed_prefix(data, expected, warnings)
        marker = 'PSL_QUARANTINE_36C9C5'
        invalid = re.compile(rb'[\x01-\x08\x0b\x0c\x0e-\x1f]')
        require(sum(1 for _ in invalid.finditer(data)) <= 4096, 'Invalid XML outside recovery limits')
        repaired, count = re.subn(rb'[\x01-\x08\x0b\x0c\x0e-\x1f]', marker.encode(), data)
        require(count > 0 and marker.encode() not in data, 'Invalid XML outside recoverable text')
        root = xml(repaired)
        found = 0
        for node in root.iter():
            if marker in (node.text or ''):
                require(node.tag in (NS+'t', NS+'v', NS+'f'), 'Invalid XML outside a scalar')
                found += node.text.count(marker)
                node.set('_damaged_scalar', '1')
        require(found == count, 'Invalid XML outside scalar text')
        warnings['xml_scalar_quarantined'] += count
    require(root.tag == NS + expected, 'Invalid XML root for ' + expected)
    return root


def damaged(node):
    return any('_damaged_scalar' in child.attrib for child in node.iter())


def strings_from(parts, relations, warnings, *, allow_prefix=False):
    refs = [item for item in relations if item.get('Type', '').endswith('/sharedStrings')]
    if not refs:
        return []
    require(len(refs) == 1 and refs[0].get('TargetMode') != 'External', 'Ambiguous shared strings')
    path = relation_target('xl/workbook.xml', refs[0].get('Target', ''))
    if path not in parts:
        warnings['missing_shared_strings'] += 1
        return []
    try:
        root = scalar_xml(parts[path], 'sst', warnings, allow_prefix=allow_prefix)
    except ValueError as exc:
        if not str(exc).startswith('Invalid XML') or 'limits' in str(exc):
            raise
        warnings['unreadable_shared_strings'] += 1
        return []
    result = []
    for item in root:
        if item.tag == NS+'extLst':
            break
        if item.tag != NS+'si':
            warnings['ambiguous_string_order'] += 1
            break
        result.append(None if damaged(item) else spreadsheet_text(item))
    return result


def validate_package(package):
    """Apply the original read-only package limits before inflating selected members."""
    infos = package.infolist()
    names = {item.filename for item in infos}
    require(len(infos) <= MAX_MEMBERS and sum(i.file_size for i in infos) <= MAX_BYTES, 'Workbook exceeds package limits')
    require(len(names) == len(infos), 'Duplicate ZIP members')
    require(not any(n.startswith('/') or '\\' in n or '..' in n.split('/') for n in names), 'Unsafe ZIP member name')
    require(not any(n.startswith('_xmlsignatures/') for n in names), 'Signed workbooks are not supported for this workflow')
    require(not any(i.flag_bits & 1 for i in infos), 'Encrypted ZIP members are unsupported')


class _SelectedParts(dict):
    """Load only accessed members during indexing; never retain the open package."""

    def __init__(self, package):
        super().__init__()
        self.package = package

    def __contains__(self, key):
        return key in self.package.NameToInfo

    def __missing__(self, key):
        value = self.package.read(key)
        self[key] = value
        return value


class ScopeBook(Workbook):
    """Use only the archive checks and constructor of Workbook, never edit or publish."""

    def __init__(self, parts, infos, *, spec):
        self.spec = spec
        self.bounds = rectangle(spec['range']) if spec['sheet'] is not None else None
        self.warnings = Counter()
        super().__init__(parts, infos)

    @classmethod
    def read(cls, raw, spec):
        require(Path(spec['file']).suffix.lower() in ('.xlsx', '.xlsm'), 'Expected native XLSX/XLSM')
        with io.BytesIO(raw) as stream, ZipFile(stream) as package:
            validate_package(package)
            parts = _SelectedParts(package)
            book = cls(parts, {}, spec=spec)
            if 'xl/styles.xml' in parts and spec['sheet'] is not None:
                parts['xl/styles.xml'] = package.read('xl/styles.xml')
            book.parts = dict(parts)
            return book

    def _index(self):
        require('EncryptedPackage' not in self.parts and 'EncryptionInfo' not in self.parts, 'Encrypted workbooks are unsupported')
        root = xml(self.parts['xl/workbook.xml'])
        require(root.tag == NS+'workbook', 'Only transitional OOXML workbooks are supported')
        props = root.find(NS+'workbookPr')
        self.date1904 = props is not None and props.get('date1904') in ('1', 'true')
        calc = root.find(NS+'calcPr')
        self.full_precision = calc is None or calc.get('fullPrecision') not in ('0', 'false')
        rels = xml(self.parts['xl/_rels/workbook.xml.rels'])
        links = {r.get('Id'): r for r in rels}
        require(None not in links and len(links) == len(rels), 'Invalid workbook relationships')
        name = self.spec['sheet']
        seen = set()
        self.states = {}
        for node in root.findall(NS+'sheets/'+NS+'sheet'):
            label = node.get('name')
            require(label and label.casefold() not in seen, 'Missing or duplicate sheet name')
            seen.add(label.casefold())
            self.states[label] = node.get('state', 'visible')
            rel = links.get(node.get('{'+REL+'}id'))
            if rel is None or rel.get('TargetMode') == 'External' or not rel.get('Type', '').endswith('/worksheet'):
                require(name is not None and label != name, 'Only internal worksheets are supported')
                self.warnings['unresolved_other_sheet'] += 1
                continue
            self.sheets[label] = relation_target('xl/workbook.xml', rel.get('Target', ''))
        require(seen and len(set(self.sheets.values())) == len(self.sheets), 'Missing or duplicate worksheet target')
        if name is None:
            return
        if name not in self.sheets:
            raise ValueError('Unknown worksheet: '+name[:60]+'. Available sheets: '+str(list(self.sheets)[:12])[:600]+'. Use read --summary for all labels.')
        self.tree = scalar_xml(self.parts[self.sheets[name]], 'worksheet', self.warnings)
        require(len(self.tree.findall(NS+'sheetData')) == 1, 'Missing or duplicate sheetData')
        require(all(child.tag == NS+'row' for child in self.tree.find(NS+'sheetData')), 'Unknown sheetData structure')
        for cell in self.tree.iter(NS+'c'):
            if damaged(cell):
                cell.set('t', 'e')
                for child in list(cell):
                    cell.remove(child)
                SubElement(cell, NS+'v').text = '#VALUE!'
        strings = strings_from(self.parts, rels, self.warnings)
        cells, self.gaps, notes = recover_cells(self.tree, strings, self.bounds)
        self.warnings.update(notes)
        self.cells[name] = cells
        self.wps_merges = {name: self.tree.findall(NS+'mergeCells/'+NS+'mergeCell')}
        for ref, cell in cells.items():
            if cell['type'] == 'e':
                self.gaps.setdefault(ref, 'cell_error')
            elif cell['cache_status'] == 'missing':
                self.gaps.setdefault(ref, 'missing_cache')
        self.hidden = set()
        self.visibility_uncertain = False
        for row in self.tree.iter(NS+'row'):
            if row.get('hidden') in ('true', '1'):
                if not re.fullmatch('[1-9][0-9]{0,6}', row.get('r', '')):
                    self.visibility_uncertain = True
                else:
                    self.hidden.add(int(row.get('r')))
        self.hidden_sheet = self.states[name] != 'visible'
        self.filter_present = self.tree.find(NS+'autoFilter') is not None
        self.hidden_columns = set()
        remaining = 65536
        for node in self.tree.findall(NS+'cols/'+NS+'col'):
            if node.get('hidden') in ('1', 'true'):
                left, right = int(node.get('min', '0')), int(node.get('max', '0'))
                require(1 <= left <= right <= 16384, 'Invalid hidden column bounds')
                remaining -= right-left+1
                require(remaining >= 0, 'Overlapping column metadata exceeds limit')
                self.hidden_columns.update(range(left, right+1))

    def recalculate(self):
        """Recompute only closed, local formulas. Missing dependencies outside the rectangle are unknown."""
        sheet = self.spec['sheet']
        cells = self.cells[sheet]
        active, values, failed = set(), {}, set()
        top, left, bottom, right = self.bounds
        budget = 400000

        def resolve(name, ref):
            nonlocal budget
            budget -= 1
            row, col = address(ref)
            require(budget >= 0 and name == sheet and top <= row <= bottom and left <= col <= right, 'Out of scope formula')
            require(ref not in active and len(active) < 64 and ref not in failed, 'Circular or failed formula')
            if ref in values:
                return values[ref]
            cell = cells.get(ref, {})
            require(self.gaps.get(ref) in (None, 'missing_cache') and cell.get('type') not in ('e', 'd'), 'Unknown formula dependency')
            if cell.get('formula') is None:
                return cell.get('value')
            require(self.full_precision and not cell['formula_attributes'], 'Unsupported formula semantics')
            active.add(ref)
            try:
                value = evaluate(cell['formula'], sheet, resolve)
                if value is None:
                    value = Decimal(0)
                if isinstance(value, Decimal):
                    numeric(value)
                values[ref] = value
                return value
            finally:
                active.remove(ref)

        for ref, cell in cells.items():
            if cell.get('formula') is None:
                continue
            try:
                value = resolve(sheet, ref)
            except (FormulaError, ValueError, ArithmeticError, RecursionError):
                failed.add(ref)
                self.gaps[ref] = 'recalculation_failed'
                continue
            self.gaps.pop(ref, None)
            cell.update(value=value, type='b' if isinstance(value, bool) else 'str' if isinstance(value, str) else 'n', cache_status='unverified')
        return len(values)


def gap_report(gaps):
    intervals = []
    for ref, reason in gaps.items():
        row, col = address(ref)
        intervals.append((col, reason, row))
    ranges = []
    for col, reason, row in sorted(intervals):
        if ranges and ranges[-1][:2] == [column_name(col), reason] and ranges[-1][3] == row-1:
            ranges[-1][3] = row
        else:
            ranges.append([column_name(col), reason, row, row])
    return {'count': len(gaps), 'interval_count': len(ranges), 'intervals': ranges[:16], 'truncated': len(ranges) > 16}


def recover_content(data, source, sheet, selection):
    """Preserve ordinary content pagination and explicitly report omitted metadata."""
    book = ScopeBook.read(data, {'file': source, 'sheet': sheet, 'range': selection})
    cells = {}
    for ref, cell in book.cells[sheet].items():
        if ref in book.gaps and book.gaps[ref] not in ('missing_cache', 'cell_error'):
            continue
        value = cell['value']
        item = {'type': cell['type'], 'value': str(value) if isinstance(value, Decimal) else value}
        if cell.get('formula') is not None:
            item.update(formula={'text': cell['formula'], 'cache_may_be_stale': True}, cache_status=cell['cache_status'])
        cells[ref] = item
    return {'schema_version': 'tl_xlsx_content_v1', 'status': 'partial', 'partial': True,
            'format': Path(source).suffix[1:].lower(), 'date_system': '1904' if book.date1904 else '1900',
            'cell_value_coverage': 'selected_cells_only', 'omissions_affect_cell_values': bool(book.gaps),
            'cell_count': len(cells), 'issues': [{'code': 'selected_cells_only', 'count': 1,
                                                'message': '只恢复选区保存值，其他表、格式、隐藏状态及附属对象未核验。'}],
            'gaps': gap_report(book.gaps), 'warnings': dict(book.warnings),
            'sheets': [{'name': sheet, 'cells': cells, 'hidden_state': 'hidden' if book.hidden_sheet else 'visible'}]}


def recover_directory(data, args, continuation, max_chars, max_bytes):
    """Never present unknown cell counts as zero when only the directory survived."""
    from tl_content_page import PROJECTION_REVISION, page_summary, summary_sheet
    from xlsx_read_view import WorksheetSelectionError
    book = ScopeBook.read(data, {'file': args.input, 'sheet': None})
    names = [name for name, state in book.states.items() if not args.visible_only or state == 'visible']
    if args.sheet is not None:
        if args.sheet not in names:
            raise WorksheetSelectionError(args.sheet, names)
        names = [args.sheet]
    view = {'schema_version': 'tl_xlsx_content_page_v1', 'mode': 'summary', 'status': 'partial', 'partial': True,
            'format': Path(args.input).suffix[1:].lower(), 'date_system': '1904' if book.date1904 else '1900',
            'source_sha256': hashlib.sha256(data).hexdigest(), 'projection_revision': PROJECTION_REVISION,
            'scope': {'sheet': args.sheet}, 'coverage': 'directory_only_no_cell_values', 'issue_count': 1,
            'message': '仅恢复目录。用实际标签和目标范围读取或统计，未核验各表内容。'}
    entries = [summary_sheet(name, book.states[name], None) for name in names]
    return page_summary(view, entries, cursor=args.cursor, continuation_args=continuation, max_chars=max_chars, max_bytes=max_bytes)


def _recovery_sheet(root, strings, warnings):
    """Retain saved values only, preserving formulas even when their caches are unusable."""
    bounds = (1, 1, 1048576, 16384)
    entries, gaps, notes = recover_cells(root, strings, bounds, isolate=True)
    warnings.update(notes)
    cells = {}
    for ref, cell in entries.items():
        value = cell['value']
        item = {'type': cell['type'], 'value': str(value) if isinstance(value, Decimal) else value}
        if cell['formula'] is not None:
            item.update(formula={'text': cell['formula'], 'cache_may_be_stale': True}, cache_status=cell['cache_status'])
            group = formula_group(cell.get('formula_attributes') or {})
            if group:
                item['formula']['group'] = group
            if cell['cache_status'] == 'missing':
                gaps.setdefault(ref, 'missing_cache')
        if cell['type'] == 'e':
            gaps.setdefault(ref, 'cell_error')
        cells[ref] = item
    resolve_groups(cells, derive=False)
    return cells, gaps


def _checked_sheet(raw, warnings, remaining):
    """Keep structural damage local. Never downgrade declaration or resource failures."""
    from xlsx_read_view import bounds
    try:
        root = scalar_xml(raw, 'worksheet', warnings, allow_prefix=True)
    except ValueError as exc:
        if 'DTD/entity' in str(exc) or 'limits' in str(exc):
            raise
        return None
    sections = root.findall(NS+'sheetData')
    if len(sections) != 1 or any(child.tag != NS+'row' for child in sections[0]):
        return None
    for merge in root.iter(NS+'mergeCell'):
        top, left, bottom, right = bounds(merge.get('ref', '').replace('$', '').upper())
        remaining[1] -= (bottom-top+1)*(right-left+1)
        require(remaining[1] >= 0, 'Merged cell area exceeds workbook limit')
    remaining[0] -= sum(1 for _ in root.iter(NS+'c'))
    require(remaining[0] >= 0, 'Workbook exceeds cell limit')
    return root


def _read_saved_sheets(book, selected, strings):
    """Read one worksheet at a time, without losing the identity of an unreadable sheet."""
    from tl_content import compress_blank_ranges
    sheets = []
    remaining = [MAX_CELLS, MAX_CELLS]
    for name, path in book.sheets.items():
        if selected is not None and name != selected:
            continue
        warnings = Counter()
        root = None
        if path in book.parts:
            root = _checked_sheet(book.parts.package.read(path), warnings, remaining)
        sheet = dict(name=name, hidden_state=book.states[name], cells={}, recovery_status='unreadable')
        if root is not None:
            cells, gaps = _recovery_sheet(root, strings, warnings)
            blanks, ranges = compress_blank_ranges(cells)
            if blanks:
                sheet['stored_blank_cells'] = dict(count=len(blanks), ranges=ranges)
                for ref in blanks:
                    del cells[ref]
            uncertain = bool(gaps or warnings['ambiguous_cell_coordinate'] or warnings['invalid_row_index'] or warnings['truncated_worksheet'])
            sheet.update(cells=cells, recovery_status='gaps' if uncertain else 'saved_values', gaps=gap_report(gaps), warnings=dict(warnings))
        sheets.append(sheet)
    return sheets


def _check_recovery_parts(book, rels):
    """Reapply XML safety checks even if the original read stopped at the first bad cell."""
    worksheets = set(book.sheets.values())
    styles = {relation_target('xl/workbook.xml', rel.get('Target', '')) for rel in rels
              if rel.get('Type', '').endswith('/styles') and rel.get('TargetMode') != 'External'}
    shared = {relation_target('xl/workbook.xml', rel.get('Target', '')) for rel in rels
              if rel.get('Type', '').endswith('/sharedStrings') and rel.get('TargetMode') != 'External'}
    for name in book.parts.package.namelist():
        if not name.lower().endswith(('.xml', '.rels')) and name not in worksheets and name not in styles and name not in shared:
            continue
        try:
            xml(book.parts.package.read(name))
        except ValueError as exc:
            if not isinstance(exc.__cause__, expat.ExpatError):
                raise
            if name in styles:
                book.warnings['unreadable_styles'] += 1
            elif name not in worksheets and name not in shared:
                raise


def recover_workbook(data, source, selected=None):
    """Recover ordinary content pages. This representation never authorizes editing or handoff."""
    from xlsx_read_view import WorksheetSelectionError
    with io.BytesIO(data) as stream, ZipFile(stream) as package:
        validate_package(package)
        book = ScopeBook(_SelectedParts(package), {}, spec={'sheet': None})
        if selected is not None and selected not in book.sheets:
            raise WorksheetSelectionError(selected, book.sheets)
        rels = xml(book.parts['xl/_rels/workbook.xml.rels'])
        _check_recovery_parts(book, rels)
        strings = strings_from(book.parts, rels, book.warnings, allow_prefix=True)
        sheets = _read_saved_sheets(book, selected, strings)
    require(any(item.get('value') is not None or item.get('formula') is not None for sheet in sheets for item in sheet['cells'].values()),
            'No reliable worksheet cells recovered')
    missing = sum(sheet['recovery_status'] == 'unreadable' for sheet in sheets)
    uncertain = any(sheet['recovery_status'] != 'saved_values' for sheet in sheets)
    return dict(schema_version='tl_xlsx_content_v1', format=Path(source).suffix[1:].lower(), date_system='1904' if book.date1904 else '1900',
                status='partial', partial=True, safe_for_automatic_handoff=False, review_required=True,
                cell_value_coverage='recovered_saved_cells_only', omissions_affect_cell_values=uncertain,
                cell_count=sum(len(sheet['cells']) + sheet.get('stored_blank_cells', {}).get('count', 0) for sheet in sheets),
                unreadable_sheet_count=missing,
                issues=[dict(code='saved_values_recovered', count=1, message='仅恢复可定位的原始值。格式、日期显示和附属对象未核验，请检查各表缺口。')],
                warnings=dict(book.warnings), sheets=sheets)
