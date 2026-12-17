# SPDX-License-Identifier: MIT
"""Disk-backed left joins for bounded fact batches and large dimensions."""
from decimal import Context, Decimal, localcontext

from tabular_compute import (LookupDiagnosticError, LookupMissingError, MAX_LOOKUP_ROWS_PER_KEY,
                             ON_MISSING_POLICIES, MAX_LOOKUP_SAMPLES, sample_key_component, typed_key)
from tabular_compute_query import blank, decimal_value, fields, labels, require
from tabular_result_input import diagnostic_name
from tabular_store import decode_values, encode_values


class DiskJoins:
    """Apply validated left joins through fixed tables in the supplied database."""

    def __init__(self, connection, specs):
        require(isinstance(specs, list) and len(specs) <= 16, 'Too many lookups')
        self.connection = connection
        self.specs = specs
        self.states = []
        self.dimension_columns = {}
        self.created_aliases = {}
        self.fact_started = False
        self.finished = False
        for index, spec in enumerate(specs):
            state = self._new_state(index, spec)
            self.states.append(state)
        self.connection.execute(
            'CREATE TABLE _tll_join_dimension ('
            'lookup_id INTEGER NOT NULL, seq INTEGER PRIMARY KEY AUTOINCREMENT, identity BLOB NOT NULL, '
            'key_values BLOB NOT NULL, payload BLOB NOT NULL, physical INTEGER NOT NULL, '
            'matched INTEGER NOT NULL DEFAULT 0, UNIQUE(lookup_id, identity))')
        self.connection.execute(
            'CREATE TABLE _tll_join_left_keys ('
            'lookup_id INTEGER NOT NULL, identity BLOB NOT NULL, key_values BLOB NOT NULL, '
            'physical INTEGER NOT NULL, PRIMARY KEY(lookup_id, identity))')
        self.connection.execute(
            'CREATE TABLE _tll_join_duplicates ('
            'lookup_id INTEGER NOT NULL, side TEXT NOT NULL, identity BLOB NOT NULL, '
            'first_physical INTEGER NOT NULL, key_values BLOB NOT NULL, '
            'PRIMARY KEY(lookup_id, side, identity))')
    @staticmethod
    def _new_state(index, spec):
        """Create bounded diagnostics and exact comparison totals for one lookup."""
        fields(spec, ('source', 'on', 'cardinality', 'select'), ('on_missing', 'compare'))
        require(isinstance(spec['source'], str) and bool(spec['source']), 'Invalid lookup source')
        require(spec['cardinality'] in ('many_to_one', 'one_to_one'), 'Invalid lookup cardinality')
        policy = spec.get('on_missing', 'reject')
        require(policy in ON_MISSING_POLICIES, 'Invalid lookup missing-key policy')
        require(isinstance(spec['on'], list) and bool(spec['on']), 'Lookup requires explicit key mappings')
        for item in spec['on']:
            fields(item, ('left', 'right'))
        require(isinstance(spec['select'], dict) and (bool(spec['select']) or isinstance(spec.get('compare'), dict)),
                'Lookup requires at least one selected dimension column')
        compare = spec.get('compare')
        if compare is not None:
            fields(compare, ('left', 'right'))
            require(spec['cardinality'] == 'one_to_one', 'compare requires one_to_one cardinality')
        context = {
            'lookup_index': index,
            'lookup_source': (spec['source'] if diagnostic_name(spec['source']) != '<redacted>'
                              else '<redacted>'),
        }
        return {
            'index': index,
            'spec': spec,
            'context': context,
            'left_keys': [item['left'] for item in spec['on']],
            'right_keys': [item['right'] for item in spec['on']],
            'select_aliases': list(spec['select']),
            'select_columns': list(spec['select'].values()),
            'fact_rows': 0,
            'matched_rows': 0,
            'unmatched_rows': 0,
            'dimension_rows': 0,
            'matched_dimension_rows': 0,
            'blank_right_rows': 0,
            'blank_right_samples': [],
            'blank_left_rows': 0,
            'blank_left_samples': [],
            'duplicate_right_keys': 0,
            'duplicate_right_rows': 0,
            'duplicate_right_samples': [],
            'duplicate_right_truncated': False,
            'duplicate_left_keys': 0,
            'duplicate_left_rows': 0,
            'duplicate_left_samples': [],
            'duplicate_left_truncated': False,
            'unmatched_samples': [],
            'unmatched_truncated': False,
            'different_amount_rows': 0,
            'matched_left_total': Decimal(0),
            'matched_right_total': Decimal(0),
            'sample_difference_rows': [],
            'sample_differences': [],
            'comparison_error': None,
            'dimension_key_count': 0,
            'fact_key_count': 0,
        }

    @staticmethod
    def _context(state):
        """Return a copy of the safe lookup diagnostic context."""
        return dict(state['context'])

    def _right_payload_columns(self, state):
        """Return required dimension values once each, including comparison input."""
        columns = list(state['select_columns'])
        compare = state['spec'].get('compare')
        if compare and compare['right'] not in columns:
            columns.append(compare['right'])
        return columns

    def _validate_dimension_spec(self, state, columns):
        """Validate every dimension-side field against its declared columns."""
        labels(state['right_keys'], columns)
        labels(state['select_columns'], columns)
        compare = state['spec'].get('compare')
        if compare:
            labels([compare['right']], columns)

    def add(self, alias, rows, physical, columns):
        """Load one dimension batch, preserving key types in its SQLite identity."""
        require(not self.fact_started and not self.finished, 'Dimensions must be loaded before fact rows')
        require(isinstance(alias, str) and isinstance(rows, list) and isinstance(physical, list),
                'Invalid dimension batch')
        require(len(rows) == len(physical), 'Dimension rows and physical row numbers differ')
        require(isinstance(columns, set), 'Dimension columns must be a set')
        indexes = [state['index'] for state in self.states if state['spec']['source'] == alias]
        require(bool(indexes), 'Dimension alias is not used by a lookup')
        previous = self.dimension_columns.get(alias)
        require(previous is None or previous == columns, 'Dimension columns changed between batches')
        self.dimension_columns[alias] = set(columns)
        for index in indexes:
            state = self.states[index]
            self._validate_dimension_spec(state, columns)
        for row, row_number in zip(rows, physical):
            require(isinstance(row, dict), 'Dimension rows must be objects')
            for index in indexes:
                self._add_dimension_row(self.states[index], row, int(row_number))

    def _add_dimension_row(self, state, row, physical):
        """Validate and insert one right-side record for a single lookup."""
        index = state['index']
        state['dimension_rows'] += 1
        key_values = [value for _, value in typed_key(row, state['right_keys'])]
        identity = encode_values(key_values, canonical=True)
        if any(blank(value) for value in key_values):
            state['blank_right_rows'] += 1
            if len(state['blank_right_samples']) < MAX_LOOKUP_SAMPLES:
                state['blank_right_samples'].append(physical)
            return
        existing = self.connection.execute(
            'SELECT physical, key_values FROM _tll_join_dimension '
            'WHERE lookup_id=? AND identity=?', (index, identity)).fetchone()
        if existing is not None:
            self._record_duplicate(state, 'right',
                                   (identity, existing[0], existing[1], physical))
            return
        state['dimension_key_count'] += 1
        values = [row[name] for name in self._right_payload_columns(state)]
        payload = encode_values(values)
        self.connection.execute(
            'INSERT INTO _tll_join_dimension '
            '(lookup_id, identity, key_values, payload, physical) VALUES (?,?,?,?,?)',
            (index, identity, encode_values(key_values), payload, physical))

    def _record_duplicate(self, state, side, duplicate):
        """Track duplicate rows while retaining only bounded in-memory samples."""
        identity, first_physical, key_values, physical = duplicate
        index = state['index']
        inserted = self.connection.execute(
            'INSERT OR IGNORE INTO _tll_join_duplicates '
            '(lookup_id, side, identity, first_physical, key_values) VALUES (?,?,?,?,?)',
            (index, side, identity, first_physical, key_values)).rowcount == 1
        keys_field = f'duplicate_{side}_keys'
        rows_field = f'duplicate_{side}_rows'
        samples_field = f'duplicate_{side}_samples'
        truncated_field = f'duplicate_{side}_truncated'
        samples = state[samples_field]
        sample = next((item for item in samples if item['identity'] == identity), None)
        if inserted:
            state[keys_field] += 1
            state[rows_field] += 2
            if len(samples) < MAX_LOOKUP_SAMPLES:
                samples.append({'identity': identity, 'key_values': key_values,
                                'rows': [int(first_physical), int(physical)]})
            else:
                state[truncated_field] = True
        else:
            state[rows_field] += 1
            if sample is None:
                state[truncated_field] = True
            elif len(sample['rows']) < MAX_LOOKUP_ROWS_PER_KEY:
                sample['rows'].append(int(physical))
            else:
                state[truncated_field] = True

    def _left_identity(self, state, row, physical):
        """Validate and remember a one-to-one fact key across every batch."""
        values = [value for _, value in typed_key(row, state['left_keys'])]
        if any(blank(value) for value in values):
            state['blank_left_rows'] += 1
            if len(state['blank_left_samples']) < MAX_LOOKUP_SAMPLES:
                state['blank_left_samples'].append(int(physical))
            return None
        identity = encode_values(values, canonical=True)
        if state['spec']['cardinality'] == 'one_to_one':
            found = self.connection.execute(
                'SELECT physical, key_values FROM _tll_join_left_keys '
                'WHERE lookup_id=? AND identity=?', (state['index'], identity)).fetchone()
            if found is None:
                self.connection.execute(
                    'INSERT INTO _tll_join_left_keys (lookup_id, identity, key_values, physical) '
                    'VALUES (?,?,?,?)',
                    (state['index'], identity, encode_values(values), int(physical)))
                state['fact_key_count'] += 1
            else:
                self._record_duplicate(state, 'left',
                                       (identity, found[0], found[1], int(physical)))
        return identity

    def _comparison_amount(self, state, side, value, physical):
        """Return an exact decimal or retain a safe bounded comparison diagnostic."""
        if state['comparison_error'] is not None:
            return None
        try:
            require(not blank(value), 'Comparison value is blank')
            return decimal_value(value)
        except ValueError:
            state['comparison_error'] = {
                **self._context(state),
                'side': side,
                'row_number': int(physical),
            }
            return None

    def apply(self, rows, physical, columns):
        """Apply each left join in order and mutate only the supplied batch."""
        require(not self.finished and isinstance(rows, list) and isinstance(physical, list),
                'Invalid fact batch')
        require(len(rows) == len(physical), 'Fact rows and physical row numbers differ')
        require(isinstance(columns, set), 'Fact columns must be a set')
        self.fact_started = True
        initial_count = len(rows)
        for state in self.states:
            self._apply_spec(state, rows, physical, columns, initial_count)
        require(len(rows) == initial_count, 'Lookup changed fact row count')

    def _apply_spec(self, state, rows, physical, columns, row_count):
        """Validate one lookup against current columns and apply its fact batch."""
        spec = state['spec']
        require(spec['source'] in self.dimension_columns, 'Lookup dimension has not been loaded')
        labels(state['left_keys'], columns)
        for alias in state['select_aliases']:
            require(isinstance(alias, str) and alias and
                    (alias not in columns or self.created_aliases.get(alias) == state['index']),
                    'Lookup column collides with an existing column')
        compare = spec.get('compare')
        if compare:
            labels([compare['left']], columns)
        payload_columns = self._right_payload_columns(state)
        positions = {name: position for position, name in enumerate(payload_columns)}
        state['fact_rows'] += row_count
        with localcontext(Context(prec=4096)):
            for row, row_number in zip(rows, physical):
                require(isinstance(row, dict), 'Fact rows must be objects')
                self._apply_row(state, row, int(row_number), positions)
        columns.update(state['select_aliases'])
        self.created_aliases.update({alias: state['index'] for alias in state['select_aliases']})

    def _apply_row(self, state, row, physical, positions):
        """Apply one matched or unmatched fact record and its comparison."""
        index = state['index']
        identity = self._left_identity(state, row, physical)
        match = None if identity is None else self.connection.execute(
            'SELECT payload, physical FROM _tll_join_dimension '
            'WHERE lookup_id=? AND identity=?', (index, identity)).fetchone()
        if match is None:
            state['unmatched_rows'] += 1
            self._record_unmatched(state, row, physical, state['left_keys'])
            row.update({alias: None for alias in state['select_aliases']})
            return
        state['matched_rows'] += 1
        payload = decode_values(match[0])
        row.update({alias: payload[position] for alias, position in
                    zip(state['select_aliases'],
                        [positions[name] for name in state['select_columns']])})
        changed = self.connection.execute(
            'UPDATE _tll_join_dimension SET matched=1 '
            'WHERE lookup_id=? AND identity=? AND matched=0', (index, identity)).rowcount
        state['matched_dimension_rows'] += int(changed == 1)
        compare = state['spec'].get('compare')
        if compare:
            left_value = self._comparison_amount(state, 'left', row[compare['left']], physical)
            right_value = self._comparison_amount(
                state, 'right', payload[positions[compare['right']]], match[1])
            if left_value is not None and right_value is not None:
                state['matched_left_total'] += left_value
                state['matched_right_total'] += right_value
                if left_value != right_value:
                    state['different_amount_rows'] += 1
                    if len(state['sample_difference_rows']) < MAX_LOOKUP_SAMPLES:
                        if len(state['sample_differences']) < 3:
                            keys = [sample_key_component(row[key]) for key in state['left_keys']]
                            amounts = [format(v, 'f') for v in (left_value, right_value, left_value-right_value)]
                            if sum(len(str(v).encode()) for v in keys + amounts) <= 256:
                                state['sample_differences'].append(dict(keys=keys, left_row=physical, right_row=int(match[1]),
                                                                        left_amount=amounts[0], right_amount=amounts[1], difference=amounts[2]))
                        state['sample_difference_rows'].append({
                            'left_row_number': physical,
                            'right_row_number': int(match[1]),
                        })

    def _record_unmatched(self, state, row, physical, names):
        """Capture first physical rows for distinct missing keys with a fixed cap."""
        values = [value for _, value in typed_key(row, names)]
        if any(blank(value) for value in values):
            return
        identity = encode_values(values, canonical=True)
        samples = state['unmatched_samples']
        if any(item['identity'] == identity for item in samples):
            return
        if len(samples) < MAX_LOOKUP_SAMPLES:
            values = [row[name] for name in names]
            samples.append({'identity': identity, 'key_values': encode_values(values),
                            'physical': int(physical)})
        else:
            state['unmatched_truncated'] = True

    def _raise_side_error(self, state, side):
        """Raise the same bounded blank-key or duplicate-key diagnostics as lookup."""
        count = state[f'blank_{side}_rows']
        samples = state[f'blank_{side}_samples']
        if count:
            instruction = ('Fill or exclude the reported dimension rows before looking up'
                           if side == 'right' else
                           'Fill or exclude the reported fact rows in the source before computing; where runs after lookups')
            raise LookupDiagnosticError(
                f'Lookup keys may not be blank on the {side} side. {instruction}', {
                    **self._context(state), 'side': side, 'blank_row_count': count,
                    'sample_blank_row_numbers': list(samples),
                    'sample_truncated': count > len(samples),
                })
        duplicate_keys = state[f'duplicate_{side}_keys']
        if duplicate_keys:
            instruction = ('Deduplicate the dimension or correct its key conflicts before looking up'
                           if side == 'right' else
                           'Check fact key uniqueness or use cardinality="many_to_one" if repeats are valid')
            duplicate_samples = state[f'duplicate_{side}_samples']
            raise LookupDiagnosticError(
                f'Duplicate {side}-side lookup key. {instruction}', {
                    **self._context(state),
                    'side': side,
                    'duplicate_key_count': duplicate_keys,
                    'duplicate_row_count': state[f'duplicate_{side}_rows'],
                    'sample_duplicate_keys': [
                        [sample_key_component(value) for value in decode_values(item['key_values'])]
                        for item in duplicate_samples
                    ],
                    'sample_duplicate_row_numbers': [list(item['rows']) for item in duplicate_samples],
                    'sample_truncated': state[f'duplicate_{side}_truncated'],
                })

    def _raise_comparison_error(self, state):
        """Refuse blank, nonnumeric, or unsupported comparison values."""
        if state['comparison_error'] is not None:
            raise LookupDiagnosticError(
                'Lookup comparison values must be nonblank exact decimals',
                state['comparison_error'])

    def _raise_missing_error(self, state):
        """Apply reject policy after all fact batches have been accounted for."""
        if state['unmatched_rows'] and state['spec'].get('on_missing', 'reject') == 'reject':
            samples = state['unmatched_samples']
            raise LookupMissingError({
                **self._context(state),
                'unmatched_row_count': state['unmatched_rows'],
                'sample_unmatched_keys': [
                    [sample_key_component(value) for value in decode_values(item['key_values'])]
                    for item in samples
                ],
                'sample_unmatched_row_numbers': [item['physical'] for item in samples],
                'sample_truncated': state['unmatched_truncated'],
            })

    def _report(self, state):
        """Build the compatible apply_lookup item with bounded conservation evidence."""
        index = state['index']
        unmatched_dimensions = state['dimension_rows'] - state['matched_dimension_rows']
        require(state['matched_rows'] + state['unmatched_rows'] == state['fact_rows'],
                'Lookup fact row conservation failed')
        require(state['matched_dimension_rows'] + unmatched_dimensions == state['dimension_rows'],
                'Lookup dimension row conservation failed')
        dimension_samples = [row[0] for row in self.connection.execute(
            'SELECT physical FROM _tll_join_dimension '
            'WHERE lookup_id=? AND matched=0 ORDER BY seq LIMIT ?',
            (index, MAX_LOOKUP_SAMPLES)).fetchall()]
        result = {
            'source': state['spec']['source'],
            'unmatched_rows': state['unmatched_rows'],
            'on_missing': state['spec'].get('on_missing', 'reject'),
            'fact_rows': state['fact_rows'],
            'matched_rows': state['matched_rows'],
            'dimension_rows': state['dimension_rows'],
            'matched_dimension_rows': state['matched_dimension_rows'],
            'unmatched_dimension_rows': unmatched_dimensions,
            'sample_unmatched_row_numbers': [item['physical'] for item in state['unmatched_samples']],
            'sample_unmatched_dimension_row_numbers': dimension_samples,
            'sample_truncated': state['unmatched_truncated'],
        }
        if state['spec'].get('compare'):
            with localcontext(Context(prec=4096)):
                amount_difference = state['matched_left_total'] - state['matched_right_total']
            result.update({
                'different_amount_rows': state['different_amount_rows'],
                'matched_left_total': state['matched_left_total'],
                'matched_right_total': state['matched_right_total'],
                'amount_difference': amount_difference,
                'sample_difference_rows': list(state['sample_difference_rows']),
                'sample_differences': state['sample_differences'],
            })
        return result

    def finish(self):
        """Validate both join sides and return ordered diagnostics for each lookup."""
        require(not self.finished, 'Join diagnostics already finalized')
        self.finished = True
        results = []
        for state in self.states:
            self._raise_side_error(state, 'right')
            self._raise_side_error(state, 'left')
            self._raise_comparison_error(state)
            self._raise_missing_error(state)
            results.append(self._report(state))
        return results
