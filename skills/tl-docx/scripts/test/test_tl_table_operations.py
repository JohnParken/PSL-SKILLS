"""Bounded table reading, keyed fills and template row insertion contracts."""

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.oxml import serialize_part_xml
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import tl_docx
import tl_edit
import tl_table_edit
from tabular_result_input import encode_key
from tl_package import Package
from tl_read_tables import enrich_tables, tables_only_projection
from tl_read import report


def package_for(document):
    """Serialize a synthetic document into the bounded package reader."""
    output = BytesIO()
    document.save(output)
    return Package(output.getvalue())


def table_document():
    """Build two top-level tables, one with a nested table and merged header."""
    document = Document()
    first = document.add_table(rows=2, cols=2)
    first.cell(0, 0).merge(first.cell(0, 1)).text = 'Combined'
    first.cell(1, 0).text = 'Nested parent'
    first.cell(1, 0).add_table(rows=1, cols=1).cell(0, 0).text = 'Nested child'
    first.cell(1, 1).text = 'Value'
    second = document.add_table(rows=2, cols=1)
    second.cell(0, 0).text = 'Second header'
    second.cell(1, 0).text = 'Second value'
    return document


def result_data(*, missing_metric=False, blank_display=False):
    """Return a complete handoff using stable typed JSON keys."""
    rows = {
        encode_key(['2026', 'A']): {'values': {'revenue': {'raw': 1000, 'display': '1,000.00'},
                                                   'profit': {'raw': 12, 'display': None if blank_display else '12.00'}}},
        encode_key(['2026', 'B']): {'values': {'profit': {'raw': 20, 'display': '20.00'}}},
    }
    if not missing_metric:
        rows[encode_key(['2026', 'B'])]['values']['revenue'] = {'raw': 2000, 'display': '2,000.00'}
    return {'schema_version': 'tabular_compute_result_v1', 'status': 'ok',
            'key_fields': ['year', 'unit'], 'by_key': rows}


def fill_document():
    """Make a two-level merged header and styled data target cells."""
    document = Document()
    table = document.add_table(rows=4, cols=3)
    table.cell(0, 1).merge(table.cell(0, 2)).text = '本期'
    table.cell(0, 0).text = '编号'
    table.cell(1, 0).text = ''
    table.cell(1, 1).text = '收入'
    table.cell(1, 2).text = '利润'
    for row, key in ((2, 'A'), (3, 'B')):
        table.cell(row, 0).text = key
        table.cell(row, 1).text = '旧值'
        table.cell(row, 2).text = '旧利润'
    target = table.cell(2, 1)
    target.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    target.paragraphs[0].runs[0].bold = True
    target.add_paragraph('second paragraph')
    return document


def fill_operation(**changes):
    """Address calculation fields by explicit multi-row header paths."""
    operation = {
        'type': 'fill_table_by_key', 'table_index': 0, 'header_rows': [0, 1],
        'row_key_columns': {'unit': ['编号']}, 'fixed_key_values': {'year': '2026'},
        'columns': [{'header': ['本期', '收入'], 'metric': 'revenue', 'use': 'display'},
                    {'header': ['本期', '利润'], 'metric': 'profit', 'use': 'display'}],
        'result_file': 'calculation.json', 'expected_result_sha256': '0' * 64,
    }
    operation.update(changes)
    return operation


class TableReadTests(unittest.TestCase):
    """The dedicated preview must match editor indexing and preserve merge geometry."""

    def test_top_level_indexes_exclude_nested_tables_and_match_editor(self):
        document = table_document()
        package = package_for(document)
        records, issues, _ = report(package)
        enriched = deepcopy(records)
        issues += enrich_tables(package, enriched, {})
        all_tables, all_issues, coverage = tables_only_projection(package, enriched, issues)
        self.assertEqual(2, len(document.tables))
        self.assertEqual([0, 1], [item['table_index'] for item in all_tables])
        self.assertEqual([1], [item['table_index'] for item in all_tables[1:]])
        first_header = all_tables[0]['rows'][0]['cells'][0]
        self.assertEqual((0, 0, 2), (first_header['cell_index'], first_header['grid_column'],
                                     first_header['grid_column_span']))
        self.assertEqual(2, coverage['tables']['selected_count'])
        selected, selected_issues, selected_coverage = tables_only_projection(package, enriched, issues, 1)
        self.assertEqual([1], [item['table_index'] for item in selected])
        self.assertEqual(1, selected_coverage['tables']['selected_count'])
        self.assertEqual([], selected_issues)
        self.assertEqual(len(all_issues), 0)
        args = tl_docx.arguments(['read', 'source.docx', '--tables-only', '--table-index', '0'])
        response = tl_docx.read_result(package, args)
        self.assertEqual('tables', response['view'])
        self.assertEqual([0], [item['table_index'] for item in response['records']])

    def test_full_table_rows_and_conservative_edit_hints(self):
        """A later row must be reachable and a rich cell must not suggest wholesale edits."""
        doc = Document()
        table = doc.add_table(rows=4, cols=3)
        table.cell(1, 0).merge(table.cell(1, 1)).text = 'merged'
        table.cell(2, 0).text = 'A'
        table.cell(2, 0).paragraphs[0].add_run('B')
        table.cell(3, 2).text = '编号0003' + '甲' * 150
        result = tl_docx.read_result(package_for(doc), tl_docx.arguments(['read', 'x.docx', '--tables-only']))
        rows = result['records'][0]['rows']
        self.assertEqual(len(rows), 4)
        self.assertEqual([], rows[1]['cells'][0]['supported_operations'])
        self.assertEqual(2, rows[2]['cells'][0]['run_count'])
        self.assertEqual([], rows[2]['cells'][0]['supported_operations'])
        last = rows[3]['cells'][2]
        self.assertEqual((1, 1, ['replace_cell_text']), (last['paragraph_count'], last['run_count'], last['supported_operations']))
        self.assertEqual(table.cell(3, 2).text, last['text'])
        self.assertEqual(0, result['table_rows_omitted'])

    def test_table_pages_preserve_all_physical_rows_and_wide_cells(self):
        """Resume a table by row, including columns beyond the old preview."""
        doc = Document()
        table = doc.add_table(rows=20, cols=18)
        for i, row in enumerate(table.rows):
            row.cells[-1].text = str(i)
        package = package_for(doc)
        args = ['--tables-only', '--table-index', '0', '--max-output-bytes', '8192']
        restored = []
        for _ in range(30):
            page = tl_docx.read_result(package, tl_docx.arguments(['read', 'x.docx', *args]))
            self.assertLessEqual(len(tl_docx.encode(page)), 8192)
            for rec in page['records']:
                if rec['type'] == 'table_row':
                    restored.append((rec['row_index'], rec['cells'][17]['text']))
            if not page['has_more']:
                break
            args = page['next_arguments']
        self.assertFalse(page['has_more'])
        self.assertEqual(restored, [(i, str(i)) for i in range(20)])

    def test_cli_bounds_and_legacy_view_options(self):
        args = tl_docx.arguments(['read', 'source.docx', '--tables-only', '--table-index', '1'])
        self.assertTrue(args.tables_only)
        with self.assertRaises(SystemExit):
            tl_docx.arguments(['read', 'source.docx', '--table-index', '0'])
        with self.assertRaises(SystemExit):
            tl_docx.arguments(['read', 'source.docx', '--tables-only', '--compact-json'])
        legacy = tl_docx.arguments(['read', 'source.docx'])
        result = tl_docx.read_result(package_for(table_document()), legacy)
        self.assertNotIn('tables_only', result.get('options', {}))
        self.assertNotIn('table_index', result.get('options', {}))

    def test_cli_table_only_continuation_preserves_flags_and_resumes(self):
        document = Document()
        table = document.add_table(rows=4, cols=16)
        for row in range(4):
            for column in range(16):
                table.cell(row, column).text = f'{row}-{column}-' + 'x' * 110
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            document.save(root / 'source.docx')

            def invoke(*arguments):
                return subprocess.run(
                    [sys.executable, '-I', '-B', str(SCRIPTS / 'tl_docx.py'), *arguments], cwd=root,
                    capture_output=True, timeout=30, check=False)

            completed = invoke('read', 'source.docx', '--tables-only', '--table-index', '0',
                               '--max-output-bytes', '4096')
            self.assertEqual(0, completed.returncode, completed.stderr.decode())
            page = json.loads(completed.stdout)
            self.assertTrue(page['has_more'])
            self.assertIn('--tables-only', page['next_arguments'])
            self.assertIn('--table-index=0', page['next_arguments'])
            page_count = 1
            while page['has_more']:
                completed = invoke('read', 'source.docx', *page['next_arguments'])
                self.assertEqual(0, completed.returncode, completed.stderr.decode())
                page = json.loads(completed.stdout)
                self.assertEqual('tables', page['view'])
                page_count += 1
                self.assertLessEqual(page_count, 40, 'table-only continuation did not finish')
            self.assertGreater(page_count, 1)


class KeyedTableFillTests(unittest.TestCase):
    def test_fill_structure_errors_locate_cell_without_exposing_text(self):
        sensitive = '/private/host/客户原始文本'
        for tag, expected in (('w:hyperlink', 'hyperlinks'), ('w:fldSimple', 'fields'),
                              ('w:ins', 'revisions'), ('w:tbl', 'nested')):
            with self.subTest(tag=tag):
                document = fill_document()
                cell = document.tables[0].cell(2, 1)
                cell.text = sensitive
                child = OxmlElement(tag)
                if tag == 'w:tbl':
                    cell._tc.append(child)
                else:
                    paragraph = cell.paragraphs[0]._p
                    if tag == 'w:ins':
                        paragraph.find(qn('w:r')).append(child)
                    else:
                        paragraph.append(child)
                with self.assertRaises(ValueError) as caught:
                    tl_table_edit.fill_table_by_key(document, fill_operation())
                message = str(caught.exception)
                self.assertIn(expected, message)
                self.assertIn('table_index 0, row 2, col 1', message)
                self.assertIn('Stop automatic editing', message)
                self.assertNotIn(sensitive, message)
        document = fill_document()
        target = document.tables[0].cell(2, 1)
        target.merge(document.tables[0].cell(2, 2)).text = sensitive
        with self.assertRaisesRegex(ValueError, 'merged data cells.*table_index 0, row 2, col 1') as caught:
            tl_table_edit.fill_table_by_key(document, fill_operation())
        self.assertNotIn(sensitive, str(caught.exception))

    """Keyed fills use exact matching and preserve the first paragraph/run style."""

    def write_result(self, directory, **changes):
        result = result_data(**changes)
        raw = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        path = Path(directory) / 'calculation.json'
        path.write_bytes(raw)
        return sha256(raw).hexdigest()

    def test_fill_matches_rows_preserves_first_styles_and_writes_explicit_blank(self):
        package = package_for(fill_document())
        operation = fill_operation()
        with tempfile.TemporaryDirectory() as directory:
            old_cwd = os.getcwd()
            try:
                os.chdir(directory)
                operation['expected_result_sha256'] = self.write_result(directory, blank_display=True)
                data, receipt = tl_edit.edit_document(package, {'operations': [operation]}, None)
            finally:
                os.chdir(old_cwd)
        edited = Package(data)
        table = edited.document().tables[0]
        self.assertEqual('1,000.00', table.cell(2, 1).text)
        self.assertEqual('', table.cell(2, 2).text)
        self.assertEqual(1, len(table.cell(2, 1).paragraphs))
        self.assertEqual(WD_ALIGN_PARAGRAPH.CENTER, table.cell(2, 1).paragraphs[0].alignment)
        self.assertTrue(table.cell(2, 1).paragraphs[0].runs[0].bold)
        self.assertEqual('2,000.00', table.cell(3, 1).text)
        self.assertEqual([package.main], receipt['changed_parts'])
        for name in package.names - {package.main}:
            self.assertEqual(package.read(name), edited.read(name))

    def test_duplicate_unmatched_or_ambiguous_keys_and_missing_metrics_reject(self):
        cases = []
        duplicate = fill_document()
        duplicate.tables[0].cell(3, 0).text = 'A'
        cases.append((package_for(duplicate), result_data(), 'duplicate'))
        cases.append((package_for(fill_document()), result_data(missing_metric=True), 'missing metric'))
        unmatched = result_data()
        unmatched['by_key'].pop(encode_key(['2026', 'B']))
        cases.append((package_for(fill_document()), unmatched, 'unmatched'))
        for package, result, label in cases:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as directory:
                operation = fill_operation()
                raw = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                Path(directory, 'calculation.json').write_bytes(raw)
                operation['expected_result_sha256'] = sha256(raw).hexdigest()
                old_cwd = os.getcwd()
                try:
                    os.chdir(directory)
                    with self.assertRaises(ValueError):
                        tl_edit.edit_document(package, {'operations': [operation]}, None)
                finally:
                    os.chdir(old_cwd)
        ambiguous = fill_document()
        ambiguous.tables[0].cell(1, 2).text = '收入'
        package = package_for(ambiguous)
        with tempfile.TemporaryDirectory() as directory:
            operation = fill_operation()
            raw = json.dumps(result_data(), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            Path(directory, 'calculation.json').write_bytes(raw)
            operation['expected_result_sha256'] = sha256(raw).hexdigest()
            old_cwd = os.getcwd()
            try:
                os.chdir(directory)
                with self.assertRaisesRegex(ValueError, 'ambiguous'):
                    tl_edit.edit_document(package, {'operations': [operation]}, None)
            finally:
                os.chdir(old_cwd)

    def test_fill_guard_rejects_unrelated_cell_mutation(self):
        package = package_for(fill_document())
        original = tl_table_edit._fill_table_cell

        def corrupt(cell, table, value):
            original(cell, table, value)
            table.cell(3, 0).text = 'unrequested'

        with tempfile.TemporaryDirectory() as directory:
            operation = fill_operation()
            raw = json.dumps(result_data(), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            Path(directory, 'calculation.json').write_bytes(raw)
            operation['expected_result_sha256'] = sha256(raw).hexdigest()
            old_cwd = os.getcwd()
            try:
                os.chdir(directory)
                with patch.object(tl_table_edit, '_fill_table_cell', side_effect=corrupt):
                    with self.assertRaises(ValueError):
                        tl_edit.edit_document(package, {'operations': [operation]}, None)
            finally:
                os.chdir(old_cwd)

    def test_fill_cli_keeps_ai_notice_publication_and_archive_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source.docx'
            fill_document().save(source)
            original = source.read_bytes()
            operation = fill_operation()
            operation['expected_result_sha256'] = self.write_result(directory)
            payload = {'operations': [operation]}
            environment = dict(os.environ)
            environment['ROUTER_CONFIG_VARIABLES'] = json.dumps(
                {'commonParam': [{'name': 'questionId', 'value': 'table-fill-lifecycle'}]})
            completed = subprocess.run(
                [sys.executable, '-I', '-B', str(SCRIPTS / 'tl_docx.py'), 'edit', 'source.docx',
                 'filled.docx', '--exact-name', '--ai-notice'],
                cwd=root, env=environment, input=json.dumps(payload, ensure_ascii=False),
                encoding='utf-8', capture_output=True, timeout=30, check=False)
            self.assertEqual(0, completed.returncode, completed.stderr + completed.stdout)
            receipt = json.loads(completed.stdout)
            output = root / 'filled.docx'
            archived = root / 'output' / 'table-fill-lifecycle' / 'filled.docx'
            self.assertTrue(receipt['ai_notice_verified'])
            self.assertTrue(receipt['archive_verified'])
            self.assertTrue(receipt['cleanup_complete'])
            self.assertEqual(original, source.read_bytes())
            self.assertEqual(output.read_bytes(), archived.read_bytes())
            result = Document(output)
            self.assertEqual('1,000.00', result.tables[0].cell(2, 1).text)
            self.assertEqual('本内容由AI生成，仅供参考。', result.sections[0].footer.paragraphs[-1].text)


class TemplateRowBatchTests(unittest.TestCase):
    def test_multi_paragraph_template_refuses_insert_and_delete_with_coordinates(self):
        sensitive = '/private/host/原始业务文本'
        for kind in ('insert_row', 'delete_row'):
            with self.subTest(kind=kind):
                document = Document()
                table = document.add_table(rows=3, cols=2)
                for row in table.rows:
                    for cell in row.cells:
                        cell.text = 'plain'
                table.cell(1, 1).add_paragraph(sensitive)
                operation = self.operation('after')
                if kind == 'delete_row':
                    operation = {key: value for key, value in operation.items() if key not in ('position', 'cells')}
                    operation['type'] = kind
                with self.assertRaisesRegex(ValueError, r'one ordinary paragraph.*table_index 0, row 1, col 1') as caught:
                    tl_edit.edit_row(document, operation)
                self.assertNotIn(sensitive, str(caught.exception))
                self.assertEqual(len(table.rows), 3)

    """Batch template inserts preserve order and constrain header merges to headers."""

    def operation(self, position, *, header_rows=None, rows=None, cells=None, row_index=1, expected_rows=3):
        operation = {'type': 'insert_row', 'table_index': 0, 'row_index': row_index,
                     'expected_rows': expected_rows, 'expected_text': ['template', 'old'], 'position': position}
        if rows is not None:
            operation['rows'] = rows
        else:
            operation['cells'] = cells or ['new', 'value']
        if header_rows is not None:
            operation['header_rows'] = header_rows
        return operation

    def fixture(self, merged_header=False, vertical_into_data=False):
        document = Document()
        table = document.add_table(rows=3, cols=2)
        table.cell(0, 0).text = 'header'
        table.cell(0, 1).text = 'value'
        table.cell(1, 0).text = 'template'
        table.cell(1, 1).text = 'old'
        table.cell(2, 0).text = 'last'
        table.cell(2, 1).text = 'value'
        if merged_header:
            table.cell(0, 0).merge(table.cell(0, 1)).text = 'merged header'
            table.cell(1, 0).text = 'template'
            table.cell(1, 1).text = 'old'
            table.cell(2, 0).text = 'last'
            table.cell(2, 1).text = 'value'
        if vertical_into_data:
            table.cell(0, 0).merge(table.cell(1, 0))
        return package_for(document)

    def insert(self, package, operation):
        data, _ = tl_edit.edit_document(package, {'operations': [operation]}, None)
        return Package(data).document().tables[0]

    def test_row_payloads_decode_only_whole_wrappers(self):
        """Leave adjacent examples and the original row intact."""
        rows = [['{"text":"001"}', "{'text': '甲'}"], ['text', '示例 {"text":"乙"}']]
        table = self.insert(self.fixture(), self.operation('after', rows=rows))
        self.assertEqual([[cell.text for cell in row.cells] for row in table.rows[1:4]],
                         [['template', 'old'], ['001', '甲'], rows[1]])

    def test_multirow_before_and_after_keep_payload_order(self):
        payload = [['first', 'one'], ['second', 'two']]
        for position, expected in (('before', ['header', 'first', 'second', 'template', 'last']),
                                   ('after', ['header', 'template', 'first', 'second', 'last'])):
            table = self.insert(self.fixture(), self.operation(position, rows=payload))
            self.assertEqual(expected, [row.cells[0].text for row in table.rows])

    def test_unmarked_merged_header_requires_explicit_prefix_and_keeps_merge(self):
        package = self.fixture(merged_header=True)
        with self.assertRaisesRegex(ValueError, 'header_rows'):
            self.insert(package, self.operation('after', rows=[['new', 'row']]))
        table = self.insert(package, self.operation('after', rows=[['new', 'row']], header_rows=[0]))
        self.assertEqual(4, len(table.rows))
        self.assertEqual('new', table.rows[2].cells[0].text)
        self.assertEqual('merged header', table.rows[0].cells[0].text)

    def test_batch_input_and_header_merge_boundaries_are_checked_before_write(self):
        malformed = self.operation('after', rows=[['first', 'ok'], ['second']], header_rows=[0])
        with self.assertRaises(ValueError):
            self.insert(self.fixture(merged_header=True), malformed)
        crossing = self.fixture(vertical_into_data=True)
        with self.assertRaises(ValueError):
            self.insert(crossing, self.operation('after', rows=[['new', 'row']], header_rows=[0]))

    def test_cloned_rows_drop_word_paragraph_ids_without_changing_template(self):
        package = self.fixture()
        root = deepcopy(package.xml(package.main))
        table = root.find('./' + qn('w:body') + '/' + qn('w:tbl'))
        paragraph = table.findall(qn('w:tr'))[1].findall(qn('w:tc'))[0].find(qn('w:p'))
        paragraph.set(qn('w14:paraId'), '12345678')
        paragraph.set(qn('w14:textId'), '87654321')
        package = Package(package.overlay({package.main: serialize_part_xml(root)}))
        data, _ = tl_edit.edit_document(
            package, {'operations': [self.operation('after', rows=[['first', 'one'], ['second', 'two']])]}, None)
        result_package = Package(data)
        source_paragraph = (package.xml(package.main).find('./' + qn('w:body') + '/' + qn('w:tbl'))
                            .findall(qn('w:tr'))[1].findall(qn('w:tc'))[0].find(qn('w:p')))
        self.assertEqual('12345678', source_paragraph.get(qn('w14:paraId')))
        self.assertEqual('87654321', source_paragraph.get(qn('w14:textId')))
        rows = result_package.xml(result_package.main).find('./' + qn('w:body') + '/' + qn('w:tbl')).findall(qn('w:tr'))
        for row in rows[2:4]:
            inserted = row.findall(qn('w:tc'))[0].find(qn('w:p'))
            self.assertIsNone(inserted.get(qn('w14:paraId')))
            self.assertIsNone(inserted.get(qn('w14:textId')))


if __name__ == '__main__':
    unittest.main()
