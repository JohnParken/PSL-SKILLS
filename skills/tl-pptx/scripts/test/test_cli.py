"""Independent regressions for the SVG boundary and runner failure receipts."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_ROOT))

import tl_assemble
import tl_pptx
from tl_guard import ContractError, publish_exclusive, validate_svg

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"/>'


@contextlib.contextmanager
def task_directory():
    """Create and clean a test-owned workspace without changing source files."""
    previous = Path.cwd()
    with tempfile.TemporaryDirectory() as directory:
        os.chdir(directory)
        try:
            yield Path(directory)
        finally:
            os.chdir(previous)


class CliRegressionTests(unittest.TestCase):
    """Check observable failure behavior, without persistent module stubs."""

    def test_project_icon_reference_is_rejected(self):
        """data-icon must not resolve an unvalidated task-local icons file."""
        svg = SVG.replace('/>', '><use data-icon="local-secret" width="50" height="50"/></svg>')
        with self.assertRaises(ContractError):
            validate_svg(svg.encode('utf-8'))

    def test_argument_error_is_one_json_result(self):
        """An invalid command still returns machine-readable stdout and exit 2."""
        completed = subprocess.run([sys.executable, '-I', '-B', str(SCRIPT_ROOT / 'tl_pptx.py'), 'nonsense'],
                                   capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 2)
        result = json.loads(completed.stdout)
        self.assertEqual(result['status'], 'error')
        self.assertEqual(len(completed.stdout.strip().splitlines()), 1)

    def test_quick_native_table_layout_and_readback(self):
        from pptx import Presentation

        detail = '第一行：核对原件\n第二行：明确期限\n第三行：检查披露\n第四行：保留来源'
        spec = {'schema': 'tl-pptx.quick.v1', 'slides': [
            {'layout': 'cover', 'title': '公告 & 数据 <速览>'},
            {'layout': 'table', 'title': '两份公告对比', 'columns': ['文件', '编号', '要点'],
             'rows': [['公告甲', '001', '核对日期'], ['公告乙', '002', detail]], 'bullets': ['核对原件']},
        ]}
        stream = io.TextIOWrapper(io.BytesIO(json.dumps(spec, ensure_ascii=False).encode()))
        stdout = io.StringIO()
        with task_directory() as task, patch.object(tl_pptx, 'environment_check'), patch('sys.stdin', stream):
            with contextlib.redirect_stdout(stdout):
                code = tl_pptx.main(['quick', 'result.pptx'])
            receipt = json.loads(stdout.getvalue())
            self.assertEqual(code, 3, receipt)  # No host archive ID in the standalone test.
            self.assertEqual(receipt['status'], 'verified')
            self.assertEqual(receipt['archive_status'], 'failed')
            self.assertTrue(receipt['archive_attempted'])
            self.assertEqual(receipt['final_deliverables'], ['result.pptx'])
            self.assertFalse(receipt['archive_verified'])
            self.assertTrue(receipt['sha256'])
            self.assertTrue(receipt['cleanup_complete'])
            self.assertTrue(receipt['cleanup']['cleanup_complete'])
            self.assertEqual({item.name for item in task.iterdir()}, {'result.pptx'})
            presentation = Presentation('result.pptx')
            self.assertEqual(len(presentation.slides), 2)
            self.assertIn('公告 & 数据 <速览>', [shape.text for shape in presentation.slides[0].shapes if shape.has_text_frame])
            table_shape = next(shape for shape in presentation.slides[1].shapes if shape.has_table)
            table = table_shape.table
            self.assertEqual(table.cell(1, 1).text, '001')
            self.assertEqual(table.cell(2, 2).text, detail)
            self.assertGreater(table.rows[2].height, table.rows[1].height * 2)
            self.assertGreater(table.cell(2, 2).margin_bottom, 0)
            card = max((shape for shape in presentation.slides[1].shapes
                        if shape.left > table_shape.left + table_shape.width), key=lambda shape: shape.height)
            self.assertGreater(card.height, 20 * 9525)
            self.assertLess(card.height, table_shape.height / 2)

    def test_quick_rejects_overflow_and_unsafe_request_before_publication(self):
        spec = {'schema': 'tl-pptx.quick.v1', 'slides': [
            {'layout': 'table', 'title': '容量', 'columns': ['正文'],
             'rows': [['第一行\n第二行\n第三行\n第四行']] * 12},
        ]}
        with task_directory() as task:
            result, code = tl_pptx.quick('overflow.pptx', io.BytesIO(json.dumps(spec).encode()))
            self.assertEqual(code, 1)
            warning, = result['layout_warnings']
            self.assertEqual(warning['code'], 'quick_layout_overflow')
            self.assertEqual(warning['slide'], 1)
            self.assertGreater(warning['row'], 0)
            with self.assertRaises(ContractError):
                tl_pptx.quick('unsafe.pptx', io.BytesIO(b'{"schema":"tl-pptx.quick.v1","slides":[],"slides":[]}'))
            with self.assertRaises(ContractError):
                tl_pptx.quick('../outside.pptx', io.BytesIO(b''))
            self.assertEqual(list(task.iterdir()), [])

    def test_archive_exception_preserves_verified_publication(self):
        """Archive failure is partial delivery, not an unreported output file."""
        import archive_delivery

        with task_directory() as workspace:
            Path('input.svg').write_text(SVG, encoding='utf-8')
            with patch.object(archive_delivery, 'archive_delivery', side_effect=OSError('injected archive failure')):
                with patch.object(tl_assemble, 'assemble_pptx', return_value=(b'verified bytes', {'status': 'verified'})):
                    result, code = tl_pptx.convert(['input.svg'], 'result.pptx')
            self.assertEqual(code, 3)
            self.assertEqual(result['status'], 'verified')
            self.assertTrue(result['publication']['published'])
            self.assertTrue(result['cleanup']['cleanup_complete'])
            self.assertEqual(result['archive']['archive_status'], 'failed')
            self.assertTrue(result['archive_attempted'])
            self.assertEqual(result['final_deliverables'], ['result.pptx'])
            self.assertFalse(result['archive_verified'])
            self.assertEqual(result['archive_diagnostics'][0]['reason_code'], 'archive_exception')
            self.assertIn('工具无法确认更具体的原因', result['archive_diagnostics'][0]['message'])
            self.assertTrue(result['cleanup_complete'])
            self.assertEqual(Path('result.pptx').read_bytes(), b'verified bytes')
            self.assertEqual(Path('input.svg').read_text(encoding='utf-8'), SVG)
            self.assertEqual({item.name for item in workspace.iterdir()}, {'input.svg', 'result.pptx'})

    def test_convert_archives_before_workspace_cleanup_failure(self):
        from archive_delivery import archive_delivery

        original_unlink = os.unlink
        events = []
        archive_copy = Path('output/workspace-order/result.pptx')

        def observe_archive(*args, **kwargs):
            snapshot, = Path('.').glob('tl-pptx-convert-*/slide_01.svg')
            self.assertEqual(snapshot.read_text(encoding='utf-8'), SVG)
            result = archive_delivery(*args, **kwargs)
            events.append('archive verified')
            return result

        def fail_private_unlink(path, *, dir_fd=None):
            if path == 'slide_01.svg' and dir_fd is not None:
                events.append('private cleanup attempted')
                self.assertEqual(archive_copy.read_bytes(), Path('result.pptx').read_bytes())
                raise PermissionError('injected private snapshot cleanup failure')
            return original_unlink(path, dir_fd=dir_fd)

        config = json.dumps({'commonParam': [{'name': 'questionId', 'value': 'workspace-order'}]})
        stdout = io.StringIO()
        with task_directory():
            Path('input.svg').write_text(SVG, encoding='utf-8')
            with (patch.dict(os.environ, {'ROUTER_CONFIG_VARIABLES': config}),
                  patch.object(tl_pptx, 'environment_check'), contextlib.redirect_stdout(stdout),
                  patch('archive_delivery.archive_delivery', side_effect=observe_archive),
                  patch('tl_workspace.os.unlink', side_effect=fail_private_unlink)):
                code = tl_pptx.main(['convert', 'result.pptx', 'input.svg'])
            result = json.loads(stdout.getvalue())
            self.assertEqual(code, 3, result)
            self.assertEqual(events, ['archive verified', 'private cleanup attempted'])
            self.assertEqual(result['status'], 'verified')
            self.assertEqual(result['archive_status'], 'success')
            self.assertTrue(result['archive_verified'])
            self.assertIn('文件归档成功', result['archive_user_notice'])
            self.assertFalse(result['cleanup_complete'])
            self.assertFalse(result['cleanup']['cleanup_complete'])
            retained, = result['cleanup']['retained']
            self.assertEqual((Path(retained) / 'slide_01.svg').read_text(encoding='utf-8'), SVG)
            self.assertEqual(archive_copy.read_bytes(), Path('result.pptx').read_bytes())
            self.assertEqual(Path('input.svg').read_text(encoding='utf-8'), SVG)

    def test_archive_residual_marks_verified_quick_cleanup_incomplete(self):
        def success_with_residual(outputs, *, protected_inputs, expected_sha256):
            return {
                'archive_contract': 'archive-delivery-v2', 'archive_status': 'success',
                'requested_count': 1, 'completed_count': 1, 'failed_count': 0,
                'files': [{'output': outputs[0], 'archive_status': 'copied', 'archive_verified': True,
                           'sha256': expected_sha256}],
                'temporary_residuals': ['example.tmp'],
            }

        with task_directory(), patch('archive_delivery.archive_delivery', side_effect=success_with_residual):
            spec = b'{"schema":"tl-pptx.quick.v1","slides":[{"layout":"cover","title":"Report"}]}'
            result, code = tl_pptx.quick('result.pptx', io.BytesIO(spec))
            self.assertEqual(code, 3, result)
            self.assertTrue(result['publication']['published'])
            self.assertEqual(result['archive_status'], 'success')
            self.assertTrue(result['archive_verified'])
            self.assertFalse(result['cleanup']['cleanup_complete'])
            self.assertFalse(result['cleanup_complete'])
            self.assertEqual(result['cleanup']['status'], 'incomplete')

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'POSIX FIFO test')
    def test_fifo_rejected_without_blocking(self):
        """A nonregular named pipe is rejected before any blocking read."""
        with task_directory():
            os.mkfifo('pipe.svg')
            code = (f'import sys; sys.path.insert(0, {str(SCRIPT_ROOT)!r}); '
                    'from tl_guard import read_local; read_local("pipe.svg", ".svg")')
            completed = subprocess.run([sys.executable, '-I', '-B', '-c', code],
                                       capture_output=True, text=True, timeout=3, check=False)
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn('bounded regular file', completed.stderr)

    def test_replaced_output_is_not_claimed_or_deleted(self):
        """A replaced directory entry must not be verified or removed."""
        with task_directory():
            original_fsync = os.fsync
            def replace_after_write(descriptor):
                original_fsync(descriptor)
                Path('result.pptx').unlink()
                Path('result.pptx').write_bytes(b'unknown replacement')
            with patch('os.fsync', side_effect=replace_after_write):
                with self.assertRaises(ContractError):
                    publish_exclusive('result.pptx', b'verified bytes')
            self.assertEqual(Path('result.pptx').read_bytes(), b'unknown replacement')

    def test_conversion_exception_cleans_snapshots_without_output(self):
        """Failed conversion removes only registered snapshots and preserves input."""
        import archive_delivery

        with task_directory() as workspace:
            Path('input.svg').write_text(SVG, encoding='utf-8')
            with patch.object(archive_delivery, 'archive_delivery') as archive:
                with patch.object(tl_assemble, 'assemble_pptx', side_effect=ValueError('injected conversion failure')):
                    result, code = tl_pptx.convert(['input.svg'], 'result.pptx')
            archive.assert_not_called()
            self.assertEqual(code, 1)
            self.assertEqual(result['status'], 'error')
            self.assertTrue(result['cleanup']['cleanup_complete'])
            self.assertEqual({item.name for item in workspace.iterdir()}, {'input.svg'})

    def test_svg_check_and_text_measure_return_structured_json(self):
        """Offline SVG preflight and text measurement leave no residue in task root."""
        with task_directory() as workspace:
            page = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                    '<rect x="0" y="0" width="1280" height="720" fill="#FFFFFF"/>'
                    '<text x="80" y="120" font-family="Arial" font-size="36" fill="#172554">标题</text></svg>')
            Path('page.svg').write_text(page, encoding='utf-8')
            result, code = tl_pptx.svg_check_operation('page.svg', quick=True)
            self.assertEqual(code, 0)
            self.assertEqual(result['status'], 'verified')
            self.assertTrue(result['validation']['passed'])
            self.assertEqual(result['validation']['file'], 'page.svg')
            self.assertNotIn('path', result['validation'])
            self.assertTrue(result['cleanup']['cleanup_complete'])
            self.assertEqual({item.name for item in workspace.iterdir()}, {'page.svg'})

            bad = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><script/></svg>'
            Path('bad.svg').write_text(bad, encoding='utf-8')
            with self.assertRaises(ContractError):
                tl_pptx.svg_check_operation('bad.svg')

            out = io.StringIO()
            with patch.object(tl_pptx, 'environment_check'), contextlib.redirect_stdout(out):
                measure_code = tl_pptx.main([
                    'text-measure', '测试文字溢出估算 Hello World',
                    '--size', '24', '--max-width', '140', '--family', 'Arial',
                    '--x', '80', '--y', '120',
                ])
            parser_result = json.loads(out.getvalue())
            self.assertEqual(measure_code, 0)
            self.assertEqual(parser_result['status'], 'verified')
            self.assertGreater(len(parser_result['measurement']['lines']), 1)
            self.assertIn('bounds', parser_result['measurement'])

            # Batch svg-check: matching and mismatched viewBox across pages
            page2 = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                     '<rect x="0" y="0" width="1280" height="720" fill="#FFFFFF"/></svg>')
            Path('page2.svg').write_text(page2, encoding='utf-8')
            batch_ok, batch_code = tl_pptx.svg_check_operation(['page.svg', 'page2.svg'], quick=True)
            self.assertEqual(batch_code, 0)
            self.assertTrue(batch_ok['validation']['passed'])
            self.assertEqual(batch_ok['validation']['page_count'], 2)
            self.assertTrue(batch_ok['validation']['cross_page_viewbox_consistent'])

            page_odd = page2.replace('0 0 1280 720', '0 0 1024 768')
            Path('odd.svg').write_text(page_odd, encoding='utf-8')
            batch_bad, _ = tl_pptx.svg_check_operation(['page.svg', 'odd.svg'])
            self.assertFalse(batch_bad['validation']['passed'])
            self.assertFalse(batch_bad['validation']['cross_page_viewbox_consistent'])
            self.assertTrue(batch_bad['validation']['cross_page_errors'])

            # Batch text-measure manifest
            manifest = {
                'defaults': {'family': 'Arial', 'size': 20, 'max_width': 200},
                'items': [
                    {'id': 'title', 'text': '季度总结', 'size': 32},
                    {'id': 'body', 'text': '这是一段较长的离线排版测量文字', 'x': 60, 'y': 160},
                ],
            }
            Path('measure.json').write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
            out = io.StringIO()
            with patch.object(tl_pptx, 'environment_check'), contextlib.redirect_stdout(out):
                batch_m_code = tl_pptx.main(['text-measure', '--manifest', 'measure.json'])
            batch_m = json.loads(out.getvalue())
            self.assertEqual(batch_m_code, 0)
            self.assertEqual(batch_m['count'], 2)
            self.assertEqual([item['id'] for item in batch_m['measurements']], ['title', 'body'])
            self.assertIn('bounds', batch_m['measurements'][1])
            with patch.object(tl_pptx, 'environment_check'), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(tl_pptx.main(['text-measure', 'hi', '--manifest', 'measure.json']), 2)
            self.assertEqual({item.name for item in workspace.iterdir()},
                             {'page.svg', 'bad.svg', 'page2.svg', 'odd.svg', 'measure.json'})

    def test_attribution_guard_supports_isolated_python(self):
        """The gate accepts a clean install and rejects bytecode in its scripts."""
        with task_directory() as workspace:
            install_root = workspace / SCRIPT_ROOT.parent.name
            shutil.copytree(
                SCRIPT_ROOT.parent, install_root,
                ignore=shutil.ignore_patterns('__pycache__', 'test', '.venv'),
            )
            guard = install_root / 'scripts' / 'attribution_guard.py'
            completed = subprocess.run(
                [sys.executable, '-I', '-B', str(guard)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)

            (install_root / 'scripts' / '__pycache__').mkdir()
            cached = subprocess.run(
                [sys.executable, '-I', '-B', str(guard)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(cached.returncode, 78, cached.stderr)


if __name__ == '__main__':
    unittest.main()
