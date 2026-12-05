"""Check the visible notice, preserved Word parts, and publication identity."""

from hashlib import sha256
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from docx import Document
from docx.oxml.ns import qn


SCRIPT = Path(__file__).resolve().parents[1] / 'tl_docx.py'
NOTICE = '本内容由AI生成，仅供参考。'


class AINoticeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='tl-docx-notice-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.environment = {**os.environ, 'ROUTER_CONFIG_VARIABLES': json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': 'docx-notice'}]})}

    def command(self, *arguments, spec):
        result = subprocess.run([sys.executable, '-I', '-B', str(SCRIPT), *arguments],
                                cwd=self.root, env=self.environment, input=json.dumps(spec),
                                encoding='utf-8', capture_output=True, timeout=25, check=False)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def test_create_and_edit_keep_one_archived_notice(self):
        spec = {'blocks': [{'type': 'title', 'text': '记录'}, {'type': 'paragraph', 'text': '原始内容'}]}
        self.command('create', 'original.docx', spec=spec)
        created = self.command('create', 'marked.docx', '--ai-notice', spec=spec)
        edited = self.command('edit', 'marked.docx', 'edited.docx', '--ai-notice', spec={
            'operations': [{'type': 'replace_run_text', 'paragraph_index': 1, 'run_index': 0,
                            'expected_text': '原始内容', 'expected_run_text': '原始内容', 'text': '更新内容'}]})

        with ZipFile(self.root / 'original.docx') as original, ZipFile(self.root / 'marked.docx') as marked:
            self.assertEqual(set(original.namelist()), set(marked.namelist()))
            self.assertEqual([name for name in original.namelist() if original.read(name) != marked.read(name)],
                             ['word/document.xml'])
        for name, receipt, body in (('marked.docx', created, '原始内容'), ('edited.docx', edited, '更新内容')):
            path = self.root / name
            document = Document(path)
            self.assertEqual([p.text for p in document.paragraphs], ['记录', body, NOTICE])
            self.assertEqual(document.element.body[-1].tag, qn('w:sectPr'))
            self.assertTrue(receipt['ai_notice_verified'])
            self.assertTrue(receipt['archive_verified'])
            self.assertEqual(receipt['sha256'], sha256(path.read_bytes()).hexdigest())
            self.assertEqual(path.read_bytes(), (self.root / 'output' / 'docx-notice' / name).read_bytes())

    def test_explicit_cover_paragraph_is_kept_in_place(self):
        self.command('create', 'cover.docx', '--ai-notice', spec={'blocks': [
            {'type': 'title', 'text': '封面'}, {'type': 'paragraph', 'text': NOTICE},
            {'type': 'paragraph', 'text': '报告正文'},
        ]})
        self.assertEqual([p.text for p in Document(self.root / 'cover.docx').paragraphs],
                         ['封面', NOTICE, '报告正文'])
