# SPDX-License-Identifier: MIT
"""Exercise bounded cell previews with a deterministic stream provider."""

from contextlib import contextmanager
from decimal import Decimal
import unittest


from tabular_preview import preview


DIGEST = "a" * 64


class FakeIterator:
    """Yield configured worksheet rows and record explicit closure."""

    def __init__(self, rows, events, failure_index=None):
        self.rows = rows
        self.events = events
        self.failure_index = failure_index
        self.index = 0
        self.closed = False

    def __iter__(self):
        """Return this iterator."""
        return self

    def __next__(self):
        """Yield the next row or raise the configured stream error."""
        if self.index == self.failure_index:
            raise ValueError("stream failed")
        if self.index >= len(self.rows):
            raise StopIteration
        row = self.rows[self.index]
        self.index += 1
        return row

    def close(self):
        """Record closure by the caller's closing context manager."""
        self.closed = True
        self.events.append("iterator_closed")


class FakeProvider:
    """Capture stream bounds and enforce the provider context lifetime."""

    def __init__(self, rows=(), evidence=None, failure_index=None):
        self.rows = list(rows)
        self.evidence = {"sha256": DIGEST}
        self.evidence.update(evidence or {})
        self.failure_index = failure_index
        self.events = []
        self.iterator = None
        self.spec = None
        self.bounds = None

    def request(self):
        """Return the most recent specification and bounds."""
        return self.spec, self.bounds

    @contextmanager
    def stream(self, spec, bounds):
        """Provide one bounded stream and record context cleanup."""
        self.spec = dict(spec)
        self.bounds = bounds
        self.iterator = FakeIterator(
            self.rows, self.events, self.failure_index
        )
        try:
            yield self.iterator, dict(self.evidence)
        finally:
            self.events.append("context_closed")


class TabularPreviewTests(unittest.TestCase):
    """Check coordinate fidelity, uncertainty, caps, and resource release."""

    def test_single_cell_uses_physical_bounds_and_provider_spec(self):
        """Normalize A1 and pass integer physical bounds to the provider."""
        provider = FakeProvider([(1, {1: (Decimal("123.4500"), None, False)})])

        result = preview("book.xlsx", "Data", "a1", provider.stream)

        spec, bounds = provider.request()
        self.assertEqual(bounds, (1, 1, 1, 1))
        self.assertEqual(spec["range"], "A1")
        self.assertEqual(spec["header_rows"], 1)
        self.assertIs(spec["fill_merged"], True)
        self.assertEqual(result["cells"], [{
            "coordinate": "A1",
            "value": "123.4500",
            "formula": False,
            "reason": None,
        }])
        self.assertEqual(result["input_mode"], "ooxml_stream")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(provider.events, ["iterator_closed", "context_closed"])

    def test_range_contains_blanks_without_inheriting_merged_values(self):
        """Return physical blanks and the selected merge without filling it."""
        provider = FakeProvider(
            [(1, {1: ("anchor", None, False)})],
            {"_merges": [(1, 1, 2, 2)]},
        )

        result = preview("book.xlsx", "Data", "A1:B2", provider.stream)

        self.assertEqual(provider.request()[1], (1, 1, 2, 2))
        self.assertEqual([cell["coordinate"] for cell in result["cells"]],
                         ["A1", "B1", "A2", "B2"])
        self.assertEqual([cell["value"] for cell in result["cells"]],
                         ["anchor", None, None, None])
        self.assertEqual(result["merged_ranges"], ["A1:B2"])
        self.assertFalse(result["partial"])

    def test_cached_and_missing_formula_values_are_distinguished(self):
        """Count cached formula values and mark a missing cache as partial."""
        provider = FakeProvider(
            [(1, {
                1: (Decimal("2.00"), None, True),
                2: (None, "missing_formula_cache", True),
            })]
        )

        result = preview("book.xlsx", "Data", "A1:B1", provider.stream)

        self.assertEqual(result["formula_caches_used"], 1)
        self.assertEqual(result["cells"][0]["value"], "2.00")
        self.assertIsNone(result["cells"][0]["reason"])
        self.assertEqual(result["cells"][1]["reason"], "missing_formula_cache")
        self.assertTrue(result["partial"])
        self.assertEqual(result["status"], "partial")

    def test_source_partial_status_propagates(self):
        """Retain a provider partial status in the public result."""
        provider = FakeProvider(evidence={"source_status": "partial"})

        result = preview("book.xlsx", "Data", "A1", provider.stream)

        self.assertEqual(result["source_status"], "partial")
        self.assertTrue(result["partial"])

    def test_merge_output_is_bounded_and_marks_truncation_partial(self):
        """Limit merge metadata and disclose omitted ranges as partial."""
        merges = [(1, 1, 1, 2)] * 257
        provider = FakeProvider(evidence={"_merges": merges})

        result = preview("book.xlsx", "Data", "A1:B1", provider.stream)

        self.assertEqual(len(result["merged_ranges"]), 256)
        self.assertTrue(result["merge_ranges_truncated"])
        self.assertTrue(result["partial"])

    def test_invalid_ranges_fail_before_provider_access(self):
        """Reject reversed, oversized, or out-of-bounds selections early."""
        provider = FakeProvider()
        invalid = (
            "B2:A1",
            "A1:IV2",
            "A1:IW1",
            "XFE1",
            "A1048577",
            "A01",
            "A1:B2:C3",
        )
        for selection in invalid:
            with self.subTest(selection=selection):
                with self.assertRaises(ValueError):
                    preview("book.xlsx", "Data", selection, provider.stream)
        with self.assertRaisesRegex(ValueError, "worksheet name"):
            preview("book.xlsx", "  ", "A1", provider.stream)
        self.assertIsNone(provider.request()[0])

    def test_stream_failure_closes_iterator_and_context(self):
        """Close both provider resources when iteration raises."""
        provider = FakeProvider(
            [(1, {1: ("value", None, False)})], failure_index=0
        )

        with self.assertRaisesRegex(ValueError, "stream failed"):
            preview("book.xlsx", "Data", "A1", provider.stream)

        self.assertTrue(provider.iterator.closed)
        self.assertEqual(provider.events, ["iterator_closed", "context_closed"])


if __name__ == "__main__":
    unittest.main()
