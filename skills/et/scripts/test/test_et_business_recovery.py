# SPDX-License-Identifier: MIT
"""Exercise recovery at actual parser, CLI, query and page boundaries."""
from pathlib import Path
import struct
import unittest

import test_compute_et as compute
import test_value_integrity as integrity
from test_wps_biff8 import cell, formula, rec, string, workbook
from test_wps_ooxml_sheet import package, T
from et_parse_page import read_page
from et_value_integrity import check_selection
from read_et import read_bytes
from wps_biff8 import parse_stream


class BusinessRecoveryTests(unittest.TestCase):
    """Check when isolated defects can and cannot be ignored in business totals."""

    work: Path
    setUp = compute.TestEtCompute.setUp
    invoke = compute.TestEtCompute.invoke
    write_book = compute.TestEtCompute.write_book
    read_cli = integrity.RangeIntegrityTests.read_cli

    def test_auxiliary_cells_do_not_block_but_predicates_matter(self):
        sheet = compute.sheet_bytes(1).replace(b'</row><row r="2">', b'<c r="C1" t="inlineStr"><is><t>aux</t></is></c></row><row r="2">')
        sheet = sheet.replace(b'<v>0.1</v></c>', b'<v>0.1</v></c><c r="C2"><f>2</f><v/></c>')
        self.write_book(sheet)
        source = self.work / 'source.et'
        before = source.read_bytes()
        self.assertEqual(self.read_cli('--summary')['recovery_summary']['actions'], {'formula_without_cache': 1})
        metric = {'op': 'sum', 'column': '金额'}
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'aggregates': {'total': metric},
                 'sources': {'f': {'file': 'source.et', 'sheet': 'Data', 'range': 'A1:C2', 'header_rows': 1}}}
        code, output = self.invoke(query=query)
        self.assertEqual(code, 0, output)
        self.assertEqual(output['groups'][0]['values']['total']['raw'], '0.1')
        evidence = output['sources']['f']
        self.assertEqual(evidence['range_integrity']['status'], 'unverified')
        self.assertTrue(evidence['source_partial'])
        self.assertEqual(evidence['field_integrity']['required_columns'], ['B'])
        self.assertEqual(evidence['field_integrity']['status'], 'complete')
        for target in (metric, query):
            target['where'] = {'or': [{'and': [{'column': 'aux', 'op': 'is_blank'}]}]}
            code, output = self.invoke(query=query)
            self.assertEqual(code, 3, output)
            self.assertEqual(output['sources']['f']['field_integrity']['required_columns'], ['B', 'C'])
            self.assertEqual(output['sources']['f']['field_integrity']['affected_cell_examples'], ['C2'])
            del target['where']
        query['aggregates'] = {'rows': {'op': 'count'}}
        code, output = self.invoke(query=query)
        # Physical count depends on the row bounds, not the auxiliary formula cache.
        self.assertEqual(code, 0, output)
        self.assertEqual(output['groups'][0]['values']['rows']['raw'], 1)
        self.assertEqual(output['sources']['f']['field_integrity']['required_columns'], [])
        self.assertEqual(output['sources']['f']['field_integrity']['row_basis'], 'physical_range')
        self.assertEqual(output['sources']['f']['range_integrity']['status'], 'unverified')
        self.assertEqual(source.read_bytes(), before)

    def test_lookup_product_and_date_dependencies(self):
        def data(headers, row):
            labels = ''.join(f'<c r="{col}1" t="inlineStr"><is><t>{name}</t></is></c>' for col, name in zip('ABCDE', headers))
            return (f'<worksheet xmlns="{T}"><sheetData><row r="1">{labels}</row>'
                    f'<row r="2"><c r="A2" t="str"><v>001</v></c>{row}</row></sheetData></worksheet>').encode()

        fact = ('<c r="B2"><v>12</v></c><c r="C2"><v>3.5</v></c><c r="D2" t="str"><v>2026-12-16</v></c>'
                '<c r="E2"><f>1</f></c>')
        dimension = '<c r="B2" t="str"><v>华东</v></c><c r="C2"><f>1</f></c>'
        self.write_book(data(['编号', '数量', '单价', '日期', '备注'], fact))
        self.write_book(data(['机构', '大区', '备注'], dimension), 'region.et')
        query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                 'sources': {'f': {'file': 'source.et', 'sheet': 'Data', 'range': 'A1:E2', 'header_rows': 1, 'types': {'日期': 'date'}},
                             'd': {'file': 'region.et', 'sheet': 'Data', 'range': 'A1:C2', 'header_rows': 1}},
                 'lookups': [{'source': 'd', 'on': [{'left': '编号', 'right': '机构'}],
                              'cardinality': 'many_to_one', 'select': {'地区': '大区'}}],
                 'row_products': {'金额': ['数量', '单价']},
                 'date_buckets': [{'column': '日期', 'as': '月份', 'unit': 'month'}],
                 'group_by': ['月份', '地区'], 'aggregates': {'total': {'op': 'sum', 'column': '金额'}}}
        code, output = self.invoke(query=query)
        self.assertEqual(code, 0, output)
        self.assertEqual(output['groups'][0]['key'], {'月份': '2026-12', '地区': '华东'})
        self.assertEqual(float(output['groups'][0]['values']['total']['raw']), 42)
        for alias, columns in [('f', ['A', 'B', 'C', 'D']), ('d', ['A', 'B'])]:
            source = output['sources'][alias]
            self.assertEqual(source['range_integrity']['status'], 'unverified')
            self.assertEqual(source['field_integrity']['required_columns'], columns)
        for ref in ('A2', 'B2'):
            other = f'<c r="{ref}" t="str"><v>冲突</v></c>'
            self.write_book(data(['机构', '大区', '备注'], dimension + other), 'region.et')
            code, output = self.invoke(query=query)
            self.assertEqual(code, 3, output)
            self.assertEqual(output['sources']['d']['field_integrity']['affected_cell_examples'], [ref])

    def test_cache_identity_and_valid_empty_string(self):
        for raw in ('', '<v/>', '<v>not_numeric</v>'):
            missing = f'<c r="A1"><f>6*7</f>{raw}</c>'
            cached = '<c r="A1"><f>6*7</f><v>42</v></c>'
            value = read_bytes(package(cells=missing))
            self.assertEqual(value['sheets'][0]['cells']['A1']['cache_status'], 'missing')
            self.assertTrue(value['omissions_affect_cell_values'])
            for pair in (cached + missing, missing + cached):
                result = read_bytes(package(cells=pair))
                self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 42)
                self.assertFalse(result['omissions_affect_cell_values'], result.get('value_integrity'))
                self.assertEqual(result['recovery_summary']['actions']['duplicate_formula_cache_recovered'], 1)
            conflict = read_bytes(package(cells=missing + cached.replace('6*7', '40+2')))
            self.assertTrue(conflict['omissions_affect_cell_values'])
        empty = read_bytes(package(cells='<c r="A1" t="str"><f>""</f><v/></c>'))
        self.assertEqual(empty['sheets'][0]['cells']['A1']['value'], '')
        self.assertFalse(empty['omissions_affect_cell_values'])

    def test_duplicate_candidates_and_paging(self):
        number = '<c r="A1"><v>23</v></c>'
        for prefix, action, risk in [(number, 'duplicate_identical', False), (number.replace('23', '23.00'), 'duplicate_identical', False), ('<c r="A1" s="0"/>', 'duplicate_style_only', False),
                                      ('<c r="A1"/>', 'duplicate_blank_candidate', True)]:
            result = read_bytes(package(cells=prefix + number))
            self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 23)
            self.assertEqual(result['omissions_affect_cell_values'], risk, result.get('value_integrity'))
            self.assertEqual(result['recovery_summary']['actions'], {action: 1})
        data = package(cells=number + '<c r="B1"><v>6</v></c>' + number.replace('23', '24') * 5)
        result = read_bytes(data)
        stored = result['sheets'][0]['cells']['A1']
        self.assertEqual(stored['value'], 23)
        self.assertEqual(len(stored['duplicate_candidates']), 3)
        self.assertEqual(stored['duplicate_candidates'][0]['value'], 24)
        self.assertTrue(stored['duplicate_candidates_truncated'])
        page = read_page(data, page_size=1)
        second = read_page(data, page_size=1, cursor=page['next_cursor'])
        self.assertTrue(second['omissions_affect_cell_values'])
        self.assertEqual(second['recovery_summary']['actions'], {'duplicate_conflict': 5})

    def test_shared_string_indices_survive_corruption(self):
        cells = ''.join(f'<c r="{letter}1" t="s"><v>{i}</v></c>' for i, letter in enumerate('ABC')) + '<c r="D1"><v>5</v></c>'
        opening = f'<sst xmlns="{T}"><si><t>第一</t></si><si><t>broken'
        for tail in ('', '\x01</t></si><si><t>第三</t></si></sst>'):
            result = read_bytes(package(cells=cells, overrides={'xl/sharedStrings.xml': opening + tail}))
            sheet = result['sheets'][0]
            self.assertEqual(sheet['cells']['A1']['value'], '第一')
            self.assertNotIn('B1', sheet['cells'])
            if tail:
                self.assertEqual(sheet['cells']['C1']['value'], '第三')
            self.assertEqual(sheet['cells']['D1']['value'], 5)
            self.assertEqual(check_selection(result, sheet, (1, 4, 1, 4))['status'], 'complete')
            self.assertEqual(check_selection(result, sheet, (1, 2, 1, 2))['status'], 'unverified')
            self.assertEqual(result['recovery_summary']['actions']['shared_strings_recovered'], 2 if tail else 1)

    def test_scoped_damage_and_closed_prefix(self):
        for tail, code, action in [('</sheetData>', 0, 'xml_root_closed'),
                                   ('<row r="4"><c r="A4"><v>1', 3, 'xml_complete_prefix')]:
            self.write_book(compute.sheet_bytes(suffix=tail))
            actual, output = self.invoke()
            self.assertEqual(actual, code, output)
            self.assertEqual(output['sources']['f']['recovery_summary']['actions'], {action: 1})
            self.assertEqual(output['by_key']['["001"]']['values']['合计']['raw'], '0.2')
        damaged = '<c r="A1"><v>3</v></c><c r="B1"><v>4\x01</v></c><c r="C1"><v>5</v></c>'
        result = read_bytes(package(cells=damaged))
        sheet = result['sheets'][0]
        self.assertEqual(set(sheet['cells']), {'A1', 'C1'})
        self.assertEqual(check_selection(result, sheet, (1, 3, 1, 3))['status'], 'complete')
        self.assertEqual(check_selection(result, sheet, (1, 2, 1, 2))['affected_cell_examples'], ['B1'])

    def test_over_limit_defects_preserve_prefix_and_block_complete_totals(self):
        damaged = '<c r="A1"><v>7</v></c><c r="B1"><v>1\x01</v></c><c r="C1"><v>2\x02</v></c>'
        damaged += ''.join(f'<c r="{col}1"><v>3\x01</v></c>' for col in 'DEFGHIJ')
        result = read_bytes(package(cells=damaged))
        self.assertTrue(result['omissions_affect_cell_values'])
        self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 7)
        self.assertEqual(result['recovery_summary']['actions'], {'xml_complete_prefix': 1})
        shared = f'<sst xmlns="{T}"><si><t>saved</t></si><si><t>x\x01</t></si><si><t>y\x01</t></si></sst>'
        cells = '<c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c>'
        result = read_bytes(package(cells=cells, overrides={'xl/sharedStrings.xml': shared}))
        self.assertEqual(result['sheets'][0]['cells']['A1']['value'], 'saved')
        self.assertTrue(result['omissions_affect_cell_values'])
        self.assertTrue(any(item.get('sst_index') == 1 for item in result['recovery_summary']['examples']))

    def test_closing_root_keeps_valid_trailing_metadata(self):
        suffix = '</sheetData><mergeCells count="1"><mergeCell ref="C1:D1"/></mergeCells>'
        raw = compute.sheet_bytes(1, suffix=suffix)
        result = read_bytes(package(overrides={'xl/worksheets/sheet1.xml': raw}))
        self.assertFalse(result['omissions_affect_cell_values'])
        self.assertEqual(len(result['sheets'][0]['merges']), 1)
        self.assertEqual(result['recovery_summary']['actions'], {'xml_root_closed': 1})

    def test_binary_string_loss_follows_references(self):
        text = rec(0x00FD, cell(0, 0) + struct.pack('<I', 0))
        bad = rec(0x00FD, cell(0, 1) + struct.pack('<I', 1))
        number = rec(0x0203, cell(0, 2) + struct.pack('<d', 42))
        for use_bad in (False, True):
            raw = workbook([text + number + (bad if use_bad else b'')], strings=['已存', '损坏'])
            damaged = raw.replace(string('损坏'), struct.pack('<H', 9) + string('损坏')[2:])
            result = parse_stream(damaged)
            sheet = result['sheets'][0]
            self.assertEqual(sheet['cells']['A1']['value'], '已存')
            self.assertEqual(sheet['cells']['C1']['value'], 42)
            self.assertEqual(result['omissions_affect_cell_values'], use_bad)
            self.assertEqual(check_selection(result, sheet, (1, 3, 1, 3))['status'], 'complete')
            self.assertEqual(result['recovery_summary']['actions']['shared_strings_recovered'], 1)
            if use_bad:
                self.assertEqual(check_selection(result, sheet, (1, 2, 1, 2))['affected_cell_examples'], ['B1'])

    def test_binary_duplicates_and_invalid_cache(self):
        first = rec(0x0203, cell(0, 0) + struct.pack('<d', 42))
        for second, risk in ((first, False), (rec(0x0203, cell(0, 0) + struct.pack('<d', 23)), True)):
            result = parse_stream(workbook([first + second], strings=[]))
            self.assertEqual(result['cell_count'], 1)
            self.assertEqual(result['omissions_affect_cell_values'], risk, result.get('value_integrity'))
        invalid = formula(0, 1, struct.pack('<d', float('nan')))
        result = parse_stream(workbook([first + invalid], strings=[]))
        stored = result['sheets'][0]['cells']['B1']
        self.assertEqual(stored['cache_status'], 'missing')
        self.assertEqual(stored['formula']['tokens_hex'], '1e2a00')
        self.assertTrue(result['omissions_affect_cell_values'])
