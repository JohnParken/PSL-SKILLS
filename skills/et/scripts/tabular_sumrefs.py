# SPDX-License-Identifier: MIT
"""Check SUM coverage and preserve bounded shared and array formula provenance."""
import re


MAX_FORMULA_LENGTH = 8192
MAX_SUM_TERMS = 256
MAX_ROW = 1048576
MAX_COLUMN = 16384
CELL_PATTERN = re.compile(r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})\Z")
SUM_PREFIX_PATTERN = re.compile(r"SUM\s*\(", re.IGNORECASE | re.ASCII)


def _column_number(letters):
    """Convert ASCII column letters to a one-based Excel column number."""
    result = 0
    for letter in letters:
        result = result * 26 + ord(letter.upper()) - ord("A") + 1
    return result


def _merge_intervals(intervals):
    """Return the union of inclusive intervals without expanding their rows."""
    merged = []
    for first, last in sorted(intervals):
        if merged and first <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], last))
        else:
            merged.append((first, last))
    return merged


def _parse_cell(cell):
    """Parse one simple A1 cell reference and reject coordinates off-grid."""
    match = CELL_PATTERN.fullmatch(cell.strip())
    if match is None:
        return None
    letters = match.group(1).upper()
    row = int(match.group(2))
    column_number = _column_number(letters)
    if row > MAX_ROW or column_number > MAX_COLUMN:
        return None
    return letters, column_number, row


def _parse_term(term):
    """Parse a same-column A1 cell or range into its normalized interval."""
    pieces = term.split(":")
    if len(pieces) == 1:
        first = _parse_cell(pieces[0])
        if first is None:
            return None
        return first[0], first[1], first[2], first[2]
    if len(pieces) != 2:
        return None
    start = _parse_cell(pieces[0])
    end = _parse_cell(pieces[1])
    if start is None or end is None or start[1] != end[1]:
        return None
    return start[0], start[1], min(start[2], end[2]), max(start[2], end[2])


def _first_uncovered(source, target):
    """Return the first row in source that is absent from target."""
    target_index = 0
    for first, last in source:
        row = first
        while target_index < len(target) and target[target_index][1] < row:
            target_index += 1
        index = target_index
        while index < len(target) and target[index][0] <= last:
            target_first, target_last = target[index]
            if target_first > row:
                return row
            row = max(row, target_last + 1)
            if row > last:
                break
            index += 1
        if row <= last:
            return row
        target_index = index
    return None


def _first_duplicate(intervals):
    """Find the first row referenced more than once within a column."""
    by_column = {}
    for letters, first, last in intervals:
        by_column.setdefault(letters, []).append((first, last))
    duplicates = []
    for column_intervals in by_column.values():
        furthest_row = 0
        for first, last in sorted(column_intervals):
            if first <= furthest_row:
                duplicates.append(first)
            furthest_row = max(furthest_row, last)
    return min(duplicates) if duplicates else None


def _result(status, reason, diagnostics=None):
    """Build the stable JSON-compatible result shape."""
    return {
        "status": status,
        "reason": reason,
        "diagnostics": diagnostics or {},
    }


def _expected_intervals(intervals):
    """Validate and merge caller-supplied expected detail intervals."""
    if not isinstance(intervals, list) or not intervals:
        return None
    parsed = []
    previous_first = 0
    for interval in intervals:
        if not isinstance(interval, (tuple, list)) or len(interval) != 2:
            return None
        first, last = interval
        if not isinstance(first, int) or isinstance(first, bool):
            return None
        if not isinstance(last, int) or isinstance(last, bool):
            return None
        if first < 1 or last < first or last > MAX_ROW or first < previous_first:
            return None
        parsed.append((first, last))
        previous_first = first
    return _merge_intervals(parsed)


def _formula_terms(formula):
    """Return parsed formula terms or a short reason for unsupported input."""
    if len(formula) > MAX_FORMULA_LENGTH:
        return None, "formula exceeds the length limit"
    source = formula.strip()
    if source.startswith("="):
        source = source[1:].strip()
    prefix = SUM_PREFIX_PATTERN.match(source)
    if prefix is None or not source.endswith(")"):
        return None, "formula is not a literal SUM expression"
    body = source[prefix.end():-1]
    if "(" in body or ")" in body:
        return None, "nested or unsupported formula syntax"
    raw_terms = body.split(",")
    if len(raw_terms) > MAX_SUM_TERMS:
        return None, "formula exceeds the term limit"
    terms = []
    for raw_term in raw_terms:
        term = _parse_term(raw_term.strip())
        if term is None:
            return None, "formula contains an unsupported reference"
        terms.append(term)
    return terms, None


def _validated_input(formula, column, intervals):
    """Validate formula, expected column, and expected interval inputs."""
    if formula is None or not isinstance(formula, str):
        return None, None, "formula is missing or is not text"
    if not isinstance(column, str) or re.fullmatch(r"[A-Z]{1,3}", column) is None:
        return None, None, "expected column is not uppercase A1 letters"
    if _column_number(column) > MAX_COLUMN:
        return None, None, "expected column is outside the worksheet grid"
    expected = _expected_intervals(intervals)
    if expected is None:
        return None, None, "expected detail intervals are empty or invalid"
    return expected, column, None


def _coverage_diagnostics(terms, column, expected):
    """Collect only the first bounded diagnostics for formula coverage."""
    raw_intervals = [(letters, first, last) for letters, _, first, last in terms]
    actual = _merge_intervals([
        (first, last) for letters, first, last in raw_intervals
        if letters == column
    ])
    diagnostics = {}
    for index, (letters, _, first, _) in enumerate(terms, start=1):
        if letters != column:
            diagnostics["first_wrong_column"] = {
                "column": letters,
                "term": index,
                "first_row": first,
            }
            break
    duplicate_row = _first_duplicate(raw_intervals)
    if duplicate_row is not None:
        diagnostics["first_duplicate_row"] = duplicate_row
    missing_row = _first_uncovered(expected, actual)
    if missing_row is not None:
        diagnostics["first_missing_row"] = missing_row
    excess_row = _first_uncovered(actual, expected)
    if excess_row is not None:
        diagnostics["first_excess_row"] = excess_row
    return diagnostics


def _mismatch_reason(diagnostics):
    """Choose a concise reason for the bounded coverage diagnostics."""
    if "first_wrong_column" in diagnostics:
        reason = "formula references an unexpected column"
    elif "first_duplicate_row" in diagnostics:
        reason = "formula references duplicate cells"
    elif "first_missing_row" in diagnostics and "first_excess_row" in diagnostics:
        reason = "formula rows differ from expected detail rows"
    elif "first_missing_row" in diagnostics:
        reason = "formula omits expected detail rows"
    else:
        reason = "formula includes rows outside expected detail ranges"
    return reason


def check_sum(formula, column, intervals):
    """Check a literal same-column SUM formula against expected detail rows.

    The function never evaluates formulas or expands ranges into individual
    cells. Unsupported or unbounded inputs return an ``unverified`` result.
    """
    expected, column, reason = _validated_input(formula, column, intervals)
    if reason is not None:
        return _result("unverified", reason)
    terms, reason = _formula_terms(formula)
    if reason is not None:
        return _result("unverified", reason)
    diagnostics = _coverage_diagnostics(terms, column, expected)
    if diagnostics:
        return _result("mismatch", _mismatch_reason(diagnostics), diagnostics)
    return _result("matched", "SUM covers expected detail rows exactly once")


_REFERENCE = re.compile(r'(\$?)([A-Za-z]{1,3})(\$?)([1-9][0-9]{0,6})')
_OPERAND = r'(?:\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}|[0-9]+(?:\.[0-9]+)?)'
_ARITHMETIC = re.compile(r'[+-]?' + _OPERAND + r'(?:[+*/^-]' + _OPERAND + r')*')
_SIMPLE_SUM = re.compile(r'SUM\(' + _REFERENCE.pattern + ':' + _REFERENCE.pattern + r'\)', re.ASCII | re.I)


def _translated(text, origin, destination):
    """Derive only simple A1 arithmetic or a single SUM range. Never evaluate."""
    if len(text) > 512 or not (_ARITHMETIC.fullmatch(text) or _SIMPLE_SUM.fullmatch(text)):
        return None

    def move(match):
        parsed = _parse_cell(match[0])
        if not parsed:
            raise ValueError('Reference outside worksheet')
        _, col, row = parsed
        if not match[1]:
            col += destination[1] - origin[1]
        if not match[3]:
            row += destination[2] - origin[2]
        if not (1 <= row <= MAX_ROW and 1 <= col <= MAX_COLUMN):
            raise ValueError('Shift outside worksheet')
        letters = ''
        while col:
            col, digit = divmod(col - 1, 26)
            letters = chr(65 + digit) + letters
        return match[1] + letters + match[3] + str(row)

    try:
        return _REFERENCE.sub(move, text)
    except ValueError:
        return None


def formula_group(attrs):
    """Keep bounded saved group evidence even when the cell has no cached value."""
    kind = attrs.get('t')
    if kind not in ('shared', 'array'):
        return None
    result = {'kind': kind, 'status': 'unresolved'}
    if kind == 'shared':
        index = attrs.get('si', '')
        if not re.fullmatch('[0-9]{1,10}', index) or int(index) > 4294967295:
            return result
        result['index'] = int(index)
    if 'ref' in attrs:
        span = attrs['ref']
        if len(span) > 32 or not all(CELL_PATTERN.fullmatch(part) for part in span.split(':')) or span.count(':') > 1:
            result['invalid_range'] = True
        else:
            result['range'] = span
    return result


def _contains(span, ref):
    ends = span.split(':')
    start, end, target = _parse_cell(ends[0]), _parse_cell(ends[-1]), _parse_cell(ref)
    return bool(start and end and target and start[1] <= target[1] <= end[1] and start[2] <= target[2] <= end[2])


def resolve_groups(cells, *, derive=True):
    """Link a shared follower only to a unique, in-range source in this worksheet."""
    anchors = {}
    for ref, cell in cells.items():
        formula = cell.get('formula')
        if not isinstance(formula, dict):
            continue
        group = formula.get('group')
        if not group or not (formula.get('text') or 'range' in group or group.get('invalid_range')):
            continue
        valid = (formula.get('text') and not formula.get('truncated') and 'range' in group
                 and _contains(group['range'], ref))
        if group['kind'] == 'array':
            if valid:
                group['status'] = 'array_source'
        elif 'index' in group:
            index = group['index']
            anchors[index] = ref if valid and index not in anchors else None
    remaining = 1024 * 1024
    for ref, cell in cells.items():
        formula = cell.get('formula')
        if not isinstance(formula, dict):
            continue
        group = formula.get('group')
        if not group or group['kind'] != 'shared':
            continue
        source = anchors.get(group.get('index'))
        if not source:
            continue
        master = cells[source]['formula']
        span = master['group']['range']
        if not _contains(span, ref):
            continue
        group.update(status='source' if source == ref else 'member', source=source, range=span)
        if derive and source != ref and remaining > 0:
            expression = _translated(master['text'], _parse_cell(source), _parse_cell(ref))
            if expression and len(expression) <= remaining:
                group['derived_text'] = expression
                remaining -= len(expression)

    if derive:
        from tabular_formula import annotate
        annotate(cells)
