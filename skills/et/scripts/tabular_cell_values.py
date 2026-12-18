# SPDX-License-Identifier: MIT
"""Decode saved worksheet cells and collect referenced shared strings."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re


MAX_SHARED_STRINGS = 1_048_576
_DATE_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"(?:T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})?)?\Z"
)


def _valid_date(value):
    """Return whether a value is a valid ISO date or date-time string."""
    if not _DATE_RE.fullmatch(value):
        return False
    try:
        if "T" in value:
            datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        else:
            date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _decode_number(raw, _strings):
    """Parse a finite decimal payload."""
    token = raw.strip()
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", token):
        return None, "invalid_number"
    try:
        value = Decimal(token)
    except (InvalidOperation, ValueError):
        return None, "invalid_number"
    if not value.is_finite() or len(value.as_tuple().digits) > 1024 or abs(value.as_tuple().exponent) > 1024:
        return None, "invalid_number"
    return value, None


def _shared_string_index(raw):
    """Parse a bounded ASCII shared-string index or return ``None``."""
    index_text = raw.strip()
    if not index_text.isascii() or not index_text.isdigit():
        return None
    significant = index_text.lstrip("0") or "0"
    if len(significant) > 7:
        return None
    return int(significant)


_ESCAPE = re.compile(r"_x([dD][89aAbB][0-9A-Fa-f]{2})__x([dD][c-fC-F][0-9A-Fa-f]{2})_|_x([0-9a-fA-F]{4})_")


def saved_text(text):
    """Decode SpreadsheetML UTF-16 escapes once, preserving protected literals and isolated surrogates."""
    if not isinstance(text, str) or "_x" not in text:
        return text

    def character(match):
        if match[2]:
            return chr(0x10000 + ((int(match[1], 16) - 0xD800) << 10) + int(match[2], 16) - 0xDC00)
        unit = int(match[3], 16)
        return match[0] if 0xD800 <= unit <= 0xDFFF else chr(unit)

    return _ESCAPE.sub(character, text)


def _decode_shared_string(raw, strings):
    """Resolve a shared-string index without accepting malformed slots."""
    index = _shared_string_index(raw)
    if index is None:
        return None, "invalid_shared_string"
    if isinstance(strings, _SharedStringReferenceCollector):
        return strings.resolve(index)
    if isinstance(strings, dict):
        value = strings.get(index)
    elif index < len(strings):
        value = strings[index]
    else:
        value = None
    if value is None:
        return None, "invalid_shared_string"
    return value, None


def _decode_boolean(raw, _strings):
    """Parse an OOXML boolean payload."""
    boolean = raw.strip(" \t\r\n")
    if boolean not in ("0", "1", "false", "true"):
        return None, "invalid_boolean"
    return boolean in ("1", "true"), None


def _decode_text(raw, _strings):
    """Return a cached string payload without trimming its content."""
    return saved_text(raw), None


def _decode_date(raw, _strings):
    """Validate and return an explicit ISO date payload."""
    date_value = raw.strip()
    if not _valid_date(date_value):
        return None, "invalid_date"
    return date_value, None


def _decode_error(_raw, _strings):
    """Mark an OOXML error value as unusable for statistics."""
    return None, "cell_error"


_VALUE_DECODERS = {
    "n": _decode_number,
    "s": _decode_shared_string,
    "b": _decode_boolean,
    "str": _decode_text,
    "d": _decode_date,
    "e": _decode_error,
}
_MISSING_REASONS = {"s": "invalid_shared_string", "b": "invalid_boolean", "e": "cell_error"}


class _SharedStringReferenceCollector(dict):
    """Resolve bounded shared-string references while recording their indices."""

    def __init__(self):
        super().__init__()
        self.wanted = set()

    def resolve(self, index):
        """Record one supported index for the selected worksheet cells."""
        if index >= MAX_SHARED_STRINGS:
            return None, "invalid_shared_string"
        self.wanted.add(index)
        return "", None


def _decode_cell(cell, strings):
    """Return (value, reason) for a selected cell using its cached OOXML value."""
    kind = cell["kind"]
    issue = "unsupported_formula" if cell["formula_unsupported"] else None
    issue = issue or ("unsupported_cell_content" if cell["unsupported"] else None)
    if issue:
        return None, issue
    if cell["inline_seen"]:
        if cell["formula"] or cell["value_seen"] or kind != "inlineStr":
            return None, "unsupported_cell_content"
        return saved_text("".join(cell["inline_parts"])), None
    raw = "".join(cell["value_parts"])
    if not cell["value_seen"] or (kind == "n" and not raw.strip()):
        reason = _MISSING_REASONS.get(kind, None if kind in ("n", "str", "inlineStr") else "unsupported_cell_type")
        return None, "missing_formula_cache" if cell["formula"] else reason
    decoder = _VALUE_DECODERS.get(kind)
    if decoder is None:
        return None, "unsupported_cell_type"
    return decoder(raw, strings)
