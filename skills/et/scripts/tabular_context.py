# SPDX-License-Identifier: MIT
"""Bounded, relationship-scoped OOXML notes and saved report structure. Never refresh caches."""
from collections import Counter
import json
import posixpath
import re
from xml.etree import ElementTree

from tabular_sheet_rows import _range_reference, saved_text

MAIN = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
STRICT = '{http://purl.oclc.org/ooxml/spreadsheetml/main}'
OFFICE = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
STRICT_REL = 'http://purl.oclc.org/ooxml/officeDocument/relationships/'
PKG = '{http://schemas.openxmlformats.org/package/2006/relationships}'
MS = 'http://schemas.microsoft.com/office/2017/10/relationships/'
THREAD = '{http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments}'
MAX_ITEMS = 10000
MAX_CHARS = 2 * 1024 * 1024


def _ref(value, *, single=False):
    if not value or not re.fullmatch(r'\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}(?::\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6})?', value):
        return None
    token = value.upper().replace('$', '')
    if single and ':' in token:
        return None
    try:
        _range_reference(token, allow_single=True)
    except ValueError:
        return None
    return token


def _id(node):
    return node.get('{'+OFFICE[:-1]+'}id') or node.get('{'+STRICT_REL[:-1]+'}id')


def _internal(base, target):
    if not target or any(symbol in target for symbol in (':', '\\', '#', '?', '%')) or target.startswith('//'):
        return None
    path = posixpath.normpath(target[1:] if target.startswith('/') else posixpath.join(posixpath.dirname(base), target))
    if path.startswith(('../', '/')) or path in ('.', '..'):
        return None
    return path


def _main(root, tag):
    return root is not None and root.tag in (MAIN+tag, STRICT+tag)


def _tag(root):
    return root.tag.split('}')[0]+'}'


def _small(value):
    if value is None:
        return None
    return saved_text(value)


def _attrs(node, keys):
    return {name: _small(node.get(name)) for name in keys if node.get(name) is not None}


def _safe_xml(read, path):
    try:
        return read(path)
    except KeyError:
        return None
    except ValueError as exc:
        if str(exc).startswith('Invalid XML:'):
            return None
        raise


def private_pivot_view(name, root):
    """Keep openpyxl from following pivot relationships. Only its private read copy is adapted."""
    if name == 'xl/workbook.xml':
        tags = [child for child in root if child.tag == MAIN+'pivotCaches']
    elif name.endswith('.rels'):
        tags = [child for child in root if child.get('Type', '').rsplit('/', 1)[-1] in ('pivotTable', 'pivotCacheDefinition', 'pivotCacheRecords')]
    else:
        return None
    if not tags:
        return None
    for node in tags:
        root.remove(node)
    return ElementTree.tostring(root, encoding='utf-8').replace(b'\r', b'&#13;')


class ReportContext:
    """One per workbook. Callers supply their security-checked XML reader and issue sink."""

    def __init__(self, workbook, part, read, issue, *, include_names=False):
        self.read = read
        self.issue = issue
        self.count = self.size = 0
        self.seen = set()
        self.people = {}
        self.names = {}
        self.loaded = {}
        self.caches = {}
        self.sheet = None
        self.threads = 0
        self.items = []
        self.exhausted = False
        self.links = self._relations(part, optional=True)
        namespace = _tag(workbook)
        names = [node.get('name') for node in workbook.findall(namespace+'sheets/'+namespace+'sheet')]
        if include_names:
            for node in workbook.findall(namespace+'definedNames/'+namespace+'definedName'):
                if node.get('hidden') in ('1', 'true') or node.get('name', '').startswith('_xlnm.'):
                    continue
                scope = node.get('localSheetId')
                if scope is not None and not (re.fullmatch('[0-9]{1,6}', scope) and int(scope) < len(names)):
                    issue('invalid_name_scope', None)
                    continue
                if node.get('name') and node.text:
                    self.names.setdefault(names[int(scope)] if scope else None, []).append(node)
        for node in workbook.findall(namespace+'pivotCaches/'+namespace+'pivotCache'):
            key = node.get('cacheId')
            if key in self.caches or not key:
                issue('ambiguous_pivot_cache', None)
                self.caches[key] = None
            else:
                self.caches[key] = self._path(self.links, _id(node), 'pivotCacheDefinition')
        for kind, path in self.links.values():
            if kind == MS+'person':
                self._people(path)

    def _relations(self, base, *, optional=False):
        part = posixpath.join(posixpath.dirname(base), '_rels', posixpath.basename(base)+'.rels')
        root = _safe_xml(self.read, part)
        if root is None or root.tag != PKG+'Relationships':
            if not optional or root is not None:
                self.issue('context_relationships_unavailable', self.sheet)
            return {}
        links = {}
        for node in root.findall(PKG+'Relationship'):
            key = node.get('Id')
            if key in links or not key:
                links[key] = ('', None)
                self.issue('ambiguous_context_relationship', self.sheet)
                continue
            path = _internal(base, node.get('Target')) if node.get('TargetMode', 'Internal') == 'Internal' else None
            links[key] = (node.get('Type'), path)
        return links

    @staticmethod
    def _path(links, key, name):
        kind, path = links.get(key, (None, None))
        return path if kind in (OFFICE+name, STRICT_REL+name) else None

    def _part(self, path, kind):
        if len(self.seen) >= 4096:
            self.exhausted = True
            self.issue('report_part_limit', self.sheet)
            return None
        if path and path not in self.seen:
            self.seen.add(path)
            root = _safe_xml(self.read, path)
            if root is not None and (root.tag == THREAD+kind if kind in ('personList', 'ThreadedComments') else _main(root, kind)):
                return root
        self.issue(kind+'_unavailable', self.sheet)
        return None

    def _add(self, kind, **fields):
        if self.exhausted:
            return
        value = {key: item for key, item in fields.items() if item is not None and item != '' and item != []}
        size = len(json.dumps(value, ensure_ascii=False))
        if self.count >= MAX_ITEMS or size > 65536 or self.size+size > MAX_CHARS:
            self.issue('report_context_limit', self.sheet)
            self.exhausted = self.count >= MAX_ITEMS or self.size+size > MAX_CHARS
            return
        self.size += size
        self.count += 1
        self.items.append({'kind': kind, 'data': value})

    def _people(self, path):
        root = self._part(path, 'personList')
        if root is None:
            return
        for person in root.findall(THREAD+'person'):
            key = person.get('id')
            if len(self.people) >= MAX_ITEMS:
                self.issue('person_limit', None)
                break
            if key:
                name = person.get('displayName', '')
                self.people[key] = None if key in self.people or len(name) > 512 else name

    def _comments(self, path):
        root = self._part(path, 'ThreadedComments')
        if root is None:
            return
        self.threads += 1
        comments = root.findall(THREAD+'threadedComment')
        if len(comments) > MAX_ITEMS:
            self.issue('threaded_comment_limit', self.sheet)
            return
        counts = Counter(node.get('id') for node in comments)
        ids = {node.get('id'): index for index, node in enumerate(comments, 1) if node.get('id') and counts[node.get('id')] == 1}
        for index, node in enumerate(comments, 1):
            cell = _ref(node.get('ref'), single=True)
            text = node.findtext(THREAD+'text')
            if not cell or text is None:
                self.issue('threaded_comment_not_read', self.sheet)
                continue
            parent = node.get('parentId')
            number = ids.get(parent)
            if parent and (not number or number == index or comments[number-1].get('ref') != node.get('ref') or comments[number-1].get('parentId')):
                self.issue('thread_parent_unresolved', self.sheet)
                number = None
            author = self.people.get(node.get('personId'))
            if not author or node.get('id') not in ids:
                self.issue('thread_identity_unresolved', self.sheet)
            self._add('threaded_comment', cell=cell, thread_part=self.threads, number=index, reply_to=number, reply_unresolved=True if parent and not number else None,
                      author=_small(author), timestamp=node.get('dT'), resolved=node.get('done'), text=_small(text))

    def _table(self, path):
        table = self._part(path, 'table')
        if table is None:
            return
        area = _ref(table.get('ref'))
        if not area:
            self.issue('table_range_invalid', self.sheet)
            return
        namespace = _tag(table)
        columns = table.findall(namespace+'tableColumns/'+namespace+'tableColumn')
        if len(columns) > 256:
            self.issue('table_column_limit', self.sheet)
        self._add('table_definition', ref=area, **_attrs(table, ('name', 'displayName', 'headerRowCount', 'totalsRowCount', 'totalsRowShown')),
                  columns=[_attrs(node, ('name', 'totalsRowFunction', 'totalsRowLabel')) for node in columns[:256]], column_count=len(columns))

    def _cache(self, pivot, path):
        key = pivot.get('cacheId')
        target = self.caches.get(key)
        refs = [link for kind, link in self._relations(path, optional=True).values() if kind in (OFFICE+'pivotCacheDefinition', STRICT_REL+'pivotCacheDefinition')]
        if not target or (refs and refs != [target]):
            self.issue('pivot_cache_unresolved', self.sheet)
            return {'status': 'unavailable'}, []
        if target in self.loaded:
            return self.loaded[target]
        cache = self._part(target, 'pivotCacheDefinition')
        if cache is None:
            return {'status': 'unavailable'}, []
        namespace = _tag(cache)
        fields = cache.findall(namespace+'cacheFields/'+namespace+'cacheField')
        info = dict(status='definition_only', freshness='unverified', records_read=False, field_count=len(fields),
                    **_attrs(cache, ('recordCount', 'refreshOnLoad', 'saveData', 'refreshedDate')))
        source = cache.find(namespace+'cacheSource')
        if source is not None:
            info['source_type'] = source.get('type')
            area = source.find(namespace+'worksheetSource')
            if area is not None and source.get('type') == 'worksheet' and not _id(area):
                info['source'] = _attrs(area, ('sheet', 'ref', 'name'))
            else:
                self.issue('pivot_source_not_resolved', self.sheet)
        else:
            self.issue('pivot_source_not_resolved', self.sheet)
        if len(fields) > 256:
            self.issue('pivot_field_limit', self.sheet)
        names = [_small(field.get('name')) for field in fields[:256]]
        if len(json.dumps([info, names], ensure_ascii=False)) > 32768:
            self.issue('pivot_metadata_limit', self.sheet)
            return {'status': 'unavailable'}, []
        self.loaded[target] = info, names
        return info, names

    def _pivot(self, path):
        pivot = self._part(path, 'pivotTableDefinition')
        if pivot is None:
            return
        namespace = _tag(pivot)
        location = pivot.find(namespace+'location')
        area = _ref(location.get('ref')) if location is not None else None
        if not area:
            self.issue('pivot_location_invalid', self.sheet)
            return
        info, names = self._cache(pivot, path)
        fields = {}
        for kind, element, index in (('rows', 'rowFields/field', 'x'), ('columns', 'colFields/field', 'x'),
                                     ('values', 'dataFields/dataField', 'fld'), ('page_filters', 'pageFields/pageField', 'fld'),
                                     ('filters', 'filters/filter', 'fld')):
            selected = []
            for node in pivot.findall(namespace+element.replace('/', '/'+namespace)):
                if len(selected) >= 256:
                    self.issue('pivot_field_limit', self.sheet)
                    break
                item = _attrs(node, (index, 'name', 'subtotal', 'showDataAs', 'item', 'type', 'stringValue1', 'stringValue2'))
                key = item.get(index, '')
                if re.fullmatch('[0-9]{1,5}', key) and int(key) < len(names):
                    item['field'] = names[int(key)]
                elif key == '-2':
                    item['field_role'] = 'values'
                else:
                    self.issue('pivot_field_unresolved', self.sheet)
                selected.append(item)
            fields[kind] = selected
        self._add('pivot_table', name=pivot.get('name'), ref=area, result_source='saved_worksheet_cells', cache=info,
                  filters_evaluated=False, cache_fields=names, **fields)

    def sheet_items(self, sheet, part, root, *, include_tables=True):
        """Extract only explicit worksheet relations and sheet-local stored notes."""
        self.sheet = sheet
        self.items = []
        if self.exhausted:
            return []
        namespace = _tag(root)
        for scope in (None, sheet):
            for node in self.names.pop(scope, []):
                self._add('defined_name', name=node.get('name'), scope=scope or 'workbook', value=_small(node.text))
        for block in root.findall(namespace+'headerFooter'):
            for child in block:
                kind = child.tag.split('}')[-1]
                if child.tag == namespace+kind and kind in ('oddHeader', 'oddFooter', 'evenHeader', 'evenFooter', 'firstHeader', 'firstFooter') and child.text:
                    self._add('print_text', section=kind, text=_small(child.text), representation='saved_header_footer_codes')
        links = self._relations(part, optional=True)
        for kind, path in links.values():
            if self.exhausted:
                break
            if kind == MS+'threadedComment':
                self._comments(path)
            elif kind in (OFFICE+'pivotTable', STRICT_REL+'pivotTable'):
                self._pivot(path)
        if include_tables:
            for node in root.findall(namespace+'tableParts/'+namespace+'tablePart'):
                if self.exhausted:
                    break
                self._table(self._path(links, _id(node), 'table'))
        for group in root.findall(namespace+'extLst'):
            for entry in group:
                tags = [entry.get('uri', '').lower(), *(str(child.tag).lower() for child in entry)]
                if any('wps.cn' in tag or 'kingsoft' in tag for tag in tags):
                    self._add('worksheet_extension', vendor='WPS', interpretation='not_decoded', affects_cell_values='unknown')
                    self.issue('wps_worksheet_extension_unverified', sheet)
        return self.items


def context_records(items, area, overlap, *, visible=None, search=None):
    """Keep source scope on paged business notes and exclude unrelated cells."""
    for item in items:
        data = item['data']
        ref = data.get('cell') or data.get('ref')
        if area and (not ref or not overlap(ref, area)):
            continue
        if visible and (not data.get('cell') or not visible(data['cell'])):
            continue
        if search and search not in json.dumps(data, ensure_ascii=False).casefold():
            continue
        yield item
