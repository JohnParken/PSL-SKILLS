"""Exercise the public batch core with a single-use worksheet provider."""
from contextlib import contextmanager
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tabular_batch import batch


class DispatchTests(unittest.TestCase):
    """Keep input consumption independent of the number of regions or metrics."""

    def test_one_provider_call_across_blocks(self):
        """Forbid both probe reopens and per-metric rescans, including at a block boundary."""
        calls = []
        visited = []
        digest = 'a'*64

        def rows():
            for row in range(1, 5003):
                visited.append(row)
                if row == 1:
                    values = ['机构', '金额', '余额', None, '项目', '数量']
                elif row == 5002:
                    values = ['合计', 5000, 10000, None, '合计', 15000]
                else:
                    values = ['甲', 1, 2, None, '乙', 3]
                yield row, {col: (value, None, False) for col, value in enumerate(values, 1) if value is not None}

        @contextmanager
        def source(spec, bounds):
            self.assertFalse(calls)
            calls.append(bounds)
            self.assertEqual(spec['sha256'], digest)
            yield rows(), {'sha256': digest, 'date_system': '1900'}

        plan = {'file': '明细.xlsx', 'sheet': '台账', 'sha256': digest,
                'regions': [{'range': 'A1:C5002', 'marker': '机构', 'columns': ['金额', '余额']},
                            {'range': 'E1:F5002', 'marker': '项目', 'column': '数量'}]}
        result = batch(plan, source, lambda *_: self.fail('Unexpected extra probe'))
        self.assertEqual(len(calls), 1)
        self.assertEqual(visited, list(range(1, 5003)))
        self.assertEqual(result['status'], 'ok')
        left, right = result['regions']
        self.assertEqual([metric['sum'] for metric in left['metrics']], ['5000', '10000'])
        self.assertEqual(right['sum'], '15000')
