"""Synthetic XML and object checks for creation typography and preset layers."""

from copy import deepcopy
from io import BytesIO
from docx import Document
from docx.shared import Pt
from pathlib import Path
import sys
import unittest

SCRIPT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_ROOT))

from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml.ns import qn
from tl_create import build_document


def build(**options):
    """Create an in-memory document without external images."""
    return build_document(options, lambda _path: b'')


class CreationStylesTests(unittest.TestCase):
    def test_native_role_links_and_no_baked_in_defaults(self):
        """Save/reopen preserves role links and allows later style changes."""
        document = build(styles={'body': {'size_pt': 13}}, blocks=[
            {'type': 'paragraph', 'text': 'inherited'},
            {'type': 'paragraph', 'text': 'local', 'format': {'size_pt': 17}},
            {'type': 'heading', 'level': 1, 'text': 'heading'},
            {'type': 'table', 'header': True, 'rows': [['header'], ['body']]},
        ])
        document.styles['Body Text'].font.size = Pt(19)
        document.styles['Normal'].paragraph_format.right_indent = Pt(23)
        stream = BytesIO()
        document.save(stream)
        reopened = Document(BytesIO(stream.getvalue()))
        first, local, heading = reopened.paragraphs[:3]
        self.assertEqual(first.style.style_id, 'BodyText')
        self.assertEqual(first.style.base_style.style_id, 'Normal')
        self.assertIsNone(first.runs[0].font.size)
        self.assertEqual(first.style.font.size.pt, 19)
        self.assertEqual(local.runs[0].font.size.pt, 17)
        self.assertIsNone(first.paragraph_format.right_indent)
        self.assertIsNone(first.style.paragraph_format.right_indent)
        self.assertEqual(first.style.base_style.paragraph_format.right_indent.pt, 23)
        self.assertEqual(heading.style.style_id, 'Heading1')
        self.assertEqual(heading.style.element.pPr.find(qn('w:outlineLvl')).get(qn('w:val')), '0')
        self.assertEqual(reopened.tables[0].cell(0, 0).paragraphs[0].style.style_id, 'TableHeader')
        self.assertEqual(reopened.tables[0].cell(1, 0).paragraphs[0].style.style_id, 'TableBody')

    def test_local_run_font_override_does_not_bake_other_fonts(self):
        """An East Asian override keeps Latin font and size inherited."""
        paragraph = build(styles={'body': {'font_latin': 'Arial', 'size_pt': 14}}, blocks=[{
            'type': 'paragraph', 'runs': [{'text': 'A', 'font_east_asia': '宋体'}],
        }]).paragraphs[0]
        run = paragraph.runs[0]
        self.assertEqual(run._r.rPr.rFonts.get(qn('w:eastAsia')), '宋体')
        self.assertIsNone(run.font.name)
        self.assertIsNone(run.font.size)
        self.assertEqual(paragraph.style.font.name, 'Arial')
        self.assertEqual(paragraph.style.font.size.pt, 14)


    def test_official_indent_tracks_font_size_and_allows_local_override(self):
        for options in ({}, {'theme': 'official'}, {'profile': 'official-basic'}):
            with self.subTest(options=options):
                document = build(**options, styles={'body': {'size_pt': 20}}, blocks=[
                    {'type': 'paragraph', 'text': '大号正文'},
                    {'type': 'paragraph', 'text': '明确磅值', 'format': {'first_line_indent_pt': 18}},
                ])
                stream = BytesIO()
                document.save(stream)
                first, local = Document(BytesIO(stream.getvalue())).paragraphs
                self.assertEqual(first.style.element.pPr.ind.get(qn('w:firstLineChars')), '200')
                self.assertIsNone(first.style.element.pPr.ind.get(qn('w:firstLine')))
                self.assertEqual(first.style.font.size.pt, 20)
                self.assertEqual(local._p.pPr.ind.get(qn('w:firstLine')), '360')

    def test_official_titles_have_no_template_decoration_and_keep_next(self):
        document = build(blocks=[{'type': 'title', 'text': '标题'}])
        for name in ('Title', 'Subtitle'):
            style = document.styles[name]
            self.assertEqual(style.next_paragraph_style.style_id, 'BodyText')
            self.assertTrue(style.paragraph_format.keep_with_next)
            self.assertIsNone(style.element.pPr.find(qn('w:pBdr')))
            for tag in ('i', 'iCs', 'spacing', 'kern'):
                self.assertIsNone(style.element.rPr.find(qn('w:' + tag)))
        for level in range(1, 5):
            style = document.styles[f'Heading {level}']
            self.assertTrue(style.paragraph_format.keep_with_next)
            self.assertIsNone(style.paragraph_format.keep_together)
            self.assertIsNone(style.paragraph_format.widow_control)
            self.assertEqual(style.element.pPr.outlineLvl.val, level - 1)
        self.assertTrue(build(profile='official-basic', blocks=[{'type': 'paragraph', 'text': '正文'}])
                        .styles['Heading 1'].paragraph_format.keep_together)
        self.assertFalse(build(styles={'title': {'keep_with_next': False}}, blocks=[
            {'type': 'title', 'text': '标题'}]).styles['Title'].paragraph_format.keep_with_next)

    def test_profile_body_and_explicit_overrides(self):
        spec = {'profile': 'academic', 'styles': {'body': {'size_pt': 13}},
                'blocks': [{'type': 'paragraph', 'text': '正文', 'format': {'space_after_pt': 7}}]}
        before = deepcopy(spec)
        paragraph = build(**spec).paragraphs[0]
        self.assertEqual(spec, before)
        self.assertEqual(paragraph.style.font.size.pt, 13)
        self.assertEqual(paragraph.style.paragraph_format.line_spacing, 1.5)
        self.assertEqual(paragraph.paragraph_format.space_after.pt, 7)
        self.assertTrue(paragraph.style.paragraph_format.widow_control)
        self.assertEqual(paragraph.style.element.pPr.ind.get(qn('w:firstLineChars')), '200')

    def test_precedence_and_run_font_channels(self):
        paragraph = build(styles={'body': {'size_pt': 13, 'bold': True, 'align': 'right'}}, blocks=[{
            'type': 'paragraph', 'format': {'size_pt': 15, 'font_east_asia': '宋体', 'font_latin': 'Arial'},
            'align': 'center', 'runs': [{'text': '中文 A', 'font': 'Calibri', 'font_east_asia': '仿宋', 'bold': False},
                                     {'text': '第二段', 'size_pt': 17}],
        }]).paragraphs[0]
        self.assertEqual(paragraph.alignment, WD_ALIGN_PARAGRAPH.CENTER)
        first, second = paragraph.runs
        self.assertEqual(first.font.size.pt, 15)
        self.assertFalse(first.bold)
        self.assertEqual(first._r.rPr.rFonts.get(qn('w:eastAsia')), '仿宋')
        self.assertEqual(first.font.name, 'Calibri')
        self.assertEqual(second.font.name, 'Arial')
        self.assertEqual(second.font.size.pt, 17)

    def test_field_and_tab_run_offsets(self):
        paragraph = build(styles={'body': {'size_pt': 12}}, blocks=[{
            'type': 'paragraph', 'runs': [{'field': 'PAGE'}, {'tab': True}, {'text': 'A', 'size_pt': 19},
                                        {'field': 'NUMPAGES', 'display': '1'}, {'text': 'B', 'bold': True}],
        }]).paragraphs[0]
        runs = [run for run in paragraph.runs if run.text in ('A', 'B')]
        self.assertEqual(runs[0].font.size.pt, 19)
        self.assertTrue(runs[1].bold)

    def test_fixed_spacing_replaces_profile_multiple(self):
        paragraph = build(profile='academic', styles={'body': {'line_spacing_pt': 24}},
                          blocks=[{'type': 'paragraph', 'text': 'A'}]).paragraphs[0]
        self.assertEqual(paragraph.style.paragraph_format.line_spacing_rule, WD_LINE_SPACING.EXACTLY)
        self.assertEqual(paragraph.style.paragraph_format.line_spacing.pt, 24)

    def test_character_indent_and_hanging_are_exclusive_across_layers(self):
        paragraph = build(profile='academic', blocks=[{'type': 'paragraph', 'text': 'A',
                           'format': {'hanging_indent_pt': 12, 'left_indent_pt': 24}}]).paragraphs[0]
        self.assertEqual(paragraph.paragraph_format.first_line_indent.pt, -12)
        self.assertEqual(paragraph.paragraph_format.left_indent.pt, 24)
        self.assertEqual(paragraph._p.pPr.ind.get(qn('w:firstLineChars')), '0')

    def test_business_profile_page_and_table(self):
        document = build(profile='business-report', page={'margin_mm': 20, 'margin_top_mm': 25},
                         blocks=[{'type': 'table', 'header': True, 'rows': [['标题'], ['内容']]}])
        section = document.sections[0]
        self.assertAlmostEqual(section.top_margin.mm, 25, delta=0.02)
        self.assertAlmostEqual(section.left_margin.mm, 20, delta=0.02)
        paragraph = document.tables[0].cell(1, 0).paragraphs[0]
        self.assertEqual(paragraph.style.font.size.pt, 10.5)
        self.assertTrue(paragraph.style.paragraph_format.keep_together)

    def test_profiles_and_explicit_theme(self):
        for profile in ('official-basic', 'business-report', 'academic', 'presentation-material'):
            with self.subTest(profile=profile):
                build(profile=profile, blocks=[{'type': 'heading', 'level': 1, 'text': 'A'}])
        paragraph = build(profile='academic', theme='official', blocks=[{'type': 'paragraph', 'text': 'A'}]).paragraphs[0]
        self.assertEqual(paragraph.style.element.rPr.rFonts.get(qn('w:eastAsia')), '仿宋_GB2312')
        self.assertEqual(paragraph.style.font.size.pt, 12)

    def test_page_dimensions_orientation_and_cm_compatibility(self):
        section = build(page={'width_mm': 148, 'height_mm': 210, 'orientation': 'landscape',
                              'margins_cm': {'top': 1}, 'margin_top_mm': 10}, blocks=[]).sections[0]
        self.assertAlmostEqual(section.page_width.mm, 210, delta=0.02)
        self.assertAlmostEqual(section.page_height.mm, 148, delta=0.02)
        self.assertAlmostEqual(section.top_margin.mm, 10, delta=0.02)

    def test_section_millimetre_dimensions_and_margins(self):
        document = build(blocks=[{'type': 'paragraph', 'text': 'A'},
                                {'type': 'section_break', 'width_mm': 148, 'height_mm': 210,
                                 'orientation': 'landscape', 'margin_mm': 15, 'margin_left_mm': 20},
                                {'type': 'paragraph', 'text': 'B'}])
        section = document.sections[1]
        self.assertAlmostEqual(section.page_width.mm, 210, delta=0.02)
        self.assertAlmostEqual(section.page_height.mm, 148, delta=0.02)
        self.assertAlmostEqual(section.left_margin.mm, 20, delta=0.02)
        self.assertAlmostEqual(section.right_margin.mm, 15, delta=0.02)
        self.assertAlmostEqual(document.sections[0].page_width.mm, 210, delta=0.02)
        with self.assertRaises(ValueError):
            build(blocks=[{'type': 'section_break', 'width_mm': 10}])

    def test_invalid_page_inputs(self):
        for page in ({'width_mm': True}, {'height_mm': float('nan')}, {'margin_mm': -1},
                     {'width_mm': 10}, {'margin_mm': 999},
                     {'margin_top_mm': 10, 'margins_cm': {'top': 2}}):
            with self.subTest(page=page), self.assertRaises(ValueError):
                build(page=page, blocks=[])

    def test_invalid_format_inputs(self):
        for formatting in ({'bold': 1}, {'size_pt': float('inf')}, {'align': []}, {'unknown': 1},
                           {'font_latin': ''}, {'color': '#000000'}, {'line_spacing_pt': 20, 'line_spacing_multiple': 1.2},
                           {'first_line_chars': 1, 'hanging_indent_pt': 2}):
            with self.subTest(formatting=formatting), self.assertRaises(ValueError):
                build(blocks=[{'type': 'paragraph', 'text': 'A', 'format': formatting}])

    def test_unknown_profile_and_styles_rejected(self):
        for options in ({'profile': 'custom'}, {'profile': []}, {'styles': {'custom': {}}}, {'styles': None}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                build(blocks=[], **options)

    def test_reference_blocks_and_missing_target(self):
        document = build(blocks=[{'type': 'heading', 'level': 1, 'text': 'A', 'bookmark': 'Target'},
                                 {'type': 'reference', 'bookmark': 'Target', 'kind': 'page', 'prefix': '见第', 'suffix': '页'}])
        paragraph = document.paragraphs[1]
        self.assertEqual(paragraph.text, '见第页')
        self.assertEqual([node.text for node in paragraph._p.iter(qn('w:instrText'))], [' PAGEREF Target '])
        self.assertEqual(paragraph.paragraph_format.first_line_indent.pt, 0)
        with self.assertRaises(ValueError):
            build(blocks=[{'type': 'reference', 'bookmark': 'Missing'}])

    def test_subtitle_spacing_and_no_automatic_page_break(self):
        paragraph = build(blocks=[{'type': 'subtitle', 'text': 'A'}]).paragraphs[0]
        self.assertEqual(paragraph.style.paragraph_format.space_after.pt, 0)
        self.assertEqual(paragraph.style.font.size.pt, 18)
        self.assertIsNone(paragraph.paragraph_format.page_break_before)

    def test_title_gap_before_addressee_is_written_and_verified(self):
        """Save and reopen a title followed by an ordinary addressee paragraph."""
        from tl_docx import create_verified_bytes

        title = {'type': 'title', 'text': '关于报送材料的通知'}
        subtitle = {'type': 'subtitle', 'text': '第一批'}
        addressee = {'type': 'paragraph', 'text': '各部门、各分支机构：'}
        for titles in ([title], [title, subtitle], [subtitle]):
            with self.subTest(titles=titles):
                spec = {'blocks': [*titles, addressee]}
                data, receipt = create_verified_bytes(spec, lambda _path: b'')
                self.assertEqual(receipt['content_verification']['status'], 'verified')
                paragraphs = Document(BytesIO(data)).paragraphs
                self.assertEqual([p.text for p in paragraphs], [*(block['text'] for block in titles), '', addressee['text']])
                gap = paragraphs[-2]
                self.assertEqual(gap.style.style_id, 'BodyText')
                self.assertEqual(gap.style.paragraph_format.line_spacing, Pt(28))
                self.assertEqual(gap.style.paragraph_format.line_spacing_rule, WD_LINE_SPACING.EXACTLY)

    def test_title_gap_precedes_various_blocks_and_uses_theme_body_spacing(self):
        """A title can be followed by a heading, numbered item, or table."""
        for theme, expected_spacing in (('business', 1.25), ('academic', 1.25)):
            for block in ({'type': 'heading', 'level': 2, 'text': '工作要求'},
                          {'type': 'list', 'ordered': True, 'items': ['报送材料']},
                          {'type': 'table', 'rows': [['项目']]},
                          {'type': 'official_signature', 'issuer': '办公室', 'date': '2026年12月10日'}):
                with self.subTest(theme=theme, block=block):
                    document = build(theme=theme, blocks=[{'type': 'title', 'text': '通知'}, block])
                    elements = document.element.body
                    self.assertEqual(elements[1].tag, qn('w:p'))
                    self.assertFalse(elements[1].xpath('.//w:t'))
                    self.assertEqual(document.paragraphs[1].style.paragraph_format.line_spacing, expected_spacing)
                    self.assertEqual(elements[2].tag, qn('w:tbl' if block['type'] == 'table' else 'w:p'))

    def test_title_gap_respects_explicit_blank_and_pagination(self):
        """A manual gap or page boundary supplies the separation."""
        title = {'type': 'title', 'text': '通知'}
        body = {'type': 'paragraph', 'text': '各部门：'}
        rich_blank = {'type': 'paragraph', 'runs': [{'text': ''}, {'text': '　'}]}
        for options, blocks, expected_count in (
            ({}, [title, rich_blank, body], 3),
            ({}, [title, {'type': 'page_break'}, body], 3),
            ({}, [title, {'type': 'section_break'}, body], 3),
            ({}, [title, {**body, 'page_break_before': True}], 2),
            ({}, [title, {**body, 'format': {'page_break_before': True}}], 2),
            ({'styles': {'body': {'page_break_before': True}}}, [title, body], 2),
            ({'styles': {'body': {'page_break_before': True}}}, [title, {**body, 'page_break_before': False}], 3),
        ):
            with self.subTest(options=options, blocks=blocks):
                self.assertEqual(len(build(**options, blocks=blocks).paragraphs), expected_count)

    def test_default_body_alignment_is_justify_and_overridable(self):
        cases = (
            {}, {'theme': 'official'}, {'theme': 'business'}, {'theme': 'academic'},
            {'profile': 'official-basic'}, {'profile': 'business-report'},
            {'profile': 'academic'}, {'profile': 'presentation-material'},
        )
        for options in cases:
            with self.subTest(options=options):
                document = build(**options, blocks=[
                    {'type': 'title', 'text': '标题'},
                    {'type': 'heading', 'level': 1, 'text': '一、概况'},
                    {'type': 'paragraph', 'text': '正文'},
                    {'type': 'table', 'header': True, 'rows': [['表头'], ['单元格']]},
                ])
                body_style = document.styles['Body Text']
                self.assertEqual(body_style.paragraph_format.alignment, WD_ALIGN_PARAGRAPH.JUSTIFY)
                self.assertEqual(body_style.element.pPr.find(qn('w:jc')).get(qn('w:val')), 'both')
                self.assertEqual(document.styles['Heading 1'].paragraph_format.alignment, WD_ALIGN_PARAGRAPH.LEFT)
                self.assertEqual(document.styles['Table Body'].paragraph_format.alignment, WD_ALIGN_PARAGRAPH.LEFT)
                self.assertEqual(document.styles['Title'].paragraph_format.alignment, WD_ALIGN_PARAGRAPH.CENTER)
                self.assertEqual(document.styles['Table Header'].paragraph_format.alignment, WD_ALIGN_PARAGRAPH.CENTER)
        overridden = build(styles={'body': {'align': 'left'}}, blocks=[
            {'type': 'paragraph', 'text': '覆盖样式'},
            {'type': 'paragraph', 'text': '块级对齐', 'align': 'center'},
        ])
        self.assertEqual(overridden.styles['Body Text'].paragraph_format.alignment, WD_ALIGN_PARAGRAPH.LEFT)
        self.assertEqual(overridden.paragraphs[1].alignment, WD_ALIGN_PARAGRAPH.CENTER)
        local_left = build(blocks=[{'type': 'paragraph', 'text': '局部左对齐', 'align': 'left'}]).paragraphs[0]
        self.assertEqual(local_left.alignment, WD_ALIGN_PARAGRAPH.LEFT)

    def test_east_asia_font_hint_and_language_defaults(self):
        document = build(blocks=[
            {'type': 'title', 'text': '标题'},
            {'type': 'subtitle', 'text': '副标题'},
            {'type': 'heading', 'level': 1, 'text': '一级'},
            {'type': 'paragraph', 'runs': [{'text': '显式', 'font_east_asia': '宋体'}, {'text': '混合', 'font': '黑体'}]},
            {'type': 'table', 'header': True, 'rows': [['表头'], ['内容']]},
        ])
        for style_name in ('Normal', 'Body Text', 'Title', 'Subtitle',
                           'Heading 1', 'Heading 2', 'Heading 3', 'Heading 4',
                           'Table Body', 'Table Header'):
            fonts = document.styles[style_name].element.rPr.find(qn('w:rFonts'))
            self.assertEqual(fonts.get(qn('w:hint')), 'eastAsia', style_name)
        for run in document.paragraphs[4].runs:
            self.assertEqual(run._r.rPr.rFonts.get(qn('w:hint')), 'eastAsia')
        doc_defaults = document.styles.element.find(qn('w:docDefaults'))
        lang = doc_defaults.find(f"{qn('w:rPrDefault')}/{qn('w:rPr')}/{qn('w:lang')}")
        self.assertEqual(lang.get(qn('w:eastAsia')), 'zh-CN')
        theme_lang = document.settings.element.find(qn('w:themeFontLang'))
        self.assertEqual(theme_lang.get(qn('w:eastAsia')), 'zh-CN')

    def test_chinese_double_quotes_normalized_across_blocks_and_verified(self):
        from tl_docx import create_verified_bytes
        spec = {
            'header': '关于"示范区"建设的说明',
            'footer': '第"一"部分',
            'blocks': [
                {'type': 'title', 'text': '关于"数字化"转型的通知'},
                {'type': 'heading', 'level': 1, 'text': '一、"试点"要求'},
                {'type': 'paragraph', 'text': '推进"高质量发展"，强化"安全"底线。'},
                {'type': 'paragraph', 'runs': [
                    {'text': '围绕"'},
                    {'text': '重点', 'bold': True},
                    {'text': '"任务开展。'},
                ]},
                {'type': 'list', 'ordered': False, 'items': ['落实"首问负责"制']},
                {'type': 'table', 'caption': '表1 "试点"清单', 'header': True,
                 'rows': [['"指标"', '说明'], ['完成率', '达到"优秀"水平']]},
                {'type': 'official_signature', 'issuer': '某"办公室"', 'date': '2026年11月26日'},
            ],
        }
        before = deepcopy(spec)
        data, details = create_verified_bytes(spec, lambda _p: b'')
        self.assertEqual(spec, before)
        self.assertEqual(details['content_verification']['status'], 'verified')
        reopened = Document(BytesIO(data))
        texts = [p.text for p in reopened.paragraphs]
        self.assertEqual(texts[0], '关于\u201c数字化\u201d转型的通知')
        self.assertEqual(texts[1], '')
        self.assertEqual(texts[2], '一、\u201c试点\u201d要求')
        self.assertEqual(texts[3], '推进\u201c高质量发展\u201d，强化\u201c安全\u201d底线。')
        self.assertEqual(texts[4], '围绕\u201c重点\u201d任务开展。')
        self.assertEqual(texts[5], '落实\u201c首问负责\u201d制')
        self.assertEqual(texts[6], '表1 \u201c试点\u201d清单')
        self.assertEqual(texts[7], '某\u201c办公室\u201d')
        self.assertEqual(reopened.tables[0].cell(0, 0).text, '\u201c指标\u201d')
        self.assertEqual(reopened.tables[0].cell(1, 1).text, '达到\u201c优秀\u201d水平')
        self.assertEqual(reopened.sections[0].header.paragraphs[0].text, '关于\u201c示范区\u201d建设的说明')
        self.assertEqual(reopened.sections[0].footer.paragraphs[0].text, '第\u201c一\u201d部分')

    def test_chinese_double_quotes_preserve_exceptions_and_english_docs(self):
        preserved = [
            '屏幕尺寸为15.6"',
            '支持13" 和 15"两种规格',
            '未闭合"引号测试',
            '配置为{"a": "b"}保持原样',
            '属性w:val="both"不转换',
            '命令参数--flag="x"不转换',
            '转义\\"保留\\"原样',
            '空引号""不转换',
            "保留'单引号'不变",
        ]
        zh_doc = build(blocks=[{'type': 'paragraph', 'text': text} for text in preserved])
        self.assertEqual([p.text for p in zh_doc.paragraphs], preserved)
        en_doc = build(
            header='Project "Alpha"',
            blocks=[
                {'type': 'title', 'text': 'Annual "Review"'},
                {'type': 'paragraph', 'text': 'Use "standard" quotes in English.'},
                {'type': 'table', 'header': True, 'rows': [['"Key"'], ['"Value"']]},
            ],
        )
        self.assertEqual([p.text for p in en_doc.paragraphs], ['Annual "Review"', '', 'Use "standard" quotes in English.'])
        self.assertEqual(en_doc.tables[0].cell(0, 0).text, '"Key"')
        self.assertEqual(en_doc.sections[0].header.paragraphs[0].text, 'Project "Alpha"')


if __name__ == '__main__':
    unittest.main()
