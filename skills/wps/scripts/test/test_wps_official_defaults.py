"""Official preset controls, explicit overrides and actual CLI content readback."""
import json
import os
import re
import subprocess
import tempfile
import unittest
import sys
from pathlib import Path

# Test-only bootstrap: support discovery and direct execution with -I.
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from test_task_cli_support import task_api


from read_wps import read_bytes
from run_wps_task import create_document
from wps_rtf_builder import build_document_from_spec, escape_rtf_text


SCRIPT = Path(__file__).resolve().parents[1] / 'run_wps_task.py'
TEXT = '中英文 ABC 123 café 😀'


class OfficialDefaultsTests(unittest.TestCase):
    def test_default_geometry_body_and_composite_fonts(self):
        spec = {'blocks': [{'type': 'paragraph', 'text': TEXT}]}
        raw = build_document_from_spec(spec).render()
        self.assertEqual(raw, build_document_from_spec(dict(spec, theme='official')).render())
        for control in (r'\paperw11906\paperh16838', r'\margl1797\margr1485', r'\margt1440\margb1440',
                        r'\headery850', r'\footery992',
                        r'\pard\qj', r'\sl-560\slmult0', r'\fi640\cufi200', r'\hich\af5\dbch\af8\loch\f5\fs32'):
            self.assertIn(control, raw)
        self.assertNotIn(r'{\footer', raw)
        self.assertNotIn(r'{\header', raw)
        self.assertNotIn(r'\fldinst PAGE', raw)
        result = read_bytes(raw.encode('ascii'), reading_mode='standard')
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['paragraphs'][0]['text'], TEXT)

    def test_titles_and_long_document_do_not_insert_new_pages(self):
        blocks = [{'type': 'title', 'text': '主标题'}, {'type': 'subtitle', 'text': '副标题'}]
        blocks += [{'type': 'heading', 'level': level, 'text': f'标题{level}'} for level in range(1, 10)]
        blocks += [{'type': 'paragraph', 'text': f'{index} {TEXT}'} for index in range(100)]
        document = build_document_from_spec({'blocks': blocks})
        raw = document.render()
        self.assertFalse(re.search(r'\\(?:page|pagebb|sect)\b', raw))
        self.assertEqual(raw.count(r'\keepn'), 11)
        self.assertIn(escape_rtf_text('方正小标宋简体'), raw)
        self.assertIn(r'\dbch\af9\loch\f5\fs36', document.elements[0].to_rtf())
        self.assertNotIn(r'\b ', document.elements[0].to_rtf())
        self.assertIn(r'\pard\s10\qc', document.elements[0].to_rtf())
        self.assertIn(r'\dbch\af9\loch\f5\fs36', document.elements[1].to_rtf())
        # Auto-inserted empty paragraph between subtitle and first level-1 heading.
        self.assertIn(r'\sl-560\slmult0', document.elements[2].to_rtf())
        for index, font, size, alignment, bold in ((3, 1, 32, 'ql', False), (4, 10, 32, 'ql', False),
                                                  (5, 8, 32, 'ql', False), (6, 8, 32, 'ql', False)):
            paragraph = document.elements[index].to_rtf()
            self.assertIn(f'\\{alignment}\\sl-560\\slmult0', paragraph)
            self.assertIn(f'\\dbch\\af{font}\\loch\\f5\\fs{size}', paragraph)
            self.assertEqual(bool(re.search(r'\\b(?:\s|\\)', paragraph)), bold)
        self.assertEqual(len(read_bytes(raw.encode('ascii'), reading_mode='standard')['paragraphs']), len(blocks))

    def test_title_gap_uses_body_line_spacing_regardless_of_following_content(self):
        """Check the gap position and line spacing in each supported theme."""
        titles = [{'type': 'title', 'text': '主标题'}, {'type': 'subtitle', 'text': '副标题'}]
        for theme, spacing in (('official', r'\sl-560\slmult0'), ('business', r'\sl300\slmult1'), ('general', r'\sl288\slmult1')):
            for following in ({'type': 'paragraph', 'runs': [{'text': '各部门：'}]},
                              {'type': 'heading', 'level': 2, 'text': '二级标题'},
                              {'type': 'list', 'items': ['事项']}, {'type': 'table', 'rows': [['事项']]},
                              {'type': 'signature', 'text': '签发单位'}):
                with self.subTest(theme=theme, following=following['type']):
                    document = build_document_from_spec({'theme': theme, 'blocks': [*titles, following]})
                    self.assertEqual(len(document.elements), 4)
                    self.assertEqual([p.runs[0].text for p in document.elements[:3]], ['主标题', '副标题', ''])
                    gap = document.elements[2]
                    self.assertIn(spacing, gap.to_rtf())
                    self.assertIsNone(gap.style_id)

    def test_title_gap_respects_blank_paragraphs_and_explicit_pagination(self):
        """Keep deliberate spacing and explicit page transitions."""
        subtitle = {'type': 'subtitle', 'text': '副标题'}
        body = {'type': 'paragraph', 'text': '各部门：'}
        for blocks, count in (
            ([subtitle], 1),
            ([subtitle, {'type': 'paragraph', 'runs': [{'text': '　'}]}, body], 3),
            ([subtitle, {'type': 'page_break'}, body], 3),
            ([subtitle, {**body, 'page_break_before': True}], 2),
        ):
            with self.subTest(blocks=blocks):
                document = build_document_from_spec({'blocks': blocks})
                self.assertEqual(len(document.elements), count)

    def test_empty_list_does_not_interrupt_title_gap(self):
        """An empty list produces no content between the subtitle and the body."""
        subtitle = {'type': 'subtitle', 'text': '副标题'}
        body = {'type': 'paragraph', 'text': '各部门：'}
        empty_list = {'type': 'list', 'items': []}
        document = build_document_from_spec({'blocks': [subtitle, empty_list, body]})
        self.assertEqual([p.runs[0].text for p in document.elements], ['副标题', '', '各部门：'])

    def test_explicit_page_numbers_and_running_content(self):
        for page_numbers in (True, False):
            spec = {'page_numbering': page_numbers, 'header': '页眉 ABC', 'footer': '页脚',
                    'blocks': [{'type': 'paragraph', 'text': '正文'}]}
            raw = build_document_from_spec(spec).render()
            self.assertIn(r'{\header \pard\ql\sl-560\slmult0', raw)
            self.assertIn(r'{\footer \pard\ql\sl-560\slmult0', raw)
            self.assertEqual(r'\fldinst PAGE' in raw, page_numbers)
            if page_numbers:
                footer = raw.split(r'{\footer ', 1)[1]
                self.assertRegex(footer, r'\\par\\pard\\qc .*?\\fldinst PAGE')
            self.assertIn(r'\dbch\af8\loch\f5\fs32', raw)
            parsed = read_bytes(raw.encode('ascii'), reading_mode='standard')
            self.assertEqual(parsed['status'], 'partial')
            self.assertEqual(parsed['paragraphs'][0]['text'], '正文')
        empty = build_document_from_spec({'header': '', 'blocks': [{'type': 'paragraph', 'text': '正文'}]}).render()
        self.assertIn(r'{\header ', empty)
        aliased = build_document_from_spec({'header_text': None, 'header': '保留别名', 'blocks': [{'type': 'paragraph', 'text': '正文'}]}).render()
        self.assertIn(escape_rtf_text('保留别名'), aliased)
        number_only = build_document_from_spec({'page_numbering': True,
            'blocks': [{'type': 'paragraph', 'text': '正文'}]}).render()
        self.assertIn(r'{\footer \pard\qc ', number_only)
        self.assertNotIn(r'{\footer \pard\ql', number_only)

    def test_short_final_signoff_keeps_pair_and_compacts_only_adjacent_table(self):
        table = {'type': 'table', 'rows': [['表头'], ['表格内容']]}
        signature = {'type': 'signature', 'text': '签发办公室'}
        date = {'type': 'date', 'text': '二〇二六年十一月二十九日'}
        document = build_document_from_spec({'blocks': [table, table, signature, date]})
        earlier, final, signature_para, date_para = document.elements
        self.assertIn(r'\sl-560\slmult0', earlier.rows[1].to_rtf())
        self.assertIn(r'\sl-500\slmult0', final.rows[1].to_rtf())
        self.assertIn(r'\trhdr', final.rows[0].to_rtf())
        self.assertIn(r'\keepn', signature_para.to_rtf())
        self.assertIn(r'\sl-560\slmult0', date_para.to_rtf())
        self.assertNotIn(r'\pagebb', document.render())
        for blocks in ([table, {**signature, 'keep_with_next': False}, date],
                       [table, signature, {**date, 'page_break_before': True}],
                       [table, signature, {'type': 'page_break'}, date],
                       [table, {**signature, 'text': '很长的签发机关' * 60}, date]):
            with self.subTest(blocks=blocks):
                custom = build_document_from_spec({'blocks': blocks})
                self.assertIn(r'\sl-560\slmult0', custom.elements[0].rows[1].to_rtf())
                self.assertNotIn(r'\keepn', custom.elements[1].to_rtf())
                if len(blocks) == 4 or blocks[-1].get('page_break_before'):
                    self.assertRegex(custom.render(), r'\\page(?:bb)?\b')

    def test_custom_measurements_fonts_and_breaks_take_precedence(self):
        spec = {'page': {'width_pt': 600, 'height_pt': 800, 'margin_left_pt': 40, 'margin_top_pt': 50}, 'blocks': [
            {'type': 'heading', 'level': 1, 'text': '新页', 'align': 'right', 'page_break_before': True, 'keep_with_next': False},
            {'type': 'paragraph', 'runs': [{'text': '默认'}, {'text': '显式', 'font': '宋体', 'size_pt': 10}],
             'align': 'justify', 'line_spacing_exact_pt': 18, 'space_before_pt': 3, 'space_after_pt': 4,
             'first_line_indent_pt': -12, 'keep_together': True, 'widow_control': False},
            {'type': 'page_break'}, {'type': 'paragraph', 'text': '末段', 'line_spacing_mult': 1.5},
        ]}
        document = build_document_from_spec(spec)
        raw = document.render()
        for control in (r'\paperw12000\paperh16000', r'\margl800', r'\margt1000', r'\pagebb', r'\sl-360\slmult0',
                        r'\sb60\sa80', r'\fi-240', r'\nowidctlpar', r'\sl360\slmult1'):
            self.assertIn(control, raw)
        heading, paragraph = document.elements[:2]
        self.assertNotIn(r'\keepn', heading.to_rtf())
        self.assertIn(r'\qr', heading.to_rtf())
        self.assertNotIn(r'\cufi', paragraph.to_rtf())
        self.assertIn('}\\f0\\fs20 ', paragraph.to_rtf())
        self.assertEqual(len(re.findall(r'\\page\b', raw)), 1)
        self.assertEqual(len(re.findall(r'\\pagebb\b', raw)), 1)
        self.assertEqual(document.spec_warning_count, 0)
        self.assertIn('默认显式', read_bytes(raw.encode('ascii'), reading_mode='standard')['text'])

    def test_table_and_list_avoid_body_indent_and_fixed_line_spacing(self):
        document = build_document_from_spec({'blocks': [
            {'type': 'table', 'rows': [['列', '金额'], ['甲', '100']], 'col_alignments': ['left', 'right']},
            {'type': 'list', 'ordered': True, 'start': 3, 'items': ['事项甲', '事项乙']},
        ]})
        table = document.elements[0].to_rtf()
        self.assertIn(r'\sl-560\slmult0', table)
        self.assertNotIn(r'\fi640', table)
        self.assertEqual(table.count('\\trkeep\\'), 2)
        self.assertIn(r'\fs32', table)
        self.assertNotIn(r'\sl276\slmult1', table)
        self.assertNotIn(r'\clcbpat6', table)
        parsed = read_bytes(document.render().encode('ascii'), reading_mode='standard')
        self.assertEqual([[cell['text'] for cell in row] for row in parsed['tables'][0]['rows']], [['列', '金额'], ['甲', '100']])
        self.assertIn('3. 事项甲', parsed['text'])
        custom = build_document_from_spec({'blocks': [{'type': 'table', 'rows': [['甲'], ['乙']],
                                                       'row_keep_together': False, 'repeat_header': False}]}).render()
        self.assertNotRegex(custom, r'\\trkeep(?:\\|\s)')
        self.assertNotIn(r'\trhdr', custom)

    def test_explicit_font_fallback_is_disclosed(self):
        with tempfile.TemporaryDirectory(prefix='wps-official-test-') as directory:
            target = Path(directory) / 'font.wps'
            spec = {'blocks': [{'type': 'paragraph', 'runs': [{'text': '保留文字', 'font': 'unknown-family'}]}]}
            receipt = task_api(create_document, spec, target, compact_receipt=True)
            self.assertTrue(receipt['partial'])
            self.assertEqual(receipt['spec_warnings'][0]['code'], 'unsupported_font_substituted')
            self.assertEqual(read_bytes(target.read_bytes(), reading_mode='standard')['paragraphs'][0]['text'], '保留文字')
            spec['blocks'][0]['runs'][0]['font'] = '方正小标宋简体'
            supported = build_document_from_spec(spec)
            self.assertEqual(supported.spec_warning_count, 0)
            self.assertIn(r'\f9\fs32', supported.render())

    def test_other_themes_and_legacy_reading_remain_supported(self):
        for theme, body_size, spacing, page_numbering in (('business', 22, 300, False), ('general', 24, 288, True)):
            with self.subTest(theme=theme):
                spec = {'theme': theme, 'blocks': [{'type': 'paragraph', 'text': '旧主题'}]}
                raw = build_document_from_spec(spec).render()
                self.assertEqual(r'\fldinst PAGE' in raw, page_numbering)
                self.assertIn(f'\\fs{body_size}', raw)
                self.assertIn(f'\\sl{spacing}\\slmult1', raw)
                for explicit in (True, False):
                    rendered = build_document_from_spec({**spec, 'page_numbering': explicit}).render()
                    self.assertEqual(r'\fldinst PAGE' in rendered, explicit)
        legacy = br'{\rtf1\ansi\margt2098\margb1984\margl1588\margr1474\pard\qj\sl-576\slmult0\fi560\f2\fs28 old\par}'
        self.assertEqual(read_bytes(legacy, reading_mode='standard')['paragraphs'][0]['text'], 'old')

    def test_actual_cli_creates_readable_default_and_custom_files(self):
        question_id = 'wps-official-cli-test'
        environment = dict(os.environ, ROUTER_CONFIG_VARIABLES=json.dumps({
            'commonParam': [{'name': 'questionId', 'value': question_id}],
        }))
        with tempfile.TemporaryDirectory(prefix='wps-official-cli-') as directory:
            root = Path(directory)
            for name, extra in (('default.wps', {}), ('custom.rtf', {'page_numbering': True})):
                titles = [{'type': 'title', 'text': '标题'}]
                if extra:
                    titles.append({'type': 'subtitle', 'text': '副标题'})
                addressee = '各部门、各分支机构：'
                spec = {'blocks': [*titles, {'type': 'paragraph', 'text': addressee}, {'type': 'paragraph', 'text': TEXT}], **extra}
                result = subprocess.run([sys.executable, '-I', '-S', '-B', str(SCRIPT), 'create', name, '--compact-receipt', '--verbose'],
                                        input=json.dumps(spec), text=True, capture_output=True, cwd=directory,
                                        env=environment, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt['content_validation']['status'], 'verified_within_scope')
                self.assertEqual(receipt['layout_verification'], 'not_run')
                self.assertFalse(receipt['native_wps'])
                self.assertTrue(receipt['ai_notice_verified'])
                self.assertFalse(receipt['partial'])  # The writer verified the complete footer, including PAGE.
                from wps_ai_notice import verify_notice
                verify_notice((root / name).read_bytes())
                artifact = (root / name).read_bytes()
                self.assertEqual([p['text'] for p in read_bytes(artifact, reading_mode='standard')['paragraphs']],
                                 [*(t['text'] for t in titles), addressee, TEXT])
                lines = artifact.decode('ascii').splitlines()
                addressee_index = next(index for index, line in enumerate(lines) if escape_rtf_text(addressee) in line)
                self.assertEqual(lines[addressee_index - 1], r'\pard\ql\sl-560\slmult0 {\hich\af5\dbch\af8\loch\f5\fs32 }\par')
                self.assertIn(escape_rtf_text(titles[-1]['text']), lines[addressee_index - 2])
                if extra:
                    self.assertIn(escape_rtf_text(titles[0]['text']), lines[addressee_index - 3])
                self.assertEqual(receipt['delivery']['archive_status'], 'success')
                self.assertEqual((root / 'output' / question_id / name).read_bytes(), artifact)
            self.assertEqual({path.name for path in root.iterdir()}, {'default.wps', 'custom.rtf', 'output'})

    def test_east_asia_curly_quotes_bound_to_east_asia_font_in_official_rtf(self):
        spec = {
            'blocks': [
                {'type': 'title', 'text': '关于\u201c试点\u201d的通知'},
                {'type': 'heading', 'level': 1, 'text': '一、\u2018总体\u2019要求'},
                {'type': 'heading', 'level': 2, 'text': '（一）\u201c重点\u201d任务'},
                {'type': 'paragraph', 'text': '推动\u201c协同\u201d发展。'},
                {'type': 'table', 'rows': [['\u201c指标\u201d'], ['\u201c达标\u201d']]},
            ],
        }
        doc = build_document_from_spec(spec)
        raw = doc.render()
        self.assertIn(r'{\loch\af9\hich\af9\dbch\f9 \u8220?}', doc.elements[0].to_rtf())
        # doc.elements[1] is the auto-inserted empty paragraph between title and heading1.
        self.assertIn(r'{\loch\af1\hich\af1\dbch\f1 \u8216?}', doc.elements[2].to_rtf())
        self.assertIn(r'{\loch\af10\hich\af10\dbch\f10 \u8220?}', doc.elements[3].to_rtf())
        self.assertIn(r'{\loch\af8\hich\af8\dbch\f8 \u8220?}', doc.elements[4].to_rtf())
        self.assertIn(r'{\loch\af8\hich\af8\dbch\f8 \u8221?}', doc.elements[5].to_rtf())
        parsed = read_bytes(raw.encode('ascii'), reading_mode='standard')
        self.assertEqual(parsed['status'], 'ok')
        self.assertEqual(parsed['issues'], [])
        self.assertEqual(parsed['paragraphs'][0]['text'], '关于\u201c试点\u201d的通知')
        self.assertEqual(parsed['paragraphs'][3]['text'], '推动\u201c协同\u201d发展。')
        self.assertEqual(parsed['tables'][0]['rows'][0][0]['text'], '\u201c指标\u201d')
        with_hf = build_document_from_spec({
            'header': '页眉\u201c甲\u201d', 'footer': '页脚\u201c乙\u201d',
            'blocks': [{'type': 'paragraph', 'text': '正文'}],
        }).render()
        self.assertEqual(with_hf.count(r'{\loch\af8\hich\af8\dbch\f8 \u8220?}'), 2)

    def test_chinese_double_quotes_normalized_in_create_and_preserved_in_edit(self):
        from run_wps_edit import execute_edit_task
        spec = {
            'header': '内部"通报"',
            'footer': '第"一"版',
            'blocks': [
                {'type': 'title', 'text': '关于"深化改革"的汇报'},
                {'type': 'heading', 'level': 1, 'text': '一、"核心"举措'},
                {'type': 'paragraph', 'text': '坚持"务实"原则，避免"形式主义"。'},
                {'type': 'paragraph', 'runs': [{'text': '围绕"'}, {'text': '目标', 'bold': True}, {'text': '"推进。'}]},
                {'type': 'list', 'ordered': True, 'items': ['强化"责任"落实']},
                {'type': 'table', 'rows': [['"项目"', '备注'], ['任务', '已"闭环"']]},
                {'type': 'callout', 'text': '提示：核对"关键"数值'},
                {'type': 'paragraph', 'text': '规格15.6"、13" 和 15"保持'},
                {'type': 'paragraph', 'text': '{"a": "b"} w:val="both" --flag="x" \\"转义\\" "" 未闭合" \'单引号\''},
            ],
        }
        before = json.loads(json.dumps(spec))
        with tempfile.TemporaryDirectory(prefix='wps-quotes-cli-') as directory:
            out_path = Path(directory) / 'report.wps'
            res = subprocess.run(
                [sys.executable, '-I', '-S', '-B', str(SCRIPT), 'create', 'report.wps', '--compact-receipt'],
                input=json.dumps(spec), text=True, capture_output=True, cwd=directory, check=False,
            )
            self.assertEqual(spec, before)
            self.assertEqual(res.returncode, 0, res.stderr)
            parsed = read_bytes(out_path.read_bytes(), reading_mode='standard')
            self.assertIn('关于\u201c深化改革\u201d的汇报', parsed['text'])
            self.assertIn('一、\u201c核心\u201d举措', parsed['text'])
            self.assertIn('坚持\u201c务实\u201d原则，避免\u201c形式主义\u201d。', parsed['text'])
            self.assertIn('围绕\u201c目标\u201d推进。', parsed['text'])
            self.assertIn('1. 强化\u201c责任\u201d落实', parsed['text'])
            self.assertIn('提示：核对\u201c关键\u201d数值', parsed['text'])
            self.assertIn('规格15.6"、13" 和 15"保持', parsed['text'])
            self.assertIn('{"a": "b"} w:val="both" --flag="x" \\"转义\\" "" 未闭合" \'单引号\'', parsed['text'])
            self.assertEqual(parsed['tables'][0]['rows'][0][0]['text'], '\u201c项目\u201d')
            self.assertEqual(parsed['tables'][0]['rows'][1][1]['text'], '已\u201c闭环\u201d')

            en_raw = build_document_from_spec({
                'header': 'English "Header"',
                'blocks': [{'type': 'paragraph', 'text': 'Keep "ASCII" quotes.'}],
            }).render()
            self.assertEqual(read_bytes(en_raw.encode('ascii'), reading_mode='standard')['paragraphs'][0]['text'],
                             'Keep "ASCII" quotes.')

            src_doc = build_document_from_spec(
                {'blocks': [{'type': 'paragraph', 'text': '原文"双引号"保持。'}]},
                normalize_quotes=False,
            )
            src_file = Path(directory) / 'source.wps'
            src_file.write_text(src_doc.render(), encoding='ascii')
            edited_file = Path(directory) / 'edited.wps'
            edit_receipt = task_api(
                execute_edit_task, src_file, edited_file,
                [{'operation': 'replace_text', 'find': '原文', 'replace': '修订'}],
            )
            self.assertEqual(edit_receipt['status'], 'success')
            edited_parsed = read_bytes(edited_file.read_bytes(), reading_mode='standard')
            self.assertEqual(edited_parsed['paragraphs'][0]['text'], '修订"双引号"保持。')

    def test_default_body_alignment_is_justify_and_overridable(self):
        for options in ({}, {'theme': 'official'}, {'theme': 'business'}, {'theme': 'general'}):
            with self.subTest(options=options):
                doc = build_document_from_spec({
                    **options,
                    'header': '页眉',
                    'footer': '页脚',
                    'blocks': [
                        {'type': 'title', 'text': '主标题'},
                        {'type': 'heading', 'level': 1, 'text': '一级标题'},
                        {'type': 'paragraph', 'text': '正文段落'},
                        {'type': 'table', 'rows': [['表头'], ['内容']]},
                    ],
                })
                raw = doc.render()
                is_official = options.get('theme', 'official') == 'official'
                self.assertIn(r'\pard\s10\qc', doc.elements[0].to_rtf())
                self.assertIn(r'\pard\s1\ql', doc.elements[2].to_rtf())
                self.assertIn(r'\pard\qj', doc.elements[3].to_rtf())
                if is_official:
                    self.assertIn(r'{\header \pard\ql', raw)
                    self.assertIn(r'{\footer \pard\ql', raw)
                self.assertIn(r'\pard\intbl\ql', doc.elements[4].rows[1].to_rtf())
        overridden = build_document_from_spec({
            'blocks': [{'type': 'paragraph', 'text': '左对齐正文', 'align': 'left'}],
        })
        self.assertIn(r'\pard\ql', overridden.elements[0].to_rtf())
        colored = build_document_from_spec({
            'blocks': [{'type': 'paragraph', 'runs': [{'text': '红字', 'color': 'red'}]}],
        }).render()
        self.assertIn(r'\cf2 ', colored)

    def test_official_title_break_and_section_spacing_are_explicit(self):
        title = '关于人行货币政策、工行中期分红\n与清华预算核验情况的专报'
        first = '一、核心核验数据'
        second = '二、归档与渲染核验说明'
        body = '“统一版式”采用两端对齐。'
        document = build_document_from_spec({'blocks': [
            {'type': 'title', 'text': title},
            {'type': 'heading', 'level': 1, 'text': first},
            {'type': 'paragraph', 'text': body},
            {'type': 'heading', 'level': 1, 'text': second, 'space_before_pt': 8},
        ]})
        title_line, gap, first_heading, paragraph, second_heading = document.elements
        self.assertIn(r'\pard\s10\qc', title_line.to_rtf())
        self.assertIn(r'\line ', title_line.to_rtf())
        self.assertEqual(gap.line_spacing_exact_pt, 28)
        self.assertEqual(first_heading.space_before_pt, 0)
        self.assertIn(r'\pard\qj\sl-560\slmult0\fi640\cufi200', paragraph.to_rtf())
        self.assertIn(r'\pard\s1\ql\sb160', second_heading.to_rtf())
        result = read_bytes(document.render().encode('ascii'), reading_mode='standard')
        self.assertEqual([item['text'] for item in result['paragraphs']], [title, first, body, second])


if __name__ == '__main__':
    unittest.main()
