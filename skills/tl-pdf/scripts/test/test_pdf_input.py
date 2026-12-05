"""Regression tests for bounded PDF input snapshots."""
from __future__ import annotations

import os
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pdf_input
from pdf_input import read_batch


class _ReadTracker:
    def __init__(self, source):
        self.source = source
        self.sizes = []

    def __enter__(self):
        self.source.__enter__()
        return self

    def __exit__(self, *args):
        return self.source.__exit__(*args)

    def fileno(self):
        """Return the file descriptor of the wrapped stream."""
        return self.source.fileno()

    def read(self, size=-1):
        """Record the requested read size and delegate to the wrapped stream."""
        self.sizes.append(size)
        return self.source.read(size)

    def seek(self, *args):
        """Delegate a seek request to the wrapped stream."""
        return self.source.seek(*args)


class PDFInputBatchBudgetTests(unittest.TestCase):
    """Regression tests for snapshots near and above the batch byte limit."""

    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        work_dir = resources.enter_context(tempfile.TemporaryDirectory(prefix='tl-pdf-input-'))
        original_directory = os.getcwd()
        self.addCleanup(os.chdir, original_directory)
        os.chdir(work_dir)

    def write(self, name, size):
        """Create a top-level PDF-like input with the requested byte length."""
        data = b'%PDF-' + b'x' * (size - len(b'%PDF-'))
        Path(name).write_bytes(data)
        return data

    def test_over_budget_file_is_omitted_and_later_file_fills_remaining_budget(self):
        """Verify that over budget file is omitted and later file fills remaining budget."""
        first = self.write('first.pdf', 5)
        self.write('omitted.pdf', 12)
        last = self.write('last.pdf', 5)
        trackers = []
        original_fdopen = os.fdopen

        def tracked_fdopen(fd, mode):
            tracker = _ReadTracker(original_fdopen(fd, mode))
            trackers.append(tracker)
            return tracker

        with patch.object(pdf_input, 'MAX_FILE_BYTES', 12), \
                patch.object(pdf_input, 'MAX_BATCH_BYTES', 10), \
                patch.object(pdf_input.os, 'fdopen', side_effect=tracked_fdopen):
            snapshots = read_batch(['first.pdf', 'omitted.pdf', 'last.pdf'])

        self.assertEqual([item.name for item in snapshots], ['first.pdf', 'omitted.pdf', 'last.pdf'])
        self.assertEqual([item.issue for item in snapshots], [None, 'batch_size_limit', None])
        self.assertEqual([item.data for item in snapshots], [first, None, last])
        self.assertEqual(trackers[1].sizes, [8])

    def test_omitted_file_can_be_retried_alone_at_exact_batch_cap(self):
        """Verify that omitted file can be retried alone at exact batch cap."""
        self.write('prefix.pdf', 5)
        omitted = self.write('omitted.pdf', 12)

        with patch.object(pdf_input, 'MAX_FILE_BYTES', 12), \
                patch.object(pdf_input, 'MAX_BATCH_BYTES', 10):
            first_attempt = read_batch(['prefix.pdf', 'omitted.pdf'])
            self.assertEqual(first_attempt[1].issue, 'batch_size_limit')
            self.assertIsNone(first_attempt[1].data)

        with patch.object(pdf_input, 'MAX_FILE_BYTES', 12), \
                patch.object(pdf_input, 'MAX_BATCH_BYTES', len(omitted)):
            retry = read_batch(['omitted.pdf'])

        self.assertEqual(len(omitted), 12)
        self.assertEqual(retry, [pdf_input.Snapshot('omitted.pdf', data=omitted)])


if __name__ == '__main__':
    unittest.main()
