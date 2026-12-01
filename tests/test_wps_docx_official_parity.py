"""Repository regression for the WPS official preset with independent values."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/wps/scripts'))
import wps_rtf_builder as wps


class OfficialParityTests(unittest.TestCase):
    def test_defaults_follow_explicit_wps_official_contract(self):
        blocks = [{'type': 'title', 'text': '标题'}, {'type': 'subtitle', 'text': '副标题'}]
        blocks += [{'type': 'heading', 'level': level, 'text': f'标题{level}'} for level in range(1, 5)]
        blocks += [{'type': 'paragraph', 'text': '正文 ABC 123'}]
        document = wps.build_document_from_spec({'blocks': blocks})
        expected_roles = (
            ('title', '标题'), ('subtitle', '副标题'), ('title_gap', ''),
            ('heading1', '标题1'), ('heading2', '标题2'),
            ('heading3', '标题3'), ('heading4', '标题4'), ('body', '正文 ABC 123'),
        )
        actual_texts = [''.join(run.text for run in paragraph.runs) for paragraph in document.elements]
        self.assertEqual(actual_texts, [text for _, text in expected_roles])
        self.assertEqual((document.page_width_twips, document.page_height_twips), (11906, 16838))
        self.assertEqual((document.margin_top_twips, document.margin_bottom_twips), (1440, 1440))
        self.assertEqual((document.margin_left_twips, document.margin_right_twips), (1797, 1485))
        self.assertFalse(document.page_numbering)
        self.assertNotIn(r'\fldinst PAGE', document.render())

        expected_styles = {
            'title': (9, 5, 18, 'center', 0),
            'subtitle': (9, 5, 18, 'center', 0),
            'heading1': (1, 5, 16, 'left', 0),
            'heading2': (10, 5, 16, 'left', 0),
            'heading3': (8, 5, 16, 'left', 0),
            'heading4': (8, 5, 16, 'left', 0),
            'body': (8, 5, 16, 'justify', 2),
        }
        by_role = {role: paragraph for (role, _), paragraph in zip(expected_roles, document.elements)}
        for role, (font, latin_font, size, align, indent) in expected_styles.items():
            paragraph = by_role[role]
            with self.subTest(style=role):
                run = paragraph.runs[0]
                self.assertEqual((run.font, run.latin_font, run.size_pt, run.bold),
                                 (font, latin_font, size, False))
                self.assertEqual((paragraph.align, paragraph.first_line_indent_chars), (align, indent))
                self.assertEqual((paragraph.space_before_pt, paragraph.space_after_pt), (0.0, 0.0))
                self.assertEqual(paragraph.line_spacing_exact_pt, 28.0)
                self.assertIsNone(paragraph.line_spacing_mult)
                if role in ('title', 'subtitle'):
                    self.assertIsNone(paragraph.outline_level)
                if role == 'body':
                    self.assertIn(r'\pard\qj', paragraph.to_rtf())
                if role.startswith('heading'):
                    level = int(role[-1]) - 1
                    self.assertEqual(paragraph.outline_level, level)
                    self.assertIn(f'\\outlinelevel{level}', paragraph.to_rtf())

        gap = by_role['title_gap']
        self.assertEqual((gap.align, gap.line_spacing_exact_pt), ('left', 28.0))
        self.assertEqual((gap.space_before_pt, gap.space_after_pt, gap.first_line_indent_chars), (0.0, 0.0, 0.0))
        self.assertIsNone(gap.outline_level)
        self.assertIn(r'\sl-560\slmult0', gap.to_rtf())

    def test_official_table_rows_are_kept_together(self):
        spec = {'blocks': [{'type': 'table', 'rows': [['表头'], ['内容']]}]}
        table = wps.build_document_from_spec(spec).elements[0]
        self.assertEqual(len(table.rows), 2)
        for row, (bold, align) in zip(table.rows, ((True, 'center'), (False, 'left'))):
            paragraph = row.cells[0].paragraphs[0]
            run = paragraph.runs[0]
            self.assertEqual((run.font, run.latin_font, run.size_pt, run.bold), (8, 5, 16, bold))
            self.assertEqual(paragraph.align, align)
            self.assertEqual(paragraph.line_spacing_exact_pt, 28)
            self.assertIsNone(paragraph.line_spacing_mult)
            self.assertTrue(row.keep_together)


if __name__ == '__main__':
    unittest.main()
