"""Check the active footer notice and preserve document content and OPC parts."""

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from docx.enum.section import WD_SECTION
from docx.opc.oxml import serialize_part_xml
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree


SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import tl_docx
from tl_ai_notice import FOOTER_CONTENT_TYPE, NOTICE, apply_ai_notice, verify_ai_notice
from tl_format_guard import verify_xml_preserved
from tl_package import CT, OFFICE_REL, REL, TYPES, Package, rels_member


SCRIPT = SCRIPTS / 'tl_docx.py'


def document_bytes(*, sections=1, first_page_sections=(), even_and_odd=False, paragraphs=("正文",)):
    document = Document()
    for value in paragraphs:
        document.add_paragraph(value)
    for _ in range(sections - 1):
        document.add_section(WD_SECTION.NEW_PAGE)
    for index in first_page_sections:
        document.sections[index].different_first_page_header_footer = True
    document.settings.odd_and_even_pages_header_footer = even_and_odd
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


def footer_xml(*, text=None, page_field=False, notice=False, duplicate_notice=False):
    footer = OxmlElement('w:ftr')
    if text is not None or page_field:
        paragraph = OxmlElement('w:p')
        if text:
            run = OxmlElement('w:r')
            node = OxmlElement('w:t')
            node.text = text
            run.append(node)
            paragraph.append(run)
        if page_field:
            for tag, value in (('fldChar', 'begin'), ('instrText', 'PAGE'), ('fldChar', 'separate')):
                run = OxmlElement('w:r')
                node = OxmlElement('w:' + tag)
                if tag == 'fldChar':
                    node.set(qn('w:fldCharType'), value)
                else:
                    node.text = value
                run.append(node)
                paragraph.append(run)
            result = OxmlElement('w:r')
            display = OxmlElement('w:t')
            display.text = '1'
            result.append(display)
            paragraph.append(result)
            end_run = OxmlElement('w:r')
            end = OxmlElement('w:fldChar')
            end.set(qn('w:fldCharType'), 'end')
            end_run.append(end)
            paragraph.append(end_run)
        footer.append(paragraph)
    if notice:
        footer.append(notice_paragraph())
    if duplicate_notice:
        footer.append(notice_paragraph())
    return footer


def notice_paragraph():
    paragraph = OxmlElement('w:p')
    run = OxmlElement('w:r')
    text = OxmlElement('w:t')
    text.text = NOTICE
    run.append(text)
    paragraph.append(run)
    return paragraph


def install_footers(data, parts):
    package = Package(data)
    relations_name = rels_member(package.main)
    relations = deepcopy(package.xml(relations_name))
    content_types = deepcopy(package.xml(TYPES))
    used = set(package.relations(package.main))
    references = {}
    replacements = {}
    for index, (name, footer) in enumerate(parts.items(), start=1):
        rid = f'rIdNotice{index}'
        while rid in used:
            rid += 'x'
        used.add(rid)
        relationship = etree.Element(REL + 'Relationship')
        relationship.set('Id', rid)
        relationship.set('Type', OFFICE_REL + 'footer')
        relationship.set('Target', Path(name).name)
        relations.append(relationship)
        override = etree.Element(CT + 'Override')
        override.set('PartName', '/' + name)
        override.set('ContentType', 'application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml')
        content_types.append(override)
        replacements[name] = serialize_part_xml(footer)
        references[name] = rid
    replacements[relations_name] = serialize_part_xml(relations)
    replacements[TYPES] = serialize_part_xml(content_types)
    return Package(package.overlay(replacements)), references


def sections(package):
    body = package.xml(package.main).find(qn('w:body'))
    result = []
    for child in body:
        if child.tag == qn('w:p'):
            properties = child.find(qn('w:pPr'))
            section = properties.find(qn('w:sectPr')) if properties is not None else None
            if section is not None:
                result.append(section)
        elif child.tag == qn('w:sectPr'):
            result.append(child)
    return result


def add_reference(section, variant, rid):
    reference = OxmlElement('w:footerReference')
    reference.set(qn('w:type'), variant)
    reference.set(qn('r:id'), rid)
    index = 0
    for child in section:
        if child.tag in (qn('w:headerReference'), qn('w:footerReference')):
            index += 1
        else:
            break
    section.insert(index, reference)


def add_references(package, references_by_section):
    root = deepcopy(package.xml(package.main))
    body = root.find(qn('w:body'))
    current_sections = []
    for child in body:
        if child.tag == qn('w:p'):
            properties = child.find(qn('w:pPr'))
            section = properties.find(qn('w:sectPr')) if properties is not None else None
            if section is not None:
                current_sections.append(section)
        elif child.tag == qn('w:sectPr'):
            current_sections.append(child)
    for index, variants in references_by_section.items():
        for variant, name in variants.items():
            add_reference(current_sections[index], variant, package.relationships_for_test[name])
    return package.overlay({package.main: serialize_part_xml(root)})


class AINoticeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='tl-docx-notice-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.environment = {**os.environ, 'ROUTER_CONFIG_VARIABLES': json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': 'docx-notice'}]})}

    def command(self, *arguments, spec=None):
        result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPT), *arguments],
                                cwd=self.root, env=self.environment,
                                input=json.dumps(spec, ensure_ascii=False) if spec is not None else None,
                                encoding='utf-8', capture_output=True, timeout=25, check=False)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def package_with_footer_references(self, data, footers, references_by_section):
        package, references = install_footers(data, footers)
        package.relationships_for_test = references
        return Package(add_references(package, references_by_section))

    def test_create_edit_and_repeated_notice_keep_body_and_archive(self):
        spec = {'blocks': [{'type': 'title', 'text': '记录'}, {'type': 'paragraph', 'text': NOTICE},
                           {'type': 'paragraph', 'text': '原始内容'}]}
        self.command('create', 'original.docx', spec=spec)
        created = self.command('create', 'marked.docx', '--ai-notice', spec=spec)
        edited = self.command('edit', 'marked.docx', 'edited.docx', '--ai-notice', spec={
            'operations': [{'type': 'replace_run_text', 'paragraph_index': 3, 'run_index': 0,
                            'expected_text': '原始内容', 'expected_run_text': '原始内容', 'text': '更新内容'}]})

        with ZipFile(self.root / 'original.docx') as original, ZipFile(self.root / 'marked.docx') as marked:
            changed = {name for name in original.namelist()
                       if original.read(name) != marked.read(name)}
            self.assertEqual({'word/document.xml', 'word/_rels/document.xml.rels', '[Content_Types].xml'}, changed)
            self.assertEqual({'word/footer1.xml'}, set(marked.namelist()) - set(original.namelist()))
        for name, receipt, body in (('marked.docx', created, ['记录', '', NOTICE, '原始内容']),
                                    ('edited.docx', edited, ['记录', '', NOTICE, '更新内容'])):
            path = self.root / name
            document = Document(path)
            self.assertEqual(body, [paragraph.text for paragraph in document.paragraphs])
            self.assertEqual([NOTICE], [paragraph.text for paragraph in document.sections[0].footer.paragraphs])
            self.assertTrue(receipt['ai_notice_verified'])
            self.assertTrue(receipt['archive_verified'])
            self.assertEqual(receipt['sha256'], sha256(path.read_bytes()).hexdigest())
            self.assertEqual(path.read_bytes(), (self.root / 'output' / 'docx-notice' / name).read_bytes())
            self.assertEqual(path.read_bytes(), apply_ai_notice(path.read_bytes()))
            self.assertEqual({'status': 'verified', 'active_footer_parts': 1, 'notices': 1},
                             verify_ai_notice(path.read_bytes()))

    def test_cover_notice_stays_in_body_and_footer_gets_its_own_notice(self):
        self.command('create', 'cover.docx', '--ai-notice', spec={'blocks': [
            {'type': 'title', 'text': '封面'}, {'type': 'paragraph', 'text': NOTICE},
            {'type': 'paragraph', 'text': '报告正文'},
        ]})
        document = Document(self.root / 'cover.docx')
        self.assertEqual(['封面', '', NOTICE, '报告正文'], [paragraph.text for paragraph in document.paragraphs])
        self.assertEqual([NOTICE], [paragraph.text for paragraph in document.sections[0].footer.paragraphs])

    def test_replace_comments_and_repack_writer_paths_keep_footer_notice(self):
        self.command('create', 'source.docx', spec={'blocks': [{'type': 'paragraph', 'text': '原始内容'}]})
        bundle = self.command('unpack', 'source.docx')
        self.assertEqual('tl-docx-parts-v1', bundle['schema'])
        cases = (
            ('replace', ('source.docx', 'replaced.docx', '--exact-name', '--ai-notice'),
             {'replacements': [{'old': '原始内容', 'new': '替换内容'}]}),
            ('comments', ('source.docx', 'commented.docx', '--exact-name', '--ai-notice'),
             {'action': 'add', 'paragraph_index': 0, 'expected_text': '原始内容', 'anchor_text': '原始内容',
              'text': '请核对', 'author': '审阅人'}),
            ('repack', ('source.docx', 'repacked.docx', '--exact-name', '--ai-notice'), bundle),
        )
        for action, arguments, specification in cases:
            with self.subTest(action=action):
                receipt = self.command(action, *arguments, spec=specification)
                self.assertTrue(receipt['ai_notice_verified'])
                self.assertTrue(receipt['archive_verified'])
                data = (self.root / arguments[1]).read_bytes()
                self.assertEqual(1, verify_ai_notice(data)['active_footer_parts'])
                self.assertEqual('verified', tl_docx.validate(Package(data))['status'])
                self.assertEqual([NOTICE], [paragraph.text for paragraph in Document(BytesIO(data))
                                             .sections[0].footer.paragraphs])

    def test_new_footer_is_independent_and_has_required_format(self):
        source = document_bytes(paragraphs=(NOTICE, '正文'))
        original = Package(source)
        marked = apply_ai_notice(source)
        package = Package(marked)
        self.assertEqual(['本内容由AI生成，仅供参考。', '正文'],
                         [paragraph.text for paragraph in Document(BytesIO(marked)).paragraphs])
        self.assertEqual({'status': 'verified', 'active_footer_parts': 1, 'notices': 1},
                         verify_ai_notice(marked))
        relation = next(item for item in package.relations(package.main).values()
                        if item['type'] == OFFICE_REL + 'footer')
        footer = package.xml(relation['target'])
        paragraph = footer.find(qn('w:p'))
        self.assertTrue(_assert_notice_style(self, paragraph))
        self.assertEqual(FOOTER_CONTENT_TYPE, package.types[relation['target']])
        self.assertEqual({'word/document.xml', 'word/_rels/document.xml.rels', '[Content_Types].xml'},
                         {name for name in original.names if original.read(name) != package.read(name)})
        self.assertEqual(marked, apply_ai_notice(marked))
        self.assertEqual('verified', tl_docx.validate(package)['status'])

    def test_existing_page_field_and_footer_payload_are_preserved(self):
        data = document_bytes()
        package = Package(data)
        footer_name = 'word/footer1.xml'
        package, references = install_footers(data, {footer_name: footer_xml(text='页码 ', page_field=True)})
        package.relationships_for_test = references
        source = Package(add_references(package, {0: {'default': footer_name}}))
        before = deepcopy(source.xml(footer_name))
        result = Package(apply_ai_notice(source.data))
        after = deepcopy(result.xml(footer_name))
        notice = next(node for node in after.findall(qn('w:p')) if _para_text(node) == NOTICE)
        after.remove(notice)
        verify_xml_preserved(before, after)
        self.assertEqual(['页码 1', NOTICE], [_para_text(node) for node in result.xml(footer_name).findall(qn('w:p'))])
        self.assertEqual(['PAGE'], [node.text for node in result.xml(footer_name).iter(qn('w:instrText'))])
        self.assertEqual('verified', tl_docx.validate(result)['status'])

    def test_section_inheritance_inactive_first_reference_and_part_identity_dedup(self):
        data = document_bytes(sections=3, first_page_sections=(1, 2), even_and_odd=True)
        footers = {'word/footer1.xml': footer_xml(text='first footer'),
                   'word/footer2.xml': footer_xml(text='even footer'),
                   'word/footer3.xml': footer_xml(text='later default')}
        package = self.package_with_footer_references(
            data, footers, {0: {'first': 'word/footer1.xml', 'even': 'word/footer2.xml'},
                            1: {'default': 'word/footer3.xml'}})
        before = Package(package.data)
        first_reference = before.related(before.main, sections(before)[0].find(
            qn('w:footerReference')).get(qn('r:id')))
        marked = Package(apply_ai_notice(package.data))
        report = verify_ai_notice(marked.data)
        self.assertEqual(4, report['active_footer_parts'])
        self.assertEqual(4, report['notices'])
        effective = {variant: None for variant in ('default', 'first', 'even')}
        targets = []
        for section in sections(marked):
            for node in section.findall(qn('w:footerReference')):
                relation = marked.related(marked.main, node.get(qn('r:id')))
                effective[node.get(qn('w:type'))] = relation['target']
            targets.extend(effective[variant] for variant in ('default', 'even'))
            if _enabled_title(section):
                targets.append(effective['first'])
        self.assertEqual(4, len(set(targets)))
        self.assertEqual(first_reference['target'], marked.related(
            marked.main, sections(marked)[0].find(qn('w:footerReference')).get(qn('r:id')))['target'])
        for target in set(targets):
            self.assertEqual(1, sum(_para_text(node) == NOTICE for node in marked.xml(target).iter(qn('w:p'))))
        self.assertEqual(marked.data, apply_ai_notice(marked.data))

    def test_active_first_variant_without_earlier_reference_is_created_before_later_override(self):
        data = document_bytes(sections=2, first_page_sections=(0, 1))
        package = self.package_with_footer_references(
            data, {'word/footer1.xml': footer_xml(text='later first footer')},
            {1: {'first': 'word/footer1.xml'}})
        marked = Package(apply_ai_notice(package.data))
        self.assertEqual(3, verify_ai_notice(marked.data)['active_footer_parts'])
        section_list = sections(marked)
        first_refs = [node for section in section_list for node in section.findall(qn('w:footerReference'))
                      if node.get(qn('w:type')) == 'first']
        self.assertEqual(2, len(first_refs))
        first_targets = [marked.related(marked.main, node.get(qn('r:id')))['target'] for node in first_refs]
        self.assertNotEqual(first_targets[0], first_targets[1])
        self.assertIn('本内容由AI生成，仅供参考。', [_para_text(node) for node in marked.xml(first_targets[0]).iter(qn('w:p'))])

    def test_noncompliant_simple_notice_is_normalized_without_replacing_text(self):
        data = document_bytes(paragraphs=(NOTICE, '正文'))
        footer = footer_xml(notice=True)
        paragraph = footer.find(qn('w:p'))
        properties = OxmlElement('w:pPr')
        alignment = OxmlElement('w:jc')
        alignment.set(qn('w:val'), 'left')
        indentation = OxmlElement('w:ind')
        indentation.set(qn('w:left'), '720')
        shading = OxmlElement('w:shd')
        shading.set(qn('w:val'), 'clear')
        shading.set(qn('w:fill'), '000000')
        properties.extend((indentation, alignment, shading))
        paragraph.insert(0, properties)
        run_properties = OxmlElement('w:rPr')
        highlight = OxmlElement('w:highlight')
        highlight.set(qn('w:val'), 'black')
        run_shading = OxmlElement('w:shd')
        run_shading.set(qn('w:val'), 'clear')
        run_shading.set(qn('w:fill'), '000000')
        color = OxmlElement('w:color')
        color.set(qn('w:val'), '404040')
        run_properties.extend((color, highlight, run_shading))
        paragraph.find(qn('w:r')).insert(0, run_properties)
        package, references = install_footers(data, {'word/footer1.xml': footer})
        package.relationships_for_test = references
        source = Package(add_references(package, {0: {'default': 'word/footer1.xml'}}))
        marked_data = apply_ai_notice(source.data)
        marked = Package(marked_data)
        notices = [node for node in marked.xml('word/footer1.xml').iter(qn('w:p')) if _para_text(node) == NOTICE]
        self.assertEqual(1, len(notices))
        self.assertTrue(_assert_notice_style(self, notices[0]))
        self.assertEqual(marked_data, apply_ai_notice(marked_data))
        self.assertEqual([NOTICE, '正文'], [paragraph.text for paragraph in Document(BytesIO(marked_data)).paragraphs])

    def test_duplicate_and_complex_footer_notices_fail_closed(self):
        for footer in (footer_xml(notice=True, duplicate_notice=True), _complex_notice_footer(),
                       _nested_notice_footer(), _framed_notice_footer()):
            with self.subTest(footer=footer):
                data = document_bytes()
                package, references = install_footers(data, {'word/footer1.xml': footer})
                package.relationships_for_test = references
                package = Package(add_references(package, {0: {'default': 'word/footer1.xml'}}))
                with self.assertRaises(ValueError):
                    apply_ai_notice(package.data)
                self.assertEqual('word/footer1.xml', next(
                    item['target'] for item in package.relations(package.main).values()
                    if item['type'] == OFFICE_REL + 'footer'))

    def test_signature_rejection_applies_to_idempotent_input(self):
        marked = Package(apply_ai_notice(document_bytes()))
        content_types = deepcopy(marked.xml(TYPES))
        override = etree.Element(CT + 'Override')
        override.set('PartName', '/_xmlsignatures/sig1.xml')
        override.set('ContentType', 'application/vnd.openxmlformats-package.digital-signature-xmlsignature+xml')
        content_types.append(override)
        signed = marked.overlay({TYPES: serialize_part_xml(content_types),
                                 '_xmlsignatures/sig1.xml': b'<Signature />'})
        with self.assertRaisesRegex(ValueError, 'Digitally signed'):
            apply_ai_notice(signed)

    def test_missing_document_relationship_part_is_created(self):
        original = Package(document_bytes())
        rels_name = rels_member(original.main)
        stream = BytesIO()
        with ZipFile(BytesIO(original.data)) as source, ZipFile(stream, 'w', ZIP_DEFLATED) as output:
            for item in source.infolist():
                if item.filename != rels_name:
                    output.writestr(item.filename, source.read(item.filename))
        result = Package(apply_ai_notice(stream.getvalue()))
        self.assertIn(rels_name, result.names)
        self.assertEqual(1, verify_ai_notice(result.data)['active_footer_parts'])


def _para_text(paragraph):
    return ''.join(node.text or '' for node in paragraph.iter(qn('w:t')))


def _complex_notice_footer():
    footer = OxmlElement('w:ftr')
    paragraph = OxmlElement('w:p')
    hyperlink = OxmlElement('w:hyperlink')
    run = OxmlElement('w:r')
    text = OxmlElement('w:t')
    text.text = NOTICE
    run.append(text)
    hyperlink.append(run)
    paragraph.append(hyperlink)
    footer.append(paragraph)
    return footer


def _nested_notice_footer():
    footer = OxmlElement('w:ftr')
    table = OxmlElement('w:tbl')
    row = OxmlElement('w:tr')
    cell = OxmlElement('w:tc')
    paragraph = notice_paragraph()
    cell.append(paragraph)
    row.append(cell)
    table.append(row)
    footer.append(table)
    return footer


def _framed_notice_footer():
    footer = footer_xml(notice=True)
    paragraph = footer.find(qn('w:p'))
    properties = OxmlElement('w:pPr')
    frame = OxmlElement('w:framePr')
    frame.set(qn('w:wrap'), 'around')
    properties.append(frame)
    paragraph.insert(0, properties)
    return footer


def _enabled_title(section):
    title = section.find(qn('w:titlePg'))
    if title is None:
        return False
    return title.get(qn('w:val'), '1').casefold() not in ('0', 'false', 'off')


def _assert_notice_style(test, paragraph):
    properties = paragraph.find(qn('w:pPr'))
    test.assertEqual('center', properties.find(qn('w:jc')).get(qn('w:val')))
    indentation = properties.find(qn('w:ind'))
    test.assertEqual({'left': '0', 'right': '0', 'firstLine': '0'},
                     {key: indentation.get(qn('w:' + key)) for key in ('left', 'right', 'firstLine')})
    test.assertEqual('0', properties.find(f'{qn("w:numPr")}/{qn("w:numId")}').get(qn('w:val')))
    run_properties = paragraph.find(f'{qn("w:r")}/{qn("w:rPr")}')
    fonts = run_properties.find(qn('w:rFonts'))
    test.assertEqual(['楷体_GB2312'] * 4,
                     [fonts.get(qn('w:' + key)) for key in ('ascii', 'hAnsi', 'eastAsia', 'cs')])
    test.assertEqual('000000', run_properties.find(qn('w:color')).get(qn('w:val')))
    test.assertEqual('21', run_properties.find(qn('w:sz')).get(qn('w:val')))
    test.assertEqual('21', run_properties.find(qn('w:szCs')).get(qn('w:val')))
    test.assertEqual('0', run_properties.find(qn('w:vanish')).get(qn('w:val')))
    test.assertEqual('0', run_properties.find(qn('w:webHidden')).get(qn('w:val')))
    test.assertEqual('0', run_properties.find(qn('w:specVanish')).get(qn('w:val')))
    test.assertEqual('none', run_properties.find(qn('w:highlight')).get(qn('w:val')))
    test.assertEqual(('clear', 'auto'), (run_properties.find(qn('w:shd')).get(qn('w:val')),
                                          run_properties.find(qn('w:shd')).get(qn('w:fill'))))
    test.assertEqual(('clear', 'auto'), (properties.find(qn('w:shd')).get(qn('w:val')),
                                          properties.find(qn('w:shd')).get(qn('w:fill'))))
    return True
