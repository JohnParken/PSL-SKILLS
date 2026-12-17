"""Synthetic CFB/MS-DOC acceptance for the opt-in official review preset."""

import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

TEST_DIR = Path(__file__).resolve().parent
sys.path[:0] = [str(TEST_DIR), str(TEST_DIR.parent)]

from test_wps import document
from test_wps_review import _attach, _fkp, _font, _pack, _streams, _style, prl
from test_wps_ooxml import package as ooxml_package
from wps_maximum_pages import assemble_pages
from wps_review import read_format_review
from wps_review_preset import OfficialPreset

ENTRY = TEST_DIR.parent / 'read_wps.py'


def _builtin_style(index, name, builtin_id, pap=b''):
    record = bytearray(_style(index, name, 1, 0, pap=pap))
    struct.pack_into('<H', record, 2, builtin_id)
    return bytes(record)


def _preset_styles(named_title, named_subtitle):
    body_pap = prl(0x2461, 'B', 3) + prl(0x4457, 'h', 200)
    center = prl(0x2461, 'B', 1)
    header = struct.pack('<9H', 18, 10, 1, 108, 0, 0, 3, 0, 0)
    return b''.join((
        struct.pack('<H', len(header)), header,
        _style(0, 'Normal', 1, 0xFFF, prl(0x6412, 'hH', -560, 0)), bytes(28),
        _style(15, '正文', 1, 0, body_pap),
        _builtin_style(16, '标题' if named_title else '自定义居中', 62 if named_title else 0xFFE, center),
        _builtin_style(17, 'Subtitle', 0xFFE, center) if named_subtitle else bytes(2),
    ))


def _font_table():
    fonts = ('仿宋_GB2312', '宋体', '方正小标宋简体', 'Times New Roman', '黑体', '楷体_GB2312')
    return struct.pack('<HH', len(fonts), 0) + b''.join(_font(name) for name in fonts)


def _character_properties(font, size, *, latin_font=3, bold=False, inserted=False, deleted=False, hidden=False):
    properties = prl(0x4A4F, 'H', latin_font) + prl(0x4A50, 'H', font) + prl(0x4A43, 'H', size)
    for flag, code in ((bold, 0x0835), (inserted, 0x0801), (deleted, 0x0800), (hidden, 0x083C)):
        if flag:
            properties += prl(code, 'B', 1)
    return properties


def _cell_properties(line, alignment):
    return b''.join((b'\0\0', prl(0x2416, 'B', 1), prl(0x6649, 'I', 1),
                     prl(0x6412, 'hH', -20 * line, 0), prl(0x2461, 'B', alignment)))


def _table_row_properties(widths, *, header, border_width):
    edges = (0, widths[0], sum(widths))
    edge = bytes((border_width, 1, 6, 0)) if border_width else bytes(4)
    cells = (bytes(4) + edge * 4) * 2
    definition = struct.pack('<Bhhh', 2, *edges) + cells
    properties = _cell_properties(28, 0) + prl(0x2417, 'B', 1)
    properties += prl(0xD608, 'H', len(definition) + 1) + definition
    properties += prl(0xD605, 'B', 24) + edge * 6
    return properties + prl(0x3404, 'B', int(header))


def _section_properties(margin_left=1797):
    return (prl(0xB01F, 'H', 11906) + prl(0xB020, 'H', 16838) + prl(0x301D, 'B', 1)
            + prl(0x9023, 'h', -1440) + prl(0x9024, 'h', 1440)
            + prl(0xB021, 'H', margin_left) + prl(0xB022, 'H', 1485)
            + prl(0xB017, 'H', 850) + prl(0xB018, 'H', 992))


def _format_pages(word, table, pair, boundaries, groups, offset):
    """Write moderate test FKP pages, then replace the single-page PLC with all bounds."""
    pages = range(0, len(groups), 6)
    for number, start in enumerate(pages):
        stop = min(start + 6, len(groups))
        _fkp(word, table, pair, boundaries[start:stop + 1], groups[start:stop], offset + number * 512)
    limits = [boundaries[start] for start in pages] + [boundaries[-1]]
    offsets = [offset // 512 + number for number in range(len(pages))]
    _attach(word, table, pair, struct.pack('<' + 'I' * (len(limits) + len(offsets)), *limits, *offsets))


def _fixture_streams(paragraphs, *, margin_left, named_title, named_subtitle, paginate):
    body = ''.join(text + mark for text, mark, _, _ in paragraphs).encode('utf-16le')
    word, table = _streams(document([(body, False)]))
    _attach(word, table, 15, _font_table())
    _attach(word, table, 1, _preset_styles(named_title, named_subtitle))
    section = _section_properties(margin_left)
    section_offset = 2000
    struct.pack_into('<H', word, section_offset, len(section))
    word[section_offset + 2:section_offset + 2 + len(section)] = section
    _attach(word, table, 6, struct.pack('<IIHIHI', 0, len(body) // 2, 13, section_offset, 0, 0xFFFFFFFF))
    _attach(word, table, 31, b'\x01\0' + bytes(82))
    boundaries = [4096]
    for text, mark, _, _ in paragraphs:
        boundaries.append(boundaries[-1] + len((text + mark).encode('utf-16le')))
    for pair, group_index, offset in ((13, 2, 8192), (12, 3, 32768 if paginate else 12288)):
        _format_pages(word, table, pair, boundaries, [item[group_index] for item in paragraphs], offset)
    return _pack(word, table)


def official_fixture(*, subtitle=True, title=True, named_title=True, named_subtitle=True, title_size=36, subtitle_size=36,
                     main_gap=None, subtitle_gap=1,
                     blank_line=28, gap_text='', margin_left=1797, body_font=0, body_size=32, body_line=28,
                     body_indent=200, body_char_indent=True, inserted=False, deleted=False, hidden=False,
                     table=None, table_line=28, signoff=False, signoff_formats=None, header_align=1, header_bold=True,
                     extra_body=0, paginate=False):
    """Build a Word 97 CFB with literal, independently specified review properties."""
    paragraphs = []

    def add(text, istd=0, *, pap=b'', char=None, mark='\r'):
        paragraphs.append((text, mark, struct.pack('<H', istd) + pap, char))

    def gaps(count):
        for _ in range(count):
            add(gap_text, pap=prl(0x6412, 'hH', -20 * blank_line, 0))

    if title:
        add('示例文件标题', 16, char=_character_properties(2, title_size))
        gaps((0 if subtitle else 1) if main_gap is None else main_gap)
        if subtitle:
            if named_subtitle:
                add('示例副标题', 17, char=_character_properties(2, subtitle_size))
            else:
                add('示例副标题', pap=prl(0x2461, 'B', 1), char=_character_properties(2, subtitle_size))
            gaps(subtitle_gap)
    add('一、一级标题', pap=prl(0x2640, 'B', 0), char=_character_properties(4, 32))
    add('（一）二级标题', pap=prl(0x2640, 'B', 1), char=_character_properties(5, 32))
    for index in range(extra_body + 1):
        pap = prl(0x6412, 'hH', -20 * body_line, 0)
        pap += prl(0x4457 if body_char_indent else 0x8460, 'h', body_indent)
        if paginate:
            pap += prl(0xA414, 'H', 10 * index)
        add('正文段落', 15, pap=pap, char=_character_properties(
            body_font, body_size, inserted=inserted, deleted=deleted, hidden=hidden))
    if table is not None:
        widths = (6000, 6000) if table == 'wide' else (720, 720)
        for is_header, texts in ((True, ('指标', '数值')), (False, ('项目', '内容'))):
            cell_pap = _cell_properties(table_line, header_align if is_header else 0)[2:]
            for text in texts:
                add(text, pap=cell_pap, char=_character_properties(0, 32, bold=is_header and header_bold), mark='\x07')
            row_pap = _table_row_properties(widths, header=is_header, border_width=0 if table == 'borderless' else 4)[2:]
            add('', pap=row_pap, mark='\x07')
        add('')
    if signoff:
        for role, text in (('signature', '综合办公室'), ('date', '2026年12月10日')):
            options = (signoff_formats or {}).get(role, {})
            pap = prl(0x2461, 'B', 2) + prl(0x6412, 'hH', -20 * options.get('line', 28), 0)
            pap += prl(0x4457, 'h', options.get('indent', 0))
            after = prl(0xA414, 'H', options.get('space_after', 0))
            char = _character_properties(options.get('font', 0), options.get('size', 32),
                                         latin_font=options.get('latin_font', 3), bold=options.get('bold', False))
            add(text, pap=pap + after, char=char)
    return _fixture_streams(paragraphs, margin_left=margin_left, named_title=named_title, named_subtitle=named_subtitle, paginate=paginate)


def _preset(data):
    return read_format_review(data, check_preset='official')['preset_check']


def _violations(check, rule_id):
    return [item for item in check['violations'] if item['rule_id'] == rule_id]


class WpsReviewPresetTests(unittest.TestCase):
    def test_fixture_has_literal_section_style_character_and_table_evidence(self):
        data = official_fixture(table='normal')
        review = read_format_review(data)
        section = review['sections'][0]['properties']
        for key, value in (('page_width', 11906), ('page_height', 16838), ('margin_top', 1440),
                           ('margin_bottom', 1440), ('margin_left', 1797), ('margin_right', 1485),
                           ('header_distance', 850), ('footer_distance', 992)):
            self.assertEqual(section[key]['value']['twips'], value)
        self.assertEqual(section['orientation']['value'], 'portrait')
        styles = {item['istd']: item for item in review['styles']}
        self.assertEqual(styles[16]['builtin_id'], 62)
        self.assertEqual(styles[17]['name'], 'Subtitle')
        detail = read_format_review(data, profile='review-details', paragraph_range='1:12')
        for index, font, size in ((0, '方正小标宋简体', 18), (1, '方正小标宋简体', 18),
                                  (3, '黑体', 16), (4, '楷体_GB2312', 16), (5, '仿宋_GB2312', 16)):
            formatting = detail['paragraphs'][index]['runs'][0]['format']
            self.assertEqual(formatting['font_east_asian']['value']['name'], font)
            self.assertEqual(formatting['font_ascii']['value']['name'], 'Times New Roman')
            self.assertEqual(formatting['size']['value']['pt'], size)
        self.assertEqual(detail['paragraphs'][2]['format']['line_spacing']['value']['raw_dya_line'], -560)
        self.assertEqual(detail['paragraphs'][5]['format']['first_line_indent']['value']['chars'], 2)
        row = review['tables']['rows'][0]['format']
        self.assertEqual([column['width']['twips'] for column in row['widths']], [720, 720])
        self.assertEqual(row['table_borders']['edges']['top']['width_pt'], 0.5)

    def test_official_preset_is_opt_in_and_accepts_compliant_fixture(self):
        data = official_fixture(table='normal')
        without = read_format_review(data)
        with_preset = read_format_review(data, check_preset='official')
        self.assertEqual(without['schema_version'], 'wps_review_v2')
        check = with_preset.pop('preset_check')
        self.assertEqual(without, with_preset)
        self.assertEqual(with_preset['status'], 'partial')
        self.assertEqual(check['status'], 'incomplete')
        self.assertEqual(check['violations'], [])
        roles = check['summary']['paragraph_roles']
        self.assertEqual({role: counts['passed'] for role, counts in roles.items()},
                         {'title': 1, 'subtitle': 1, 'heading_1': 1, 'heading_2': 1, 'body': 1, 'table_cell': 4})
        for category in ('sections', 'titles', 'headings', 'body', 'tables'):
            self.assertEqual(check['summary']['categories'][category]['unverified'], 0)
        self.assertEqual([item['basis'] for item in check['titles']], ['builtin_style_id', 'named_style'])

    def test_title_gap_variants_use_only_last_title(self):
        for subtitle, count, violation in ((False, 0, True), (False, 1, False), (True, 0, True),
                                            (True, 1, False), (False, 2, True), (True, 3, True)):
            with self.subTest(subtitle=subtitle, count=count):
                gaps = {'subtitle_gap': count} if subtitle else {'main_gap': count}
                check = _preset(official_fixture(subtitle=subtitle, **gaps))
                matches = _violations(check, 'titles.blank_after')
                self.assertEqual(bool(matches), violation)
                if violation:
                    title_index = 2 if subtitle else 1
                    self.assertEqual(matches[0]['paragraphs'], [title_index, title_index])
                    self.assertEqual(matches[0]['actual']['blank_paragraphs'], count)
                    self.assertEqual(matches[0]['expected']['blank_paragraphs'], 1)
        check = _preset(official_fixture(main_gap=1))
        self.assertEqual(_violations(check, 'titles.blank_after'), [])

    def test_blank_spacing_whitespace_and_title_identification(self):
        check = _preset(official_fixture(blank_line=24, gap_text=' \u3000\t'))
        self.assertFalse(_violations(check, 'titles.blank_after'))
        blank = _violations(check, 'titles.blank_line_spacing')[0]
        self.assertEqual(blank['paragraphs'], [3, 3])
        self.assertEqual(blank['actual']['pt'], 24)
        self.assertEqual(blank['expected']['pt'], 28)
        check = _preset(official_fixture(named_title=False, subtitle=False))
        self.assertEqual(check['titles'][0]['basis'], 'opening_centered_18pt')
        self.assertFalse(_violations(check, 'titles.blank_after'))
        check = _preset(official_fixture(title=False))
        self.assertEqual(check['titles'], [])
        self.assertIn('titles.blank_after', {item['rule_id'] for item in check['unverified_rules']})

    def test_opening_title_uses_point_tolerance_without_a_named_style(self):
        for size in (35, 37):
            with self.subTest(half_points=size):
                check = _preset(official_fixture(named_title=False, subtitle=False, title_size=size))
                self.assertEqual([item['basis'] for item in check['titles']], ['opening_centered_18pt'])
                self.assertFalse(_violations(check, 'titles.size'))
        outside = _preset(official_fixture(named_title=False, subtitle=False, title_size=34))
        self.assertEqual(outside['titles'], [])

    def test_adjacent_unnamed_subtitle_owns_the_following_blank_check(self):
        title_options = {'named_title': False, 'named_subtitle': False}
        counts = {}
        for blank_count in (0, 1):
            with self.subTest(blank_count=blank_count):
                check = _preset(official_fixture(**title_options, subtitle_gap=blank_count))
                self.assertEqual([(item['paragraph'], item['role'], item['basis']) for item in check['titles']],
                                 [(1, 'title', 'opening_centered_18pt'), (2, 'subtitle', 'opening_centered_18pt_subtitle')])
                matches = _violations(check, 'titles.blank_after')
                self.assertEqual([item['paragraphs'] for item in matches], [] if blank_count else [[2, 2]])
                self.assertFalse(_violations(check, 'titles.blank_line_spacing'))
                self.assertFalse(any(item['rule_id'] == 'titles.blank_after' for item in check['unverified_rules']))
                self.assertFalse(any(item['rule_id'].startswith('body.') for item in check['violations']))
                self.assertEqual(check['summary']['paragraph_roles']['body']['passed'], 1)
                counts[blank_count] = check['summary']['categories']['titles']['passed']
        self.assertEqual(counts[1] - counts[0], 2)
        tolerated = _preset(official_fixture(**title_options, subtitle_size=35))
        self.assertEqual([item['role'] for item in tolerated['titles']], ['title', 'subtitle'])
        wrong_spacing = _preset(official_fixture(**title_options, blank_line=24))
        self.assertEqual(_violations(wrong_spacing, 'titles.blank_line_spacing')[0]['paragraphs'], [3, 3])

    def test_title_gap_stays_unverified_with_uncertain_content(self):
        separated = _preset(official_fixture(named_subtitle=False, main_gap=1))
        self.assertEqual([item['role'] for item in separated['titles']], ['title'])
        unknown = _preset(official_fixture(subtitle=False, gap_text='\x01对象说明'))
        self.assertFalse(_violations(unknown, 'titles.blank_after'))
        gap = next(item for item in unknown['unverified_rules'] if item['rule_id'] == 'titles.blank_after')
        self.assertEqual(gap['paragraphs'], [1, 1])

    def test_deviations_are_located_and_adjacent_body_failures_coalesced(self):
        check = _preset(official_fixture(margin_left=1830, body_font=1, body_size=30, body_line=24,
                                         body_indent=0, extra_body=12))
        self.assertEqual(check['status'], 'violations_found')
        margin = _violations(check, 'sections.margin_left')[0]
        self.assertEqual(margin['section_index'], 1)
        self.assertEqual(margin['actual']['twips'], 1830)
        for rule in ('body.font_east_asian', 'body.size', 'body.line_spacing', 'body.first_line_indent'):
            matches = _violations(check, rule)
            self.assertEqual(len(matches), 1, rule)
            self.assertEqual(matches[0]['paragraphs'], [6, 18])
            self.assertIn('expected', matches[0])
        self.assertEqual(check['summary']['paragraph_roles']['body']['failed'], 13)
        equivalent = _preset(official_fixture(margin_left=1800, body_indent=640, body_char_indent=False))
        self.assertFalse(_violations(equivalent, 'sections.margin_left'))
        self.assertFalse(_violations(equivalent, 'body.first_line_indent'))

    def test_violation_ranges_merge_only_with_matching_location_fields(self):
        preset = OfficialPreset()
        preset.emit('body.size', 15, 16, ok=False, paragraphs=[4, 4], role='signature')
        preset.emit('body.size', 15, 16, ok=False, paragraphs=[5, 5])
        preset.emit('body.size', 15, 16, ok=False, paragraphs=[6, 6])
        self.assertEqual([item['paragraphs'] for item in preset.violations], [[4, 4], [5, 6]])
        self.assertEqual(preset.violations[0]['role'], 'signature')
        self.assertNotIn('role', preset.violations[1])

    def test_signoff_and_date_compliance_is_counted_by_paragraph_role(self):
        check = _preset(official_fixture(signoff=True))
        self.assertEqual(check['violations'], [])
        roles = check['summary']['paragraph_roles']
        for role in ('signature', 'date'):
            self.assertEqual(roles[role], {'passed': 1, 'failed': 0, 'unverified': 0})

    def test_signoff_and_date_violations_are_reported_at_their_own_paragraph(self):
        deviations = {'font': 1, 'latin_font': 1, 'size': 30, 'line': 24, 'indent': 200, 'bold': True, 'space_after': 120}
        expected = {'body.font_east_asian', 'body.font_ascii', 'body.size', 'body.line_spacing',
                    'body.first_line_indent', 'body.bold', 'body.space_after'}
        for role, index in (('signature', 7), ('date', 8)):
            with self.subTest(role=role):
                check = _preset(official_fixture(signoff=True, signoff_formats={role: deviations}))
                self.assertEqual({item['rule_id'] for item in check['violations']}, expected)
                for item in check['violations']:
                    self.assertEqual(item['paragraphs'], [index, index])
                    self.assertEqual(item['role'], role)
                self.assertEqual(check['summary']['paragraph_roles'][role], {'passed': 0, 'failed': 1, 'unverified': 0})

    def test_table_width_borders_header_and_conditional_spacing(self):
        for kind, rule in (('wide', 'tables.geometry_width'), ('borderless', 'tables.border_appearance')):
            with self.subTest(kind=kind):
                check = _preset(official_fixture(table=kind))
                violation = _violations(check, rule)[0]
                self.assertEqual(violation['table_index'], 1)
                self.assertGreater(violation['actual']['failed'], 0)
        check = _preset(official_fixture(table='normal', header_align=0, header_bold=False))
        for rule in ('tables.alignment', 'tables.bold'):
            self.assertEqual(_violations(check, rule)[0]['paragraphs'], [7, 8])
        self.assertTrue(_violations(_preset(official_fixture(table='normal', table_line=25)), 'tables.line_spacing'))
        self.assertFalse(_violations(_preset(official_fixture(table='normal', table_line=25, signoff=True)), 'tables.line_spacing'))
        wrong_date = _preset(official_fixture(table='normal', table_line=25, signoff=True, signoff_formats={'date': {'line': 24}}))
        self.assertEqual(_violations(wrong_date, 'body.line_spacing')[0]['role'], 'date')
        self.assertFalse(_violations(wrong_date, 'tables.line_spacing'))
        no_table = _preset(official_fixture())
        self.assertFalse([item for item in no_table['violations'] if item['rule_id'].startswith('tables.')])

    def test_revision_and_hidden_text_are_reported_as_warnings(self):
        check = _preset(official_fixture(inserted=True, deleted=True, hidden=True))
        revision = _violations(check, 'risks.revision_visibility')[0]
        self.assertGreater(revision['actual']['counts']['inserted_revision'], 0)
        self.assertGreater(revision['actual']['counts']['deleted_revision'], 0)
        hidden = _violations(check, 'risks.hidden_content')[0]
        self.assertGreater(hidden['actual']['counts']['hidden'], 0)
        self.assertEqual(revision['severity'], 'warning')
        self.assertEqual(hidden['severity'], 'warning')

    def test_cli_invalid_combinations_and_automatic_continuation_binding(self):
        data = official_fixture(extra_body=55, paginate=True)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, 'fixture.doc')
            path.write_bytes(data)

            def cli(*flags):
                return subprocess.run([sys.executable, '-I', '-S', '-B', str(ENTRY), 'fixture.doc', *flags],
                                      cwd=temp, check=False, capture_output=True)

            for profile in ((), ('--profile', 'content'), ('--profile', 'full'),
                            ('--profile', 'review-details', '--paragraph-range', '1:2')):
                invalid = cli(*profile, '--check-preset', 'official')
                self.assertEqual(invalid.returncode, 2)
                self.assertEqual(invalid.stdout, b'')
            self.assertEqual(cli('--profile', 'review', '--check-preset', 'unknown').returncode, 2)
            flags = ['--profile', 'review', '--check-preset', 'official']
            pages = []
            while flags:
                run = cli(*flags)
                self.assertEqual(run.returncode, 3, run.stderr.decode())
                self.assertLessEqual(len(run.stdout), 32768)
                page = json.loads(run.stdout)
                self.assertEqual(page['schema_version'], 'wps_maximum_page_v1')
                pages.append(page)
                self.assertLess(len(pages), 20)
                flags = page['next_arguments']
                if flags:
                    self.assertEqual(flags[flags.index('--check-preset') + 1], 'official')
            self.assertGreater(len(pages), 1)
            self.assertEqual(assemble_pages(pages), read_format_review(data, check_preset='official', source=path.name))
            replay = pages[0]['next_arguments'].copy()
            preset_at = replay.index('--check-preset')
            del replay[preset_at:preset_at + 2]
            self.assertEqual(cli(*replay).returncode, 1)
            unbound = cli('--profile', 'review', '--page-size', '1600')
            self.assertEqual(unbound.returncode, 3)
            unbound_replay = json.loads(unbound.stdout)['next_arguments']
            self.assertEqual(cli(*unbound_replay, '--check-preset', 'official').returncode, 1)
            self.assertEqual(path.read_bytes(), data)

    def test_nonbinary_containers_report_unavailable_fields_and_check_saved_rtf_measurements(self):
        rtf = br'{\rtf1\ansi\paperw11906\paperh16838\margl1400\qc Title\par\qj\sl-480\slmult0 Body\par}'
        ooxml = ooxml_package('<w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr>'
                              '<w:r><w:t>标题</w:t></w:r></w:p>')
        for data, expected_format in ((rtf, 'rtf'), (ooxml, 'ooxml-word')):
            with self.subTest(container=expected_format):
                without = read_format_review(data)
                result = read_format_review(data, check_preset='official')
                check = result.pop('preset_check')
                self.assertEqual(result, without)
                self.assertEqual((result['format'], result['status']), (expected_format, 'partial'))
                self.assertIn('titles.container_coverage', {item['rule_id'] for item in check['unverified_rules']})
                if data == rtf:
                    self.assertEqual(check['status'], 'violations_found')
                    self.assertTrue(_violations(check, 'sections.margin_left'))
                    self.assertTrue(_violations(check, 'body.line_spacing'))
                else:
                    self.assertEqual(check['status'], 'incomplete')

    def test_heading_violations_report_explicit_1based_level_and_role(self):
        body = '一、首级标题\r（一）次级标题\r'.encode('utf-16le')
        word, table = _streams(document([(body, False)]))
        _attach(word, table, 15, _font_table())
        _attach(word, table, 1, _preset_styles(True, False))
        section = _section_properties()
        struct.pack_into('<H', word, 2000, len(section))
        word[2002:2002 + len(section)] = section
        _attach(word, table, 6, struct.pack('<IIHIHI', 0, len(body) // 2, 13, 2000, 0, 0xFFFFFFFF))
        _attach(word, table, 31, b'\x01\0' + bytes(82))
        boundaries = [4096, 4096 + 14, 4096 + 30]
        paps = [b'\0\0' + prl(0x2640, 'B', 0), b'\0\0' + prl(0x2640, 'B', 1)]
        chps = [_character_properties(5, 32), _character_properties(4, 32)]
        _format_pages(word, table, 13, boundaries, paps, 8192)
        _format_pages(word, table, 12, boundaries, chps, 12288)
        check = _preset(_pack(word, table))
        font_violations = _violations(check, 'headings.font_east_asian')
        self.assertEqual(len(font_violations), 2)
        first, second = font_violations
        self.assertEqual((first['paragraphs'], first['role'], first['heading_level'], first['outline_level'], first['expected']),
                         ([1, 1], 'heading_1', 1, 0, '黑体'))
        self.assertEqual(first['message'], 'Checked as heading_1 (level 1; 0-based outline_level=0).')
        self.assertEqual((second['paragraphs'], second['role'], second['heading_level'], second['outline_level'], second['expected']),
                         ([2, 2], 'heading_2', 2, 1, '楷体_GB2312'))
        self.assertEqual(second['message'], 'Checked as heading_2 (level 2; 0-based outline_level=1).')
        rtf = br'{\rtf1\ansi\paperw11906\paperh16838\outlinelevel1\qc\sl-480\slmult0 Sub\par}'
        rtf_check = _preset(rtf)
        rtf_align = _violations(rtf_check, 'headings.alignment')[0]
        self.assertEqual((rtf_align['role'], rtf_align['heading_level'], rtf_align['outline_level']), ('heading_2', 2, 1))

    def test_builtin_headings_ignore_sprmpoutlvl_while_custom_styles_inherit_and_override(self):
        header = struct.pack('<9H', 16, 10, 1, 108, 0, 0, 3, 0, 0)
        custom_styles = b''.join((
            struct.pack('<H', len(header)), header,
            _style(0, 'Normal', 1, 0xFFF, prl(0x6412, 'hH', -560, 0)),
            _builtin_style(1, 'Heading 1', 1),
            _builtin_style(2, 'Heading 2', 2),
            bytes(24),
            _style(15, 'InheritedHeading', 1, 1),
        ))
        texts = ('一、内置一级\r', '（一）内置二级\r', '二、继承一级\r', '三、自定义改正文\r')
        body = ''.join(texts).encode('utf-16le')
        word, table = _streams(document([(body, False)]))
        _attach(word, table, 15, _font_table())
        _attach(word, table, 1, custom_styles)
        section = _section_properties()
        struct.pack_into('<H', word, 2000, len(section))
        word[2002:2002 + len(section)] = section
        _attach(word, table, 6, struct.pack('<IIHIHI', 0, len(body) // 2, 13, 2000, 0, 0xFFFFFFFF))
        _attach(word, table, 31, b'\x01\0' + bytes(82))
        boundaries = [4096]
        for text in texts:
            boundaries.append(boundaries[-1] + len(text.encode('utf-16le')))
        paps = [
            struct.pack('<H', 1) + prl(0x2640, 'B', 1),
            struct.pack('<H', 2) + prl(0x2640, 'B', 0),
            struct.pack('<H', 15),
            struct.pack('<H', 15) + prl(0x2640, 'B', 9) + prl(0x2461, 'B', 3) + prl(0x4457, 'h', 200),
        ]
        chps = [
            _character_properties(4, 32),
            _character_properties(5, 32),
            _character_properties(4, 32),
            _character_properties(0, 32),
        ]
        _format_pages(word, table, 13, boundaries, paps, 8192)
        _format_pages(word, table, 12, boundaries, chps, 12288)
        data = _pack(word, table)
        details = read_format_review(data, profile='review-details', paragraph_range='1:4')['paragraphs']
        self.assertEqual([(item['format']['outline_level']['value'], item['format']['outline_level']['source'])
                          for item in details],
                         [(0, 'style'), (1, 'style'), (0, 'style'), (9, 'direct')])
        check = _preset(data)
        self.assertEqual(check['violations'], [])
        self.assertEqual({role: counts['passed'] for role, counts in check['summary']['paragraph_roles'].items()},
                         {'heading_1': 2, 'heading_2': 1, 'body': 1})

    def test_custom_nonheading_style_at_istd_2_does_not_force_heading_outline(self):
        header = struct.pack('<9H', 15, 10, 1, 108, 0, 0, 3, 0, 0)
        body_pap = prl(0x2461, 'B', 3) + prl(0x4457, 'h', 200)
        custom_styles = b''.join((
            struct.pack('<H', len(header)), header,
            _style(0, 'Normal', 1, 0xFFF, prl(0x6412, 'hH', -560, 0)),
            bytes(2),
            _style(2, '自定义正文', 1, 0, body_pap),
            bytes(24),
        ))
        body = '普通正文段落\r'.encode('utf-16le')
        word, table = _streams(document([(body, False)]))
        _attach(word, table, 15, _font_table())
        _attach(word, table, 1, custom_styles)
        section = _section_properties()
        struct.pack_into('<H', word, 2000, len(section))
        word[2002:2002 + len(section)] = section
        _attach(word, table, 6, struct.pack('<IIHIHI', 0, len(body) // 2, 13, 2000, 0, 0xFFFFFFFF))
        _attach(word, table, 31, b'\x01\0' + bytes(82))
        _format_pages(word, table, 13, [4096, 4096 + len(body)], [struct.pack('<H', 2)], 8192)
        _format_pages(word, table, 12, [4096, 4096 + len(body)], [_character_properties(0, 32)], 12288)
        data = _pack(word, table)
        detail = read_format_review(data, profile='review-details', paragraph_range='1:1')['paragraphs'][0]
        self.assertEqual(detail['format']['outline_level']['value'], 9)
        check = _preset(data)
        self.assertEqual(check['violations'], [])
        self.assertEqual(check['summary']['paragraph_roles'], {'body': {'passed': 1, 'failed': 0, 'unverified': 0}})


if __name__ == '__main__':
    unittest.main()
