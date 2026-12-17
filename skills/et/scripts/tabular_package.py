# SPDX-License-Identifier: MIT
"""Resolve only the requested internal OOXML sheet and its shared text."""
from contextlib import contextmanager, ExitStack
import io
import os
import posixpath
from xml.etree.ElementTree import ParseError
from xml.parsers import expat
from zipfile import BadZipFile, ZipFile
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


def directory(package, parse, selected, *, probe=None, parts=None):
    """Resolve unambiguous names without reading or validating unrelated worksheet bodies."""
    root, rels = parts or (parse(package.read('xl/workbook.xml')), parse(package.read('xl/_rels/workbook.xml.rels')))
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
        if probe is not None and path in package.NameToInfo:
            probe.names.append(name)
            if selected is None:
                selected = name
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


class Workbook:
    """Scope shared immutable inputs to one batch, never to a process or file name."""

    def __init__(self, resources):
        self.resources = resources
        self.identity = self.biff_sst = self.biff_wanted = None
        self.source = self.package = self.parts = self.store = self.records = self.compound = None
        self.prefix = ()
        self.columns = {}
        self.strings = {}
        self.text_size = 0
        self.stats = dict(snapshots=0, package_checks=0, directory_reads=0, string_scans=0, string_hits=0, biff_frames=0)

    @staticmethod
    def identity_of(name):
        """Capture file identity without retaining the workbook payload."""
        from tabular_result_input import bare_name
        info = os.stat(bare_name(name), follow_symlinks=False)
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    def verify(self, name):
        """Reject replacements after the snapshot without rereading the payload."""
        if self.identity is not None:
            require(self.identity == self.identity_of(name), 'Workbook changed during batch')

    def snapshot(self, loader, spec, limit):
        """Validate the identity before starting any per-sheet work."""
        if self.source is None:
            self.identity = self.identity_of(spec['file'])
            data, digest = loader(spec['file'], limit=limit)
            require(digest == spec['sha256'], 'Workbook SHA-256 mismatch')
            self.source = (data, digest)
            self.stats['snapshots'] += 1
        self.verify(spec['file'])
        return self.source

    def open_package(self, data, validate, parse):
        """Publish a package only after all workbook-level checks succeed."""
        if self.package is None:
            buffer = self.resources.enter_context(io.BytesIO(data))
            package = self.resources.enter_context(ZipFile(buffer))
            validate(package)
            require(not any(part.startswith('_xmlsignatures/') or part in ('EncryptedPackage', 'EncryptionInfo')
                            for part in package.namelist()), 'Signed or encrypted workbooks are unsupported')
            self.stats['package_checks'] += 1
            self.parts = (parse(package.read('xl/workbook.xml')), parse(package.read('xl/_rels/workbook.xml.rels')))
            self.stats['directory_reads'] += 1
            self.package = package
        return self.package

    def read_shared(self, shared, wanted):
        """Reuse overlapping projections. Keep a bounded subset, never cache broken tables."""
        from tabular_sheet_rows import read_strings
        missing = wanted - self.strings.keys()
        self.stats['string_hits'] += len(wanted)-len(missing)
        values = {key: self.strings[key] for key in wanted if key in self.strings}
        if missing or not self.stats['string_scans']:
            with self.package.open(shared) as stream:
                extra = read_strings(stream, wanted=missing)
                self.stats['string_scans'] += 1
            values.update(extra)
            for key, value in extra.items():
                if len(self.strings) >= 65536 or self.text_size+len(value) > 2097152:
                    break
                self.strings[key] = value
                self.text_size += len(value)
        return values


def _inputs(book, parse, spec, catalog, evidence, shared, strings):
    """Resolve only requested scalar literals, reading each referenced sheet to EOF."""
    from tabular_sheet_rows import iter_rows, scan_references
    requests = catalog.requests(spec, evidence['date_system'])
    for name, points in requests.items():
        try:
            target, _, _ = directory(book.package, parse, name, parts=book.parts)
            rows, cols = zip(*points)
            bounds = min(rows), min(cols), max(rows), max(cols)
            values = strings
            if shared and shared in book.package.NameToInfo:
                with book.package.open(target) as stream:
                    _, wanted = scan_references(stream, bounds)
                values = book.read_shared(shared, wanted)
            with book.package.open(target) as stream:
                catalog.collect(name, points, iter_rows(stream, bounds, values))
        except (ValueError, BadZipFile, ParseError, expat.ExpatError, zlib.error, EOFError):
            # A broken condition source cannot make an otherwise readable amount disappear.
            continue


@contextmanager
def worksheet_stream(data, digest, spec, bounds, parse, validate, *, probe=None):
    """Keep all package handles scoped to one immutable, fingerprinted query."""
    from tabular_sheet_rows import iter_rows, scan_merges, scan_references

    require(spec.get('sha256', digest) == digest, 'Streaming source SHA-256 mismatch')
    require(expat.version_info >= (2, 6, 0), 'Streaming requires Expat >=2.6')
    try:
        with ExitStack() as resources:
            book = spec.get('_book') or Workbook(resources)
            package = book.open_package(data, validate, parse)
            target, shared, evidence = directory(package, parse, spec['sheet'], probe=probe, parts=book.parts)
            if probe is not None:
                spec['sheet'] = spec['sheet'] or probe.names[0]
            evidence.update(file=spec['file'], sheet=spec['sheet'], range=spec['range'], sha256=digest,
                            coverage='selected_range_only')
            from tabular_xml_isolation import MAX_BYTES, isolate
            patched = None
            if probe is None and not spec.get('_batch') and package.getinfo(target).file_size <= MAX_BYTES:
                payload, notes = isolate(package.read(target), stream=True)
                if notes:
                    patched = payload
                    evidence.update(source_status='partial', xml_isolation=dict(count=len(notes), examples=notes[:8]))

            def open_sheet():
                return io.BytesIO(patched) if patched is not None else package.open(target)

            strings = []
            merges = None
            wanted = set()
            catalog = None
            if spec.get('_batch'):
                from tabular_controls import Catalog
                catalog = Catalog()
                evidence['_catalog'] = catalog
            if probe is not None or shared and shared in package.NameToInfo:
                with open_sheet() as stream:
                    merges, wanted = scan_references(stream, bounds, extent=probe, catalog=catalog)
            if shared and shared in package.NameToInfo:
                if probe is not None:
                    wanted.update(index for _, index in probe.last_shared.values())
                evidence['shared_strings_requested'] = len(wanted)
                try:
                    strings = book.read_shared(shared, wanted)
                    evidence['shared_strings_retained'] = len(strings)
                    if probe is not None:
                        for col, (row, index) in probe.last_shared.items():
                            probe.text_marker(row, col, strings.get(index))
                except ValueError as exc:
                    # A malformed string table invalidates every referenced index, never its numeric neighbours.
                    # Policy and resource-limit failures still stop the query.
                    if not isinstance(exc.__cause__, expat.ExpatError):
                        raise
                    evidence['unreadable_shared_strings'] = True
            elif shared:
                evidence['missing_shared_strings'] = True
            from tabular_units import is_business
            business = is_business(spec)
            if merges is None and (business or spec.get('fill_merged') or ':' in str(spec['header_rows'])):
                with open_sheet() as stream:
                    merges = scan_merges(stream, bounds, catalog=catalog)
            if catalog is not None:
                _inputs(book, parse, spec, catalog, evidence, shared, strings)
            if merges is not None:
                evidence['_merges'] = merges
            from tabular_formula import STRICT
            capture = spec.get('formulas') in STRICT or spec.get('_trust')
            if capture:
                settings = book.parts[0].findall(NS+'calcPr')
                require(len(settings) <= 1 and all(node.get('fullPrecision', '1') in ('1', 'true') for node in settings),
                        'Unsupported workbook precision settings')
            with open_sheet() as stream:
                capture_data = evidence if spec.get('_batch') else {'strict': True} if capture else None
                if business:
                    from tabular_units import read_styles
                    styles = read_styles(package, book.parts[1], parse, NS, REL, _target)
                    capture_data = dict(strict=True, styles=styles, formats=evidence.setdefault('_formats', {}))
                values = iter_rows(stream, bounds, strings, merges=merges, batch_evidence=capture_data)
                if merges is None:
                    values = _diagnose_inline_merge(values, open_sheet, bounds, spec, strings, evidence)
                yield values, evidence
    except (ParseError, expat.ExpatError, zlib.error, EOFError) as exc:
        raise ValueError('Invalid compressed data or XML in the requested worksheet package') from exc


def _diagnose_inline_merge(values, open_sheet, bounds, spec, strings, evidence):
    """Only on a late merge rejection, check the same bounded snapshot for a useful explanation."""
    try:
        yield from values
    except ValueError as exc:
        if str(exc) != 'Merged cells overlap selection':
            raise
        top, left, bottom, right = bounds
        if (bottom-top+1)*(right-left+1) > 200000 or right-left >= 256 or ':' in str(spec['header_rows']):
            raise
        from tabular_sheet_rows import iter_rows, scan_merges
        from tabular_guidance import selection_error
        first = int(spec['header_rows'])
        with open_sheet() as stream:
            spans = scan_merges(stream, bounds)
        if all(first <= start and end <= bottom and low >= left and high <= right for start, low, end, high in spans):
            raise
        header = {}
        with open_sheet() as stream:
            for row, cells in iter_rows(stream, bounds, strings, merges=spans):
                if row == first:
                    header[first] = cells
        metadata = dict(evidence, header_rows=[first, first])
        raise selection_error('Clipped merge in selection', spec, bounds, header, spans, metadata) from exc
