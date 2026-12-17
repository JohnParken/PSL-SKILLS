# SPDX-License-Identifier: MIT
"""Budget, cleanup and typed equality for exact streaming distinct keys."""
from contextlib import closing
from datetime import date
from decimal import Decimal
from errno import EROFS
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tabular_stream import ExactKeys


class ExternalKeysTests(unittest.TestCase):
    """Force small runs independently of process memory availability."""

    def test_cross_run_typed_equality(self):
        """Distinct namespaces and canonical decimals survive multiple private runs."""
        with closing(ExactKeys()) as keys:
            keys.memory_limit = 1
            for value in [Decimal('1'), Decimal('1.000'), Decimal('-0'), Decimal('0E20'),
                          True, '1', '001', 1, date(2025, 1, 1), '2025-01-01', '编号\n甲']:
                keys.add(1, value)
            keys.add(2, '1')
            keys.add(2, '1')
            evidence = {}
            self.assertEqual(keys.counts(evidence), {1: 9, 2: 1})
            self.assertGreater(evidence['distinct_storage']['runs'], 1)
        self.assertTrue(all(stream.closed for stream, _ in keys.runs))

    def test_disk_limit_cleanup(self):
        """Abort before delivering partial counts and close already-open files."""
        with self.assertRaisesRegex(ValueError, 'disk budget'), closing(ExactKeys()) as keys:
            keys.memory_limit = 1
            keys.disk_limit = 12
            keys.add(1, 'a')
            keys.add(2, 'a')
        self.assertTrue(keys.runs[0][0].closed)

    def test_read_only_task_keeps_small_exact_sets(self):
        """Existing read-only use remains possible without a writable task directory."""
        with patch('tabular_stream.TemporaryFile', side_effect=OSError(EROFS, 'readonly')), closing(ExactKeys()) as keys:
            keys.memory_limit = 1
            keys.add(0, '甲')
            keys.add(0, '甲')
            self.assertEqual(keys.counts({}), {0: 1})
            self.assertFalse(keys.runs)
