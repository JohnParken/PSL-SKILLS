"""Extract bounded slide text, image descriptions and SmartArt content."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Iterator
from xml.etree import ElementTree as ET

from .xml_validation import A_NS, MATH_NS, MC_NS, P_NS, ValidationError, _alternate_content_branch, _semantic_elements

if TYPE_CHECKING:
    from .validation import _Package

R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_BASE = R_NS + "/"
DGM_NS = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
DIAGRAM_DATA_TYPE = "application/vnd.openxmlformats-officedocument.drawingml.diagramData+xml"


def _paragraph_text(root: ET.Element, understood_choices: set[ET.Element], *, keep_empty: bool,
                    allow_office_compat: bool = False, diagnostics: list | None = None) -> tuple[list[str], int]:
    """Return stored text and the number of paragraphs losing math structure."""
    paragraphs = []
    math_paragraphs = 0
    for paragraph in _semantic_elements(root, understood_choices,
                                        allow_office_compat=allow_office_compat, diagnostics=diagnostics):
        if paragraph.tag != "{" + A_NS + "}p":
            continue
        pieces = []
        contains_math = False
        for item in _semantic_elements(paragraph, understood_choices,
                                       allow_office_compat=allow_office_compat, diagnostics=diagnostics):
            contains_math |= item.tag.startswith("{" + MATH_NS + "}")
            if item.tag in ("{" + A_NS + "}t", "{" + MATH_NS + "}t"):
                pieces.append(item.text or "")
            elif item.tag == "{" + A_NS + "}br":
                pieces.append("\n")
        text = "".join(pieces)
        math_paragraphs += int(contains_math)
        if text or keep_empty:
            paragraphs.append(text)
    return paragraphs, math_paragraphs


def _non_table_paragraph_text(root: ET.Element, understood_choices: set[ET.Element], *,
                              allow_office_compat: bool = False, diagnostics: list | None = None) -> list[str]:
    """Extract non-empty paragraph text from slide shapes while skipping native tables."""
    def walk(node: ET.Element) -> Iterator[ET.Element]:
        if node.tag == "{" + A_NS + "}tbl":
            return
        if node.tag == "{" + MC_NS + "}AlternateContent":
            branch = _alternate_content_branch(node, understood_choices, "PPTX")
            if branch is None:
                if allow_office_compat:
                    return
                raise ValidationError("PPTX: AlternateContent has no supported Choice or Fallback for inspection")
            for child in branch:
                yield from walk(child)
            return
        yield node
        for child in node:
            yield from walk(child)

    paragraphs = []
    for element in walk(root):
        if element.tag != "{" + A_NS + "}p":
            continue
        pieces = []
        for item in _semantic_elements(element, understood_choices,
                                       allow_office_compat=allow_office_compat, diagnostics=diagnostics):
            if item.tag in ("{" + A_NS + "}t", "{" + MATH_NS + "}t"):
                pieces.append(item.text or "")
            elif item.tag == "{" + A_NS + "}br":
                pieces.append("\n")
        text = "".join(pieces)
        if text:
            paragraphs.append(text)
    return paragraphs


def _slide_title(root: ET.Element, understood_choices: set[ET.Element], *,
                 allow_office_compat: bool = False, diagnostics: list | None = None) -> str | None:
    """Return normalized text of the first non-empty title/ctrTitle placeholder, if any."""
    for shape in _semantic_elements(root, understood_choices,
                                    allow_office_compat=allow_office_compat, diagnostics=diagnostics):
        if shape.tag != "{" + P_NS + "}sp":
            continue
        nonvisual = _semantic_child(shape, "{" + P_NS + "}nvSpPr", understood_choices, allow_office_compat=allow_office_compat)
        properties = _semantic_child(nonvisual, "{" + P_NS + "}nvPr", understood_choices, allow_office_compat=allow_office_compat) if nonvisual is not None else None
        placeholder = _semantic_child(properties, "{" + P_NS + "}ph", understood_choices, allow_office_compat=allow_office_compat) if properties is not None else None
        if placeholder is None or placeholder.get("type") not in ("title", "ctrTitle"):
            continue
        paragraphs, _ = _paragraph_text(shape, understood_choices, keep_empty=False,
                                        allow_office_compat=allow_office_compat, diagnostics=diagnostics)
        title = re.sub(r"\s+", " ", " ".join(paragraphs)).strip()
        if title:
            return title
    return None


def _image_descriptions(root: ET.Element, understood_choices: set[ET.Element], *,
                        allow_office_compat: bool = False, diagnostics: list | None = None) -> list[dict]:
    items = []
    for element in _semantic_elements(root, understood_choices,
                                      allow_office_compat=allow_office_compat, diagnostics=diagnostics):
        if element.tag != "{" + P_NS + "}pic":
            continue
        nv = _semantic_child(element, "{" + P_NS + "}nvPicPr", understood_choices, allow_office_compat=allow_office_compat)
        cnv = _semantic_child(nv, "{" + P_NS + "}cNvPr", understood_choices, allow_office_compat=allow_office_compat) if nv is not None else None
        if cnv is None:
            continue
        entry = {}
        for attr, key in (("title", "title"), ("descr", "description")):
            val = (cnv.get(attr) or "").strip()
            if val:
                entry[key] = val[:1000]
        if entry:
            items.append(entry)
            if len(items) >= 50:
                break
    return items


def _smartart_rel_ids(root: ET.Element, understood_choices: set[ET.Element], *,
                      allow_office_compat: bool = False) -> Iterator[ET.Element]:
    for child in root:
        if child.tag == "{" + DGM_NS + "}relIds":
            yield child
        elif child.tag == "{" + MC_NS + "}AlternateContent":
            branch = _alternate_content_branch(child, understood_choices, "PPTX")
            if branch is None:
                if allow_office_compat:
                    continue
                raise ValidationError("PPTX: AlternateContent has no supported Choice or Fallback for inspection")
            yield from _smartart_rel_ids(branch, understood_choices, allow_office_compat=allow_office_compat)


def _smartart_extract(package: _Package, slide_root: ET.Element, owner: str,
                      understood_choices: set[ET.Element], *,
                      allow_office_compat: bool = False, diagnostics: list | None = None) -> tuple[list[dict], list[dict]]:
    relationships = package.relationships.get(owner, {})
    items, diags, total_chars = [], [], 0
    for graphic_data in _semantic_elements(slide_root, understood_choices,
                                           allow_office_compat=allow_office_compat, diagnostics=diagnostics):
        if graphic_data.tag != "{" + A_NS + "}graphicData" or graphic_data.get("uri") != DGM_NS:
            continue
        for rel_ids in _smartart_rel_ids(graphic_data, understood_choices, allow_office_compat=allow_office_compat):
            identifier = rel_ids.get("{" + R_NS + "}dm", "")
            relation = relationships.get(identifier)
            if (not identifier or relation is None or relation.external
                    or relation.kind != REL_BASE + "diagramData"):
                if allow_office_compat:
                    diags.append({"code": "smartart_unavailable", "scope": "slide"})
                    continue
                raise ValidationError(
                    "PPTX: SmartArt has a missing or invalid diagram data relationship "
                    "(inspect may opt in with --allow-office-compat)"
                )
            target = relation.target
            dgm_root = package.xml.get(target)
            if (dgm_root is None or package.types.get(target) != DIAGRAM_DATA_TYPE
                    or dgm_root.tag != "{" + DGM_NS + "}dataModel"):
                if allow_office_compat:
                    diags.append({"code": "smartart_unavailable", "scope": "slide", "part": target})
                    continue
                raise ValidationError(
                    "PPTX: SmartArt diagram data target has an invalid type "
                    "(inspect may opt in with --allow-office-compat)"
                )
            texts: list[str] = []
            for point in dgm_root.iter("{" + DGM_NS + "}pt"):
                extracted, _ = _paragraph_text(point, understood_choices, keep_empty=False,
                                               allow_office_compat=allow_office_compat, diagnostics=diagnostics)
                if not extracted:
                    direct = [(t.text or "").strip() for t in point.iter("{" + DGM_NS + "}t") if (t.text or "").strip()]
                    extracted = direct
                for line in extracted:
                    if len(texts) >= 500 or total_chars + len(line) > 200000:
                        break
                    texts.append(line)
                    total_chars += len(line)
            items.append({"part": target, "texts": texts})
            diags.append({"code": "smartart_structure_flattened", "scope": "slide", "part": target, "texts": len(texts)})
    return items, diags


def _semantic_child(root: ET.Element, tag: str, understood_choices: set[ET.Element], *,
                    allow_office_compat: bool = False) -> ET.Element | None:
    """Find a direct semantic child, transparently traversing MCE wrappers."""
    for child in root:
        if child.tag == tag:
            return child
        if child.tag == "{" + MC_NS + "}AlternateContent":
            branch = _alternate_content_branch(child, understood_choices, "PPTX")
            if branch is None:
                if allow_office_compat:
                    continue
                raise ValidationError("PPTX: AlternateContent has no supported Choice or Fallback for inspection")
            found = _semantic_child(branch, tag, understood_choices, allow_office_compat=allow_office_compat)
            if found is not None:
                return found
    return None


def _notes_text(root: ET.Element, understood_choices: set[ET.Element], *,
                allow_office_compat: bool = False, diagnostics: list | None = None) -> tuple[list[str], int]:
    paragraphs = []
    math_paragraphs = 0
    for shape in _semantic_elements(root, understood_choices,
                                    allow_office_compat=allow_office_compat, diagnostics=diagnostics):
        if shape.tag == "{" + P_NS + "}sp":
            nonvisual = _semantic_child(shape, "{" + P_NS + "}nvSpPr", understood_choices, allow_office_compat=allow_office_compat)
            properties = _semantic_child(nonvisual, "{" + P_NS + "}nvPr", understood_choices, allow_office_compat=allow_office_compat) if nonvisual is not None else None
            placeholder = _semantic_child(properties, "{" + P_NS + "}ph", understood_choices, allow_office_compat=allow_office_compat) if properties is not None else None
            if placeholder is not None and placeholder.get("type") in ("sldImg", "sldNum", "dt", "ftr", "hdr"):
                continue
            text, count = _paragraph_text(shape, understood_choices, keep_empty=True,
                                          allow_office_compat=allow_office_compat, diagnostics=diagnostics)
            paragraphs.extend(text)
            math_paragraphs += count
        elif shape.tag == "{" + P_NS + "}graphicFrame":
            for element in _semantic_elements(shape, understood_choices,
                                              allow_office_compat=allow_office_compat, diagnostics=diagnostics):
                if element.tag == "{" + A_NS + "}tbl":
                    text, count = _paragraph_text(element, understood_choices, keep_empty=True,
                                                  allow_office_compat=allow_office_compat, diagnostics=diagnostics)
                    paragraphs.extend(text)
                    math_paragraphs += count
    return paragraphs, math_paragraphs
