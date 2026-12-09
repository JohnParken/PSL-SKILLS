"""Document scenarios for the repository's isolated runtime-package suite."""

import importlib.util
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import zipfile


ROOT = Path(__file__).resolve().parents[1]


def exercise_docx_package(case, fingerprints):
    """Exercise installed DOCX drafting, creation, reading, editing and verification."""
    entry = 'tl_docx.py'
    without_dependency = case.invoke('tl-docx', entry, 'check', expected=1)
    case.assertEqual('error', json.loads(without_dependency.stdout)['status'])
    available = subprocess.run([sys.executable, '-I', '-B', '-c', 'import docx; assert docx.__version__ == "1.2.0"'],
                               env=case.env, capture_output=True, check=False, timeout=20)
    if available.returncode:
        case.skipTest('python-docx 1.2.0 not available to the selected interpreter with site enabled')

    def call(*args, **kwargs):
        response = case.invoke('tl-docx', entry, *args, site_packages=True, **kwargs)
        return json.loads(response.stdout)

    case.assertEqual('environment-ok', call('check', '--write')['status'])
    draft_id = '6074c6a1747e4aadad5635c02012601f'
    case.assertIn('create-draft', call('capabilities')['capabilities'])
    case.assertEqual(0, call('draft', 'start', draft_id)['bytes'])
    appended = call('draft', 'append', draft_id, 0, payload={
        'blocks': [{'type': 'heading', 'level': 1, 'text': '分段草稿'}]})
    drafted = call('create', 'drafted.docx', '--draft', draft_id, '--draft-bytes', appended['bytes'])
    case.assertEqual(('verified', 'success'), (drafted['status'], drafted['archive_status']))
    case.assertTrue(drafted['cleanup']['draft_removed'])
    case.assertFalse((case.work / ('.tl-docx-' + draft_id + '.draft.json')).exists())
    case.assertEqual('分段草稿', call('read', 'drafted.docx', '--summary')['records'][0]['text'])
    styled = call('create', 'styled.docx', '--verbose', payload={
        'profile': 'academic', 'styles': {'body': {'size_pt': 13}},
        'page': {'margin_mm': 20},
        'blocks': [{'type': 'heading', 'level': 1, 'text': 'Styled section'},
                   {'type': 'paragraph', 'text': 'Styled content'}]})
    case.assertEqual('verified', styled['status'])
    case.assertEqual('verified', styled['result']['content_verification']['status'])
    summary = call('read', 'styled.docx', '--summary')
    case.assertEqual('Styled section', summary['records'][0]['text'])
    created = call('create', 'source.docx', '--ai-notice', payload={'blocks': [{'type': 'paragraph', 'text': '月报原文'}]})
    case.assertEqual('verified', created['status'])
    case.assertEqual('success', created['archive_status'])
    case.assertTrue(created['ai_notice_verified'])
    original = (case.work / 'source.docx').read_bytes()
    formatted = call('edit', 'source.docx', 'formatted.docx', '--ai-notice', payload={'operations': [
        {'type': 'format_run', 'paragraph_index': 0, 'run_index': 0,
         'expected_text': '月报原文', 'expected_run_text': '月报原文',
         'format': {'font_ascii': 'Arial', 'font_east_asia': '黑体', 'bold': True}}]})
    case.assertEqual('edited', formatted['status'])
    case.assertTrue(formatted['ai_notice_verified'])
    case.assertEqual(original, (case.work / 'source.docx').read_bytes())
    check_request = {'operations': [{'type': 'format_run', 'paragraph_index': 0, 'run_index': 0,
                     'expected_text': '月报原文', 'expected_run_text': '月报原文',
                     'format': {'font_ascii': 'Arial', 'font_east_asia': '黑体', 'bold': True}}]}
    task_before = fingerprints(case.work)
    checked = call('verify-format', 'source.docx', 'formatted.docx', payload=check_request)
    case.assertEqual('format_checked', checked['status'])
    case.assertEqual('captured_input_bytes', checked['scope'])
    case.assertEqual(task_before, fingerprints(case.work))
    same = call('verify-format', 'source.docx', 'source.docx', payload=check_request, expected=1)
    case.assertEqual('format_check_inputs_not_distinct', same['error_code'])
    from docx import Document  # Synthetic multi-paragraph, multi-run cell fixture.
    marked = Document(case.work / 'formatted.docx')
    case.assertEqual(['月报原文'], [item.text for item in marked.paragraphs])
    case.assertEqual(['本内容由AI生成，仅供参考。'], [item.text for item in marked.sections[0].footer.paragraphs])
    cell_document = Document()
    cell = cell_document.add_table(rows=1, cols=1).cell(0, 0)
    cell.paragraphs[0].add_run('left')
    cell.paragraphs[0].add_run('right')
    cell.add_paragraph('second')
    cell_document.save(case.work / 'cells.docx')
    cell_source = (case.work / 'cells.docx').read_bytes()
    anchor = {'table_index': 0, 'row_index': 0, 'cell_index': 0, 'paragraph_index': 0,
              'run_index': 0, 'expected_text': 'leftright', 'expected_run_text': 'left'}
    cell_edited = call('edit', 'cells.docx', 'cells-edited.docx', payload={'operations': [
        dict(anchor, type='format_cell_run', format={'bold': True}),
        dict(anchor, type='replace_cell_run_text', text='updated')]})
    case.assertEqual('edited', cell_edited['status'])
    case.assertEqual(cell_source, (case.work / 'cells.docx').read_bytes())
    cell_result = Document(case.work / 'cells-edited.docx').tables[0].cell(0, 0)
    case.assertEqual(['updatedright', 'second'], [paragraph.text for paragraph in cell_result.paragraphs])
    case.assertTrue(cell_result.paragraphs[0].runs[0].bold)
    merged_document = Document()
    merged_cell = merged_document.add_table(rows=2, cols=2).cell(0, 0)
    merged_cell.merge(merged_document.tables[0].cell(1, 1)).text = 'Merged origin'
    merged_document.save(case.work / 'merged.docx')
    merge_request = {'operations': [{'type': 'format_cell_run', 'table_index': 0, 'row_index': 0,
                     'cell_index': 0, 'paragraph_index': 0, 'run_index': 0,
                     'expected_text': 'Merged origin', 'expected_run_text': 'Merged origin',
                     'expected_merge': {'grid_column': 0, 'colspan': 2, 'rowspan': 2},
                     'format': {'bold': True}}]}
    case.assertEqual('edited', call('edit', 'merged.docx', 'merged-formatted.docx', payload=merge_request)['status'])
    case.assertEqual('format_checked', call('verify-format', 'merged.docx', 'merged-formatted.docx',
                                           payload=merge_request)['status'])
    unsafe_xml = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                  '<w:body>' + '<w:sdt>' * 260 + '<w:p/>' + '</w:sdt>' * 260 + '</w:body></w:document>')
    with zipfile.ZipFile(BytesIO(original)) as before, zipfile.ZipFile(case.work / 'deep.docx', 'w') as after:
        for member in before.namelist():
            after.writestr(member, unsafe_xml.encode() if member == 'word/document.xml' else before.read(member))
    deep = call('read', 'deep.docx', '--max-output-bytes', '12000', expected=1)
    case.assertEqual('resource_limit_exceeded', deep['error_code'])
    case.assertFalse(deep['retryable'])
    story_document = Document()
    story_document.add_paragraph('Body')
    story_header = story_document.sections[0].header
    story_footer = story_document.sections[0].footer
    story_header.paragraphs[0].text = 'Header'
    story_footer.paragraphs[0].text = 'Footer'
    story_part = str(story_header.part.partname).lstrip('/')
    footer_part = str(story_footer.part.partname).lstrip('/')
    story_document.save(case.work / 'stories.docx')
    story_source = (case.work / 'stories.docx').read_bytes()
    story_anchor = {'part': story_part, 'paragraph_index': 0, 'run_index': 0,
                    'expected_text': 'Header', 'expected_run_text': 'Header'}
    story_edited = call('edit', 'stories.docx', 'stories-edited.docx', payload={'operations': [
        dict(story_anchor, type='format_story_run', format={'bold': True}),
        dict(story_anchor, type='replace_story_run_text', text='Updated header'),
        dict(story_anchor, type='replace_story_run_text', part=footer_part,
             expected_text='Footer', expected_run_text='Footer', text='Updated footer')]})
    case.assertEqual('edited', story_edited['status'])
    case.assertEqual(story_source, (case.work / 'stories.docx').read_bytes())
    story_result = Document(case.work / 'stories-edited.docx')
    case.assertEqual('Updated header', story_result.sections[0].header.paragraphs[0].text)
    case.assertTrue(story_result.sections[0].header.paragraphs[0].runs[0].bold)
    case.assertEqual('Updated footer', story_result.sections[0].footer.paragraphs[0].text)
    with zipfile.ZipFile(BytesIO(story_source)) as before, zipfile.ZipFile(case.work / 'stories-edited.docx') as after:
        case.assertEqual(before.namelist(), after.namelist())
        case.assertEqual({story_part, footer_part}, {name for name in before.namelist() if before.read(name) != after.read(name)})
    call('edit', 'stories.docx', 'story-refused.docx', payload={'operations': [
        dict(story_anchor, type='format_story_run', format={'bold': True}),
        {'type': 'format_run', 'paragraph_index': 0, 'run_index': 0,
         'expected_text': 'Body', 'expected_run_text': 'Body', 'format': {'bold': True}}]}, expected=1)
    case.assertFalse((case.work / 'story-refused.docx').exists())
    paragraphs = ['Page row ' + str(index) + ' ' + 'x' * 80 for index in range(24)]
    call('create', 'paged report.docx', payload={'blocks': [{'type': 'paragraph', 'text': text} for text in paragraphs]})
    response = case.invoke('tl-docx', entry, 'read', 'paged report.docx', '--cache', '--max-output-bytes', '2500', site_packages=True)
    collected = []
    for _ in range(100):
        case.assertLessEqual(len(response.stdout.encode('utf-8')), 2500)
        page = json.loads(response.stdout)
        collected.extend(record['text'] for record in page['records'] if record['type'] == 'paragraph')
        case.assertNotIn('continuation', page)
        case.assertNotIn('next_cursor', page)
        options = page['next_arguments']
        if not page['has_more']:
            case.assertIsNone(options)
            case.assertEqual('released', page['cache']['status'])
            break
        case.assertIsInstance(options, list)
        case.assertNotIn('paged report.docx', options)
        response = case.invoke('tl-docx', entry, 'read', *options, '--', 'paged report.docx', site_packages=True)
    else:
        case.fail('Continuation did not terminate')
    case.assertEqual(paragraphs, collected)
    case.assertFalse(list(case.work.glob('.tl-docx-read-*.cache')))
    small = call('read', 'paged report.docx', '--max-output-bytes', '512', expected=1)
    case.assertEqual('output_budget_exceeded', small['error_code'])
    case.assertTrue(small['retryable'])
    case.assertIn('action', small['next_action'])
    usage = call('read', 'source.docx', '--content', '--full', expected=2)
    case.assertEqual('invalid_arguments', usage['error_code'])
    result = call('read', 'source.docx')
    case.assertEqual('content', result['view'])
    case.assertIn('月报原文', [item.get('text') for item in result['records']])
    detailed = call('read', 'source.docx', '--full')
    case.assertNotEqual('content', detailed['view'])
    case.assertTrue(any('path' in item for item in detailed['records']))
    content = call('read', 'source.docx', '--content')
    case.assertEqual('content', content['view'])
    case.assertIn('月报原文', [item.get('text') for item in content['records']])
    case.assertFalse(content['has_more'])
    spec = {'operations': [{'type': 'replace_run_text', 'paragraph_index': 0, 'run_index': 0,
                            'expected_text': '月报原文', 'expected_run_text': '月报原文', 'text': '月报修订'}]}
    edited = call('edit', 'source.docx', 'result.docx', '--verbose', payload=spec)
    case.assertEqual('edited', edited['status'])
    case.assertEqual('success', edited['archive_status'])
    case.assertTrue(edited['cleanup']['manifest_removed'])
    case.assertEqual(original, (case.work / 'source.docx').read_bytes())
    with zipfile.ZipFile(BytesIO(original)) as source, zipfile.ZipFile(case.work / 'result.docx') as target:
        case.assertEqual(source.namelist(), target.namelist())
        case.assertEqual(['word/document.xml'], [name for name in source.namelist() if source.read(name) != target.read(name)])
    comment = {'action': 'add', 'paragraph_index': 0, 'expected_text': '月报原文', 'anchor_text': '月报原文',
               'text': '请核对', 'author': '复核人'}
    annotated = call('comments', 'source.docx', 'source_批注版.docx', payload=comment)
    case.assertEqual('source_批注版.docx', annotated['output'])
    continued = call('edit', 'result.docx', payload={'operations': [
        {'type': 'replace_run_text', 'paragraph_index': 0, 'run_index': 0,
         'expected_text': '月报修订', 'expected_run_text': '月报修订', 'text': '月报定稿'}]})
    case.assertEqual(('result.docx', True), (continued['output'], continued['archive_verified']))
    case.assertEqual((case.work / 'result.docx').read_bytes(), (case.work / 'output/package-test/result.docx').read_bytes())
    listed = call('comments', annotated['output'], payload={'action': 'list'})
    case.assertEqual('modern', listed['mode'])
    case.assertEqual('请核对', listed['comments'][0]['text'])
    # Exercise the three parity paths together through the installed public CLI.
    official = call('create', 'notice.docx', payload={'profile': 'official-basic', 'heading_numbering': 'chinese',
        'blocks': [{'type': 'heading', 'level': 1, 'text': '办理事项'},
                   {'type': 'list', 'ordered': True, 'list_id': 'steps', 'start': 3, 'items': ['复核']},
                   {'type': 'official_signature', 'issuer': '办公室', 'date': '2026年11月19日'},
                   {'type': 'section_break', 'break_type': 'next_page', 'page': {'orientation': 'landscape'}},
                   {'type': 'paragraph', 'text': '附件'}]})
    case.assertEqual('verified', official['status'])
    rows = call('read', 'notice.docx', '--full')['records']
    labels = {r['text']: r['numbering']['label'] for r in rows if r.get('type') == 'paragraph'
              and 'label' in r.get('numbering', {})}
    case.assertEqual({'办理事项': '一、', '复核': '3.'}, labels)
    for word in ('办公室', '2026年11月19日', '附件'):
        case.assertTrue(any(r.get('text') == word for r in rows))
    state_request = {'id': listed['comments'][0]['id'], 'expected_text': '请核对'}
    closed = call('comments', annotated['output'], 'closed.docx', payload=dict(state_request, action='resolve'))
    case.assertTrue(call('comments', closed['output'], payload={'action': 'list'})['comments'][0]['resolved'])
    opened = call('comments', closed['output'], 'reopened.docx', payload=dict(state_request, action='reopen'))
    case.assertFalse(call('comments', opened['output'], payload={'action': 'list'})['comments'][0]['resolved'])
    risk = call('create', 'risks.docx', payload={'blocks': [{'type': 'page_break'}]})
    case.assertEqual('verified', risk['status'])
    audit = call('validate', 'risks.docx', '--strict-pagination', expected=2)
    case.assertTrue(audit['layout']['pagination_warnings'])
    structure = call('read', 'source.docx', '--format', 'structure', '--revisions', 'all', '--xml-part', 'word/document.xml')
    case.assertEqual(['word/document.xml'], [record['part'] for record in structure['records']])
    export = call('read', 'source.docx', '--report', '-o', 'report.json', '--delivery')
    case.assertEqual('exported', export['status'])
    case.assertEqual('success', export['archive_status'])
    case.assertEqual('report', json.loads((case.work / 'report.json').read_bytes())['view'])
    substituted = call('replace', 'source.docx', 'filled.docx', '--verbose',
                       payload={'replacements': [{'old': '月报原文', 'new': '月报填写'}]})
    case.assertEqual([1], substituted['result']['rule_counts'])
    case.assertEqual(original, (case.work / 'source.docx').read_bytes())


def exercise_pdf_package(case, fingerprints):
    """Read synthetic PDF content without modifying the isolated task inputs."""
    if any(importlib.util.find_spec(module) is None for module in ('pdfplumber', 'pypdfium2')):
        case.skipTest('TL-PDF package requires pinned pdfplumber and pypdfium2')
    fixture_path = ROOT / 'skills/tl-pdf/scripts/test/test_tl_pdf_cli.py'
    spec = importlib.util.spec_from_file_location('tl_pdf_package_fixtures', fixture_path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    pdf = case.work / 'source.pdf'
    pdf.write_bytes(fixture.pdf_fixture([fixture.stream_text(b'Isolated PDF text', 720)]))
    before = fingerprints(case.work)
    case.work.chmod(0o555)
    case.addCleanup(case.work.chmod, 0o755)
    checked = case.invoke('tl-pdf', 'tl_pdf.py', '--check', site_packages=True)
    case.assertEqual(checked.stdout.strip(), 'environment-ok')
    checked_render = case.invoke('tl-pdf', 'tl_pdf.py', '--check-render', site_packages=True)
    case.assertEqual(checked_render.stdout.strip(), 'environment-ok')
    data = json.loads(case.invoke('tl-pdf', 'tl_pdf.py', pdf.name, site_packages=True).stdout)
    case.assertEqual(data, {'status': 'ok', 'items': [
        {'file': 'source.pdf', 'page': 1, 'total_pages': 1, 'content': ['Isolated PDF text']},
    ], 'next_cursor': None})
    case.assertEqual(fingerprints(case.work), before)
