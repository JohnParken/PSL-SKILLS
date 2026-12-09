"""Compact WPS table previews, keyed fills, and RTF formatting retention."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from read_wps import read_bytes
from run_wps_edit import apply_edit_operations, execute_edit_task, load_wps_to_blocks
from run_wps_task import create_document
from test_task_cli_support import task_api, run_task_cli
from test_wps_ooxml import package as word_package
from tabular_result_input import encode_key
from wps_rtf_builder import DEFAULT_COLOR_TABLE, build_document_from_spec
from wps_table_fill import edit_cell_coordinates, plan_fill_table_by_key
from wps_table_view import project_tables


TABLE_RTF = (br'{\rtf1\ansi\trowd\cellx1000\cellx2000'
             br'\pard\intbl A\cell B\cell\row}')


def _result(records):
    key_fields = ['地区', '年度', '类别']
    return {
        'schema_version': 'tabular_compute_result_v1', 'status': 'ok', 'partial': False,
        'key_fields': key_fields,
        'by_key': {encode_key(key): {'values': values} for key, values in records},
    }


def _write_result(directory, records):
    raw = json.dumps(_result(records), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    path = Path(directory) / 'calculation.json'
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def _fill_spec(expected_sha256):
    return {
        'type': 'fill_table_by_key', 'table_index': 0, 'header_rows': [0, 1],
        'row_key_columns': {'地区': ['地区'], '年度': ['年度']},
        'fixed_key_values': {'类别': '贷款余额'},
        'columns': [
            {'header': ['余额', '2025年'], 'metric': 'balance', 'use': 'display'},
            {'header': ['同比', '2024年'], 'metric': 'rate', 'use': 'raw'},
        ],
        'result_file': 'calculation.json', 'expected_result_sha256': expected_sha256,
    }


def _source_table():
    return build_document_from_spec({
        'theme': 'general', 'page_numbering': False,
        'blocks': [{
            'type': 'table', 'header_rows': [0, 1], 'repeat_header': False,
            'col_widths': [80, 80, 100, 100],
            'rows': [
                ['地区', '年度', '余额', '同比'],
                ['', '', '2025年', '2024年'],
                ['华东', '2025', '原余额', '原同比'],
                ['华南', '2025', '原余额', '原同比'],
            ],
        }],
    }).render().encode('ascii')


class TableProjectionTests(unittest.TestCase):
    def test_rtf_grid_columns_are_zero_based_and_missing_grid_is_diagnostic(self):
        result = read_bytes(TABLE_RTF, reading_mode='standard')
        self.assertEqual(result['status'], 'ok')
        preview = project_tables(result)
        self.assertEqual(preview['status'], 'ok')
        self.assertEqual([cell['grid_column'] for cell in preview['tables'][0]['rows'][0]['cells']], [0, 1])
        self.assertEqual([cell['physical_column'] for cell in preview['tables'][0]['rows'][0]['cells']], [0, 1])

        no_grid = read_bytes(br'{\rtf1\intbl A\cell\row}', reading_mode='standard')
        self.assertEqual(no_grid['status'], 'ok')
        unresolved = project_tables(no_grid)
        self.assertEqual(unresolved['status'], 'partial')
        self.assertIsNone(unresolved['tables'][0]['rows'][0]['cells'][0]['grid_column'])
        self.assertIn('table_grid_unresolved', [item['code'] for item in unresolved['diagnostics']])

    def test_preview_is_bounded_prioritizes_headers_and_retains_counts(self):
        table = {
            'rows': [[{'text': 'H' if row == 15 else 'x' * 500} for _ in range(20)] for row in range(20)],
            'header_rows': [15], 'grid_columns': 20, 'grid_complete': True,
            'merges': [[0, 0, 0, 1] for _ in range(40)],
        }
        result = {'format': 'ooxml-word', 'status': 'ok', 'tables': [table]}
        view = project_tables(result)
        preview = view['tables'][0]
        self.assertEqual(preview['row_count'], 20)
        self.assertEqual(preview['omitted_rows'], 8)
        self.assertIn(15, [row['row_index'] for row in preview['rows']])
        self.assertLessEqual(sum(len(row['cells']) for row in preview['rows']), 256)
        self.assertEqual(preview['merge_count'], 40)
        self.assertEqual(preview['merges_truncated'], 8)
        self.assertTrue(preview['preview_truncated'])
        self.assertIn('table_rows_preview_truncated', [item['code'] for item in view['diagnostics']])

    def test_ms_doc_binary_groups_are_read_only_previews(self):
        result = {
            'format': 'ms_doc_subset', 'status': 'partial', 'partial': True,
            'binary_table_structure': {
                'rows': [{'cells': [{'index': 0, 'text': '甲'}, {'index': 1, 'text': '乙'}]}],
                'tables': [{'first_row_index': 0, 'row_count': 1, 'grouping_status': 'stored',
                            'merge_status': 'unknown', 'horizontal_merges': [], 'vertical_merges': []}],
            },
        }
        preview = project_tables(result)
        table = preview['tables'][0]
        self.assertFalse(table['editable'])
        self.assertEqual(table['index_status'], 'read_only_binary_group_index')
        self.assertEqual(table['grid_status'], 'unknown')
        self.assertEqual([cell['text'] for cell in table['rows'][0]['cells']], ['甲', '乙'])
        self.assertIn('canonical_body_table_index_unavailable', [item['code'] for item in preview['diagnostics']])

    def test_ooxml_nested_tables_do_not_shift_canonical_body_indexes(self):
        result = {
            'format': 'ooxml-word', 'status': 'ok',
            'tables': [
                {'id': 'outer', 'parent_table_id': None, 'depth': 0, 'rows': [[{'text': '外'}]],
                 'grid_columns': 1, 'grid_complete': True},
                {'id': 'nested', 'parent_table_id': 'outer', 'depth': 1, 'rows': [[{'text': '内'}]],
                 'grid_columns': 1, 'grid_complete': True},
                {'id': 'next', 'parent_table_id': None, 'depth': 0, 'rows': [[{'text': '后'}]],
                 'grid_columns': 1, 'grid_complete': True},
            ],
        }
        preview = project_tables(result)
        self.assertEqual([item['table_index'] for item in preview['tables']], [0, 1])
        self.assertEqual([item['rows'][0]['cells'][0]['text'] for item in preview['tables']], ['外', '后'])
        selected = project_tables(result, 1)
        self.assertEqual(selected['tables'][0]['table_index'], 1)
        self.assertEqual(selected['tables'][0]['rows'][0]['cells'][0]['text'], '后')

    def test_tables_only_cli_preserves_index_and_budget_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / 'table.rtf'
            source.write_bytes(TABLE_RTF)
            script = Path(__file__).resolve().parents[1] / 'read_wps.py'
            process = run_task_cli([
                sys.executable, '-I', '-S', '-B', str(script), str(source), '--tables-only',
            ], capture_output=True, text=True)
            self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
            view = json.loads(process.stdout)
            self.assertEqual(view['table_count'], 1)
            self.assertEqual(view['tables'][0]['table_index'], 0)
            self.assertEqual(view['tables'][0]['rows'][0]['cells'][1]['grid_column'], 1)

            selected = run_task_cli([
                sys.executable, '-I', '-S', '-B', str(script), str(source), '--table-index', '0',
            ], capture_output=True, text=True)
            self.assertEqual(selected.returncode, 0, selected.stderr + selected.stdout)
            self.assertEqual(json.loads(selected.stdout)['tables'][0]['table_index'], 0)

            overflow = run_task_cli([
                sys.executable, '-I', '-S', '-B', str(script), str(source), '--tables-only',
                '--max-output-bytes', '512',
            ], capture_output=True, text=True)
            self.assertEqual(overflow.returncode, 1)
            payload = json.loads(overflow.stdout)
            self.assertEqual(payload['table_count'], 1)
            self.assertEqual(payload['requested_table_index'], None)
            self.assertEqual(payload['diagnostics'][0]['code'], 'table_view_exceeds_budget')

    def test_tables_only_cli_reports_why_ooxml_table_cannot_be_reflowed(self):
        table = ('<w:tbl><w:tblGrid><w:gridCol/><w:gridCol/></w:tblGrid>'
                 '<w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>'
                 '<w:p><w:r><w:t>Combined</w:t></w:r></w:p></w:tc></w:tr></w:tbl>')
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / 'merged.wps'
            source.write_bytes(word_package(table))
            script = Path(__file__).resolve().parents[1] / 'read_wps.py'
            process = run_task_cli(
                [sys.executable, '-I', '-S', '-B', str(script), str(source), '--tables-only'],
                capture_output=True, text=True,
            )
        self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
        view = json.loads(process.stdout)
        self.assertEqual(view['status'], 'ok')
        self.assertEqual(view['tables'][0]['rows'][0]['cells'][0]['text'], 'Combined')
        self.assertFalse(view['tables'][0]['editable'])
        code = view['tables'][0]['edit_limitation']
        self.assertEqual(code, 'ooxml_reflow_structure_unavailable')
        self.assertTrue(any(item['code'] == code and item.get('message') for item in view['diagnostics']))


class KeyedFillTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.source = self.directory / 'source.rtf'
        self.source.write_bytes(_source_table())
        self.records = [
            (['华东', '2025', '贷款余额'], {
                'balance': {'raw': 0, 'display': '0.00'}, 'rate': {'raw': None, 'display': None},
            }),
            (['华南', '2025', '贷款余额'], {
                'balance': {'raw': 100, 'display': None}, 'rate': {'raw': 3, 'display': '3%'},
            }),
            (['未展示', '2025', '其他类别'], {
                'balance': {'raw': 900, 'display': '900'}, 'rate': {'raw': 9, 'display': '9%'},
            }),
        ]
        self.sha256 = _write_result(self.directory, self.records)

    def tearDown(self):
        self.temp.cleanup()

    def test_fill_cli_uses_canonical_spec_scoped_records_nulls_and_ai_notice(self):
        spec_path = self.directory / 'fill.json'
        spec_path.write_text(json.dumps({'operations': [_fill_spec(self.sha256)]}, ensure_ascii=False), encoding='utf-8')
        process = run_task_cli([
            sys.executable, '-I', '-S', '-B', str(Path(__file__).resolve().parents[1] / 'run_wps_edit.py'),
            'batch', str(self.source), 'output.rtf', '--spec', 'fill.json', '--ai-notice', '--verbose',
        ], capture_output=True, text=True)
        self.assertEqual(process.returncode, 0, process.stderr + process.stdout)
        receipt = json.loads(process.stdout)
        self.assertTrue(receipt['ai_notice_verified'])
        output = self.directory / 'output.rtf'
        parsed = read_bytes(output.read_bytes(), reading_mode='standard', include_related=True)
        rows = [[cell['text'] for cell in row] for row in parsed['tables'][0]['rows']]
        self.assertEqual(rows[2][2:], ['0.00', ''])
        self.assertEqual(rows[3][2:], ['', '3'])
        self.assertNotIn('本内容由AI生成，仅供参考。', parsed['text'])
        footer, = [story for story in parsed['related_stories'] if story['type'] == 'footer']
        self.assertEqual(footer['paragraphs'].count('本内容由AI生成，仅供参考。'), 1)
        self.assertEqual(self.source.read_bytes(), _source_table())

    def test_business_default_page_numbering_allows_cli_keyed_fill(self):
        scripts = Path(__file__).resolve().parents[1]
        question_id = 'wps-business-default-fill-test'
        environment = os.environ.copy()
        environment['ROUTER_CONFIG_VARIABLES'] = json.dumps({
            'commonParam': [{'name': 'questionId', 'value': question_id}],
        })
        source_spec = {
            'theme': 'business',
            'page_numbering': True,
            'footer_text': '业务自定义页脚',
            'blocks': [{
                'type': 'table', 'header_rows': [0, 1], 'repeat_header': False,
                'col_widths': [80, 80, 100, 100],
                'rows': [
                    ['地区', '年度', '余额', '同比'],
                    ['', '', '2025年', '2024年'],
                    ['华东', '2025', '原余额', '原同比'],
                    ['华南', '2025', '原余额', '原同比'],
                ],
            }],
        }

        with tempfile.TemporaryDirectory(prefix='wps-business-default-fill-') as temporary:
            root = Path(temporary)
            source_name = 'source.wps'
            output_name = 'filled.wps'
            digest = _write_result(root, self.records)
            create = subprocess.run(
                [sys.executable, '-I', '-S', '-B', str(scripts / 'run_wps_task.py'),
                 'create', source_name, '--ai-notice', '--verbose'],
                cwd=root, env=environment,
                input=json.dumps(source_spec, ensure_ascii=False),
                text=True, encoding='utf-8', capture_output=True, timeout=30, check=False,
            )
            self.assertEqual(create.returncode, 0, create.stderr + create.stdout)
            create_receipt = json.loads(create.stdout)
            self.assertEqual(create_receipt['status'], 'success')
            self.assertEqual(create_receipt['readback_status'], 'ok')
            self.assertFalse(create_receipt['partial'])
            self.assertTrue(create_receipt['ai_notice_verified'])
            self.assertEqual(create_receipt['delivery']['archive_status'], 'success')
            self.assertTrue(create_receipt['delivery']['archive_verified'])

            source = root / source_name
            source_bytes = source.read_bytes()
            source_read = read_bytes(source_bytes, reading_mode='standard', include_related=True)
            self.assertEqual(source_read['status'], 'partial')
            self.assertIn(b'\\fldinst PAGE', source_bytes)
            notice = '本内容由AI生成，仅供参考。'
            self.assertNotIn(notice, source_read['text'])
            source_footer, = [story for story in source_read['related_stories'] if story['type'] == 'footer']
            self.assertIn('业务自定义页脚', source_footer['text'])
            self.assertEqual(source_footer['paragraphs'].count(notice), 1)

            edit = subprocess.run(
                [sys.executable, '-I', '-S', '-B', str(scripts / 'run_wps_edit.py'),
                 'batch', source_name, output_name, '--theme', 'business',
                 '--ai-notice', '--verbose'],
                cwd=root, env=environment,
                input=json.dumps({'operations': [_fill_spec(digest)]}, ensure_ascii=False),
                text=True, encoding='utf-8', capture_output=True, timeout=30, check=False,
            )
            self.assertEqual(edit.returncode, 0, edit.stderr + edit.stdout)
            edit_receipt = json.loads(edit.stdout)
            self.assertEqual(edit_receipt['status'], 'success')
            self.assertEqual(edit_receipt['readback_status'], 'ok')
            self.assertFalse(edit_receipt['partial'])
            self.assertFalse(edit_receipt['lossy_reflow_authorized'])
            self.assertTrue(edit_receipt['ai_notice_verified'])
            self.assertEqual(edit_receipt['delivery']['archive_status'], 'success')
            self.assertTrue(edit_receipt['delivery']['archive_verified'])

            output = root / output_name
            output_bytes = output.read_bytes()
            output_read = read_bytes(output_bytes, reading_mode='standard', include_related=True)
            self.assertEqual(output_read['status'], 'partial')
            self.assertIn(b'\\fldinst PAGE', output_bytes)
            output_footer, = [story for story in output_read['related_stories'] if story['type'] == 'footer']
            self.assertEqual(output_footer['paragraphs'].count(notice), 1)
            self.assertIn('业务自定义页脚', output_footer['text'])
            from wps_ai_notice import verified_footer_groups
            self.assertEqual(
                [(group['destination'], group['raw']) for group in verified_footer_groups(source_bytes)],
                [(group['destination'], group['raw']) for group in verified_footer_groups(output_bytes)],
            )
            rows = [[cell['text'] for cell in row] for row in output_read['tables'][0]['rows']]
            self.assertEqual(rows[2][2:], ['0.00', ''])
            self.assertEqual(rows[3][2:], ['', '3'])
            self.assertNotIn(notice, output_read['text'])
            self.assertEqual(source.read_bytes(), source_bytes)
            self.assertEqual(
                {path.name for path in root.iterdir()},
                {'source.wps', 'filled.wps', 'calculation.json', 'output'},
            )
            self.assertEqual({path.name for path in root.glob('*.json')}, {'calculation.json'})
            archived = root / 'output' / question_id
            self.assertEqual((archived / source_name).read_bytes(), source_bytes)
            self.assertEqual((archived / output_name).read_bytes(), output_bytes)

    def test_explicit_business_page_field_keeps_footer_and_partial_reflow_rejection(self):
        with tempfile.TemporaryDirectory(prefix='wps-business-page-field-') as temporary:
            root = Path(temporary)
            source = root / 'source.wps'
            target = root / 'edited.wps'
            footer = '业务自定义页脚'
            task_api(create_document, {
                'theme': 'business', 'page_numbering': True, 'footer': footer,
                'blocks': [{'type': 'paragraph', 'text': '正文'}],
            }, source)

            original = source.read_bytes()
            self.assertIn(b'\\fldinst PAGE', original)
            saved = read_bytes(original, reading_mode='standard', include_related=True)
            self.assertEqual(saved['status'], 'partial')
            self.assertTrue(any(footer in story['text'] for story in saved['related_stories']))
            with self.assertRaisesRegex(ValueError, 'Partial input cannot be safely reflow-edited'):
                task_api(execute_edit_task, source, target, [], theme='business')
            self.assertFalse(target.exists())
            self.assertEqual(source.read_bytes(), original)

    def test_active_footer_variants_and_modes_survive_marked_reflow(self):
        from wps_ai_notice import ensure_rtf_notice, verified_footer_groups, verify_notice

        with tempfile.TemporaryDirectory(prefix='wps-footer-modes-') as temporary:
            root = Path(temporary)
            source = root / 'source.wps'
            target = root / 'edited.wps'
            document = build_document_from_spec({
                'theme': 'business', 'footer_text': '页脚文字', 'page_numbering': True,
                'blocks': [{'type': 'paragraph', 'text': 'Original body'}],
            })
            document.titlepg = True
            document.facingp = True
            ensure_rtf_notice(document)
            ensure_rtf_notice(document)
            source_bytes = document.render().encode('ascii')
            verify_notice(source_bytes)
            source_groups = verified_footer_groups(source_bytes)
            self.assertEqual([group['destination'] for group in source_groups],
                             ['footer', 'footerf', 'footerl', 'footerr'])
            self.assertTrue(all(group['titlepg'] and group['facingp'] for group in source_groups))

            missing_first = source_bytes.replace(
                next(group['raw'] for group in source_groups if group['destination'] == 'footerf'), b'', 1)
            with self.assertRaisesRegex(ValueError, 'missing an active default or mode-specific footer'):
                verify_notice(missing_first)

            source.write_bytes(source_bytes)
            environment = {'ROUTER_CONFIG_VARIABLES': json.dumps({
                'commonParam': [{'name': 'questionId', 'value': 'wps-footer-modes-test'}],
            })}
            with patch.dict(os.environ, environment):
                receipt = task_api(execute_edit_task, source, target, [], theme='business', ai_notice=True)
            self.assertEqual(receipt['status'], 'success')
            self.assertTrue(receipt['ai_notice_verified'])
            edited = target.read_bytes()
            self.assertIn(b'\\titlepg', edited)
            self.assertIn(b'\\facingp', edited)
            self.assertIn(b'\\fldinst PAGE', edited)
            self.assertEqual([(group['destination'], group['raw']) for group in source_groups],
                             [(group['destination'], group['raw']) for group in verified_footer_groups(edited)])

    def test_invalid_keyed_fill_fails_before_output_publication(self):
        parsed = read_bytes(self.source.read_bytes(), reading_mode='standard')
        missing_metric = [
            (['华东', '2025', '贷款余额'], {'balance': {'raw': 1, 'display': '1'}}),
            (['华南', '2025', '贷款余额'], {'balance': {'raw': 2, 'display': '2'}}),
        ]
        digest = _write_result(self.directory, missing_metric)
        target = self.directory / 'should_not_publish.rtf'
        with self.assertRaisesRegex(ValueError, 'Missing calculation metric'):
            task_api(execute_edit_task, self.source, target, [_fill_spec(digest)])
        self.assertFalse(target.exists())
        self.assertEqual(self.source.read_bytes(), _source_table())

    def test_fill_planning_ignores_records_outside_fixed_scope(self):
        parsed = read_bytes(self.source.read_bytes(), reading_mode='standard')
        _, tables = load_wps_to_blocks(self.source, parsed)
        # load_result intentionally resolves only a bare filename in task cwd.
        original_directory = Path.cwd()
        try:
            os.chdir(self.directory)
            updates = plan_fill_table_by_key(parsed, tables, _fill_spec(self.sha256))
        finally:
            os.chdir(original_directory)
        self.assertEqual(len(updates), 4)
        self.assertEqual([update['text'] for update in updates], ['0.00', '', '', '3'])

    def test_fill_ignores_merge_metadata_without_valid_integer_rectangles(self):
        parsed = read_bytes(self.source.read_bytes(), reading_mode='standard')
        _, tables = load_wps_to_blocks(self.source, parsed)
        original_directory = Path.cwd()
        try:
            os.chdir(self.directory)
            for merges in (None, {'nested': []}, [None, [0, 0, 2], [False, 0, 3, 0], [0, 0, '3', 0]]):
                with self.subTest(merges=merges):
                    parsed['tables'][0]['merges'] = merges
                    updates = plan_fill_table_by_key(parsed, tables, _fill_spec(self.sha256))
                    self.assertEqual([update['text'] for update in updates], ['0.00', '', '', '3'])
        finally:
            os.chdir(original_directory)


class RtfTableFidelityTests(unittest.TestCase):
    def test_reflow_does_not_add_an_unmarked_header(self):
        with tempfile.TemporaryDirectory() as temporary:
            source, output = Path(temporary) / 'plain.rtf', Path(temporary) / 'edited.rtf'
            source.write_bytes(br'{\rtf1\ansi intro\par\trowd\cellx1000\intbl A\cell\row}')
            task_api(execute_edit_task, source, output, [
                {'operation': 'replace_paragraph', 'index': 1, 'text': 'changed'},
            ], theme='general')
            raw = output.read_bytes()
            self.assertNotIn(br'\trhdr', raw)
            self.assertNotIn(br'\clcbpat', raw)
            table = read_bytes(raw, reading_mode='standard')['tables'][0]
            self.assertEqual(table['rows'][0][0]['text'], 'A')

    def test_reflow_keeps_custom_palette_cell_alignment_shading_bold_and_size(self):
        source_doc = build_document_from_spec({
            'theme': 'general', 'page_numbering': False,
            'color_table': [[12, 34, 56], [200, 210, 220]],
            'blocks': [
                {'type': 'paragraph', 'runs': [{'text': '正文', 'color_idx': 1}]},
                {'type': 'table', 'header': False, 'col_widths': [100, 120], 'rows': [['旧值', '单元格']],
                 'cell_styles': [[
                     {'bg_color_idx': 2, 'paragraphs': [{'align': 'right', 'runs': [
                         {'text': '旧值', 'bold': True, 'size_pt': 11.5, 'color_idx': 1},
                     ]}]},
                     {'paragraphs': [{'align': 'center', 'runs': [
                         {'text': '单元格', 'bold': False, 'size_pt': 8.0},
                     ]}]},
                 ]]},
            ],
        })
        with tempfile.TemporaryDirectory() as temporary:
            source, output = Path(temporary) / 'source.rtf', Path(temporary) / 'edited.rtf'
            source.write_bytes(source_doc.render().encode('ascii'))
            task_api(execute_edit_task, source, output, [
                {'operation': 'replace_text', 'find': '旧值', 'replace': '新值'},
            ])
            parsed = read_bytes(output.read_bytes(), reading_mode='standard')
            table = parsed['tables'][0]
            self.assertEqual(table['cell_boundaries_twips'], [2000, 4400])
            first = table['cell_formats'][0][0]
            self.assertEqual(first['bg_color_idx'], 8)
            paragraph = first['paragraphs'][0]
            self.assertEqual(paragraph['alignment'], 'qr')
            self.assertEqual(paragraph['runs'], [{
                'text': '新值', 'bold': True, 'size_pt': 11.5, 'color_idx': 7,
            }])
            rebuilt_palette = parsed['color_table']
            self.assertEqual(rebuilt_palette[:len(DEFAULT_COLOR_TABLE)], DEFAULT_COLOR_TABLE)
            self.assertEqual(rebuilt_palette[6:8], [(12, 34, 56), (200, 210, 220)])
            self.assertIn(r'\cf7', output.read_text(encoding='ascii'))
            self.assertEqual(source.read_bytes(), source_doc.render().encode('ascii'))


class TestOrderedTableReflow(unittest.TestCase):
    def setUp(self):
        task = tempfile.TemporaryDirectory()
        self.addCleanup(task.cleanup)
        self.directory = Path(task.name)

    def run_batch(self, source, operations):
        script = Path(__file__).resolve().parents[1] / 'run_wps_edit.py'
        return run_task_cli(
            [sys.executable, '-I', '-S', '-B', str(script), 'batch', str(source), 'output.rtf'],
            input=json.dumps(operations), capture_output=True, text=True,
        )

    def fill_spec(self, headers):
        result = {'schema_version': 'tabular_compute_result_v1', 'status': 'ok',
                  'key_fields': ['code'], 'by_key': {encode_key(['002']): {
                      'values': {'amount': {'raw': '12', 'display': '12.00'}}}}}
        raw = json.dumps(result).encode('utf-8')
        (self.directory / 'values.json').write_bytes(raw)
        return {'type': 'fill_table_by_key', 'table_index': 0, 'header_rows': [0],
                'row_key_columns': {'code': ['Code']},
                'columns': [{'header': header, 'metric': 'amount', 'use': use} for header, use in headers],
                'result_file': 'values.json', 'expected_result_sha256': hashlib.sha256(raw).hexdigest()}

    def test_ooxml_body_order_and_actual_cells_survive_reflow(self):
        def paragraph(text):
            return f'<w:p><w:r><w:t>{text}</w:t></w:r></w:p>'
        def table_row(values):
            return '<w:tr>' + ''.join(f'<w:tc>{paragraph(value)}</w:tc>' for value in values) + '</w:tr>'
        table = ('<w:tbl><w:tblGrid><w:gridCol/><w:gridCol/></w:tblGrid>'
                 + table_row(('Code', 'Amount')) + table_row(('002', 'old')) + '</w:tbl>')
        source = self.directory / 'source.wps'
        source.write_bytes(word_package(paragraph('before') + table + paragraph('after')))
        output = self.directory / 'output.rtf'
        task_api(execute_edit_task, source, output, [self.fill_spec([(['Amount'], 'display')])])
        parsed = read_bytes(output.read_bytes(), reading_mode='standard')
        self.assertEqual([block['type'] for block in parsed['blocks']], ['paragraph', 'table', 'paragraph'])
        self.assertEqual([item['text'] for item in parsed['paragraphs']], ['before', 'after'])
        self.assertEqual([[cell['text'] for cell in row] for row in parsed['tables'][0]['rows']],
                         [['Code', 'Amount'], ['002', '12.00']])
        unsafe = self.directory / 'unsafe.wps'
        unsafe.write_bytes(word_package(table.replace('<w:tblGrid><w:gridCol/><w:gridCol/></w:tblGrid>', '')))
        blocked = self.directory / 'blocked.rtf'
        with self.assertRaisesRegex(ValueError, 'OOXML table layout'):
            task_api(execute_edit_task, unsafe, blocked, [], allow_lossy_reflow=True)
        self.assertFalse(blocked.exists())

    def test_fill_observes_prior_header_and_key_edits_and_reuses_metric(self):
        source = self.directory / 'source.rtf'
        source.write_bytes(br'{\rtf1\ansi\trowd\trhdr\cellx1000\cellx2000\cellx3000\intbl Code\cell Amount\cell Raw\cell\row'
                           br'\trowd\cellx1000\cellx2000\cellx3000\intbl 001\cell old\cell old\cell\row}')
        fill = self.fill_spec([(['Total'], 'display'), (['Raw'], 'raw')])
        output = self.directory / 'output.rtf'
        operations = [{'type': 'replace_text', 'find': old, 'replace': new}
                      for old, new in [('001', '002'), ('Amount', 'Total')]]
        task_api(execute_edit_task, source, output, [*operations, fill])
        parsed = read_bytes(output.read_bytes(), reading_mode='standard')
        self.assertEqual([cell['text'] for cell in parsed['tables'][0]['rows'][1]], ['002', '12.00', '12'])
        with self.assertRaisesRegex(ValueError, "Unknown keyed-fill operation fields: \\['hedaer'\\]"):
            task_api(execute_edit_task, source, self.directory / 'wrong.rtf', [*operations, {**fill, 'hedaer': True}])
        self.assertFalse((self.directory / 'wrong.rtf').exists())

    def test_keyed_fill_diagnostics_locate_fields_without_echoing_values(self):
        source = self.directory / 'source.rtf'
        source.write_bytes(br'{\rtf1\ansi\trowd\cellx1000\cellx2000\intbl Code\cell Amount\cell\row'
                           br'\trowd\cellx1000\cellx2000\intbl 002\cell old\cell\row}')
        fill = self.fill_spec([(['Amount'], 'display')])
        sensitive = '/private/host/客户原始数据'
        unknown_fields = {f'unknown_{index:02}': True for index in range(12)}
        for patch, expected in (
            ({'unexpected': sensitive, sensitive: True, **unknown_fields}, ('Unknown keyed-fill', '6 more')),
            ({'op': sensitive}, ('Conflicting keyed-fill operation fields', "'op'")),
            ({'row_key_columns': {'other': ['Code'], sensitive: ['Code']}},
             ("missing=['code']", 'extra=[', "'other'")),
            ({'columns': [{'header': [sensitive], 'metric': 'amount', 'use': 'display'}]},
             ('columns[0].header is missing at table_index 0', 'read_wps.py --tables-only --table-index 0', '0-based header_rows')),
        ):
            with self.subTest(expected=expected):
                output = self.directory / 'wrong.rtf'
                with self.assertRaises(ValueError) as caught:
                    task_api(execute_edit_task, source, output, [{**fill, **patch}])
                message = str(caught.exception)
                for text in expected:
                    self.assertIn(text, message)
                self.assertNotIn(sensitive, message)
                self.assertNotIn('unknown_11', message)
                self.assertFalse(output.exists())

    def test_handoff_diagnostics_split_schema_partial_and_other_status(self):
        source = self.directory / 'source.rtf'
        source.write_bytes(br'{\rtf1\ansi\trowd\cellx1000\cellx2000\intbl Code\cell Amount\cell\row'
                           br'\trowd\cellx1000\cellx2000\intbl 002\cell old\cell\row}')
        fill = self.fill_spec([(['Amount'], 'display')])
        path = self.directory / 'values.json'
        complete = json.loads(path.read_bytes())
        sensitive = '/private/host/客户业务原文'
        for patch, expected in (
            ({'schema_version': sensitive}, 'schema_version=tabular_compute_result_v1'),
            ({'status': 'partial'}, 'Check sources and unavailable'),
            ({'partial': True}, 'Stop automatic fill and publication'),
            ({'status': 'error'}, "status is 'error'"),
            ({'status': sensitive}, 'status is <unrecognized>'),
            ({'partial': 'false'}, 'partial must be false'),
        ):
            with self.subTest(expected=expected):
                raw = json.dumps({**complete, **patch, 'sources': {'raw_value': sensitive}}).encode('utf-8')
                path.write_bytes(raw)
                result = self.run_batch(source, [{**fill, 'expected_result_sha256': hashlib.sha256(raw).hexdigest()}])
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn(expected, json.loads(result.stderr)['error'])
                self.assertNotIn(sensitive, result.stdout + result.stderr)
                self.assertNotIn(str(self.directory), result.stdout + result.stderr)
                self.assertNotIn('Traceback', result.stdout + result.stderr)
                self.assertFalse((self.directory / 'output.rtf').exists())

    def test_batch_type_alias_updates_text_paragraph_order_and_cell(self):
        source = self.directory / 'source.rtf'
        source.write_bytes(br'{\rtf1\ansi\b intro\b0\par\trowd\cellx1000\cellx2000\intbl A\cell B\cell\row'
                           br'\pard tail\par}')
        run = self.run_batch(source, [
            {'type': 'replace_text', 'find': 'intro', 'replace': 'updated'},
            {'type': 'delete_paragraph', 'index': 2},
            {'type': 'update_cell', 'row': '0', 'col': '1', 'text': 'new'},
        ])
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        output = self.directory / 'output.rtf'
        parsed = read_bytes(output.read_bytes(), reading_mode='standard')
        self.assertEqual([item['text'] for item in parsed['paragraphs']], ['updated'])
        self.assertEqual([cell['text'] for cell in parsed['tables'][0]['rows'][0]], ['A', 'new'])

    def test_invalid_operations_and_coordinate_types_are_rejected(self):
        for operations in (123, None, {}, ()):
            with self.subTest(operations=operations):
                with self.assertRaisesRegex(ValueError, '^Edit operations must be a list$'):
                    execute_edit_task(Path('source.rtf'), Path('output.rtf'), operations)
        for field in ('row', 'col'):
            for value in (True, False, 1.0, 1.9):
                with self.subTest(field=field, value=value):
                    with self.assertRaisesRegex(ValueError, 'Cell coordinates must be integers'):
                        edit_cell_coordinates({field: value})
        self.assertEqual(edit_cell_coordinates({}), (0, 0))
        self.assertEqual(edit_cell_coordinates({'row': '2', 'col': 3}), (2, 3))

    def test_batch_rejects_nonobjects_and_duplicate_normalized_coordinates(self):
        source = self.directory / 'source.rtf'
        source.write_bytes(TABLE_RTF)
        text_coordinates = {'type': 'update_cell', 'row': '0', 'col': '0', 'text': 'first'}
        for operations, diagnostic in (
                ([None], 'Each edit operation must be an object'),
                ([text_coordinates, {'op': 'update_cell', 'row': 0, 'col': 0, 'text': 'second'}], 'same table cell'),
                ([{'operation': 'update_cell', 'text': 'second'}, text_coordinates], 'same table cell')):
            with self.subTest(operations=operations):
                run = self.run_batch(source, operations)
                self.assertEqual(run.returncode, 1, run.stderr + run.stdout)
                self.assertIn(diagnostic, json.loads(run.stderr)['error'])
                self.assertFalse((self.directory / 'output.rtf').exists())
        with self.assertRaisesRegex(ValueError, 'Each edit operation must be an object'):
            apply_edit_operations([], [], [None])
        self.assertEqual(source.read_bytes(), TABLE_RTF)

    def test_keyed_fill_requires_every_explicit_repeating_header_row(self):
        source = self.directory / 'source.rtf'
        source.write_bytes(br'{\rtf1\ansi\trowd\trhdr\cellx1000\cellx2000\intbl Code\cell Amount\cell\row'
                           br'\trowd\trhdr\cellx1000\cellx2000\intbl\cell Total\cell\row'
                           br'\trowd\cellx1000\cellx2000\intbl 002\cell old\cell\row}')
        fill = self.fill_spec([(['Amount', 'Total'], 'display')])
        output = self.directory / 'output.rtf'
        with self.assertRaisesRegex(ValueError, 'header_rows must include every repeating header row'):
            task_api(execute_edit_task, source, output, [fill])
        self.assertFalse(output.exists())
        fill['header_rows'] = [0, 1]
        task_api(execute_edit_task, source, output, [fill])
        parsed = read_bytes(output.read_bytes(), reading_mode='standard')
        self.assertEqual(parsed['tables'][0]['header_rows'], [0, 1])
        self.assertEqual(parsed['tables'][0]['rows'][2][1]['text'], '12.00')

    def test_real_vertical_header_uses_one_anchor_and_rejects_crossing(self):
        source = self.directory / 'source.rtf'
        source.write_bytes(br'{\rtf1\ansi\trowd\trhdr\clvmgf\cellx1000\cellx2000\intbl Code\cell Amount\cell\row'
                           br'\trowd\clvmrg\cellx1000\cellx2000\intbl\cell Total\cell\row'
                           br'\trowd\cellx1000\cellx2000\intbl 002\cell old\cell\row}')
        fill = self.fill_spec([(['Amount', 'Total'], 'display')])
        output = self.directory / 'output.rtf'
        with self.assertRaisesRegex(ValueError, 'crosses the header and data boundary'):
            task_api(execute_edit_task, source, output, [fill])
        self.assertFalse(output.exists())
        fill['header_rows'] = [0, 1]
        task_api(execute_edit_task, source, output, [fill])
        parsed = read_bytes(output.read_bytes(), reading_mode='standard')
        self.assertEqual(parsed['tables'][0]['merges'], [[0, 0, 1, 0]])
        self.assertEqual(parsed['tables'][0]['rows'][2][1]['text'], '12.00')


if __name__ == '__main__':
    unittest.main()
