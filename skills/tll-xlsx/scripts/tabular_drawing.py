# SPDX-License-Identifier: MIT
"""Saved DrawingML group ancestry, embedded tables and indexed multi-level categories."""
import re


def _matches(node, namespaces, local):
    return any(node.tag == '{'+ns+'}'+local for ns in namespaces)


def walk_shapes(container, namespaces, issue, path=(), hidden=False):
    """Propagate ancestor visibility, without suppressing a visible sibling."""
    if len(path) > 32:
        issue('drawing_group_depth_limit')
        return
    for child in container:
        if not any(_matches(child, namespaces, kind) for kind in ('grpSp', 'sp', 'graphicFrame', 'pic')):
            continue
        props = [prop for block in child for prop in block if _matches(prop, namespaces, 'cNvPr')]
        omitted = hidden or any(prop.get('hidden', '').lower() in ('1', 'true') for prop in props)
        if _matches(child, namespaces, 'grpSp'):
            label = (props[0].get('name') or props[0].get('id')) if props else None
            yield from walk_shapes(child, namespaces, issue, path+((label or '')[:120],), omitted)
        else:
            yield child, omitted, path


def table_rows(frame, namespaces, issue):
    """One record per stored table row. Empty fields retain their positions."""
    for ns in namespaces:
        prefix = '{'+ns+'}'
        for table in frame.findall(prefix+'graphic/'+prefix+'graphicData/'+prefix+'tbl'):
            for index, row in enumerate(table.findall(prefix+'tr'), 1):
                values = []
                for cell in row.findall(prefix+'tc'):
                    if len(values) >= 256:
                        issue('drawing_table_column_limit')
                        break
                    paragraphs = []
                    for para in cell.findall(prefix+'txBody/'+prefix+'p'):
                        runs = []
                        for node in para.iter():
                            if node.tag == prefix+'t':
                                runs.append(node.text or '')
                            elif node.tag == prefix+'br':
                                runs.append('\n')
                            elif node.tag == prefix+'tab':
                                runs.append('\t')
                        paragraphs.append(''.join(runs))
                    values.append('\n'.join(paragraphs))
                text = '\t'.join(values)
                if text.strip():
                    yield index, text


def multi_category(node, namespaces, text, remaining, issue):
    """Keep category levels in file order. Never fill omitted indexes."""
    caches = [cache for ns in namespaces for cache in node.findall('{'+ns+'}multiLvlStrRef/{'+ns+'}multiLvlStrCache')]
    if not caches:
        return None, 0
    cache = caches[0]
    prefix = cache.tag.split('}')[0]+'}'
    count = cache.find(prefix+'ptCount')
    raw = count.get('val', '') if count is not None else ''
    declared = int(raw) if re.fullmatch('[0-9]{1,9}', raw) else None
    complete = declared is not None and len(caches) == 1
    levels = []
    used = 0
    for level in cache.findall(prefix+'lvl'):
        if len(levels) >= 64:
            complete = False
            break
        points = []
        seen = set()
        for point in level.findall(prefix+'pt'):
            used += 1
            if used > remaining:
                raise ValueError('Chart point limit exceeded')
            token = point.get('idx', '')
            value = point.find(prefix+'v')
            index = int(token) if re.fullmatch('[0-9]{1,9}', token) else None
            if index is None or index in seen or value is None or (declared is not None and index >= declared):
                complete = False
                continue
            seen.add(index)
            points.append(dict(index=index, value=text(value.text)))
        if len(points) != declared:
            complete = False
        levels.append(points)
    if not complete or not levels:
        issue('chart_multilevel_incomplete')
    return dict(levels=levels, declared_count=declared, cache_status='saved' if complete and levels else 'partial'), used


def chart_references(anchor, drawing, charts, issue):
    """Associate each chart with its own ancestor chain, including legacy bare refs."""
    states = {}
    for frame, hidden, path in walk_shapes(anchor, drawing, issue):
        if _matches(frame, drawing, 'graphicFrame'):
            for node in frame.iter():
                if _matches(node, charts, 'chart'):
                    states[node] = (hidden, path)
    default_hidden = any(_matches(node, drawing, 'cNvPr') and node.get('hidden', '').lower() in ('true', '1') for node in anchor.iter())
    for node in anchor.iter():
        if _matches(node, charts, 'chart'):
            hidden, path = states.get(node, (default_hidden, ()))
            yield node, hidden, path
