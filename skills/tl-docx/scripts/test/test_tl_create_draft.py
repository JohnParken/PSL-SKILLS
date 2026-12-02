"""Exercise managed DOCX draft assembly through the public CLI."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from docx import Document


CLI = Path(__file__).resolve().parents[1] / 'tl_docx.py'
GOOD_ID = 'a' * 32
DRAFT_CLEANUP_FAILURE = '''
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(sys.argv[1]).parent))
from tl_docx import main

def deny_cleanup(*args):
    primary = Path(sys.argv[2])
    archive = Path('output/draft-regression') / primary
    assert primary.read_bytes() == archive.read_bytes(), 'archive must complete before draft cleanup'
    raise PermissionError('injected draft cleanup failure')

with patch('tl_create_draft.remove_draft', side_effect=deny_cleanup):
    raise SystemExit(main(['create', *sys.argv[2:]]))
'''


class ManagedDraftTests(unittest.TestCase):
    """Keep each subprocess and all task data inside a fresh fixture root."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='tl-docx-managed-draft-')
        self.addCleanup(temporary.cleanup)
        self.task = Path(temporary.name)
        self.environment = dict(os.environ, PATH='', ROUTER_CONFIG_VARIABLES=json.dumps({
            'commonParam': [{'name': 'questionId', 'value': 'draft-regression'}]}))

    def invoke(self, *arguments, payload=None, expected=0):
        """Run the documented CLI with raw stdin bytes only when requested."""
        options = {'stdin': subprocess.DEVNULL} if payload is None else {'input': payload}
        process = subprocess.run([sys.executable, '-I', '-B', str(CLI), *arguments], cwd=self.task,
                                 env=self.environment, capture_output=True, timeout=30, check=False,
                                 **options)
        self.assertEqual(expected, process.returncode, process.stderr.decode('utf-8', errors='replace'))
        receipt = json.loads(process.stdout) if process.stdout else None
        return receipt, process

    @staticmethod
    def specification():
        """Return a sufficiently long Chinese create request with mixed block types."""
        return {
            'blocks': [
                {'type': 'title', 'text': '关于分批草拟文稿完整性验证与实施情况的阶段性工作报告——内部试行稿'},
                {'type': 'heading', 'level': 1, 'text': '总体情况'},
                {'type': 'paragraph', 'text': '分批暂存必须按原始 UTF-8 字节顺序拼接。' * 90},
                {'type': 'heading', 'level': 2, 'text': '工作进展'},
                {'type': 'paragraph', 'text': '第二段用于核对段落边界、中文字符和最终回读结果。'},
                {'type': 'table', 'header': True, 'rows': [
                    ['工作事项', '当前进展'],
                    ['接口联调', '已完成首轮验证'],
                    ['结果归档', '主文件与归档副本一致'],
                ]},
            ],
        }

    @staticmethod
    def chunks(specification):
        """Slice exact serialized text at Unicode boundaries into small byte batches."""
        serialized = json.dumps(specification, ensure_ascii=False, indent=2)
        return [serialized[index:index + 192].encode('utf-8')
                for index in range(0, len(serialized), 192)]

    @staticmethod
    def draft_path(task, draft_id):
        return task / ('.tl-docx-' + draft_id + '.draft.json')

    def test_split_utf8_draft_retries_then_creates_and_archives_full_document(self):
        """Repeated and rejected appends preserve exact bytes before normal creation."""
        draft_id = GOOD_ID
        chunks = self.chunks(self.specification())
        expected_bytes = b''.join(chunks)
        draft = self.draft_path(self.task, draft_id)
        unrelated = self.task / 'user-notes.txt'
        unrelated.write_bytes(b'keep this unrelated input unchanged')

        started, _ = self.invoke('draft', 'start', draft_id)
        self.assertEqual('draft_open', started['status'])
        self.assertEqual(draft_id, started['draft_id'])
        self.assertEqual(0, started['bytes'])
        self.assertTrue(draft.is_file())

        first = chunks[0]
        first_receipt, _ = self.invoke('draft', 'append', draft_id, '0', payload=first)
        self.assertEqual('draft_open', first_receipt['status'])
        self.assertEqual(draft_id, first_receipt['draft_id'])
        self.assertEqual(len(first), first_receipt['bytes'])
        replay, _ = self.invoke('draft', 'append', draft_id, '0', payload=first)
        self.assertEqual(len(first), replay['bytes'])

        different = bytes([first[0] ^ 1]) + first[1:]
        self.invoke('draft', 'append', draft_id, '0', payload=different, expected=1)
        self.invoke('draft', 'append', draft_id, str(len(first) + 1), payload=chunks[1], expected=1)

        offset = len(first)
        for chunk in chunks[1:]:
            receipt, _ = self.invoke('draft', 'append', draft_id, str(offset), payload=chunk)
            offset += len(chunk)
            self.assertEqual(offset, receipt['bytes'])
        created, _ = self.invoke('create', 'assembled.docx', '--draft', draft_id,
                                 '--draft-bytes', str(len(expected_bytes)))
        self.assertEqual('verified', created['status'])
        self.assertTrue(created['cleanup']['draft_removed'])
        self.assertEqual('success', created['archive_status'])
        self.assertFalse(draft.exists())
        primary = self.task / 'assembled.docx'
        archived = self.task / 'output' / 'draft-regression' / primary.name
        self.assertTrue(primary.is_file())
        self.assertEqual(primary.read_bytes(), archived.read_bytes())
        self.assertEqual(b'keep this unrelated input unchanged', unrelated.read_bytes())

        document = Document(primary)
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
        expected = self.specification()['blocks']
        self.assertEqual(expected[0]['text'], paragraphs[0])
        self.assertIn(expected[1]['text'], paragraphs)
        self.assertIn(expected[2]['text'], paragraphs)
        self.assertIn(expected[3]['text'], paragraphs)
        self.assertIn(expected[4]['text'], paragraphs)
        self.assertEqual([block['rows'] for block in expected if block['type'] == 'table'],
                         [[[cell.text for cell in row.cells] for row in table.rows]
                          for table in document.tables])

    def test_invalid_json_and_incomplete_final_byte_count_remove_draft_without_output(self):
        """Ordinary create failures consume the owned draft and publish no DOCX."""
        cases = [
            ('b' * 32, b'{"blocks":[', 11, 'invalid-json.docx'),
            ('c' * 32, b'{"blocks":[]}', len(b'{"blocks":[]}') + 1, 'missing-bytes.docx'),
        ]
        for draft_id, content, final_size, output_name in cases:
            with self.subTest(output=output_name):
                draft = self.draft_path(self.task, draft_id)
                self.invoke('draft', 'start', draft_id)
                self.invoke('draft', 'append', draft_id, '0', payload=content)
                failure, _ = self.invoke('create', output_name, '--draft', draft_id,
                                         '--draft-bytes', str(final_size), expected=1)
                self.assertEqual('error', failure['status'])
                self.assertTrue(failure['cleanup']['draft_removed'])
                self.assertFalse(draft.exists())
                self.assertFalse((self.task / output_name).exists())

    def test_draft_cleanup_failure_keeps_successful_exit_and_archive(self):
        """Refusing draft deletion leaves the verified delivery and its receipt usable."""
        payload = b'{"blocks":[{"type":"paragraph","text":"Archive before cleanup"}]}'
        self.invoke('draft', 'start', GOOD_ID)
        self.invoke('draft', 'append', GOOD_ID, '0', payload=payload)
        draft = self.draft_path(self.task, GOOD_ID)
        saved_draft = draft.read_bytes()
        output = 'archived.docx'
        process = subprocess.run([sys.executable, '-I', '-B', '-c', DRAFT_CLEANUP_FAILURE, str(CLI),
                                  output, '--draft', GOOD_ID, '--draft-bytes', str(len(payload))],
                                 cwd=self.task, env=self.environment, capture_output=True, timeout=30, check=False)
        self.assertEqual(0, process.returncode, process.stderr.decode())
        receipt = json.loads(process.stdout)
        self.assertEqual(('verified', 'success', True),
                         (receipt['status'], receipt['archive_status'], receipt['archive_verified']))
        self.assertEqual([output], receipt['final_deliverables'])
        self.assertEqual('cleanup_incomplete', receipt['task_status'])
        self.assertEqual(GOOD_ID, receipt['draft_id'])
        self.assertEqual({'draft_removed': False, 'cleanup_complete': False}, receipt['cleanup'])
        self.assertEqual(saved_draft, draft.read_bytes())
        self.assertEqual('Archive before cleanup', Document(self.task / output).paragraphs[0].text)
        self.invoke('draft', 'discard', GOOD_ID)
        self.assertFalse(draft.exists())

    def test_discard_removes_only_the_original_owned_draft(self):
        """A normal discard closes its identifier and leaves other task files alone."""
        draft_id = 'd' * 32
        draft = self.draft_path(self.task, draft_id)
        unrelated = self.task / 'preserved.bin'
        unrelated.write_bytes(b'preserve')
        self.invoke('draft', 'start', draft_id)
        discarded, _ = self.invoke('draft', 'discard', draft_id)
        self.assertEqual('draft_discarded', discarded['status'])
        self.assertFalse(draft.exists())
        self.assertEqual(b'preserve', unrelated.read_bytes())

    def test_existing_file_symlink_and_replacement_are_never_removed(self):
        """Exclusive creation and identity checks preserve user-controlled draft names."""
        occupied_id = 'e' * 32
        occupied = self.draft_path(self.task, occupied_id)
        occupied.write_bytes(b'pre-existing user file')
        self.invoke('draft', 'start', occupied_id, expected=1)
        self.assertEqual(b'pre-existing user file', occupied.read_bytes())

        linked_id = 'f' * 32
        linked = self.draft_path(self.task, linked_id)
        target = self.task / 'symlink-target.bin'
        target.write_bytes(b'symlink target stays')
        try:
            linked.symlink_to(target.name)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f'this platform cannot create fixture symlinks: {exc}')
        self.invoke('draft', 'start', linked_id, expected=1)
        self.assertTrue(linked.is_symlink())
        self.assertEqual(b'symlink target stays', target.read_bytes())

        replaced_id = '1' * 32
        replaced = self.draft_path(self.task, replaced_id)
        self.invoke('draft', 'start', replaced_id)
        replaced.unlink()
        replaced.write_bytes(b'replacement user file')
        self.invoke('draft', 'discard', replaced_id, expected=1)
        self.assertEqual(b'replacement user file', replaced.read_bytes())


if __name__ == '__main__':
    unittest.main()
