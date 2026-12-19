"""WPS runtime package cases."""
from base64 import b64decode
import json
import subprocess
import sys

from runtime_package_support import FIXTURE_ROOT, ROOT, RuntimePackageBase


class RuntimePackageWpsCases(RuntimePackageBase):
    """Runtime package acceptance cases."""

    def test_wps_native_chart_from_readonly_package(self):
        """Read saved native chart data through the isolated WPS entry."""
        fixture_dir = FIXTURE_ROOT / 'skills/wps/scripts/test'
        scripts = ROOT / 'skills/wps/scripts'
        code = ('import sys; from pathlib import Path\n'
                'sys.path[:0] = sys.argv[1:]\n'
                'from test_wps_ooxml_objects import native_package\n'
                "Path('chart.docx').write_bytes(native_package())\n")
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(fixture_dir), str(scripts)],
                       cwd=self.work, env=self.env, check=True, capture_output=True, text=True)
        before = (self.work / 'chart.docx').read_bytes()
        result = json.loads(self.invoke('wps', 'read_wps.py', 'chart.docx', '--profile', 'full', expected=3).stdout)
        chart = result['ooxml_charts']['charts'][0]
        self.assertEqual(chart['title']['rich_text'], ['Visible title'])
        points = chart['series'][0]['values']['caches'][0]['points']
        self.assertEqual([p['raw_value'] for p in points], ['0.1250', '0002.500'])
        self.assertFalse(chart['current_values_verified'])
        visible = json.loads(self.invoke('wps', 'read_wps.py', 'chart.docx', expected=3).stdout)
        self.assertEqual(visible['schema_version'], 'wps_content_v1')
        self.assertEqual(visible['charts'][0]['title']['text'], 'Visible title')
        values = visible['charts'][0]['series'][0]['values']['saved_data'][0]['points']
        self.assertEqual([p['value'] for p in values], ['0.1250', '0002.500'])
        for internal in ('word/charts/', 'relationship_id', 'source_sha256', 'ooxml_compatibility'):
            self.assertNotIn(internal, json.dumps(visible))
        self.assertEqual(result['status'], 'partial')
        self.assertEqual((self.work / 'chart.docx').read_bytes(), before)

    def test_wps_create_read_edit(self):
        """Create, read and reflow an RTF-backed WPS document through installed commands."""
        self.invoke('wps', 'run_wps_task.py', 'check')
        self.invoke('wps', 'read_wps.py', '--check')
        created = self.invoke('wps', 'run_wps_task.py', 'create', 'source.wps', '--ai-notice',
                              payload={'blocks': [{'type': 'paragraph', 'text': '合同 ABC'}]})
        self.assertTrue(json.loads(created.stdout)['ai_notice_verified'])
        original = (self.work / 'source.wps').read_bytes()
        self.assertIn('合同 ABC', self.invoke('wps', 'read_wps.py', 'source.wps', expected=3).stdout)
        preset = json.loads(self.invoke('wps', 'read_wps.py', 'source.wps', '--profile', 'review',
                                        '--check-preset', 'official', expected=3).stdout)['preset_check']
        self.assertEqual(preset['status'], 'incomplete')
        self.assertEqual(preset['violations'], [])
        self.assertGreater(preset['summary']['categories']['sections']['passed'], 0)
        edited = self.invoke('wps', 'run_wps_edit.py', 'text', 'source.wps', 'edited.wps', '--find', 'ABC', '--replace', 'XYZ', '--ai-notice')
        self.assertTrue(json.loads(edited.stdout)['ai_notice_verified'])
        recovered = json.loads(self.invoke('wps', 'read_wps.py', 'edited.wps', '--include-related', '--profile', 'full',
                                           '--reading-mode', 'standard', expected=3).stdout)
        self.assertEqual(recovered['text'], '合同 XYZ')
        self.assertIn('本内容由AI生成，仅供参考。', recovered['related_stories'][0]['text'])
        self.assertEqual((self.work / 'source.wps').read_bytes(), original)

    def test_wps_reads_stored_png_from_readonly_package(self):
        """Retrieve stored PNG bytes from an installed WPS reader without rendering."""
        # Fixture builder belongs to the source tests. The runtime process
        # reads the resulting bytes from its task directory with no repository access.
        fixture_dir = str(FIXTURE_ROOT / 'skills/wps/scripts/test')
        script_dir = str(ROOT / 'skills/wps/scripts')
        fixture_code = (
            'from base64 import b64encode\n'
            'from pathlib import Path\n'
            'import sys\n'
            'sys.path[:0] = sys.argv[1:3]\n'
            'from test_wps_binary_images import inline_fixture, png_bytes\n'
            "Path('binary.wps').write_bytes(inline_fixture())\n"
            'print(b64encode(png_bytes()).decode("ascii"))\n'
        )
        expected = subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture_code, fixture_dir, script_dir],
                                  cwd=self.work, env=self.env, capture_output=True, text=True, check=True, timeout=10)
        original = (self.work / 'binary.wps').read_bytes()
        content = json.loads(self.invoke('wps', 'read_wps.py', 'binary.wps', expected=3).stdout)
        self.assertEqual(content['reading_mode'], 'content')
        self.assertEqual(content['text'], '\ufffcA\n')
        self.assertNotIn('binary_images', content)
        self.assertTrue(content['notes'])
        self.assertNotIn('diagnostics', content)
        response = self.invoke('wps', 'read_wps.py', 'binary.wps', '--reading-mode', 'maximum',
                               '--include-image-bytes', expected=3)
        images = json.loads(response.stdout)['binary_images']
        self.assertEqual((images['image_count'], images['unresolved_reference_count']), (1, 0))
        self.assertEqual(b64decode(images['images'][0]['data_base64']), b64decode(expected.stdout))
        self.assertEqual((self.work / 'binary.wps').read_bytes(), original)

    def test_wps_reads_grouped_merges_from_readonly_package(self):
        """Check that WPS-table merge groups survive isolated readback."""
        fixture_code = (
            'from pathlib import Path\n'
            'import sys\n'
            'sys.path[:0] = sys.argv[1:3]\n'
            'from test_wps_msdoc_table_groups import grouped_fixture\n'
            "Path('tables.doc').write_bytes(grouped_fixture())\n"
        )
        fixture_dir = FIXTURE_ROOT / 'skills/wps/scripts/test'
        scripts = ROOT / 'skills/wps/scripts'
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture_code, str(fixture_dir), str(scripts)],
                       cwd=self.work, env=self.env, capture_output=True, check=True, timeout=10)
        original = (self.work / 'tables.doc').read_bytes()
        response = self.invoke('wps', 'read_wps.py', 'tables.doc', '--reading-mode', 'maximum', expected=3)
        structure = json.loads(response.stdout)['binary_table_structure']
        self.assertEqual((structure['table_grouping'], structure['grid_and_merges']), ('stored', 'stored'))
        self.assertEqual([table['row_count'] for table in structure['tables']], [2, 1])
        self.assertEqual(structure['tables'][0]['vertical_merges'][0]['row_count'], 2)
        self.assertEqual(structure['tables'][0]['horizontal_merges'][0]['cell_count'], 2)
        self.assertEqual((self.work / 'tables.doc').read_bytes(), original)

    def test_wps_reads_nested_ownership_from_readonly_package(self):
        """Preserve the owning parent row and cell for a nested WPS table."""
        fixture_code = (
            'from pathlib import Path\n'
            'import sys\n'
            'sys.path[:0] = sys.argv[1:3]\n'
            'from test_wps_nested_tables import props, papx_document, cfb_payload\n'
            "Path('nested.doc').write_bytes(cfb_payload(papx_document("
            "('P\\r', props(1)), ('A\\r', props(2, cell=True)), ('\\r', props(2, row=True)),"
            "('Q\\x07', props(1)), ('\\x07', props(1, row=True)), ('\\r', b''))))\n"
        )
        fixture_dir = FIXTURE_ROOT / 'skills/wps/scripts/test'
        scripts = ROOT / 'skills/wps/scripts'
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture_code, str(fixture_dir), str(scripts)],
                       cwd=self.work, env=self.env, capture_output=True, check=True, timeout=10)
        original = (self.work / 'nested.doc').read_bytes()
        response = self.invoke('wps', 'read_wps.py', 'nested.doc', '--profile', 'full', expected=3)
        cell = json.loads(response.stdout)['binary_table_structure']['nested_row_evidence']['rows'][0]['cells'][0]
        table = cell['nested_tables'][0]['tables'][0]
        self.assertEqual(table['grouping_status'], 'stored')
        self.assertEqual(table['parent_cell_source'], cell['source'])
        self.assertEqual((self.work / 'nested.doc').read_bytes(), original)

    def test_wps_reads_chart_caches_from_readonly_package(self):
        """Read saved OOXML chart values and text from its WPS document container."""
        fixture_code = (
            'from pathlib import Path\n'
            'import sys\n'
            'sys.path[:0] = sys.argv[1:3]\n'
            'from test_wps_binary_charts import chart_fixture, chart_package\n'
            "Path('charts.wps').write_bytes(chart_fixture(floating=chart_package(), inline=chart_package(values='')))\n"
        )
        fixture_dir = FIXTURE_ROOT / 'skills/wps/scripts/test'
        scripts = ROOT / 'skills/wps/scripts'
        subprocess.run([sys.executable, '-I', '-S', '-B', '-c', fixture_code, str(fixture_dir), str(scripts)],
                       cwd=self.work, env=self.env, capture_output=True, check=True, timeout=10)
        path = self.work / 'charts.wps'
        original = path.read_bytes()
        response = self.invoke('wps', 'read_wps.py', path.name, '--reading-mode', 'maximum', expected=3)
        report = json.loads(response.stdout)['binary_charts']
        self.assertEqual((report['status'], report['chart_count']), ('partial', 2))
        floating, inline = report['charts']
        self.assertEqual([chart['references'][0]['kind'] for chart in (floating, inline)], ['floating', 'inline'])
        self.assertEqual(floating['series'][0]['values']['points'], [{'index': 0, 'value': '9.1250'}, {'index': 1, 'value': '2.50E-2'}])
        self.assertEqual(inline['series'][0]['values']['status'], 'unavailable')
        visible = json.loads(self.invoke('wps', 'read_wps.py', path.name, expected=3).stdout)
        self.assertEqual(len(visible['charts']), 2)
        self.assertEqual([row['raw_value'] for row in visible['charts'][0]['series'][0]['rows']], ['9.1250', '2.50E-2'])
        self.assertNotIn('binary_charts', visible)
        self.assertEqual(path.read_bytes(), original)
