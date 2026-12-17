# SPDX-License-Identifier: MIT
"""Resolve only the requested internal OOXML sheet and its shared text."""
from contextlib import contextmanager
import io
import posixpath
from xml.etree.ElementTree import ParseError
from xml.parsers import expat
from zipfile import ZipFile
import zlib

from tabular_compute_query import require

NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PACKAGE = '{http://schemas.openxmlformats.org/package/2006/relationships}'


def _target(link):
    require(link.get('TargetMode', 'Internal') == 'Internal', 'External workbook part')
    raw = link.get('Target', '')
    path = posixpath.normpath(raw[1:] if raw.startswith('/') else 'xl/' + raw)
    require(raw and not path.startswith(('/', '../')) and '\\' not in path and ':' not in path, 'Unsafe workbook relationship')
    return path


def directory(package, parse, selected):
    """Resolve unambiguous names without reading or validating unrelated worksheet bodies."""
    root = parse(package.read('xl/workbook.xml'))
    rels = parse(package.read('xl/_rels/workbook.xml.rels'))
    require(root.tag == NS+'workbook' and rels.tag == PACKAGE+'Relationships', 'Expected a transitional OOXML workbook')
    links = {rel.get('Id'): rel for rel in rels}
    require(len(links) == len(rels) and all(links) and all(item.tag == PACKAGE+'Relationship' for item in rels),
            'Invalid workbook relationships')
    require(len(root.findall(NS+'sheets')) == 1 and len(root.findall(NS+'workbookPr')) <= 1, 'Ambiguous workbook metadata')
    props = root.find(NS+'workbookPr')
    date_flag = '0' if props is None else props.get('date1904', '0')
    require(date_flag in ('0', '1', 'true', 'false'), 'Unknown date epoch')
    names, paths = set(), set()
    target = None
    skipped = 0
    for sheet in root.findall(NS+'sheets/'+NS+'sheet'):
        name = sheet.get('name')
        require(name and name.casefold() not in names, 'Duplicate or missing sheet name')
        names.add(name.casefold())
        link = links.get(sheet.get('{'+REL+'}id'))
        if link is None or link.get('Type') != REL+'/worksheet' or link.get('TargetMode', 'Internal') != 'Internal':
            require(name != selected, 'Missing or unsupported worksheet relationship')
            skipped += 1
            continue
        path = _target(link)
        require(path not in paths, 'Ambiguous worksheet target')
        paths.add(path)
        if name == selected:
            target = path
        elif path not in package.NameToInfo:
            skipped += 1
    require(target and target in package.NameToInfo, 'Unknown or missing selected worksheet')
    references = [link for link in rels if link.get('Type') == REL+'/sharedStrings']
    require(len(references) <= 1, 'Ambiguous shared strings')
    shared = _target(references[0]) if references else None
    return target, shared, {'date_system': '1904' if date_flag in ('1', 'true') else '1900',
                            'unselected_sheets': len(names)-1, 'unresolved_other_sheets': skipped}


@contextmanager
def worksheet_stream(data, digest, spec, bounds, parse, validate):
    """Keep all package handles scoped to one immutable, fingerprinted query."""
    from tabular_sheet_rows import iter_rows, read_strings

    require(spec.get('sha256', digest) == digest, 'Streaming source SHA-256 mismatch')
    require(expat.version_info >= (2, 6, 0), 'Streaming requires Expat >=2.6')
    try:
        with io.BytesIO(data) as buffer, ZipFile(buffer) as package:
            validate(package)
            require(not any(part.startswith('_xmlsignatures/') or part in ('EncryptedPackage', 'EncryptionInfo')
                            for part in package.namelist()), 'Signed or encrypted workbooks are unsupported')
            target, shared, evidence = directory(package, parse, spec['sheet'])
            evidence.update(file=spec['file'], sheet=spec['sheet'], range=spec['range'], sha256=digest,
                            coverage='selected_range_only')
            strings = []
            if shared and shared in package.NameToInfo:
                try:
                    with package.open(shared) as stream:
                        strings = read_strings(stream)
                except ValueError as exc:
                    # A malformed string table invalidates every referenced index, never its numeric neighbours.
                    # Policy and resource-limit failures still stop the query.
                    if not isinstance(exc.__cause__, expat.ExpatError):
                        raise
                    evidence['unreadable_shared_strings'] = True
            elif shared:
                evidence['missing_shared_strings'] = True
            with package.open(target) as stream:
                yield iter_rows(stream, bounds, strings), evidence
    except (ParseError, expat.ExpatError, zlib.error, EOFError) as exc:
        raise ValueError('Invalid compressed data or XML in the requested worksheet package') from exc
