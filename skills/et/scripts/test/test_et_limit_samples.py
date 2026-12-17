"""Bounded head and tail sample tests for limited BIFF8 reads."""

from contextlib import contextmanager
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from et_limit_samples import sample_pages

SHA256 = "a" * 64


class LimitSampleTests(unittest.TestCase):
    """Exercise report-bound selection and safe handling of absent pages."""

    def setUp(self):
        self.calls = []

    def provider(self, spec, bounds):
        """Return sparse physical rows and valid preview evidence."""
        self.calls.append((dict(spec), bounds))

        @contextmanager
        def selected_rows():
            top, left, bottom, right = bounds
            rows = []
            for row_number in range(top, bottom + 1):
                cells = {}
                if row_number == top:
                    cells[left] = ("字段", None, False)
                if row_number == bottom:
                    cells[right] = ("末尾值", None, False)
                rows.append((row_number, cells))

            def row_iterator():
                yield from rows

            yield row_iterator(), {
                "sha256": SHA256,
                "sheet": spec["sheet"],
                "source_status": "ok",
                "input_mode": "bounded_biff_index",
                "_merges": [],
            }

        return selected_rows()

    def report(self):
        return {
            "sheet": "明细",
            "observed_last_row": 52003,
            "candidates": [{
                "range": "A1:B52001",
                "header_rows": 1,
            }],
        }

    def test_head_and_tail_use_first_candidate_columns_and_physical_rows(self):
        pages = sample_pages("业务.et", self.report(), self.provider)

        self.assertEqual(set(pages), {"head", "tail"})
        self.assertEqual([call[1] for call in self.calls], [
            (1, 1, 3, 2),
            (52001, 1, 52003, 2),
        ])
        self.assertEqual(pages["head"]["range"], "A1:B3")
        self.assertEqual(pages["tail"]["range"], "A52001:B52003")
        self.assertEqual(len(pages["head"]["cells"]), 6)
        self.assertEqual(len(pages["tail"]["cells"]), 6)
        self.assertIsNone(pages["head"]["cells"][1]["value"])
        self.assertEqual(pages["head"]["cells"][0]["coordinate"], "A1")

    def test_large_sparse_values_remain_bounded_to_selected_rectangle(self):
        large_value = "x" * 32000

        @contextmanager
        def large_provider(spec, bounds):
            self.calls.append((dict(spec), bounds))
            top, left, bottom, right = bounds
            rows = [
                (top, {left: (large_value, None, False)}),
                (bottom, {right: ("last", None, False)}),
            ]

            def row_iterator():
                yield from rows

            yield row_iterator(), {
                "sha256": SHA256,
                "sheet": spec["sheet"],
                "source_status": "ok",
                "_merges": [],
            }

        pages = sample_pages("业务.et", self.report(), large_provider)

        self.assertEqual(pages["head"]["cells"][0]["value"], large_value)
        self.assertEqual(len(pages["head"]["cells"]), 6)
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(all(
            (bounds[2] - bounds[0] + 1) * (bounds[3] - bounds[1] + 1) <= 12
            for _, bounds in self.calls
        ))

    def test_missing_candidates_skips_unavailable_pages(self):
        pages = sample_pages(
            "业务.et", {"sheet": "明细", "observed_last_row": 20, "candidates": []}, self.provider
        )

        self.assertEqual(pages, {})
        self.assertEqual(self.calls, [])

    def test_out_of_grid_tail_is_skipped_without_changing_head(self):
        report = self.report()
        report["observed_last_row"] = 65537

        pages = sample_pages("业务.et", report, self.provider)

        self.assertIsNotNone(pages["head"])
        self.assertNotIn("tail", pages)
        self.assertEqual([call[1] for call in self.calls], [(1, 1, 3, 2)])

    def test_unavailable_provider_page_does_not_hide_other_page(self):
        def failing_provider(spec, bounds):
            if bounds[0] == 52001:
                raise ValueError("tail unavailable")
            return self.provider(spec, bounds)

        pages = sample_pages("业务.et", self.report(), failing_provider)

        self.assertIsNotNone(pages["head"])
        self.assertNotIn("tail", pages)
        self.assertEqual(len(self.calls), 1)

    def test_short_candidate_skips_pages_with_fewer_than_two_rows(self):
        report = self.report()
        report["observed_last_row"] = 7
        report["candidates"] = [{"range": "C7:G7", "header_rows": "7"}]

        pages = sample_pages("业务.et", report, self.provider)

        self.assertEqual(pages, {})
        self.assertEqual(self.calls, [])

    def test_no_candidate_uses_only_reported_sheet_extent(self):
        report = {
            "sheet": "明细",
            "sample_range": "A1:IV64",
            "observed_last_row": 101,
            "observed_last_column": 3,
            "candidates": [],
        }

        pages = sample_pages("业务.et", report, self.provider)

        self.assertEqual([call[1] for call in self.calls], [
            (1, 1, 3, 3),
            (99, 1, 101, 3),
        ])
        self.assertEqual(pages["head"]["range"], "A1:C3")
        self.assertEqual(pages["tail"]["range"], "A99:C101")


if __name__ == "__main__":
    unittest.main()
