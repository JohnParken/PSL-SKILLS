"""Bounded XML parsing and markup-compatibility traversal for PPTX."""

from __future__ import annotations

import io
import re
from typing import Iterator
from xml.etree import ElementTree as ET

from .office_compat import CUSTOM_XML, PI_RESERVED_PREFIX, PROCESSING_INSTRUCTION


MAX_XML_BYTES = 16 * 1024 * 1024
MAX_XML_DEPTH = 128
MAX_XML_NODES = 100000
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
CHART_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
CHARTEX_NS = "http://schemas.microsoft.com/office/drawing/2014/chartex"
A14_NS = "http://schemas.microsoft.com/office/drawing/2010/main"
INSPECT_MCE_NAMESPACES = frozenset({P_NS, A_NS, A14_NS, MATH_NS, CHART_NS, CHARTEX_NS})
ID_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*\Z")
ENCODING_RE = re.compile(r"\bencoding\s*=\s*(['\"])(.*?)\1", re.IGNORECASE)


class ValidationError(ValueError):
    """Input is corrupt, unsafe to inspect, or outside the supported subset."""


class SecurityValidationError(ValidationError):
    """Hard security boundary violation that must always fail closed."""


class XmlParseError(ValidationError):
    """Malformed XML syntax (ET.ParseError) eligible for part-level isolation in compat mode."""


def safe_xml(data: bytes, label: str = "XML", *, understood_choices: set[ET.Element] | None = None,
             ignored_pi: set[str] | None = None, compat_hint: bool = False) -> ET.Element:
    """Parse bounded UTF-8 XML and check namespace-dependent MCE attributes."""
    if not isinstance(data, bytes) or not data or len(data) > MAX_XML_BYTES:
        raise SecurityValidationError(f"{label}: XML must contain 1–{MAX_XML_BYTES} bytes")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValidationError(f"{label}: only UTF-8 XML is supported") from error
    if "\x00" in text or "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise SecurityValidationError(f"{label}: DTD, entity declarations and NUL characters are forbidden")
    strict_pi_rejection = ignored_pi is None and PROCESSING_INSTRUCTION.search(text) is not None
    # Only suggest the compatibility retry after the same bounded PI checks pass.
    if strict_pi_rejection and not compat_hint:
        raise ValidationError(f"{label}: processing instructions and external stylesheets are unsupported")
    declaration = re.match(r"<\?xml\b.*?\?>", text, flags=re.DOTALL)
    if declaration is not None:
        encoding = ENCODING_RE.search(declaration.group())
        if encoding is not None and encoding.group(2).casefold() not in ("utf-8", "utf8"):
            raise ValidationError(f"{label}: only UTF-8 XML is supported")
    pending_namespaces: dict[str, str] = {}
    scopes: list[dict[str, str]] = []
    choices = understood_choices if understood_choices is not None else set()
    node_count = 0
    root = None
    try:
        check_pi = ignored_pi is not None or strict_pi_rejection
        event_types = ("start", "end", "start-ns") + (("pi",) if check_pi else ())
        for event, item in ET.iterparse(io.BytesIO(data), events=event_types):
            if event == "pi":
                node_count += 1
                if node_count > MAX_XML_NODES:
                    raise SecurityValidationError(f"{label}: XML exceeds the node limit")
                if (item.text or "")[:len(PI_RESERVED_PREFIX)].casefold() == PI_RESERVED_PREFIX:
                    raise SecurityValidationError(f"{label}: XML stylesheets and reserved instructions are unsupported")
                if ignored_pi is not None:
                    ignored_pi.add(CUSTOM_XML)  # Keep one marker without returning PI payloads.
                continue
            if event == "start-ns":
                prefix, namespace = item
                pending_namespaces[prefix] = namespace
                continue
            if event == "end":
                if item.tag == "{" + MC_NS + "}AlternateContent":
                    _alternate_content_branch(item, choices, label)
                scopes.pop()
                continue
            node_count += 1
            if node_count > MAX_XML_NODES or len(scopes) >= MAX_XML_DEPTH:
                raise SecurityValidationError(f"{label}: XML exceeds the node or depth limit")
            scope = dict(scopes[-1]) if scopes else {"xml": "http://www.w3.org/XML/1998/namespace"}
            scope.update(pending_namespaces)
            pending_namespaces.clear()
            scopes.append(scope)
            if root is None:
                root = item
            ignorable = item.get("{" + MC_NS + "}Ignorable")
            if ignorable is not None:
                _namespace_tokens(ignorable, scope, label, "mc:Ignorable")
            if item.tag == "{" + MC_NS + "}Choice":
                requires = item.get("Requires", "")
                if not requires.strip():
                    raise ValidationError(f"{label}: mc:Choice requires a nonempty Requires attribute")
                _namespace_tokens(requires, scope, label, "mc:Choice Requires")
                if all(scope[prefix] in INSPECT_MCE_NAMESPACES for prefix in requires.split()):
                    choices.add(item)
    except ET.ParseError as error:
        line, column = getattr(error, "position", (None, None))
        location = f" (line {line}, column {column})" if line is not None else ""
        raise XmlParseError(f"{label}: malformed XML{location}") from error
    except (UnicodeError, LookupError) as error:
        raise ValidationError(f"{label}: malformed XML") from error
    if root is None or scopes:
        raise ValidationError(f"{label}: XML has no complete root")
    if strict_pi_rejection:
        raise ValidationError(
            f"{label}: processing instructions and external stylesheets are unsupported "
            "(inspect may opt in with --allow-office-compat)"
        )
    return root


def _namespace_tokens(value: str, scope: dict[str, str], label: str, attribute: str) -> None:
    for prefix in value.split():
        if not ID_RE.fullmatch(prefix) or not scope.get(prefix):
            raise ValidationError(f"{label}: {attribute} names an undeclared namespace prefix")


def _alternate_content_branch(root: ET.Element, understood_choices: set[ET.Element], label: str) -> ET.Element | None:
    """Select the first supported Choice, preserving prefix scope from parsing."""
    selected = None
    fallback = None
    choice_count = 0
    for child in root:
        if child.tag == "{" + MC_NS + "}Choice" and fallback is None:
            choice_count += 1
            if selected is None and child in understood_choices:
                selected = child
        elif child.tag == "{" + MC_NS + "}Fallback" and fallback is None:
            fallback = child
        else:
            raise ValidationError(f"{label}: invalid mc:AlternateContent branch order or child")
    if not choice_count:
        raise ValidationError(f"{label}: mc:AlternateContent must contain at least one Choice")
    return selected if selected is not None else fallback


def _semantic_elements(root: ET.Element, understood_choices: set[ET.Element], *,
                       allow_office_compat: bool = False, diagnostics: list | None = None) -> Iterator[ET.Element]:
    """Traverse one MCE branch for text/counts; safety checks still inspect all."""
    if root.tag == "{" + MC_NS + "}AlternateContent":
        branch = _alternate_content_branch(root, understood_choices, "PPTX")
        if branch is None:
            if allow_office_compat:
                if diagnostics is not None and not any(d.get("code") == "unsupported_alternate_content_skipped" for d in diagnostics):
                    diagnostics.append({"code": "unsupported_alternate_content_skipped"})
                return
            raise ValidationError(
                "PPTX: AlternateContent has no supported Choice or Fallback for inspection "
                "(inspect may opt in with --allow-office-compat)"
            )
        for child in branch:
            yield from _semantic_elements(child, understood_choices,
                                          allow_office_compat=allow_office_compat, diagnostics=diagnostics)
        return
    yield root
    for child in root:
        yield from _semantic_elements(child, understood_choices,
                                      allow_office_compat=allow_office_compat, diagnostics=diagnostics)
