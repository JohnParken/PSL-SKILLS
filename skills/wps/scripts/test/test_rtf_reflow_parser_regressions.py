"""Regression coverage for RTF grid evidence and table style reflow."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from read_wps import read_bytes
from wps_rtf_geometry import verify_tail_row_definitions
from wps_rtf_visibility import RtfVisibility


class RtfReflowParserRegressionTests(unittest.TestCase):
    def test_unmerged_unproven_grid_is_unknown_without_partial_status(self):
        source = br'{\rtf1\trowd\trleft-108\trgaph108\cellx1000\intbl A\cell\row}'
        with patch.object(RtfVisibility, 'broken_scope', autospec=True) as broken_scope:
            result = read_bytes(source, reading_mode='standard', hidden_text='exclude')

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['tables'][0]['rows'][0][0]['text'], 'A')
        self.assertEqual(result['tables'][0]['merge_geometry_status'], 'unknown')
        self.assertNotIn('rtf_merge_geometry_not_reconstructed', [item['code'] for item in result['issues']])
        broken_scope.assert_not_called()

    def test_missing_cellx_keeps_physical_table_without_geometry_issue(self):
        result = read_bytes(br'{\rtf1\intbl A\cell\row}', reading_mode='standard')

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['tables'][0]['rows'][0][0]['text'], 'A')
        self.assertNotIn('merge_geometry_status', result['tables'][0])
        self.assertNotIn('rtf_merge_geometry_not_reconstructed', [item['code'] for item in result['issues']])

    def test_interior_empty_cell_paragraph_is_retained_in_style_evidence(self):
        source = br'{\rtf1\trowd\cellx2000\pard\intbl a\par\par b\cell\row}'
        result = read_bytes(source, reading_mode='standard')
        cell = result['tables'][0]['rows'][0][0]
        style = result['tables'][0]['cell_formats'][0][0]
        paragraphs = style['paragraphs']

        styled_text = '\n'.join(
            ''.join(run.get('text', '') for run in paragraph.get('runs', []))
            for paragraph in paragraphs
        )
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(cell['text'], 'a\n\nb')
        self.assertEqual(styled_text, cell['text'])
        self.assertEqual(len(paragraphs), 3)
        self.assertEqual(paragraphs[1]['runs'][0]['text'], '')
        self.assertNotIn('format_status', style)

    def test_cell_style_trims_outer_whitespace_without_removing_inner_empty_paragraph(self):
        source = br'{\rtf1\trowd\cellx2000\pard\intbl\par  a\par\par b  \par\par\cell\row}'
        result = read_bytes(source, reading_mode='standard')
        cell = result['tables'][0]['rows'][0][0]
        style = result['tables'][0]['cell_formats'][0][0]
        styled_text = '\n'.join(
            ''.join(run.get('text', '') for run in paragraph.get('runs', []))
            for paragraph in style['paragraphs']
        )

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(cell['text'], 'a\n\nb')
        self.assertEqual(styled_text, cell['text'])
        self.assertEqual(len(style['paragraphs']), 3)

    def test_boundary_soft_line_breaks_keep_the_physical_paragraph(self):
        for cell_content in (br'\line a', br'a\line'):
            with self.subTest(cell_content=cell_content):
                source = br'{\rtf1\trowd\cellx2000\intbl ' + cell_content + br'\cell\row}'
                result = read_bytes(source, reading_mode='standard')
                cell = result['tables'][0]['rows'][0][0]
                style = result['tables'][0]['cell_formats'][0][0]
                self.assertEqual(cell['text'], 'a')
                self.assertEqual(len(style['paragraphs']), 1)
                runs = style['paragraphs'][0]['runs']
                self.assertEqual(''.join(run['text'] for run in runs), cell['text'])

    def test_only_boundary_paragraphs_normalize_to_empty_style_evidence(self):
        source = br'{\rtf1\trowd\cellx2000\pard\intbl\par\par\cell\row}'
        result = read_bytes(source, reading_mode='standard')
        cell = result['tables'][0]['rows'][0][0]
        style = result['tables'][0]['cell_formats'][0][0]

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(cell['text'], '')
        self.assertEqual(style['paragraphs'], [])
        self.assertNotIn('format_status', style)

    def test_verified_tail_row_definitions_keep_grid_shading_and_header(self):
        cases = (
            br'{\rtf1\trowd\trhdr\clcbpat1\cellx1440\intbl A\cell\row}',
            br'{\rtf1\intbl A\cell\trowd\trhdr\clcbpat1\cellx1440\row}',
        )
        for source in cases:
            with self.subTest(source=source):
                result = read_bytes(source, reading_mode='standard')
                table = result['tables'][0]

                self.assertEqual(result['status'], 'ok')
                self.assertEqual(len(table['rows']), 1)
                self.assertEqual(table['rows'][0][0]['text'], 'A')
                self.assertEqual(table['cell_boundaries_twips'], [1440])
                self.assertEqual(table['grid_columns'], 1)
                self.assertEqual(table['header_rows'], [0])
                self.assertEqual(table['cell_formats'][0][0]['bg_color_idx'], 1)

    def test_unverified_tail_definitions_remain_partial_and_keep_physical_cells(self):
        source = br'{\rtf1\intbl A\cell\trowd\trhdr\clcbpat1\cellx1200\cellx2400\row}'
        result = read_bytes(source, reading_mode='standard')

        self.assertEqual(result['status'], 'partial')
        self.assertEqual(len(result['tables'][0]['rows']), 1)
        self.assertEqual(result['tables'][0]['rows'][0][0]['text'], 'A')
        self.assertNotIn('header_rows', result['tables'][0])
        self.assertIn('rtf_tail_row_definitions_unverified', [item['code'] for item in result['issues']])

    def test_tail_definitions_followed_by_body_are_not_attached_to_previous_row(self):
        source = br'{\rtf1\intbl A\cell\trowd\cellx1000\intbl B\cell\row}'
        result = read_bytes(source, reading_mode='standard')

        self.assertEqual(result['status'], 'partial')
        self.assertEqual(len(result['tables'][0]['rows']), 2)
        self.assertEqual(
            [row[0]['text'] for row in result['tables'][0]['rows']],
            ['A', 'B'],
        )
        self.assertIn('rtf_tail_row_definitions_ambiguous', [item['code'] for item in result['issues']])

    def test_intbl_after_tail_definitions_does_not_finish_pending_row(self):
        source = br'{\rtf1\intbl A\cell{\trowd\trhdr\clcbpat1\cellx1440\pard\intbl\row}}'
        result = read_bytes(source, reading_mode='standard')
        table = result['tables'][0]

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(len(table['rows']), 1)
        self.assertEqual(table['rows'][0][0]['text'], 'A')
        self.assertEqual(table['cell_boundaries_twips'], [1440])
        self.assertEqual(table['header_rows'], [0])
        self.assertEqual(table['cell_formats'][0][0]['bg_color_idx'], 1)
        self.assertNotIn('rtf_tail_row_definitions_ambiguous', [item['code'] for item in result['issues']])

    def test_empty_row_clears_stale_definitions_and_header_flag(self):
        source = br'{\rtf1\trowd\trhdr\cellx1000\row\intbl B\cell\row}'
        result = read_bytes(source, reading_mode='standard')
        table = result['tables'][0]

        self.assertEqual(result['status'], 'ok')
        self.assertEqual(table['rows'][0][0]['text'], 'B')
        self.assertNotIn('header_rows', table)
        self.assertNotIn('cell_boundaries_twips', table)

    def test_tail_row_uses_trleft_after_cellx_when_verifying_definitions(self):
        source = br'{\rtf1\intbl A\cell\trowd\cellx1440\trleft-100\row}'

        with patch('wps_rtf_geometry.verify_tail_row_definitions', wraps=verify_tail_row_definitions) as verify:
            result = read_bytes(source, reading_mode='standard')

        table = result['tables'][0]
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(table['merge_geometry_status'], 'unknown')
        self.assertEqual(result['tables'][0]['rows'][0][0]['text'], 'A')
        verify.assert_called_once()
        definitions = verify.call_args.args[1]
        self.assertEqual([definition['row_left'] for definition in definitions], [-100])


if __name__ == '__main__':
    unittest.main()
