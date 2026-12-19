"""General runtime package cases."""
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import stat
from xml.etree import ElementTree
import zipfile

from runtime_package_support import DOCUMENT_CASES, FIXTURE_ROOT, ROOT, RuntimePackageBase, digest, fingerprints


class RuntimePackageGeneralCases(RuntimePackageBase):
    """Runtime package acceptance cases."""

    def test_report_context_from_readonly_packages(self):
        """Both independent packages must expose saved report notes through ordinary reads."""
        self.workbook()
        with zipfile.ZipFile(self.work/'source.xlsx') as original:
            parts = {name: original.read(name) for name in original.namelist()}
        key = 'xl/worksheets/sheet1.xml'
        sheet = ElementTree.fromstring(parts[key])
        namespace = sheet.tag.split('}')[0]+'}'
        footer = ElementTree.SubElement(sheet, namespace+'headerFooter')
        ElementTree.SubElement(footer, namespace+'oddFooter').text = '按万元列报'
        parts[key] = ElementTree.tostring(sheet, encoding='utf-8')
        for skill, suffix in [('et', 'et'), ('tll-xlsx', 'xlsx')]:
            path = self.work/('report.'+suffix)
            with zipfile.ZipFile(path, 'w') as package:
                for name, raw in parts.items():
                    package.writestr(name, raw)
            before = hashlib.sha256(path.read_bytes()).digest()
            if suffix == 'et':
                result = self.invoke(skill, 'et_cli.py', 'run', path.name, expected=(0, 3))
            else:
                result = self.invoke(skill, 'xlsx_cli.py', 'run', 'read', path.name, interpreter=self.tll_xlsx_python(), site_packages=True, expected=(0, 3))
            items = json.loads(result.stdout)['items']
            self.assertEqual([item['data']['text'] for item in items if item['kind'] == 'print_text'], ['按万元列报'])
            self.assertEqual(before, hashlib.sha256(path.read_bytes()).digest())

    def test_business_conversion_from_readonly_packages(self):
        """Check isolated providers, source fingerprints and explicit unit conversions."""
        self.workbook()
        data = (self.work/'source.xlsx').read_bytes()
        (self.work/'source.et').write_bytes(data)
        for name, filename, script in [('et', 'source.et', 'et_cli.py'), ('tll-xlsx', 'source.xlsx', 'run_xlsx_task.py')]:
            options = {'site_packages': True, 'interpreter': self.tll_xlsx_python()} if name == 'tll-xlsx' else {}
            report = self.invoke(name, script, 'compute', '--business', filename, '--sheet', 'Data', '--range', 'A1:B3', '--header-rows', '1', expected=3, **options)
            self.assertEqual(json.loads(report.stdout)['items'][1]['counts']['unknown_unit'], 2)
            source = dict(file=filename, sheet='Data', range='A1:B3', header_rows=1, sha256=json.loads(report.stdout)['sha256'],
                          types={'金额': dict(type='amount', default_unit='万元', target_unit='元')})
            query = {'schema_version': 'tabular_compute_v1', 'sources': {'f': source}, 'from': 'f', 'aggregates': {'金额': dict(op='sum', column='金额')}}
            result = json.loads(self.invoke(name, script, 'compute', payload=query, **options).stdout)
            self.assertEqual(result['reconciliation']['control_totals']['金额'], '200000')
            check = dict(query, verification=dict(matched_rows=2, control_totals={'金额': '200000'}))
            review = self.invoke(name, script, 'compute', '--review', payload=check, expected=3, **options)
            self.assertEqual(json.loads(review.stdout)['metrics']['金额']['comparison'], 'matched')
            probe = self.invoke(name, script, 'compute', '--probe', filename, '--intent', 'cells', '--range', 'B2', expected=(0, 3), **options)
            self.assertEqual(json.loads(probe.stdout)['recommendation']['entry'], 'preview')
            self.assertFalse(result['safe_for_automatic_handoff'])
            self.assertEqual((self.work/filename).read_bytes(), data)

    def test_presentation_notice_runtime_copies_match(self):
        relative = Path('scripts/pptx_ai_notice.py')
        self.assertEqual((self.installs['pptx'] / relative).read_bytes(),
                         (self.installs['tl-pptx'] / relative).read_bytes())

    def test_all_packages_exact_untransformed_and_readonly(self):
        """Verify manifest bytes, test exclusion and enforced read-only installations."""
        for name, skill in self.installs.items():
            with self.subTest(skill=name):
                selected = self.packager.collect_files(ROOT / 'skills' / name)
                self.assertEqual({p: digest(data) for p, data in selected.items()}, self.before[name])
                if name == 'skill-development-standards':
                    self.assertTrue((skill / 'scripts/test/test_check_skill.py').is_file())
                else:
                    self.assertFalse((skill / 'scripts/test').exists())
                self.assertFalse(list(skill.rglob('__pycache__')))
                for path in skill.rglob('*'):
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o222, 0)
                with self.assertRaises(PermissionError):
                    (skill / 'read-only-probe').write_bytes(b'not permitted')

    def test_ofd_read_only_package(self):
        """Extract selected OFD text from a read-only installation and leave task files intact."""
        self.invoke('ofd', 'read_ofd.py', '--check')
        installed = self.installs['ofd']
        for name in ('scripts/generate_ofd.py', 'scripts/check_generated_ofd.py',
                     'scripts/ofd_generation_assets.py', 'references/generation.md',
                     'references/bundled-fonts.md', 'assets/fonts/zhuque_fangsong/ZhuqueFangsong-Regular.ttf',
                     'scripts/archive_delivery.py', 'scripts/artifact_files.py', 'scripts/output_location.py',
                     'scripts/router_config.py', 'references/task-delivery.md', 'references/lifecycle-upstream.json'):
            self.assertFalse((installed / name).exists(), name)
        ns = 'http://www.ofdspec.org/2016'
        def xml(tag, content, attrs=''):
            return f'<ofd:{tag} xmlns:ofd="{ns}" {attrs}>{content}</ofd:{tag}>'
        with zipfile.ZipFile(self.work / 'input.ofd', 'w') as package:
            package.writestr('OFD.xml', xml('OFD', '<ofd:DocBody><ofd:DocRoot>Doc/Document.xml</ofd:DocRoot></ofd:DocBody>', 'Version="1.0" DocType="OFD"'))
            package.writestr('Doc/Document.xml', xml('Document', '<ofd:CommonData/><ofd:Pages><ofd:Page ID="1" BaseLoc="Pages/P.xml"/></ofd:Pages>'))
            page = ('<ofd:Content><ofd:Layer ID="2"><ofd:TextObject ID="3" Boundary="1 2 30 4" Size="3">'
                    '<ofd:TextCode X="0" Y="3">独立运行验收</ofd:TextCode></ofd:TextObject></ofd:Layer></ofd:Content>')
            package.writestr('Doc/Pages/P.xml', xml('Page', page))
        before = fingerprints(self.work)
        response = self.invoke('ofd', 'read_ofd.py', 'input.ofd', expected=0)
        result = json.loads(response.stdout)
        self.assertEqual(result['status'], 'complete')
        self.assertIn('独立运行验收', response.stdout)
        self.assertEqual(fingerprints(self.work), before)
        self.assertEqual({path.name for path in self.work.iterdir()}, {'input.ofd'})
        self.assertTrue({'archive_status', 'archive_attempted', 'final_deliverables'}.isdisjoint(result))

    def test_pptx_svg_generation_readback(self):
        """Create a native PPTX from SVG and verify the saved slide via the installed reader."""
        self.invoke('pptx', 'pptx.py', 'check')
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><text x="80" y="100" font-size="32">独立演示验收</text></svg>'
        self.invoke('pptx', 'pptx.py', 'create', '-', 'deck.pptx', payload={
            'schema': 'psl.pptx.v1', 'width': 1280, 'height': 720, 'slides': [{'svg': svg, 'notes': '验收备注'}]})
        self.invoke('pptx', 'pptx.py', 'validate', 'deck.pptx')
        self.assertIn('独立演示验收', self.invoke('pptx', 'pptx.py', 'inspect', 'deck.pptx').stdout)
        with zipfile.ZipFile(self.work / 'deck.pptx') as package:
            members = {name: package.read(name) for name in package.namelist()}
        name = 'ppt/notesSlides/notesSlide1.xml'
        frame = (
            '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="4" name="Table"/>'
            '<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
            '<p:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></p:xfrm>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
            '<a:tbl><a:tblPr/><a:tblGrid><a:gridCol w="914400"/></a:tblGrid><a:tr h="914400">'
            '<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>独立备注表格</a:t></a:r></a:p>'
            '</a:txBody><a:tcPr/></a:tc></a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
        )
        members[name] = members[name].replace(b'</p:spTree>', frame.encode('utf-8') + b'</p:spTree>')
        with zipfile.ZipFile(self.work / 'notes-table.pptx', 'w', zipfile.ZIP_DEFLATED) as package:
            for member, data in members.items():
                package.writestr(member, data)
        result = json.loads(self.invoke('pptx', 'pptx.py', 'inspect', 'notes-table.pptx', '--max-output-bytes', '1500').stdout)
        self.assertEqual(result['slides'][0]['notes'], ['验收备注', '独立备注表格'])
        self.assertTrue(result['pagination']['complete'])
        # Literal third-party-style OMML, independent of the SVG converter.
        fraction = (
            '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">'
            '<m:f><m:num><m:r><m:t>12</m:t></m:r></m:num>'
            '<m:den><m:r><m:t>15</m:t></m:r></m:den></m:f></m:oMath>'
        )
        members[name] = members[name].replace('<a:r><a:t>独立备注表格</a:t></a:r>'.encode('utf-8'), fraction.encode('utf-8'))
        with zipfile.ZipFile(self.work / 'notes-math.pptx', 'w', zipfile.ZIP_DEFLATED) as package:
            for member, data in members.items():
                package.writestr(member, data)
        full = json.loads(self.invoke('pptx', 'pptx.py', 'inspect', 'notes-math.pptx').stdout)
        self.assertEqual(full['slides'][0]['notes'], ['验收备注', '1215'])
        # Additive content diagnostics require 1535 bytes for this fixture; retain them rather than truncating.
        for options in (('--summary',), ('--notes', 'omit', '--max-output-bytes', '2000')):
            result = json.loads(self.invoke('pptx', 'pptx.py', 'inspect', 'notes-math.pptx', *options).stdout)
            self.assertEqual(result['structural_validation'], 'passed')
            assessment = result['slides'][0]['text_assessment']
            self.assertEqual(assessment, full['slides'][0]['text_assessment'])
            self.assertEqual(assessment['status'], 'math_structure_not_preserved')
            self.assertEqual(assessment['math_paragraphs'], {'text': 0, 'notes': 1})
            self.assertEqual(result['slides'][0]['content_assessment'], full['slides'][0]['content_assessment'])

    def test_pptx_structured_content_and_fragment_reassembly(self):
        """Reassemble bounded slide fragments and compare them with the full structured result."""
        # Runtime reads only the standalone package; fixtures contain no user data.
        payload = json.loads((self.installs['pptx'] / 'assets/example.json').read_text(encoding='utf-8'))
        payload['slides'] = payload['slides'][1:3]
        payload['slides'][0]['notes'] = '长备注中文🙂"\\' * 160
        self.invoke('pptx', 'pptx.py', 'create', '-', 'structured.pptx', payload=payload)
        default_compact = json.loads(self.invoke('pptx', 'pptx.py', 'inspect', 'structured.pptx').stdout)
        self.assertEqual(default_compact['coverage']['view'], 'compact')
        self.assertEqual(default_compact['slides'][0]['charts'][0]['categories'], ['Q1', 'Q2', 'Q3', 'Q4'])
        self.assertEqual(default_compact['slides'][1]['tables'][0]['rows'][0], ['能力', '输出', '边界'])
        full = json.loads(self.invoke('pptx', 'pptx.py', 'inspect', 'structured.pptx', '--view', 'standard').stdout)
        chart = full['slides'][0]['charts'][0]
        self.assertEqual(chart['data_policy'], 'saved_xml_only_not_recalculated')
        series = chart['series'][0]
        self.assertEqual(series['values']['source'], 'saved_cache')
        self.assertEqual([point['value'] for point in series['values']['points']], ['18', '24', '29', '36'])
        self.assertEqual([point['value'] for point in series['categories']['points']], ['Q1', 'Q2', 'Q3', 'Q4'])
        table = full['slides'][1]['tables'][0]
        self.assertEqual((table['row_count'], table['column_count']), (4, 3))
        self.assertEqual([cell['text'] for cell in table['rows'][0]['cells']], ['能力', '输出', '边界'])
        chunks, totals, assembled = {}, {}, []
        cursor = None
        pages = 0
        while True:
            args = ['inspect', 'structured.pptx', '--view', 'standard', '--within-slide', '--max-output-bytes', '2400']
            if cursor:
                args.extend(['--cursor', cursor])
            response = self.invoke('pptx', 'pptx.py', *args)
            self.assertLessEqual(len(response.stdout.encode('utf-8')), 2400)
            page = json.loads(response.stdout)
            self.assertEqual(page['fragment_schema'], 'psl.pptx.fragments.v1')
            self.assertEqual(page['sha256'], full['sha256'])
            self.assertEqual(page['coverage']['validation'], 'all_package_parts')
            for fragment in page['fragments']:
                index = fragment['path'][1]
                self.assertEqual(fragment['path'][0], 'slides')
                self.assertEqual(fragment['source_slide'], full['slides'][index]['number'])
                prior = chunks.get(index, '')
                self.assertEqual(fragment['start'], len(prior))
                self.assertEqual(fragment['end'] - fragment['start'], len(fragment['text']))
                self.assertEqual(totals.setdefault(index, fragment['total']), fragment['total'])
                chunks[index] = prior + fragment['text']
            pages += 1
            self.assertLess(pages, 100)
            cursor = page['pagination']['next_cursor']
            if not cursor:
                self.assertTrue(page['pagination']['complete'])
                break
        for index in range(len(full['slides'])):
            self.assertEqual(len(chunks[index]), totals[index])
            assembled.append(json.loads(chunks[index]))
        self.assertGreater(pages, 2)
        self.assertEqual(assembled, full['slides'])

    def test_standards_checks_all_independent_packages(self):
        """Apply the strict Skill structure check to every installed package."""
        for name, installed in self.installs.items():
            with self.subTest(skill=name):
                self.invoke('skill-development-standards', 'check_skill.py', installed, '--strict')

    def test_bank_writing_complete_reference_closure(self):
        """Ensure the writing runtime distributes the complete documented set of references."""
        skill = self.installs['general-writing']
        source = ROOT / 'skills/general-writing'
        expected = {p.relative_to(source).as_posix() for p in (source / 'references').rglob('*') if p.is_file()}
        self.assertTrue(expected)
        self.assertTrue(expected.issubset(self.before['general-writing']))
        for path in skill.rglob('*.md'):
            for relative in re.findall(r'<skill-root>/([A-Za-z_][A-Za-z0-9_./-]*)', path.read_text(encoding='utf-8')):
                self.assertTrue((skill / relative.rstrip('.')).exists(), f'{path.name}: missing {relative}')

    def test_dps_isolated_content_and_current_edit(self):
        """Read DPS content in isolation and follow the current legacy presentation edit."""
        fixture_path = FIXTURE_ROOT / 'skills/dps/scripts/test/dps_fixtures.py'
        spec = importlib.util.spec_from_file_location('dps_package_fixtures', fixture_path)
        fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture)
        (self.work / 'history.dps').write_bytes(fixture.compound(fixture.presentation_streams()))
        (self.work / 'template.dpt').write_bytes(fixture.packed(fixture.xml_parts('表内“查询”')))
        before = fingerprints(self.work)
        self.assertEqual(self.invoke('dps', 'dps_cli.py', '--check').stdout.strip(), 'environment-ok')
        binary = json.loads(self.invoke('dps', 'dps_cli.py', 'history.dps').stdout)
        self.assertEqual([row['title'] for row in binary['slides']], ['首先显示', '保留的中文标题'])
        gone = json.loads(self.invoke('dps', 'dps_cli.py', 'history.dps', '--search', '已删除').stdout)
        self.assertEqual(gone['slides'], [])
        xml = json.loads(self.invoke('dps', 'dps_cli.py', 'template.dpt', '--slides', '1').stdout)
        self.assertEqual(xml['slides'], [{'slide_number': 1, 'title': '表内“查询”'}])
        self.assertEqual(fingerprints(self.work), before)
        self.assertFalse((self.installs['dps'] / 'scripts/test').exists())

    def test_document_navigation_single_file_repeated_read(self):
        """The complete guidance package is readable without a runtime or peers."""
        skill = self.installs['document-navigation']
        self.assertEqual(set(self.before['document-navigation']), {'SKILL.md'})
        initial_work = fingerprints(self.work)
        entry = skill / 'SKILL.md'
        for _ in range(2):
            self.assertEqual(digest(entry.read_bytes()), self.before['document-navigation']['SKILL.md'])
        self.assertEqual(fingerprints(self.work), initial_work)

    def test_tl_pdf_reads_contents_from_isolated_install(self):
        """Read synthetic PDF content without modifying the isolated task inputs."""
        DOCUMENT_CASES['exercise_pdf_package'](self, fingerprints, fixture_root=FIXTURE_ROOT)

    def test_tl_docx_reads_creates_and_edits_from_isolated_install(self):
        """Exercise installed DOCX drafting, creation, reading, editing and verification."""
        DOCUMENT_CASES['exercise_docx_package'](self, fingerprints)
