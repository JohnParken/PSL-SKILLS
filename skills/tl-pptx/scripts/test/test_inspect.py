"""Tests for read-only, byte-bounded PPTX inspection in tl-pptx."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from xml.sax.saxutils import escape

SCRIPT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_ROOT))

import tl_inspect
import tl_pptx
from tl_guard import ContractError
from tl_package_guard import inspect_package


@contextlib.contextmanager
def task_directory():
    previous = Path.cwd()
    with tempfile.TemporaryDirectory() as directory:
        os.chdir(directory)
        try:
            yield Path(directory)
        finally:
            os.chdir(previous)


def _minimal_pptx(
    slide_count: int = 2,
    *,
    math_slide: int | None = None,
    chart_slide: int | None = None,
    mce_slide: int | None = None,
    notes_by_slide: dict[int, str] | None = None,
    table_slide: int | None = None,
    dtd: bool = False,
) -> bytes:
    notes_by_slide = notes_by_slide or {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        overrides = [
            '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
        ]
        sld_ids = []
        pres_rels = []
        for idx in range(1, slide_count + 1):
            rid = f'rId{idx}'
            sld_ids.append(f'<p:sldId id="{255 + idx}" r:id="{rid}"/>')
            pres_rels.append(
                f'<Relationship Id="{rid}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
                f'Target="slides/slide{idx}.xml"/>'
            )
            overrides.append(
                f'<Override PartName="/ppt/slides/slide{idx}.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            )
            shapes = [
                f'<p:sp><p:txBody><a:p><a:r><a:t>Slide {idx} body</a:t></a:r></a:p></p:txBody></p:sp>'
            ]
            if idx == math_slide:
                shapes.append(
                    '<p:sp><p:txBody><a:p>'
                    '<m:oMathPara xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
                    '<m:oMath><m:r><m:t>x+y=z</m:t></m:r></m:oMath>'
                    '</m:oMathPara></a:p></p:txBody></p:sp>'
                )
            if idx == mce_slide:
                shapes.append(
                    '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
                    '<mc:Choice xmlns:example="http://schemas.openxmlformats.org/presentationml/2006/main" Requires="example">'
                    '<p:sp><p:txBody><a:p><a:r><a:t>Choice only</a:t></a:r></a:p></p:txBody></p:sp>'
                    '</mc:Choice>'
                    '<mc:Fallback>'
                    '<p:sp><p:txBody><a:p><a:r><a:t>Fallback duplicate</a:t></a:r></a:p></p:txBody></p:sp>'
                    '</mc:Fallback>'
                    '</mc:AlternateContent>'
                )
            if idx == chart_slide:
                shapes.append(
                    '<p:graphicFrame><a:graphic><a:graphicData>'
                    '<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" r:id="rIdC1"/>'
                    '</a:graphicData></a:graphic></p:graphicFrame>'
                )
            if idx == table_slide:
                shapes.append(
                    '<p:graphicFrame><a:graphic><a:graphicData><a:tbl>'
                    '<a:tr><a:tc><a:txBody><a:p><a:r><a:t>H1</a:t></a:r></a:p></a:txBody></a:tc>'
                    '<a:tc><a:txBody><a:p><a:r><a:t>H2</a:t></a:r></a:p></a:txBody></a:tc></a:tr>'
                    '<a:tr><a:tc><a:txBody><a:p><a:r><a:t>V1</a:t></a:r></a:p></a:txBody></a:tc>'
                    '<a:tc><a:txBody><a:p><a:r><a:t>V2</a:t></a:r></a:p></a:txBody></a:tc></a:tr>'
                    '</a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
                )
            slide_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                + ('<!DOCTYPE p:sld [<!ENTITY x "1">]>' if dtd and idx == 1 else '')
                + '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f'<p:cSld><p:spTree>{"".join(shapes)}</p:spTree></p:cSld></p:sld>'
            )
            zf.writestr(f'ppt/slides/slide{idx}.xml', slide_xml.encode('utf-8'))

            s_rels = []
            if idx == chart_slide:
                s_rels.append(
                    '<Relationship Id="rIdC1" '
                    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart" '
                    'Target="../charts/chart1.xml"/>'
                )
                overrides.append(
                    '<Override PartName="/ppt/charts/chart1.xml" '
                    'ContentType="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"/>'
                )
                chart_xml = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
                    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                    '<c:chart><c:title><c:tx><c:rich><a:p><a:r><a:t>Sales</a:t></a:r></a:p></c:rich></c:tx></c:title>'
                    '<c:plotArea><c:barChart><c:ser>'
                    '<c:tx><c:strRef><c:strCache><c:pt idx="0"><c:v>Revenue</c:v></c:pt></c:strCache></c:strRef></c:tx>'
                    '<c:cat><c:strRef><c:strCache><c:pt idx="0"><c:v>Q1</c:v></c:pt></c:strCache></c:strRef></c:cat>'
                    '<c:val><c:numRef><c:f>Sheet1!$B$2</c:f>'
                    '<c:numCache><c:pt idx="0"><c:v>0002.500</c:v></c:pt></c:numCache>'
                    '</c:numRef></c:val></c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>'
                )
                zf.writestr('ppt/charts/chart1.xml', chart_xml.encode('utf-8'))
            if idx in notes_by_slide:
                s_rels.append(
                    '<Relationship Id="rIdN1" '
                    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" '
                    f'Target="../notesSlides/notesSlide{idx}.xml"/>'
                )
                overrides.append(
                    f'<Override PartName="/ppt/notesSlides/notesSlide{idx}.xml" '
                    'ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>'
                )
                notes_xml = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                    f'<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{escape(notes_by_slide[idx])}</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:notes>'
                )
                zf.writestr(f'ppt/notesSlides/notesSlide{idx}.xml', notes_xml.encode('utf-8'))
            if s_rels:
                zf.writestr(
                    f'ppt/slides/_rels/slide{idx}.xml.rels',
                    ('<?xml version="1.0" encoding="UTF-8"?>'
                     '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                     + ''.join(s_rels) + '</Relationships>').encode('utf-8'),
                )

        zf.writestr(
            '[Content_Types].xml',
            ('<?xml version="1.0" encoding="UTF-8"?>'
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             + ''.join(overrides) + '</Types>').encode('utf-8'),
        )
        zf.writestr(
            '_rels/.rels',
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="ppt/presentation.xml"/></Relationships>'.encode('utf-8'),
        )
        zf.writestr(
            'ppt/presentation.xml',
            ('<?xml version="1.0" encoding="UTF-8"?>'
             '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
             'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
             f'<p:sldIdLst>{"".join(sld_ids)}</p:sldIdLst></p:presentation>').encode('utf-8'),
        )
        zf.writestr(
            'ppt/_rels/presentation.xml.rels',
            ('<?xml version="1.0" encoding="UTF-8"?>'
             '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             + ''.join(pres_rels) + '</Relationships>').encode('utf-8'),
        )
    return buf.getvalue()


class InspectTests(unittest.TestCase):
    def test_office_compat_strips_local_targets_and_preserves_body(self):
        with task_directory() as work:
            deck = work / 'local.pptx'
            relation_path = 'ppt/slides/_rels/slide1.xml.rels'
            relative, local_file = 'attachments/sample.pdf', 'file:///C:\\reports\\sample.doc'

            def build_deck(links):
                with zipfile.ZipFile(io.BytesIO(_minimal_pptx())) as original, zipfile.ZipFile(deck, 'w') as updated:
                    for part in original.namelist():
                        updated.writestr(part, original.read(part))
                    relationships = ''.join(
                        f'<Relationship Id="rLocal{i}" Type="{tl_inspect.R_NS}/{kind}" '
                        f'Target="{escape(target)}" TargetMode="External"/>'
                        for i, (kind, target) in enumerate(links)
                    )
                    updated.writestr(relation_path, f'<Relationships xmlns="{tl_inspect.REL_NS}">'
                                                   + relationships + '</Relationships>')
                return deck.read_bytes()

            links = [('hyperlink', relative), ('hyperlink', local_file)]
            original = build_deck(links)
            with self.assertRaises(ValueError):
                inspect_package(original)
            package = inspect_package(original, omit_local_hyperlinks=True)
            self.assertEqual(package['omitted_local_hyperlinks'], 2)
            self.assertNotIn(b'rLocal', package['entries'][relation_path])

            out = io.StringIO()
            with patch.object(tl_pptx, 'environment_check'), patch('sys.stdout', out):
                code = tl_pptx.main(['inspect', deck.name, '--allow-office-compat'])
            self.assertEqual(code, 3, out.getvalue())
            report = json.loads(out.getvalue())
            self.assertEqual(report['status'], 'partial')
            self.assertEqual(report['structural_validation'], 'partial')
            self.assertEqual(report['slides'][0]['text'], ['Slide 1 body'])
            self.assertEqual(report['issues_summary']['groups']['local_hyperlink_target_omitted']['count'], 2)
            self.assertNotIn('sample.pdf', out.getvalue())
            self.assertNotIn('sample.doc', out.getvalue())
            self.assertEqual(deck.read_bytes(), original)

            for kind, target in (('hyperlink', '//example.invalid/share.pdf'), ('image', relative)):
                with self.subTest(kind=kind):
                    build_deck([*links, (kind, target)])
                    with self.assertRaises(ValueError):
                        tl_inspect.inspect_pptx(deck.name, allow_office_compat=True)

    def test_cli_inspect_is_readonly_without_write_probe_or_archive(self):
        with task_directory() as work:
            pptx_path = work / 'deck.pptx'
            pptx_path.write_bytes(_minimal_pptx(2, notes_by_slide={1: 'Speaker note'}))
            seen_write = []

            def fake_check(write=False, require_deployment=True):
                seen_write.append(write)
                return {'status': 'environment-ok', 'api_version': '1.0'}

            out = io.StringIO()
            with patch.object(tl_pptx, 'environment_check', side_effect=fake_check), \
                 patch('sys.stdout', out):
                code = tl_pptx.main(['inspect', 'deck.pptx'])
            self.assertEqual(code, 0)
            self.assertEqual(seen_write, [False])
            self.assertEqual(list(work.iterdir()), [pptx_path])
            payload = json.loads(out.getvalue())
            self.assertEqual(payload['status'], 'verified')
            self.assertEqual(payload['command'], 'inspect')
            self.assertNotIn('archive', payload)
            self.assertNotIn('source_pptx', payload)
            self.assertEqual(payload['slides'][0]['notes'], ['Speaker note'])

    def test_extracts_math_tables_chart_raw_strings_and_mce_choice(self):
        with task_directory() as work:
            (work / 'rich.pptx').write_bytes(
                _minimal_pptx(
                    3,
                    math_slide=1,
                    chart_slide=2,
                    mce_slide=2,
                    table_slide=3,
                    notes_by_slide={2: 'Chart note'},
                )
            )
            res = tl_inspect.inspect_pptx('rich.pptx', slides='1-3', notes='include')
            s1, s2, s3 = res['slides']
            self.assertIn('x+y=z', ' '.join(s1['text']))
            self.assertTrue(s1['text_assessment']['math_detected'])
            self.assertIn('Choice only', s2['text'])
            self.assertNotIn('Fallback duplicate', s2['text'])
            self.assertEqual(s2['charts'][0]['series'][0]['raw_values'], ['0002.500'])
            self.assertEqual(s2['charts'][0]['series'][0]['formula'], 'Sheet1!$B$2')
            self.assertTrue(s2['content_assessment']['has_formulas'])
            self.assertEqual(s3['tables'][0]['rows'], [['H1', 'H2'], ['V1', 'V2']])

            omitted = tl_inspect.inspect_pptx('rich.pptx', slides='2', notes='omit')
            self.assertNotIn('notes', omitted['slides'][0])
            self.assertEqual(omitted['slides'][0]['notes_paragraph_count'], 1)

    def test_literal_series_keeps_separate_categories_and_rejects_ambiguous_duplicates(self):
        chart = tl_inspect._parse_content(
            b'<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart">'
            b'<c:chart><c:plotArea><c:barChart>'
            b'<c:ser><c:cat><c:strLit><c:pt idx="0"><c:v>A</c:v></c:pt></c:strLit></c:cat>'
            b'<c:val><c:numLit><c:formatCode>0.00</c:formatCode><c:ptCount val="1"/>'
            b'<c:pt idx="0"><c:v>000.00</c:v></c:pt></c:numLit></c:val></c:ser>'
            b'<c:ser><c:cat><c:strLit><c:pt idx="0"><c:v>B</c:v></c:pt></c:strLit></c:cat>'
            b'<c:val><c:numLit><c:pt idx="0"><c:v>10</c:v></c:pt>'
            b'<c:pt idx="0"><c:v>20</c:v></c:pt><c:pt idx="2"><c:v>9.0</c:v></c:pt></c:numLit></c:val></c:ser>'
            b'</c:barChart></c:plotArea></c:chart></c:chartSpace>'
        )
        result = tl_inspect._read_chart(chart)
        self.assertNotIn('categories', result)
        first, second = result['series']
        self.assertEqual(['A', 'B'], [s['category_data']['points'][0]['value'] for s in result['series']])
        self.assertEqual(['000.00'], first['raw_values'])
        self.assertEqual(('literal', '0.00'), (first['value_data']['source'], first['value_data']['format_code']))
        self.assertEqual([{'index': 2, 'value': '9.0'}], second['value_data']['points'])
        self.assertNotIn('raw_values', second)
        self.assertIn('duplicate_point_index', result['limitations'])

    def test_modern_chart_reports_partial_and_retains_text(self):
        raw = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(_minimal_pptx(1, chart_slide=1))) as original, zipfile.ZipFile(raw, 'w') as changed:
            for name in original.namelist():
                data = original.read(name)
                if name == 'ppt/slides/slide1.xml':
                    data = data.replace(
                        b'http://schemas.openxmlformats.org/drawingml/2006/chart',
                        b'http://schemas.microsoft.com/office/drawing/2014/chartex',
                    )
                changed.writestr(name, data)
        with task_directory() as work:
            (work / 'modern.pptx').write_bytes(raw.getvalue())
            out = io.StringIO()
            with patch.object(tl_pptx, 'environment_check'), contextlib.redirect_stdout(out):
                exit_code = tl_pptx.main(['inspect', 'modern.pptx'])
            self.assertEqual(3, exit_code)
            result = json.loads(out.getvalue())
            self.assertEqual('partial', result['status'])
            grouped = result['issues_summary']['groups']['unsupported_chart_ex']
            self.assertEqual(grouped, dict(severity='warning', count=1, samples=[1], omitted_count=0))
            slide = result['slides'][0]
            self.assertEqual(slide['text'], ['Slide 1 body'])
            self.assertEqual(slide['content_assessment']['limitations'], ['unsupported_chart_ex'])

    def test_pagination_whole_slide_within_slide_summary_and_over_50_slides(self):
        with task_directory() as work:
            (work / 'large.pptx').write_bytes(_minimal_pptx(55, notes_by_slide={55: 'Last slide note'}))
            summary = tl_inspect.inspect_pptx('large.pptx', summary=True, slides='1,55')
            self.assertEqual(summary['slide_count'], 55)
            self.assertEqual([s['number'] for s in summary['slides']], [1, 55])
            self.assertEqual(summary['slides'][1]['notes_paragraphs'], 1)

            with self.assertRaises(ContractError):
                tl_inspect.inspect_pptx('large.pptx', slides='1-5', max_output_bytes=512)

            pages = []
            cursor = None
            for _ in range(100):
                page = tl_inspect.inspect_pptx('large.pptx', slides='1-5', max_output_bytes=1050, cursor=cursor)
                self.assertLessEqual(len(json.dumps(page, ensure_ascii=False).encode('utf-8')) + 1, 1050)
                pages.extend(s['number'] for s in page['slides'])
                cursor = page['pagination']['next_cursor']
                if page['pagination']['complete']:
                    break
            self.assertEqual(pages, [1, 2, 3, 4, 5])

            fragments = []
            frag_pages = 0
            cursor = None
            for _ in range(100):
                frag_page = tl_inspect.inspect_pptx(
                    'large.pptx', slides='55', max_output_bytes=1050, cursor=cursor, within_slide=True
                )
                self.assertLessEqual(len(json.dumps(frag_page, ensure_ascii=False).encode('utf-8')) + 1, 1050)
                fragments.extend(frag_page['fragments'])
                frag_pages += 1
                cursor = frag_page['pagination']['next_cursor']
                if frag_page['pagination']['complete']:
                    break
            self.assertEqual(frag_pages, 1)
            self.assertEqual(json.loads(''.join(f['text'] for f in fragments))['notes'], ['Last slide note'])

            with self.assertRaises(ContractError):
                tl_inspect.inspect_pptx('large.pptx', slides='1-5', max_output_bytes=700, cursor='0.' + 'a' * 64)

    def test_cli_default_output_is_32_kib_and_cursor_resumes(self):
        with task_directory() as work:
            notes = {i: '业务记录' * 70 for i in range(1, 46)}
            (work / 'default-budget.pptx').write_bytes(_minimal_pptx(45, notes_by_slide=notes))
            command = ['inspect', 'default-budget.pptx', '--notes', 'include']

            def invoke(args):
                out = io.StringIO()
                with patch.object(tl_pptx, 'environment_check'), contextlib.redirect_stdout(out):
                    code = tl_pptx.main(command + args)
                response = out.getvalue().encode('utf-8')
                return code, response, json.loads(response)

            seen = []
            cursor = None
            for _ in range(4):
                args = [] if cursor is None else ['--cursor', cursor]
                code, response, result = invoke(args)
                self.assertEqual(code, 0, result)
                self.assertLessEqual(len(response), 32768)
                seen.extend(slide['number'] for slide in result['slides'])
                cursor = result['pagination']['next_cursor']
                if not cursor:
                    break
            self.assertIsNone(cursor)
            self.assertEqual(seen, list(range(1, 46)))
            code, explicit, error = invoke(['--max-output-bytes', '65536'])
            self.assertEqual(code, 2)
            self.assertLessEqual(len(explicit), 32768)
            self.assertEqual(error['status'], 'error')
            self.assertIn('--max-output-bytes must not exceed 32768', error['message'])

    def test_cli_automatically_fragments_large_middle_slide_and_resumes_whole_slides(self):
        note = ('大段文本🙂"\\\\\n&<>' * 5000) + '终点'
        with task_directory() as work:
            (work / 'mixed.pptx').write_bytes(_minimal_pptx(3, notes_by_slide={2: note}))
            command = ['inspect', 'mixed.pptx', '--notes', 'include']

            def invoke(args):
                out = io.StringIO()
                with patch.object(tl_pptx, 'environment_check'), contextlib.redirect_stdout(out):
                    code = tl_pptx.main(command + args)
                response = out.getvalue().encode('utf-8')
                return code, response, json.loads(response)

            code, response, first = invoke([])
            self.assertEqual(code, 0, first)
            self.assertLessEqual(len(response), 32768)
            self.assertEqual([slide['number'] for slide in first['slides']], [1])
            cursor = first['pagination']['next_cursor']
            self.assertIsNotNone(cursor)

            fragments = []
            prior = 0
            for _ in range(30):
                code, response, page = invoke(['--cursor', cursor])
                self.assertEqual(code, 0, page)
                self.assertLessEqual(len(response), 32768)
                self.assertEqual(page['fragment_schema'], 'psl.tl_pptx.slide_json_text.v1')
                fragment, = page['fragments']
                self.assertEqual(fragment['source_slide'], 2)
                self.assertEqual(fragment['start'], prior)
                prior = fragment['end']
                fragments.append(fragment['text'])
                cursor = page['pagination']['next_cursor']
                if fragment['end'] == fragment['total']:
                    break
            self.assertTrue(cursor.startswith('auto-v1.2.0.'))
            self.assertEqual(json.loads(''.join(fragments))['notes'], [note])

            code, _, error = invoke(['--notes', 'omit', '--cursor', cursor])
            self.assertNotEqual(code, 0)
            self.assertEqual(error['status'], 'error')
            code, response, last = invoke(['--cursor', cursor])
            self.assertEqual(code, 0, last)
            self.assertLessEqual(len(response), 32768)
            self.assertEqual(last['pagination']['mode'], 'whole_slide')
            self.assertEqual([slide['number'] for slide in last['slides']], [3])
            self.assertTrue(last['pagination']['complete'])

    def test_long_unicode_note_fits_default_or_advances_under_4_kib(self):
        note = ('长备注🙂"\\&<> ' * 1500) + '尾标'
        with task_directory() as work:
            (work / 'long.pptx').write_bytes(_minimal_pptx(1, notes_by_slide={1: note}))
            expected = tl_inspect.inspect_pptx('long.pptx', max_output_bytes=500000)['slides'][0]
            kwargs = {'max_output_bytes': 4096, 'within_slide': True}
            chunks = []
            cursor = None
            prior = 0
            for _ in range(100):
                result = tl_inspect.inspect_pptx('long.pptx', cursor=cursor, **kwargs)
                self.assertLessEqual(len(tl_inspect._encoded(result).encode('utf-8')), 4096)
                fragment, = result['fragments']
                self.assertEqual(fragment['path'], ['slides', 0])
                self.assertEqual(fragment['start'], prior)
                self.assertEqual(fragment['end'] - prior, len(fragment['text']))
                chunks.append(fragment['text'])
                prior = fragment['end']
                cursor = result['pagination']['next_cursor']
                if cursor is None:
                    self.assertEqual(prior, fragment['total'])
                    break
            self.assertIsNone(cursor)
            self.assertGreater(len(chunks), 2)
            self.assertEqual(json.loads(''.join(chunks)), expected)

    def test_rejects_dtd_and_path_traversal(self):
        with task_directory() as work:
            (work / 'bad.pptx').write_bytes(_minimal_pptx(1, dtd=True))
            with self.assertRaises(ContractError):
                tl_inspect.inspect_pptx('bad.pptx')
            with self.assertRaises(ContractError):
                tl_inspect.inspect_pptx('./bad.pptx')


if __name__ == '__main__':
    unittest.main()
