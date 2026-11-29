"""Exercise opt-in read locators against the production CLI and edit guards."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from docx import Document

CLI = Path(__file__).resolve().parents[1] / 'tl_docx.py'


class RunDetailsTests(unittest.TestCase):
    """Direct paragraph runs carry physical zero-based edit locators."""

    def test_direct_runs_and_physical_cell_locator(self):
        with tempfile.TemporaryDirectory() as task:
            doc = Document()
            doc.add_paragraph('先前段落')
            table = doc.add_table(rows=2, cols=2)
            table.cell(0, 0).merge(table.cell(0, 1)).text = '合并表头'
            cell_para = table.cell(1, 1).paragraphs[0]
            cell_para.add_run('单')
            cell_para.add_run('元')
            para = doc.add_paragraph()
            para.add_run('甲')
            para.add_run()
            para.add_run('乙').bold = True
            doc.sections[0].header.paragraphs[0].add_run('页眉')
            source = '测试 文件.docx'
            doc.save(Path(task) / source)

            def cli(*args, payload=None):
                proc = subprocess.run([sys.executable, '-I', '-B', str(CLI), *args],
                                      cwd=task, input=payload, capture_output=True, check=False)
                return proc, json.loads(proc.stdout)

            _, ready = cli('check')
            self.assertTrue(ready['xml_resource_budget_available'])
            proc, ordinary = cli('read', source)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(any('runs' in item or 'edit_locator' in item for item in ordinary['records']))
            proc, details = cli('read', '--details', '--paragraph-range', '2:2', '--', source)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            paragraph = details['records'][0]
            self.assertTrue(paragraph['path'].endswith('/w:p[2]'))
            locator = paragraph['edit_locator']
            self.assertEqual(locator, {'scope': 'body', 'paragraph_index': 1, 'expected_text': '甲乙'})
            self.assertEqual(paragraph['runs'], [
                {'run_index': 0, 'text': '甲'}, {'run_index': 1, 'text': ''}, {'run_index': 2, 'text': '乙'}])
            proc, details = cli('read', '--details', '--', source)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            targets = {item['text']: item['edit_locator'] for item in details['records'] if 'edit_locator' in item}
            self.assertEqual(targets['单元'], {'scope': 'table_cell', 'table_index': 0, 'row_index': 1,
                                            'cell_index': 1, 'paragraph_index': 0, 'expected_text': '单元'})
            self.assertEqual(targets['页眉']['paragraph_index'], 0)
            self.assertEqual(targets['页眉']['scope'], 'header')
            spec = {'operations': [{'type': 'replace_run_text', 'paragraph_index': locator['paragraph_index'],
                                    'expected_text': locator['expected_text'],
                                    'run_index': paragraph['runs'][2]['run_index'],
                                    'expected_run_text': paragraph['runs'][2]['text'], 'text': '丙'}]}
            _, result = cli('edit', source, 'edited.docx', payload=json.dumps(spec).encode())
            edited = Path(task) / 'edited.docx'
            self.assertTrue(edited.exists(), result)
            self.assertEqual(Document(edited).paragraphs[1].text, '甲丙')
            self.assertEqual(Document(Path(task) / source).paragraphs[1].text, '甲乙')
