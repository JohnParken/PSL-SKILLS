"""Place and verify the visible AI notice on WPS delivery candidates."""

from io import BytesIO
from xml.dom import minidom
from zipfile import ZipFile

from wps_rtf_builder import RtfParagraph


NOTICE = '本内容由AI生成，仅供参考。'


def notice_count(payload):
    return sum((item['text'] if isinstance(item, dict) else item).strip() == NOTICE
               for item in payload.get('paragraphs', []))


def verify_notice(payload):
    if notice_count(payload) != 1:
        raise ValueError('Expected one visible AI generation notice in WPS readback')


def ensure_rtf_notice(document):
    count = sum(''.join(run.text for run in item.runs).strip() == NOTICE
                for item in document.elements if isinstance(item, RtfParagraph))
    if count > 1:
        raise ValueError('Keep a single visible AI generation notice in the document')
    if not count:
        paragraph = RtfParagraph(align='left', first_line_indent_chars=0, space_before_pt=6)
        document.add_paragraph(paragraph.add_text(NOTICE, size_pt=11))


def mark_private_docx(data):
    """Prepare a marked private input for the existing LibreOffice converter."""
    from wps_ooxml import STRICT_W, W, XmlBudget, _check_wps_package, _checked, check_archive, read_part

    with ZipFile(BytesIO(data)) as source:
        check_archive(source)
        main = _check_wps_package(source, XmlBudget())
        with minidom.parseString(_checked(read_part(source, main))) as document:
            namespace = document.documentElement.namespaceURI
            if namespace not in (STRICT_W, W):
                raise ValueError('Unsupported Word namespace for AI notice')
            body = next((item for item in document.documentElement.childNodes
                         if item.namespaceURI == namespace and item.localName == 'body'), None)
            if body is None:
                raise ValueError('Word main part has no body for AI notice')
            prefix = body.prefix + ':' if body.prefix else ''

            def element(parent, name, **attributes):
                # Attributes require a namespace prefix even when elements use the default namespace.
                node = document.createElementNS(namespace, prefix + name)
                for key, value in attributes.items():
                    node.setAttributeNS(namespace, 'noticew:' + key, value)
                parent.appendChild(node)
                return node

            paragraph = document.createElementNS(namespace, prefix + 'p')
            paragraph.setAttributeNS('http://www.w3.org/2000/xmlns/', 'xmlns:noticew', namespace)
            settings = element(paragraph, 'pPr')
            element(settings, 'spacing', before='120', after='0')
            element(settings, 'ind', left='0', firstLine='0')
            element(settings, 'jc', val='left')
            run = element(paragraph, 'r')
            element(element(run, 'rPr'), 'sz', val='22')
            element(run, 't').appendChild(document.createTextNode(NOTICE))
            section = next((item for item in body.childNodes
                            if item.namespaceURI == namespace and item.localName == 'sectPr'), None)
            body.insertBefore(paragraph, section)
            main_bytes = document.toxml(encoding='utf-8')

        buffer = BytesIO()
        with ZipFile(buffer, 'w') as output:
            for info in source.infolist():
                output.writestr(info, main_bytes if info.filename == main else source.read(info))
        return buffer.getvalue()
