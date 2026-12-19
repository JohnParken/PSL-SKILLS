"""Spreadsheet runtime package cases."""
import json
import shutil
import struct
import subprocess
import sys
from unittest.mock import patch
from xml.etree import ElementTree
import zipfile

from runtime_package_support import FIXTURE_ROOT, ROOT, RuntimePackageBase, digest


class RuntimePackageSpreadsheetCases(RuntimePackageBase):
    """Runtime package acceptance cases."""

    def test_tll_xlsx_sort_from_readonly_package(self):
        """Deliver a sorted copy without the source tree or another Skill."""
        self.workbook()
        source = (self.work / 'source.xlsx').read_bytes()
        result = self.invoke('tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--sort', 'source.xlsx', '--output', 'sorted.xlsx',
                             payload={'sheet': 'Data', 'range': 'A1:B3', 'sort': [{'header': '金额'}]},
                             interpreter=self.tll_xlsx_python(), site_packages=True)
        receipt = json.loads(result.stdout)
        self.assertTrue(receipt['business_content_verified'])
        self.assertTrue(receipt['format_preservation']['verified'])
        self.assertEqual(receipt['content_summary']['moved_rows'], 2)
        filtered = self.invoke('tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--rows', 'source.xlsx', '--output', 'selected.xlsx',
                               payload={'sheet': 'Data', 'range': 'A1:B3', 'filters': [{'column': 'B', 'op': 'lt', 'value': 10}]},
                               interpreter=self.tll_xlsx_python(), site_packages=True)
        self.assertTrue(json.loads(filtered.stdout)['format_preservation']['verified'])
        self.assertEqual((self.work / 'selected.xlsx').read_bytes(), (self.work / 'output/package-test/selected.xlsx').read_bytes())
        self.run_tll_python('from openpyxl import load_workbook\n'
                           'assert list(load_workbook("selected.xlsx")["Data"].values) == [("机构","金额"),("乙",8)]')
        self.assertEqual(source, (self.work / 'source.xlsx').read_bytes())
        self.assertEqual((self.work / 'sorted.xlsx').read_bytes(), (self.work / 'output/package-test/sorted.xlsx').read_bytes())
        self.run_tll_python('from openpyxl import load_workbook\n'
                            'assert list(load_workbook("sorted.xlsx")["Data"].values) == [("机构","金额"),("乙",8),("000123",12)]')

    def test_et_synthetic_ooxml_read_and_analysis(self):
        """Use the installed ET reader and analyzer on a synthetic OOXML workbook."""
        self.invoke('et', 'et_cli.py', 'run', '--check')
        self.invoke('et', 'analyze_et.py', '--check')
        self.workbook()
        source = (self.work / 'source.xlsx').read_bytes()
        (self.work / 'synthetic.et').write_bytes(source)
        read = self.invoke('et', 'et_cli.py', 'run', 'synthetic.et', expected=(0, 3))
        self.assertIn('000123', read.stdout)
        page = json.loads(read.stdout)
        self.assertEqual(page['schema_version'], 'et_content_page_v1')
        self.assertLessEqual(len(read.stdout.encode('utf-8')), 32768)
        self.assertFalse(page['has_more'])
        content = json.loads(self.invoke('et', 'et_cli.py', 'run', 'synthetic.et', '--all-content', expected=(0, 3)).stdout)
        self.assertEqual(content['schema_version'], 'et_content_v1')
        full = json.loads(self.invoke('et', 'et_cli.py', 'run', 'synthetic.et', '--profile', 'full', expected=(0, 3)).stdout)
        self.assertEqual(content['source_schema_version'], full['schema_version'])
        self.assertNotEqual(full['schema_version'], 'et_content_v1')
        self.assertEqual({i['code'] for i in content['issues']}, {i['code'] for i in full['issues']})
        for old_sheet, new_sheet in zip(full['sheets'], content['sheets']):
            self.assertEqual(set(old_sheet['cells']), set(new_sheet['cells']))
            for ref, cell in old_sheet['cells'].items():
                self.assertEqual(cell['value'], new_sheet['cells'][ref]['value'])
                self.assertEqual(cell['type'], new_sheet['cells'][ref]['type'])
        result = self.invoke('et', 'analyze_et.py', 'synthetic.et', '--sheet', 'Data', '--range', 'A1:B3', '--header-rows', '1', expected=(0, 3))
        data = json.loads(result.stdout)
        self.assertEqual(data['schema_version'], 'et_table_analysis_v1')
        numeric = [value for value in data['profiles'].values() if value['numeric_count']]
        self.assertEqual(len(numeric), 1)
        self.assertEqual(str(numeric[0]['sum']), '20')
        self.assertEqual(numeric[0]['numeric_count'], 2)
        self.assertEqual((self.work / 'synthetic.et').read_bytes(), source)

    def test_et_default_chart_from_readonly_package(self):
        """Return accessible chart caches through the default ET content view."""
        fixture_dir = FIXTURE_ROOT / 'skills/et/scripts/test'
        scripts = ROOT / 'skills/et/scripts'
        code = ('import sys; from pathlib import Path\n'
                'sys.path[:0] = sys.argv[1:]\n'
                'from test_et_visible_content import chart_package\n'
                "Path('chart.et').write_bytes(chart_package())\n")
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(fixture_dir), str(scripts)],
                       cwd=self.work, env=self.env, check=True, capture_output=True, text=True)
        before = (self.work / 'chart.et').read_bytes()
        result = json.loads(self.invoke('et', 'read_et.py', 'chart.et', expected=3).stdout)
        self.assertEqual(result['schema_version'], 'et_content_page_v1')
        self.assertFalse(result['has_more'])
        fragments = {tuple(item['path']): item['data'] for item in result['items'] if item['kind'] == 'chart_fragment'}
        self.assertEqual(fragments[('title',)]['text'], '收入')
        self.assertEqual(fragments[('series', 0, 'val', 'points', 0)]['value'], '1.2500')
        self.assertEqual(fragments[('series', 0, 'cat', 'cache_status')], 'incomplete')
        self.assertNotIn('xl/charts/', json.dumps(result))
        self.assertEqual((self.work / 'chart.et').read_bytes(), before)

    def test_et_synthetic_biff8_compatibility_in_readonly_package(self):
        """Read synthetic BIFF8 content and report compatibility gaps in isolation."""
        fixture_root = FIXTURE_ROOT / 'skills/et/scripts/test'
        with patch.object(sys, 'path', [str(fixture_root), *sys.path]):
            from test_wps_biff8 import cell, rec, workbook
            from test_wps_biff8_links import external_book
            from test_wps_cfb import synthetic_cfb
            from test_wps_embedded_charts import CHART, DRAWING, GROUP, OBJECT
        malformed_chart = CHART.replace(rec(0x1001, bytes(2)), rec(0x1001, b'x'))
        sheet = rec(0xEC, DRAWING) + rec(0x5D, OBJECT) + malformed_chart
        sheet += rec(0x0203, cell(1, 0) + struct.pack('<d', 42))
        xti = rec(0x0017, struct.pack('<HHhh', 1, 0, 0, 0))
        stream = workbook([sheet], extra_global=external_book() + xti + rec(0xEB, GROUP))
        source = synthetic_cfb({'Workbook': stream}) + b'\0' * 3
        path = self.work / 'synthetic.et'
        path.write_bytes(source)
        response = self.invoke('et', 'et_cli.py', 'run', path.name, expected=3)
        result = json.loads(response.stdout)
        self.assertEqual(result['schema_version'], 'et_content_page_v1')
        self.assertFalse(result['has_more'])
        self.assertLessEqual(len(response.stdout.encode('utf-8')), 32768)
        self.assertNotIn('uninterpreted_metadata', result)
        full = json.loads(self.invoke('et', 'et_cli.py', 'run', path.name, '--profile', 'full', expected=3).stdout)
        self.assertEqual(full['schema_version'], 'biff8_readonly_v1')
        self.assertIn('uninterpreted_metadata', full)
        self.assertEqual({i['code'] for i in result['issues']}, {i['code'] for i in full['issues']})
        self.assertEqual(sum(i['count'] for i in result['issues']), sum(i.get('count', 1) for i in full['issues']))
        row_item = next(item for item in result['items'] if item['kind'] == 'row' and item['row'] == 2)
        self.assertEqual((row_item['cells']['A']['t'], row_item['cells']['A']['v']), ('number', '42'))
        self.assertEqual(row_item['cells']['A']['ni']['status'], 'unknown')
        cell_mode = json.loads(self.invoke('et', 'et_cli.py', 'run', path.name, '--cell-items', expected=3).stdout)
        cell_result = next(item['data'] for item in cell_mode['items'] if item['kind'] == 'cell' and item['cell'] == 'A2')
        self.assertEqual(cell_result['value'], full['sheets'][0]['cells']['A2']['value'])
        self.assertEqual((cell_result['type'], cell_result['value']), ('number', '42'))
        self.assertEqual(result['cell_value_coverage'], 'complete_within_declared_sheets')
        codes = {item['code'] for item in result['issues']}
        self.assertTrue({'cfb_zero_trailing_padding_ignored', 'external_links_retained_opaque', 'embedded_chart_retained_opaque'} <= codes)
        self.assertEqual(path.read_bytes(), source)

    def test_tll_xlsx_archive_and_protected_input(self):
        """Archive a verified workbook in TLL-XLSX while protecting source inputs."""
        (self.work / 'input.txt').write_bytes(b'protected input')
        (self.work / 'final.txt').write_bytes(b'verified result')
        archived = self.invoke('tll-xlsx', 'archive_delivery.py', 'final.txt', '--protect-input', 'input.txt',
                               '--sha256', digest(b'verified result'))
        self.assertEqual(json.loads(archived.stdout)['archive_status'], 'success')
        self.assertEqual((self.work / 'input.txt').read_bytes(), b'protected input')
        self.assertEqual((self.work / 'output/package-test/final.txt').read_bytes(), b'verified result')

    def test_tll_xlsx_pinned_dependency_read_write_and_profile(self):
        """Check workbook creation, readback and profiles with the pinned dependencies."""
        entry = 'xlsx_cli.py'
        dependencies = json.loads(self.invoke('tll-xlsx', entry, 'capabilities').stdout)
        self.assertEqual(dependencies['skill'], 'tll-xlsx')
        self.assertEqual(dependencies['dependencies'], ['openpyxl==3.0.7', 'pandas==2.3.3'])
        missing = self.invoke('tll-xlsx', entry, 'run', 'check', expected=1)
        self.assertEqual(json.loads(missing.stdout)['status'], 'failed')
        tll_python = self.tll_xlsx_python()

        def call(script, *args, **kwargs):
            response = self.invoke('tll-xlsx', script, *args, site_packages=True,
                                   interpreter=tll_python, **kwargs)
            return json.loads(response.stdout)

        checked = call(entry, 'run', 'check', '--write')
        self.assertEqual(checked['dependencies'], {'openpyxl': '3.0.7', 'pandas': '2.3.3'})
        self.assertEqual(checked['task_write_check'], 'passed')
        legacy_cells = {f'A{row}': {'value': 'data中' * 70} for row in range(1, 80)}
        call('run_xlsx_task.py', '--ai-notice', '--create', 'long-legacy.xlsx',
             payload={'sheets': [{'name': 'Data', 'cells': legacy_cells}]})
        legacy_view = self.invoke('tll-xlsx', entry, 'run', 'read', 'long-legacy.xlsx', '--legacy-view',
                                  site_packages=True, interpreter=tll_python)
        self.assertGreater(len(legacy_view.stdout), 12000)
        self.assertLessEqual(len(legacy_view.stdout.encode('utf-8')), 32768)
        self.assertEqual('xlsx_read_view_v1', json.loads(legacy_view.stdout)['schema_version'])
        cells = {'A1': {'value': 'Code'}, 'B1': {'value': 'Actual'}, 'C1': {'value': 'Target'},
                 'D1': {'value': 'Rate'}, 'A2': {'value': '001'}, 'A3': {'value': '002'},
                 'B2': {'value': 78}, 'B3': {'value': -78}, 'C2': {'value': 100}, 'C3': {'value': 100},
                 'D2': {'formula': 'B2/C2', 'number_format': '0.##%'},
                 'D3': {'formula': 'B3/C3', 'number_format': '0.##%;[Red](0.00%);0%'}}
        chart = {'type': 'column', 'title': 'Performance', 'data': 'B1:B3', 'categories': 'A2:A3',
                 'titles_from_data': True, 'anchor': 'F2'}
        spec = {'sheets': [{'name': 'Data', 'cells': cells, 'charts': [chart]}]}
        output = 'tll-xlsx.xlsx'
        receipt = call('run_xlsx_task.py', '--ai-notice', '--create', output, payload=spec)
        self.assertEqual(receipt['archive_status'], 'success')
        self.assertTrue(receipt['archive_verified'])
        self.assertTrue(receipt['cleanup_complete'])
        self.assertEqual(receipt['sha256'], digest((self.work / output).read_bytes()))
        self.assertTrue(receipt['same_turn_edit_ready'])
        main = self.work / output
        archive_dir = self.work / 'output' / 'package-test'
        archived = archive_dir / output
        original = main.read_bytes()
        before = {path.name for path in archive_dir.iterdir()}
        repeated = call('run_xlsx_task.py', '--ai-notice', '--create', output, payload=spec, expected=1)
        self.assertIn('already exists', repeated['message'])
        self.assertEqual(main.read_bytes(), original)
        self.assertEqual(archived.read_bytes(), original)
        self.assertEqual({path.name for path in archive_dir.iterdir()}, before)
        self.assertEqual(list(self.work.glob(main.stem + '_第*版.xlsx')), [])
        page = call(entry, 'run', 'read', output)
        self.assertEqual(page['status'], 'ok')
        notice_check = self.run_tll_python(
            'import json\n'
            'from openpyxl import load_workbook\n'
            'book = load_workbook("tll-xlsx.xlsx", data_only=True)\n'
            'notice = book["AI生成声明"]\n'
            'values = [str(value) for row in notice.iter_rows(values_only=True) '
            'for value in row if value is not None]\n'
            'print(json.dumps(values, ensure_ascii=False))\n'
            'book.close()\n'
        )
        self.assertIn('本内容由AI生成，仅供参考。', json.loads(notice_check.stdout))
        rows = {item['row']: item['cells'] for item in page['items'] if item['kind'] == 'row'}
        self.assertEqual(rows[2]['A'], '001')
        self.assertEqual(rows[2]['D']['pct'], '78%')
        self.assertEqual(rows[3]['D']['pct'], '(78.00%)')
        self.assertTrue(any(item['kind'] == 'chart' for item in page['items']))
        profile = call(entry, 'run', 'pandas-profile', output, '--sheet', 'Data')
        self.assertEqual(profile['status'], 'ok')
        self.assertEqual(profile['sheets']['Data']['shape'], {'rows': 2, 'cols': 4})

        patch_payload = {'arguments': ['edit', 'tll-xlsx.xlsx', '@patch', 'tll-edited.xlsx'],
                         'configs': {'patch': {'sheets': [{'name': 'Data', 'cells': {'B2': {'value': 81}}}]}}}
        edited = call('run_xlsx_task.py', '--ai-notice', payload=patch_payload)
        self.assertTrue(edited['archive_verified'])
        page = call(entry, 'run', 'read', 'tll-edited.xlsx')
        changed = next(item['cells']['D'] for item in page['items'] if item['kind'] == 'row' and item['row'] == 2)
        self.assertEqual(changed['pct'], '81%')
        continued = call('run_xlsx_task.py', '--ai-notice', '--continue-edit',
                         edited['output'], edited['sha256'],
                         payload={'sheets': [{'name': 'Data', 'cells': {'B2': {'value': 82}}}]})
        self.assertEqual(continued['output'], edited['output'])
        self.assertTrue(continued['same_turn_edit_ready'])
        self.assertTrue(continued['archive_verified'])
        latest = (self.work / edited['output']).read_bytes()
        self.assertEqual(continued['sha256'], digest(latest))
        self.assertEqual((self.work / 'output' / 'package-test' / edited['output']).read_bytes(), latest)
        self.assertFalse(list(self.work.glob('tll-edited_第*版.xlsx')))

        self.write_json('defined-names-spec.json', {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': '012'}}}]})
        call('stdlib_xlsx.py', 'create', 'defined-names-spec.json', 'defined-names.xlsx')
        with zipfile.ZipFile(self.work / 'defined-names.xlsx') as source:
            members = {member.filename: source.read(member) for member in source.infolist()}
        workbook_xml = ElementTree.fromstring(members['xl/workbook.xml'])
        workbook_ns = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
        defined_names = ElementTree.SubElement(workbook_xml, workbook_ns + 'definedNames')
        global_name = ElementTree.SubElement(defined_names, workbook_ns + 'definedName', {'name': 'GlobalRate'})
        global_name.text = '0.5'
        local_name = ElementTree.SubElement(defined_names, workbook_ns + 'definedName',
                                            {'name': 'LocalLabel', 'localSheetId': '0'})
        local_name.text = "'Data'!$A$1"
        members['xl/workbook.xml'] = ElementTree.tostring(workbook_xml, encoding='utf-8', xml_declaration=True)
        with zipfile.ZipFile(self.work / 'defined-names.xlsx', 'w', zipfile.ZIP_DEFLATED) as destination:
            for member, content in members.items():
                destination.writestr(member, content)
        page = call(entry, 'run', 'read', 'defined-names.xlsx')
        scopes = {item['data']['name']: item['data']['scope'] for item in page['items'] if item['kind'] == 'defined_name'}
        self.assertEqual(scopes, {'GlobalRate': 'workbook', 'LocalLabel': 'Data'})

    def test_shared_xlsx_sheet_hints_report_widths_and_layout_check(self):
        """Verify worksheet hints, report widths and layout checks in TLL-XLSX."""
        tll_python = self.tll_xlsx_python()

        values = {
            'A1': '基层信息公开事项汇总表', 'A2': '序号', 'B2': '公开事项', 'D2': '说明',
            'B3': '事项名称', 'C3': '金额（万元）', 'A4': '001', 'B4': '政府预算',
            'C4': 1234.5, 'D4': '具体公开要求详见事项说明。', 'A5': '说明：本表用于本期公开事项汇总。',
        }
        spec = {'sheets': [{'name': '进度', 'cells': {ref: {'value': value} for ref, value in values.items()}},
                           {'name': '附表', 'cells': {'A1': {'value': '保留默认宽度'}}}]}
        explicit = {**spec, 'column_widths': {'进度': {'A': 19, 'B': 31, 'D': 35.5}}}
        expected_layout = {'merges': ['A1:D1', 'A2:A3', 'B2:C2', 'D2:D3', 'A5:D5'],
                           'wrap_cells': ['A5'], 'black_grid': 'A2:D4',
                           'orientation': 'landscape', 'paper_size': 'A4'}

        def run(script, *args, expected=0, payload=None):
            return self.invoke('tll-xlsx', script, *args, interpreter=tll_python, site_packages=True,
                               expected=expected, payload=payload)

        baseline, output = 'tll-default.xlsx', 'tll-wider.xlsx'
        for filename, create in ((baseline, spec), (output, explicit)):
            receipt = json.loads(run('run_xlsx_task.py', '--ai-notice-cell', '附表', 'C1', '--create', filename,
                                     payload=create).stdout)
            self.assertIs(receipt['archive_verified'], True)
            self.assertIs(receipt['cleanup_complete'], True)
        inspect_code = (
            'import json, sys\n'
            'from openpyxl import load_workbook\n'
            'reports = {}\n'
            'for filename in sys.argv[1:]:\n'
            '    book = load_workbook(filename)\n'
            '    progress = book["进度"]\n'
            '    appendix = book["附表"]\n'
            '    reports[filename] = {"widths": [progress.column_dimensions[col].width for col in "ABD"], '
            '"progress_c": progress.column_dimensions["C"].width, '
            '"appendix_a": appendix.column_dimensions["A"].width, "a4": progress["A4"].value, '
            '"notice_cell": appendix["C1"].value}\n'
            '    book.close()\n'
            'print(json.dumps(reports, ensure_ascii=False))\n'
        )
        inspect = self.run_tll_python(inspect_code, baseline, output)
        layouts = json.loads(inspect.stdout)
        self.assertEqual(layouts[output]['widths'], [19, 31, 35.5])
        self.assertEqual(layouts[output]['progress_c'], layouts[baseline]['progress_c'])
        self.assertEqual(layouts[output]['appendix_a'], layouts[baseline]['appendix_a'])
        self.assertEqual(layouts[output]['a4'], '001')
        self.assertEqual(layouts[output]['notice_cell'], '本内容由AI生成，仅供参考。')
        raw_before = (self.work / output).read_bytes()
        report = json.loads(run('xlsx_cli.py', 'run', 'check-layout', output, '--sheet', '进度',
                                payload=expected_layout).stdout)
        self.assertEqual((report['status'], report['source_sha256']), ('ok', digest(raw_before)))
        self.assertTrue(all(check['passed'] is True for check in report['checks']))
        failed = json.loads(run('xlsx_cli.py', 'run', 'check-layout', output, '--sheet', '进度',
                                payload={'orientation': 'portrait'}, expected=1).stdout)
        self.assertEqual(failed['error_code'], 'layout_mismatch')
        self.assertEqual((self.work / output).read_bytes(), raw_before)
        invalid = {**spec, 'column_widths': {'进度': {'F': 24}}}
        rejected_name = 'tll-invalid-width.xlsx'
        failure = json.loads(run('run_xlsx_task.py', '--ai-notice', '--create', rejected_name,
                                 payload=invalid, expected=1).stdout)
        self.assertIn('within populated worksheet columns', failure['message'])
        self.assertIs(failure['cleanup']['cleanup_complete'], True)
        self.assertFalse((self.work / rejected_name).exists())

        for action, options in (
            ('read', ('--range', 'A1:D4', '--max-output-bytes', '512')),
            ('read', ('--streaming', '--range', 'A1:D4')), ('read', ('--legacy-view',)),
            ('read', ('--summary', '--streaming')), ('preview', ()), ('preview', ('--streaming',)),
            ('pandas-profile', ()), ('audit-formulas', ()),
        ):
            result = run('xlsx_cli.py', 'run', action, output, '--sheet', '进度表', *options, expected=1)
            with self.subTest(action=action, options=options):
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt['error_code'], 'unknown_worksheet')
                self.assertEqual(receipt['suggested_sheet'], '进度')
                self.assertEqual(receipt['available_sheets'], ['进度', '附表'])
                self.assertNotIn('items', receipt)
                if '512' in options:
                    self.assertLessEqual(len(result.stdout.encode('utf-8')), 512)

    def test_tll_xlsx_streaming_and_sparse_profiles(self):
        """Verify formula caches, streaming reads and sparse-profile bounds in TLL-XLSX."""
        tll_python = self.tll_xlsx_python()
        self.run_tll_python(
            'from openpyxl import Workbook\n'
            'book = Workbook()\n'
            'sheet = book.active\n'
            'sheet.title = "Probe"\n'
            'sheet.append(["Elapsed", "Missing cache", "Saved cache", "Literal"])\n'
            'sheet["A2"] = 1.5\n'
            'sheet["A2"].number_format = "[h]:mm:ss"\n'
            'sheet["B2"] = "=SUM(1,2)"\n'
            'sheet["C2"] = "=SUM(2,3)"\n'
            'sheet["D2"] = "=1+1"\n'
            'sheet["D2"].data_type = "s"\n'
            'book.save("stream-source.xlsx")\n'
            'book.close()\n'
        )
        source = self.work / 'stream-source.xlsx'
        namespace = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
        with zipfile.ZipFile(source) as original, zipfile.ZipFile(self.work / 'stream.xlsx', 'w') as updated:
            for member in original.infolist():
                data = original.read(member)
                if member.filename == 'xl/worksheets/sheet1.xml':
                    root = ElementTree.fromstring(data)
                    for coordinate, formula in (('B2', 'SUM(1,2)'), ('C2', 'SUM(2,3)')):
                        cell = root.find(f".//{namespace}c[@r='{coordinate}']")
                        formula_element = cell.find(namespace + 'f')
                        formula_element.attrib.update({'t': 'array', 'ref': coordinate})
                        formula_element.text = formula
                    missing_cache = root.find(f".//{namespace}c[@r='B2']/{namespace}v")
                    missing_cache.text = None
                    cache_cell = root.find(f".//{namespace}c[@r='C2']")
                    cache_cell.find(namespace + 'v').text = '5'
                    data = ElementTree.tostring(root, encoding='utf-8')
                updated.writestr(member, data)
        self.run_tll_python(
            'from openpyxl import Workbook\n'
            'book = Workbook()\n'
            'sheet = book.active\n'
            'sheet["A1"] = "Code"\n'
            'sheet["E40001"] = 42\n'
            'book.save("sparse.xlsx")\n'
            'sheet["E200001"] = 12\n'
            'book.save("sparse-oversized.xlsx")\n'
            'book.close()\n'
        )

        def run(*args, expected=0):
            return json.loads(self.invoke('tll-xlsx', 'xlsx_cli.py', 'run', *args, expected=expected,
                                          interpreter=tll_python, site_packages=True).stdout)

        for option in ((), ('--streaming',)):
            page = run('read', 'stream.xlsx', '--sheet', 'Probe', '--range', 'A2:D2', *option)
            cells = next(item['cells'] for item in page['items'] if item['kind'] == 'row')
            self.assertEqual(cells['A'], {'t': 'n', 'v': '1.5', 'fmt': '[h]:mm:ss', 'dur': '36:00:00'})
            status = 'unresolved' if option else 'array_source'
            self.assertEqual(cells['B'], {
                't': 'n', 'v': None, 'f': 'SUM(1,2)', 'cache': 'missing',
                'formula_meta': {'group': {'kind': 'array', 'range': 'B2', 'status': status}},
            })
            self.assertEqual(cells['C'], {
                't': 'n', 'v': '5', 'f': 'SUM(2,3)', 'cache': 'unverified',
                'formula_meta': {'group': {'kind': 'array', 'range': 'C2', 'status': status}},
            })
            self.assertEqual(cells['D'], '=1+1')
        preview = run('preview', 'stream.xlsx', '--sheet', 'Probe', '--range', 'A2:D2', '--streaming')
        self.assertEqual(preview['rows'][0]['cells']['A'], '36:00:00')
        self.assertEqual([f['cache_status'] for f in preview['formula_cells']], ['missing', 'unverified'])
        profile = run('pandas-profile', 'sparse.xlsx')['sheets']['Sheet']
        self.assertEqual(profile['shape'], {'rows': 40000, 'cols': 5})
        self.assertEqual(profile['numeric_stats']['Unnamed: 4']['mean'], 42.0)
        self.assertEqual(profile['null_columns']['Unnamed: 4']['count'], 39999)
        self.assertIn({'type': 'duplicate_rows', 'count': 39998}, profile['quality_findings'])
        rejected = run('pandas-profile', 'sparse-oversized.xlsx', expected=1)
        self.assertIn('1000005 dense cells', rejected['message'])

    def test_tll_xlsx_reads_creates_and_edits_from_isolated_install(self):
        """Exercise installed TLL-XLSX creation, controlled edits and content paging."""
        entry = 'xlsx_cli.py'
        without_dependency = self.invoke('tll-xlsx', entry, 'run', 'check', expected=1)
        self.assertEqual('failed', json.loads(without_dependency.stdout)['status'])
        tll_python = self.tll_xlsx_python()

        def call(*args, **kwargs):
            response = self.invoke('tll-xlsx', entry, *args, interpreter=tll_python, site_packages=True, **kwargs)
            return json.loads(response.stdout)

        checked = call('run', 'check')
        self.assertEqual(checked['status'], 'ready')
        self.assertEqual(checked['dependencies'], {'openpyxl': '3.0.7', 'pandas': '2.3.3'})
        self.assertEqual(checked['task_write_check'], 'not_run')
        self.assertEqual(call('run', 'check', '--write')['task_write_check'], 'passed')
        spec = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': 'Code'}, 'B1': {'value': 'Amt'},
                                                      'A2': {'value': '001'}, 'B2': {'value': 12}}}]}
        (self.work / 'tl_spec.json').write_text(json.dumps(spec), encoding='utf-8')
        created = call('run', 'create', 'tl_spec.json', 'tl_out.xlsx', '--ai-notice', '--verbose')
        self.assertEqual(created['status'], 'calculated_subset')
        self.assertTrue(created['output_written'])
        paged = call('run', 'read', 'tl_out.xlsx', '--page-size', '2')
        self.assertEqual(paged['schema_version'], 'tl_xlsx_content_page_v1')
        self.assertTrue(paged['has_more'])
        next_args = paged['next_arguments']
        self.assertNotIn('next_cursor', paged)
        page2 = call('run', 'read', 'tl_out.xlsx', *next_args)
        self.assertEqual(page2['schema_version'], 'tl_xlsx_content_page_v1')
        summary = call('run', 'read', 'tl_out.xlsx', '--summary')
        self.assertEqual(summary['coverage'], 'overview_only_no_cell_values')
        prof = call('run', 'pandas-profile', 'tl_out.xlsx')
        self.assertEqual(prof['schema_version'], 'tl_xlsx_pandas_profile_v1')

    def test_renamed_et_transfer_and_conflicts(self):
        """Change only the two public names per package. Never search the task for candidates."""
        self.installs = self.installs.copy()
        paired = self.root / 'alias-install'
        for original, alias in [('et', 'data-reader'), ('tll-xlsx', 'office-writer')]:
            root = shutil.copytree(self.installs[original], paired / alias)
            marker = root / 'SKILL.md'
            marker.chmod(0o644)
            marker.write_bytes(marker.read_bytes().replace(b'name: ' + original.encode(), b'name: ' + alias.encode(), 1))
            marker.chmod(0o444)
            self.installs[original] = root
        paired.chmod(0o555)
        self.workbook()
        (self.work / 'input.et').write_bytes((self.work / 'source.xlsx').read_bytes())
        options = {'interpreter': self.tll_xlsx_python(), 'site_packages': True}
        caps = json.loads(self.invoke('tll-xlsx', 'xlsx_cli.py', 'capabilities', **options).stdout)
        self.assertEqual(caps['skill'], 'office-writer')
        args = ['tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--from-et', 'input.et']
        receipt = json.loads(self.invoke(*args, 'alias.xlsx', **options).stdout)
        self.assertTrue(receipt['delivery_complete'])
        self.assertEqual(receipt['et_transfer']['data_rows'], {'Data': 2})
        self.assertEqual((self.work / 'alias.xlsx').read_bytes(), (self.work / 'output/package-test/alias.xlsx').read_bytes())
        paired.chmod(0o755)
        other = paired / 'another-reader'
        (other / 'scripts').mkdir(parents=True)
        declaration = 'scripts/skill_identity.json'
        shutil.copyfile(self.installs['et'] / declaration, other / declaration)
        (other / 'SKILL.md').write_text('---\nname: another-reader\n---\n', encoding='utf-8')
        (other / 'scripts/read_et.py').write_text('raise AssertionError("do not execute")', encoding='utf-8')
        paired.chmod(0o555)
        self.assertIn('Ambiguous ET providers', self.invoke(*args, 'conflict.xlsx', expected=1, **options).stdout)
        self.assertFalse((self.work / 'conflict.xlsx').exists())
        metadata = json.loads((other / declaration).read_text(encoding='utf-8'))
        metadata['capabilities']['spreadsheet.et.transfer'] = True
        (other / declaration).write_text(json.dumps(metadata), encoding='utf-8')
        self.assertIn('ET transfer v1 required', self.invoke(*args, 'invalid.xlsx', expected=1, **options).stdout)
        self.assertFalse((self.work / 'invalid.xlsx').exists())

    def test_paired_et_in_memory_without_intermediates(self):
        """Only a paired ET installation may supply the in-memory transfer API."""
        interpreter = self.tll_xlsx_python()
        self.workbook()
        (self.work / 'input.et').write_bytes((self.work / 'source.xlsx').read_bytes())
        before = set(self.work.iterdir())
        args = ['tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--accept-metadata-partial', '--from-et', 'input.et', 'direct.xlsx']
        options = {'interpreter': interpreter, 'site_packages': True}
        self.assertIn('provider unavailable', self.invoke(*args, expected=1, **options).stdout)
        edit = ['tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--accept-metadata-partial', '--from-et-edit', 'input.et',
                '--edit', 'source.xlsx', '--output', 'edited.xlsx']
        mapping = {'sheet': 'Data', 'target': 'Data', 'key': '机构', 'columns': {'金额': '金额'}, 'overwrite': 'replace_values'}
        self.assertIn('provider unavailable', self.invoke(*edit, expected=1, payload=mapping, **options).stdout)
        self.env['PSL_ET_SKILL_ROOT'] = str(self.installs['et'])
        self.assertIn('provider unavailable', self.invoke(*args, expected=1, **options).stdout)
        self.assertEqual(before, set(self.work.iterdir()))
        self.env.pop('PSL_ET_SKILL_ROOT')
        self.installs = self.installs.copy()
        paired = self.root / 'paired-install'
        for name in ('et', 'tll-xlsx'):
            self.installs[name] = shutil.copytree(self.installs[name], paired / name)
        paired.chmod(0o555)
        caps = json.loads(self.invoke('tll-xlsx', 'xlsx_cli.py', 'capabilities', **options).stdout)
        self.assertEqual((caps['from_et'], caps['et_plan'], caps['et_transfer_required']), (1, 2, 1))
        self.assertNotIn('create_from_et_result', caps)
        self.assertNotIn('et_provider_configured', caps)
        receipt = json.loads(self.invoke(*args, **options).stdout)
        self.assertTrue(receipt['delivery_complete'])
        self.assertEqual(receipt['et_transfer']['nonempty_rows'], 3)
        self.assertEqual(receipt['et_transfer']['header_rows'], 1)
        self.assertEqual(receipt['et_transfer']['data_rows'], {'Data': 2})
        self.assertEqual(receipt['content_summary']['source_data_rows'], 2)
        self.assertEqual(receipt['content_summary']['output_data_rows'], 2)
        self.assertEqual(set(self.work.iterdir()) - before, {self.work / 'direct.xlsx'})
        self.assertEqual((self.work / 'direct.xlsx').read_bytes(), (self.work / 'output/package-test/direct.xlsx').read_bytes())

        self.assertEqual(caps['from_et_edit'], 1)
        self.write_json('target.json', {'sheets': [{'name': 'Data', 'rows': [['机构', '金额'], ['乙'], ['000123']]}]})
        self.invoke('tll-xlsx', 'stdlib_xlsx.py', 'create', 'target.json', 'target.xlsx', **options)
        edit[edit.index('source.xlsx')] = 'target.xlsx'
        mapping.pop('overwrite')
        before = set(self.work.iterdir())
        receipt = json.loads(self.invoke(*edit, payload=mapping, **options).stdout)
        self.assertTrue(receipt['delivery_complete'])
        self.assertEqual(receipt['content_summary']['matched_rows'], 2)
        self.assertEqual(set(self.work.iterdir()) - before, {self.work / 'edited.xlsx'})
        self.assertEqual((self.work / 'edited.xlsx').read_bytes(), (self.work / 'output/package-test/edited.xlsx').read_bytes())
        read = self.invoke('tll-xlsx', 'xlsx_cli.py', 'run', 'read', 'edited.xlsx', '--sheet', 'Data', '--range', 'A1:B3', **options)
        self.assertIn('000123', read.stdout)

    def test_et_full_json_handoff_to_tll_xlsx_workflow_in_readonly_packages(self):
        """Export full ET JSON from et and consume it via TLL-XLSX in isolated packages."""
        tll_python = self.tll_xlsx_python()
        self.workbook()
        (self.work / 'synthetic.et').write_bytes((self.work / 'source.xlsx').read_bytes())
        manifest = json.loads(self.invoke(
            'et', 'et_cli.py', 'run', 'synthetic.et', '--profile', 'full', '--output', 'synthetic.json', expected=(0, 3),
        ).stdout)
        self.assertEqual(manifest['schema_version'], 'et_output_manifest_v1')
        self.assertEqual(manifest['source_schema_version'], 'ooxml_spreadsheet_readonly_v1')
        options = {'interpreter': tll_python, 'site_packages': True}
        self.invoke('tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--create-from-et-result',
                    'synthetic.json', 'copied.xlsx', expected=2, **options)
        self.invoke('tll-xlsx', 'run_xlsx_task.py', '--ai-notice', '--et-plan', 'synthetic.json',
                    '--expected-sha256', manifest['output']['sha256'], payload={'outputs': [{'output': 'copied.xlsx'}]}, expected=1, **options)
        self.assertFalse((self.work / 'copied.xlsx').exists())
        inspect_res = json.loads(self.invoke(
            'tll-xlsx', 'xlsx_cli.py', 'run', 'workflow', 'inspect',
            payload={'files': [{'path': 'synthetic.json'}]}, interpreter=tll_python,
            site_packages=True, expected=(0, 3),
        ).stdout)
        self.assertEqual(inspect_res['files'][0]['sheets'][0]['name'], 'Data')

        template = {'sheets': [{'name': 'Data', 'cells': {
            'A1': {'value': '机构'}, 'B1': {'value': '余额'},
            'A2': {'value': '000123'}, 'A3': {'value': '乙'},
        }}]}
        self.write_json('template.json', template)
        self.invoke('tll-xlsx', 'stdlib_xlsx.py', 'create', 'template.json', 'target.xlsx',
                    interpreter=tll_python, site_packages=True)
        plan = {
            'schema_version': 'table_workflow_plan_v1',
            'sources': {'et_src': {
                'path': 'synthetic.json', 'sha256': digest((self.work / 'synthetic.json').read_bytes()),
                'sheet': 'Data', 'range': 'A1:B3', 'header_rows': '1', 'keys': [{'path': ['机构']}],
                'unit': '元', 'period': '2026-12', 'repeated_keys': 'aggregate', 'accept_partial': True,
            }},
            'target': {
                'path': 'target.xlsx', 'sha256': digest((self.work / 'target.xlsx').read_bytes()),
                'sheet': 'Data', 'range': 'A1:B3', 'header_rows': '1', 'keys': [{'path': ['机构']}],
                'columns': [{'column': {'path': ['余额']}, 'metric': 'current', 'unit': '元', 'period': '2026-12', 'decimals': 2}],
            },
            'metrics': [{'id': 'current', 'source': 'et_src', 'operation': 'sum', 'measure': {'path': ['金额']}, 'basis': 'ET汇总'}],
        }
        applied = json.loads(self.invoke(
            'tll-xlsx', 'run_xlsx_task.py', '--ai-notice-cell', 'Data', 'D1',
            '--apply-plan', 'filled.xlsx', '--audit', 'audit.json',
            payload=plan, interpreter=tll_python, site_packages=True, expected=(0, 3),
        ).stdout)
        self.assertTrue(applied['archive_verified'])
        self.assertTrue(applied['cleanup_complete'])
        self.assertTrue(applied['same_turn_edit_ready'])
        self.assertTrue(applied['format_preservation']['verified'])
        for filename in ('filled.xlsx', 'audit.json'):
            self.assertEqual((self.work / filename).read_bytes(), (self.work / 'output' / 'package-test' / filename).read_bytes())

        before = set(self.work.iterdir())
        single = json.loads(self.invoke(
            'tll-xlsx', 'run_xlsx_task.py', '--ai-notice-cell', 'Data', 'D1',
            '--apply-plan', 'single.xlsx', payload=plan, interpreter=tll_python,
            site_packages=True, expected=(0, 3),
        ).stdout)
        output = self.work / 'single.xlsx'
        self.assertEqual(set(self.work.iterdir()) - before, {output})
        self.assertEqual(single['final_deliverables'], ['single.xlsx'])
        self.assertIs(single['audit_written'], False)
        self.assertTrue(single['cleanup_complete'])
        self.assertTrue(single['archive_verified'])
        self.assertTrue(single['same_turn_edit_ready'])
        self.assertTrue(single['format_preservation']['verified'])
        self.assertEqual(output.read_bytes(), (self.work / 'output' / 'package-test' / output.name).read_bytes())

    def test_tll_xlsx_workflow_applies_and_delivers_with_pinned_dependencies(self):
        """Apply a workflow through installed TLL-XLSX and verify style and format preservation."""
        tll_python = self.tll_xlsx_python()
        self.workbook()
        template = {'sheets': [{'name': 'Data', 'cells': {'A1': {'value': '机构'}, 'B1': {'value': '余额'},
                     'A2': {'value': '000123'}, 'B2': {'value': None, 'style': 4}, 'A3': {'value': '乙'}}}]}
        self.write_json('template.json', template)
        self.invoke('tll-xlsx', 'stdlib_xlsx.py', 'create', 'template.json', 'target.xlsx',
                    interpreter=tll_python, site_packages=True)

        def region(filename):
            return {'path': filename, 'sha256': digest((self.work / filename).read_bytes()),
                    'sheet': 'Data', 'range': 'A1:B3', 'header_rows': '1', 'keys': [{'path': ['机构']}]}

        plan = {'schema_version': 'table_workflow_plan_v1',
                'sources': {'current': {**region('source.xlsx'), 'unit': '元', 'period': '2026-12',
                                        'repeated_keys': 'aggregate'}},
                'target': {**region('target.xlsx'), 'columns': [
                    {'column': {'path': ['余额']}, 'metric': 'current', 'unit': '元',
                     'period': '2026-12', 'decimals': 2, 'number_format': '0.00'}]},
                'metrics': [{'id': 'current', 'source': 'current', 'operation': 'sum',
                             'measure': {'path': ['金额']}, 'basis': '按机构汇总'}]}
        invalid = self.invoke(
            'tll-xlsx', 'xlsx_cli.py', 'run', 'workflow', 'plan',
            payload={**plan, 'unions': {'projects': {}}}, interpreter=tll_python, site_packages=True, expected=1,
        )
        error = json.loads(invalid.stdout)
        self.assertEqual(error['error_type'], 'ValueError')
        self.assertIn('unions must be a JSON list of objects', error['message'])
        self.assertNotIn('projects', error['message'])
        applied = json.loads(self.invoke(
            'tll-xlsx', 'run_xlsx_task.py', '--ai-notice-cell', 'Data', 'D1',
            '--apply-plan', 'filled.xlsx', '--audit', 'audit.json',
            payload=plan, interpreter=tll_python, site_packages=True,
        ).stdout)
        self.assertEqual(applied['verification'], 'written_package_and_inputs_passed')
        self.assertIs(applied['cleanup_complete'], True)
        self.assertIs(applied['archive_verified'], True)
        self.assertIs(applied['same_turn_edit_ready'], True)
        self.assertTrue(applied['format_preservation']['verified'])
        for filename in ('filled.xlsx', 'audit.json'):
            self.assertEqual((self.work / filename).read_bytes(),
                             (self.work / 'output' / 'package-test' / filename).read_bytes())
        before = set(self.work.iterdir())
        single = json.loads(self.invoke(
            'tll-xlsx', 'run_xlsx_task.py', '--ai-notice-cell', 'Data', 'D1',
            '--apply-plan', 'single.xlsx', payload=plan, interpreter=tll_python, site_packages=True,
        ).stdout)
        output = self.work / 'single.xlsx'
        self.assertEqual(set(self.work.iterdir()) - before, {output})
        self.assertEqual(single['final_deliverables'], ['single.xlsx'])
        self.assertIs(single['audit_written'], False)
        self.assertTrue(single['archive_verified'])
        self.assertTrue(single['cleanup_complete'])
        self.assertTrue(single['same_turn_edit_ready'])
        self.assertTrue(single['format_preservation']['verified'])
        self.assertEqual(output.read_bytes(), (self.work / 'output' / 'package-test' / output.name).read_bytes())
        filled = json.loads(self.invoke('tll-xlsx', 'xlsx_cli.py', 'run', 'read', 'filled.xlsx',
                                        interpreter=tll_python, site_packages=True).stdout)
        rows = [item['cells'] for item in filled['items'] if item['kind'] == 'row']
        self.assertEqual([rows[1]['A'], rows[1]['B']['v'], rows[2]['B']['v']], ['000123', '12.00', '8.00'])
        self.assertEqual([row['B']['fmt'] for row in rows[1:]], ['0.00', '0.00'])
        audit = json.loads((self.work / 'audit.json').read_bytes())
        self.assertEqual([write['number_format'] for write in audit['writes']], ['0.00', '0.00'])
        style_check = self.run_tll_python(
            'import json\n'
            'from copy import copy\n'
            'from openpyxl import load_workbook\n'
            'original = load_workbook("target.xlsx")\n'
            'generated = load_workbook("filled.xlsx")\n'
            'before_cell = original["Data"]["B2"]\n'
            'after_cell = generated["Data"]["B2"]\n'
            'attributes = ("font", "fill", "border", "alignment", "protection")\n'
            'styles = {name: copy(getattr(before_cell, name)) == copy(getattr(after_cell, name)) '
            'for name in attributes}\n'
            'print(json.dumps({"styles": styles, "notice": generated["Data"]["D1"].value}, '
            'ensure_ascii=False))\n'
            'original.close()\n'
            'generated.close()\n'
        )
        workflow_checks = json.loads(style_check.stdout)
        self.assertEqual(workflow_checks['styles'], {
            'font': True, 'fill': True, 'border': True, 'alignment': True, 'protection': True,
        })
        self.assertEqual(workflow_checks['notice'], '本内容由AI生成，仅供参考。')
        for region_item in (plan['sources']['current'], plan['target']):
            self.assertEqual(digest((self.work / region_item['path']).read_bytes()), region_item['sha256'])
