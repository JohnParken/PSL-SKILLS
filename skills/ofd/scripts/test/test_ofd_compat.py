"""Version and shared-structure compatibility; synthetic tests are not real samples."""
import sys
from pathlib import Path

# Test-only bootstrap: support discovery and direct execution with -I.
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

import importlib.util
import json
import subprocess
import tempfile
import unittest

BASE_SPEC = importlib.util.spec_from_file_location('ofd_test_helpers', Path(__file__).with_name('test_ofd.py'))
BASE = importlib.util.module_from_spec(BASE_SPEC)
BASE_SPEC.loader.exec_module(BASE)
READER = BASE.READER


class CompatibilityTests(unittest.TestCase):
    """Check version policy, scoped resources, and composite-object text expansion."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name) / 'input.ofd'

    def tearDown(self):
        self.temporary.cleanup()

    def read(self, files, **options):
        """Write a package fixture and read it with the supplied compatibility options."""
        BASE.write_package(self.path, files)
        return READER.read_ofd_structure(self.path, **options)

    def files(self, version='1.0', doc_type='OFD'):
        """Return the default package with the requested root version and document type."""
        files = BASE.fixture()
        files['OFD.xml'] = BASE.xml(
            'OFD', '<ofd:DocBody><ofd:DocRoot>Doc/Document.xml</ofd:DocRoot></ofd:DocBody>',
            f'Version="{version}" DocType="{doc_type}"')
        return files

    def test_known_versions_read_common_text_with_honest_status(self):
        for version in ('1.0', '1.1', '1.2'):
            with self.subTest(version=version):
                result = self.read(self.files(version))
                self.assertEqual(result['format']['version'], version)
                self.assertEqual(result['status'], 'complete')
                self.assertEqual(result['documents'][0]['pages'][0]['text_runs'][0]['text'], '甲乙')

    def test_unknown_minor_requires_explicit_policy(self):
        files = self.files('1.7')
        with self.assertRaisesRegex(READER.ReadError, 'unsupported: OFD version'):
            self.read(files)
        result = self.read(files, version_policy='compatible')
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['format']['version'], '1.7')

    def test_invalid_versions_and_major_remain_rejected(self):
        for version in ('2.0', '1.2.3', '1.１', '1.0000', '', '1.2 '):
            with self.subTest(version=version), self.assertRaises(READER.ReadError):
                self.read(self.files(version), version_policy='compatible')
        with self.assertRaises(READER.ReadError):
            self.read(self.files(), version_policy='anything')

    def test_ofda_does_not_claim_archival_validation(self):
        result = self.read(self.files('1.2', 'OFD-A'))
        self.assertEqual(result['status'], 'partial')
        self.assertIn('archival_profile_not_validated', [d['code'] for d in result['diagnostics']])

    def test_missing_version_is_reported(self):
        files = self.files()
        files['OFD.xml'] = BASE.xml('OFD', '<ofd:DocBody><ofd:DocRoot>Doc/Document.xml</ofd:DocRoot></ofd:DocBody>')
        result = self.read(files)
        self.assertEqual(result['status'], 'partial')
        self.assertIsNone(result['format']['declared_version'])

    def test_document_info_is_separate_from_page_text(self):
        files = self.files()
        files['OFD.xml'] = BASE.xml(
            'OFD', '<ofd:DocBody><ofd:DocInfo><ofd:Title>标题</ofd:Title></ofd:DocInfo>'
            '<ofd:DocRoot>Doc/Document.xml</ofd:DocRoot></ofd:DocBody>', 'Version="1.0" DocType="OFD"')
        result = self.read(files)
        self.assertEqual(result['documents'][0]['info'][1]['text'], '标题')
        self.assertEqual(len(result['documents'][0]['pages'][0]['text_runs']), 1)

    def page_resources(self):
        """Build a page that references a font defined in its page-resource part."""
        files = self.files()
        files['Doc/Pages/P.xml'] = BASE.xml(
            'Page', '<ofd:PageRes>../PageRes.xml</ofd:PageRes><ofd:Content><ofd:Layer>'
            '<ofd:TextObject ID="3" Font="7"><ofd:TextCode>页资源字</ofd:TextCode></ofd:TextObject>'
            '</ofd:Layer></ofd:Content>')
        files['Doc/PageRes.xml'] = BASE.xml('Res', '<ofd:Fonts><ofd:Font ID="7" FontName="Demo"/></ofd:Fonts>')
        return files

    def test_page_resource_font_and_ancestry(self):
        result = self.read(self.page_resources())
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['documents'][0]['resources'][0]['scope'], 'Doc/Pages/P.xml')
        run = result['documents'][0]['pages'][0]['text_runs'][0]
        self.assertEqual(run['ancestry'][-1]['tag'], READER.q('Layer'))

    def test_page_resources_do_not_leak_to_other_pages(self):
        files = self.page_resources()
        files['Doc/Document.xml'] = BASE.xml(
            'Document', '<ofd:Pages><ofd:Page ID="1" BaseLoc="Pages/P.xml"/>'
            '<ofd:Page ID="2" BaseLoc="Pages/Q.xml"/></ofd:Pages>')
        files['Doc/Pages/Q.xml'] = BASE.xml(
            'Page', '<ofd:Content><ofd:Layer><ofd:TextObject Font="7">'
            '<ofd:TextCode>Q</ofd:TextCode></ofd:TextObject></ofd:Layer></ofd:Content>')
        result = self.read(files)
        self.assertIn('unresolved_font', [d['code'] for d in result['diagnostics']])

    def test_repeated_page_resource_same_file_is_not_duplicate_id(self):
        files = self.page_resources()
        files['Doc/Pages/P.xml'] = files['Doc/Pages/P.xml'].replace(
            b'<ofd:Content>', b'<ofd:PageRes>../PageRes.xml</ofd:PageRes><ofd:Content>')
        self.assertEqual(self.read(files)['status'], 'complete')

    def composite_files(self, body=None):
        """Build a document whose page objects reference a reusable composite graphic."""
        if body is None:
            body = '<ofd:TextObject ID="70"><ofd:TextCode>复合字</ofd:TextCode></ofd:TextObject>'
        files = self.files()
        files['Doc/Document.xml'] = BASE.xml(
            'Document', '<ofd:CommonData><ofd:DocumentRes>Res.xml</ofd:DocumentRes></ofd:CommonData>'
            '<ofd:Pages><ofd:Page ID="1" BaseLoc="Pages/P.xml"/></ofd:Pages>')
        files['Doc/Res.xml'] = BASE.xml(
            'Res', '<ofd:CompositeGraphicUnits><ofd:CompositeGraphicUnit ID="9" Width="10" Height="10">'
            '<ofd:Content>' + body + '</ofd:Content></ofd:CompositeGraphicUnit></ofd:CompositeGraphicUnits>')
        files['Doc/Pages/P.xml'] = BASE.xml(
            'Page', '<ofd:Content><ofd:Layer><ofd:CompositeObject ID="5" ResourceID="9" Boundary="1 2 10 10"/>'
            '<ofd:CompositeObject ID="6" ResourceID="9" Boundary="20 2 10 10"/></ofd:Layer></ofd:Content>')
        return files

    def test_composite_text_per_occurrence_with_source_chain(self):
        result = self.read(self.composite_files())
        runs = result['documents'][0]['pages'][0]['text_runs']
        self.assertEqual([r['text'] for r in runs], ['复合字', '复合字'])
        self.assertEqual([r['occurrence'][0]['object_id'] for r in runs], ['5', '6'])
        self.assertTrue(all(r['source'] == 'Doc/Res.xml' for r in runs))
        self.assertEqual(result['status'], 'partial')

    def test_nested_cross_file_composite_occurrences(self):
        files = self.composite_files('<ofd:CompositeObject ID="71" ResourceID="10"/>')
        files['Doc/Document.xml'] = files['Doc/Document.xml'].replace(
            b'</ofd:CommonData>', b'<ofd:DocumentRes>Other.xml</ofd:DocumentRes></ofd:CommonData>')
        files['Doc/Other.xml'] = BASE.xml(
            'Res', '<ofd:CompositeGraphicUnits><ofd:CompositeGraphicUnit ID="10">'
            '<ofd:Content><ofd:TextObject><ofd:TextCode>深层</ofd:TextCode></ofd:TextObject></ofd:Content>'
            '</ofd:CompositeGraphicUnit></ofd:CompositeGraphicUnits>')
        result = self.read(files)
        runs = result['documents'][0]['pages'][0]['text_runs']
        self.assertEqual([r['text'] for r in runs], ['深层', '深层'])
        self.assertTrue(all(len(r['occurrence']) == 2 and r['source'] == 'Doc/Other.xml' for r in runs))
        files['Doc/Other.xml'] = files['Doc/Other.xml'].replace(
            '<ofd:TextObject><ofd:TextCode>深层</ofd:TextCode></ofd:TextObject>'.encode(),
            b'<ofd:CompositeObject ResourceID="9"/>')
        with self.assertRaisesRegex(READER.ReadError, 'cyclic composite'):
            self.read(files)

    def test_cli_version_policy_contract(self):
        target = Path(__file__).parents[1] / 'read_ofd.py'
        for version, options, expected in (
                ('1.1', [], 0), ('1.2', [], 0), ('1.7', [], 4),
                ('1.7', ['--version-policy', 'compatible'], 3)):
            BASE.write_package(self.path, self.files(version))
            completed = subprocess.run(
                [sys.executable, '-I', '-S', '-B', str(target), 'input.ofd', '--view', 'full'] + options,
                cwd=self.path.parent, capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, expected, completed.stderr)
            result = json.loads(completed.stdout)
            self.assertEqual(result['status'], {0: 'complete', 3: 'partial', 4: 'unsupported'}[expected])
            if expected in (0, 3):
                self.assertEqual(result['format']['version'], version)

    def reading_cli(self, *options):
        """Run the reading CLI against the current package with the requested options."""
        return subprocess.run(
            [sys.executable, '-I', '-S', '-B', str(Path(__file__).parents[1] / 'read_ofd.py'),
             'input.ofd', *options], cwd=self.path.parent, capture_output=True, text=True, check=False)

    def test_default_14_reading_compacts_diagnostics_and_reassembles(self):
        text = '中文正文' * 1200
        files = self.files('1.4')
        files.update({key: value for key, value in
                      BASE.fixture(text=text, page_extra='<ofd:UnknownFeature/>' * 600).items()
                      if key != 'OFD.xml'})
        BASE.write_package(self.path, files)
        args = ('--max-output-chars', '1800', '--reading-format', 'content')
        first = self.reading_cli(*args)
        self.assertEqual(first.returncode, 3, first.stdout)
        page = json.loads(first.stdout)
        self.assertEqual(page['version_common_subset'], '1.4')
        self.assertIn('version_common_subset', {item['code'] for item in page['diagnostics']})
        count = page['issues_summary']['count']
        self.assertEqual(count, 601)
        chunks = [record['text'] for record in page['records']]
        self.assertLessEqual(len(first.stdout), 1800)
        cursor = page['next_cursor']
        self.assertEqual(self.reading_cli(*args, '--cursor', cursor, '--version-policy', 'compatible').returncode, 1)
        detailed = json.loads(self.reading_cli(*args, '--reading-format', 'detail').stdout)
        detailed_next = self.reading_cli(*args, '--reading-format', 'detail', '--cursor', detailed['next_cursor'])
        self.assertIn('diagnostics', json.loads(detailed_next.stdout))
        for _ in range(40):
            nxt = self.reading_cli(*args, '--cursor', cursor)
            self.assertEqual(nxt.returncode, 3, nxt.stdout)
            self.assertLessEqual(len(nxt.stdout), 1800)
            page = json.loads(nxt.stdout)
            self.assertNotIn('diagnostics', page)
            self.assertEqual(page['issues_summary'], dict(count=count, omitted_count=count,
                                                            samples_omitted_on_continuation=True))
            for record in page['records']:
                self.assertEqual(record['character_offset'], sum(map(len, chunks)))
                chunks.append(record['text'])
            if page['done']:
                break
            cursor = page['next_cursor']
        self.assertTrue(page['done'])
        self.assertEqual(''.join(chunks), text)

    def test_body_default_template_scan_and_bounded_continuation(self):
        text = '甲乙正文' * 1200
        files = self.files('1.4')
        files.update({key: value for key, value in BASE.fixture(
            text=text, page_extra='<ofd:Template TemplateID="9"/>' + '<ofd:UnknownFeature/>' * 600,
            common_extra='<ofd:TemplatePage ID="9" BaseLoc="T.xml"/>',
            extra={'Doc/T.xml': BASE.xml('Page', '<ofd:Content><ofd:Layer><ofd:TextObject>'
                                       '<ofd:TextCode>页眉模板</ofd:TextCode></ofd:TextObject>'
                                       '</ofd:Layer></ofd:Content>')}).items() if key != 'OFD.xml'})
        BASE.write_package(self.path, files)
        args = ('--max-output-chars', '1200')
        chunks, cursor = [], []
        for _ in range(30):
            result = self.reading_cli(*args, *cursor)
            self.assertEqual(result.returncode, 3, result.stdout)
            self.assertLessEqual(len(result.stdout), 1200)
            page = json.loads(result.stdout)
            self.assertEqual(page['schema_version'], 'ofd-body-2')
            self.assertEqual(page['version_common_subset'], '1.4')
            self.assertTrue(page['template_text_excluded'])
            self.assertEqual(page['issue_count'], 601)
            self.assertFalse({'title', 'structure', 'diagnostics'} & page.keys())
            self.assertEqual(page['issues_summary'], {'unknown_element': 600, 'version_common_subset': 1})
            self.assertNotIn('omitted_issue_group_count', page)
            for record in page['records']:
                self.assertEqual(record['character_offset'], sum(map(len, chunks)))
                chunks.append(record['text'])
            if page['done']:
                break
            cursor = ['--cursor', page['next_cursor']]
        self.assertTrue(page['done'])
        self.assertEqual(''.join(chunks), text)
        for options in (('--max-output-chars', '1000'),
                        ('--max-output-chars', '1200', '--max-output-bytes', '1000')):
            with self.subTest(small_budget=options):
                small = self.reading_cli(*options)
                self.assertEqual(small.returncode, 3, small.stdout)
                self.assertLessEqual(len(small.stdout), int(options[1]))
                self.assertNotIn('issues_summary', json.loads(small.stdout))
        detailed = json.loads(self.reading_cli('--reading-format', 'detail').stdout)
        self.assertTrue(detailed['diagnostics'])
        self.assertTrue(any(item['text'] == '页眉模板' for item in detailed['records']))
        files['Doc/Pages/P.xml'] = BASE.xml('Page', '<ofd:Template TemplateID="9"/><ofd:Content/>')
        BASE.write_package(self.path, files)
        result = self.reading_cli()
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertIn('可能为空白、扫描或轮廓字', json.loads(result.stdout)['notice'])

    def test_body_summary_orders_and_omits_issue_groups(self):
        files = BASE.fixture(page_extra='<ofd:Action/><ofd:UnknownA/><ofd:UnknownB/>')
        files['OFD.xml'] = BASE.xml(
            'OFD', '<ofd:DocBody><ofd:DocRoot>Doc/Document.xml</ofd:DocRoot></ofd:DocBody>',
            'Version="1.4" DocType="OFD-A"')
        BASE.write_package(self.path, files)
        result = self.reading_cli('--max-output-chars', '1200')
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertLessEqual(len(result.stdout), 1200)
        page = json.loads(result.stdout)
        self.assertEqual(page['issue_count'], 5)
        self.assertEqual(list(page['issues_summary']), [
            'unknown_element', 'archival_profile_not_validated', 'not_interpreted'])
        self.assertEqual(page['issues_summary'], {
            'unknown_element': 2, 'archival_profile_not_validated': 1, 'not_interpreted': 1})
        self.assertEqual(page['omitted_issue_group_count'], 1)
        self.assertNotIn('diagnostics', page)

    def test_14_does_not_expand_strict_or_security_boundary(self):
        BASE.write_package(self.path, self.files('1.4'))
        for options in (('--version-policy', 'known'), ('--view', 'full')):
            self.assertEqual(self.reading_cli(*options).returncode, 4)
        for version in ('1.3', '1.4', '1.5', '1.7', '1.40', '1.999'):
            with self.subTest(version=version):
                BASE.write_package(self.path, self.files(version))
                result = self.reading_cli()
                self.assertEqual(result.returncode, 3, result.stdout)
                page = json.loads(result.stdout)
                self.assertEqual(page['version_common_subset'], version)
                self.assertEqual(page['records'][0]['text'], '甲乙')
                self.assertEqual(self.reading_cli('--version-policy', 'known').returncode, 4)
        for version in ('1.04', '1.1000', '2.0', '1.４', '1.4 ', '1.4.0', ''):
            BASE.write_package(self.path, self.files(version))
            self.assertEqual(self.reading_cli().returncode, 4, version)
        files = self.files('1.4')
        files['OFD.xml'] = files['OFD.xml'].replace(b'Doc/Document.xml', b'../Document.xml')
        BASE.write_package(self.path, files)
        bad = self.reading_cli()
        self.assertEqual(bad.returncode, 1)
        self.assertNotIn('records', json.loads(bad.stdout))
        files = self.files('1.4')
        files['Doc/Pages/P.xml'] = b'<!DOCTYPE x SYSTEM "https://example.invalid/no"><x/>'
        BASE.write_package(self.path, files)
        bad = self.reading_cli()
        self.assertEqual(bad.returncode, 1)
        self.assertNotIn('records', json.loads(bad.stdout))

    def test_trial_rejects_wrong_root_namespace_and_encrypted_zip(self):
        files = self.files('1.999')
        files['OFD.xml'] = files['OFD.xml'].replace(b'http://www.ofdspec.org/2016', b'urn:unknown:ofd')
        BASE.write_package(self.path, files)
        wrong_namespace = self.reading_cli()
        self.assertEqual(wrong_namespace.returncode, 4, wrong_namespace.stdout)
        self.assertNotIn('records', json.loads(wrong_namespace.stdout))

        BASE.write_package(self.path, self.files('1.999'))
        data = bytearray(self.path.read_bytes())
        central = data.index(bytes((80, 75, 1, 2)))
        data[central + 8] |= 1
        self.path.write_bytes(data)
        encrypted = self.reading_cli()
        self.assertEqual(encrypted.returncode, 4, encrypted.stdout)
        error = json.loads(encrypted.stdout)
        self.assertIn('encrypted ZIP', error['diagnostics'][0]['detail'])
        self.assertNotIn('records', error)

    def test_composite_cycle_fails_without_partial_success(self):
        with self.assertRaisesRegex(READER.ReadError, 'cyclic composite'):
            self.read(self.composite_files('<ofd:CompositeObject ResourceID="9"/>'))

    def test_composite_depth_limit(self):
        original = READER.LIMITS['composite_depth']
        try:
            READER.LIMITS['composite_depth'] = 0
            with self.assertRaisesRegex(READER.ReadError, 'composite depth'):
                self.read(self.composite_files())
        finally:
            READER.LIMITS['composite_depth'] = original

    def test_foreign_resource_objects_not_interpreted(self):
        files = self.composite_files('<x:TextObject xmlns:x="urn:foreign"><ofd:TextCode>不可信</ofd:TextCode></x:TextObject>')
        result = self.read(files)
        self.assertEqual(result['documents'][0]['pages'][0]['text_runs'], [])
        self.assertIn('foreign_namespace', [d['code'] for d in result['diagnostics']])

    def test_page_resource_security_checks_unchanged(self):
        files = self.page_resources()
        files['Doc/PageRes.xml'] = b'<!DOCTYPE x [<!ENTITY x "boom">]><x/>'
        with self.assertRaisesRegex(READER.ReadError, 'DTD/entity'):
            self.read(files)
        files = self.page_resources()
        files['Doc/Pages/P.xml'] = files['Doc/Pages/P.xml'].replace(b'../PageRes.xml', b'https://example.org/evil.xml')
        with self.assertRaises(READER.ReadError):
            self.read(files)


if __name__ == '__main__':
    unittest.main()
