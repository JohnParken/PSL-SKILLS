#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Encoding-aware, DTD-free XML parsing shared by XLSX entrypoints."""
from xml.parsers import expat
from xml.dom import minidom
from xml.etree import ElementTree as ET


def parse_xml(data, *, dom=False):
    """Reject declarations before either tree builder can expand entities."""
    parser = expat.ParserCreate()

    def reject(*args):
        raise ValueError("DTD/entity declarations are not supported")

    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    try:
        parser.Parse(data, True)
    except expat.ExpatError as exc:
        raise ValueError("Invalid XML: " + str(exc)) from exc
    return minidom.parseString(data) if dom else ET.fromstring(data)


_SHEET_NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'


def spreadsheet_text(container):
    """Join only base text in document order, excluding phonetics and extension data."""
    if container is None:
        return ''
    pieces = []
    for child in container:
        if child.tag == _SHEET_NS+'t':
            pieces.append(child.text or '')
        elif child.tag == _SHEET_NS+'r':
            pieces.extend(part.text or '' for part in child.findall(_SHEET_NS+'t'))
    return ''.join(pieces)


def saved_boolean(text):
    """Accept numeric and lexical booleans only in boolean cells."""
    value = text.strip(' \t\r\n')
    if value not in ('1', '0', 'true', 'false'):
        raise ValueError('Invalid boolean value')
    return value in ('1', 'true')


def reader_part(root):
    """Adapt already validated parts for openpyxl's numeric-only boolean and rich text readers."""
    namespace = _SHEET_NS
    changed = False
    if root.tag == namespace+'worksheet':
        for cell in root.iter(namespace+'c'):
            if cell.get('t') == 'b':
                value = cell.find(namespace+'v')
                if value is not None and value.text is not None and value.text not in ('0', '1'):
                    value.text = '1' if saved_boolean(value.text) else '0'
                    changed = True
        strings = root.iter(namespace+'is')
    elif root.tag == namespace+'sst':
        strings = root.iter(namespace+'si')
    else:
        return None
    for item in strings:
        if item.find(namespace+'t') is None or len(item) < 2:
            continue
        if item.find(namespace+'r') is None and len(item.findall(namespace+'t')) == 1:
            continue
        text = spreadsheet_text(item)
        item[:] = [child for child in item if child.tag not in (namespace+'t', namespace+'r')]
        node = ET.Element(namespace+'t')
        node.text = text
        item.insert(0, node)
        changed = True
    if changed:
        return ET.tostring(root, encoding='utf-8').replace(b'\r', b'&#13;')
    return None


def reader_bytes(data, replacements):
    """Supply only a private read adapter. Never change the snapshot or its digest."""
    if not replacements:
        return data
    from io import BytesIO
    from zipfile import ZipFile, ZIP_DEFLATED
    with BytesIO(data) as source, BytesIO() as buffer:
        with ZipFile(source) as original, ZipFile(buffer, 'w', compression=ZIP_DEFLATED) as target:
            for name in original.namelist():
                target.writestr(name, replacements[name] if name in replacements else original.read(name))
        return buffer.getvalue()
