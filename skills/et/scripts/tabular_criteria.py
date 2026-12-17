#!/usr/bin/env python3
"""Parse a bounded subset of literal table-summary formulas."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Callable, Optional


MAX_FORMULA_LENGTH = 8192
MAX_LITERAL_LENGTH = 128
MAX_NUMERIC_DIGITS = 100
MAX_EXCEL_ROW = 1_048_576
MAX_EXCEL_COLUMN = 16_384

_FUNCTION_RE = re.compile(r"([A-Za-z]+)\s*\(", re.ASCII)
_RANGE_RE = re.compile(
    r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})"
    r"(?::\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6}))?\Z",
    re.ASCII,
)
_NUMBER_RE = re.compile(
    r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\Z",
    re.ASCII,
)
_EXPONENT_NUMBER_RE = re.compile(
    r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)[eE][+-]?[0-9]+\Z",
    re.ASCII,
)
_DYNAMIC_CELL_RE = re.compile(r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})\Z", re.ASCII)
_DATE_CRITERION_RE = re.compile(
    r"DATE\s*\(\s*([0-9]{4})\s*,\s*([0-9]{1,2})\s*,"
    r"\s*([0-9]{1,2})\s*\)\Z",
    re.ASCII | re.IGNORECASE,
)

RangeSpec = tuple[str, int, int]
CriterionSpec = tuple[RangeSpec, str, Decimal | str]
ResolverValue = str | int | Decimal | None
Resolver = Callable[[Optional[str], str], ResolverValue]


def _split_arguments(source: str) -> Optional[list[str]]:
    """Split one call's arguments without treating quoted commas as delimiters."""
    arguments = []
    start = 0
    inside_string = False
    index = 0
    while index < len(source):
        char = source[index]
        if inside_string:
            if char == '"':
                if index + 1 < len(source) and source[index + 1] == '"':
                    index += 2
                    continue
                inside_string = False
        elif char == '"':
            inside_string = True
        elif char in "()":
            return None
        elif char == ",":
            arguments.append(source[start:index].strip())
            start = index + 1
        index += 1

    if inside_string:
        return None
    arguments.append(source[start:].strip())
    if any(not argument for argument in arguments):
        return None
    return arguments


def _parse_call(formula: object) -> Optional[tuple[str, list[str]]]:
    """Return the function name and arguments for one complete function call."""
    if not isinstance(formula, str) or len(formula) > MAX_FORMULA_LENGTH:
        return None

    source = formula.strip()
    if source.startswith("="):
        source = source[1:].strip()
    match = _FUNCTION_RE.match(source)
    if match is None or not source.endswith(")"):
        return None

    function = match.group(1).upper()
    body = source[match.end():-1]
    arguments = _split_arguments(body)
    if arguments is None:
        return None
    return function, arguments


def _column_number(column: str) -> int:
    """Convert an ASCII Excel column label to its one-based number."""
    number = 0
    for char in column.upper():
        number = number * 26 + ord(char) - ord("A") + 1
    return number


def _parse_range(source: str) -> Optional[RangeSpec]:
    """Parse a same-column A1 cell or range and preserve its endpoints."""
    match = _RANGE_RE.fullmatch(source)
    if match is None:
        return None

    first_column, first_row, last_column, last_row = match.groups()
    first_column = first_column.upper()
    last_column = (last_column or first_column).upper()
    first_row_number = int(first_row)
    last_row_number = int(last_row) if last_row is not None else first_row_number
    if first_column != last_column:
        return None
    if _column_number(first_column) > MAX_EXCEL_COLUMN:
        return None
    if first_row_number > MAX_EXCEL_ROW or last_row_number > MAX_EXCEL_ROW:
        return None
    return first_column, first_row_number, last_row_number


def _decode_quoted_literal(source: str) -> Optional[str]:
    """Decode one Excel double-quoted literal with doubled quote escapes."""
    if len(source) < 2 or source[0] != '"' or source[-1] != '"':
        return None

    pieces = []
    literal_length = 0
    index = 1
    end = len(source) - 1
    while index < end:
        char = source[index]
        if char == '"':
            if index + 1 >= end or source[index + 1] != '"':
                return None
            pieces.append('"')
            literal_length += 1
            index += 2
        else:
            pieces.append(char)
            literal_length += len(char)
            index += 1
        if literal_length > MAX_LITERAL_LENGTH:
            return None
    return "".join(pieces)


def _decimal_value(source: str) -> Optional[Decimal]:
    """Parse a plain decimal literal within the digit limit."""
    if not _NUMBER_RE.fullmatch(source):
        return None
    if sum("0" <= char <= "9" for char in source) > MAX_NUMERIC_DIGITS:
        return None
    try:
        return Decimal(source)
    except InvalidOperation:
        return None


def _operator_operand(literal: str) -> tuple[str, str]:
    """Separate a supported leading comparison operator from its operand."""
    for operator in ("<=", ">=", "<>", "=", "<", ">"):
        if literal.startswith(operator):
            return operator, literal[len(operator):]
    return "=", literal


def _parse_quoted_criterion(source: str) -> Optional[tuple[str, Decimal | str]]:
    """Parse one quoted literal criterion, including its optional operator."""
    literal = _decode_quoted_literal(source)
    if literal is None or not literal or len(literal) > MAX_LITERAL_LENGTH:
        return None
    operator, operand = _operator_operand(literal)
    if not operand or any(char in operand for char in "*?~"):
        return None
    if _EXPONENT_NUMBER_RE.fullmatch(operand):
        return None
    decimal_value = _decimal_value(operand)
    if decimal_value is not None:
        return operator, decimal_value
    if _NUMBER_RE.fullmatch(operand):
        return None
    return operator, operand


def _parse_criterion(source: str) -> Optional[tuple[str, Decimal | str]]:
    """Parse a numeric scalar or quoted text criterion and its operator."""
    if source.startswith('"'):
        return _parse_quoted_criterion(source)
    if _EXPONENT_NUMBER_RE.fullmatch(source):
        return None
    decimal_value = _decimal_value(source)
    if decimal_value is None:
        return None
    return "=", decimal_value


def _summary(function: str, sum_range: RangeSpec,
             criteria: list[CriterionSpec], code: Optional[int] = None) -> dict[str, object]:
    """Build the stable internal parse result."""
    return {
        "function": function,
        "code": code,
        "sum_range": sum_range,
        "criteria": criteria,
    }


def _parse_subtotal(arguments: list[str]) -> Optional[dict[str, object]]:
    """Parse a SUBTOTAL call with one supported aggregate code."""
    if len(arguments) != 2 or arguments[0] not in {"9", "109"}:
        return None
    sum_range = _parse_range(arguments[1])
    if sum_range is None:
        return None
    return _summary("SUBTOTAL", sum_range, [], int(arguments[0]))


def _parse_sumif(arguments: list[str]) -> Optional[dict[str, object]]:
    """Parse one SUMIF criterion and an optional sum range."""
    if len(arguments) not in {2, 3}:
        return None
    criteria_range = _parse_range(arguments[0])
    criterion = _parse_criterion(arguments[1])
    if criteria_range is None or criterion is None:
        return None
    sum_range = _parse_range(arguments[2]) if len(arguments) == 3 else criteria_range
    if sum_range is None:
        return None
    criteria = [(criteria_range, criterion[0], criterion[1])]
    return _summary("SUMIF", sum_range, criteria)


def _parse_sumifs(arguments: list[str]) -> Optional[dict[str, object]]:
    """Parse SUMIFS with one to eight literal criterion pairs."""
    if len(arguments) < 3 or len(arguments) > 17 or len(arguments) % 2 == 0:
        return None
    sum_range = _parse_range(arguments[0])
    if sum_range is None:
        return None
    criteria = []
    for index in range(1, len(arguments), 2):
        criteria_range = _parse_range(arguments[index])
        criterion = _parse_criterion(arguments[index + 1])
        if criteria_range is None or criterion is None:
            return None
        criteria.append((criteria_range, criterion[0], criterion[1]))
    return _summary("SUMIFS", sum_range, criteria)


def parse_summary(formula: object) -> Optional[dict[str, object]]:
    """Parse supported SUMIF, SUMIFS, or SUBTOTAL formulas; reject all else."""
    parsed = _parse_call(formula)
    if parsed is None:
        return None
    function, arguments = parsed
    if function == "SUBTOTAL":
        return _parse_subtotal(arguments)
    if function == "SUMIF":
        return _parse_sumif(arguments)
    if function == "SUMIFS":
        return _parse_sumifs(arguments)
    return None


def _split_dynamic_arguments(source: str) -> Optional[list[str]]:
    """Split aggregate arguments while allowing one nested DATE call."""
    arguments = []
    start = 0
    inside_string = False
    inside_sheet = False
    depth = 0
    index = 0
    while index < len(source):
        char = source[index]
        if inside_string:
            if char == '"':
                if index + 1 < len(source) and source[index + 1] == '"':
                    index += 2
                    continue
                inside_string = False
        elif inside_sheet:
            if char == "'":
                if index + 1 < len(source) and source[index + 1] == "'":
                    index += 2
                    continue
                inside_sheet = False
        elif char == "'":
            inside_sheet = True
        elif char == '"':
            inside_string = True
        elif char == "(":
            depth += 1
            if depth > 1:
                return None
        elif char == ")":
            depth -= 1
            if depth < 0:
                return None
        elif char == "," and depth == 0:
            arguments.append(source[start:index].strip())
            start = index + 1
        index += 1

    if inside_string or inside_sheet or depth != 0:
        return None
    arguments.append(source[start:].strip())
    if any(not argument for argument in arguments):
        return None
    return arguments


def _parse_dynamic_call(
    formula: object,
) -> Optional[tuple[str, list[str]]]:
    """Parse one aggregate call without accepting nested expressions."""
    if not isinstance(formula, str) or len(formula) > MAX_FORMULA_LENGTH:
        return None

    source = formula.strip()
    if source.startswith("="):
        source = source[1:].strip()
    match = _FUNCTION_RE.match(source)
    if match is None or not source.endswith(")"):
        return None

    function = match.group(1).upper()
    body = source[match.end():-1]
    arguments = _split_dynamic_arguments(body)
    if arguments is None:
        return None
    return function, arguments


def _valid_wildcard_pattern(pattern: str) -> bool:
    """Check Excel wildcard escapes without interpreting the pattern."""
    if len(pattern) > MAX_LITERAL_LENGTH:
        return False
    index = 0
    while index < len(pattern):
        if pattern[index] == "~":
            if index + 1 >= len(pattern) or pattern[index + 1] not in "*?~":
                return False
            index += 2
        else:
            index += 1
    return True


def wildcard_match(value: object, pattern: object) -> Optional[bool]:
    """Match a bounded Excel wildcard pattern case-insensitively in full."""
    if not isinstance(value, str) or not isinstance(pattern, str):
        return None
    if len(value) > 4096 or not _valid_wildcard_pattern(pattern):
        return None

    tokens = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "~":
            tokens.append(("literal", pattern[index + 1]))
            index += 2
        elif char in "*?":
            tokens.append((char, ""))
            index += 1
        else:
            tokens.append(("literal", char))
            index += 1

    previous = [False] * (len(value) + 1)
    previous[0] = True
    for kind, token in tokens:
        current = [False] * (len(value) + 1)
        if kind == "*":
            current[0] = previous[0]
            for value_index in range(1, len(value) + 1):
                current[value_index] = (
                    previous[value_index] or current[value_index - 1]
                )
        elif kind == "?":
            for value_index in range(1, len(value) + 1):
                current[value_index] = previous[value_index - 1]
        else:
            folded_token = token.casefold()
            for value_index in range(1, len(value) + 1):
                current[value_index] = (
                    previous[value_index - 1]
                    and value[value_index - 1].casefold() == folded_token
                )
        previous = current
    return previous[-1]


def _valid_unquoted_sheet(sheet: str) -> bool:
    """Accept simple unquoted sheet identifiers, including Unicode names."""
    if not sheet or len(sheet) > 31:
        return False
    if not (sheet[0].isalpha() or sheet[0] == "_"):
        return False
    return all(char.isalnum() or char in "_." for char in sheet)


def _split_sheet_reference(source: str) -> Optional[tuple[Optional[str], str]]:
    """Separate an optional internal sheet name from an A1 cell address."""
    if not source.startswith("'"):
        if "!" not in source:
            return None, source
        if source.count("!") != 1:
            return None
        sheet, address = source.split("!", 1)
        if not _valid_unquoted_sheet(sheet):
            return None
    else:
        pieces = []
        index = 1
        while index < len(source):
            char = source[index]
            if char == "'":
                if index + 1 < len(source) and source[index + 1] == "'":
                    pieces.append("'")
                    index += 2
                    continue
                break
            pieces.append(char)
            index += 1
        if index >= len(source) or source[index] != "'":
            return None
        if index + 1 >= len(source) or source[index + 1] != "!":
            return None
        sheet = "".join(pieces)
        address = source[index + 2:]

    if (
        not sheet
        or len(sheet) > 31
        or any(char in sheet for char in "[]:*?/\\")
    ):
        return None
    return sheet, address


def _parse_dynamic_reference(
    source: str,
) -> Optional[tuple[Optional[str], str]]:
    """Normalize one permitted cell reference for the resolver callback."""
    separated = _split_sheet_reference(source)
    if separated is None:
        return None
    sheet, address = separated
    match = _DYNAMIC_CELL_RE.fullmatch(address)
    if match is None:
        return None

    column, row = match.groups()
    column = column.upper()
    if _column_number(column) > MAX_EXCEL_COLUMN:
        return None
    if int(row) > MAX_EXCEL_ROW:
        return None
    return sheet, f"{column}{row}"


def _excel_date_serial(year: int, month: int, day_number: int,
                       epoch: str) -> Optional[Decimal]:
    """Convert a real calendar date to a bounded Excel date serial."""
    try:
        parsed_date = date(year, month, day_number)
    except ValueError:
        return None

    if epoch == "1900":
        base_date = date(1899, 12, 31)
        if parsed_date < date(1900, 1, 1):
            return None
        serial = (parsed_date - base_date).days
        if parsed_date >= date(1900, 3, 1):
            serial += 1
    elif epoch == "1904":
        base_date = date(1904, 1, 1)
        if parsed_date < base_date:
            return None
        serial = (parsed_date - base_date).days
    else:
        return None
    return Decimal(serial)


def _parse_date_criterion(source: str,
                          epoch: str) -> Optional[Decimal]:
    """Parse the explicitly supported DATE(year, month, day) expression."""
    match = _DATE_CRITERION_RE.fullmatch(source)
    if match is None:
        return None
    year, month, day_number = (int(value) for value in match.groups())
    return _excel_date_serial(year, month, day_number, epoch)


def _bounded_numeric_value(value: object) -> Optional[Decimal]:
    """Accept finite, bounded numeric results returned by the resolver."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        if value.bit_length() > 333:
            return None
        return Decimal(value)
    if not isinstance(value, Decimal) or not value.is_finite():
        return None
    parts = value.as_tuple()
    if len(parts.digits) > MAX_NUMERIC_DIGITS:
        return None
    if abs(parts.exponent) > MAX_NUMERIC_DIGITS:
        return None
    if value != 0 and abs(value.adjusted()) > MAX_NUMERIC_DIGITS - 1:
        return None
    return value


def _parse_text_criterion(
    source: str,
) -> Optional[tuple[str, Decimal | str]]:
    """Parse a bounded criterion string, retaining valid wildcard syntax."""
    if not source or len(source) > MAX_LITERAL_LENGTH:
        return None
    operator, operand = _operator_operand(source)
    if not operand:
        return None
    if _EXPONENT_NUMBER_RE.fullmatch(operand):
        return None
    decimal_value = _decimal_value(operand)
    if decimal_value is not None:
        return operator, decimal_value
    if _NUMBER_RE.fullmatch(operand):
        return None
    if any(char in operand for char in "*?~"):
        if not _valid_wildcard_pattern(operand):
            return None
    return operator, operand


def _resolve_dynamic_reference(
    source: str,
    resolve: Callable[[Optional[str], str], object],
) -> Optional[object]:
    """Call the resolver only for a syntactically valid internal cell ref."""
    reference = _parse_dynamic_reference(source)
    if reference is None:
        return None
    try:
        return resolve(reference[0], reference[1])
    except (ValueError, LookupError, ArithmeticError):
        return None


def _parse_resolved_criterion(
    value: object,
    operator: Optional[str] = None,
) -> Optional[tuple[str, Decimal | str]]:
    """Convert one resolver value into the parser's existing criterion shape."""
    numeric_value = _bounded_numeric_value(value)
    if numeric_value is not None:
        return operator or "=", numeric_value
    if not isinstance(value, str):
        return None
    combined = f"{operator}{value}" if operator is not None else value
    return _parse_text_criterion(combined)


def _find_unquoted_ampersands(source: str) -> list[int]:
    """Locate concatenation operators outside Excel double-quoted strings."""
    positions = []
    inside_string = False
    inside_sheet = False
    index = 0
    while index < len(source):
        char = source[index]
        if inside_string:
            if char == '"':
                if index + 1 < len(source) and source[index + 1] == '"':
                    index += 2
                    continue
                inside_string = False
        elif inside_sheet:
            if char == "'":
                if index + 1 < len(source) and source[index + 1] == "'":
                    index += 2
                    continue
                inside_sheet = False
        elif char == "'":
            inside_sheet = True
        elif char == '"':
            inside_string = True
        elif char == "&" and not inside_sheet:
            positions.append(index)
        index += 1
    if inside_string or inside_sheet:
        return []
    return positions


def _parse_dynamic_criterion(
    source: str,
    resolve: Callable[[Optional[str], str], object],
    epoch: str,
) -> Optional[tuple[str, Decimal | str]]:
    """Parse a literal, one cell criterion, or a bounded operator expression."""
    ampersands = _find_unquoted_ampersands(source)
    if len(ampersands) > 1:
        return None
    if ampersands:
        split_at = ampersands[0]
        prefix = _decode_quoted_literal(source[:split_at].strip())
        reference = source[split_at + 1:].strip()
        if prefix not in {"=", "<>", "<", "<=", ">", ">="} or not reference:
            return None
        serial = _parse_date_criterion(reference, epoch)
        if serial is not None:
            return prefix, serial
        resolved = _resolve_dynamic_reference(reference, resolve)
        if resolved is None:
            return None
        return _parse_resolved_criterion(resolved, prefix)

    literal = _decode_quoted_literal(source)
    if literal is not None:
        return _parse_text_criterion(literal)
    numeric_value = _decimal_value(source)
    if numeric_value is not None:
        return "=", numeric_value
    if _EXPONENT_NUMBER_RE.fullmatch(source):
        return None
    serial = _parse_date_criterion(source, epoch)
    if serial is not None:
        return "=", serial
    resolved = _resolve_dynamic_reference(source, resolve)
    if resolved is None:
        return None
    return _parse_resolved_criterion(resolved)


def _parse_dynamic_sumif(
    arguments: list[str],
    resolve: Callable[[Optional[str], str], object],
    epoch: str,
) -> Optional[dict[str, object]]:
    """Parse SUMIF with one resolved or literal criterion."""
    if len(arguments) not in {2, 3}:
        return None
    criteria_range = _parse_range(arguments[0])
    criterion = _parse_dynamic_criterion(arguments[1], resolve, epoch)
    if criteria_range is None or criterion is None:
        return None
    sum_range = _parse_range(arguments[2]) if len(arguments) == 3 else criteria_range
    if sum_range is None:
        return None
    return _summary("SUMIF", sum_range, [(criteria_range, criterion[0], criterion[1])])


def _parse_dynamic_sumifs(
    arguments: list[str],
    resolve: Callable[[Optional[str], str], object],
    epoch: str,
) -> Optional[dict[str, object]]:
    """Parse SUMIFS with one to eight bounded criteria pairs."""
    if len(arguments) < 3 or len(arguments) > 17 or len(arguments) % 2 == 0:
        return None
    sum_range = _parse_range(arguments[0])
    if sum_range is None:
        return None
    criteria = []
    for index in range(1, len(arguments), 2):
        criteria_range = _parse_range(arguments[index])
        criterion = _parse_dynamic_criterion(arguments[index + 1], resolve, epoch)
        if criteria_range is None or criterion is None:
            return None
        criteria.append((criteria_range, criterion[0], criterion[1]))
    return _summary("SUMIFS", sum_range, criteria)


def parse_dynamic(
    formula: object,
    resolve: Resolver,
    epoch: str,
) -> Optional[dict[str, object]]:
    """Parse summary formulas with bounded, resolver-backed criteria."""
    if not isinstance(epoch, str) or epoch not in {"1900", "1904"}:
        return None
    if not callable(resolve):
        return None
    parsed = _parse_dynamic_call(formula)
    if parsed is None:
        return None
    function, arguments = parsed
    if function == "SUBTOTAL":
        return _parse_subtotal(arguments)
    if function == "SUMIF":
        return _parse_dynamic_sumif(arguments, resolve, epoch)
    if function == "SUMIFS":
        return _parse_dynamic_sumifs(arguments, resolve, epoch)
    return None
