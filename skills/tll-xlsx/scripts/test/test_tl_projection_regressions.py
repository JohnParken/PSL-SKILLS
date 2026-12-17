#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Regression tests for formatted numbers, visible metadata, and page cursors."""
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
from task_directory import TaskDirectory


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
    def test_sheet_recovery_is_bounded_and_keeps_exact_labels(self):
        from xlsx_read_view import WorksheetSelectionError, encode

        names = ['报表' + str(index) + '长' * 25 for index in range(13)] + ['进度']
        result = WorksheetSelectionError('进度表', names).receipt(max_chars=512, max_bytes=512)
        self.assertEqual(result['suggested_sheet'], '进度')
        self.assertEqual(result['available_sheets'][0], '进度')
        self.assertEqual(result['available_sheets_omitted'], len(names) - len(result['available_sheets']))
        self.assertLessEqual(len((encode(result) + '\n').encode('utf-8')), 512)
        ambiguous = WorksheetSelectionError('进度表', ['进度', '进度工作表']).receipt()
        self.assertNotIn('suggested_sheet', ambiguous)
        self.assertEqual(ambiguous['available_sheets'], ['进度', '进度工作表'])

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

    def test_financial_negative_zero_and_literal_unit(self):
        """Display signed amounts without rescaling the underlying unit."""
        code = '#,##0.00"万元";[Red](#,##0.00"万元");"-"'
        for value, label in [('-1250.505', '(1,250.51万元)'), ('0', '-'), ('265.125', '265.13万元')]:
            self.assertEqual(_interpret_number(Decimal(value), code, False)['display_text'], label)
        self.assertIsNone(_interpret_number(Decimal('-1.5'), '[h]:mm:ss;0', False))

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

    def test_business_formats_and_saved_dates(self):
        """Compare both public reads to literal values under both workbook epochs."""
        import openpyxl
        from openpyxl.utils.datetime import CALENDAR_MAC_1904

        for mac, day in [(False, '2025-04-03'), (True, '2029-04-04')]:
            with self.subTest(mac=mac), tempfile.TemporaryDirectory() as folder:
                path = Path(folder)/'分行.xlsx'
                book = openpyxl.Workbook()
                if mac:
                    book.epoch = CALENDAR_MAC_1904
                sheet = book.active
                sheet.title = '明细'
                for col, (value, fmt) in enumerate([(123, '000000'), (42, '"京-"0000'), (12345, '#,##0.00"万元"'),
                                                    (45750, 'yyyy"年"m"月"'), (45750.5, 'yyyy/m/d h:mm'), (60.5, 'yyyy-mm-dd hh:mm:ss'),
                                                    (0.1535, '0.0%'), ('00123', 'General')], 1):
                    sheet.cell(1, col, value).number_format = fmt
                book.save(path)
                book.close()
                for extra in ([], ['--streaming', '--sheet', '明细']):
                    proc = _run_cli(folder, 'read', path.name, *extra)
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                    row = next(item['cells'] for item in json.loads(proc.stdout)['items'] if item.get('row') == 1)
                    self.assertEqual([(row[k]['v'], row[k]['display']) for k in 'ABC'],
                                     [('123', '000123'), ('42', '京-0042'), ('12345', '12,345.00万元')])
                    self.assertEqual((row['D']['iso'], row['D']['display']), (day, day[:4]+'年4月'))
                    self.assertEqual((row['E']['v'], row['E']['iso']), ('45750.5', day+'T12:00:00'))
                    self.assertEqual(row['F']['iso'], ('1904-03-01' if mac else '1900-02-29')+'T12:00:00')
                    self.assertEqual(row['F'].get('leap', False), not mac)
                    self.assertEqual((row['G']['v'], row['G']['pct'], row['H']), ('0.1535', '15.4%', '00123'))

    def test_no_invented_number_labels(self):
        """Keep unsupported and ambiguous formats raw, including scaled suffixes."""
        for value, fmt in [('1.5', '0000'), ('-4', '000'), ('9', '0'*33), ('6', '0,,"万元"'), ('4', '[<5]0000;00')]:
            self.assertIsNone(_interpret_number(Decimal(value), fmt, False))
        rolled = _interpret_number(Decimal('59.99999999'), 'yyyy-mm-dd hh:mm:ss', False)
        self.assertTrue(rolled['excel_leap_day'])
        self.assertEqual(rolled['iso_datetime'], '1900-02-29T00:00:00')

    def test_conditional_percent_uses_matching_section(self):
        """A saved fraction may be a plain amount in the fallback section."""
        fmt = '[>=1]0.0%;[<0]0.00%;0.00'
        self.assertIsNone(_interpret_number(Decimal('0.2'), fmt, False))
        self.assertIsNone(_interpret_number(Decimal('0.2'), '[>=1]0.0%', False))
        self.assertIsNone(_interpret_number(Decimal('3'), '0%%', False))
        self.assertEqual(_interpret_number(Decimal('1.025'), fmt, False)['interpreted_value'], '102.5%')
        self.assertEqual(_interpret_number(Decimal('-0.25'), fmt, False)['interpreted_value'], '-25.00%')

    def test_percentage_formats_round_in_compact_cell_and_streaming_reads(self):
        import openpyxl

        expected_cells = {
            'A1': ('0.78', '0.0%', '78.0%'),
            'B1': ('0.78', '0.00%', '78.00%'),
            'C1': ('0.78', '0%', '78%'),
            'D1': ('0.7805', '0.0%', '78.1%'),
            'E1': ('0.78', '0.##%', '78%'),
            'F1': ('0.781', '0.##%', '78.1%'),
            'G1': ('0.78125', '0.##%', '78.13%'),
            'H1': ('0.78', '0.0#%', '78.0%'),
            'I1': ('0.78', '0.##%;[Red](0.00%);0%;@', '78%'),
            'J1': ('-0.78', '0.##%;[Red](0.00%);0%;@', '(78.00%)'),
            'K1': ('0', '0.##%;[Red](0.00%);0%;@', '0%'),
            'L1': ('-0.78', '0.0%', '-78.0%'),
            'M1': ('-0.78', '0.0%;0.00%', '78.00%'),
            'N1': ('1.25', '[>=1]0.00%', '125.00%'),
            'O1': ('0.99996', '0.##%', '100%'),
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / 'percentages.xlsx'
            workbook = openpyxl.Workbook()
            sheet = workbook.active
            sheet.title = 'Percentages'
            for ref, (value, number_format, _) in expected_cells.items():
                sheet[ref] = Decimal(value)
                sheet[ref].number_format = number_format
            workbook.save(path)
            workbook.close()

            compact_result = _run_cli(temp_dir, 'read', path.name)
            self.assertEqual(
                compact_result.returncode, 0,
                compact_result.stdout + compact_result.stderr,
            )
            compact = json.loads(compact_result.stdout)
            self.assertEqual(compact['projection_revision'], 16)
            row = next(item for item in compact['items'] if item['kind'] == 'row')
            for ref, (value, number_format, interpreted) in expected_cells.items():
                raw = row['cells'][ref[:-1]]
                self.assertEqual(raw['v'], value)
                self.assertEqual(raw['fmt'], number_format)
                self.assertEqual(raw['pct'], interpreted)

            cell_items_result = _run_cli(temp_dir, 'read', path.name, '--cell-items')
            self.assertEqual(
                cell_items_result.returncode, 0,
                cell_items_result.stdout + cell_items_result.stderr,
            )
            cell_items = json.loads(cell_items_result.stdout)
            cells = {
                item['cell']: item['data'] for item in cell_items['items']
                if item['kind'] == 'cell'
            }
            for ref, (value, number_format, interpreted) in expected_cells.items():
                self.assertEqual(cells[ref]['value'], value)
                self.assertEqual(cells[ref]['number_format'], number_format)
                self.assertEqual(
                    cells[ref]['numeric_interpretation']['interpreted_value'],
                    interpreted,
                )

            streaming_result = _run_cli(temp_dir, 'read', path.name, '--streaming')
            self.assertEqual(
                streaming_result.returncode, 0,
                streaming_result.stdout + streaming_result.stderr,
            )
            streaming = json.loads(streaming_result.stdout)
            self.assertEqual(streaming['parse_mode'], 'streaming_sheet_slice')
            self.assertEqual(streaming['projection_revision'], 16)
            stream_row = next(item for item in streaming['items'] if item['kind'] == 'row')
            for ref, (value, number_format, interpreted) in expected_cells.items():
                raw = stream_row['cells'][ref[:-1]]
                self.assertEqual(raw['v'], value)
                self.assertEqual(raw['fmt'], number_format)
                self.assertEqual(raw['pct'], interpreted)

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
            self.assertEqual(first['projection_revision'], 16)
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

    def test_wide_row_cells_and_full_stdout_cap(self):
        from stdlib_xlsx import Workbook
        from tl_content_page import expand_row_cells

        letters = []
        for number in range(1, 65):
            value = number
            col = ''
            while value:
                value, digit = divmod(value - 1, 26)
                col = chr(65 + digit) + col
            letters.append(col)
        values = '中' * 450
        cells = {f'{col}1': {'value': values} for col in letters}
        with TaskDirectory() as temp_dir:
            Workbook.create({'sheets': [{'name': 'Wide', 'cells': cells}]}).save('wide.xlsx')
            arguments = ['read', 'wide.xlsx']
            found = {}
            page = None
            for _ in range(20):
                child = _run_cli(temp_dir, *arguments)
                self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
                self.assertLessEqual(len(child.stdout.encode('utf-8')), 32768)
                page = json.loads(child.stdout)
                for item in page['items']:
                    if item['kind'] == 'row':
                        found.update({ref: data['value'] for ref, data in expand_row_cells(item).items()})
                    elif item['kind'] == 'record_fragment':
                        self.fail('A 450-character cell should remain an ordinary row cell record')
                if not page['has_more']:
                    break
                arguments = ['read', 'wide.xlsx', *page['next_arguments']]
            else:
                self.fail('Wide row cursor did not terminate')
            self.assertEqual(set(found), set(cells))
            self.assertTrue(all(found[ref] == values for ref in cells))
            self.assertIsNone(page['next_arguments'])

            cell_arguments = ['read', 'wide.xlsx', '--cell-items']
            cell_refs = []
            while True:
                child = _run_cli(temp_dir, *cell_arguments)
                self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
                self.assertLessEqual(len(child.stdout.encode('utf-8')), 32768)
                page = json.loads(child.stdout)
                cell_refs.extend(item['cell'] for item in page['items'] if item['kind'] == 'cell')
                if not page['has_more']:
                    self.assertIsNone(page['next_arguments'])
                    break
                cell_arguments = ['read', 'wide.xlsx', *page['next_arguments']]
            self.assertEqual(cell_refs, [f'{col}1' for col in letters])

            giant_value = '中' * 15000
            Workbook.create({'sheets': [{'name': 'Huge', 'cells': {'A1': {'value': giant_value}}}]}).save('giant.xlsx')
            giant_arguments = ['read', 'giant.xlsx', '--cell-items']
            giant_parts = []
            while True:
                child = _run_cli(temp_dir, *giant_arguments)
                self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
                self.assertLessEqual(len(child.stdout.encode('utf-8')), 32768)
                page = json.loads(child.stdout)
                giant_parts.extend(item for item in page['items'] if item['kind'] == 'record_fragment')
                if not page['has_more']:
                    self.assertIsNone(page['next_arguments'])
                    break
                giant_arguments = ['read', 'giant.xlsx', *page['next_arguments']]
            self.assertGreater(len(giant_parts), 1)
            giant_parts.sort(key=lambda item: item['offset'])
            self.assertEqual([item['offset'] for item in giant_parts],
                             [sum(len(part['text']) for part in giant_parts[:index]) for index in range(len(giant_parts))])
            giant_record = json.loads(''.join(item['text'] for item in giant_parts))
            self.assertEqual(giant_record['cell'], 'A1')
            self.assertEqual(giant_record['data']['value'], giant_value)

            # Full stdout modes retain their schema when small and fail explicitly when oversized.
            large_cells = {f'A{row}': {'value': '中文' * 1000} for row in range(1, 20)}
            Workbook.create({'sheets': [{'name': 'Large', 'cells': large_cells}]}).save('large.xlsx')
            oversized = _run_cli(temp_dir, 'read', 'large.xlsx', '--all-content')
            self.assertEqual(oversized.returncode, 1)
            self.assertLessEqual(len(oversized.stdout.encode('utf-8')), 32768)
            self.assertEqual(json.loads(oversized.stdout)['error_code'], 'output_view_error')


if __name__ == '__main__':
    unittest.main()
