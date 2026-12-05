"""Add and verify the visible notice on a Word delivery candidate."""

from copy import deepcopy

from docx.opc.oxml import serialize_part_xml
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from tl_format_guard import verify_xml_preserved
from tl_package import Package


NOTICE = '本内容由AI生成，仅供参考。'


def _notice_paragraphs(body):
    for paragraph in body.findall(qn('w:p')):
        runs = paragraph.findall(qn('w:r'))
        visibility = [node for run in runs for node in run.findall(f'{qn("w:rPr")}/*')
                      if node.tag in (qn('w:vanish'), qn('w:webHidden'))]
        if any(node.get(qn('w:val'), 'true') not in ('0', 'false', 'off') for node in visibility):
            continue
        text = ''.join(node.text or '' for run in runs for node in run.findall(qn('w:t')))
        if text.strip() == NOTICE:
            yield paragraph


def _element(parent, name, **attributes):
    node = OxmlElement('w:' + name)
    for key, value in attributes.items():
        node.set(qn('w:' + key), value)
    parent.append(node)
    return node


def apply_ai_notice(data):
    """Append one independent paragraph before the final section properties."""
    package = Package(data)
    original = package.xml(package.main)
    body = original.find(qn('w:body'))
    existing = list(_notice_paragraphs(body))
    if len(existing) == 1:
        return data
    if existing:
        raise ValueError('Keep a single visible AI generation notice in the document')
    if any(name.lower().startswith('_xmlsignatures/') or 'digital-signature' in kind
           for name, kind in package.types.items()):
        raise ValueError('Digitally signed documents cannot receive a new AI generation notice')

    root = deepcopy(original)
    body = root.find(qn('w:body'))
    paragraph = OxmlElement('w:p')
    settings = _element(paragraph, 'pPr')
    numbering = _element(settings, 'numPr')
    _element(numbering, 'numId', val='0')
    _element(settings, 'spacing', before='120', after='0', line='240', lineRule='auto')
    _element(settings, 'ind', left='0', right='0', firstLine='0')
    _element(settings, 'jc', val='left')
    run = _element(paragraph, 'r')
    formatting = _element(run, 'rPr')
    _element(formatting, 'vanish', val='0')
    _element(formatting, 'webHidden', val='0')
    _element(formatting, 'color', val='404040')
    _element(formatting, 'sz', val='22')
    _element(formatting, 'szCs', val='22')
    _element(run, 't').text = NOTICE

    section = body.find(qn('w:sectPr'))
    body.insert(body.index(section) if section is not None else len(body), paragraph)
    result = package.overlay({package.main: serialize_part_xml(root)})
    verified = Package(result)
    roundtrip = verified.xml(verified.main)
    roundtrip_body = roundtrip.find(qn('w:body'))
    notices = list(_notice_paragraphs(roundtrip_body))
    remaining = [node for node in roundtrip_body if node.tag != qn('w:sectPr')]
    if len(notices) != 1 or not remaining or notices[0] is not remaining[-1]:
        raise ValueError('AI generation notice did not survive Word candidate readback')
    roundtrip_body.remove(notices[0])
    verify_xml_preserved(original, roundtrip)
    return result
