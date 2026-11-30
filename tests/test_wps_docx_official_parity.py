"""Repository-only parity checks; neither distributed skill imports the other."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/docx/scripts'))
sys.path.insert(0, str(ROOT / 'skills/wps/scripts'))
import create_docx
import wps_rtf_builder as wps


class OfficialParityTests(unittest.TestCase):
    def assert_line_spacing_matches_style(self, paragraph, style):
        if 'line_spacing_pt' in style:
            self.assertEqual(paragraph.line_spacing_exact_pt, style['line_spacing_pt'])
            self.assertIsNone(paragraph.line_spacing_mult)
        else:
            self.assertIsNone(paragraph.line_spacing_exact_pt)
            self.assertEqual(paragraph.line_spacing_mult, style.get('line_spacing_multiple', 1.15))

    def test_defaults_follow_current_docx_preset(self):
        blocks = [{'type': 'title', 'text': '标题'}, {'type': 'subtitle', 'text': '副标题'}]
        blocks += [{'type': 'heading', 'level': level, 'text': f'标题{level}'} for level in range(1, 5)]
        blocks += [{'type': 'paragraph', 'text': '正文 ABC 123'}]
        spec = {'blocks': blocks}
        docx = create_docx._validate_spec(spec, ROOT)
        rtf = wps.build_document_from_spec(spec)
        expected_roles = (
            ('title', '标题'), ('subtitle', '副标题'), ('title_gap', ''),
            ('heading1', '标题1'), ('heading2', '标题2'),
            ('heading3', '标题3'), ('heading4', '标题4'), ('body', '正文 ABC 123'),
        )
        actual_texts = [''.join(run.text for run in paragraph.runs) for paragraph in rtf.elements]
        expected_texts = [text for _, text in expected_roles]
        self.assertEqual(len(actual_texts), len(expected_texts))
        self.assertEqual(actual_texts, expected_texts)
        self.assertEqual([index for index, text in enumerate(actual_texts) if not text], [2])
        role_by_text = {text: role for role, text in expected_roles}
        self.assertEqual(len(role_by_text), len(expected_roles))
        paragraph_by_role = {
            role_by_text[text]: paragraph
            for text, paragraph in zip(actual_texts, rtf.elements)
        }

        title_gap = paragraph_by_role['title_gap']
        self.assertEqual(title_gap.align, 'left')
        self.assertEqual(title_gap.space_before_pt, 0.0)
        self.assertEqual(title_gap.space_after_pt, 0.0)
        self.assertEqual(title_gap.first_line_indent_chars, 0.0)
        self.assertEqual(title_gap.line_spacing_exact_pt, 28.0)
        self.assertIsNone(title_gap.line_spacing_mult)
        self.assertIsNone(title_gap.outline_level)
        self.assertIn(r'\sl-560\slmult0', title_gap.to_rtf())

        page = docx['page_twips']
        self.assertEqual((rtf.page_width_twips, rtf.page_height_twips), (page['width'], page['height']))
        for edge in ('top', 'bottom', 'left', 'right'):
            self.assertEqual(getattr(rtf, 'margin_' + edge + '_twips'), page[edge])
        self.assertEqual(rtf.page_numbering, docx['page_numbers'])
        for name, _ in expected_roles:
            if name == 'title_gap':
                continue
            paragraph = paragraph_by_role[name]
            with self.subTest(style=name):
                style = docx['styles'][name]
                run = paragraph.runs[0]
                self.assertEqual(run.font, wps.FONT_MAP[style['font_east_asia'].lower()])
                self.assertEqual(run.latin_font, wps.FONT_MAP[style['font_latin'].lower()])
                self.assertEqual(run.size_pt, style['size_pt'])
                self.assertEqual(run.bold, style['bold'])
                self.assertEqual(paragraph.align, style['align'])
                self.assertEqual(paragraph.first_line_indent_chars, style['first_line_chars'])
                self.assertEqual(paragraph.space_before_pt, style['space_before_pt'])
                self.assertEqual(paragraph.space_after_pt, style['space_after_pt'])
                self.assert_line_spacing_matches_style(paragraph, style)
                if name.startswith('heading'):
                    outline_level = int(name[-1]) - 1
                    self.assertEqual(paragraph.outline_level, outline_level)
                    self.assertIn(f'\\outlinelevel{outline_level}', paragraph.to_rtf())
                if name == 'body':
                    self.assertEqual(style['align'], 'justify')
                    self.assertEqual(paragraph.align, 'justify')
                    self.assertIn(r'\pard\qj', paragraph.to_rtf())

    def test_table_fonts_and_no_row_split_follow_docx(self):
        spec = {'blocks': [{'type': 'table', 'rows': [['表头'], ['内容']]}]}
        docx = create_docx._validate_spec(spec, ROOT)
        table = wps.build_document_from_spec(spec).elements[0]
        for name, row in zip(('table_header', 'table_body'), table.rows):
            style = docx['styles'][name]
            paragraph = row.cells[0].paragraphs[0]
            self.assertEqual(paragraph.runs[0].size_pt, style['size_pt'])
            self.assertEqual(paragraph.runs[0].font, wps.FONT_MAP[style['font_east_asia'].lower()])
            self.assertEqual(style['line_spacing_pt'], 28)
            self.assert_line_spacing_matches_style(paragraph, style)
            self.assertEqual(row.keep_together, not docx['table_format']['allow_row_split'])


if __name__ == '__main__':
    unittest.main()
