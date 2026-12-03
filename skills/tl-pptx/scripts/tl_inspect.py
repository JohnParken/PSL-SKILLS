"""Read-only, byte-bounded PPTX inspection for tl-pptx without disk writes or SVG conversion."""
from __future__ import annotations

import hashlib
import hmac
import json
import posixpath
import re
from typing import Any
from xml.etree import ElementTree as ET

from lxml import etree

from pptx_opc_validation import resolve_internal_opc_target
from tl_guard import ContractError, read_local
from tl_package_guard import inspect_package, safe_part_name

P_NS = 'http://schemas.openxmlformats.org/presentationml/2006/main'
A_NS = 'http://schemas.openxmlformats.org/drawingml/2006/main'
R_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
M_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/math'
C_NS = 'http://schemas.openxmlformats.org/drawingml/2006/chart'
MC_NS = 'http://schemas.openxmlformats.org/markup-compatibility/2006'
DGM_NS = 'http://schemas.openxmlformats.org/drawingml/2006/diagram'
REL_NS = 'http://schemas.openxmlformats.org/package/2006/relationships'

SUPPORTED_MCE_NAMESPACES = {P_NS, A_NS, R_NS, M_NS, C_NS, DGM_NS}
CHARTEX_NS = 'http://schemas.microsoft.com/office/drawing/2014/chartex'
INSPECT_SCHEMA = 'psl.tl_pptx.inspect.v2'
DEFAULT_OUTPUT_BYTES = 32 * 1024
SLIDE_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide'
NOTES_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide'
CHART_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart'
DIAGRAM_DATA_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/diagramData'


def _encoded(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False) + '\n'


def _local(tag: str) -> str:
    return tag.rsplit('}', 1)[-1]


def _rels_for(entries: dict[str, bytes], part: str) -> dict[str, tuple[str, str]]:
    rels_part = posixpath.join(posixpath.dirname(part), '_rels', posixpath.basename(part) + '.rels')
    raw = entries.get(rels_part)
    if raw is None:
        return {}
    root = ET.fromstring(raw)
    result: dict[str, tuple[str, str]] = {}
    for rel in root.findall(f'{{{REL_NS}}}Relationship'):
        rel_id = rel.attrib.get('Id', '')
        rel_type = rel.attrib.get('Type', '')
        target = rel.attrib.get('Target', '')
        if rel.get('TargetMode', 'Internal') == 'Internal':
            resolved = resolve_internal_opc_target(rels_part, target)
            if resolved is not None:
                result[rel_id] = (rel_type, resolved)
    return result


def _parse_content(raw: bytes):
    # The package guard already verified XML budgets and prohibited DTDs.
    return etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True, collect_ids=False, remove_comments=True, remove_pis=True))


def _iter_effective_children(element: ET.Element):
    """Yield children while resolving mc:AlternateContent to Choice or Fallback."""
    alt_tag = f'{{{MC_NS}}}AlternateContent'
    choice_tag = f'{{{MC_NS}}}Choice'
    fallback_tag = f'{{{MC_NS}}}Fallback'
    for child in element:
        if child.tag != alt_tag:
            yield child
            continue
        selected = None
        for choice in child.findall(choice_tag):
            requires = (choice.attrib.get('Requires') or '').split()
            if requires and all(choice.nsmap.get(req) in SUPPORTED_MCE_NAMESPACES for req in requires):
                selected = choice
                break
        if selected is None:
            selected = child.find(fallback_tag)
        if selected is not None:
            yield from _iter_effective_children(selected)


def _walk_effective(root: ET.Element):
    yield root
    for child in _iter_effective_children(root):
        yield from _walk_effective(child)


def _paragraph_text(paragraph: ET.Element) -> str:
    parts: list[str] = []
    a_t = f'{{{A_NS}}}t'
    m_t = f'{{{M_NS}}}t'
    a_br = f'{{{A_NS}}}br'
    a_tab = f'{{{A_NS}}}tab'
    for node in _walk_effective(paragraph):
        if node.tag in (a_t, m_t) and node.text:
            parts.append(node.text)
        elif node.tag == a_br:
            parts.append('\n')
        elif node.tag == a_tab:
            parts.append('\t')
    return ''.join(parts).strip()


def _extract_paragraphs(container: ET.Element) -> list[str]:
    a_p = f'{{{A_NS}}}p'
    paragraphs: list[str] = []
    for node in _walk_effective(container):
        if node.tag == a_p:
            text = _paragraph_text(node)
            if text:
                paragraphs.append(text)
    return paragraphs


def _extract_tables(root: ET.Element) -> list[dict[str, Any]]:
    a_tbl = f'{{{A_NS}}}tbl'
    a_tr = f'{{{A_NS}}}tr'
    a_tc = f'{{{A_NS}}}tc'
    tables: list[dict[str, Any]] = []
    for node in _walk_effective(root):
        if node.tag != a_tbl:
            continue
        rows: list[list[str]] = []
        for tr in node.findall(a_tr):
            row = ['\n'.join(_extract_paragraphs(tc)) for tc in tr.findall(a_tc)]
            rows.append(row)
        tables.append({'row_count': len(rows), 'col_count': max((len(r) for r in rows), default=0), 'rows': rows})
    return tables


def _uint_attr(value: str | None) -> int | None:
    if value is None or not re.fullmatch(r'[0-9]{1,10}', value):
        return None
    number = int(value)
    return number if number <= 4294967295 else None


def _cache_points(cache: ET.Element, count: int | None, limitations: set[str]) -> list[dict[str, Any]]:
    points = {}
    rejected = set()
    for point in cache.findall(f'{{{C_NS}}}pt'):
        idx = _uint_attr(point.get('idx'))
        if idx is None or (count is not None and idx >= count):
            limitations.add('invalid_point_index')
            continue
        if idx in points or idx in rejected:
            limitations.add('duplicate_point_index')
            rejected.add(idx)
            points.pop(idx, None)
            continue
        val = point.find(f'{{{C_NS}}}v')
        points[idx] = (val.text or '') if val is not None else None
    return [{'index': idx, 'value': points[idx]} for idx in sorted(points)]


def _chart_field(parent: ET.Element, limitations: set[str]) -> dict[str, Any]:
    ns = {'c': C_NS}
    children = [child for child in parent if _local(child.tag) != 'extLst']
    if len(children) != 1 or not children[0].tag.startswith(f'{{{C_NS}}}'):
        limitations.add('unsupported_chart_field')
        return {'source': 'unsupported'}
    data = children[0]
    kind = _local(data.tag)
    if kind == 'v':
        return {'source': 'literal', 'points': [{'index': 0, 'value': data.text or ''}], 'declared_count': 1}
    cache_kind = {'strRef': 'strCache', 'numRef': 'numCache', 'multiLvlStrRef': 'multiLvlStrCache'}
    field = {}
    if kind in cache_kind:
        formula = data.findtext('c:f', namespaces=ns)
        if formula:
            field['formula'] = formula
        cache = data.find('c:' + cache_kind[kind], ns)
        if cache is None:
            limitations.add('chart_cache_unavailable')
            return {**field, 'source': 'formula_only_no_cache' if formula else 'missing'}
        field['source'] = 'cached_from_xml'
    elif kind in ('numLit', 'strLit'):
        cache = data
        field['source'] = 'literal'
    else:
        limitations.add('unsupported_chart_field')
        return {'source': 'unsupported'}
    count_node = cache.find('c:ptCount', ns)
    count = _uint_attr(count_node.get('val')) if count_node is not None else None
    if count_node is not None and count is None:
        limitations.add('invalid_chart_point_count')
    if count is not None:
        field['declared_count'] = count
    format_code = cache.findtext('c:formatCode', namespaces=ns)
    if format_code is not None:
        field['format_code'] = format_code
    if kind == 'multiLvlStrRef':
        field['levels'] = [_cache_points(level, count, limitations) for level in cache.findall('c:lvl', ns)]
    else:
        field['points'] = _cache_points(cache, count, limitations)
    if not field.get('points') and not field.get('levels') and count != 0:
        limitations.add('chart_cache_unavailable')
    return field


def _dense_chart_values(field: dict[str, Any]) -> list[str] | None:
    """Only publish flattened convenience arrays when their offsets are exact."""
    points = field.get('points')
    if points is None or len(points) != field.get('declared_count', len(points)):
        return None
    if any(pt['index'] != idx or pt['value'] is None for idx, pt in enumerate(points)):
        return None
    return [pt['value'] for pt in points]


def _read_chart(chart_root: ET.Element) -> dict[str, Any]:
    ns = {'c': C_NS}
    limitations: set[str] = set()
    title = ''
    title_tx = chart_root.find('c:chart/c:title/c:tx', ns)
    if title_tx is not None:
        rich = title_tx.find('c:rich', ns)
        if rich is not None:
            title = '\n'.join(_extract_paragraphs(rich))
        else:
            title = '\n'.join(_dense_chart_values(_chart_field(title_tx, limitations)) or [])
    plot_area = chart_root.find('c:chart/c:plotArea', ns)
    plot_types: list[str] = []
    series: list[dict[str, Any]] = []
    for plot in list(plot_area) if plot_area is not None else ():
        chart_nodes = plot.findall('c:ser', ns)
        if not chart_nodes:
            continue
        plot_name = _local(plot.tag)
        if not plot.tag.startswith(f'{{{C_NS}}}') or not plot_name.endswith('Chart'):
            limitations.add('unsupported_chart_plot')
            continue
        if plot_name not in plot_types:
            plot_types.append(plot_name)
        for ser in chart_nodes:
            series.append(_chart_series(ser, plot_name, len(series) + 1, limitations))
    result = {'title': title, 'chart_type': plot_types[0] if len(plot_types) == 1 else 'comboChart' if plot_types else None,
              'plot_types': plot_types, 'series': series, 'data_policy': 'saved_xml_only_not_recalculated'}
    category_fields = [item.get('category_data', {}) for item in series]
    if category_fields and all(field == category_fields[0] for field in category_fields):
        dense = _dense_chart_values(category_fields[0])
        if dense is not None:
            result['categories'] = dense
    if not series:
        limitations.add('chart_series_unavailable')
    if limitations:
        result['limitations'] = sorted(limitations)
    return result


def _chart_series(ser: ET.Element, plot_name: str, ordinal: int, limitations: set[str]) -> dict[str, Any]:
    ns = {'c': C_NS}
    tx = ser.find('c:tx', ns)
    names = _dense_chart_values(_chart_field(tx, limitations)) if tx is not None else None
    entry: dict[str, Any] = {'name': names[0] if names else f'系列{ordinal}', 'chart_type': plot_name}
    for tag, key in (('cat', 'category_data'), ('val', 'value_data'),
                     ('xVal', 'x_data'), ('yVal', 'y_data'), ('bubbleSize', 'bubble_size_data')):
        field = ser.find('c:' + tag, ns)
        if field is not None:
            entry[key] = _chart_field(field, limitations)
    values = entry.get('value_data', entry.get('y_data', {}))
    entry['cache_status'] = values.get('source', 'missing')
    if not values:
        limitations.add('chart_series_values_unavailable')
    if 'formula' in values:
        entry['formula'] = values['formula']
    category_formula = entry.get('category_data', {}).get('formula')
    if category_formula:
        entry['category_formula'] = category_formula
    dense = _dense_chart_values(values)
    if dense is not None:
        entry['raw_values'] = dense
    return entry


def _extract_diagram_texts(data_root: ET.Element) -> list[str]:
    texts: list[str] = []
    dgm_pt = f'{{{DGM_NS}}}pt'
    dgm_t = f'{{{DGM_NS}}}t'
    for pt in data_root.iter(dgm_pt):
        if pt.attrib.get('type') not in (None, 'node', 'asst'):
            continue
        t_node = pt.find(dgm_t)
        if t_node is not None:
            paras = _extract_paragraphs(t_node)
            if paras:
                texts.append('\n'.join(paras))
    return texts


def _referenced_charts(tree: ET.Element, rels: dict[str, tuple[str, str]], entries: dict[str, bytes]) -> list[dict[str, Any]]:
    charts = []
    for node in _walk_effective(tree):
        if node.tag == f'{{{CHARTEX_NS}}}chart':
            charts.append({'limitations': ['unsupported_chart_ex'], 'series': []})
        elif node.tag == f'{{{C_NS}}}chart':
            link = rels.get(node.get(f'{{{R_NS}}}id', ''))
            if link is None or link[0] != CHART_REL or link[1] not in entries:
                charts.append({'limitations': ['chart_reference_unavailable'], 'series': []})
                continue
            chart_root = _parse_content(entries[link[1]])
            if chart_root.tag != f'{{{C_NS}}}chartSpace':
                charts.append({'limitations': ['unexpected_chart_part'], 'series': []})
                continue
            charts.append(_read_chart(chart_root))
    return charts


def _inspect_slide(
    entries: dict[str, bytes],
    slide_part: str,
    number: int,
    *,
    include_notes: bool,
) -> dict[str, Any]:
    root = _parse_content(entries[slide_part])
    if root.tag != f'{{{P_NS}}}sld':
        raise ContractError(f'Unexpected XML root for slide {number}')
    rels = _rels_for(entries, slide_part)
    sp_tree = root.find(f'{{{P_NS}}}cSld/{{{P_NS}}}spTree')
    if sp_tree is None:
        sp_tree = root
    p_sp = f'{{{P_NS}}}sp'
    p_pic = f'{{{P_NS}}}pic'
    m_omath = f'{{{M_NS}}}oMath'

    shapes_count = sum(1 for node in _walk_effective(sp_tree) if node.tag == p_sp)
    pics_count = sum(1 for node in _walk_effective(sp_tree) if node.tag == p_pic)
    math_count = sum(1 for node in _walk_effective(sp_tree) if node.tag == m_omath)

    # Extract non-table text paragraphs in reading order.
    text_paragraphs: list[str] = []
    for node in _walk_effective(sp_tree):
        if node.tag == p_sp:
            text_paragraphs.extend(_extract_paragraphs(node))
    tables = _extract_tables(sp_tree)

    charts = _referenced_charts(sp_tree, rels, entries)
    diagrams: list[list[str]] = []
    for rel_type, target in rels.values():
        if rel_type == DIAGRAM_DATA_REL and target in entries:
            diag_texts = _extract_diagram_texts(_parse_content(entries[target]))
            if diag_texts:
                diagrams.append(diag_texts)

    notes_paragraphs: list[str] = []
    notes_tables: list[dict[str, Any]] = []
    notes_charts: list[dict[str, Any]] = []
    for rel_type, target in rels.values():
        if rel_type != NOTES_REL or target not in entries:
            continue
        notes_root = _parse_content(entries[target])
        notes_tree = notes_root.find(f'{{{P_NS}}}cSld/{{{P_NS}}}spTree')
        if notes_tree is None:
            notes_tree = notes_root
        notes_paragraphs.extend(_extract_paragraphs(notes_tree))
        if include_notes:
            notes_tables.extend(_extract_tables(notes_tree))
            notes_charts.extend(_referenced_charts(notes_tree, _rels_for(entries, target), entries))

    slide: dict[str, Any] = {
        'number': number,
        'objects': {
            'shapes': shapes_count,
            'tables': len(tables),
            'charts': len(charts),
            'pictures': pics_count,
            'diagrams': len(diagrams),
            'math': math_count,
        },
        'text': text_paragraphs,
        'tables': tables,
        'charts': charts,
        'diagrams': diagrams,
    }
    if include_notes:
        slide['notes'] = notes_paragraphs
        if notes_tables:
            slide['notes_tables'] = notes_tables
        if notes_charts:
            slide['notes_charts'] = notes_charts
    else:
        slide['notes_paragraph_count'] = len(notes_paragraphs)
    if math_count > 0:
        slide['text_assessment'] = {
            'math_detected': True,
            'math_elements': math_count,
            'math_text_flattening': True,
            'note': 'OMML math runs are flattened into text; verify complex equations against source XML.',
        }
    all_charts = charts + notes_charts
    if all_charts:
        chart_fields = (field for chart in all_charts for series_item in chart['series']
                        for field in series_item.values() if isinstance(field, dict))
        fields = list(chart_fields)
        slide['content_assessment'] = {
            'charts_cached_from_xml': any(field.get('source') == 'cached_from_xml' for field in fields),
            'has_formulas': any('formula' in field for field in fields),
        }
        limitations = sorted({code for chart in all_charts for code in chart.get('limitations', ())})
        if limitations:
            slide['content_assessment']['limitations'] = limitations
    return slide


def select_pages(spec: str | None, count: int) -> list[int]:
    if spec is None:
        return list(range(1, count + 1))
    if len(spec) > 10000 or not re.fullmatch(r'[1-9][0-9]*(?:-[1-9][0-9]*)?(?:,[1-9][0-9]*(?:-[1-9][0-9]*)?)*', spec):
        raise ContractError('Invalid slide selection; use ascending, nonoverlapping 1-based ranges such as 1-3,5')
    selected: list[int] = []
    for item in spec.split(','):
        bounds = item.split('-')
        first, last = int(bounds[0]), int(bounds[-1])
        if first > last or last > count or (selected and first <= selected[-1]):
            raise ContractError('Slide ranges must be ascending, nonoverlapping and inside the deck')
        selected.extend(range(first, last + 1))
    return selected


def _auto_cursor_position(cursor: str, chosen: list[dict[str, Any]], key: bytes,
                          binding: bytes) -> tuple[int, int]:
    """Validate a CLI-only automatic fragment cursor and return its position."""
    match = re.fullmatch(r'auto-v1\.([0-9]{1,8})\.([0-9]{1,10})\.([0-9a-f]{64})', cursor)
    if match is None:
        raise ContractError('Malformed automatic slide-fragment cursor')
    index, offset = map(int, match.groups()[:2])
    if not 0 <= index < len(chosen) or (index == 0 and offset == 0):
        raise ContractError('Cursor does not match this source, parameters or position; restart inspection')
    position = f'{index}.{offset}'
    signature = hmac.new(key, b'auto-v1\0' + binding + position.encode('ascii'), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(cursor, f'auto-v1.{position}.{signature}'):
        raise ContractError('Cursor does not match this source, parameters or position; restart inspection')
    return index, offset


def _paginate_within_slide(
    base: dict[str, Any],
    chosen: list[dict[str, Any]],
    key: bytes,
    binding: bytes,
    max_output_bytes: int,
    cursor: str | None,
    *,
    automatic: bool = False,
    start_index: int = 0,
) -> dict[str, Any]:
    def token(index: int, offset: int) -> str:
        position = f'{index}.{offset}'
        prefix = 'auto-v1' if automatic else 'text-v1'
        sig = hmac.new(key, prefix.encode('ascii') + b'\0' + binding + position.encode('ascii'), hashlib.sha256).hexdigest()
        return f'{prefix}.{position}.{sig}'

    index, offset = start_index, 0
    if cursor is not None:
        if automatic:
            index, offset = _auto_cursor_position(cursor, chosen, key, binding)
            if offset == 0:
                raise ContractError('Automatic slide continuation has returned to whole-slide paging')
        else:
            match = re.fullmatch(r'text-v1\.([0-9]{1,8})\.([0-9]{1,10})\.[0-9a-f]{64}', cursor)
            if match is None:
                raise ContractError('Malformed within-slide inspection cursor; restart without a cursor')
            index, offset = map(int, match.groups())
            if index >= len(chosen) or (index == 0 and offset == 0) or not hmac.compare_digest(cursor, token(index, offset)):
                raise ContractError('Cursor does not match this source, parameters or position; restart inspection')

    def page(fragment: dict | None, next_cursor: str | None) -> dict[str, Any]:
        return {
            **base,
            'fragment_schema': 'psl.tl_pptx.slide_json_text.v1',
            'fragments': [fragment] if fragment is not None else [],
            'pagination': {'mode': 'within_slide', 'total': len(chosen),
                           'complete': next_cursor is None, 'next_cursor': next_cursor},
        }

    if not chosen:
        empty = page(None, None)
        if len(_encoded(empty).encode('utf-8')) <= max_output_bytes:
            return empty
        raise ContractError('max-output-bytes is too small for inspection metadata')
    if not 0 <= index < len(chosen):
        raise ContractError('Cursor does not match this source, parameters or position; restart inspection')

    encoded = json.dumps(chosen[index], ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    if offset >= len(encoded):
        raise ContractError('Cursor position exceeds the selected slide; restart inspection')

    def fragment_page(end: int) -> dict[str, Any]:
        if end < len(encoded):
            next_cursor = token(index, end)
        elif index + 1 < len(chosen):
            next_cursor = token(index + 1, 0)
        else:
            next_cursor = None
        return page({'path': ['slides', index], 'source_slide': chosen[index]['number'], 'start': offset,
                     'end': end, 'total': len(encoded), 'text': encoded[offset:end]}, next_cursor)

    # One slide fragment per response keeps search local and avoids serializing unreturned slides.
    if len(encoded) - offset <= max_output_bytes:
        last = fragment_page(len(encoded))
        if len(_encoded(last).encode('utf-8')) <= max_output_bytes:
            return last
    low, high, best = offset + 1, min(len(encoded) - 1, offset + max_output_bytes), None
    while low <= high:
        mid = (low + high) // 2
        candidate = fragment_page(mid)
        if len(_encoded(candidate).encode('utf-8')) <= max_output_bytes:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    if best is None:
        raise ContractError('max-output-bytes is too small for inspection metadata and one fragment character; increase the budget')
    return best


def _slide_roster(entries: dict[str, bytes]) -> list[str]:
    part = 'ppt/presentation.xml'
    root = ET.fromstring(entries[part])
    if root.tag != f'{{{P_NS}}}presentation':
        raise ContractError('Invalid presentation root')
    rels = _rels_for(entries, part)
    lists = root.findall(f'{{{P_NS}}}sldIdLst')
    if len(lists) > 1:
        raise ContractError('Duplicate presentation slide lists')
    roster = []
    seen_parts = set()
    seen_ids = set()
    for number, item in enumerate(lists[0] if lists else (), start=1):
        if item.tag != f'{{{P_NS}}}sldId':
            raise ContractError(f'Invalid slide roster entry at slide {number}')
        link = rels.get(item.get(f'{{{R_NS}}}id', ''))
        if link is None or link[0] != SLIDE_REL or link[1] not in entries:
            raise ContractError(f'Invalid or missing presentation relationship for slide {number}')
        slide_id = _uint_attr(item.get('id'))
        if slide_id is None or slide_id in seen_ids or link[1] in seen_parts:
            raise ContractError(f'Invalid or duplicate presentation slide ID or target at slide {number}')
        seen_ids.add(slide_id)
        seen_parts.add(link[1])
        roster.append(link[1])
    return roster


def inspect_pptx(
    input_name: str,
    *,
    api_version: str = '1.0',
    summary: bool = False,
    slides: str | None = None,
    notes: str = 'include',
    max_output_bytes: int | None = None,
    cursor: str | None = None,
    within_slide: bool = False,
    auto_fragment: bool = False,
    allow_office_compat: bool = False,
) -> dict[str, Any]:
    """Perform read-only, byte-bounded PPTX inspection without disk writes."""
    if notes not in ('include', 'omit'):
        raise ContractError('notes must be include or omit')
    if max_output_bytes is None:
        max_output_bytes = DEFAULT_OUTPUT_BYTES
    if not 512 <= max_output_bytes <= 67108864:
        raise ContractError('max-output-bytes must be between 512 and 67108864')

    payload = read_local(input_name, '.pptx')
    package = inspect_package(payload, omit_local_hyperlinks=allow_office_compat)
    entries = {safe_part_name(name): data for name, data in package['entries'].items()}

    slide_parts = _slide_roster(entries)

    slide_count = len(slide_parts)
    selected = select_pages(slides, slide_count)

    chosen: list[dict[str, Any]] = []
    omitted_local_hyperlinks = package.get('omitted_local_hyperlinks', 0)
    pkg_diagnostics = package.get('diagnostics', [])
    incomplete = bool(omitted_local_hyperlinks or pkg_diagnostics)
    issue_groups = {}
    for num in selected:
        slide = _inspect_slide(entries, slide_parts[num - 1], num, include_notes=notes == 'include')
        limitations = slide.get('content_assessment', {}).get('limitations', ())
        incomplete |= bool(limitations)
        codes = list(limitations)
        if slide.get('text_assessment'):
            codes.append('math_text_flattening')
        for code in codes:
            group = issue_groups.setdefault(code, {'count': 0, 'samples': []})
            group['count'] += 1
            if len(group['samples']) < 2:
                group['samples'].append(num)
        if slide.get('text_assessment'):
            slide['text_assessment'].pop('note', None)
        if summary:
            item: dict[str, Any] = {
                'number': num,
                'objects': slide['objects'],
                'text_paragraphs': len(slide['text']),
                'notes_paragraphs': len(slide['notes']) if notes == 'include' else slide.get('notes_paragraph_count', 0),
            }
            for extra in ('text_assessment', 'content_assessment'):
                if extra in slide:
                    item[extra] = slide[extra]
            chosen.append(item)
        else:
            chosen.append(slide)

    base: dict[str, Any] = {
        'status': 'partial' if incomplete else 'verified',
        'api_version': api_version,
        'inspection_schema': INSPECT_SCHEMA,
        'command': 'inspect',
        'input': input_name,
        'sha256': hashlib.sha256(payload).hexdigest(),
        'slide_count': slide_count,
        'part_count': package['part_count'],
        'structural_validation': package['structural_validation'],
        'visual_validation': package['visual_validation'],
        'coverage': {
            'validation': 'all_package_parts',
            'content': 'summary' if summary else 'selected_slides',
            'selected_slides': selected,
            'notes': 'counts_only' if summary else notes,
            'not_returned_is_missing': False,
        },
    }
    if omitted_local_hyperlinks:
        issue_groups['local_hyperlink_target_omitted'] = {'count': omitted_local_hyperlinks, 'samples': []}
    for diag in pkg_diagnostics:
        code = diag.get('code', 'office_compat_skipped')
        grp = issue_groups.setdefault(code, {'count': 0, 'samples': []})
        grp['count'] += 1
    if issue_groups and max_output_bytes >= 1536:
        total = sum(group['count'] for group in issue_groups.values())
        groups = {}
        sample_budget = 12
        for code, group in sorted(issue_groups.items())[:8]:
            samples = group['samples'][:sample_budget]
            sample_budget -= len(samples)
            groups[code] = dict(severity='warning', count=group['count'], samples=samples,
                                omitted_count=group['count'] - len(samples))
        base['issues_summary'] = dict(count=total, groups=groups,
                                      omitted_count=total - (12 - sample_budget),
                                      omitted_group_count=len(issue_groups) - len(groups))
        if len(_encoded(base).encode('utf-8')) > max_output_bytes // 2:
            base.pop('issues_summary')
    fragment_base = {**base, 'coverage': {**base['coverage'], 'representation': 'json_text_fragments'}}

    cursor_scope = {
        'version': 2,
        'slides': selected,
        'summary': summary,
        'notes': notes,
        'budget': max_output_bytes,
        'input': input_name,
    }
    if allow_office_compat:
        cursor_scope['office_compat'] = True
    binding = _encoded(cursor_scope).encode('utf-8')
    key = hashlib.sha256(b'psl.tl_pptx.inspect.v1\0' + payload).digest()

    if within_slide:
        return _paginate_within_slide(fragment_base, chosen, key, binding, max_output_bytes, cursor)

    def token(position: int) -> str:
        sig = hmac.new(key, binding + str(position).encode('ascii'), hashlib.sha256).hexdigest()
        return f'{position}.{sig}'

    start = 0
    if auto_fragment and cursor is not None and cursor.startswith('auto-v1.'):
        fragment_index, fragment_offset = _auto_cursor_position(cursor, chosen, key, binding)
        if fragment_offset > 0:
            return _paginate_within_slide(fragment_base, chosen, key, binding, max_output_bytes, cursor,
                                           automatic=True)
        start = fragment_index
        cursor = None
    elif cursor is not None:
        if not re.fullmatch(r'[0-9]{1,8}\.[0-9a-f]{64}', cursor):
            raise ContractError('Malformed inspection cursor')
        start = int(cursor.split('.')[0])
        if not 0 < start < len(chosen) or not hmac.compare_digest(cursor, token(start)):
            raise ContractError('Cursor does not match this source, parameters or position; restart inspection')

    def page(end: int) -> dict[str, Any]:
        return {
            **base,
            'slides': chosen[start:end],
            'pagination': {
                'mode': 'whole_slide',
                'start': start,
                'end': end,
                'total': len(chosen),
                'complete': end == len(chosen),
                'next_cursor': token(end) if end < len(chosen) else None,
            },
        }

    if not chosen:
        empty = page(0)
        if len(_encoded(empty).encode('utf-8')) <= max_output_bytes:
            return empty
        raise ContractError('max-output-bytes is too small for inspection metadata')

    low, high, best = start + 1, len(chosen), None
    while low <= high:
        mid = (low + high) // 2
        cand = page(mid)
        if len(_encoded(cand).encode('utf-8')) <= max_output_bytes:
            best = cand
            low = mid + 1
        else:
            high = mid - 1
    final = page(len(chosen))
    if len(_encoded(final).encode('utf-8')) <= max_output_bytes:
        return final
    if best is None:
        required = len(_encoded(page(start + 1)).encode('utf-8'))
        if auto_fragment:
            return _paginate_within_slide(fragment_base, chosen, key, binding, max_output_bytes, None,
                                           automatic=True, start_index=start)
        raise ContractError(
            f'Next whole slide and metadata need {required} bytes; restart without cursor using at least this budget, '
            'or use --within-slide, omit notes, use summary, or narrow slides. No content was truncated.'
        )
    return best
