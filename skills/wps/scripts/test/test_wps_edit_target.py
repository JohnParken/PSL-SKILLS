"""Read-to-edit handoff for simple body tables."""
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from read_wps import read_bytes
from run_wps_edit import execute_edit_task
from run_wps_task import create_document
from test_task_cli_support import task_api
from wps_content_view import project_content
from wps_table_view import project_tables


class EditTargetTests(unittest.TestCase):
    """Exercise guarded operations without guessing displayed table ordinals."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name) / '台账.wps'
        self.output = self.source.with_name('副本.wps')
        blocks = [{'type': 'table', 'rows': [['编号', '结果'], ['0011', '待办']]},
                  {'type': 'paragraph', 'text': '第二批'},
                  {'type': 'table', 'rows': [['编号', '结果'], ['0021', '待办'], ['0022', '待办']]}]
        task_api(create_document, {'blocks': blocks}, self.source)
        self.data = self.source.read_bytes()
        self.parsed = read_bytes(self.data, reading_mode='content')
        self.tables = project_content(self.parsed)['tables']

    def test_second_table_and_batch(self):
        """Reuse unchanged physical positions and keep leading zeros."""
        rows = self.tables[1]['rows']
        view = project_tables(self.parsed, 1)['tables'][0]
        jobs = []
        for index in (1, 2):
            target = rows[index][1]['edit_target']
            self.assertEqual(target, view['rows'][index]['cells'][1]['edit_target'])
            self.assertEqual(target, dict(operation='update_cell', table_index=1, row=index, col=1, expected_text='待办'))
            jobs.append(dict(target, text=rows[index][0]['text']))
        task_api(execute_edit_task, self.source, self.output, jobs)
        result = read_bytes(self.output.read_bytes(), reading_mode='standard')['tables']
        self.assertEqual(result[0]['rows'][1][1]['text'], '待办')
        self.assertEqual([row[1]['text'] for row in result[1]['rows']], ['结果', '0021', '0022'])
        self.assertEqual(self.data, self.source.read_bytes())

    def test_invalid_or_stale_batch_never_publishes(self):
        """A mismatch on the second operation cannot publish the first edit."""
        first = dict(self.tables[0]['rows'][1][1]['edit_target'], text='完成')
        second = dict(self.tables[1]['rows'][1][1]['edit_target'], text='完成')
        missing = second.copy()
        del missing['row']
        for bad in (dict(second, expected_text='过期'), dict(second, expected_text=None),
                    dict(second, col=False), missing, dict(second, edit_target=first), first):
            with self.subTest(operation=bad), self.assertRaises(ValueError):
                task_api(execute_edit_task, self.source, self.output, [first, bad])
            self.assertFalse(self.output.exists())
            self.assertEqual(self.data, self.source.read_bytes())

    def test_unsafe_projections_have_no_target(self):
        """Exclude merged, partial, unknown and non-body tables."""
        for delta in ({'status': 'partial', 'partial': True}, {'current_view_available': False},
                      {'blocks': []}, {'format': 'unsupported'}):
            self.assertNotIn('edit_target', str(project_content({**self.parsed, **delta})))
        for delta in ({'merges': [{'row': 0, 'col': 0}]}, {'merge_geometry_status': 'unknown'}):
            result = deepcopy(self.parsed)
            result['tables'][0].update(delta)
            self.assertNotIn('edit_target', str(project_content(result)['tables'][0]))
        result = deepcopy(self.parsed)
        result['tables'][0]['rows'][0][0]['text'] = '字' * 129
        self.assertNotIn('edit_target', project_content(result)['tables'][0]['rows'][0][0])
        result['related_stories'] = [self.parsed]
        self.assertNotIn('edit_target', str(project_content(result)['related_content']))

    def test_body_order_controls_index(self):
        """Use canonical body order even when parser storage order differs."""
        result = deepcopy(self.parsed)
        result['blocks'].reverse()
        tables = project_content(result)['tables']
        self.assertEqual([table['rows'][0][0]['edit_target']['table_index'] for table in tables], [1, 0])

    def test_copy_replaces_pending_text_and_preserves_opinions(self):
        """Reproduce the three-record failure without supplying replacement strings."""
        source = self.source.with_name('整改.wps')
        opinions = ['已完成', '待补材料', '复核通过']
        rows = [['核定意见', '对外反馈']] + [[value, '待同步'] for value in opinions]
        task_api(create_document, {'blocks': [{'type': 'table', 'rows': rows}]}, source)
        before = source.read_bytes()
        jobs = [{'operation': 'copy_cell', 'source': {'table_index': 0, 'row': i, 'col': 0},
                 'target': {'table_index': 0, 'row': i, 'col': 1}, 'expected_text': '待同步'} for i in range(1, 4)]
        task_api(execute_edit_task, source, self.output, jobs)
        result = read_bytes(self.output.read_bytes(), reading_mode='standard')['tables'][0]['rows']
        self.assertEqual([[cell['text'] for cell in row] for row in result], [rows[0]] + [[value, value] for value in opinions])
        self.assertEqual(before, source.read_bytes())

    def test_copy_across_tables_uses_original_snapshot(self):
        """Later reads of an earlier target still see the pre-edit value."""
        first = self.tables[0]['rows'][1][0]['edit_target']
        second = self.tables[1]['rows'][1][0]['edit_target']
        jobs = [{'operation': 'copy_cell', 'source': first, 'target': second},
                {'operation': 'copy_cell', 'source': second, 'target': first}]
        task_api(execute_edit_task, self.source, self.output, jobs)
        result = read_bytes(self.output.read_bytes(), reading_mode='standard')['tables']
        self.assertEqual([table['rows'][1][0]['text'] for table in result], ['0021', '0011'])
        self.assertEqual(self.source.read_bytes(), self.data)

    def test_copy_rejects_invalid_or_conflicting_requests_atomically(self):
        """Never silently default missing coordinates or accept model-composed text."""
        source = self.tables[1]['rows'][1][0]['edit_target']
        target = self.tables[1]['rows'][1][1]['edit_target']
        first = {'operation': 'copy_cell', 'source': source, 'target': self.tables[0]['rows'][1][1]['edit_target']}
        job = {'operation': 'copy_cell', 'source': source, 'target': target}
        for bad in (dict(job, text='拼接'), dict(job, source=target), dict(job, source=None),
                    dict(job, source=dict(source, row=-1)), dict(job, target=dict(target, row=99)),
                    dict(job, source=dict(source, expected_text='变更')), dict(job, expected_text='过期'),
                    dict(job, target=dict(target, table_index=True)), dict(job, source=dict(source, col='0')),
                    dict(job, target={'table_index': 1, 'row': 1, 'col': 1}),
                    dict(job, target={'row': 1, 'col': 1}, expected_text='待办'),
                    dict(job, op='update_cell'), first, dict(first['target'], text='重复')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                task_api(execute_edit_task, self.source, self.output, [first, bad])
            self.assertFalse(self.output.exists())
            self.assertEqual(self.data, self.source.read_bytes())

    def test_copy_preserves_literal_text_and_refuses_blank_source(self):
        """Stored literal examples are data. Copying a blank must not erase an existing value."""
        source = self.source.with_name('示例.wps')
        literal = "{'text': '示例'}"
        rows = [['示例', '副本'], [literal, '待办'], ['', '保留']]
        task_api(create_document, {'blocks': [{'type': 'table', 'rows': rows}]}, source)
        view = project_content(read_bytes(source.read_bytes(), reading_mode='content'))['tables'][0]['rows']
        jobs = [{'operation': 'copy_cell', 'source': row[0]['edit_target'], 'target': row[1]['edit_target']} for row in view[1:]]
        with self.assertRaisesRegex(ValueError, 'nonempty'):
            task_api(execute_edit_task, source, self.output, jobs)
        self.assertFalse(self.output.exists())
        task_api(execute_edit_task, source, self.output, jobs[:1])
        stored = read_bytes(self.output.read_bytes(), reading_mode='standard')['tables'][0]['rows']
        self.assertEqual([cell['text'] for cell in stored[1]], [literal, literal])

    def test_nested_update_does_not_fall_back_to_header(self):
        """Use the model's nested coordinates and leave the first cell intact."""
        job = {'operation': 'update_cell', 'target': {'table_index': 1, 'row': 2, 'col': 1, 'expected_text': '待办'}, 'text': '已完成'}
        task_api(execute_edit_task, self.source, self.output, [job])
        result = read_bytes(self.output.read_bytes(), reading_mode='standard')['tables']
        self.assertEqual(result[0]['rows'][0][0]['text'], '编号')
        self.assertEqual(result[1]['rows'][2][1]['text'], '已完成')
        self.assertEqual(self.source.read_bytes(), self.data)

    def test_ambiguous_update_never_defaults_to_header(self):
        """Reject misspelled or incomplete destinations instead of guessing."""
        target = self.tables[0]['rows'][1][1]['edit_target']
        job = dict(operation='update_cell', target=target, text='已完成')
        for bad in (dict(job, row=0), dict(job, target={}), dict(job, target=None),
                    dict(job, target=dict(target, expected_text='过期')),
                    dict(operation='update_cell', cell=target, text='错位'),
                    dict(operation='update_cell', row=1, column=1, text='错位')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                task_api(execute_edit_task, self.source, self.output, [bad])
            self.assertFalse(self.output.exists())
