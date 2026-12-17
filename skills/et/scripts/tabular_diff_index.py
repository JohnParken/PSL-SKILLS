# SPDX-License-Identifier: MIT
"""Disk-backed exact comparison index for two physical table ranges."""
from contextlib import closing
from decimal import Context, Decimal, Inexact, localcontext
import json
import sqlite3

from tabular_compute_query import blank, decimal_value, require
from tabular_store import encode_values

DIFFERENCE_KINDS = (
    'left_only', 'right_only', 'amount_mismatch', 'duplicate_left',
    'duplicate_right', 'ambiguous_left', 'ambiguous_right',
)
DECIMAL_PRECISION = 4096


class DifferenceIndex:
    """Index typed rows in the supplied main database and scan without expansion."""

    def __init__(self, db):
        self.db = db
        self._row_counts = {'left': 0, 'right': 0}
        self._started = False
        self._finished = False
        self._summary = None
        self.db.execute(
            'CREATE TABLE _tll_diff_rows ('
            'seq INTEGER PRIMARY KEY, side TEXT NOT NULL, physical INTEGER NOT NULL, '
            'identity BLOB NOT NULL, key_values BLOB NOT NULL, amount TEXT NOT NULL, '
            'UNIQUE(side, physical))')
        self.db.execute(
            'CREATE INDEX _tll_diff_identity_order '
            'ON _tll_diff_rows(identity, side, physical)')
        self.db.execute(
            'CREATE TABLE _tll_diff_groups ('
            'identity BLOB PRIMARY KEY, left_count INTEGER NOT NULL DEFAULT 0, '
            'right_count INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID')

    @property
    def summary(self):
        """Return completed bounded counts and exact matched totals."""
        require(self._finished, 'Difference scan has not completed')
        return dict(self._summary)

    def add(self, side, physical, keys, amount):
        """Add one typed row, retaining display keys and a canonical identity."""
        require(not self._started, 'Cannot add rows after difference scanning starts')
        require(type(side) is str and side in ('left', 'right'),
                'Difference side must be left or right')
        require(type(physical) is int and physical > 0,
                'Physical row number must be a positive integer')
        require(type(keys) is list and bool(keys), 'Difference keys must be a non-empty list')
        require(not any(blank(value) for value in keys), 'Difference keys may not be blank')
        require(not blank(amount), 'Difference amount may not be blank')
        amount_value = decimal_value(amount)
        identity = encode_values(keys, canonical=True)
        key_values = encode_values(keys)
        amount_text = str(amount_value)
        try:
            self.db.execute(
                'INSERT INTO _tll_diff_rows '
                '(side, physical, identity, key_values, amount) VALUES (?,?,?,?,?)',
                (side, physical, identity, key_values, amount_text))
        except sqlite3.IntegrityError as exc:
            raise ValueError('Physical row is already indexed on this side') from exc
        left_increment = int(side == 'left')
        right_increment = int(side == 'right')
        self.db.execute(
            'INSERT INTO _tll_diff_groups (identity, left_count, right_count) '
            'VALUES (?,?,?) ON CONFLICT(identity) DO UPDATE SET '
            'left_count=left_count+excluded.left_count, '
            'right_count=right_count+excluded.right_count',
            (identity, left_increment, right_increment))
        self._row_counts[side] += 1

    def iter_differences(self):
        """Yield left-row results in order, followed by remaining right-row results."""
        require(not self._started and not self._finished, 'Difference scan may run only once')
        self._started = True
        return self._scan()

    @staticmethod
    def _display_keys(raw):
        """Decode original key labels, rendering Decimal and date tags as text."""
        values = json.loads(raw)
        require(isinstance(values, list) and bool(values), 'Invalid stored difference key')
        result = []
        for value in values:
            if isinstance(value, list):
                require(len(value) == 2 and value[0] in ('d', 't')
                        and isinstance(value[1], str), 'Invalid stored typed difference key')
                result.append(value[1])
            else:
                result.append(value)
        return result

    @staticmethod
    def _record(kind, keys, *, left_row=None, right_row=None,
                left_amount=None, right_amount=None, difference=None):
        """Build the stable flat public record shape for each reported row."""
        return {
            'kind': kind,
            'keys': keys,
            'left_row': left_row,
            'right_row': right_row,
            'left_amount': left_amount,
            'right_amount': right_amount,
            'difference': difference,
        }

    def _scan(self):
        """Stream both ordered sides and verify conservation after exhaustion."""
        counts = dict.fromkeys(DIFFERENCE_KINDS, 0)
        matched_rows = 0
        matched_left_total = Decimal(0)
        matched_right_total = Decimal(0)
        amount_difference = Decimal(0)

        with localcontext(Context(prec=DECIMAL_PRECISION)) as context:
            context.traps[Inexact] = True
            left_query = self.db.execute(
                'SELECT l.physical, l.key_values, l.amount, '
                'g.left_count, g.right_count, r.physical, r.amount '
                'FROM _tll_diff_rows AS l '
                'JOIN _tll_diff_groups AS g ON g.identity=l.identity '
                'LEFT JOIN _tll_diff_rows AS r ON r.side=\'right\' AND r.identity=CASE '
                'WHEN g.left_count=1 AND g.right_count=1 THEN l.identity END '
                'WHERE l.side=\'left\' ORDER BY l.physical')
            with closing(left_query) as rows:
                for row in rows:
                    physical, key_values, left_text, left_count, right_count, right_physical, right_text = row
                    keys = self._display_keys(key_values)
                    if left_count == 1 and right_count == 1:
                        require(right_physical is not None and right_text is not None,
                                'Unique matched comparison row is missing')
                        left_amount = decimal_value(left_text)
                        right_amount = decimal_value(right_text)
                        difference = left_amount - right_amount
                        matched_rows += 1
                        matched_left_total += left_amount
                        matched_right_total += right_amount
                        amount_difference += difference
                        if difference:
                            counts['amount_mismatch'] += 1
                            yield self._record(
                                'amount_mismatch', keys, left_row=physical,
                                right_row=right_physical, left_amount=left_text,
                                right_amount=right_text, difference=str(difference))
                    elif left_count > 1:
                        counts['duplicate_left'] += 1
                        yield self._record(
                            'duplicate_left', keys, left_row=physical,
                            left_amount=left_text)
                    elif right_count == 0:
                        counts['left_only'] += 1
                        yield self._record(
                            'left_only', keys, left_row=physical,
                            left_amount=left_text)
                    else:
                        require(right_count > 1, 'Invalid comparison group cardinality')
                        counts['ambiguous_left'] += 1
                        yield self._record(
                            'ambiguous_left', keys, left_row=physical,
                            left_amount=left_text)

            right_query = self.db.execute(
                'SELECT r.key_values, r.physical, r.amount, '
                'g.left_count, g.right_count '
                'FROM _tll_diff_rows AS r '
                'JOIN _tll_diff_groups AS g ON g.identity=r.identity '
                'WHERE r.side=\'right\' ORDER BY r.physical')
            with closing(right_query) as rows:
                for row in rows:
                    key_values, physical, right_text, left_count, right_count = row
                    keys = self._display_keys(key_values)
                    if right_count > 1:
                        counts['duplicate_right'] += 1
                        yield self._record(
                            'duplicate_right', keys, right_row=physical,
                            right_amount=right_text)
                    elif left_count == 0:
                        counts['right_only'] += 1
                        yield self._record(
                            'right_only', keys, right_row=physical,
                            right_amount=right_text)
                    elif left_count > 1:
                        counts['ambiguous_right'] += 1
                        yield self._record(
                            'ambiguous_right', keys, right_row=physical,
                            right_amount=right_text)

        left_covered = (counts['left_only'] + counts['duplicate_left']
                        + counts['ambiguous_left'] + matched_rows)
        right_covered = (counts['right_only'] + counts['duplicate_right']
                         + counts['ambiguous_right'] + matched_rows)
        require(left_covered == self._row_counts['left'], 'Left comparison row count is not conserved')
        require(right_covered == self._row_counts['right'], 'Right comparison row count is not conserved')
        require(matched_left_total - matched_right_total == amount_difference,
                'Matched amount difference is not conserved')
        self._summary = {
            **counts,
            'left_rows': self._row_counts['left'],
            'right_rows': self._row_counts['right'],
            'matched_rows': matched_rows,
            'matched_left_total': str(matched_left_total),
            'matched_right_total': str(matched_right_total),
            'amount_difference': str(amount_difference),
        }
        self._finished = True
