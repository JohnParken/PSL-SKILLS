"""Exercise phase-four tabular compute behavior through both public CLIs."""
import json
import os
from xml.etree import ElementTree
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PACKAGE_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
CONTENT_TYPE = 'http://schemas.openxmlformats.org/package/2006/content-types'
SHEET_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml'
BOOK_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'
PROVIDERS = (('et', 'et_cli.py', 'et'), ('tll-xlsx', 'run_xlsx_task.py', 'xlsx'))
STREAMING_MODES = (False, True)
NO_CACHE_FORMULA = object()


def formula_no_cache(expression):
    """Return a marker for a formula cell with no stored result."""
    return NO_CACHE_FORMULA, expression


def column_name(index):
    """Convert a one-based column index to its Excel letters."""
    letters = []
    while index:
        index, remainder = divmod(index - 1, 26)
        letters.append(chr(65 + remainder))
    return ''.join(reversed(letters))


def cell_xml(address, value):
    """Encode a minimal OOXML cell without introducing formulas' cached values."""
    if isinstance(value, tuple) and len(value) == 2 and value[0] is NO_CACHE_FORMULA:
        return f'<c r="{address}"><f>{escape(value[1])}</f></c>'
    if value is None:
        return f'<c r="{address}"/>'
    if isinstance(value, str):
        return (f'<c r="{address}" t="inlineStr"><is><t>{escape(value)}</t>'
                '</is></c>')
    return f'<c r="{address}"><v>{value}</v></c>'


def write_workbook(path, headers, rows):
    """Write a minimal OOXML workbook generated solely from independent inputs."""
    worksheet_rows = []
    for row_number, values in enumerate([headers, *rows], start=1):
        cells = ''.join(cell_xml(f'{column_name(index)}{row_number}', value)
                        for index, value in enumerate(values, start=1))
        worksheet_rows.append(f'<row r="{row_number}">{cells}</row>')
    parts = {
        '[Content_Types].xml': (
            f'<Types xmlns="{CONTENT_TYPE}"><Override PartName="/xl/workbook.xml" '
            f'ContentType="{BOOK_TYPE}"/><Override PartName="/xl/worksheets/sheet1.xml" '
            f'ContentType="{SHEET_TYPE}"/></Types>'),
        '_rels/.rels': (
            f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" '
            f'Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>'),
        'xl/workbook.xml': (
            f'<workbook xmlns="{MAIN}" xmlns:r="{REL}"><workbookPr date1904="0"/>'
            '<sheets><sheet name="Data" sheetId="1" r:id="rId1"/></sheets></workbook>'),
        'xl/_rels/workbook.xml.rels': (
            f'<Relationships xmlns="{PACKAGE_REL}"><Relationship Id="rId1" '
            f'Type="{REL}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'),
        'xl/worksheets/sheet1.xml': (
            f'<worksheet xmlns="{MAIN}"><sheetData>{"".join(worksheet_rows)}'
            '</sheetData></worksheet>'),
    }
    with ZipFile(path, 'w', compression=ZIP_DEFLATED) as archive:
        for name, contents in parts.items():
            archive.writestr(name, contents)


def query_for(file_name, headers, rows, options):
    """Build the shared public query around one generated sheet."""
    source = {'file': file_name, 'sheet': 'Data',
              'range': f'A1:{column_name(len(headers))}{len(rows) + 1}',
              'header_rows': 1}
    if options.get('types') is not None:
        source['types'] = options['types']
    query = {'schema_version': 'tabular_compute_v1', 'from': 'detail',
             'sources': {'detail': source},
             'aggregates': {'total': {'op': 'sum', 'column': 'amount'}}}
    if options.get('group_by') is not None:
        query['group_by'] = options['group_by']
    if options.get('quality') is not None:
        query['quality'] = options['quality']
    return query


class TestComputePhase4(unittest.TestCase):
    """Check the requested contracts against both source compute entrypoints."""

    def variants(self):
        """Yield each provider in ordinary and explicitly streamed mode."""
        for provider, script, suffix in PROVIDERS:
            for streaming in STREAMING_MODES:
                yield provider, script, suffix, streaming

    def run_compute(self, variant, headers, rows, options=None):
        """Invoke the source CLI on an exclusive temporary task directory."""
        options = options or {}
        with tempfile.TemporaryDirectory(prefix='compute-phase4-') as directory:
            task = Path(directory)
            file_name = f'facts.{variant[2]}'
            write_workbook(task / file_name, headers, rows)
            query = query_for(file_name, headers, rows, options)
            if options.get('top_level'):
                query.update(options['top_level'])
            if options.get('source_options'):
                query['sources']['detail'].update(options['source_options'])
            if 'dimension' in options:
                dimension = f'分行.{variant[2]}'
                write_workbook(task / dimension, ['编码', '区域'], options['dimension'])
                query['sources']['branches'] = dict(file=dimension, sheet='Data', range='A1:B3', header_rows=1)
                query['lookups'] = [{'source': 'branches', 'cardinality': 'many_to_one', 'select': {'大区': '区域'},
                                     'on': [{'left': '支行', 'right': '编码'}]}]
            if variant[3]:
                query['streaming'] = True
            run = subprocess.run(
                [sys.executable, '-I', '-B',
                 str(ROOT / 'skills' / variant[0] / 'scripts' / variant[1]), 'compute'],
                cwd=task,
                input=json.dumps(query, ensure_ascii=False),
                text=True,
                capture_output=True,
                timeout=40,
                check=False,
            )
            self.assertEqual(run.returncode, options.get('expected', 0), run.stdout + run.stderr)
            self.assertFalse(list(task.glob('compute_keys_*')))
            return json.loads(run.stdout)

    def _invoke(self, task, provider, args, query=None, success=True):
        entry = ROOT / 'skills' / provider[0] / 'scripts' / provider[1]
        env = {**os.environ, 'ROUTER_CONFIG_VARIABLES': json.dumps({'commonParam': [{'name': 'questionId', 'value': 'phase4-export'}]})}
        run = subprocess.run([sys.executable, '-I', '-B', str(entry), *args], cwd=task, env=env,
                             input=json.dumps(query) if query else '', capture_output=True, text=True, timeout=100, check=False)
        self.assertEqual(run.returncode == 0, success, run.stdout[:500]+run.stderr)
        self.assertFalse(list(task.glob('compute_work_*')))
        self.assertLessEqual(len(run.stdout.encode()), 32768)
        return json.loads(run.stdout)

    def test_batch_formula_scope_and_column_failure(self):
        """Detect a zero-value omission, duplicate ranges and a bad field without losing neighbouring results."""
        for provider in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                name = '多指标.'+provider[2]
                headers = ['机构', '金额', '数量', '余额', '单价', '支出']
                write_workbook(task/name, headers, [('甲', 12, 2, 3, '非金额', 2), ('乙', 0, 1, 0, 3, 2), ('合计', 12, 3, 3, 3, 4)])
                with ZipFile(task/name) as book:
                    parts = {key: book.read(key) for key in book.namelist()}
                sheet = 'xl/worksheets/sheet1.xml'
                for col, formula in [('B', 'SUM(B2)'), ('C', 'SUM($C$2:C3)'), ('D', 'SUM(D2:D3,D3)'), ('F', 'SUBTOTAL(9,F2:F3)')]:
                    anchor = f'<c r="{col}4">'
                    parts[sheet] = parts[sheet].replace(anchor.encode(), (anchor+'<f>'+formula+'</f>').encode())
                with ZipFile(task/name, 'w') as book:
                    for key, data in parts.items():
                        book.writestr(key, data)
                info = self._invoke(task, provider, ['compute', '--regions', name])
                region = {'range': 'A1:F4', 'marker': '机构', 'columns': headers[1:]}
                plan = {'file': name, 'sheet': 'Data', 'sha256': info['sha256'], 'regions': [region]}
                (task/'plan.json').write_text(json.dumps(plan), encoding='utf-8')
                result = self._invoke(task, provider, ['compute', '--batch', 'plan.json'], success=False)
                self.assertTrue(result['partial'])
                self.assertFalse(result['safe_for_automatic_handoff'])
                metrics = result['regions'][0]['metrics']
                self.assertEqual([m.get('sum') for m in metrics], ['12', '3', '3', None, '4'])
                self.assertEqual(metrics[3]['status'], 'error')
                for index in (0, 1, 2, 4):
                    self.assertEqual(metrics[index]['summary_checks']['balanced'], 1)
                self.assertEqual(metrics[0]['formula_checks']['examples'][0]['diagnostics']['first_missing_row'], 3)
                self.assertEqual(metrics[1]['formula_checks']['matched'], 1)
                self.assertEqual(metrics[2]['formula_checks']['examples'][0]['diagnostics']['first_duplicate_row'], 3)
                self.assertEqual(metrics[4]['formula_checks']['matched'], 1)
                for columns in ([], ['数量', '数量'], ['不存在'], ['机构'], ['金额']*9):
                    region['columns'] = columns
                    (task/'plan.json').write_text(json.dumps(plan), encoding='utf-8')
                    rejected = self._invoke(task, provider, ['compute', '--batch', 'plan.json'], success=False)
                    self.assertEqual(rejected['status'], 'error')

    def test_batch_sums_and_sections(self):
        """Verify differences, independent scopes and rejection of stale and duplicate plans."""
        for provider in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                name = '分区.' + provider[2]
                headers = ['机构', '金额', None, '项目', '数量']
                rows = [('合计公司', '0.10', None, '甲', 1), ('乙', '0.20', None, '乙', 2),
                        ('东区小计', '0.31', None, '小计', 3), headers,
                        ('丙', -2, None, '丙', 4), ('西区合计', -2, None, '小计', 4), ('合计', '-1.70', None, '总计', 7)]
                write_workbook(task/name, headers, rows)
                inventory = self._invoke(task, provider, ['compute', '--regions', name])
                first = dict(range='A1:B8', marker='机构', column='金额', confirmed_labels=['东区小计', '西区合计'], section_labels=['西区合计'])
                second = dict(range='D1:E8', marker='项目', column='数量')
                plan = dict(file=name, sheet='Data', sha256=inventory['sha256'], regions=[first, second])

                def submit(request, success=False, directory=task, entry=provider):
                    (directory/'计划.json').write_text(json.dumps(request), encoding='utf-8')
                    return self._invoke(directory, entry, ['compute', '--batch', '计划.json'], success=success)

                result = submit(plan)
                self.assertTrue(result['partial'])
                self.assertFalse(result['safe_for_automatic_handoff'])
                income, purchases = result['regions']
                self.assertEqual(income['sum'], '-1.70')
                self.assertEqual(income['excluded_rows'], 4)
                check = income['summary_checks']
                self.assertEqual((check['balanced'], check['mismatch']), (2, 1))
                self.assertEqual(check['examples'][0]['difference'], '0.01')
                self.assertEqual(purchases['sum'], '7')
                self.assertEqual(purchases['summary_checks']['balanced'], 3)
                self.assertEqual(submit(dict(plan, regions=[second]), True)['status'], 'ok')
                for invalid in (dict(plan, regions=[second, second]), dict(plan, sha256='0'*64),
                                dict(plan, regions=[dict(second, column='不存在')]), dict(plan, regions=[dict(first, range='A1:E8')])):
                    self.assertEqual(submit(invalid)['status'], 'error')
                uncertain = submit(dict(plan, regions=[dict(first, confirmed_labels=[], section_labels=[]), second]))
                self.assertEqual(uncertain['regions'][0]['status'], 'error')
                self.assertEqual(uncertain['regions'][1]['sum'], '7')

    def test_batch_unavailable(self):
        """Neither a missing operand nor a blank subtotal is numerical zero."""
        for provider in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                name = '缺口.' + provider[2]
                write_workbook(task/name, ['机构', '金额'], [('甲', None), ('乙', 0), ('小计', 0), ('丙', 3), ('小计', None), ('汇总', 3)])
                inventory = self._invoke(task, provider, ['compute', '--regions', name])
                plan = dict(file=name, sheet='Data', sha256=inventory['sha256'], regions=[dict(range='A1:B7', marker='机构', column='金额')])
                (task/'plan.json').write_text(json.dumps(plan), encoding='utf-8')
                result = self._invoke(task, provider, ['compute', '--batch', 'plan.json'], success=False)
                region = result['regions'][0]
                self.assertTrue(region['missing_operands'])
                self.assertEqual(region['summary_checks']['unverified'], 3)
                self.assertEqual(region['summary_checks']['balanced'], 0)

    def test_header_counts_and_cached_handoff(self):
        """Resolve relative headers before routing and preserve exact formula totals for review."""
        for provider in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                name = '报表.'+provider[2]
                write_workbook(task/name, ['表名'], [('说明',), ('金额',), (10,), (20,)])
                with ZipFile(task/name) as book:
                    parts = {key: book.read(key) for key in book.namelist()}
                sheet = 'xl/worksheets/sheet1.xml'
                parts[sheet] = parts[sheet].replace(b'<v>10</v>', b'<f>5+5</f><v>10</v>')
                with ZipFile(task/name, 'w') as book:
                    for path, value in parts.items():
                        book.writestr(path, value)
                spec = dict(file=name, sheet='Data', range='A3:A5', header_row_count=1)
                query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'sources': {'f': spec},
                         'aggregates': {'总额': dict(op='sum', column='金额')}}
                for mode in STREAMING_MODES:
                    query['streaming'] = mode
                    result = self._invoke(task, provider, ['compute'], query)
                    self.assertEqual(result['groups'][0]['values']['总额']['raw'], '30')
                    self.assertEqual(result['formula_cache_summary']['used_cells'], 1)
                    self.assertIn('formula_cache_freshness_unverified', result['review_reasons'])
                    self.assertTrue(result['review_required'])
                    self.assertFalse(result['safe_for_automatic_handoff'])
                    self.assertTrue(result['reconciliation']['review_required'])
                for flag, filename in [('--output-temp', '缓存.json'), ('--output-pages', '缓存.jsonl')]:
                    receipt = self._invoke(task, provider, ['compute', flag, filename], query)
                    self.assertFalse(receipt['safe_for_automatic_handoff'])
                    self._invoke(task, PROVIDERS[1], ['--from-compute', filename, '--expected-sha256', receipt['sha256'],
                                                      '--ai-notice', '--output', '禁止.xlsx'], success=False)
                    self.assertFalse((task/'禁止.xlsx').exists())
                    self._invoke(task, provider, ['compute', '--cleanup', receipt['cleanup_manifest']])
                spec['header_rows'] = 1
                self._invoke(task, provider, ['compute'], query, success=False)
                del spec['header_row_count']
                error = self._invoke(task, provider, ['compute'], query, success=False)
                self.assertEqual(error['diagnostics']['suggested_header_rows'], 3)
                self.assertEqual(error['diagnostics']['selected_range'], 'A3:A5')

    def test_difference_register(self):
        """Export every discrepancy without accepting a posting or joining duplicate keys."""
        for provider in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                names = ['甲.'+provider[2], '乙.'+provider[2]]
                left = [('001', 10), ('002', 11), ('003', 20), ('004', 10), ('005', 10), ('006', 20)]
                right = [('002', 10), ('001', 11), ('004', 10), ('005', 10), ('007', 30), ('006', 20)]
                for name, rows in zip(names, [left, right]):
                    write_workbook(task/name, ['编号', '金额'], rows)
                query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                         'sources': {k: dict(file=v, sheet='Data', range='A1:B7', header_row_count=1) for k, v in zip('fr', names)},
                         'lookups': [dict(source='r', cardinality='one_to_one', on_missing='blank',
                                          on=[dict(left='编号', right='编号')], compare=dict(left='金额', right='金额'))]}
                summary = self._invoke(task, provider, ['compute'], query)
                self.assertEqual(summary['groups'][0]['values']['笔数']['raw'], 6)
                self.assertEqual(summary['lookups'][0]['sample_differences'][0]['keys'], ['001'])
                self.assertFalse(summary['safe_for_automatic_handoff'])
                right[-1] = right[0]
                write_workbook(task/names[1], ['编号', '金额'], right)
                self._invoke(task, provider, ['compute'], query, success=False)
                args = ['compute', '--output-differences', '待核.jsonl']
                receipt = self._invoke(task, provider, args, query)
                self.assertEqual(receipt['difference_count'], 7)
                self.assertFalse(receipt['safe_for_automatic_handoff'])
                page = self._invoke(task, provider, ['compute', *receipt['next_arguments'], '--limit', '2'])
                self.assertEqual(page['differences'][0]['difference'], '-1')
                self.assertEqual(page['differences'][0]['right_row'], 3)
                self.assertEqual(page['differences'][1]['kind'], 'ambiguous_left')
                self.assertTrue(page['has_more'])
                publish = ['--from-compute', '待核.jsonl', '--expected-sha256', receipt['sha256'],
                           '--ai-notice', '--output', '复核.xlsx', '--cleanup-manifest', receipt['cleanup_manifest']]
                self._invoke(task, PROVIDERS[1], publish, success=False)
                self.assertFalse((task/'复核.xlsx').exists())
                publish[0] = '--from-differences'
                delivery = self._invoke(task, PROVIDERS[1], publish)
                self.assertTrue(delivery['archive_verified'] and delivery['source_cleanup_complete'])
                self.assertFalse((task/'待核.jsonl').exists())
                with ZipFile(task/'复核.xlsx') as archive:
                    xml = ElementTree.fromstring(archive.read('xl/worksheets/sheet1.xml'))
                    rows = xml.findall('.//{*}row')
                    self.assertEqual(len(rows), 8)
                    self.assertEqual([''.join(row[1].itertext()) for row in rows[1:]], ['001','002','003','006','002','007','002'])
                write_workbook(task/names[1], ['编号', '金额'], left)
                clean = self._invoke(task, provider, args, query)
                self.assertEqual(clean['difference_count'], 0)
                publish[3], publish[6], publish[-1] = clean['sha256'], '一致.xlsx', clean['cleanup_manifest']
                self.assertTrue(self._invoke(task, PROVIDERS[1], publish)['archive_verified'])

    def test_section_labels_are_never_implicit_exclusions(self):
        """Unconfirmed department totals block automatic handoff even in exclude mode."""
        headers = ['部门', '金额']
        rows = [('合计公司', 10), ('甲', 5), (' 华东小计 ', 15), ('部门', '金额'), ('乙', 4), ('总计', 19)]
        for variant in self.variants():
            with self.subTest(provider=variant[0], streaming=variant[3]):
                policy = {'column': '部门', 'mode': 'exclude'}
                options = {'types': {'金额': 'decimal'}, 'top_level': {'detail_policy': policy,
                           'aggregates': {'total': {'op': 'sum', 'column': '金额'}}}}
                review = self.run_compute(variant, headers, rows, options)
                self.assertFalse(review['safe_for_automatic_handoff'])
                self.assertEqual(review['matched_rows'], 4)
                self.assertEqual(review['groups'][0]['values']['total']['raw'], '34')
                policy['confirmed_labels'] = ['华东小计']
                result = self.run_compute(variant, headers, rows, options)
                self.assertEqual(result['matched_rows'], 3)
                self.assertEqual(result['groups'][0]['values']['total']['raw'], '19')
                report = next(iter(result['sources'].values()))['detail_rows']
                self.assertEqual(report['excluded_rows'], 3)
                self.assertEqual(report['confirmed_section_rows'], 1)
                self.assertEqual(report['repeated_header_rows'], 1)
                policy['confirmed_labels'] = ['合计公司']
                self.run_compute(variant, headers, rows, dict(options, expected=1))

    def test_regions_at_depth_and_across_columns(self):
        """Side by side tables are delimited independently, with a third header below row 64."""
        for provider in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                name = '业务.'+provider[2]
                header = ['机构', '金额', None, '编号', '数量']
                rows = [('甲', 1, None, '001', 2)]*90
                rows.extend([('华南小计', 90, None, '小计', 180), header, ('乙', 3, None, '002', 4),
                             ('合计', 93, None, '总计', 184), (), ('项目', '单价'), ('丙', 9)])
                write_workbook(task/name, header, rows)
                report = self._invoke(task, provider, ['compute', '--regions', name])
                self.assertFalse(report['safe_for_automatic_handoff'])
                self.assertEqual([region['range'] for region in report['regions']], ['A1:B95', 'D1:E95', 'A97:B98'])
                self.assertEqual(report['regions'][0]['possible_section_labels'], ['华南小计'])
                self.assertEqual(report['regions'][1]['counts']['repeated_header_rows'], 1)
                self.assertEqual(report['regions'][1]['counts']['total_rows'], 2)
                args = ['compute', '--preview', name, '--sheet', 'Data', '--range']
                sample = self._invoke(task, provider, [*args, 'C91:E91'])
                self.assertEqual([cell['coordinate'] for cell in sample['cells']], ['C91', 'D91', 'E91'])
                self.assertEqual([cell['value'] for cell in sample['cells']], [None, '001', '2'])
                self._invoke(task, provider, [*args, 'A1:B129'], success=False)
                self._invoke(task, provider, [*args, 'A1', '--output-temp', 'bad.json'], success=False)
                self.assertFalse((task/'bad.json').exists())
                write_workbook(task/name, ['报表'], [('中'*12000,)])
                rejected = self._invoke(task, provider, [*args, 'A2'], success=False)
                self.assertIn('reduce --range', rejected['error'])

    def test_region_limits_and_merged_headers(self):
        """Do not present clipped columns or capped region inventories as full coverage."""
        for provider in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                name = '汇总.'+provider[2]
                rows = [('甲', 1)]
                for number in range(35):
                    rows.extend([(), ('项目', '金额'), (str(number), 2)])
                write_workbook(task/name, ['部门', '金额'], rows)
                report = self._invoke(task, provider, ['compute', '--regions', name], success=False)
                self.assertEqual(report['region_count'], 36)
                self.assertTrue(report['partial'] and report['truncated'])
                self.assertLessEqual(len(report['regions']), 32)
                write_workbook(task/name, ['部门', '金额'], [(), ('甲', 15), ('合计', 15)])
                with ZipFile(task/name) as book:
                    parts = {part: book.read(part) for part in book.namelist()}
                key = 'xl/worksheets/sheet1.xml'
                tail = b'<mergeCells count="2"><mergeCell ref="A1:A2"/><mergeCell ref="B1:B2"/></mergeCells></worksheet>'
                parts[key] = parts[key].replace(b'</worksheet>', tail)
                with ZipFile(task/name, 'w') as book:
                    for part, data in parts.items():
                        book.writestr(part, data)
                report = self._invoke(task, provider, ['compute', '--regions', name])
                self.assertEqual(report['regions'][0]['header_rows'], '1:2')
                self.assertEqual(report['regions'][0]['last_detail_candidate'], 3)

    def test_probe_regions(self):
        """Find true labels after titles and separate footer hints from physical extent."""
        for provider in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                name = '台账.' + provider[2]
                write_workbook(task/name, ['报表'], [('说明',), ('编号', '金额'), ('001', 5), ('002', 7), ('合计', 12)])
                report = self._invoke(task, provider, ['compute', '--probe', name])
                first = report['candidates'][0]
                self.assertEqual((first['range'], first['header_rows'], first['columns']), ('A3:B5', 3, ['编号', '金额']))
                self.assertEqual(first['possible_total_rows_in_sample'], [6])
                self.assertEqual(report['observed_last_row'], 6)
                self.assertFalse(report['safe_for_automatic_handoff'])
                self._invoke(task, provider, ['compute', '--probe', name, '--sheet', '错误'], success=False)
                self._invoke(task, provider, ['compute', '--probe', name, '--output-temp', 'wrong.json'], success=False)
                self.assertFalse((task/'wrong.json').exists())
                write_workbook(task/name, ['编号', '金额'], [('001', 5)]*80 + [('合计', 400)])
                tail_report = self._invoke(task, provider, ['compute', '--probe', name])
                self.assertEqual(tail_report['candidates'][0]['possible_footer_row'], 82)
                self.assertEqual(tail_report['candidates'][0]['range'], 'A1:B81')
                write_workbook(task/name, ['项目', '单价', '备注'], [('台班', 1800, '说明内容'), ('合计金额（元）', 1800), ('报价单位（盖章）：',)])
                with ZipFile(task/name) as book:
                    parts = {key: book.read(key) for key in book.namelist()}
                key = 'xl/worksheets/sheet1.xml'
                tail = b'<mergeCells count="1"><mergeCell ref="C2:C3"/></mergeCells></worksheet>'
                parts[key] = parts[key].replace(b'</worksheet>', tail)
                with ZipFile(task/name, 'w') as book:
                    for part, data in parts.items():
                        book.writestr(part, data)
                note = self._invoke(task, provider, ['compute', '--probe', name])['candidates'][0]
                self.assertEqual(note['range'], 'A1:B2')
                self.assertEqual(note['excluded_merged_note_columns'], ['C'])
                write_workbook(task/name, ['机构', '业务', None], [(None, '金额', '数量'), ('甲', 2, 1)])
                with ZipFile(task/name) as book:
                    parts = {key: book.read(key) for key in book.namelist()}
                key = 'xl/worksheets/sheet1.xml'
                tail = b'<mergeCells count="2"><mergeCell ref="A1:A2"/><mergeCell ref="B1:C1"/></mergeCells></worksheet>'
                parts[key] = parts[key].replace(b'</worksheet>', tail)
                with ZipFile(task/name, 'w') as book:
                    for part, data in parts.items():
                        book.writestr(part, data)
                report = self._invoke(task, provider, ['compute', '--probe', name])
                self.assertEqual(report['candidates'][0]['header_rows'], '1:2')
                self.assertEqual(report['candidates'][0]['columns'], ['机构', '业务 / 金额', '业务 / 数量'])

    def test_external_calendar(self):
        """Out-of-order sparse years and months must join by calendar and branch."""
        for provider in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                name = '台账.' + provider[2]
                rows = [(f'{i:06}', day, amount+i) for i in range(3400)
                        for day, amount in [('2026-01-15', 120), ('2025-01-03', 80), ('2025-12-05', 100)]]
                write_workbook(task/name, ['编号', '日期', '金额'], rows)
                base = dict(op='period_change', metric='总额', period='月份', partition_by=['编号'], on_missing='blank')
                query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'group_by': ['编号', '月份'],
                         'sources': {'f': dict(file=name, sheet='Data', range='A1:C10201', header_rows=1, types={'日期': 'date'})},
                         'date_buckets': [{'column': '日期', 'as': '月份', 'unit': 'month'}],
                         'aggregates': {'总额': dict(op='sum', column='金额')},
                         'derived': {'同比': dict(base, offset=12), '环比': dict(base, offset=1)}}
                receipt = self._invoke(task, provider, ['compute'], query)
                self.assertEqual(receipt['groups_checked'], 10200)
                page = self._invoke(task, provider, ['compute', *receipt['next_arguments']])
                first, second = page['groups'][:2]
                self.assertEqual(first['values']['同比']['raw'], '0.5')
                self.assertEqual(first['values']['环比']['raw'], '0.2')
                self.assertIsNone(second['values']['环比']['raw'])

    def test_group_pages_and_delivery(self):
        """Revisit spilled keys, check every exported row, and reject changed pages."""
        for provider in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                name = '台账.' + provider[2]
                write_workbook(task/name, ['编号', '金额'], [(f'{i%10001:06}', i%10001) for i in range(20002)])
                query = {'schema_version': 'tabular_compute_v1', 'from': 'f', 'group_by': ['编号'],
                         'sources': {'f': dict(file=name, sheet='Data', range='A1:B20003', header_rows=1)},
                         'aggregates': {'金额和': dict(op='sum', column='金额'), '去重': dict(op='count_distinct', column='金额')},
                         'derived': {'名次': dict(op='rank', metric='金额和')}}
                receipt = self._invoke(task, provider, ['compute'], query)
                self.assertEqual(receipt['groups_checked'], 10001)
                page = self._invoke(task, provider, ['compute', *receipt['next_arguments'], '--start', '10000'])
                self.assertFalse(page['has_more'])
                self.assertFalse(page['safe_for_automatic_handoff'])
                self.assertEqual(page['groups'][0]['values']['金额和']['raw'], '20000')
                result = task/receipt['result_file']
                data = result.read_bytes()
                result.write_bytes(data.replace(b'20000', b'90000', 1))
                self._invoke(task, provider, ['compute', *receipt['next_arguments']], success=False)
                args = ['--from-compute', result.name, '--expected-sha256', receipt['sha256'], '--ai-notice',
                        '--output', '核对.xlsx', '--cleanup-manifest', receipt['cleanup_manifest']]
                self._invoke(task, PROVIDERS[1], args, success=False)
                self.assertFalse((task/'核对.xlsx').exists())
                result.write_bytes(data)
                # The replacement changes the manifest fingerprint. Use a fresh producer receipt.
                other = self._invoke(task, provider, ['compute', '--output-pages', '完整.jsonl'], query)
                args[1], args[3], args[-1] = other['result_file'], other['sha256'], other['cleanup_manifest']
                delivery = self._invoke(task, PROVIDERS[1], args)
                self.assertTrue(delivery['archive_verified'] and delivery['source_cleanup_complete'])
                self.assertFalse((task/other['result_file']).exists())
                with ZipFile(task/'核对.xlsx') as archive:
                    xml = ElementTree.fromstring(archive.read('xl/worksheets/sheet1.xml'))
                    rows = xml.findall('.//{*}row')
                    self.assertEqual(len(rows), 10002)
                    for i, row in enumerate(rows[1:]):
                        self.assertEqual([''.join(cell.itertext()) for cell in row], [f'{i:06}', str(i*2), '1', str(10001-i)])
                query.update(top_n=dict(metric='金额和', n=2))
                top = self._invoke(task, provider, ['compute'], query)
                self.assertEqual(top['reconciliation']['groups_checked'], 10001)
                self.assertEqual([g['key']['编号'] for g in top['groups']], ['010000', '009999'])

    def test_dual_table_reconciliation(self):
        """A zero net difference cannot hide offsetting row differences or missing IDs."""
        for provider in PROVIDERS:
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                task = Path(folder)
                names = ['账面.'+provider[2], '流水.'+provider[2]]
                rows = [(str(i), i) for i in range(10001)]
                write_workbook(task/names[0], ['编号', '金额'], rows)
                write_workbook(task/names[1], ['编号', '金额'], [('0', 1), ('1', 0), *rows[2:-1], ('其他', 10000)])
                query = {'schema_version': 'tabular_compute_v1', 'from': 'f',
                         'sources': {k: dict(file=v, sheet='Data', range='A1:B10002', header_rows=1) for k, v in zip('fr', names)},
                         'aggregates': {'金额和': dict(op='sum', column='金额')},
                         'lookups': [dict(source='r', cardinality='one_to_one', on_missing='blank', select={'流水金额': '金额'},
                                          on=[dict(left='编号', right='编号')], compare=dict(left='金额', right='金额'))]}
                result = self._invoke(task, provider, ['compute'], query)
                join = result['lookups'][0]
                self.assertEqual((join['unmatched_rows'], join['unmatched_dimension_rows'], join['different_amount_rows']), (1, 1, 2))
                self.assertEqual(join['amount_difference'], '0')
                self.assertFalse(result['safe_for_automatic_handoff'])
                write_workbook(task/names[1], ['编号', '金额'], [*rows[:-1], rows[0]])
                failure = self._invoke(task, provider, ['compute'], query, success=False)
                self.assertIn('duplicate', str(failure).lower())

    def test_streamed_dimension_and_spilled_distinct(self):
        """Global keys cross sorted runs, while dimension labels group the full fact range."""
        rows = [('001' if i%2 else '002', i%160000, 1) for i in range(180000)]
        aggregates = {'客户': {'op': 'count_distinct', 'column': '编号'}, 'total': {'op': 'sum', 'column': 'amount'}}
        options = {'dimension': [('001', '东'), ('002', '西')], 'group_by': ['大区'], 'top_level': {'aggregates': aggregates}}
        for provider in PROVIDERS:
            result = self.run_compute((*provider, False), ['支行', '编号', 'amount'], rows, options)
            self.assertGreater(result['sources']['detail']['distinct_storage']['runs'], 0)
            self.assertEqual(result['lookups'][0]['unmatched_rows'], 0)
            self.assertEqual(result['matched_rows'], 180000)
            self.assertEqual({g['key']['大区']: g['values']['客户']['raw'] for g in result['groups']}, {'东': 80000, '西': 80000})
            self.assertEqual(result['reconciliation']['control_totals']['total'], '180000')

    def test_streamed_dimension_rejects_duplicates_and_missing(self):
        """An invalid right side or a missing fact key cannot silently change totals."""
        for provider in PROVIDERS:
            for right, reason in (([('001', '东'), ('001', '西')], 'duplicate'), ([('001', '东'), ('002', '西')], 'missing')):
                with self.subTest(provider=provider[0], reason=reason):
                    result = self.run_compute((*provider, True), ['支行', 'amount'], [('003', 40)], {'dimension': right, 'expected': 1})
                    self.assertIn('diagnostics', result)

    @staticmethod
    def raw_total(result):
        """Return the sole ungrouped aggregate's exact raw value."""
        return result['groups'][0]['values']['total']['raw']

    def test_unknown_formula_group_key_accounts_for_unallocated_amount(self):
        """Count a missing formula cache as unknown grouping coverage."""
        headers = ['code', 'amount']
        rows = [['A', 10], [formula_no_cache('1+1'), 20]]
        for variant in self.variants():
            with self.subTest(provider=variant[0], streaming=variant[3]):
                result = self.run_compute(
                    variant, headers, rows,
                    {'expected': 3, 'types': {'amount': 'decimal'},
                     'group_by': ['code']})
                self.assertEqual(result['status'], 'partial')
                self.assertEqual(result['matched_rows'], 1)
                self.assertEqual(result['business_quality']['group_unknown_rows'], 1)
                coverage = result['group_coverage']['sum_metrics']['total']
                self.assertEqual(coverage['all_known_amount'], '30')
                self.assertEqual(coverage['allocated_amount'], '10')
                self.assertEqual(coverage['unallocated_amount'], '20')

    def test_rejected_formula_in_unused_note_column_does_not_block_sum(self):
        """Allow a rejected formula policy to ignore unused note columns."""
        headers = ['code', 'amount', 'note']
        rows = [['A', 10, formula_no_cache('1+1')], ['B', 20, 'ok']]
        for variant in self.variants():
            with self.subTest(provider=variant[0], streaming=variant[3]):
                result = self.run_compute(
                    variant, headers, rows,
                    {'types': {'amount': 'decimal'},
                     'source_options': {'formulas': 'reject'}})
                self.assertEqual(result['status'], 'ok')
                self.assertEqual(result['matched_rows'], 2)
                self.assertEqual(self.raw_total(result), '30')

    def test_required_blank_is_reviewable_without_partial_status(self):
        """Keep blank required values reviewable while status stays ok."""
        headers = ['code', 'amount']
        rows = [['A', 10], ['B', None]]
        for variant in self.variants():
            with self.subTest(provider=variant[0], streaming=variant[3]):
                result = self.run_compute(
                    variant, headers, rows,
                    {'types': {'amount': 'decimal'}, 'group_by': ['code'],
                     'quality': {'required_fields': ['amount']}})
                self.assertEqual(result['status'], 'ok')
                self.assertTrue(result['review_required'])
                self.assertFalse(result['safe_for_automatic_handoff'])

    def test_amount_policy_rounds_after_sum_or_per_row(self):
        """Distinguish rounded aggregate sums from per-row rounding."""
        headers = ['code', 'amount']
        rows = [['A', '10.005'], ['B', '20.005'], ['C', '30.005']]
        expectations = (('after_sum', '60.02'), ('per_row', '60.03'))
        for variant in self.variants():
            for round_at, expected_total in expectations:
                with self.subTest(provider=variant[0], streaming=variant[3],
                                  round_at=round_at):
                    result = self.run_compute(
                        variant, headers, rows,
                        {'types': {'amount': 'decimal'},
                         'top_level': {'amount_policy': {
                             'column': 'amount', 'decimal_places': 2,
                             'rounding': 'half_up', 'round_at': round_at}}})
                    self.assertEqual(self.raw_total(result), expected_total)

    def test_detail_policy_excludes_only_exact_subtotals_and_repeated_header(self):
        """Filter exact totals and repeated headers before decimal conversion."""
        headers = ['code', 'amount']
        rows = [['A', 10], ['小计', 'invalid subtotal'], ['合计', 'invalid total'],
                ['code', 'amount'], ['合计公司', 5]]
        for variant in self.variants():
            with self.subTest(provider=variant[0], streaming=variant[3]):
                result = self.run_compute(
                    variant, headers, rows,
                    {'types': {'amount': 'decimal'},
                     'top_level': {'detail_policy': {
                         'column': 'code', 'mode': 'exclude'}}})
                self.assertEqual(result['status'], 'ok')
                self.assertEqual(result['matched_rows'], 2)
                self.assertEqual(self.raw_total(result), '15')

    def test_type_errors_can_be_isolated_and_default_remains_error(self):
        """Isolate bad typed rows on request and preserve the default error."""
        headers = ['code', 'amount']
        rows = [['A', 10], ['B', 'invalid amount'], ['C', 20]]
        for variant in self.variants():
            with self.subTest(provider=variant[0], streaming=variant[3],
                              policy='isolate'):
                result = self.run_compute(
                    variant, headers, rows,
                    {'expected': 3, 'types': {'amount': 'decimal'},
                     'top_level': {'type_errors': 'isolate'}})
                self.assertEqual(result['status'], 'partial')
                self.assertEqual(self.raw_total(result), '30')
            with self.subTest(provider=variant[0], streaming=variant[3],
                              policy='default'):
                result = self.run_compute(
                    variant, headers, rows,
                    {'expected': 1, 'types': {'amount': 'decimal'}})
                self.assertEqual(result['status'], 'error')


if __name__ == '__main__':
    unittest.main()
