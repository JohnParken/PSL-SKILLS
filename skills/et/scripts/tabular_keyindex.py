# SPDX-License-Identifier: MIT
"""Disk-backed exact-key reconciliation for one total and several parts."""
from contextlib import closing
from datetime import date
from decimal import Context, Decimal, Inexact, localcontext
from heapq import merge
from itertools import groupby
import json
import sqlite3

from tabular_compute_query import decimal_value, require
from tabular_store import decode_values, encode_values

EXAMPLE_LIMIT = 3
KEY_PREVIEW_LIMIT = 160
DECIMAL_PRECISION = 4096


class KeyIndex:
    """Store rows by source and compare exact composite keys without Python indexes."""

    def __init__(self, db):
        self.db = db
        self._create_tables()

    def _create_tables(self):
        """Create private row and ordered identity indexes in the caller's database."""
        statements = (
            'CREATE TABLE _tll_key_rows ('
            'source BLOB NOT NULL, physical INTEGER NOT NULL, identity BLOB, '
            'key_json BLOB NOT NULL, key_display TEXT NOT NULL, invalid_reason TEXT, '
            'line_identity BLOB, line_json BLOB, line_reason TEXT, amount TEXT, '
            'PRIMARY KEY(source, physical)) WITHOUT ROWID',
            'CREATE INDEX _tll_key_identity_order '
            'ON _tll_key_rows(source, identity, line_identity, physical) '
            'WHERE identity IS NOT NULL',
        )
        for statement in statements:
            with closing(self.db.execute(statement)):
                pass

    def add(self, source, row, values, amount, *, line=None):
        """Index one physical row and its optional typed child-key list."""
        source_blob = self._source_blob(source)
        require(type(row) is int and row > 0, 'Physical row must be a positive integer')
        require(type(values) is list, 'Key values must be a list')
        require(amount is None or type(amount) is Decimal,
                'Amount must be an exact Decimal or None')
        require(line is None or type(line) is list,
                'Child key values must be a list or None')

        invalid_reason = self._invalid_key_reason(values)
        identity = None if invalid_reason else self._identity(values)
        key_json = self._safe_values(values)
        key_display = self._key_display(values)
        line_reason = self._invalid_key_reason(line) if line is not None else None
        line_identity = None
        line_json = None
        if line is not None:
            line_json = self._safe_values(line)
            if line_reason is None:
                line_identity = self._identity(line)
        amount_text = None if amount is None else str(decimal_value(amount))
        try:
            with closing(self.db.execute(
                    'INSERT INTO _tll_key_rows '
                    '(source, physical, identity, key_json, key_display, invalid_reason, '
                    'line_identity, line_json, line_reason, amount) '
                    'VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (source_blob, row, identity, key_json, key_display, invalid_reason,
                     line_identity, line_json, line_reason, amount_text))):
                pass
        except sqlite3.IntegrityError as exc:
            raise ValueError('Physical row is already indexed for this source') from exc

    def compare(self, total, parts, *, cardinality='one_to_one', emit=None):
        """Compare unique or child-keyed parent groups and report exact differences."""
        require(cardinality in ('one_to_one', 'one_to_many', 'many_to_one'),
                'Unsupported reconciliation cardinality')
        require(emit is None or callable(emit), 'Emit must be callable or None')
        total_blob = self._source_blob(total)
        require(type(parts) is list, 'Parts must be a list of source tuples')
        part_blobs = [self._source_blob(source) for source in parts]
        summary = {
            'status': 'balanced',
            'matched': 0,
            'paired': 0,
            'amount_mismatch': 0,
            'missing_in_total': 0,
            'missing_in_parts': 0,
            'duplicate_keys': 0,
            'invalid_keys': 0,
            'missing_amounts': 0,
            'examples': [],
        }
        if emit is not None:
            summary['difference_rows'] = 0
        candidates = []
        candidate_counts = {}
        self._collect_invalid(
            [total_blob], 'total', summary, candidates, candidate_counts, emit)
        self._collect_invalid(
            part_blobs, 'parts', summary, candidates, candidate_counts, emit)

        total_groups = self._groups([total_blob])
        part_groups = self._groups(part_blobs)
        try:
            with localcontext(Context(prec=DECIMAL_PRECISION)) as context:
                context.traps[Inexact] = True
                self._compare_groups(
                    total_groups, part_groups, summary, candidates, candidate_counts,
                    cardinality, total_blob, part_blobs, emit)
        finally:
            total_groups.close()
            part_groups.close()

        summary['examples'] = candidates[:EXAMPLE_LIMIT]
        if summary['invalid_keys'] or summary['duplicate_keys'] or summary['missing_amounts']:
            summary['status'] = 'unverified'
        elif (summary['amount_mismatch'] or summary['missing_in_total']
              or summary['missing_in_parts']):
            summary['status'] = 'mismatch'
        return summary

    @staticmethod
    def _source_blob(source):
        """Validate and encode a sheet or file, sheet, range, and column source."""
        require(type(source) is tuple and len(source) in (3, 4)
                and all(type(value) is str for value in source),
                'Source must be a (sheet, range, column) or '
                '(file, sheet, range, column) string tuple')
        return encode_values(source)

    @staticmethod
    def _invalid_key_reason(values):
        """Classify missing, whitespace-only, and unsupported composite keys."""
        if not values:
            return 'empty'
        for value in values:
            if value is None or (type(value) is str and value == ''):
                return 'blank'
            if type(value) is str and not value.strip():
                return 'whitespace'
            if type(value) is Decimal and not value.is_finite():
                return 'unsupported'
            if type(value) not in (str, Decimal, int, date):
                return 'unsupported'
        return None

    @staticmethod
    def _identity(values):
        """Use typed canonical values while making equal Decimal and integer keys equal."""
        normalized = (Decimal(value) if type(value) is int else value for value in values)
        return encode_values(normalized, canonical=True)

    @staticmethod
    def _safe_values(values):
        """Encode full keys as JSON-safe typed values without invoking repr on objects."""
        safe = []
        for value in values:
            if isinstance(value, Decimal):
                safe.append(['d', str(value)])
            elif type(value) is date:
                safe.append(['t', value.isoformat()])
            elif type(value) is float:
                safe.append(['unsupported', 'float', str(value)])
            elif value is None or type(value) in (str, int, bool):
                safe.append(value)
            else:
                kind = type(value)
                safe.append(['unsupported', kind.__module__ + '.' + kind.__qualname__])
        return json.dumps(safe, ensure_ascii=False, separators=(',', ':')).encode('utf-8')

    @staticmethod
    def _key_display(values):
        """Build a bounded preview without calling unsupported objects' repr methods."""
        display_values = []
        for value in values[:8]:
            if type(value) is str:
                display_values.append(value[:48] + ('…' if len(value) > 48 else ''))
            elif type(value) is Decimal:
                text = str(value)
                display_values.append(text[:48] + ('…' if len(text) > 48 else ''))
            elif type(value) is date:
                display_values.append(value.isoformat())
            elif type(value) is int or value is None:
                display_values.append(value)
            else:
                display_values.append('<unsupported>')
        if len(values) > 8:
            display_values.append('…')
        text = json.dumps(display_values, ensure_ascii=False, separators=(',', ':'))
        if len(text) > KEY_PREVIEW_LIMIT:
            text = text[:KEY_PREVIEW_LIMIT - 1] + '…'
        return text

    def _collect_invalid(self, sources, side, summary, candidates, candidate_counts, emit):
        """Count invalid parent rows and emit their complete source records when asked."""
        for source_blob in sources:
            query = self.db.execute(
                'SELECT physical, key_json, key_display, invalid_reason, line_json, '
                'line_reason, amount FROM _tll_key_rows '
                'WHERE source=? AND identity IS NULL ORDER BY physical', (source_blob,))
            with closing(query) as rows:
                for physical, key_json, display, reason, line_json, line_reason, amount in rows:
                    summary['invalid_keys'] += 1
                    row_ref = self._row_reference(source_blob, physical)
                    side_rows = {'total': [row_ref], 'parts': []} if side == 'total' else {
                        'total': [], 'parts': [row_ref]}
                    self._append_candidate(
                        candidates, candidate_counts, 'invalid_key', display,
                        **side_rows, reason=reason)
                    reasons = ['invalid_key']
                    if amount is None:
                        summary['missing_amounts'] += 1
                        reasons.append('missing_amount')
                        self._append_candidate(
                            candidates, candidate_counts, 'missing_amount', display,
                            **side_rows, reason=reason)
                    if emit is not None:
                        self._emit_row(
                            emit, summary, side, source_blob, physical, key_json,
                            line_json, amount, reasons, None, reason or line_reason)

    def _ordered_rows(self, source_blob):
        """Yield one source's valid rows in parent and child identity order."""
        query = self.db.execute(
            'SELECT identity, source, physical, key_display, amount, line_identity, '
            'line_json, line_reason, key_json FROM _tll_key_rows '
            'WHERE source=? AND identity IS NOT NULL '
            'ORDER BY identity, line_identity, physical', (source_blob,))
        try:
            yield from query
        finally:
            query.close()

    def _merged_rows(self, sources):
        """Merge indexed source scans without materializing their row sets."""
        streams = [self._ordered_rows(source) for source in sources]
        try:
            yield from merge(*streams, key=self._row_sort_key)
        finally:
            for stream in streams:
                stream.close()

    @staticmethod
    def _row_sort_key(row):
        """Match the persistent parent, child, physical-row index ordering."""
        line_identity = row[5] if row[5] is not None else b''
        return row[0], line_identity, row[1], row[2]

    def _groups(self, sources):
        """Stream bounded parent summaries, including child-key uniqueness evidence."""
        rows = self._merged_rows(sources)
        try:
            for identity, members in groupby(rows, key=lambda item: item[0]):
                count = 0
                samples = []
                missing_count = 0
                missing_sample = None
                amount_sum = Decimal(0)
                display = None
                line_invalid_count = 0
                line_invalid_sample = None
                line_missing_count = 0
                line_missing_sample = None
                duplicate_line_groups = 0
                previous_line = None
                line_count = 0
                for row in members:
                    count += 1
                    if display is None:
                        display = row[3]
                    if len(samples) < 2:
                        samples.append(row)
                    if row[4] is None:
                        missing_count += 1
                        if missing_sample is None:
                            missing_sample = row
                    else:
                        amount_sum += Decimal(row[4])
                    if row[5] is None:
                        if row[6] is None:
                            line_missing_count += 1
                            if line_missing_sample is None:
                                line_missing_sample = row
                        else:
                            line_invalid_count += 1
                            if line_invalid_sample is None:
                                line_invalid_sample = row
                        if line_count > 1:
                            duplicate_line_groups += 1
                        previous_line = None
                        line_count = 0
                    elif row[5] == previous_line:
                        line_count += 1
                    else:
                        if line_count > 1:
                            duplicate_line_groups += 1
                        previous_line = row[5]
                        line_count = 1
                if line_count > 1:
                    duplicate_line_groups += 1
                yield {
                    'identity': identity,
                    'count': count,
                    'samples': samples,
                    'missing_count': missing_count,
                    'missing_sample': missing_sample,
                    'amount_sum': amount_sum,
                    'display': display,
                    'line_invalid_count': line_invalid_count,
                    'line_invalid_sample': line_invalid_sample,
                    'line_missing_count': line_missing_count,
                    'line_missing_sample': line_missing_sample,
                    'duplicate_line_groups': duplicate_line_groups,
                }
        finally:
            rows.close()

    def _compare_groups(self, total_groups, part_groups, summary, candidates, candidate_counts,
                        cardinality, total_source, part_sources, emit):
        """Merge parent summaries and classify each key without growing Python indexes."""
        total_group = next(total_groups, None)
        part_group = next(part_groups, None)
        while total_group is not None or part_group is not None:
            if part_group is None or (total_group is not None
                                      and total_group['identity'] < part_group['identity']):
                self._record_group(
                    total_group, None, summary, candidates, candidate_counts, cardinality,
                    total_source, part_sources, emit)
                total_group = next(total_groups, None)
            elif total_group is None or part_group['identity'] < total_group['identity']:
                self._record_group(
                    None, part_group, summary, candidates, candidate_counts, cardinality,
                    total_source, part_sources, emit)
                part_group = next(part_groups, None)
            else:
                self._record_group(
                    total_group, part_group, summary, candidates, candidate_counts, cardinality,
                    total_source, part_sources, emit)
                total_group = next(total_groups, None)
                part_group = next(part_groups, None)

    def _record_group(self, total_group, part_group, summary, candidates, candidate_counts,
                      cardinality, total_source, part_sources, emit):
        """Classify one parent key and optionally rescan its original rows for emission."""
        groups = [group for group in (total_group, part_group) if group is not None]
        summary['missing_amounts'] += sum(group['missing_count'] for group in groups)
        total_rows = total_group['samples'] if total_group is not None else []
        part_rows = part_group['samples'] if part_group is not None else []
        display = (total_group or part_group)['display']
        total_refs = [self._row_reference(row[1], row[2]) for row in total_rows]
        part_refs = [self._row_reference(row[1], row[2]) for row in part_rows]
        total_many = cardinality == 'many_to_one'
        parts_many = cardinality == 'one_to_many'

        total_invalid = self._invalid_child_count(total_group, total_many)
        part_invalid = self._invalid_child_count(part_group, parts_many)
        summary['invalid_keys'] += total_invalid + part_invalid
        total_duplicate = self._has_duplicate(total_group, total_many)
        part_duplicate = self._has_duplicate(part_group, parts_many)
        duplicate = total_duplicate or part_duplicate
        if duplicate:
            summary['duplicate_keys'] += 1
            self._append_candidate(
                candidates, candidate_counts, 'duplicate_key', display,
                total=total_refs, parts=part_refs)

        invalid = total_invalid + part_invalid > 0
        if invalid:
            bad_group = total_group if total_invalid else part_group
            bad_side = 'total' if total_invalid else 'parts'
            bad_row = self._invalid_child_sample(bad_group, total_many if bad_side == 'total'
                                                 else parts_many)
            bad_ref = self._row_reference(bad_row[1], bad_row[2])
            side_rows = {'total': [bad_ref], 'parts': []} if bad_side == 'total' else {
                'total': [], 'parts': [bad_ref]}
            reason = bad_row[7] or 'missing_child_key'
            self._append_candidate(
                candidates, candidate_counts, 'invalid_key', display,
                **side_rows, reason=reason)

        missing_total = total_group is None
        missing_parts = part_group is None
        if missing_total:
            summary['missing_in_total'] += 1
            self._append_candidate(
                candidates, candidate_counts, 'missing_in_total', display,
                total=[], parts=part_refs)
        elif missing_parts:
            summary['missing_in_parts'] += 1
            self._append_candidate(
                candidates, candidate_counts, 'missing_in_parts', display,
                total=total_refs, parts=[])

        missing_amount = any(group['missing_count'] for group in groups)
        if missing_amount:
            total_missing = total_group['missing_sample'] if total_group else None
            part_missing = part_group['missing_sample'] if part_group else None
            missing_total_ref = ([self._row_reference(total_missing[1], total_missing[2])]
                                 if total_missing else total_refs[:1])
            missing_part_ref = ([self._row_reference(part_missing[1], part_missing[2])]
                                if part_missing else part_refs[:1])
            self._append_candidate(
                candidates, candidate_counts, 'missing_amount', display,
                total=missing_total_ref, parts=missing_part_ref)

        ambiguous = duplicate or invalid
        difference = None
        if not (ambiguous or missing_total or missing_parts):
            summary['paired'] += 1
            if not missing_amount:
                difference = total_group['amount_sum'] - part_group['amount_sum']
                if difference:
                    summary['amount_mismatch'] += 1
                    sample_total = total_rows[0]
                    sample_part = part_rows[0]
                    total_refs[0]['amount'] = sample_total[4]
                    part_refs[0]['amount'] = sample_part[4]
                    details = None
                    if cardinality != 'one_to_one':
                        details = {
                            'total_amount_sum': str(total_group['amount_sum']),
                            'parts_amount_sum': str(part_group['amount_sum']),
                            'total_row_count': total_group['count'],
                            'parts_row_count': part_group['count'],
                        }
                    self._append_candidate(
                        candidates, candidate_counts, 'amount_mismatch', display,
                        total=total_refs[:1], parts=part_refs[:1], difference=str(difference),
                        details=details)
                else:
                    summary['matched'] += 1

        reasons = []
        if duplicate:
            reasons.append('duplicate_key')
        if invalid:
            reasons.append('invalid_key')
        if missing_total:
            reasons.append('missing_in_total')
        elif missing_parts:
            reasons.append('missing_in_parts')
        if missing_amount:
            reasons.append('missing_amount')
        if difference:
            reasons.append('amount_mismatch')
        if emit is not None and reasons:
            if total_group is not None:
                self._emit_group_rows(
                    emit, summary, 'total', total_source, total_group['identity'],
                    reasons, difference)
            if part_group is not None:
                self._emit_group_rows(
                    emit, summary, 'parts', part_sources, part_group['identity'],
                    reasons, difference)

    @staticmethod
    def _invalid_child_count(group, is_many):
        """Count bad child keys only on a many side where they affect identity."""
        if group is None or not is_many:
            return 0
        invalid = group['line_invalid_count']
        if group['count'] > 1:
            invalid += group['line_missing_count']
        return invalid

    @staticmethod
    def _has_duplicate(group, is_many):
        """Return whether a strict parent or any child identity is duplicated."""
        if group is None:
            return False
        if is_many:
            return group['duplicate_line_groups'] > 0
        return group['count'] > 1

    @staticmethod
    def _invalid_child_sample(group, is_many):
        """Find a bounded row sample for child-key validation diagnostics."""
        if group['line_invalid_count']:
            return group['line_invalid_sample']
        if is_many and group['count'] > 1 and group['line_missing_count']:
            return group['line_missing_sample']
        return group['samples'][0]

    def _emit_group_rows(self, emit, summary, side, sources, identity, reasons, difference):
        """Rescan one ordered index group and emit each original row exactly once."""
        if isinstance(sources, bytes):
            sources = [sources]
        for source_blob in sources:
            query = self.db.execute(
                'SELECT source, physical, key_json, line_json, line_reason, amount '
                'FROM _tll_key_rows WHERE source=? AND identity=? '
                'ORDER BY line_identity, physical', (source_blob, identity))
            with closing(query) as rows:
                for source, physical, key_json, line_json, line_reason, amount in rows:
                    self._emit_row(
                        emit, summary, side, source, physical, key_json, line_json,
                        amount, reasons, difference, line_reason)

    def _emit_row(self, emit, summary, side, source_blob, physical, key_json, line_json,
                  amount, reasons, difference, reason):
        """Send one JSON-safe original-row discrepancy record to the callback."""
        record = {
            'kind': reasons[0],
            'reasons': list(reasons),
            'side': side,
            'source': self._row_reference(source_blob, physical),
            'key': json.loads(key_json),
            'line': json.loads(line_json) if line_json is not None else None,
            'amount': amount,
            'difference': str(difference) if difference is not None else None,
        }
        if reason is not None:
            record['reason'] = reason
        emit(record)
        summary['difference_rows'] += 1

    @staticmethod
    def _row_reference(source_blob, physical):
        """Return the public sheet, range, column, and physical row reference."""
        source = decode_values(source_blob)
        if len(source) == 4:
            file_name, sheet, area, column = source
        else:
            file_name = None
            sheet, area, column = source
        reference = {'sheet': sheet, 'range': area, 'column': column, 'row': physical}
        if file_name is not None:
            reference['file'] = file_name
        return reference

    @staticmethod
    def _append_candidate(candidates, counts, kind, key, *, total, parts,
                          difference=None, reason=None, details=None):
        """Keep at most three preview records per issue kind."""
        if counts.get(kind, 0) >= EXAMPLE_LIMIT:
            return
        counts[kind] = counts.get(kind, 0) + 1
        record = {
            'kind': kind,
            'key': key[:KEY_PREVIEW_LIMIT],
            'total': total[:2],
            'parts': parts[:2],
            'difference': difference,
        }
        if reason is not None:
            record['reason'] = reason
        if details is not None:
            record.update(details)
        candidates.append(record)
