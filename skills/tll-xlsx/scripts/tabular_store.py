# SPDX-License-Identifier: MIT
"""Private, bounded working storage for large typed aggregates and joins."""
from contextlib import closing, contextmanager
from datetime import date
from decimal import Decimal
import json
import os
from tempfile import TemporaryDirectory

from tabular_compute_query import require


def _tag(value, canonical):
    if isinstance(value, Decimal):
        text = str(value)
        if canonical:
            text = format(value, 'f') if value else '0'
            if '.' in text:
                text = text.rstrip('0').rstrip('.')
        return ['d', text]
    if type(value) is date:
        return ['t', value.isoformat()]
    require(value is None or type(value) in (str, int, bool), 'Unsupported stored field type')
    return value


def encode_values(values, *, canonical=False):
    """Preserve decimal scale for display and normalize only lookup identities."""
    return json.dumps([_tag(value, canonical) for value in values], ensure_ascii=False, separators=(',', ':')).encode()


def decode_values(raw):
    """Decode private scalar sequences without executing stored expressions."""
    return [value if not isinstance(value, list) else
            (Decimal(value[1]) if value[0] == 'd' else date.fromisoformat(value[1]))
            for value in json.loads(raw)]


@contextmanager
def workspace():
    """Constrain all SQLite files to a private task-local directory, with a 1 GiB database."""
    import sqlite3
    try:
        with TemporaryDirectory(prefix='compute_work_', dir='.') as root:
            path = os.path.join(root, 'state.db')
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            with closing(sqlite3.connect(path, cached_statements=64)) as db:
                db.execute('PRAGMA page_size=4096')
                db.execute('PRAGMA max_page_count=262144')
                db.execute('PRAGMA cache_size=-8192')
                db.execute('PRAGMA temp_store=MEMORY')
                db.execute('PRAGMA journal_mode=OFF')
                db.execute('PRAGMA trusted_schema=OFF')
                db.execute('BEGIN')
                yield db
    except sqlite3.Error as exc:
        raise ValueError('External statistics storage failed or exceeded its 1 GiB budget') from exc


class GroupStore:
    """Persist exact per-group states in first-seen order once memory fills."""

    def __init__(self, resources):
        self.resources = resources
        self.memory = {}
        self.db = None
        self.size = 0
        self.distinct = False

    def _spill(self):
        self.db = self.resources.enter_context(workspace())
        self.db.execute('CREATE TABLE aggregates (seq INTEGER PRIMARY KEY, identity BLOB UNIQUE, labels BLOB, state BLOB)')
        self.db.executemany('INSERT INTO aggregates VALUES (?,?,?,?)',
                            ((seq, self.identity(key), encode_values(v for _, v in key), self.pack(state))
                             for seq, (key, state) in enumerate(self.memory.items())))
        self.memory.clear()

    @staticmethod
    def identity(key):
        """Serialize a typed key for equality across batches."""
        return encode_values((v for _, v in key), canonical=True)

    @staticmethod
    def pack(state):
        """Encode row count and independent metric operand states."""
        return encode_values([state[0], *(v for pair in state[1].values() for v in pair)])

    @staticmethod
    def unpack(raw, metrics):
        """Restore a state in query metric order."""
        values = decode_values(raw)
        return [values[0], {name: values[1+i*2:3+i*2] for i, name in enumerate(metrics)}]

    def acquire(self, key, metrics):
        """Return one mutable state and its persistent ordinal."""
        if self.db is None and key in self.memory:
            return self.memory[key], None
        if self.db is None and (self.size >= 10000 or self.size * len(metrics) >= 100000):
            self._spill()
        if self.db is not None:
            identity = self.identity(key)
            found = self.db.execute('SELECT seq,state FROM aggregates WHERE identity=?', (identity,)).fetchone()
            if found:
                return self.unpack(found[1], metrics), found[0]
        seq = self.size
        require(seq < 1048576, 'External group count exceeds 1048576')
        self.size += 1
        state = [0, {name: [0, seq*64+i if metric[0] == 'count_distinct' else None]
                     for i, (name, metric) in enumerate(metrics.items())}]
        if self.db is None:
            self.memory[key] = state
            return state, None
        self.db.execute('INSERT INTO aggregates VALUES (?,?,?,NULL)', (seq, identity, encode_values(v for _, v in key)))
        return state, seq

    def save(self, state, seq):
        """Update exactly one aggregate after consuming its current block."""
        if seq is not None:
            self.db.execute('UPDATE aggregates SET state=? WHERE seq=?', (self.pack(state), seq))

    def items(self, metrics):
        """Replay groups without materializing a second complete result list."""
        if self.db is None:
            yield from self.memory.items()
            return
        for labels, raw in self.db.execute('SELECT labels,state FROM aggregates ORDER BY seq'):
            yield tuple((type(v), v) for v in decode_values(labels)), self.unpack(raw, metrics)
