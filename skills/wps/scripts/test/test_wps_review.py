"""Synthetic CFB/MS-DOC review acceptance with literal byte-layout expectations."""
from pathlib import Path
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from read_wps import read_bytes
from test_wps import document, synthetic_cfb
from test_wps_binary_headers import fixture as header_fixture
from test_wps_ooxml import package as ooxml_package
from test_wps_review_list_table import _lfo_table, _list_table, _lvl
from wps_access import ParseError
from wps_binary_fib import Region
from wps_maximum_pages import assemble_pages
from wps_review import read_format_review
from wps_review_styles import read_fonts, read_styles

ENTRY = Path(__file__).resolve().parents[1] / 'read_wps.py'


def prl(code, fmt, *values):
    return struct.pack('<H' + fmt, code, *values)


def _font(name, alias=''):
    names = (name + '\0' + (alias + '\0' if alias else '')).encode('utf-16le')
    fixed = struct.pack('<BhBB', 6, 400, 134, len(name) + 1 if alias else 0) + bytes(34)
    return bytes((len(fixed) + len(names),)) + fixed + names


def fonts():
    return struct.pack('<HH', 3, 0) + _font('宋体') + _font('仿宋_GB2312', '仿宋') + _font('方正小标宋简体')


def _upx(data):
    return struct.pack('<H', len(data)) + data + bytes(len(data) % 2)


def _style(index, name, kind, base, pap=b'', chp=b''):
    count = 2 if kind == 1 else 1
    data = struct.pack('<5H', 0x0FFE, base << 4 | kind, count, 0, 0)
    data += struct.pack('<H', len(name)) + (name + '\0').encode('utf-16le')
    if kind == 1:
        data += _upx(struct.pack('<H', index) + pap)
    data += _upx(chp)
    return struct.pack('<H', len(data)) + data


def styles(parent=15):
    fmt = prl(0x2461, 'B', 3) + prl(0x6412, 'hH', -560, 0)
    chp = prl(0x4A43, 'H', 32) + prl(0x0835, 'B', 1)
    bottom = prl(0x6426, 'BBBB', 8, 3, 6, 0)
    header = struct.pack('<9H', 18, 10, 1, 108, 15, 0, 0, 1, 0)
    return b''.join((
        struct.pack('<H', len(header)), header,
        _style(0, '正文', 1, 0xFFF, fmt, chp), bytes(28),
        _style(15, '业务正文', 1, 0, prl(0x845E, 'h', 120)),
        _style(16, '核稿正文', 1, parent, bottom),
        _style(17, '强调', 2, 0xFFF, chp=prl(0x0836, 'B', 1) + prl(0x0835, 'B', 0x81)),
    ))


def _attach(word, table, pair, data):
    struct.pack_into('<II', word, 154 + pair * 8, len(table), len(data))
    table.extend(data)


def _fkp(word, table, pair, fc, groups, offset):
    is_pap = pair == 13
    page = bytearray(512)
    page[511] = len(groups)
    struct.pack_into('<' + 'I' * len(fc), page, 0, *fc)
    pointer = 4 * len(fc) + (13 if is_pap else 1) * len(groups)
    pointer += pointer % 2
    for index, group in enumerate(groups):
        if group is None:
            continue
        page[4 * len(fc) + (13 if is_pap else 1) * index] = pointer // 2
        if is_pap:
            prefix = bytes(((len(group) + 1) // 2,)) if len(group) % 2 else bytes((0, len(group) // 2))
        else:
            prefix = bytes((len(group),))
        end = pointer + len(prefix) + len(group)
        assert end <= 511
        page[pointer:end] = prefix + group
        pointer = end + end % 2
    word.extend(bytes(max(0, offset + 512 - len(word))))
    word[offset:offset+512] = page
    _attach(word, table, pair, struct.pack('<III', fc[0], fc[-1], offset // 512))
    struct.pack_into('<I', word, 64, len(word))


def _pack(word, table):
    return synthetic_cfb({'WordDocument': bytes(word), '0Table': bytes(table)})


def _streams(streams):
    return tuple(bytearray(streams[(name,)]) for name in ('WordDocument', '0Table'))


def _papx_fixture(properties):
    word, table = _streams(document([(b'A\x00\r\x00', False)]))
    _attach(word, table, 1, styles())
    _fkp(word, table, 13, (4096, 4100), (b'\0\0' + properties,), 8192)
    return word, table


def body_fixture(version=0xC1, repeats=3, prm=0, parent=15):
    paragraph = '一、甲😀\r'
    contents = paragraph * repeats
    word, table = _streams(document([(contents.encode('utf-16le'), False)]))
    if version == 0x10C:
        struct.pack_into('<H', word, 152, 164)
        struct.pack_into('<3H', word, 1466, 2, 0x10C, 0)
    struct.pack_into('<H', table, 19, prm)
    _attach(word, table, 15, fonts())
    _attach(word, table, 1, styles(parent))
    width = len(paragraph.encode('utf-16le'))
    boundaries = [4096 + width * index for index in range(repeats + 1)]
    common = struct.pack('<H', 16) + prl(0x4457, 'h', 200) + prl(0xA413, 'H', 100)
    different = (struct.pack('<H', 16) + prl(0x8460, 'h', -240) + prl(0x6412, 'hH', 480, 1)
                 + prl(0x4459, 'h', 120) + prl(0x2407, 'B', 1) + prl(0x2406, 'B', 1)
                 + prl(0x2405, 'B', 1) + prl(0x2431, 'B', 0) + prl(0x2640, 'B', 9))
    if repeats <= 6:
        _fkp(word, table, 13, boundaries, [common] * (repeats - 1) + [different], 8192)
    else:
        _fkp(word, table, 13, [boundaries[0], boundaries[-1]], [common], 8192)
    formatted = (prl(0x4A30, 'H', 17) + prl(0x4A50, 'H', 2) + prl(0x4A4F, 'H', 0)
                 + prl(0x4A43, 'H', 36) + prl(0x0835, 'B', 0x80) + prl(0x2A3E, 'B', 3) + prl(0x6870, '4B', 10, 20, 30, 0)
                 + prl(0x0800, 'B', 1) + prl(0x0801, 'B', 1) + prl(0x083C, 'B', 1))
    _fkp(word, table, 12, [4096, boundaries[-2], boundaries[-1]], [None, formatted], 8704)
    return word, table


def make_headers(shape):
    word, table = _streams(header_fixture())
    _attach(word, table, 15, fonts())
    _attach(word, table, 1, styles())
    sepx = (prl(0xB01F, 'H', 16838) + prl(0xB020, 'H', 11906) + prl(0x301D, 'B', 2)
            + prl(0xB021, 'H', 1700) + prl(0xB022, 'H', 1550) + prl(0x9023, 'h', -1440)
            + prl(0x9024, 'h', 1440) + prl(0xB025, 'H', 200) + prl(0xB017, 'H', 700)
            + prl(0xB018, 'H', 640) + prl(0x300A, 'B', 1) + prl(0x500B, 'H', 1)
            + prl(0x900C, 'H', 710))
    struct.pack_into('<H', word, 2002, len(sepx))
    word[2004:2004 + len(sepx)] = sepx
    _attach(word, table, 31, b'\x01\0' + bytes(82))
    # Physical order: final guard, UTF-16 header/footer story, compressed body.
    fc = [4096, 4098, 4102, 4104, 4108, 4110, 4112, 4114, 4116]
    if shape:
        word[4098] = 8
        _attach(word, table, 41, struct.pack('<II', 0, 1) + bytes(26))
    groups = [None, struct.pack('<H', 16)] + [None] * 6
    _fkp(word, table, 13, fc, groups, 5120)
    _fkp(word, table, 12, [4096, 4116], [None], 5632)
    return _pack(word, table)


def list_and_table_fixture():
    body = '清单\r甲\x07乙\x07\x07\r'
    word, table = _streams(document([(body.encode('utf-16le'), False)]))
    _attach(word, table, 15, fonts())
    _attach(word, table, 1, styles())
    list_table = _list_table(style_id=15)
    _attach(word, table, 73, list_table)
    table.extend(_lvl(nfc=0, papx=prl(0x4457, 'h', 100)))
    _attach(word, table, 74, _lfo_table())
    list_paragraph = b'\0\0' + prl(0x460B, 'h', 1) + prl(0x260A, 'B', 0)
    cell = b'\0\0' + prl(0x2416, 'B', 1) + prl(0x6649, 'I', 1)
    row = cell + prl(0x2417, 'B', 1)
    definition = struct.pack('<B3h', 2, 120, 840, 1920) + bytes(40)
    row += prl(0xD608, 'H', len(definition) + 1) + definition
    row += prl(0x548A, 'H', 1) + prl(0x9601, 'h', 120)
    borders = bytes((8, 1, 6, 0)) * 5 + bytes((8, 3, 2, 0))
    row += prl(0xD605, 'B', len(borders)) + borders
    row += prl(0xD620, 'B', 7) + bytes((1, 2, 4, 8, 3, 6, 0))
    _fkp(word, table, 13, [4096, 4102, 4106, 4110, 4112, 4114], [list_paragraph, cell, cell, row, None], 5120)
    _fkp(word, table, 12, [4096, 4114], [None], 5632)
    return _pack(word, table)


class WpsReviewTests(unittest.TestCase):

    def test_binary_versions_styles_fonts_deltas_and_direct_detail(self):
        for version in (0xC1, 0x10C):
            with self.subTest(version=version):
                data = _pack(*body_fixture(version))
                result = read_format_review(data)
                self.assertEqual((result['schema_version'], result['fib_version']), ('wps_review_v2', hex(version)))
                self.assertEqual(result['status'], 'partial')
                self.assertEqual(result['font_table'][1]['aliases'], ['仿宋'])
                self.assertEqual(result['role_baselines'][0]['paragraphs'], [[1, 2]])
                self.assertEqual(result['deltas'][0]['paragraphs'], [[3, 3]])
                self.assertEqual(result['numbering']['paragraphs'][0],
                                 {'paragraph': 1, 'kind': 'text_prefix_candidate', 'prefix': '一、'})
                self.assertEqual(result['numbering']['configurations'], [])
                details = read_format_review(data, profile='review-details', paragraph_range='1:4')
                first, _, last = details['paragraphs']
                self.assertEqual(first['format']['line_spacing']['value']['pt'], 28)
                self.assertEqual(first['format']['alignment']['value'], 'justify')
                self.assertEqual(first['format']['indent_left']['istd'], 15)
                self.assertEqual(first['format']['first_line_indent']['value']['chars'], 2)
                self.assertEqual(first['format']['space_before']['value']['pt'], 5)
                self.assertEqual(last['format']['first_line_indent']['value']['pt'], -12)
                self.assertEqual(last['format']['line_spacing']['value']['multiple'], 2)
                self.assertEqual(last['format']['space_after']['value']['lines'], 1.2)
                self.assertTrue(last['format']['keep_with_next']['value'])
                self.assertTrue(last['format']['keep_lines_together']['value'])
                self.assertTrue(last['format']['page_break_before']['value'])
                self.assertFalse(last['format']['widow_orphan_control']['value'])
                run = last['runs'][0]
                fmt = run['format']
                self.assertEqual(run['character_style_istd'], 17)
                self.assertEqual(fmt['font_ascii']['value']['name'], '宋体')
                self.assertEqual(fmt['font_east_asian']['value']['name'], '方正小标宋简体')
                self.assertEqual(fmt['size']['value']['pt'], 18)
                self.assertFalse(fmt['bold']['value'])
                self.assertEqual(fmt['italic']['istd'], 17)
                self.assertEqual(fmt['underline']['value'], 'double')
                self.assertEqual(fmt['color']['value']['rgb'], '#0A141E')
                self.assertEqual(result['revision_and_hidden_text']['hidden'], 5)
                self.assertIn('effective_revision_view_unverified', result['review_limitations']['gap_codes'])
                self.assertFalse(result['review_limitations']['visual_pagination_verified'])

    def test_section_settings_and_header_border_reuse(self):
        result = read_format_review(make_headers(True))
        section = result['sections'][1]['properties']
        for key, expected in (('page_width', 16838), ('page_height', 11906), ('margin_left', 1700),
                              ('margin_right', 1550), ('gutter', 200), ('header_distance', 700), ('footer_distance', 640)):
            self.assertEqual(section[key]['value']['twips'], expected)
        self.assertEqual(section['margin_top']['value']['mode'], 'fixed')
        self.assertTrue(section['different_first_page']['value'])
        self.assertEqual(section['column_count']['value'], 2)
        self.assertEqual(section['orientation']['value'], 'landscape')
        slots = result['headers']['slots']
        self.assertFalse(slots[0]['paragraph_bottom_border_present'])
        self.assertTrue(slots[1]['paragraph_bottom_border_present'])
        line = slots[1]['border_lines'][0]['border']
        self.assertEqual((line['source'], line['value']['line_type']), ('style', 'double'))
        self.assertEqual((line['value']['width_pt'], line['value']['color']['rgb']), (1, '#FF0000'))
        self.assertIn('页眉线可能为形状', slots[1]['diagnostic'])
        self.assertEqual(slots[4]['inherited_from_section'], 1)
        self.assertEqual(slots[4]['border_lines'], slots[1]['border_lines'])
        self.assertFalse(read_format_review(make_headers(False))['headers']['slots'][1]['undecoded_graphic_object'])

    def test_unused_header_table_without_a_story_only_accepts_zero_cps(self):
        word, table = body_fixture()
        _attach(word, table, 11, bytes(52))
        result = read_format_review(_pack(word, table))
        self.assertEqual(result['headers'], {'status': 'unused_empty_header_table', 'slots': []})
        self.assertIn('unused_empty_header_table', result['diagnostic_counts'])
        table[-8] = 1
        with self.assertRaisesRegex(ParseError, 'without a header story'):
            read_format_review(_pack(word, table))

    def test_corruption_limits_and_piece_override(self):
        with self.assertRaisesRegex(ParseError, 'inheritance cycle'):
            read_format_review(_pack(*body_fixture(parent=16)))
        with patch('wps_review_styles.MAX_STYLE_DEPTH', 1):
            with self.assertRaisesRegex(ParseError, 'depth exceeded') as failure:
                read_styles(Region(styles(), '0Table'), lambda *args, **kw: None)
            self.assertEqual(failure.exception.status, 'resource_limit')
        for raw in (fonts()[:-1], b'\xff\xff\0\0'):
            with self.assertRaises(ParseError) as failure:
                read_fonts(Region(raw, '0Table'))
            self.assertIn(failure.exception.status, ('corrupt', 'resource_limit'))
        word, table = body_fixture()
        struct.pack_into('<I', word, 154 + 15 * 8, len(table) - 2)
        with self.assertRaisesRegex(ParseError, 'outside stream'):
            read_format_review(_pack(word, table))
        word, table = body_fixture()
        struct.pack_into('<I', word, 154 + 15 * 8, 0)
        with self.assertRaisesRegex(ParseError, 'Overlapping'):
            read_format_review(_pack(word, table))
        result = read_format_review(_pack(*body_fixture(prm=2)))
        self.assertIn('piece_prm_not_applied', result['diagnostic_counts'])

    def test_inline_papx_trailing_zero_preserves_complete_properties(self):
        # Literal layout from MarkAuthorsTable.doc, with a local style index.
        word, table = _papx_fixture(bytes.fromhex('13 a4 00 00 14 a4 00 00 07 24 01 00'))
        data = _pack(word, table)
        result = read_format_review(data, profile='review-details', paragraph_range='1:1')
        self.assertEqual(result['status'], 'partial')
        padding = [item['location'] for item in result['diagnostics'] if item['code'] == 'papx_trailing_zero_padding']
        self.assertEqual(padding, [{'stream': 'WordDocument', 'offset': 0x2025}])
        formatting = result['paragraphs'][0]['format']
        self.assertEqual(formatting['page_break_before']['value'], True)
        for name in ('space_before', 'space_after', 'page_break_before'):
            self.assertEqual(formatting[name]['source'], 'direct')
        with self.assertRaisesRegex(ParseError, 'outside stream') as failure:
            read_format_review(data, compatibility='strict')
        self.assertEqual(failure.exception.status, 'corrupt')
        self.assertEqual(failure.exception.location, padding[0])

    def test_papx_padding_compatibility_still_rejects_truncation(self):
        malformed = (
            ('incomplete opcode', '13 a4 00 00 14 a4 00 00 07 24 01 07', 'outside stream'),
            ('incomplete operand ending in zero', '13 a4 00 00 07 24 01 13 a4 00', 'Truncated.*operand'),
            ('odd-length record with incomplete opcode', '13 a4 00 00 00', 'outside stream'),
        )
        for name, properties, message in malformed:
            with self.subTest(name=name), self.assertRaisesRegex(ParseError, message) as failure:
                read_format_review(_pack(*_papx_fixture(bytes.fromhex(properties))))
            self.assertEqual(failure.exception.status, 'corrupt')
        word, table = _papx_fixture(bytes.fromhex('13 a4 00 00 14 a4 00 00 07 24 01 00'))
        word[8192 + 23] = 255
        with self.assertRaisesRegex(ParseError, 'Invalid paragraph property length') as failure:
            read_format_review(_pack(word, table))
        self.assertEqual(failure.exception.status, 'corrupt')

    def test_external_papx_trailing_byte_is_not_inline_padding(self):
        word, table = _papx_fixture(prl(0x6646, 'I', 0))
        properties = bytes.fromhex('13 a4 00 00 14 a4 00 00 07 24 01 00')
        external = struct.pack('<H', len(properties)) + properties
        data = synthetic_cfb({'WordDocument': bytes(word), '0Table': bytes(table), 'Data': external})
        with self.assertRaisesRegex(ParseError, 'outside stream') as failure:
            read_format_review(data)
        self.assertEqual(failure.exception.status, 'corrupt')
        self.assertEqual(failure.exception.location, {'stream': 'Data', 'offset': 13})

    def test_rtf_degrades_without_losing_stored_format_or_selected_text(self):
        raw = br'{\rtf1\ansi\qc Title\par Body\par}'
        result = read_format_review(raw, profile='review-details', paragraph_range='1:1')
        self.assertEqual((result['format'], result['status']), ('rtf', 'partial'))
        self.assertEqual(result['paragraphs'][0]['text'], 'Title')
        self.assertIn('font_table', result['unsupported_in_container'])

    def test_ooxml_preserves_stored_outline_metadata(self):
        raw = ooxml_package('<w:p><w:pPr><w:outlineLvl w:val="2"/></w:pPr><w:r><w:t>标题</w:t></w:r></w:p>')
        review = read_format_review(raw)
        self.assertEqual((review['format'], review['status']), ('ooxml-word', 'partial'))
        self.assertEqual(review['stored_paragraph_formats'], [{'index': 1, 'stored_outline_level': 2}])
        detail = read_format_review(raw, profile='review-details', paragraph_range='1:1')
        self.assertEqual(detail['paragraphs'][0]['text'], '标题')
        self.assertEqual(detail['paragraphs'][0]['stored_outline_level'], 2)

    def test_native_list_and_table_rows_route_through_cfb(self):
        data = list_and_table_fixture()
        overview = read_format_review(data)
        numbering = overview['numbering']
        self.assertEqual(numbering['paragraphs'], [{'paragraph': 1, 'kind': 'native_list', 'configuration_id': 1}])
        configuration = numbering['configurations'][0]
        self.assertEqual((configuration['id'], configuration['list_id'], configuration['start_at']), (1, 123, 5))
        self.assertEqual(configuration['template_text'], '\0.')
        row = overview['tables']['rows'][0]['format']
        self.assertEqual(row['column_count'], 2)
        self.assertEqual([col['width']['pt'] for col in row['widths']], [36, 54])
        self.assertEqual(row['table_borders']['edges']['inside_vertical']['line_type'], 'double')
        self.assertEqual(row['cells'][1]['borders']['bottom']['color']['rgb'], '#FF0000')
        self.assertEqual(row['table_alignment']['value'], 'center')
        self.assertEqual(row['table_indent']['left_origin']['twips'], 120)
        detail = read_format_review(data, profile='review-details', paragraph_range='1:1')
        self.assertEqual(detail['paragraphs'][0]['format']['first_line_indent']['value']['chars'], 1)

    def test_overview_reuses_only_identical_numbering_configurations(self):
        body = '甲\r乙\r丙\r丁\r'.encode('utf-16le')
        word, table = _streams(document([(body, False)]))
        _attach(word, table, 1, styles())
        _attach(word, table, 73, _list_table(style_id=15))
        table.extend(_lvl(nfc=0, papx=b''))
        _attach(word, table, 74, _lfo_table())
        groups = [b'\0\0' + prl(0x460B, 'h', ilfo) for ilfo in (1, 1, -1, 2)]
        _fkp(word, table, 13, [4096, 4100, 4104, 4108, 4112], groups, 5120)
        data = _pack(word, table)
        overview = read_format_review(data)['numbering']
        self.assertEqual([(row['paragraph'], row['configuration_id']) for row in overview['paragraphs']],
                         [(1, 1), (2, 1), (3, 2), (4, 3)])
        configurations = {row['id']: {key: value for key, value in row.items() if key != 'id'}
                          for row in overview['configurations']}
        self.assertEqual([configurations[index]['status'] for index in (1, 2, 3)], ['resolved', 'resolved', 'missing'])
        self.assertFalse(configurations[1]['preserve_logical_indents'])
        self.assertTrue(configurations[2]['preserve_logical_indents'])
        details = read_format_review(data, profile='review-details', paragraph_range='1:4')['paragraphs']
        self.assertEqual([configurations[row['configuration_id']] for row in overview['paragraphs']],
                         [paragraph['numbering'] for paragraph in details])

    def test_unsupported_sprms_and_evaluation_budget_are_explicit(self):
        word, table = body_fixture()
        # Replace a direct character bold code with an unsupported toggle.
        group = word.index(prl(0x0835, 'B', 0x80), 8704)
        struct.pack_into('<H', word, group, 0x087F)
        font_sprm = word.index(prl(0x4A4F, 'H', 0), 8704)
        struct.pack_into('<H', word, font_sprm, 0x486F)
        data = _pack(word, table)
        unknown_codes = {item.get('sprm') for item in read_format_review(data)['diagnostics']}
        self.assertTrue({'0x87f', '0x486f'} <= unknown_codes)
        with patch('wps_review.MAX_APPLIED_OPERANDS', 1):
            with self.assertRaises(ParseError) as failure:
                read_format_review(data)
        self.assertEqual(failure.exception.status, 'resource_limit')

    def test_cli_default_and_legacy_mode_contracts_and_lossless_review_pages(self):
        data = _pack(*body_fixture())
        with tempfile.TemporaryDirectory() as temp:
            Path(temp, 'test.wps').write_bytes(data)

            def cli(*flags):
                result = subprocess.run([sys.executable, '-I', '-S', '-B', str(ENTRY), 'test.wps', *flags],
                                        cwd=temp, check=False, capture_output=True)
                self.assertLessEqual(len(result.stdout), 32768)
                return result.returncode, json.loads(result.stdout)

            code, legacy = cli()
            self.assertEqual((code, legacy['schema_version']), (3, 'wps_content_v1'))
            self.assertNotIn('role_baselines', legacy)
            for mode in ('standard', 'maximum'):
                expected = read_bytes(data, source='test.wps', reading_mode=mode)
                code, actual = cli('--profile', 'full', '--reading-mode', mode)
                self.assertEqual(code, 3 if expected['status'] == 'partial' else 0)
                self.assertEqual(actual, json.loads(json.dumps(expected)))
            flags = ('--profile', 'review-details', '--paragraph-range', '2:3', '--max-output-bytes', '2200')
            code, page = cli(*flags)
            pages = [page]
            self.assertEqual(code, 3)
            while page['next_arguments']:
                code, page = cli(*page['next_arguments'])
                self.assertEqual(code, 3)
                self.assertLess(len(pages), 100)
                pages.append(page)
            expected = read_format_review(data, profile='review-details', paragraph_range='2:3', source='test.wps')
            self.assertGreater(len(pages), 1)
            self.assertEqual(assemble_pages(pages), expected)
            replay = pages[0]['next_arguments'].copy()
            replay[replay.index('--paragraph-range') + 1] = '1:3'
            self.assertEqual(cli(*replay)[0], 1)
            self.assertEqual(Path(temp, 'test.wps').read_bytes(), data)

    def test_review_default_pages_fill_existing_byte_budget(self):
        data = _pack(*body_fixture(repeats=12))
        with tempfile.TemporaryDirectory() as temp:
            Path(temp, 'test.wps').write_bytes(data)
            flags = ['--profile', 'review-details', '--paragraph-range', '1:12']
            pages = []
            while flags:
                cli = subprocess.run([sys.executable, '-I', '-S', '-B', str(ENTRY), 'test.wps', *flags],
                                     cwd=temp, check=False, capture_output=True)
                self.assertEqual(cli.returncode, 3, cli.stderr.decode())
                self.assertLessEqual(len(cli.stdout), 32768)
                page = json.loads(cli.stdout)
                pages.append(page)
                self.assertLess(len(pages), 10)
                flags = page['next_arguments']
                if flags:
                    self.assertGreaterEqual(len(cli.stdout), 32736)
                    self.assertEqual(flags[flags.index('--page-size') + 1], '32768')
            self.assertGreater(len(pages), 1)
            expected = read_format_review(data, profile='review-details', paragraph_range='1:12', source='test.wps')
            self.assertEqual(assemble_pages(pages), expected)
            oversized = subprocess.run([sys.executable, '-I', '-S', '-B', str(ENTRY), 'test.wps',
                                        '--profile', 'review', '--max-output-bytes', '32769'],
                                       cwd=temp, check=False, capture_output=True)
            self.assertEqual(oversized.returncode, 2)
            self.assertEqual(oversized.stdout, b'')
            self.assertIn(b'max-output-bytes must be 512..32768', oversized.stderr)
