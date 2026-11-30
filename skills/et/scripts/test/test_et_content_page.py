"""Bounded content pages preserve explicit values, blanks and chart semantics."""
import base64
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SCRIPTS), str(Path(__file__).resolve().parent)]
from et_content_page import expand_row_cells, project
from et_read_view import project as overview
from read_et import read_bytes
from test_et_visible_content import chart_package
from test_wps_ooxml_sheet import package
from wps_access import ParseError


def content():
    """An independently specified content result with all pagination item kinds."""
    return {
        'schema_version': 'et_content_v1', 'source_schema_version': 'ooxml_spreadsheet_readonly_v1',
        'status': 'partial', 'partial': True, 'issues': [{'code': 'source_gap', 'count': 7}],
        'cell_value_coverage': 'unknown', 'omissions_affect_cell_values': True,
        'content_scope': {'not_rendered': True},
        'value_read_summary': {'cell_values_complete': False, 'metadata_only_partial': False,
                               'formula_cells': 0, 'missing_formula_caches': 0,
                               'error_formula_caches': 0, 'chart_gaps': 0, 'non_worksheet_sheets': 0},
        'sheets': [
            {'name': 'First', 'hidden_state': 'hidden',
             'cells': {'B2': {'type': 'text', 'value': '001'}, 'A1': {'type': 'number', 'value': '1.2500'}},
             'stored_blank_cells': {'count': 100, 'ranges': ['C1:C100']},
             'merges': ['A3:B3'], 'comments': [{'cell': 'A1', 'text': 'comment'}],
             'hyperlinks': [{'cell': 'B2', 'display': 'link', 'followed': False}],
             'charts': [{'title': {'text': 'Saved chart'}, 'empty': [], 'unknown': {},
                         'series': [{'name': {'text': 'Series'}, 'points': [{'index': n, 'value': str(n)} for n in range(40)]}]}]},
            {'name': 'Second', 'cells': {'A1': {'type': 'text', 'value': 'last sheet'}}},
            {'name': 'Empty', 'cells': {}},
        ],
    }


class ContentPageTests(unittest.TestCase):
    """No source parse coverage is inferred from finishing an output cursor."""

    def pages(self, source, **kwargs):
        cursor = None
        found = []
        expected_start = 0
        for _ in range(1000):
            page = project(source, b'source', {'profile': 'content'}, cursor=cursor, **kwargs)
            self.assertEqual(page['schema_version'], 'et_content_page_v1')
            self.assertEqual(page['start'], expected_start)
            self.assertEqual(page['returned_items'], len(page['items']))
            self.assertEqual(page['status'], source['status'])
            self.assertEqual(page['partial'], source['partial'])
            self.assertEqual(page['omissions_affect_cell_values'], source['omissions_affect_cell_values'])
            self.assertLessEqual(len((json.dumps(page, ensure_ascii=False, default=str, separators=(',', ':')) + '\n').encode()), kwargs.get('max_bytes', 32768))
            found.append(page)
            expected_start += len(page['items'])
            if not page['has_more']:
                self.assertIsNone(page['next_cursor'])
                self.assertEqual(expected_start, page['total_items'])
                return found
            self.assertGreater(page['returned_items'], 0)
            self.assertNotEqual(cursor, page['next_cursor'])
            cursor = page['next_cursor']
        self.fail('cursor did not terminate')

    def test_all_sheets_values_blanks_annotations_and_hidden_scope(self):
        source = content()
        before = deepcopy(source)
        pages = self.pages(source, page_size=3)
        self.assertGreater(len(pages), 1)
        items = [item for page in pages for item in page['items']]
        rows = [item for item in items if item['kind'] == 'row']
        cells = [(item['sheet'], ref, val) for item in rows for ref, val in expand_row_cells(item).items()]
        self.assertEqual([(sh, ref, data['value']) for sh, ref, data in cells],
                         [('First', 'A1', '1.2500'), ('First', 'B2', '001'), ('Second', 'A1', 'last sheet')])
        self.assertEqual(sum(item['kind'] == 'worksheet' for item in items), 3)
        for kind in ('blank_ranges', 'merges', 'comment', 'hyperlink'):
            self.assertEqual(sum(item['kind'] == kind for item in items), 1)
        self.assertEqual(pages[0]['sheets'][0]['stored_cells'], 102)
        self.assertEqual(pages[0]['sheets'][0]['non_blank_range'], 'A1:B2')
        self.assertEqual([sheet['name'] for sheet in pages[0]['sheets']], ['First', 'Second', 'Empty'])
        # Neither a first page nor a continuation repeats static envelope prose.
        for page in pages:
            for field in ('output_projection', 'continuation'):
                self.assertNotIn(field, page)
            self.assertEqual(page['projection_revision'], 4)
        self.assertEqual(pages[0]['content_scope'], {'not_rendered': True})
        self.assertIn('value_read_summary', pages[0])
        self.assertNotIn('content_scope', pages[1])
        self.assertNotIn('output_projection', pages[1])
        self.assertNotIn('value_read_summary', pages[1])
        self.assertEqual(source, before)

    def test_cell_items_layout_preserves_legacy_per_cell_records(self):
        source = content()
        pages = self.pages(source, page_size=3, cell_layout='cells')
        items = [item for page in pages for item in page['items']]
        cells = [item for item in items if item['kind'] == 'cell']
        self.assertEqual([(item['sheet'], item['cell'], item['data']['value']) for item in cells],
                         [('First', 'A1', '1.2500'), ('First', 'B2', '001'), ('Second', 'A1', 'last sheet')])
        for kind in ('blank_range', 'merge', 'comment', 'hyperlink'):
            self.assertEqual(sum(item['kind'] == kind for item in items), 1)

    def test_compact_roundtrip_wide_row_slice_and_per_page_format_codes(self):
        wide_cells = {f'A{1}': {'type': 'text', 'value': '000123', 'cache_status': 'not_applicable'}}
        for idx in range(1, 67):
            col = ''
            n = idx
            while n:
                n, d = divmod(n - 1, 26)
                col = chr(65 + d) + col
            wide_cells[f'{col}2'] = {'type': 'text', 'value': f'c{idx}', 'cache_status': 'not_applicable'}
        wide_cells['B3'] = {
            'type': 'number', 'value': '0', 'cache_status': 'unverified', 'error_code': None,
            'formula': {'formula_text': '=SUM(B1:B2)', 'cache_may_be_stale': True, 'needs_recalculation_flag': True},
            'numeric_interpretation': {
                'status': 'interpreted', 'kind': 'accounting', 'interpreted_value': '0',
                'display_text': '$-', 'date_system': '1900',
                'format_code': '_("$"* #,##0_);_("$"* \\(#,##0\\);_(\\$* "-"_);_(@_)',
                'rounding': 'half_up', 'confidence': 'limited_format_subset', 'not_excel_rendering': True,
            },
        }
        wide_cells['C4'] = {
            'type': 'number', 'value': '60', 'cache_status': 'not_applicable',
            'numeric_interpretation': {
                'status': 'interpreted', 'kind': 'date', 'interpreted_value': '1900-02-29',
                'display_text': '2/29/1900', 'date_system': '1900', 'format_code': 'm/d/yyyy',
                'rounding': 'half_up_to_second', 'confidence': 'limited_format_subset',
                'not_excel_rendering': True, 'valid_gregorian_date': False, 'display_locale_not_applied': True,
            },
        }
        wide_cells['D4'] = {'type': 'boolean', 'value': True, 'cache_status': 'not_applicable'}
        source = {
            'schema_version': 'et_content_v1', 'source_schema_version': 'biff8_readonly_v1',
            'status': 'ok', 'partial': False, 'date_system': '1900', 'issues': [],
            'cell_value_coverage': 'complete_within_declared_sheets', 'omissions_affect_cell_values': False,
            'sheets': [{'name': 'S1', 'cells': wide_cells}],
        }
        pages = self.pages(source, page_size=2)
        # First page has worksheet + row 1 + row 2 first slice (no ni -> no format_codes).
        self.assertNotIn('format_codes', pages[0])
        row_items = [it for p in pages for it in p['items'] if it['kind'] == 'row']
        row2_slices = [it for it in row_items if it['row'] == 2]
        self.assertEqual(len(row2_slices), 2)
        self.assertEqual(row2_slices[0]['col_span'], 'A:BL')
        self.assertEqual(row2_slices[1]['col_span'], 'BM:BN')
        reconstructed = {}
        for page in pages:
            fmts = page.get('format_codes', {})
            for item in page['items']:
                if item['kind'] == 'row':
                    reconstructed.update(expand_row_cells(item, format_codes=fmts, date_system='1900'))
        self.assertEqual(reconstructed['A1']['value'], '000123')
        self.assertEqual(reconstructed['D4']['value'], True)
        self.assertTrue(reconstructed['B3']['formula']['needs_recalculation_flag'])
        self.assertEqual(reconstructed['B3']['numeric_interpretation']['format_code'], wide_cells['B3']['numeric_interpretation']['format_code'])
        self.assertFalse(reconstructed['C4']['numeric_interpretation']['valid_gregorian_date'])

    def test_visible_annotations_respect_intersection_of_selection_and_hidden_cells(self):
        source = content()
        sheet = source['sheets'][1]
        sheet.update(hidden_rows=['2'], hidden_cols=['B:C'],
                     comments=[{'cell': ref, 'text': ref} for ref in ('A1', 'A2', 'C1')],
                     hyperlinks=[{'range': ref, 'display': ref} for ref in ('A2:A2', 'B1:C3', 'A1:A2')])
        def annotations(**options):
            return [i['data'] for p in self.pages(source, sheet='Second', **options)
                    for i in p['items'] if i['kind'] in ('comment', 'hyperlink')]
        expected = [{'cell': 'A1', 'text': 'A1'}, {'range': 'A1:A2', 'display': 'A1:A2'}]
        self.assertEqual(annotations(visible_only=True), expected)
        self.assertEqual(annotations(visible_only=True, cell_range='A2:C3', search='A2'), [])
        self.assertEqual(len(annotations()), 6)

    def test_range_visible_only_and_search_filters(self):
        source = content()
        source['sheets'][0]['hidden_rows'] = ['2']
        source['sheets'].append({'name': 'Visible', 'cells': {
            'A1': {'type': 'text', 'value': 'Header', 'cache_status': 'not_applicable'},
            'B1': {'type': 'text', 'value': 'Amount', 'cache_status': 'not_applicable'},
            'A2': {'type': 'text', 'value': 'BudgetItem', 'cache_status': 'not_applicable'},
            'B2': {'type': 'number', 'value': '99.5', 'cache_status': 'not_applicable'},
            'A3': {'type': 'text', 'value': 'HiddenRow', 'cache_status': 'not_applicable'},
        }, 'hidden_rows': ['3']})
        # --range filters cells and requires --sheet
        with self.assertRaises(ParseError):
            project(source, b'source', {}, cell_range='A1:B2')
        ranged = self.pages(source, sheet='Visible', cell_range='A1:B2')
        r_cells = {ref: val for p in ranged for it in p['items'] if it['kind'] == 'row' for ref, val in expand_row_cells(it).items()}
        self.assertEqual(set(r_cells), {'A1', 'B1', 'A2', 'B2'})
        # --visible-only skips hidden sheet ('First') and hidden row 3 in 'Visible'
        vis = self.pages(source, visible_only=True)
        self.assertEqual(vis[0]['omitted_hidden'], {'sheets': 1, 'cells': 3})
        vis_cells = {(it['sheet'], ref) for p in vis for it in p['items'] if it['kind'] == 'row' for ref in expand_row_cells(it)}
        self.assertNotIn(('First', 'A1'), vis_cells)
        self.assertNotIn(('Visible', 'A3'), vis_cells)
        self.assertIn(('Visible', 'A2'), vis_cells)
        # --search returns whole matching row
        searched = self.pages(source, search='budgetitem')
        s_rows = [it for p in searched for it in p['items'] if it['kind'] == 'row']
        self.assertEqual(len(s_rows), 1)
        self.assertEqual(s_rows[0]['cells'], {'A': 'BudgetItem', 'B': {'t': 'number', 'v': '99.5'}})
        # Legacy revision 1 cursor is rejected cleanly
        rev1_cursor = base64.urlsafe_b64encode(json.dumps({
            'source': 'x', 'scope': 'y', 'next': 1, 'revision': 1, 'schema': 'et_content_page_v1'
        }).encode()).decode()
        with self.assertRaises(ParseError):
            project(source, b'source', {}, cursor=rev1_cursor)

    def test_chart_fragments_are_unique_and_all_paths_preserve_source(self):
        source = content()
        pages = self.pages(source, page_size=2)
        fragments = [item for page in pages for item in page['items'] if item['kind'] == 'chart_fragment']
        self.assertGreater(len(fragments), 3)
        paths = set()
        scalar_points = []
        for item in fragments:
            path = tuple(item['path'])
            self.assertNotIn(path, paths)
            paths.add(path)
            original = source['sheets'][0]['charts'][item['chart_index']]
            for key in path:
                original = original[key]
            self.assertEqual(item['data'], original)
            if isinstance(original, dict) and 'index' in original and 'value' in original:
                scalar_points.append(original['index'])
        self.assertEqual(sorted(scalar_points), list(range(40)))
        self.assertIn(('empty',), paths)
        self.assertIn(('unknown',), paths)

    def test_utf8_budget_and_selected_sheet(self):
        pages = self.pages(content(), page_size=100, max_bytes=5000, max_chars=5000)
        self.assertGreater(len(pages), 1)
        selected = self.pages(content(), sheet='Second', page_size=1)
        items = [item for page in selected for item in page['items']]
        self.assertTrue(all(item['sheet'] == 'Second' for item in items))
        self.assertEqual(sum(item['kind'] == 'row' for item in items), 1)

    def test_cursor_rejects_changed_bytes_and_scope(self):
        source = content()
        first = project(source, b'source', {'profile': 'content'}, page_size=2)
        token = json.loads(base64.urlsafe_b64decode(first['next_cursor']))
        token['revision'] = 2
        old_cursor = base64.urlsafe_b64encode(json.dumps(token).encode()).decode()
        with self.assertRaises(ParseError):
            project(source, b'source', {'profile': 'content'}, page_size=2, cursor=old_cursor)
        for raw, options, kwargs in [(b'changed', {'profile': 'content'}, {}),
                                      (b'source', {'profile': 'full'}, {}),
                                      (b'source', {'profile': 'content'}, {'sheet': 'Second'})]:
            with self.assertRaises(ParseError):
                project(source, raw, options, page_size=2, cursor=first['next_cursor'], **kwargs)

    def test_wide_row_splits_by_cell_and_preserves_all_values(self):
        source = content()
        letters = []
        for number in range(1, 65):
            value = number
            col = ''
            while value:
                value, digit = divmod(value - 1, 26)
                col = chr(65 + digit) + col
            letters.append(col)
        cells = {f'{col}1': {'type': 'text', 'value': '中' * 450, 'cache_status': 'not_applicable'}
                 for col in letters}
        source['sheets'] = [{'name': 'Wide', 'cells': cells}]
        pages = self.pages(source, page_size=100)
        items = [item for page in pages for item in page['items']]
        self.assertGreater(len(pages), 1)
        found = {}
        for item in items:
            if item['kind'] == 'row':
                found.update(expand_row_cells(item))
        self.assertEqual(set(found), set(cells))
        self.assertTrue(all(found[ref]['value'] == '中' * 450 for ref in cells))

    def test_indivisible_record_fragments_reassemble_and_advance(self):
        source = content()
        value = '中文😀\\\n' * 25000
        source['sheets'] = [{'name': 'Huge', 'cells': {'A1': {'type': 'text', 'value': value}}}]
        pages = self.pages(source, page_size=100)
        fragments = [item for page in pages for item in page['items'] if item['kind'] == 'record_fragment']
        self.assertGreater(len(pages), 1)
        self.assertGreater(len(fragments), 1)
        group = {}
        for item in fragments:
            group.setdefault(item['record_id'], []).append(item)
        self.assertEqual(len(group), 1)
        parts = sorted(next(iter(group.values())), key=lambda item: item['offset'])
        self.assertEqual([item['offset'] for item in parts], [sum(len(part['text']) for part in parts[:index]) for index in range(len(parts))])
        record_text = ''.join(item['text'] for item in parts)
        self.assertEqual(len(record_text), parts[0]['total_chars'])
        reconstructed = json.loads(record_text)
        self.assertEqual(expand_row_cells(reconstructed)['A1']['value'], value)

    def test_summary_counts_compressed_blanks_without_expansion(self):
        source = content()
        value = overview(source, b'source', {'profile': 'content'}, summary=True, max_chars=32768)
        self.assertEqual(value['sheets'][0]['stored_cells'], 102)
        self.assertEqual(value['sheets'][0]['non_blank_cells'], 2)
        self.assertEqual(value['sheets'][0]['non_blank_range'], 'A1:B2')
        self.assertEqual(value['total_items'], 103)

    def test_real_parser_chart_content_and_api_default_unchanged(self):
        source = read_bytes(chart_package(), profile='content')
        self.assertEqual(read_bytes(package())['schema_version'], 'ooxml_spreadsheet_readonly_v1')
        pages = self.pages(source, page_size=2)
        fragments = [item for page in pages for item in page['items'] if item['kind'] == 'chart_fragment']
        self.assertTrue(fragments)
        serialized = json.dumps(fragments, ensure_ascii=False)
        for text in ('收入', '销售额', '第一季', '第三季', '1.2500'):
            self.assertIn(text, serialized)

    def test_cli_default_bounded_and_explicit_compatibility_routes(self):
        raw = package(''.join(f'<c r="A{i}" t="inlineStr"><is><t>row{i}</t></is></c>' for i in range(1, 501)))
        with tempfile.TemporaryDirectory() as task:
            Path(task, 'input.et').write_bytes(raw)
            command = [sys.executable, '-I', '-S', '-B', str(SCRIPTS / 'et_cli.py'), 'run', 'input.et']
            def invoke(*args, input_name='input.et'):
                cli = list(command)
                cli[cli.index('input.et')] = input_name
                run = subprocess.run(cli + list(args), cwd=task, capture_output=True, check=False)
                self.assertIn(run.returncode, (0, 3), run.stderr)
                return json.loads(run.stdout), len(run.stdout)
            first, size = invoke()
            self.assertEqual(first['schema_version'], 'et_content_page_v1')
            self.assertLessEqual(size, 32768)
            self.assertTrue(first['has_more'])
            self.assertNotIn('next_cursor', first)
            self.assertNotIn('continuation_entrypoint', first)
            second, _ = invoke(*first['next_arguments'])
            self.assertEqual(second['start'], first['returned_items'])
            self.assertEqual(invoke('--sheet', 'Data', '--range', 'A1:A5')[0]['items'][1]['row'], 1)
            self.assertEqual(invoke('--search=--missing-literal')[0]['total_items'], 0)
            self.assertEqual(invoke('--cell-items')[0]['items'][1]['kind'], 'cell')
            oversized = subprocess.run(command + ['--all-content'], cwd=task, capture_output=True, check=False)
            self.assertEqual(oversized.returncode, 1)
            self.assertLessEqual(len(oversized.stdout), 32768)
            self.assertEqual(json.loads(oversized.stdout)['status'], 'output_view_error')
            Path(task, 'small.et').write_bytes(package())
            complete, _ = invoke('--all-content', input_name='small.et')
            self.assertEqual(complete['schema_version'], 'et_content_v1')
            self.assertTrue(complete['content_scope']['not_rendered'])
            self.assertEqual(complete['output_projection']['kind'], 'stored_table_content')
            self.assertNotIn('numeric_interpretation_defaults', first)
            self.assertEqual(invoke('--profile', 'full', input_name='small.et')[0]['schema_version'], 'ooxml_spreadsheet_readonly_v1')
            self.assertEqual(invoke('--page-size', '1')[0]['schema_version'], 'wps_read_view_v1')
            self.assertEqual(invoke('--output', 'result.json')[0]['schema_version'], 'et_output_manifest_v1')
            self.assertEqual(json.loads(Path(task, 'result.json').read_text())['schema_version'], 'et_content_v1')

            rejected = subprocess.run(command + ['--summary', '--max-output-bytes', '65536'],
                                      cwd=task, capture_output=True, check=False)
            self.assertEqual(rejected.returncode, 2)
            self.assertEqual(rejected.stdout, b'')
            self.assertIn(b'max-output-bytes', rejected.stderr)

            large_cells = ''.join(
                f'<c r="A{i}" t="inlineStr"><is><t>{"中" * 500}</t></is></c>'
                for i in range(1, 121)
            )
            Path(task, 'large.et').write_bytes(package(large_cells))
            oversized = subprocess.run(command[:command.index('input.et')] + ['large.et', '--all-content'],
                                       cwd=task, capture_output=True, check=False)
            self.assertEqual(oversized.returncode, 1)
            self.assertLessEqual(len(oversized.stdout), 32768)
            self.assertEqual(json.loads(oversized.stdout)['status'], 'output_view_error')


if __name__ == '__main__':
    unittest.main()
