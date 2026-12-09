"""Prepare and verify footer notices in the converter's private Word input."""

from io import BytesIO
import posixpath
from xml.dom import Node, minidom
from zipfile import ZIP_DEFLATED, ZipFile

from wps_ooxml import (
    CONTENT_TYPES, R, RELATIONSHIPS, STRICT_R, STRICT_W, W, XmlBudget, _check_wps_package, _checked,
    check_archive, preflight_archive, read_part, resolve_internal_target,
)

NOTICE = '本内容由AI生成，仅供参考。'
FONT = '楷体_GB2312'
TYPES = '[Content_Types].xml'
FOOTER_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml'
XMLNS = 'http://www.w3.org/2000/xmlns/'
VARIANTS = ('default', 'first', 'even')
CONFLICTING_INDENTS = ('leftChars', 'rightChars', 'firstLineChars', 'hanging', 'hangingChars',
                      'start', 'end', 'startChars', 'endChars')
NO_SHADING = {'val': 'clear', 'color': 'auto', 'fill': 'auto'}
PARAGRAPH_PROPERTIES = (
    ('numPr', {}), ('shd', NO_SHADING), ('spacing', {'before': '0', 'after': '0', 'line': '240', 'lineRule': 'auto'}),
    ('ind', {'left': '0', 'right': '0', 'firstLine': '0'}), ('jc', {'val': 'center'}),
)
RUN_PROPERTIES = (
    ('rFonts', {'ascii': FONT, 'hAnsi': FONT, 'eastAsia': FONT, 'cs': FONT, 'hint': 'eastAsia'}),
    ('vanish', {'val': '0'}), ('webHidden', {'val': '0'}), ('color', {'val': '000000'}),
    ('sz', {'val': '21'}), ('szCs', {'val': '21'}), ('highlight', {'val': 'none'}),
    ('shd', NO_SHADING), ('specVanish', {'val': '0'}),
)


def _elements(parent, namespace, name):
    return [node for node in parent.childNodes if node.namespaceURI == namespace and node.localName == name]


def _one(parent, namespace, name):
    matches = _elements(parent, namespace, name)
    if len(matches) > 1:
        raise ValueError(f'Ambiguous Word footer markup: {name}')
    return matches[0] if matches else None


def _enabled(node, namespace):
    if node is None:
        return False
    value = node.getAttributeNS(namespace, 'val')
    if value not in ('', '0', '1', 'false', 'true', 'off', 'on'):
        raise ValueError('Unsupported Word footer setting')
    return value not in ('0', 'false', 'off')


def _matches(parent, namespace, name, attributes):
    matches = _elements(parent, namespace, name)
    return len(matches) == 1 and all(matches[0].getAttributeNS(namespace, key) == value for key, value in attributes.items())


def _notice_paragraphs(root, namespace):
    for paragraph in root.getElementsByTagNameNS(namespace, 'p'):
        texts = paragraph.getElementsByTagNameNS(namespace, 't')
        text = ''.join(node.data for item in texts for node in item.childNodes
                       if node.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE))
        if text == NOTICE:
            yield paragraph


def _compliant(paragraph, namespace):
    properties = _one(paragraph, namespace, 'pPr')
    runs = _elements(paragraph, namespace, 'r')
    if paragraph.parentNode.localName != 'ftr' or properties is None or not runs:
        return False
    if not all(_matches(properties, namespace, name, attrs) for name, attrs in PARAGRAPH_PROPERTIES if name != 'spacing'):
        return False
    if not _matches(_one(properties, namespace, 'numPr'), namespace, 'numId', {'val': '0'}):
        return False
    if any(_one(properties, namespace, 'ind').hasAttributeNS(namespace, key) for key in CONFLICTING_INDENTS):
        return False
    if _elements(properties, namespace, 'framePr'):
        return False
    for run in runs:
        formatting = _one(run, namespace, 'rPr')
        if formatting is None or not all(_matches(formatting, namespace, name, attrs) for name, attrs in RUN_PROPERTIES if name != 'rFonts'):
            return False
        fonts = _one(formatting, namespace, 'rFonts')
        color = _one(formatting, namespace, 'color')
        if (fonts is None or any(fonts.getAttributeNS(namespace, key) != FONT for key in ('ascii', 'hAnsi', 'eastAsia', 'cs'))
                or any(fonts.hasAttributeNS(namespace, key) for key in ('asciiTheme', 'hAnsiTheme', 'eastAsiaTheme', 'cstheme', 'csTheme'))
                or any(color.hasAttributeNS(namespace, key) for key in ('themeColor', 'themeTint', 'themeShade'))
                or any(node.localName not in ('rPr', 't') or node.namespaceURI != namespace
                       for node in run.childNodes if node.nodeType == Node.ELEMENT_NODE)):
            return False
    return all(node.namespaceURI == namespace and node.localName in ('pPr', 'r')
               for node in paragraph.childNodes if node.nodeType == Node.ELEMENT_NODE)


def _word_child(parent, namespace, name, attributes=None):
    node = parent.ownerDocument.createElementNS(namespace, 'noticew:' + name)
    for key, value in (attributes or {}).items():
        node.setAttributeNS(namespace, 'noticew:' + key, value)
    parent.appendChild(node)
    return node


def _append_notice(footer, namespace):
    paragraph = _word_child(footer, namespace, 'p')
    paragraph.setAttributeNS(XMLNS, 'xmlns:noticew', namespace)
    properties = _word_child(paragraph, namespace, 'pPr')
    for name, attributes in PARAGRAPH_PROPERTIES:
        child = _word_child(properties, namespace, name, attributes)
        if name == 'numPr':
            _word_child(child, namespace, 'numId', {'val': '0'})
    run = _word_child(paragraph, namespace, 'r')
    formatting = _word_child(run, namespace, 'rPr')
    for name, attributes in RUN_PROPERTIES:
        _word_child(formatting, namespace, name, attributes)
    _word_child(run, namespace, 't').appendChild(footer.ownerDocument.createTextNode(NOTICE))
    return paragraph


def _plain_notice(paragraph, namespace):
    """Only normalize an existing notice made of ordinary text runs."""
    if paragraph.parentNode.localName != 'ftr':
        return False
    for node in paragraph.childNodes:
        if node.nodeType != Node.ELEMENT_NODE:
            continue
        if node.namespaceURI != namespace or node.localName not in ('pPr', 'r'):
            return False
        if node.localName == 'r' and any(
                child.namespaceURI != namespace or child.localName not in ('rPr', 't')
                for child in node.childNodes if child.nodeType == Node.ELEMENT_NODE):
            return False
        if node.localName == 'r':
            formatting = _one(node, namespace, 'rPr')
            if formatting is not None and _elements(formatting, namespace, 'rPrChange'):
                return False
    settings = _one(paragraph, namespace, 'pPr')
    return settings is None or not any(_elements(settings, namespace, key) for key in ('sectPr', 'pPrChange'))


class _WordFooters:
    """Resolve stored Word section variants while leaving the body and unrelated parts alone."""

    def __init__(self, archive, *, update):
        self.archive = archive
        self.update = update
        self.budget = XmlBudget()
        check_archive(archive)
        self.main = _check_wps_package(archive, self.budget)
        self.names = set(archive.namelist())
        self.words = self.load(self.main)
        self.word_ns = self.words.namespaceURI
        self.rel_ns = STRICT_R if self.word_ns == STRICT_W else R
        if self.word_ns not in (W, STRICT_W):
            raise ValueError('Unsupported Word namespace for footer notice')
        folder, name = posixpath.split(self.main)
        self.rels_name = posixpath.join(folder, '_rels', name + '.rels')
        self.relationships = (self.load(self.rels_name) if self.rels_name in self.names else
                              minidom.parseString(f'<Relationships xmlns="{RELATIONSHIPS}"/>').documentElement)
        if self.relationships.namespaceURI != RELATIONSHIPS or self.relationships.localName != 'Relationships':
            raise ValueError('Invalid document relationships for footer notice')
        self.types = self.load(TYPES)
        self.replacements = {}
        self.relations = self._relations()
        self.overrides = self._overrides()
        self.sequence = 0
        self._used_paths = {name.rstrip('/').casefold() for name in self.names | self.overrides.keys()}

    def load(self, name):
        if name not in self.names:
            raise ValueError('Word footer or settings part is missing')
        return minidom.parseString(_checked(read_part(self.archive, name), budget=self.budget)).documentElement

    def _relations(self):
        relations = {}
        for node in _elements(self.relationships, RELATIONSHIPS, 'Relationship'):
            rid = node.getAttribute('Id')
            if not rid or rid in relations:
                raise ValueError('Invalid or duplicate document relationship ID')
            relations[rid] = node
        return relations

    def _overrides(self):
        result = {}
        for node in _elements(self.types, CONTENT_TYPES, 'Override'):
            name = node.getAttribute('PartName').removeprefix('/')
            kind = node.getAttribute('ContentType')
            if name in result or not name or not kind:
                raise ValueError('Invalid or duplicate Word part content type')
            result[name] = kind
        return result

    def _target(self, relation, kind):
        if (relation is None or relation.getAttribute('Type') != self.rel_ns + '/' + kind
                or relation.getAttribute('TargetMode') not in ('', 'Internal')):
            raise ValueError(f'Unsupported Word {kind} relationship')
        return resolve_internal_target(relation.getAttribute('Target'), self.main)

    def _even_pages(self):
        settings = [item for item in self.relations.values() if item.getAttribute('Type') == self.rel_ns + '/settings']
        if not settings:
            return False
        if len(settings) != 1:
            raise ValueError('Ambiguous Word settings relationship')
        root = self.load(self._target(settings[0], 'settings'))
        if root.namespaceURI != self.word_ns or root.localName != 'settings':
            raise ValueError('Invalid Word settings part')
        return _enabled(_one(root, self.word_ns, 'evenAndOddHeaders'), self.word_ns)

    def _sections(self):
        namespace = self.word_ns
        body = _one(self.words, namespace, 'body')
        if body is None:
            raise ValueError('Word main part has no body for footer notice')
        final = _one(body, namespace, 'sectPr')
        sections = []
        for section in body.getElementsByTagNameNS(namespace, 'sectPr'):
            parent = section.parentNode
            paragraph = parent.parentNode
            if parent.localName == 'pPr' and parent.namespaceURI == namespace and paragraph.localName == 'p':
                ancestor = paragraph.parentNode
                while ancestor is not body and ancestor.namespaceURI == namespace and ancestor.localName in (
                        'sdt', 'sdtContent', 'customXml', 'ins', 'moveTo'):
                    ancestor = ancestor.parentNode
                if ancestor is body:
                    sections.append(section)
        if final is None:
            if not self.update:
                raise ValueError('Missing final section for Word footer notice')
            final = _word_child(body, namespace, 'sectPr')
            final.setAttributeNS(XMLNS, 'xmlns:noticew', namespace)
            self.replacements[self.main] = self.words
        return [*sections, final]

    def _new_footer(self, section, variant):
        if not self.update:
            raise ValueError('Active Word footer has no notice part')
        while True:
            self.sequence += 1
            name = f'word/footer{self.sequence}.xml'
            rid = f'rIdFooterNotice{self.sequence}'
            if name.casefold() not in self._used_paths and rid not in self.relations:
                break
        self._used_paths.add(name.casefold())
        self.relations[rid] = self._opc_child(self.relationships, 'Relationship', Id=rid, Type=self.rel_ns + '/footer',
                                             Target=posixpath.relpath(name, posixpath.dirname(self.main) or '.'))
        self._opc_child(self.types, 'Override', PartName='/' + name, ContentType=FOOTER_TYPE)
        self.overrides[name] = FOOTER_TYPE
        reference = section.ownerDocument.createElementNS(self.word_ns, 'noticew:footerReference')
        reference.setAttributeNS(XMLNS, 'xmlns:noticew', self.word_ns)
        reference.setAttributeNS(XMLNS, 'xmlns:noticer', self.rel_ns)
        reference.setAttributeNS(self.word_ns, 'noticew:type', variant)
        reference.setAttributeNS(self.rel_ns, 'noticer:id', rid)
        successor = next((node for node in section.childNodes if node.nodeType == Node.ELEMENT_NODE
                          and (node.namespaceURI != self.word_ns or node.localName not in ('headerReference', 'footerReference'))), None)
        section.insertBefore(reference, successor)
        self.replacements.update({self.main: self.words, self.rels_name: self.relationships, TYPES: self.types})
        self.replacements[name] = minidom.parseString(f'<w:ftr xmlns:w="{self.word_ns}"/>').documentElement
        return name

    @staticmethod
    def _opc_child(parent, name, **attributes):
        prefix = (parent.prefix + ':') if parent.prefix else ''
        node = parent.ownerDocument.createElementNS(parent.namespaceURI, prefix + name)
        for key, value in attributes.items():
            node.setAttribute(key, value)
        parent.appendChild(node)
        return node

    def _visit_footer(self, name):
        root = self.replacements[name] if name in self.replacements else self.load(name)
        if root.namespaceURI != self.word_ns or root.localName != 'ftr' or self.overrides.get(name) != FOOTER_TYPE:
            raise ValueError('Invalid Word footer part or content type')
        notices = list(_notice_paragraphs(root, self.word_ns))
        if not notices and self.update:
            _append_notice(root, self.word_ns)
            self.replacements[name] = root
        elif len(notices) == 1 and self.update and not _compliant(notices[0], self.word_ns) and _plain_notice(notices[0], self.word_ns):
            replacement = _append_notice(root, self.word_ns)
            for attribute in notices[0].attributes.values():
                if attribute.name != 'xmlns:noticew':
                    replacement.setAttributeNodeNS(attribute.cloneNode(True))
            root.replaceChild(replacement, notices[0])
            self.replacements[name] = root
        elif len(notices) != 1 or not _compliant(notices[0], self.word_ns):
            raise ValueError('Word footer must contain exactly one properly formatted AI notice')

    def apply(self):
        effective = {}
        visited = set()
        even = self._even_pages()
        section_variants = []
        for section in self._sections():
            seen = set()
            for reference in _elements(section, self.word_ns, 'footerReference'):
                variant = reference.getAttributeNS(self.word_ns, 'type')
                rid = reference.getAttributeNS(self.rel_ns, 'id')
                if variant not in VARIANTS or variant in seen:
                    raise ValueError('Ambiguous Word footer variant')
                seen.add(variant)
                effective[variant] = self._target(self.relations.get(rid), 'footer')
            first = _enabled(_one(section, self.word_ns, 'titlePg'), self.word_ns)
            active = ('default',) + (('first',) if first else ()) + (('even',) if even else ())
            section_variants.append(active)
            for variant in active:
                if variant not in effective:
                    effective[variant] = self._new_footer(section, variant)
                name = effective[variant]
                if name not in visited:
                    self._visit_footer(name)
                    visited.add(name)
        return tuple(section_variants)


def _open(data):
    stream = BytesIO(data)
    preflight_archive(stream, len(data))
    return ZipFile(stream)


def verify_private_docx(data):
    """Verify all effective OOXML footer definitions and return active variants per section."""
    with _open(data) as source:
        return _WordFooters(source, update=False).apply()


def mark_private_docx(data):
    """Return an independently checked private copy, with no changes to body text."""
    with _open(data) as source:
        footers = _WordFooters(source, update=True)
        if (any(name.lower().startswith('_xmlsignatures/') for name in footers.names)
                or any('digital-signature' in kind for kind in footers.overrides.values())
                or any('digital-signature' in item.getAttribute('ContentType')
                       for item in _elements(footers.types, CONTENT_TYPES, 'Default'))):
            raise ValueError('Digitally signed documents cannot be modified for a footer notice')
        expected = footers.apply()
        if not footers.replacements:
            return data
        buffer = BytesIO()
        with ZipFile(buffer, 'w', compression=ZIP_DEFLATED) as output:
            for info in source.infolist():
                part = footers.replacements.get(info.filename)
                output.writestr(info, read_part(source, info.filename) if part is None else part.ownerDocument.toxml(encoding='utf-8'))
            for name in footers.replacements.keys() - footers.names:
                output.writestr(name, footers.replacements[name].ownerDocument.toxml(encoding='utf-8'))
    marked = buffer.getvalue()
    if verify_private_docx(marked) != expected:
        raise ValueError('Word footer variants changed during private copy serialization')
    return marked
