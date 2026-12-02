"""Bounded receipts for safely completed partial formula edits."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import run_xlsx_task
from xlsx_delivery import compact_write_receipt


class PartialReceiptTests(unittest.TestCase):
    def make_result(self, *, task_status='completed', cleanup_complete=True, residuals=None):
        output = 'report.xlsx'
        Path(output).write_bytes(b'published workbook')
        return {
            'status': 'partial',
            'output': output,
            'output_written': True,
            'sha256': hashlib.sha256(Path(output).read_bytes()).hexdigest(),
            'retained_special_formulas_unverified': True,
            'retained_unverified_formula_cache_count': 240,
            'issues': [
                {'code': 'unsupported', 'sheet': f'Sheet{index}', 'cell': 'A1'}
                for index in range(120)
            ],
            'delivery': {
                'archive_contract': 'archive-delivery-v2',
                'archive_status': 'success',
                'archive_user_notice': 'Archived',
                'archive_message': 'Archive verified',
                'archive_attempted': True,
                'archive_verified': True,
                'requested_count': 1,
                'completed_count': 1,
                'failed_count': 0,
                'final_deliverables': [output],
                'files': [{
                    'output': output,
                    'archive_status': 'copied',
                    'archive_verified': True,
                    'sha256': hashlib.sha256(Path(output).read_bytes()).hexdigest(),
                    'published_sha256': hashlib.sha256(Path(output).read_bytes()).hexdigest(),
                }],
                'temporary_residuals': list(residuals or []),
            },
            'task_status': task_status,
            'cleanup_complete': cleanup_complete and not bool(residuals),
            'cleanup': {
                'cleanup_complete': cleanup_complete,
                'status': 'success' if cleanup_complete else 'failed',
                'manifest_removed': cleanup_complete,
            },
        }

    def invoke_main(self, result, code=3, *, verbose=False):
        stdin = io.TextIOWrapper(io.BytesIO(b'{}'), encoding='utf-8')
        stdout = io.StringIO()
        argv = ['run_xlsx_task.py'] + (['--verbose'] if verbose else [])
        try:
            with patch.object(sys, 'argv', argv), patch.object(sys, 'stdin', stdin), \
                    patch.object(sys, 'stdout', stdout), \
                    patch.object(run_xlsx_task, 'run_task', return_value=(code, result)):
                exit_code = run_xlsx_task.main()
        finally:
            stdin.close()
        return exit_code, stdout.getvalue()

    def test_partial_default_receipt_is_bounded_and_preserves_proof(self):
        with tempfile.TemporaryDirectory(prefix='xlsx-partial-receipt-') as directory:
            previous = Path.cwd()
            os.chdir(directory)
            try:
                result = self.make_result()
                published_sha = result['sha256']
                code, stdout = self.invoke_main(result)
                receipt = json.loads(stdout)
                self.assertEqual(code, 3)
                self.assertLessEqual(len(stdout.strip()), 1500)
                self.assertEqual(receipt['status'], 'partial')
                self.assertEqual(receipt['sha256'], published_sha)
                self.assertEqual(receipt['output'], 'report.xlsx')
                self.assertTrue(receipt['output_written'])
                self.assertTrue(receipt['archive_verified'])
                self.assertEqual(receipt['archive_status'], 'success')
                self.assertTrue(receipt['cleanup_complete'])
                self.assertEqual(receipt['task_status'], 'completed')
                self.assertEqual(receipt['issues_summary'], [{'code': 'unsupported', 'count': 120}])
                self.assertEqual(receipt['omitted_count'], 120)
                self.assertTrue(receipt['retained_special_formulas_unverified'])
                self.assertEqual(receipt['retained_unverified_formula_cache_count'], 240)
                self.assertNotIn('issues', receipt)
            finally:
                os.chdir(previous)

    def test_no_intermediates_partial_requires_published_sha_match(self):
        with tempfile.TemporaryDirectory(prefix='xlsx-partial-sha-') as directory:
            previous = Path.cwd()
            os.chdir(directory)
            try:
                result = self.make_result(task_status='no_intermediates')
                published_sha = result['sha256']
                code, stdout = self.invoke_main(result)
                receipt = json.loads(stdout)
                self.assertEqual(code, 3)
                self.assertEqual(receipt['sha256'], published_sha)
                self.assertTrue(receipt['cleanup_complete'])

                mismatch = self.make_result(task_status='no_intermediates')
                mismatch['sha256'] = '0' * 64
                code, stdout = self.invoke_main(mismatch)
                report = json.loads(stdout)
                self.assertEqual(code, 3)
                self.assertEqual(report['status'], 'partial')
                self.assertEqual(report['sha256'], '0' * 64)
                self.assertTrue(report['cleanup_complete'])
                self.assertIn('issues', report)
            finally:
                os.chdir(previous)

    def test_residual_or_failed_cleanup_keeps_detailed_failure_receipt(self):
        with tempfile.TemporaryDirectory(prefix='xlsx-partial-cleanup-') as directory:
            previous = Path.cwd()
            os.chdir(directory)
            try:
                cases = (
                    self.make_result(task_status='cleanup_incomplete', cleanup_complete=False,
                                     residuals=['archive-owned.tmp']),
                    self.make_result(task_status='cleanup_incomplete', cleanup_complete=False),
                )
                for result in cases:
                    with self.subTest(residuals=result['delivery']['temporary_residuals']):
                        code, stdout = self.invoke_main(result)
                        report = json.loads(stdout)
                        self.assertEqual(code, 3)
                        self.assertEqual(report['task_status'], 'cleanup_incomplete')
                        self.assertFalse(report['cleanup']['cleanup_complete'])
                        self.assertFalse(report['cleanup_complete'])
                        self.assertIn('issues', report)
            finally:
                os.chdir(previous)

    def test_verbose_keeps_full_partial_diagnostics_and_failed_exit_is_not_compacted(self):
        with tempfile.TemporaryDirectory(prefix='xlsx-partial-verbose-') as directory:
            previous = Path.cwd()
            os.chdir(directory)
            try:
                result = self.make_result()
                code, stdout = self.invoke_main(result, verbose=True)
                report = json.loads(stdout)
                self.assertEqual(code, 3)
                self.assertEqual(len(report['issues']), 120)
                self.assertNotIn('issues_summary', report)

                result = self.make_result()
                code, stdout = self.invoke_main(result, code=2)
                report = json.loads(stdout)
                self.assertEqual(code, 2)
                self.assertEqual(report['status'], 'partial')
                self.assertIn('issues', report)
                self.assertTrue(report['cleanup_complete'])
            finally:
                os.chdir(previous)

    def test_not_run_edit_receipt_keeps_calculation_and_cache_fields(self):
        receipt = compact_write_receipt({
            'status': 'edited',
            'calculation_status': 'not_run',
            'output': 'edited.xlsx',
            'output_written': True,
            'retained_unverified_formula_cache_count': 7,
        })
        self.assertEqual(receipt['status'], 'edited')
        self.assertEqual(receipt['calculation_status'], 'not_run')
        self.assertTrue(receipt['output_written'])
        self.assertEqual(receipt['retained_unverified_formula_cache_count'], 7)


if __name__ == '__main__':
    unittest.main()
