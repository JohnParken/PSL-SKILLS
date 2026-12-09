"""Add and verify the visible AI notice in every active Word footer."""

from copy import deepcopy
import posixpath

from docx.opc.oxml import serialize_part_xml
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from lxml import etree

from tl_format_guard import verify_xml_preserved
from tl_package import CT, OFFICE_REL, REL, TYPES, Package, rels_member


NOTICE = '本内容由AI生成，仅供参考。'
FOOTER_CONTENT_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml'
FOOTER_VARIANTS = ('default', 'first', 'even')
_REVISION_HISTORY = {qn('w:sectPrChange'), qn('w:del'), qn('w:moveFrom')}
_FALSE_VALUES = {'0', 'false', 'off'}
_TRUE_VALUES = {'1', 'true', 'on'}
_INDENT_OVERRIDES = ('leftChars', 'rightChars', 'firstLineChars', 'hanging', 'hangingChars',
                     'start', 'end', 'startChars', 'endChars')

_PPR_ORDER = {
    qn('w:pStyle'): 0, qn('w:keepNext'): 1, qn('w:keepLines'): 2, qn('w:pageBreakBefore'): 3,
    qn('w:framePr'): 4, qn('w:widowControl'): 5, qn('w:numPr'): 6, qn('w:suppressLineNumbers'): 7,
    qn('w:pBdr'): 8, qn('w:shd'): 9, qn('w:tabs'): 10, qn('w:suppressAutoHyphens'): 11,
    qn('w:kinsoku'): 12, qn('w:wordWrap'): 13, qn('w:overflowPunct'): 14,
    qn('w:topLinePunct'): 15, qn('w:autoSpaceDE'): 16, qn('w:autoSpaceDN'): 17,
    qn('w:bidi'): 18, qn('w:adjustRightInd'): 19, qn('w:snapToGrid'): 20,
    qn('w:spacing'): 21, qn('w:ind'): 22, qn('w:contextualSpacing'): 23,
    qn('w:mirrorIndents'): 24, qn('w:suppressOverlap'): 25, qn('w:jc'): 26,
    qn('w:textDirection'): 27, qn('w:textAlignment'): 28, qn('w:textboxTightWrap'): 29,
    qn('w:outlineLvl'): 30, qn('w:divId'): 31, qn('w:cnfStyle'): 32,
    qn('w:rPr'): 33, qn('w:sectPr'): 34, qn('w:pPrChange'): 35,
}
_RPR_ORDER = {
    qn('w:rStyle'): 0, qn('w:rFonts'): 1, qn('w:b'): 2, qn('w:bCs'): 3,
    qn('w:i'): 4, qn('w:iCs'): 5, qn('w:caps'): 6, qn('w:smallCaps'): 7,
    qn('w:strike'): 8, qn('w:dstrike'): 9, qn('w:outline'): 10, qn('w:shadow'): 11,
    qn('w:emboss'): 12, qn('w:imprint'): 13, qn('w:noProof'): 14,
    qn('w:snapToGrid'): 15, qn('w:vanish'): 16, qn('w:webHidden'): 17,
    qn('w:color'): 18, qn('w:spacing'): 19, qn('w:w'): 20, qn('w:kern'): 21,
    qn('w:position'): 22, qn('w:sz'): 23, qn('w:szCs'): 24,
    qn('w:highlight'): 25, qn('w:u'): 26, qn('w:effect'): 27,
    qn('w:bdr'): 28, qn('w:shd'): 29, qn('w:fitText'): 30,
    qn('w:vertAlign'): 31, qn('w:rtl'): 32, qn('w:cs'): 33, qn('w:em'): 34,
    qn('w:lang'): 35, qn('w:eastAsianLayout'): 36, qn('w:specVanish'): 37,
    qn('w:oMath'): 38, qn('w:rPrChange'): 39,
}
_NUMPR_ORDER = {qn('w:ilvl'): 0, qn('w:numId'): 1, qn('w:numberingChange'): 2, qn('w:ins'): 3}


def _one(parent, tag):
    matches = parent.findall(tag) if parent is not None else []
    if len(matches) > 1:
        raise ValueError('Ambiguous Word properties in the AI notice target')
    return matches[0] if matches else None


def _signed(package):
    return any(name.lower().startswith('_xmlsignatures/') or 'digital-signature' in kind
               for name, kind in package.types.items())


def _enabled(element, *, default=False):
    if element is None:
        return default
    value = element.get(qn('w:val'))
    if value is None:
        return True
    folded = value.casefold()
    if folded in _TRUE_VALUES:
        return True
    if folded in _FALSE_VALUES:
        return False
    raise ValueError('Unsupported on/off value in Word section properties')


def _revision_history(node):
    current = node
    while current is not None:
        if current.tag in _REVISION_HISTORY:
            return True
        current = current.getparent()
    return False


def _sections(root):
    body = root.find(qn('w:body'))
    if body is None:
        raise ValueError('The main document has no supported Word body')
    sections = []
    for child in body:
        if child.tag == qn('w:p'):
            properties = _one(child, qn('w:pPr'))
            section = _one(properties, qn('w:sectPr'))
            if section is not None:
                sections.append(section)
        elif child.tag == qn('w:sectPr'):
            sections.append(child)
    for section in body.iter(qn('w:sectPr')):
        if not _revision_history(section) and all(section is not known for known in sections):
            raise ValueError('Unsupported nested section properties in the Word body')
    if not sections or body[-1].tag != qn('w:sectPr') or sections[-1] is not body[-1]:
        raise ValueError('The document must end with direct final section properties')
    return body, sections


def _settings_even_and_odd(package):
    records = [item for item in package.relations(package.main).values()
               if item['type'] == OFFICE_REL + 'settings']
    if not records:
        return False
    if len(records) != 1 or records[0]['external'] or records[0]['target'] not in package.names:
        raise ValueError('The document settings relationship is ambiguous or missing')
    settings = package.xml(records[0]['target'])
    if settings.tag != qn('w:settings'):
        raise ValueError('Invalid Word settings part')
    return _enabled(_one(settings, qn('w:evenAndOddHeaders')))


def _footer_references(package, section):
    header_reference = qn('w:headerReference')
    footer_reference = qn('w:footerReference')
    seen_other = False
    seen_footer = False
    for child in section:
        if child.tag == header_reference:
            if seen_other or seen_footer:
                raise ValueError('Header and footer references are out of section-property order')
        elif child.tag == footer_reference:
            if seen_other:
                raise ValueError('Footer references are out of section-property order')
            seen_footer = True
        else:
            seen_other = True

    references = {}
    for node in section.findall(footer_reference):
        variant = node.get(qn('w:type'))
        rid = node.get(qn('r:id'))
        if variant not in FOOTER_VARIANTS or not rid or variant in references:
            raise ValueError('Invalid or duplicate footer reference')
        relation = package.related(package.main, rid)
        if (relation is None or relation['external'] or relation['type'] != OFFICE_REL + 'footer'
                or relation['target'] not in package.names
                or package.types.get(relation['target']) != FOOTER_CONTENT_TYPE):
            raise ValueError('Footer reference does not resolve to a supported footer part')
        footer = package.xml(relation['target'])
        if footer.tag != qn('w:ftr'):
            raise ValueError('Invalid Word footer part')
        references[variant] = relation['target']
    return references


def _insert_reference(section, variant, rid):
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


def _insert_ordered(parent, node, order):
    rank = order[node.tag]
    for index, child in enumerate(parent):
        child_rank = order.get(child.tag)
        if child_rank is not None and child_rank > rank:
            parent.insert(index, node)
            return
    parent.append(node)


def _get_or_add(parent, tag, order):
    existing = _one(parent, qn('w:' + tag))
    if existing is not None:
        return existing
    node = OxmlElement('w:' + tag)
    _insert_ordered(parent, node, order)
    return node


def _set_num_id(properties):
    numbering = _get_or_add(properties, 'numPr', _PPR_ORDER)
    number_id = _get_or_add(numbering, 'numId', _NUMPR_ORDER)
    number_id.set(qn('w:val'), '0')


def _set_indentation(properties):
    indentation = _get_or_add(properties, 'ind', _PPR_ORDER)
    for name in _INDENT_OVERRIDES:
        indentation.attrib.pop(qn('w:' + name), None)
    for name in ('left', 'right', 'firstLine'):
        indentation.set(qn('w:' + name), '0')


def _set_paragraph_alignment(properties):
    _get_or_add(properties, 'jc', _PPR_ORDER).set(qn('w:val'), 'center')


def _clear_shading(shading):
    for name in ('themeColor', 'themeTint', 'themeShade', 'themeFill', 'themeFillTint', 'themeFillShade'):
        shading.attrib.pop(qn('w:' + name), None)
    shading.set(qn('w:val'), 'clear')
    shading.set(qn('w:fill'), 'auto')


def _set_run_formatting(run):
    run_properties = _one(run, qn('w:rPr'))
    if run_properties is None:
        run_properties = OxmlElement('w:rPr')
        run.insert(0, run_properties)
    elif run.index(run_properties) != 0:
        raise ValueError('Ambiguous run-property order in the AI notice target')

    fonts = _get_or_add(run_properties, 'rFonts', _RPR_ORDER)
    for name in ('asciiTheme', 'hAnsiTheme', 'eastAsiaTheme', 'cstheme'):
        fonts.attrib.pop(qn('w:' + name), None)
    for name in ('ascii', 'hAnsi', 'eastAsia', 'cs'):
        fonts.set(qn('w:' + name), '楷体_GB2312')
    fonts.set(qn('w:hint'), 'eastAsia')

    color = _get_or_add(run_properties, 'color', _RPR_ORDER)
    for name in ('themeColor', 'themeTint', 'themeShade'):
        color.attrib.pop(qn('w:' + name), None)
    color.set(qn('w:val'), '000000')
    _get_or_add(run_properties, 'highlight', _RPR_ORDER).set(qn('w:val'), 'none')
    _clear_shading(_get_or_add(run_properties, 'shd', _RPR_ORDER))
    for tag in ('sz', 'szCs'):
        _get_or_add(run_properties, tag, _RPR_ORDER).set(qn('w:val'), '21')
    for tag in ('vanish', 'webHidden', 'specVanish'):
        _get_or_add(run_properties, tag, _RPR_ORDER).set(qn('w:val'), '0')


def _visible_run_text(text_node):
    current = text_node.getparent()
    run = None
    while current is not None:
        if current.tag == qn('w:r'):
            run = current
            break
        current = current.getparent()
    if run is None:
        return not _revision_history(text_node)
    if _revision_history(run):
        return False
    properties = _one(run, qn('w:rPr'))
    for tag in (qn('w:vanish'), qn('w:webHidden'), qn('w:specVanish')):
        for node in properties.findall(tag) if properties is not None else []:
            value = node.get(qn('w:val'), 'true').casefold()
            if value not in _FALSE_VALUES:
                return False
    return True


def _style_has_frame(package, paragraph):
    records = [item for item in package.relations(package.main).values()
               if item['type'] == OFFICE_REL + 'styles']
    if not records:
        return False
    if len(records) != 1 or records[0]['external'] or records[0]['target'] not in package.names:
        raise ValueError('The document styles relationship is ambiguous or missing')
    styles = package.xml(records[0]['target'])
    if styles.tag != qn('w:styles'):
        raise ValueError('Invalid Word styles part')
    defaults = styles.find(f'{qn("w:docDefaults")}/{qn("w:pPrDefault")}/{qn("w:pPr")}')
    if defaults is not None and defaults.find(qn('w:framePr')) is not None:
        return True

    properties = _property(paragraph, 'pPr')
    reference = _property(properties, 'pStyle')
    style_id = reference.get(qn('w:val')) if reference is not None else None
    if style_id is None:
        default_styles = [item for item in styles.findall(qn('w:style'))
                          if item.get(qn('w:type')) == 'paragraph' and
                          item.get(qn('w:default'), '0').casefold() in _TRUE_VALUES]
        if len(default_styles) > 1:
            raise ValueError('Ambiguous default paragraph styles in the AI notice target')
        style_id = default_styles[0].get(qn('w:styleId')) if default_styles else None
    seen = set()
    while style_id is not None:
        if style_id in seen:
            raise ValueError('Cyclic paragraph style inheritance in the AI notice target')
        seen.add(style_id)
        matches = [item for item in styles.findall(qn('w:style'))
                   if item.get(qn('w:type')) == 'paragraph' and item.get(qn('w:styleId')) == style_id]
        if len(matches) != 1:
            raise ValueError('The AI notice paragraph references a missing or ambiguous style')
        style = matches[0]
        style_properties = style.find(qn('w:pPr'))
        if style_properties is not None and style_properties.find(qn('w:framePr')) is not None:
            return True
        based_on = _property(style, 'basedOn')
        style_id = based_on.get(qn('w:val')) if based_on is not None else None
    return False


def _paragraph_text(paragraph, *, visible):
    values = []
    for node in paragraph.iter(qn('w:t')):
        current = node.getparent()
        while current is not None and current is not paragraph and current.tag != qn('w:p'):
            current = current.getparent()
        if current is not paragraph:
            continue
        if not visible or _visible_run_text(node):
            values.append(node.text or '')
    return ''.join(values)


def _notice_paragraphs(footer):
    for paragraph in footer.iter(qn('w:p')):
        if _revision_history(paragraph):
            continue
        if _paragraph_text(paragraph, visible=True).strip() == NOTICE:
            yield paragraph


def _simple_notice_paragraph(paragraph):
    properties = _one(paragraph, qn('w:pPr'))
    children = list(paragraph)
    if properties is not None and (children[0] is not properties or properties.find(qn('w:pPrChange')) is not None):
        return False
    if properties is not None and properties.find(qn('w:framePr')) is not None:
        return False
    runs = [child for child in children if child.tag == qn('w:r')]
    if len(runs) == 0 or any(child is not properties and child.tag != qn('w:r') for child in children):
        return False
    for run in runs:
        run_properties = _one(run, qn('w:rPr'))
        run_children = list(run)
        if (run_properties is not None and
                (not run_children or run_children[0] is not run_properties
                 or run_properties.find(qn('w:rPrChange')) is not None)):
            return False
        if any(child is not run_properties and child.tag != qn('w:t') for child in run_children):
            return False
        if not any(child.tag == qn('w:t') for child in run_children):
            return False
    return (_paragraph_text(paragraph, visible=False) == NOTICE
            and _paragraph_text(paragraph, visible=True) == NOTICE)


def _property(parent, tag):
    return _one(parent, qn('w:' + tag))


def _compliant_notice(paragraph):
    if not _simple_notice_paragraph(paragraph):
        return False
    properties = _property(paragraph, 'pPr')
    numbering = _property(properties, 'numPr')
    number_id = _property(numbering, 'numId')
    indentation = _property(properties, 'ind')
    alignment = _property(properties, 'jc')
    if (number_id is None or number_id.get(qn('w:val')) != '0' or indentation is None
            or alignment is None or alignment.get(qn('w:val')) != 'center'):
        return False
    if any(indentation.get(qn('w:' + name)) != '0' for name in ('left', 'right', 'firstLine')):
        return False
    if any(indentation.get(qn('w:' + name)) is not None for name in _INDENT_OVERRIDES):
        return False
    shading = _property(properties, 'shd')
    theme_shading = ('themeColor', 'themeTint', 'themeShade', 'themeFill', 'themeFillTint', 'themeFillShade')
    if (shading is None or shading.get(qn('w:val')) != 'clear' or shading.get(qn('w:fill')) != 'auto'
            or any(shading.get(qn('w:' + name)) is not None for name in theme_shading)):
        return False
    for run in paragraph.findall(qn('w:r')):
        run_properties = _property(run, 'rPr')
        fonts = _property(run_properties, 'rFonts')
        color = _property(run_properties, 'color')
        if fonts is None or color is None:
            return False
        if any(fonts.get(qn('w:' + name)) != '楷体_GB2312'
               for name in ('ascii', 'hAnsi', 'eastAsia', 'cs')):
            return False
        if any(fonts.get(qn('w:' + name)) is not None
               for name in ('asciiTheme', 'hAnsiTheme', 'eastAsiaTheme', 'cstheme')):
            return False
        if color.get(qn('w:val')) != '000000' or any(
                color.get(qn('w:' + name)) is not None for name in ('themeColor', 'themeTint', 'themeShade')):
            return False
        highlight = _property(run_properties, 'highlight')
        run_shading = _property(run_properties, 'shd')
        if highlight is None or highlight.get(qn('w:val')) != 'none':
            return False
        if (run_shading is None or run_shading.get(qn('w:val')) != 'clear'
                or run_shading.get(qn('w:fill')) != 'auto'
                or any(run_shading.get(qn('w:' + name)) is not None for name in theme_shading)):
            return False
        if any(_property(run_properties, tag) is None
               or _property(run_properties, tag).get(qn('w:val')) != '21' for tag in ('sz', 'szCs')):
            return False
        if any(_property(run_properties, tag) is None
               or _property(run_properties, tag).get(qn('w:val')) != '0'
               for tag in ('vanish', 'webHidden', 'specVanish')):
            return False
    return True


def _insert_notice(footer):
    paragraph = OxmlElement('w:p')
    properties = OxmlElement('w:pPr')
    _set_num_id(properties)
    _set_indentation(properties)
    _set_paragraph_alignment(properties)
    _clear_shading(_get_or_add(properties, 'shd', _PPR_ORDER))
    paragraph.append(properties)
    run = OxmlElement('w:r')
    _set_run_formatting(run)
    text_node = OxmlElement('w:t')
    text_node.text = NOTICE
    run.append(text_node)
    paragraph.append(run)
    section_properties = [child for child in footer if child.tag == qn('w:sectPr')]
    if len(section_properties) > 1 or section_properties and footer[-1] is not section_properties[0]:
        raise ValueError('Unsupported footer section-property ordering')
    if section_properties:
        footer.insert(footer.index(section_properties[0]), paragraph)
    else:
        footer.append(paragraph)
    return paragraph


def _normalize_notice(paragraph):
    properties = _property(paragraph, 'pPr')
    if properties is None:
        properties = OxmlElement('w:pPr')
        paragraph.insert(0, properties)
    _set_num_id(properties)
    _set_indentation(properties)
    _set_paragraph_alignment(properties)
    _clear_shading(_get_or_add(properties, 'shd', _PPR_ORDER))
    for run in paragraph.findall(qn('w:r')):
        _set_run_formatting(run)


def _ensure_notice(package, footer):
    matches = list(_notice_paragraphs(footer))
    if len(matches) > 1:
        raise ValueError('Ambiguous duplicate AI generation notices in a footer')
    if not matches:
        paragraph = _insert_notice(footer)
        if _style_has_frame(package, paragraph):
            raise ValueError('The default paragraph style would frame the AI notice')
        return 'added'
    paragraph = matches[0]
    if paragraph.getparent() is not footer:
        raise ValueError('The existing notice is not an independent footer paragraph')
    if not _simple_notice_paragraph(paragraph):
        raise ValueError('The existing footer notice uses ambiguous or complex content')
    if _style_has_frame(package, paragraph):
        raise ValueError('The existing notice inherits a framed paragraph style')
    if _compliant_notice(paragraph):
        return 'unchanged'
    _normalize_notice(paragraph)
    if not _compliant_notice(paragraph):
        raise ValueError('The existing footer notice could not be normalized safely')
    return 'normalized'


def _footer_part_name(package, reserved):
    parent = posixpath.dirname(package.main)
    number = 1
    while True:
        name = posixpath.join(parent, f'footer{number}.xml') if parent else f'footer{number}.xml'
        if name not in reserved:
            reserved.add(name)
            return name
        number += 1


def _new_footer_root():
    footer = OxmlElement('w:ftr')
    _insert_notice(footer)
    return footer


def _content_type_overrides(root):
    return {item.get('PartName', '').removeprefix('/') for item in root.findall(CT + 'Override')}


def _add_footer_content_type(root, name):
    if name in _content_type_overrides(root):
        raise ValueError('A footer content type already reserves the new part name')
    override = etree.Element(CT + 'Override')
    override.set('PartName', '/' + name)
    override.set('ContentType', FOOTER_CONTENT_TYPE)
    overrides = root.findall(CT + 'Override')
    defaults = root.findall(CT + 'Default')
    index = root.index(overrides[-1]) + 1 if overrides else root.index(defaults[-1]) + 1 if defaults else 0
    root.insert(index, override)


def _new_relationship_id(used):
    number = 1
    while f'rId{number}' in used:
        number += 1
    value = f'rId{number}'
    used.add(value)
    return value


def _add_footer_relationship(root, rid, source, target):
    relation = etree.Element(REL + 'Relationship')
    relation.set('Id', rid)
    relation.set('Type', OFFICE_REL + 'footer')
    relation.set('Target', posixpath.relpath(target, posixpath.dirname(source) or '.'))
    root.append(relation)


def _active_footer_targets(package, sections, *, create_missing=None):
    even_and_odd = _settings_even_and_odd(package)
    inherited = {variant: None for variant in FOOTER_VARIANTS}
    active = []
    for section in sections:
        explicit = _footer_references(package, section)
        inherited.update(explicit)
        first_page = _enabled(_one(section, qn('w:titlePg')))
        variants = ['default']
        if first_page:
            variants.append('first')
        if even_and_odd:
            variants.append('even')
        for variant in variants:
            target = inherited[variant]
            if target is None:
                if create_missing is None:
                    raise ValueError('An active section footer has no inherited or explicit part')
                target = create_missing(section, variant)
                inherited[variant] = target
            active.append(target)
    return active


def _remove_keep_tail(parent, node):
    previous = node.getprevious()
    if node.tail:
        if previous is None:
            parent.text = (parent.text or '') + node.tail
        else:
            previous.tail = (previous.tail or '') + node.tail
    parent.remove(node)


def _strip_notice_properties(paragraph):
    properties = _property(paragraph, 'pPr')
    if properties is not None:
        for tag in ('numPr', 'ind', 'jc', 'shd'):
            node = _property(properties, tag)
            if node is not None:
                _remove_keep_tail(properties, node)
        if not properties.attrib and properties.text is None and len(properties) == 0:
            _remove_keep_tail(paragraph, properties)
    for run in paragraph.findall(qn('w:r')):
        run_properties = _property(run, 'rPr')
        if run_properties is None:
            continue
        for tag in ('rFonts', 'color', 'highlight', 'shd', 'sz', 'szCs', 'vanish', 'webHidden', 'specVanish'):
            node = _property(run_properties, tag)
            if node is not None:
                _remove_keep_tail(run_properties, node)
        if not run_properties.attrib and run_properties.text is None and len(run_properties) == 0:
            _remove_keep_tail(run, run_properties)


def _verify_existing_parts(package, verified, replacements, footer_modes, new_relationship_ids,
                           new_part_names, rels_name, rels_was_present):
    for name in package.names - set(replacements):
        if verified.read(name) != package.read(name):
            raise ValueError('The AI notice change modified an unrelated package part')

    if package.main in replacements:
        before = package.xml(package.main)
        after = deepcopy(verified.xml(package.main))
        for node in list(after.iter(qn('w:footerReference'))):
            if node.get(qn('r:id')) in new_relationship_ids:
                node.getparent().remove(node)
        verify_xml_preserved(before, after)

    if rels_name in replacements and rels_was_present:
        before = package.xml(rels_name)
        after = deepcopy(verified.xml(rels_name))
        for node in list(after.findall(REL + 'Relationship')):
            if node.get('Id') in new_relationship_ids:
                node.getparent().remove(node)
        verify_xml_preserved(before, after)

    if TYPES in replacements:
        before = package.xml(TYPES)
        after = deepcopy(verified.xml(TYPES))
        for node in list(after.findall(CT + 'Override')):
            if node.get('PartName', '').removeprefix('/') in new_part_names:
                node.getparent().remove(node)
        verify_xml_preserved(before, after)

    for name, mode in footer_modes.items():
        before = deepcopy(package.xml(name))
        after = deepcopy(verified.xml(name))
        candidates = list(_notice_paragraphs(after))
        if len(candidates) != 1:
            raise ValueError('Footer notice readback was ambiguous')
        if mode == 'added':
            parent = candidates[0].getparent()
            if parent is not after:
                raise ValueError('A newly added notice is not an independent footer paragraph')
            _remove_keep_tail(parent, candidates[0])
        elif mode == 'normalized':
            before_candidates = list(_notice_paragraphs(before))
            if len(before_candidates) != 1:
                raise ValueError('The original footer notice changed during normalization')
            _strip_notice_properties(before_candidates[0])
            _strip_notice_properties(candidates[0])
        verify_xml_preserved(before, after)


def _verify_ai_notice_package(package):
    if _signed(package):
        raise ValueError('Digitally signed documents cannot receive an AI generation notice')
    _, sections = _sections(package.xml(package.main))
    targets = set(_active_footer_targets(package, sections))
    for target in targets:
        footer = package.xml(target)
        notices = list(_notice_paragraphs(footer))
        if (len(notices) != 1 or notices[0].getparent() is not footer
                or not _compliant_notice(notices[0]) or _style_has_frame(package, notices[0])):
            raise ValueError('Every active footer must contain exactly one compliant visible AI notice')
    return {'status': 'verified', 'active_footer_parts': len(targets), 'notices': len(targets)}


def verify_ai_notice(data):
    """Require one compliant visible notice in every active footer part."""
    return _verify_ai_notice_package(Package(data))


def apply_ai_notice(data):
    """Ensure each active footer part has one independent, compliant notice."""
    package = Package(data)
    if _signed(package):
        raise ValueError('Digitally signed documents cannot receive an AI generation notice')

    main = deepcopy(package.xml(package.main))
    _, sections = _sections(main)
    used_relationships = set(package.relations(package.main))
    reserved_parts = set(package.names)
    relationships_name = rels_member(package.main)
    rels_was_present = relationships_name in package.names
    relationships = (deepcopy(package.xml(relationships_name)) if rels_was_present else
                     etree.Element(REL + 'Relationships', nsmap={None: REL[1:-1]}))
    content_types = deepcopy(package.xml(TYPES))
    reserved_parts.update(_content_type_overrides(content_types))
    new_relationship_ids = set()
    new_part_names = set()
    new_footer_roots = {}

    def create_footer(section, variant):
        name = _footer_part_name(package, reserved_parts)
        rid = _new_relationship_id(used_relationships)
        _add_footer_relationship(relationships, rid, package.main, name)
        _add_footer_content_type(content_types, name)
        _insert_reference(section, variant, rid)
        new_relationship_ids.add(rid)
        new_part_names.add(name)
        new_footer_roots[name] = _new_footer_root()
        return name

    active_targets = _active_footer_targets(package, sections, create_missing=create_footer)
    replacements = {}
    footer_modes = {}
    roots = dict(new_footer_roots)
    for target in set(active_targets):
        if target not in roots:
            roots[target] = deepcopy(package.xml(target))
        mode = _ensure_notice(package, roots[target])
        if mode != 'unchanged':
            footer_modes[target] = mode
            replacements[target] = serialize_part_xml(roots[target])

    if new_relationship_ids:
        replacements[package.main] = serialize_part_xml(main)
        replacements[relationships_name] = serialize_part_xml(relationships)
        replacements[TYPES] = serialize_part_xml(content_types)
        replacements.update({name: serialize_part_xml(root) for name, root in new_footer_roots.items()})
    if not replacements:
        _verify_ai_notice_package(package)
        return data

    result = package.overlay(replacements)
    verified = Package(result)
    _verify_ai_notice_package(verified)
    _verify_existing_parts(package, verified, replacements, footer_modes, new_relationship_ids,
                           new_part_names, relationships_name, rels_was_present)
    return result
