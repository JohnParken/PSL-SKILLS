#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Regression tests for visible metadata, formatted times, and CSV page cursors."""
import argparse
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import stdlib_xlsx
import tl_cli_runner
from tl_content import _interpret_number, extract_workbook_content


def _run_cli(cwd, *args):
    return subprocess.run(
        [sys.executable, '-I', '-B', str(SCRIPTS / 'stdlib_xlsx.py'), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


class ProjectionRegressionTests(unittest.TestCase):
    def test_visible_only_filters_hidden_cell_comments_and_hyperlinks(self):
        import openpyxl
        from openpyxl.comments import Comment

        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet['A1'] = 'visible'
        sheet['A1'].comment = Comment('visible comment', 'Reviewer')
        sheet['A1'].hyperlink = 'https://example.invalid/visible'
        sheet['A2'] = 'hidden row'
        sheet['A2'].comment = Comment('hidden row comment', 'Reviewer')
        sheet['A2'].hyperlink = 'https://example.invalid/hidden-row'
        sheet['B1'] = 'hidden column'
        sheet['B1'].comment = Comment('hidden column comment', 'Reviewer')
        sheet['B1'].hyperlink = 'https://example.invalid/hidden-column'
        sheet['C1'] = 'visible column'
        sheet['C1'].comment = Comment('visible column comment', 'Reviewer')
        sheet['C1'].hyperlink = 'https://example.invalid/visible-column'
        sheet.row_dimensions[2].hidden = True
        sheet.column_dimensions['B'].hidden = True
        buffer = io.BytesIO()
        workbook.save(buffer)
        workbook.close()
        data = buffer.getvalue()

        complete = extract_workbook_content(data, 'visibility.xlsx')
        visible = extract_workbook_content(data, 'visibility.xlsx', visible_only=True)
        full_sheet = complete['sheets'][0]
        visible_sheet = visible['sheets'][0]
        self.assertEqual({item['cell'] for item in full_sheet['comments']}, {'A1', 'A2', 'B1', 'C1'})
        self.assertEqual({item['cell'] for item in full_sheet['hyperlinks']}, {'A1', 'A2', 'B1', 'C1'})
        self.assertEqual({item['cell'] for item in visible_sheet['comments']}, {'A1', 'C1'})
        self.assertEqual({item['cell'] for item in visible_sheet['hyperlinks']}, {'A1', 'C1'})
        self.assertIn('A1', visible_sheet['cells'])
        self.assertIn('C1', visible_sheet['cells'])
        self.assertNotIn('A2', visible_sheet['cells'])
        self.assertNotIn('B1', visible_sheet['cells'])

    def test_clock_and_elapsed_time_formats_do_not_emit_epoch_dates(self):
        from openpyxl.utils.datetime import CALENDAR_MAC_1904
        import openpyxl

        for date1904 in (False, True):
            with self.subTest(date1904=date1904):
                clock = _interpret_number(Decimal('1.5'), 'hh:mm:ss', date1904)
                self.assertEqual(clock['kind'], 'time')
                self.assertEqual(clock['time_seconds'], 12 * 3600)
                self.assertEqual(clock['display_text'], '12:00:00')
                self.assertNotIn('date_system', clock)

                rollover = _interpret_number(Decimal('0.9999999998'), 'hh:mm:ss', date1904)
                self.assertEqual(rollover['time_seconds'], 0)
                self.assertEqual(rollover['display_text'], '00:00:00')

                duration = _interpret_number(Decimal('1.5'), '[h]:mm:ss', date1904)
                self.assertEqual(duration['kind'], 'duration')
                self.assertEqual(duration['duration_seconds'], 129600)
                self.assertEqual(duration['display_text'], '36:00:00')

                carried_duration = _interpret_number(Decimal('1.9999999998'), '[h]:mm:ss', date1904)
                self.assertEqual(carried_duration['duration_seconds'], 172800)
                self.assertEqual(carried_duration['display_text'], '48:00:00')

        self.assertIsNone(_interpret_number(Decimal('1'), 'mm', False))
        self.assertIsNone(_interpret_number(Decimal('1.5'), '"[h]" mm', False))
        self.assertIsNone(_interpret_number(Decimal('1.5'), '[h]:mm:ss yyyy', False))
        self.assertIsNone(_interpret_number(Decimal('1e100'), '[h]:mm:ss', False))
        self.assertIsNone(_interpret_number(Decimal('-1.5'), '[h]:mm:ss;0', False))
        self.assertEqual(
            _interpret_number(Decimal('-1.5'), '[h]:mm:ss;-[h]:mm:ss', False)['duration_seconds'],
            -129600,
        )
        self.assertEqual(
            _interpret_number(Decimal('61.5'), 'd h:mm', False)['iso_datetime'],
            '1900-03-01T12:00:00',
        )

        for date1904 in (False, True):
            workbook = openpyxl.Workbook()
            if date1904:
                workbook.epoch = CALENDAR_MAC_1904
            sheet = workbook.active
            sheet['A1'] = 1.5
            sheet['A1'].number_format = 'hh:mm:ss'
            sheet['A2'] = 1.5
            sheet['A2'].number_format = '[h]:mm:ss'
            sheet['A3'] = 0.9999999998
            sheet['A3'].number_format = 'hh:mm:ss'
            sheet['A4'] = 1.9999999998
            sheet['A4'].number_format = '[h]:mm:ss'
            if date1904:
                sheet['B1'] = 0.5
            else:
                sheet['B1'] = 61.5
            sheet['B1'].number_format = 'yyyy-mm-dd hh:mm:ss'
            buffer = io.BytesIO()
            workbook.save(buffer)
            workbook.close()
            content = extract_workbook_content(buffer.getvalue(), 'times.xlsx')
            cells = content['sheets'][0]['cells']
            self.assertEqual(cells['A1']['value'], '1.5')
            self.assertEqual(cells['A1']['numeric_interpretation']['kind'], 'time')
            self.assertEqual(cells['A2']['numeric_interpretation']['display_text'], '36:00:00')
            self.assertEqual(cells['A3']['numeric_interpretation']['display_text'], '00:00:00')
            self.assertEqual(cells['A4']['numeric_interpretation']['display_text'], '48:00:00')
            expected = '1904-01-01T12:00:00' if date1904 else '1900-03-01T12:00:00'
            self.assertEqual(cells['B1']['numeric_interpretation']['iso_datetime'], expected)

    def test_csv_cursor_binds_encoding_and_format_and_continues(self):
        raw = 'name,value\né,1\nsecond,2\n'.encode('utf-8')
        with tempfile.TemporaryDirectory() as temp_dir:
            csv_path = Path(temp_dir) / 'items.csv'
            tsv_path = Path(temp_dir) / 'items.tsv'
            csv_path.write_bytes(raw)
            tsv_path.write_bytes(raw)

            first_result = _run_cli(
                temp_dir, 'read', 'items.csv', '--content-page', '--page-size', '1',
                '--encoding', 'utf-8',
            )
            self.assertEqual(first_result.returncode, 0, first_result.stdout + first_result.stderr)
            first = json.loads(first_result.stdout)
            self.assertEqual(first['projection_revision'], 5)
            self.assertTrue(first['has_more'])
            self.assertEqual(
                first['scope']['parse_options'],
                {'format': 'csv', 'encoding': 'utf-8', 'delimiter': ','},
            )

            next_arguments = first['next_arguments']
            continued_result = _run_cli(temp_dir, 'read', 'items.csv', *next_arguments)
            self.assertEqual(continued_result.returncode, 0, continued_result.stdout + continued_result.stderr)
            continued = json.loads(continued_result.stdout)
            self.assertEqual(continued['start'], 1)

            changed_encoding = _run_cli(
                temp_dir, 'read', 'items.csv', '--content-page', '--page-size', '1',
                '--encoding', 'latin-1', '--cursor', next_arguments[-1],
            )
            self.assertEqual(changed_encoding.returncode, 1)
            self.assertIn('Invalid content-page cursor', json.loads(changed_encoding.stdout)['message'])

            changed_format = _run_cli(
                temp_dir, 'read', 'items.tsv', '--content-page', '--page-size', '1',
                '--encoding', 'utf-8', '--cursor', next_arguments[-1],
            )
            self.assertEqual(changed_format.returncode, 1)
            self.assertIn('Invalid content-page cursor', json.loads(changed_format.stdout)['message'])

    def test_csv_page_parses_the_same_snapshot_used_for_cursor_hash(self):
        raw_snapshot = b'name,value\nsnapshot-value,1\n'
        with tempfile.TemporaryDirectory() as temp_dir:
            Path(temp_dir, 'snapshot.csv').write_bytes(b'name,value\ndisk-value,9\n')
            args = argparse.Namespace(
                input='snapshot.csv', all_content=False, content_page=True,
                summary=False, profile='content', legacy_view=False,
                cell_items=False, visible_only=False, sheet=None, cell_range=None,
                page_size=100, cursor=None, max_output_chars=None,
                max_output_bytes=None, encoding='utf-8-sig', cache=False, cache_token=None,
            )
            with patch('xlsx_read_view.snapshot', return_value=raw_snapshot):
                result = tl_cli_runner._handle_read(args, argparse.ArgumentParser(), stdlib_xlsx, None)

            self.assertEqual(result['source_sha256'], hashlib.sha256(raw_snapshot).hexdigest())
            result_text = json.dumps(result, ensure_ascii=False)
            self.assertIn('snapshot-value', result_text)
            self.assertNotIn('disk-value', result_text)


if __name__ == '__main__':
    unittest.main()
