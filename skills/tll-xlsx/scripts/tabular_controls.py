"""Bounded summary metadata and independent arithmetic over typed detail records."""
from decimal import Decimal
import operator
import re

from tabular_compute_query import require

SPECIAL = re.compile(r'^\s*=?\s*(?:(?:_xlfn\.)?SUMIFS?|SUBTOTAL)\s*\(', re.ASCII | re.I)
ADDRESS = re.compile(r'([A-Z]{1,3})([1-9][0-9]{0,6})')
COMPARE = {'=': operator.eq, '<>': operator.ne, '<': operator.lt, '>': operator.gt, '<=': operator.le, '>=': operator.ge}


class Catalog:
    """Use the existing merge/string preflight to prepare a bounded set of controls."""

    def __init__(self):
        self.formulas = {}
        self.hidden = set()
        self.filtered = False
        self.unknown_visibility = False
        self.size = 0
        self.inputs = {}
        self.sheet = None
        self.epoch = '1900'

    def requests(self, spec, epoch):
        """Discover bounded dependencies without evaluating arbitrary expressions."""
        from tabular_criteria import parse_dynamic
        from tabular_sheet_rows import _cell_reference
        self.sheet = spec['sheet']
        self.epoch = epoch
        targets = {}
        seen = set()

        def request(sheet, ref):
            name = sheet or self.sheet
            if len(seen) < 256 and (name in targets or len(targets) < 8):
                targets.setdefault(name, {})[_cell_reference(ref)] = ref
                seen.add((name, ref))
            return 1

        for text in [*self.formulas.values(), *spec.get('_expected', ())]:
            parse_dynamic(self.normal(text), request, self.epoch)
        return targets

    def collect(self, name, points, rows):
        """Publish literal scalar operands only when the referenced sheet is complete."""
        found = {}
        for number, cells in rows:
            for index, (value, issue, formula) in cells.items():
                ref = points.get((number, index))
                if ref and not issue and not formula and (not isinstance(value, str) or len(value) <= 128):
                    found[name, ref] = value
        self.inputs.update(found)

    @staticmethod
    def normal(text):
        """Recognize the explicit OOXML future-function prefix for SUMIFS."""
        return re.sub(r'^\s*=?\s*_xlfn\.(?=SUMIFS\s*\()', '', text, flags=re.ASCII | re.I)

    def parse(self, text):
        """Resolve literal inputs within this snapshot only."""
        from tabular_criteria import parse_dynamic
        return parse_dynamic(self.normal(text), lambda sheet, ref: self.inputs.get((sheet or self.sheet, ref)), self.epoch)

    def note(self, ref, text):
        """Ignore ordinary expressions; excess controls stay explicitly unverified."""
        if (ref and text and len(text) <= 8192 and len(self.formulas) < 128 and self.size+len(text) <= 65536
                and ADDRESS.fullmatch(ref) and SPECIAL.match(text)):
            self.formulas[ref] = text
            self.size += len(text)

    def binary(self, sheet):
        """Read only standalone BIFF expressions already transcribed by the ET reader."""
        for ref, cell in sheet['cells'].items():
            formula = cell.get('formula')
            if isinstance(formula, dict) and not formula.get('flags_raw', 0) & 8:
                self.note(ref, formula.get('formula_text'))
        visibility = sheet.get('visibility', {})
        self.hidden = {r['row_zero_based']+1 for r in visibility.get('rows', []) if r.get('hidden_saved')}
        filters = visibility.get('filters', {})
        self.filtered = bool(filters.get('saved_filter_mode') or filters.get('records'))
        self.unknown_visibility = bool(visibility.get('validation_issue'))

    def callbacks(self, handler):
        """Forward all guarded XML callbacks; retain no worksheet text except bounded formulas."""
        ref = None
        expression = None

        def start(local, attrs, path):
            nonlocal ref, expression
            handler.start(local, attrs, path)
            if local == 'row' and len(path) == 3 and attrs.get('hidden', '0') not in ('0', 'false'):
                row = attrs.get('r', '')
                if attrs.get('hidden') in ('1', 'true') and re.fullmatch('[1-9][0-9]{0,6}', row) and len(self.hidden) < 65536:
                    self.hidden.add(int(row))
                else:
                    self.unknown_visibility = True
            elif local == 'autoFilter' and len(path) == 2:
                self.filtered = True
            elif local == 'sheetFormatPr' and attrs.get('zeroHeight') in ('1', 'true'):
                self.unknown_visibility = True
            elif local == 'c' and len(path) == 4:
                ref = attrs.get('r')
            elif local == 'f' and len(path) == 5 and attrs.get('t', 'normal') == 'normal':
                expression = ''

        def text(data, path):
            nonlocal expression
            handler.text(data, path)
            if expression is not None:
                expression = expression+data if len(expression)+len(data) <= 8192 else None

        def end(local, path):
            nonlocal expression
            handler.end(local, path)
            if local == 'f' and len(path) == 5:
                self.note(ref, expression)
                expression = None

        return start, end, text


def _matches(value, op, operand):
    if isinstance(operand, str):
        if not isinstance(value, str) or op not in ('=', '<>'):
            return None
        if any(char in operand for char in '*?~'):
            from tabular_criteria import wildcard_match
            matched = wildcard_match(value, operand)
            return matched if matched is None or op == '=' else not matched
        return COMPARE[op](value.casefold(), operand.casefold())
    if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
        return None
    return COMPARE[op](value, operand)


class Rule:
    """Accumulate a summary using its own physical operands, never its cached value."""

    def __init__(self, parsed, names, catalog):
        self.parsed = parsed
        self.catalog = catalog
        self.criteria = [(list(names).index(col) if col in names else None, op, value)
                         for (col, _, _), op, value in parsed['criteria']]
        self.amount = Decimal(0)
        self.unknown = False
        self.count = 0

    def add(self, row, cells, value):
        """A missing or ambiguous criterion cannot be silently counted as false."""
        _, first, last = self.parsed['sum_range']
        if not first <= row <= last:
            return
        self.count += 1
        code = self.parsed['code']
        if code:
            if self.catalog.unknown_visibility or self.catalog.filtered and code == 9 and row in self.catalog.hidden:
                self.unknown = True
            if code == 109 and row in self.catalog.hidden:
                return
        for index, op, operand in self.criteria:
            match = None if index is None else _matches(cells[index][0], op, operand)
            if match is None:
                self.unknown = True
                return
            if not match:
                return
        if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
            self.unknown = True
        else:
            self.amount += value

    def evaluate(self, letter, control, expected, nested):
        """Verify range alignment separately from optional independent business intent."""
        parsed = self.parsed
        col, first, last = parsed['sum_range']
        errors = []
        if col != letter:
            errors.append('wrong_sum_column')
        if any((low, high) != (first, last) for (_, low, high), _, _ in parsed['criteria']):
            errors.append('misaligned_criteria')
        if expected and expected != parsed:
            errors.append('unexpected_formula_or_condition')
        if control.rows and not control.truncated:
            skipped = sum(first <= row <= last for row in nested) if parsed['code'] else 0
            if (self.count != control.rows or first != control.start or last-first+1 != control.rows+skipped):
                errors.append('unexpected_detail_range')
        uncertain = self.unknown or not control.rows or control.truncated
        status = 'mismatch' if errors else 'unverified' if uncertain else 'matched'
        report = dict(status=status, function=parsed['function'], reason=','.join(errors) or status,
                      expected_formula_supplied=bool(expected))
        return report, None if uncertain or any(reason != 'unexpected_formula_or_condition' for reason in errors) else self.amount


class FormulaAudit:
    """Bind rules for one metric before consuming any details."""

    def __init__(self, catalog, names, letter, bounds, expected):
        self.letter = letter
        self.expected = {}
        self.rules = {}
        self.nested = set()
        self.catalog = catalog
        for ref, text in expected.items():
            match = ADDRESS.fullmatch(ref)
            require(match and match[1] in names and bounds[0] <= int(match[2]) <= bounds[2], 'Invalid expected formula cell')
            if match[1] == letter:
                rule = catalog.parse(text)
                self.expected[int(match[2])] = Rule(rule, names, catalog) if rule else None
        for ref, text in catalog.formulas.items():
            match = ADDRESS.fullmatch(ref)
            if match[1] == letter and bounds[0] <= int(match[2]) <= bounds[2]:
                parsed = catalog.parse(text)
                if parsed:
                    self.rules[int(match[2])] = Rule(parsed, names, catalog)

    def add(self, row, cells, value):
        """Maintain totals without storing a copy of the fact table."""
        for rule in self.expected.values():
            if rule:
                rule.add(row, cells, value)
        for rule in self.rules.values():
            rule.add(row, cells, value)

    def check(self, row, formula, control):
        """Only use the preflight formula if the actual cell confirms its identity."""
        if row in self.expected and self.expected[row] is None:
            del self.expected[row]
            return dict(status='unverified', reason='unsupported_or_unresolved_expectation'), None
        expected = self.expected.pop(row, None)
        if row in self.rules and formula == self.catalog.formulas.get(self.letter+str(row)):
            rule = self.rules.pop(row)
            report, value = rule.evaluate(self.letter, control, expected.parsed if expected else None, self.nested)
            if expected and expected.parsed != rule.parsed:
                _, intended = expected.evaluate(self.letter, control, None, self.nested)
                report['intended_amount'] = str(intended) if intended is not None else None
                report['actual_formula_amount'] = str(value) if value is not None else None
            if rule.parsed['code']:
                self.nested.add(row)
            return report, value
        if expected or isinstance(formula, str) and SPECIAL.match(formula):
            return dict(status='unverified', reason='missing_or_unsupported_formula'), None
        return None, None
