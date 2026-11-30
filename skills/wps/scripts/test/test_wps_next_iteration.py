"""Independent bytes/XML for projections, accepted conversion and raw-format gates."""
import sys
from pathlib import Path

# Test-only bootstrap: support discovery and direct execution with -I.
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from test_task_cli_support import task_api

from test_task_cli_support import run_task_cli
from io import BytesIO
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import json
import subprocess

from test_wps_ooxml import package
from read_wps import read_bytes
from wps_selective import project_headings, project_section, project_paragraph_range
from docx_to_wps_rtf import convert_docx_to_rtf_wps, parse_docx_to_rtf_doc
from export_wps import convert_docx_to_wps_rtf
from run_wps_task import create_document
from wps_rtf_builder import build_document_from_spec


W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'


def styled_package(body, styles):
    with zipfile.ZipFile(BytesIO(package(body))) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    files['[Content_Types].xml'] = files['[Content_Types].xml'].replace(
        b'</Types>', b'<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>')
    files['word/_rels/document.xml.rels'] = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="styles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>').encode()
    files['word/styles.xml'] = ('<w:styles xmlns:w="' + W + '">' + styles + '</w:styles>').encode()
    output = BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return output.getvalue()


class NextIterationTests(unittest.TestCase):
    def test_selection_infers_standard_without_overriding_explicit_modes(self):
        script = Path(__file__).parents[1] / 'read_wps.py'
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'in.rtf').write_bytes(br'{\rtf1\pard\outlinelevel0 Topic\par\pard Body\par}')
            base = [sys.executable, '-I', '-S', '-B', str(script), 'in.rtf']

            def read(*options):
                return subprocess.run([*base, *options], cwd=directory, capture_output=True, timeout=30, check=False)

            for options in ((), ('--format', 'text'), ('--verbose',), ('--max-output-bytes', '8192')):
                with self.subTest(options=options):
                    implicit = read('--heading-only', *options)
                    explicit = read('--reading-mode=standard', '--heading-only', *options)
                    self.assertEqual(implicit.returncode, 0, implicit.stderr)
                    self.assertEqual((implicit.stdout, implicit.stderr), (explicit.stdout, explicit.stderr))
            overview = json.loads(read('--heading-only').stdout)
            self.assertEqual([(h['index'], h['text']) for h in overview['headings']], [(1, 'Topic')])
            self.assertNotIn('text', overview)
            self.assertEqual(json.loads(read().stdout)['schema_version'], 'wps_content_v1')
            selectors = (('--summary',), ('--paragraph-range', '1:2'), ('--section', 'Topic'), ('--heading-only',))
            for selection in selectors:
                implicit = read(*selection)
                explicit = read('--reading-mode=standard', *selection)
                self.assertEqual(implicit.returncode, 0, implicit.stderr)
                self.assertEqual((implicit.stdout, implicit.stderr), (explicit.stdout, explicit.stderr))
                for mode in ('content', 'maximum'):
                    result = read('--reading-mode', mode, *selection)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, b'')
                    self.assertIn(f'{selection[0]} requires --reading-mode standard'.encode(), result.stderr)
                checked = read('--check', *selection)
                self.assertEqual(checked.returncode, 2)
                self.assertEqual(checked.stdout, b'')
            for options in (('--summary', '--heading-only'), ('--summary', '--section', 'Topic'),
                            ('--section', 'Topic', '--paragraph-range', '1:2')):
                result = read(*options)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b'')
            self.assertEqual(json.loads(read('--section', 'Topic', '--section-index', '1').stdout)['selection_status'], 'matched')
            self.assertEqual(json.loads(read('--page-size', '1').stdout)['schema_version'], 'wps_maximum_page_v1')

    def test_selective_modes_reject_conflicting_views(self):
        script = (Path(__file__).parents[1] / 'read_wps.py')
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'in.rtf'
            source.write_bytes(br'{\rtf1\pard\outlinelevel0 Topic\par Body\par}')
            for options in (['--summary', '--section', 'Topic'], ['--heading-only', '--section', 'Topic']):
                result = run_task_cli([sys.executable, '-I', '-S', '-B', str(script), str(source), '--reading-mode', 'standard'] + options,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stdout)

    def assert_selection_reassembles(self, base, options, budget, expected):
        arguments = [*options, '--max-output-bytes', str(budget)]
        parts = []
        for _ in range(40):
            chunk = run_task_cli(base + arguments, capture_output=True)
            self.assertIn(chunk.returncode, (0, 3), chunk.stderr)
            self.assertLessEqual(len(chunk.stdout), budget)
            value = json.loads(chunk.stdout)
            self.assertEqual(value['coverage'], 'selected_result_json_transport')
            self.assertEqual(value['start'], sum(map(len, parts)))
            parts.append(value['payload_fragment'])
            arguments = value['next_arguments']
            if not arguments:
                break
        else:
            self.fail('selected result continuation did not finish')
        self.assertEqual(json.loads(''.join(parts)), expected)

    def test_selective_byte_budget_counts_utf8_newline_and_pages(self):
        script = Path(__file__).parents[1] / 'read_wps.py'
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'in.rtf'
            title = '标题' * 20
            source.write_text(build_document_from_spec({'blocks': [
                {'type': 'heading', 'level': 1, 'text': title},
                {'type': 'paragraph', 'text': '正文' * 900},
                *[{'type': 'heading', 'level': 1, 'text': f'{i}{title}'} for i in range(30)],
            ]}).render(), encoding='ascii')
            base = [sys.executable, '-I', '-S', '-B', str(script), str(source), '--reading-mode', 'standard']
            for mode in (['--heading-only'], ['--section', title], ['--paragraph-range', '1:2']):
                plain = run_task_cli(base + mode, capture_output=True)
                fitting = run_task_cli(base + mode + ['--max-output-bytes', '32768'], capture_output=True)
                self.assertEqual(fitting.returncode, plain.returncode)
                self.assertEqual(json.loads(fitting.stdout), json.loads(plain.stdout))
                exact = len(fitting.stdout)
                self.assertGreater(exact, 512)
                same = run_task_cli(base + mode + ['--max-output-bytes', str(exact)], capture_output=True)
                self.assertEqual(same.stdout, fitting.stdout)
                self.assert_selection_reassembles(base, mode, exact - 1, json.loads(fitting.stdout))
            for bad in (['511'], ['65536'], ['64000', '--format', 'text']):
                failed = run_task_cli(base + ['--heading-only', '--max-output-bytes', *bad], capture_output=True)
                self.assertEqual(failed.returncode, 2)

    def test_compact_selection_keeps_content_status_and_grouped_diagnostics(self):
        script = Path(__file__).parents[1] / 'read_wps.py'
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'in.rtf'
            source.write_bytes(br'{\rtf1{\header omitted}\pard\outlinelevel0 Topic\par\pard Body\par\outlinelevel0 Topic\par}')
            base = [sys.executable, '-I', '-S', '-B', str(script), str(source), '--reading-mode', 'standard']
            for options, selection, indices in (
                (['--paragraph-range', '1:2'], None, [1, 2]),
                (['--paragraph-range', '99:100'], None, []),
                (['--section', 'Topic', '--section-index', '1'], 'matched', [1, 2]),
                (['--section', 'Topic'], 'ambiguous', []),
                (['--section', 'Missing'], 'not_found', []),
            ):
                with self.subTest(options=options):
                    legacy = run_task_cli(base + options + ['--verbose'], capture_output=True)
                    compact = run_task_cli(base + options, capture_output=True)
                    self.assertEqual(run_task_cli(base + options + ['--compact-selection'], capture_output=True).stdout, compact.stdout)
                    expected, actual = json.loads(legacy.stdout), json.loads(compact.stdout)
                    self.assertEqual((legacy.returncode, compact.returncode), (3, 3))
                    self.assertEqual(actual.get('selection_status'), selection)
                    self.assertEqual([p['index'] for p in actual['paragraphs']], indices)
                    self.assertEqual(expected.pop('text'), '\n'.join(p['text'] for p in actual['paragraphs']))
                    assessment = actual.pop('reading_assessment')
                    detailed = expected.pop('reading_assessment')
                    self.assertEqual(assessment['schema_version'], 'wps_compact_assessment_v1')
                    self.assertEqual(assessment['outcome'], detailed['outcome'])
                    self.assertEqual({item['code'] for item in assessment['issues_summary']},
                                     {item['code'] for item in expected.pop('issues')})
                    expected.pop('omitted_regions', None)
                    self.assertEqual(actual, expected)
            text = run_task_cli(base + ['--paragraph-range', '1:2', '--format', 'text'], capture_output=True)
            self.assertEqual(text.returncode, 3)
            self.assertEqual(text.stdout, b'Topic\nBody')

    def test_compact_selection_respects_exact_budget_and_rejects_invalid_combinations(self):
        script = Path(__file__).parents[1] / 'read_wps.py'
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'in.rtf'
            source.write_text(build_document_from_spec({'blocks': [
                {'type': 'paragraph', 'text': '中文😀' * 300},
            ]}).render(), encoding='ascii')
            base = [sys.executable, '-I', '-S', '-B', str(script), str(source), '--reading-mode', 'standard']
            options = ['--paragraph-range', '1:1', '--compact-selection']
            compact = run_task_cli(base + options, capture_output=True)
            self.assertEqual(compact.returncode, 0)
            exact = len(compact.stdout)
            self.assertGreater(exact, 512)
            same_cap = run_task_cli(base + options + ['--max-output-bytes', str(exact)], capture_output=True)
            self.assertEqual(same_cap.returncode, 0)
            self.assertEqual(same_cap.stdout, compact.stdout)
            verbose_options = ['--paragraph-range', '1:1', '--verbose']
            verbose = run_task_cli(base + verbose_options, capture_output=True)
            self.assertGreater(len(verbose.stdout), exact)
            self.assert_selection_reassembles(base, verbose_options, exact, json.loads(verbose.stdout))
            self.assert_selection_reassembles(base, options, exact - 1, json.loads(compact.stdout))
            for bad in ([], ['--paragraph-range', '1:1', '--format', 'text']):
                rejected = run_task_cli(base + bad + ['--compact-selection'], capture_output=True)
                self.assertEqual(rejected.returncode, 2)
                self.assertEqual(rejected.stdout, b'')
                rejected_verbose = run_task_cli(base + bad + ['--verbose'], capture_output=True)
                self.assertEqual(rejected_verbose.returncode, 2)
            conflicting = run_task_cli(base + options + ['--verbose'], capture_output=True)
            self.assertEqual(conflicting.returncode, 2)

    def test_compact_summary_applies_before_budget_and_keeps_overview_only(self):
        script = Path(__file__).parents[1] / 'read_wps.py'
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'in.rtf'
            source.write_bytes(br'{\rtf1{\header omitted}\pard\outlinelevel0 Topic\par\pard Body\par}')
            base = [sys.executable, '-I', '-S', '-B', str(script), str(source), '--reading-mode', 'standard']
            detail = run_task_cli(base + ['--summary', '--verbose'], capture_output=True)
            compact_options = ['--summary']
            compact = run_task_cli(base + compact_options, capture_output=True)
            self.assertEqual((detail.returncode, compact.returncode), (3, 3))
            self.assertLess(len(compact.stdout), len(detail.stdout))
            exact = len(compact.stdout)
            self.assertGreater(exact, 512)
            same = run_task_cli(base + compact_options + ['--max-output-bytes', str(exact)], capture_output=True)
            self.assertEqual(same.stdout, compact.stdout)
            failed = run_task_cli(base + ['--summary', '--verbose', '--max-output-bytes', str(exact)], capture_output=True)
            self.assertEqual(failed.returncode, 1)
            self.assertEqual(json.loads(failed.stdout)['status'], 'output_view_error')
            j = json.loads(compact.stdout)
            self.assertEqual(j['coverage'], 'overview_only_no_values_or_text')
            self.assertNotIn('text', j)
            self.assertTrue(j['reading_assessment']['issues_summary'])
            heading = run_task_cli(base + ['--heading-only', '--compact-selection'], capture_output=True)
            self.assertEqual(heading.returncode, 3)
            h = json.loads(heading.stdout)
            self.assertNotIn('text', h)
            self.assertEqual([item['text'] for item in h['headings']], ['Topic'])

    def test_compact_assessment_groups_mirrors_and_bounds_location_examples(self):
        from wps_diagnostics import compact_selection_diagnostics, summarize
        repeated = {'code': 'related_content_not_requested', 'offset': 1, 'message': 'Related content was not read'}
        source = summarize({'status': 'partial', 'partial': True,
                            'issues': [repeated, {**repeated, 'offset': 2}],
                            'container_issues': [repeated],
                            'omitted_regions': [{'type': 'headers_footers', 'reason': 'not_requested', 'source': {'offset': n}}
                                                for n in range(25)]})
        source['reading_assessment']['events_truncated'] = 7
        before = json.dumps(source)
        view = compact_selection_diagnostics(source, source)
        self.assertEqual(json.dumps(source), before)
        self.assertTrue(view['partial'])
        report = view['reading_assessment']
        self.assertEqual(report['source_events_truncated'], 7)
        self.assertEqual(report['issues_summary'], [{'code': repeated['code'], 'count': 2, 'sample': {'offset': 1},
                                                     'reason': repeated['message']}])
        self.assertEqual(report['omitted_regions'], [{'type': 'headers_footers', 'reason': 'not_requested',
                                                      'count': 25, 'sample': {'offset': 0}}])
        coverage = next(item for item in report['coverage'] if item['category'] == 'related_content')
        self.assertEqual(coverage['evidence_count'], 25)
        self.assertEqual(coverage['locations_omitted'], 24)
        self.assertNotIn('locations', coverage)

    def test_summary_drops_only_pagination_scope_not_partial_diagnostics(self):
        script = Path(__file__).parents[1] / 'read_wps.py'
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'in.rtf'
            source.write_bytes(br'{\rtf1{\header omitted}\pard Body\par}')
            result = run_task_cli([sys.executable, '-I', '-S', '-B', str(script), str(source),
                                   '--reading-mode', 'standard', '--summary'], capture_output=True)
            payload = json.loads(result.stdout)
            self.assertEqual(result.returncode, 3)
            self.assertEqual(payload['scope'], {})
            self.assertEqual(payload['coverage'], 'overview_only_no_values_or_text')
            self.assertTrue(payload['reading_assessment']['issues_summary'])
            self.assertNotIn('text', payload)

    def test_partial_duplicate_section_cli_retains_selection_diagnostics(self):
        script = (Path(__file__).parents[1] / 'read_wps.py')
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'in.rtf'
            source.write_bytes(br'{\rtf1{\header omitted}\pard\outlinelevel0 Topic\par\pard Body\par\outlinelevel0 Topic\par}')
            result = run_task_cli([sys.executable, '-I', '-S', '-B', str(script), str(source), '--section', 'Topic', '--reading-mode', 'standard'],
                                    capture_output=True, text=True)
            data = json.loads(result.stdout)
            self.assertEqual(result.returncode, 3)
            self.assertEqual(data['selection_status'], 'ambiguous')
            self.assertEqual([item['index'] for item in data['candidates']], [1, 3])
            self.assertTrue(data['reading_assessment']['issues_summary'])

    def test_simple_field_cache_and_carriage_return_are_preserved(self):
        body = ('<w:p><w:hyperlink><w:ins><w:r><w:t>A</w:t><w:cr/><w:t>B</w:t></w:r></w:ins></w:hyperlink>'
                '<w:fldSimple w:instr="DATE"><w:r><w:t>Cached</w:t></w:r></w:fldSimple>'
                '<w:moveFrom><w:r><w:t>OLD</w:t></w:r></w:moveFrom>'
                '<w:moveTo><w:sdt><w:sdtContent><w:r><w:t>NEW</w:t></w:r></w:sdtContent></w:sdt></w:moveTo></w:p>')
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / 'in.docx', Path(directory) / 'out.wps'
            source.write_bytes(package(body))
            result = task_api(convert_docx_to_wps_rtf, source, target)
            self.assertEqual(result['status'], 'partial', result)
            self.assertEqual(read_bytes(target.read_bytes(), reading_mode='standard')['text'], 'A\nBCachedNEW')
            self.assertEqual(result['source_readback']['reader_status'], 'partial')
            self.assertTrue(result['source_readback'].get('issues') or result['source_readback'].get('diagnostics'))

    def test_projection_retains_partial_omissions_and_diagnostics(self):
        source = {'status': 'partial', 'partial': True, 'issues': [{'code': 'gap'}],
                  'omitted_regions': [{'type': 'object'}], 'reading_assessment': {'outcome': 'partial'},
                  'paragraphs': [{'text': 'Topic', 'outline_level': 0}, {'text': 'Body'}]}
        for output in (project_headings(source), project_paragraph_range(source, '1:1'), project_section(source, 'Topic')):
            self.assertEqual(output['issues'], source['issues'])
            self.assertEqual(output['omitted_regions'], source['omitted_regions'])
            self.assertEqual(output['status'], 'partial')
            self.assertEqual(output['reading_assessment']['outcome'], 'partial')

    def test_structural_headings_and_duplicate_disambiguation(self):
        source = {'status': 'ok', 'paragraphs': [{'text': 'Topic', 'outline_level': 0}, {'text': 'Body Topic'},
                                               {'text': 'Topic', 'outline_level': 0}, {'text': 'Second'}]}
        ambiguous = project_section(source, 'Topic')
        self.assertEqual(ambiguous['selection_status'], 'ambiguous')
        self.assertEqual([item['index'] for item in ambiguous['candidates']], [1, 3])
        self.assertEqual(project_section(source, 'Topic', 3)['text'], 'Topic\nSecond')
        self.assertEqual(project_section(source, 'Body Topic')['status'], 'not_found')

    def test_rtf_stored_outline_outranks_numbering_heuristic(self):
        data = b'{\\rtf1\\pard\\outlinelevel1 Plain heading\\par\\pard Body\\par}'
        headings = project_headings(read_bytes(data, reading_mode='standard'))['headings']
        self.assertEqual((headings[0]['text'], headings[0]['level'], headings[0]['basis']), ('Plain heading', 2, 'stored_outline'))

    def test_hyperlinks_controls_and_accepted_revisions_keep_text(self):
        body = ('<w:p><w:r><w:t>A</w:t></w:r><w:hyperlink><w:r><w:t>B</w:t></w:r></w:hyperlink>'
                '<w:sdt><w:sdtContent><w:r><w:t>C</w:t></w:r></w:sdtContent></w:sdt>'
                '<w:ins><w:r><w:t>D</w:t></w:r></w:ins><w:del><w:r><w:delText>DROP</w:delText></w:r></w:del></w:p>'
                '<w:sdt><w:sdtContent><w:p><w:r><w:t>Z</w:t></w:r></w:p></w:sdtContent></w:sdt>')
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / 'in.docx', Path(directory) / 'out.wps'
            source.write_bytes(package(body))
            result = task_api(convert_docx_to_rtf_wps, str(source), str(target))
            self.assertEqual(read_bytes(target.read_bytes(), reading_mode='standard')['text'], 'ABCD\nZ')
            self.assertEqual(result['source_content_comparison'], 'normalized-readable-main-text-matched')

    def test_style_chain_direct_override_and_page_size(self):
        styles = ('<w:style w:type="paragraph" w:styleId="Base"><w:pPr><w:spacing w:line="560" w:lineRule="exact"/>'
                  '<w:jc w:val="center"/><w:ind w:firstLine="400"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:sz w:val="40"/><w:b/></w:rPr></w:style>'
                  '<w:style w:type="paragraph" w:styleId="Custom"><w:basedOn w:val="Base"/>'
                  '<w:pPr><w:spacing w:after="120"/></w:pPr></w:style>')
        body = ('<w:p><w:pPr><w:pStyle w:val="Custom"/></w:pPr><w:r><w:rPr><w:b w:val="0"/></w:rPr><w:t>Heading</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="Custom"/><w:jc w:val="right"/></w:pPr><w:r><w:t>Override</w:t></w:r></w:p>'
                '<w:sectPr><w:pgSz w:w="15840" w:h="12240"/></w:sectPr>')
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / 'in.docx', Path(directory) / 'out.wps'
            source.write_bytes(styled_package(body, styles))
            document = parse_docx_to_rtf_doc(str(source))
            paragraph = document.elements[0]
            self.assertEqual([item.align for item in document.elements], ['center', 'right'])
            self.assertEqual((paragraph.line_spacing_exact_pt, paragraph.first_line_indent_pt), (28, 20))
            self.assertEqual((paragraph.runs[0].size_pt, paragraph.runs[0].bold), (20, False))
            self.assertEqual(project_headings(read_bytes(source.read_bytes(), reading_mode='standard'))['headings'][0]['level'], 1)
            result = task_api(convert_docx_to_rtf_wps, str(source), str(target))
            self.assertEqual(read_bytes(target.read_bytes(), reading_mode='standard')['page_properties']['paperw'], 15840)
            self.assertEqual(result['format_validation']['status'], 'verified_raw_controls')

    def test_content_and_format_faults_never_overwrite_target(self):
        spec = {'blocks': [{'type': 'paragraph', 'text': 'Reliable'}]}
        rendered = build_document_from_spec(spec).render()
        for wrong in (rendered.replace('Reliable', 'Relia'), rendered.replace('\\sl-560', '\\sl-561')):
            with tempfile.TemporaryDirectory() as directory:
                target = Path(directory) / 'old.wps'
                target.write_bytes(b'old')
                with patch('wps_rtf_builder.RtfDocument.render', return_value=wrong), self.assertRaises(RuntimeError):
                    task_api(create_document, spec, target)
                self.assertEqual(target.read_bytes(), b'old')
                self.assertEqual(list(Path(directory).iterdir()), [target])

    def test_conversion_valid_but_missing_text_is_not_published(self):
        with tempfile.TemporaryDirectory() as directory:
            source, target = Path(directory) / 'in.docx', Path(directory) / 'out.wps'
            source.write_bytes(package('<w:p><w:r><w:t>Original</w:t></w:r></w:p>'))
            target.write_bytes(b'old')
            wrong = build_document_from_spec({'blocks': [{'type': 'paragraph', 'text': 'Missing'}]}).render()
            with patch('wps_rtf_builder.RtfDocument.render', return_value=wrong):
                result = task_api(convert_docx_to_wps_rtf, source, target)
            self.assertEqual(result['status'], 'error')
            self.assertEqual(target.read_bytes(), b'old')
            self.assertEqual(sorted(item.name for item in Path(directory).iterdir()), ['in.docx', 'out.wps'])


class StyleAndEnvironmentTests(unittest.TestCase):
    def test_page_control_fault_preserves_target(self):
        spec = {'blocks': [{'type': 'paragraph', 'text': 'Page check'}]}
        rendered = build_document_from_spec(spec).render()
        wrong = rendered.replace('\\paperw11906', '\\paperw11907')
        self.assertNotEqual(rendered, wrong)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'old.wps'
            target.write_bytes(b'old')
            with patch('wps_rtf_builder.RtfDocument.render', return_value=wrong), self.assertRaises(RuntimeError):
                task_api(create_document, spec, target)
            self.assertEqual(target.read_bytes(), b'old')

    def test_embedded_newline_is_not_a_new_paragraph(self):
        document = build_document_from_spec({'blocks': [{'type': 'paragraph', 'text': 'A\nB'}]})
        rendered = document.render()
        self.assertIn('A\\line B', rendered)
        result = read_bytes(rendered.encode('ascii'), reading_mode='standard')
        self.assertEqual([item['text'] for item in result['paragraphs']], ['A\nB'])

    def test_style_cycle_is_bounded_and_reports_metadata(self):
        from xml.etree.ElementTree import fromstring
        from wps_word_styles import WordStyles
        styles = fromstring(f'<w:styles xmlns:w="{W}"><w:style w:styleId="A"><w:basedOn w:val="A"/></w:style></w:styles>')
        resolver = WordStyles(styles)
        self.assertEqual(len(resolver.chain('A')), 1)
        self.assertEqual(resolver.issues[0]['code'], 'word_style_inheritance_unresolved')

    def test_style_toggle_and_direct_override(self):
        from xml.etree.ElementTree import fromstring
        from wps_word_styles import WordStyles
        styles = fromstring(f'<w:styles xmlns:w="{W}"><w:style w:styleId="A"><w:rPr><w:b/></w:rPr></w:style>'
                            '<w:style w:styleId="B"><w:basedOn w:val="A"/><w:rPr><w:b/></w:rPr></w:style></w:styles>')
        paragraph = fromstring(f'<w:p xmlns:w="{W}"><w:pPr><w:pStyle w:val="B"/></w:pPr><w:r><w:t>x</w:t></w:r></w:p>')
        resolver = WordStyles(styles)
        run = paragraph.find(f'{{{W}}}r')
        self.assertEqual(resolver.properties(paragraph, run).find(f'{{{W}}}b').get(f'{{{W}}}val'), 'false')
        run.insert(0, fromstring(f'<w:rPr xmlns:w="{W}"><w:b/></w:rPr>'))
        self.assertEqual(resolver.properties(paragraph, run).find(f'{{{W}}}b').get(f'{{{W}}}val'), 'true')

    def test_rtf_check_does_not_probe_external_backend(self):
        from export_wps import check_environment
        with patch('export_wps.find_soffice', side_effect=AssertionError('external probe')):
            self.assertEqual(check_environment(backend='rtf')['status'], 'environment-ok')

    def test_final_paragraph_retains_outline(self):
        result = read_bytes(br'{\rtf1\ansi\outlinelevel0 Title}', reading_mode='standard')
        self.assertEqual(project_headings(result)['headings'][0]['text'], 'Title')


if __name__ == '__main__':
    unittest.main()
