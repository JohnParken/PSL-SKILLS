"""Real isolated-CLI tests for editable output and task-file protection."""

from __future__ import annotations
import sys
from pathlib import Path

# Test-only bootstrap: support discovery and direct execution with -I.
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]


import ast
import base64
import binascii
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape


SKILL_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = SKILL_ROOT / "scripts" / "pptx.py"
SVG_NS = "http://www.w3.org/2000/svg"
NAMESPACES = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
}
SIMPLE_SVG = (
    f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720">'
    '<rect x="40" y="40" width="240" height="100" fill="#114477"/>'
    '<text x="60" y="102" font-size="30" fill="#FFFFFF">你好 &amp; Hello</text></svg>'
)


def config(svg: str = SIMPLE_SVG) -> dict:
    return {"schema": "psl.pptx.v1", "title": "检查 <中文> & English", "slides": [{"svg": svg, "notes": "第一行\nSecond line"}]}


def image_png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", binascii.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00\x00\xff\x00")) + chunk(b"IEND", b""))


def parts(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def snapshot(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


class WorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="psl-pptx-test-")
        self.root = Path(self.temporary.name)
        self.environment = {**os.environ, "PATH": "", "PYTHONPATH": str(self.root), "PYTHONNOUSERSITE": "1"}

    def test_create_archives_final_presentation_without_changing_business_status(self):
        self.environment['ROUTER_CONFIG_VARIABLES'] = json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': 'current-pptx'}]})
        process, result = self.invoke('create', '-', 'report.pptx', payload=config())
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(result['archive_status'], 'success', result)
        self.assertIs(result['archive_attempted'], True)
        self.assertEqual(result['final_deliverables'], ['report.pptx'])
        self.assertIs(result['archive_verified'], True)
        self.assertIs(result['cleanup_complete'], True)
        self.assertNotIn('files', result)
        self.assertEqual(result['archive_message'], '归档完成')
        self.assertTrue(result['sha256'])
        self.assertIn('请到云空间查看', result['archive_user_notice'])
        verbose, details = self.invoke('create', '-', 'detailed.pptx', '--verbose', payload=config())
        self.assertEqual(verbose.returncode, 0, verbose.stderr)
        self.assertIs(details['archive_attempted'], True)
        self.assertEqual(details['final_deliverables'], ['detailed.pptx'])
        self.assertIs(details['archive_verified'], True)
        self.assertIs(details['cleanup_complete'], True)
        self.assertEqual(details['archive_message'], '归档完成')
        self.assertTrue(details['files'][0]['archive_verified'])
        self.assertLess(len(process.stdout.encode('utf-8')), len(verbose.stdout.encode('utf-8')))
        self.assertEqual((self.root/'report.pptx').read_bytes(),
                         (self.root/'output/current-pptx/report.pptx').read_bytes())

    def test_create_without_question_id_compacts_only_known_archive_failure(self):
        self.environment.pop("ROUTER_CONFIG_VARIABLES", None)
        process, result = self.invoke("create", "-", "cover.pptx", payload=config())
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertTrue(result["ok"])
        self.assertEqual(result["structural_validation"], "passed")
        self.assertEqual(result["archive_status"], "failed")
        self.assertIs(result["archive_attempted"], True)
        self.assertEqual(result["final_deliverables"], ["cover.pptx"])
        self.assertIs(result["archive_verified"], False)
        self.assertIs(result["cleanup_complete"], True)
        self.assertEqual(result["reason_code"], "current_question_id_unavailable")
        self.assertNotIn("请到云空间查看", result["archive_user_notice"])
        self.assertNotIn("files", result)
        self.assertNotIn("fallback_reason", result)
        self.assertEqual(result["archive_diagnostics"][0]["reason_code"], "missing_router_config")
        self.assertIn("缺少宿主归档配置", result["archive_diagnostics"][0]["message"])
        self.assertLess(len(process.stdout), 600)  # Compact receipt now carries the shared top-level fields.
        self.assertTrue((self.root / "cover.pptx").is_file())
        self.assertFalse((self.root / "output").exists())
        verbose, details = self.invoke("create", "-", "details.pptx", "--verbose", payload=config())
        self.assertEqual(verbose.returncode, 0, verbose.stderr)
        self.assertEqual(details["files"][0]["reason_code"], result["reason_code"])
        self.assertIn("warnings", details)

    def test_requested_disk_readback_finishes_before_archive_attempt(self):
        # Run the instrumented CLI under its required interpreter flags.
        if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
            process = subprocess.run(
                [sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()),
                 f"WorkflowTests.{self._testMethodName}"],
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            return

        import archive_delivery
        from pptx import main
        from pptx_core.runtime import TaskError

        environment = {'ROUTER_CONFIG_VARIABLES': json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': 'readback-order'}]})}
        stdout = io.StringIO()
        stderr = io.StringIO()
        stream = io.TextIOWrapper(io.BytesIO(json.dumps(config()).encode('utf-8')))
        previous = Path.cwd()
        try:
            os.chdir(self.root)
            with patch.dict(os.environ, environment), patch('sys.stdin', stream):
                with patch('pptx_core.runtime._compact_readback',
                           side_effect=TaskError('injected readback failure', 'write_failed')):
                    with patch.object(archive_delivery, 'archive_delivery') as archive:
                        with patch('sys.stdout', stdout), patch('sys.stderr', stderr):
                            code = main(['create', '-', 'readback.pptx', '--readback'])
        finally:
            os.chdir(previous)
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(stdout.getvalue())['error']['code'], 'write_failed')
        archive.assert_not_called()
        self.assertTrue((self.root / 'readback.pptx').is_file())
        self.assertFalse((self.root / 'output' / 'readback-order').exists())

    def test_create_preserves_failed_cleanup_receipt_and_main_file(self):
        from pptx import _write_receipt
        from pptx_core.runtime import create

        (self.root / "deck.json").write_text(json.dumps(config()), encoding="utf-8")
        environment = {'ROUTER_CONFIG_VARIABLES': json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': 'archive-cleanup'}]})}
        real_unlink = os.unlink

        def deny_archive_temporary_unlink(path, *args, **kwargs):
            if Path(path).name.startswith(".archive-"):
                raise PermissionError("simulated archive temporary cleanup failure")
            return real_unlink(path, *args, **kwargs)

        previous = Path.cwd()
        try:
            os.chdir(self.root)
            with patch.dict(os.environ, environment), patch.object(os, "unlink", side_effect=deny_archive_temporary_unlink):
                result = _write_receipt(create("deck.json", "review.pptx"))
        finally:
            os.chdir(previous)
        self.assertEqual(result["archive_status"], "success")
        self.assertIs(result["archive_verified"], True)
        self.assertIs(result["cleanup_complete"], False)
        self.assertEqual(result["temporary_files"], 1)
        (residual,) = result["temporary_residuals"]
        self.assertTrue((self.root / residual).is_file())
        self.assertEqual(result["structural_validation"], "passed")
        self.assertTrue((self.root / "review.pptx").is_file())
        self.assertIn("请到云空间查看", result["archive_user_notice"])
        self.assertEqual((self.root / "output/archive-cleanup/review.pptx").read_bytes(),
                         (self.root / "review.pptx").read_bytes())

    def test_current_question_archive_conflict_keeps_main_file(self):
        """A real conflicting final name in an isolated task never signals archive success."""
        self.environment['ROUTER_CONFIG_VARIABLES'] = json.dumps(
            {'commonParam': [{'name': 'questionId', 'value': 'synthetic-conflict'}]})
        target = self.root / 'output' / 'synthetic-conflict' / 'conflict.pptx'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'preexisting conflicting final artifact')
        process, report = self.invoke('create', '-', 'conflict.pptx', payload=config())
        self.assertEqual(process.returncode, 0, process.stderr)  # Main output state is independent.
        self.assertEqual(report['archive_status'], 'failed')
        self.assertIs(report['archive_attempted'], True)
        self.assertEqual(report['final_deliverables'], ['conflict.pptx'])
        self.assertIs(report['archive_verified'], False)
        self.assertIs(report['cleanup_complete'], True)
        self.assertEqual(report['files'][0]['reason_code'], 'archive_conflict')
        self.assertNotIn('请到云空间查看', report['archive_user_notice'])
        self.assertEqual(report['structural_validation'], 'passed')
        self.assertEqual(hashlib.sha256((self.root / 'conflict.pptx').read_bytes()).hexdigest(), report['sha256'])
        self.assertEqual(target.read_bytes(), b'preexisting conflicting final artifact')
        self.assertEqual(list(target.parent.iterdir()), [target])

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def invoke(
        self, *arguments: str, payload: dict | str | None = None, script: Path = SCRIPT,
        guard_installation: bool = False,
    ) -> tuple[subprocess.CompletedProcess, dict]:
        data = json.dumps(payload, ensure_ascii=False) if isinstance(payload, dict) else payload
        launch = [sys.executable, "-I", "-S", "-B", str(script), *arguments]
        if guard_installation:
            bootstrap = (
                "import os, pathlib, runpy, sys\n"
                "root = pathlib.Path(sys.argv[1]).resolve()\n"
                "def guard(event, args):\n"
                "    if event == 'open' and not isinstance(args[0], int):\n"
                "        path = pathlib.Path(args[0]).resolve()\n"
                "        flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0\n"
                "        writing = flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)\n"
                "        if writing and path.is_relative_to(root):\n"
                "            raise PermissionError('readonly installation: write attempted')\n"
                "    if event in {'os.remove', 'os.rmdir', 'os.mkdir', 'os.rename'}:\n"
                "        if pathlib.Path(args[0]).resolve().is_relative_to(root):\n"
                "            raise PermissionError('readonly installation: mutation attempted')\n"
                "sys.addaudithook(guard)\n"
                "sys.argv = sys.argv[2:]\n"
                "runpy.run_path(sys.argv[0], run_name='__main__')\n"
            )
            launch = [sys.executable, "-I", "-S", "-B", "-c", bootstrap, str(script.parents[1]), str(script), *arguments]
        process = subprocess.run(
            launch, cwd=self.root, input=data, text=True, encoding="utf-8", capture_output=True,
            env=self.environment, timeout=45, check=False,
        )
        self.assertTrue(process.stdout.strip(), process.stderr)
        try:
            result = json.loads(process.stdout)
        except json.JSONDecodeError:
            self.fail(f"stdout was not one JSON document: {process.stdout!r}; stderr={process.stderr!r}")
        self.assertEqual(result["ok"], process.returncode in (0, 3), (process.stdout, process.stderr, process.returncode))
        return process, result

    def assert_failure(self, *arguments: str, payload: dict | str | None = None) -> dict:
        process, result = self.invoke(*arguments, payload=payload)
        self.assertEqual(process.returncode, 2, result)
        self.assertTrue(process.stderr.strip())
        return result

    def test_environment_and_write_probe_leave_no_files(self) -> None:
        process, result = self.invoke("check", "--write-probe")
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result["status"], "environment-ok")
        self.assertEqual(result["write_probe"], "passed")
        self.assertFalse(result["site_packages"])
        self.assertEqual(result["third_party_python_dependencies"], [])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_inspect_nonstandard_png_requires_opt_in_and_reports_partial(self) -> None:
        self.invoke("create", "-", "base.pptx", payload=config())
        members = parts((self.root / "base.pptx").read_bytes())
        content_types = ET.fromstring(members['[Content_Types].xml'])
        ns = 'http://schemas.openxmlformats.org/package/2006/content-types'
        ET.SubElement(content_types, '{' + ns + '}Default', {'Extension': 'png', 'ContentType': 'image/png'})
        members['[Content_Types].xml'] = ET.tostring(content_types, encoding='utf-8', xml_declaration=True)
        members['ppt/media/padded.png'] = image_png() + bytes(46)
        with zipfile.ZipFile(self.root / 'padded.pptx', 'w') as archive:
            for name, payload in members.items():
                archive.writestr(name, payload)
        self.assert_failure('inspect', 'padded.pptx', '--strict')
        self.assert_failure('validate', 'padded.pptx')
        process, result = self.invoke('inspect', 'padded.pptx', '--allow-png-zero-padding')
        self.assertEqual(process.returncode, 3)
        self.assertEqual(result['structural_validation'], 'partial')
        self.assertEqual(result['diagnostics'][0]['bytes'], 46)

    def test_editable_text_notes_and_roundtrip_inspection(self) -> None:
        process, result = self.invoke("create", "-", "deck.pptx", payload=config())
        self.assertEqual(process.returncode, 0, result)
        archive_parts = parts((self.root / "deck.pptx").read_bytes())
        slide = ET.fromstring(archive_parts["ppt/slides/slide1.xml"])
        self.assertEqual([item.text for item in slide.findall(".//a:t", NAMESPACES)], ["你好 & Hello"])
        self.assertEqual(len(slide.findall(".//p:sp", NAMESPACES)), 2)
        self.assertNotIn("ppt/media/", archive_parts)
        self.assertEqual(result["temporary_files"], 0)
        self.assertEqual(result["visual_validation"], "not_run")
        process, inspected = self.invoke("inspect", "deck.pptx")
        self.assertEqual(process.returncode, 0, inspected)
        self.assertEqual(inspected["slide_count"], 1)
        self.assertIn("你好 & Hello", inspected["slides"][0]["text"])
        self.assertEqual(inspected["slides"][0]["notes"], ["第一行", "Second line"])
        self.assertEqual(inspected["title"], "检查 <中文> & English")
        self.assertEqual({path.name for path in self.root.iterdir()}, {"deck.pptx"})

    def test_diagram_deck_roundtrip_with_native_chart_table_and_notice(self):
        from diagram_cases import diagram_slides

        slides = [
            {"layout": "cover", "title": "实施汇报", "meta": "研发团队"},
            *diagram_slides()[:-1],
            {"layout": "chart", "title": "趋势", "chart": {"type": "line", "categories": ["一月", "二月"],
                "series": [{"name": "数量", "values": [14, 18]}]}},
            {"layout": "table", "title": "交付明细", "columns": ["项", "状态"], "rows": [["验收", "完成"]]},
            diagram_slides()[-1],
        ]
        process, result = self.invoke("create", "-", "mixed.pptx", "--ai-notice", "--readback", payload={
            "schema": "psl.pptx.v1", "slides": slides})
        self.assertEqual(process.returncode, 0, result)
        self.assertTrue(result["readback"]["sha256_match"])
        self.assertEqual(result["readback"]["slide_count"], len(slides))
        self.assertEqual(result["ai_notice"]["slide_count"], len(slides))
        process, validation = self.invoke("validate", "mixed.pptx")
        self.assertEqual(process.returncode, 0, validation)
        self.assertEqual(validation["structural_validation"], "passed")
        process, inspected = self.invoke("inspect", "mixed.pptx", "--view", "standard")
        self.assertEqual(process.returncode, 0, inspected)
        self.assertEqual(len(inspected["slides"]), len(slides))
        for source, read, summary in zip(slides, inspected["slides"], result["readback"]["slides"]):
            self.assertEqual(read["objects"], summary["objects"])
            self.assertEqual(len(read["text"]), summary["text_paragraphs"])
            self.assertIn(source["title"], read["text"])
            self.assertEqual(read["text"].count("本内容由AI生成，仅供参考。"), 1)
        package = parts((self.root / "mixed.pptx").read_bytes())
        [chart_path] = [name for name in package if name.startswith("ppt/charts/chart") and name.endswith(".xml")]
        chart = ET.fromstring(package[chart_path])
        self.assertEqual([node.text for node in chart.findall(".//c:numCache/c:pt/c:v", NAMESPACES)], ["14", "18"])
        table = ET.fromstring(package["ppt/slides/slide8.xml"])
        self.assertEqual([n.text for n in table.findall(".//a:tbl//a:t", NAMESPACES)], ["项", "状态", "验收", "完成"])

    def test_distribution_example_keeps_native_chart_table_and_math(self) -> None:
        example = json.loads((SKILL_ROOT / "assets" / "example.json").read_text(encoding="utf-8"))
        process, result = self.invoke("create", "-", "example.pptx", payload=example)
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result["slide_count"], 4)
        archive_parts = parts((self.root / "example.pptx").read_bytes())
        table = ET.fromstring(archive_parts["ppt/slides/slide3.xml"])
        self.assertEqual(len(table.findall(".//a:tbl", NAMESPACES)), 1)
        self.assertIn("原生对象", [node.text for node in table.findall(".//a:t", NAMESPACES)])
        formula = ET.fromstring(archive_parts["ppt/slides/slide4.xml"])
        self.assertGreater(len(formula.findall(".//m:oMath", NAMESPACES)), 0)
        chart_names = [name for name in archive_parts if name.startswith("ppt/charts/chart") and name.endswith(".xml")]
        self.assertEqual(len(chart_names), 1)
        chart = ET.fromstring(archive_parts[chart_names[0]])
        values = [node.text for node in chart.findall(".//c:numCache/c:pt/c:v", NAMESPACES)]
        self.assertEqual(values, ["18", "24", "29", "36", "12", "17", "21", "26"])
        workbook = next(data for name, data in archive_parts.items() if name.endswith(".xlsx"))
        worksheet = ET.fromstring(parts(workbook)["xl/worksheets/sheet1.xml"])
        self.assertEqual([node.text for node in worksheet.findall(".//s:v", NAMESPACES)], values[0:1] + values[4:5]
                         + values[1:2] + values[5:6] + values[2:3] + values[6:7] + values[3:4] + values[7:8])

    def test_declared_chart_types_have_editable_series_and_workbooks(self) -> None:
        slides = []
        for kind in ("column", "bar", "line", "area", "pie", "doughnut", "scatter"):
            payload = {"type": kind, "x": 80, "y": 100, "width": 1000, "height": 500,
                       "categories": ["A", "B"], "series": [{"name": "Series", "values": [3, 8]}]}
            if kind == "scatter":
                payload = {"type": kind, "x": 80, "y": 100, "width": 1000, "height": 500,
                           "series": [{"name": "Series", "x": [1, 2], "y": [3, 8]}]}
            svg = (f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><g data-pptx-replace-with="chart" '
                   f'data-pptx-native-authority="json"><metadata type="application/json">{escape(json.dumps(payload))}</metadata></g></svg>')
            slides.append({"svg": svg})
        process, result = self.invoke("create", "-", "charts.pptx", payload={"schema": "psl.pptx.v1", "slides": slides})
        self.assertEqual(process.returncode, 0, result)
        archive_parts = parts((self.root / "charts.pptx").read_bytes())
        self.assertEqual(len([name for name in archive_parts if name.endswith(".xlsx")]), 7)
        tags = set()
        for name, data in archive_parts.items():
            if name.startswith("ppt/charts/chart") and name.endswith(".xml"):
                chart = ET.fromstring(data)
                tags.update(child.tag.rsplit("}", 1)[-1] for child in chart.findall(".//c:plotArea/*", NAMESPACES))
        self.assertTrue({"barChart", "lineChart", "areaChart", "pieChart", "doughnutChart", "scatterChart"}.issubset(tags))

    def test_image_resolution_uses_task_cwd_and_preserves_original_bytes(self) -> None:
        (self.root / "slides").mkdir()
        image = image_png()
        (self.root / "picture.png").write_bytes(image)
        svg = (f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720">'
               '<image x="20" y="30" width="100" height="100" preserveAspectRatio="xMidYMid slice" href="picture.png"/></svg>')
        (self.root / "slides" / "input.svg").write_text(svg, encoding="utf-8")
        before = snapshot(self.root)
        payload = {"schema": "psl.pptx.v1", "slides": [{"svg_path": "slides/input.svg"}]}
        process, result = self.invoke("create", "-", "images.pptx", payload=payload)
        self.assertEqual(process.returncode, 0, result)
        archive_parts = parts((self.root / "images.pptx").read_bytes())
        self.assertEqual([data for name, data in archive_parts.items() if name.startswith("ppt/media/")], [image])
        slide = ET.fromstring(archive_parts["ppt/slides/slide1.xml"])
        crop = slide.find(".//a:srcRect", NAMESPACES)
        self.assertEqual((crop.get("l"), crop.get("r")), ("25000", "25000"))
        for name, digest in before.items():
            self.assertEqual(snapshot(self.root)[name], digest)

    def test_image_data_uri_and_same_document_use(self) -> None:
        encoded = base64.b64encode(image_png()).decode("ascii")
        svg = (f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><defs>'
               '<g id="item"><circle cx="40" cy="40" r="25" fill="#FF0000"/></g></defs>'
               '<use href="#item" x="100" y="100"/>'
               f'<image href="data:image/png;base64,{encoded}" x="300" y="100" width="200" height="100"/></svg>')
        process, result = self.invoke("create", "-", "reuse.pptx", payload=config(svg))
        self.assertEqual(process.returncode, 0, result)

    def test_existing_output_and_inputs_are_unchanged(self) -> None:
        original = b"user file must survive\x00"
        (self.root / "keep.pptx").write_bytes(original)
        result = self.assert_failure("create", "-", "keep.pptx", payload=config())
        self.assertEqual(result["error"]["code"], "output_exists")
        self.assertEqual((self.root / "keep.pptx").read_bytes(), original)

    def test_path_escape_absolute_and_symlinks_are_refused(self) -> None:
        for output in ("../escape.pptx", str(self.root / "absolute.pptx"), "C:\\escape.pptx"):
            with self.subTest(output=output):
                self.assert_failure("create", "-", output, payload=config())
        (self.root / "input.json").write_text(json.dumps(config()), encoding="utf-8")
        (self.root / "alias.json").symlink_to(self.root / "input.json")
        result = self.assert_failure("create", "alias.json", "out.pptx")
        self.assertEqual(result["error"]["code"], "task_boundary")
        self.assertFalse((self.root / "out.pptx").exists())

    def test_archive_check_uses_root_and_cleans_probe(self) -> None:
        process = subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(SKILL_ROOT / "scripts/archive_delivery.py"), "--check"],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8", env=self.environment, check=False,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout)["status"], "environment-ok")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_archive_check_preserves_replaced_probe(self) -> None:
        import archive_delivery
        real_digest = archive_delivery._archive_digest
        replaced = []

        def replace_before_cleanup(path):
            digest = real_digest(path)
            if str(path).endswith(".link"):
                path.unlink()
                path.write_bytes(b"other task")
                replaced.append(path)
            return digest

        previous = Path.cwd()
        try:
            os.chdir(self.root)
            with patch.object(archive_delivery, "_archive_digest", side_effect=replace_before_cleanup):
                with self.assertRaisesRegex(RuntimeError, "cleanup incomplete"):
                    archive_delivery.environment_check()
        finally:
            os.chdir(previous)
        self.assertEqual((self.root / replaced[0]).read_bytes(), b"other task")
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_archive_declared_temporary_collision_preserves_existing_file(self) -> None:
        from artifact_files import _copy_main_to_archive
        from output_location import OutputLocation
        source = self.root / "final.pptx"
        source.write_bytes(b"final")
        collision = self.root / (".archive-" + "a" * 32 + ".tmp")
        collision.write_bytes(b"other task")
        location = OutputLocation(output_dir=Path("output/job"), used_fallback=False, fallback_reason=None)
        with patch("artifact_files.secrets.token_hex", return_value="a" * 32):
            with self.assertRaises(FileExistsError):
                _copy_main_to_archive(self.root, Path("final.pptx"), location, "final.pptx", source, [])
        self.assertEqual(collision.read_bytes(), b"other task")
        self.assertEqual(source.read_bytes(), b"final")
        self.assertEqual(list((self.root / "output/job").iterdir()), [])

    def test_archive_failure_cleans_only_root_temporary(self) -> None:
        from artifact_files import _copy_main_to_archive
        from output_location import OutputLocation
        source = self.root / "final.pptx"
        source.write_bytes(b"final")
        unrelated = self.root / "keep.tmp"
        unrelated.write_bytes(b"keep")
        location = OutputLocation(output_dir=Path("output/job"), used_fallback=False, fallback_reason=None)
        with patch("artifact_files.shutil.copyfileobj", side_effect=OSError("copy failed")):
            with self.assertRaises(OSError):
                _copy_main_to_archive(self.root, Path("final.pptx"), location, "final.pptx", source, [])
        self.assertEqual(source.read_bytes(), b"final")
        self.assertEqual(unrelated.read_bytes(), b"keep")
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["final.pptx", "keep.tmp", "output"])
        self.assertEqual(list((self.root / "output/job").iterdir()), [])

    def test_archive_temporary_identity_change_is_retained(self) -> None:
        from artifact_files import ArchiveCleanupError, _copy_main_to_archive
        from output_location import OutputLocation
        import artifact_files
        source = self.root / "final.pptx"
        source.write_bytes(b"final")
        location = OutputLocation(output_dir=Path("output/job"), used_fallback=False, fallback_reason=None)
        real_link = os.link

        def replace_after_link(src, dst, **kwargs):
            real_link(src, dst, **kwargs)
            os.unlink(src)
            Path(src).write_bytes(b"replacement")

        with patch.object(artifact_files.os, "link", side_effect=replace_after_link):
            with self.assertRaises(ArchiveCleanupError) as caught:
                _copy_main_to_archive(self.root, Path("final.pptx"), location, "final.pptx", source, [])
        residual = self.root / caught.exception.temporary_residuals[0]
        self.assertEqual(residual.parent, self.root)
        self.assertEqual(residual.read_bytes(), b"replacement")
        self.assertEqual(source.read_bytes(), b"final")
        self.assertEqual((self.root / "output/job/final.pptx").read_bytes(), b"final")

    def test_paths_with_spaces_and_chinese_preserve_input(self) -> None:
        source = self.root / "输入 配置.json"
        source.write_text(json.dumps(config(), ensure_ascii=False), encoding="utf-8")
        original = source.read_bytes()
        process, result = self.invoke("create", source.name, "报告 成品.pptx")
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(source.read_bytes(), original)
        process, inspected = self.invoke("inspect", "报告 成品.pptx")
        self.assertEqual(process.returncode, 0, inspected)
        self.assertEqual(inspected["title"], "检查 <中文> & English")
        self.assertEqual(self.assert_failure("inspect", "缺失 文件.pptx")["error"]["code"], "input_missing")
        self.assertEqual(self.assert_failure("create", source.name, "报告 成品.pptx")["error"]["code"], "output_exists")
        self.assertEqual(source.read_bytes(), original)

    def test_output_requires_raw_bare_filename_for_cli_and_api(self) -> None:
        from pptx_core.runtime import TaskError, create
        (self.root / "nested").mkdir()
        (self.root / "nested" / "input.json").write_text(json.dumps(config()), encoding="utf-8")
        invalid = ("./out.pptx", "nested/out.pptx", "nested//out.pptx", "nested/../out.pptx",
                   "../out.pptx", str(self.root / "out.pptx"), "C:out.pptx", "C:/out.pptx", "nested\\out.pptx")
        for name in invalid:
            with self.subTest(name=name):
                failure = self.assert_failure("create", "-", name, payload=config())
                self.assertEqual(failure["error"]["code"], "task_boundary")
                with patch("pptx_core.runtime.load_deck") as loader, self.assertRaises(TaskError):
                    create("-", name)
                loader.assert_not_called()
        process, result = self.invoke("create", "./nested/input.json", "中文报告.pptx")
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result["output"], "中文报告.pptx")
        self.assertTrue((self.root / "中文报告.pptx").is_file())
        for alias in ("hard.pptx", "soft.pptx"):
            path = self.root / alias
            if alias.startswith("hard"):
                os.link(self.root / "nested/input.json", path)
            else:
                path.symlink_to(self.root / "nested/input.json")
            self.assert_failure("create", "-", alias, payload=config())
        self.assertEqual(json.loads((self.root / "nested/input.json").read_text()), config())

    def test_unsupported_input_fails_without_partial_artifact(self) -> None:
        cases = [
            f'<?xml-stylesheet type="text/css" href="https://example.com/style.css"?><svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"/>',
            f'<!DOCTYPE svg [<!ENTITY x "wrong">]><svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><text>&x;</text></svg>',
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><script>alert(1)</script></svg>',
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><image href="https://example.com/a.png"/></svg>',
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><use href="other.svg#shape"/></svg>',
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><use data-icon="library/icon"/></svg>',
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><rect width="100" height="100" filter="url(#blur)"/></svg>',
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 640 480"/>',
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><g data-pptx-native-ref="r0"/></svg>',
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><rect width="100" height="100" style="mix-blend-mode:multiply"/></svg>',
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><rect width="100" height="100" paint-order="stroke fill"/></svg>',
        ]
        for svg in cases:
            with self.subTest(svg=svg):
                self.assert_failure("create", "-", "failed.pptx", payload=config(svg))
                self.assertFalse((self.root / "failed.pptx").exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_json_errors_and_missing_arguments_keep_json_and_exit_code(self) -> None:
        for payload in ('{"schema":"psl.pptx.v1","schema":"duplicate"}', '{"width":NaN}', '{"width":1e999}', '[]', 'bad json'):
            with self.subTest(payload=payload):
                self.assert_failure("create", "-", "failed.pptx", payload=payload)
        invalid = config()
        invalid["text_flow"] = []
        self.assert_failure("create", "-", "failed.pptx", payload=invalid)
        self.assert_failure("create")
        self.assertFalse((self.root / "failed.pptx").exists())

    def test_native_data_ambiguity_and_expansion_are_rejected_before_conversion(self) -> None:
        table = {"schema": "ppt-master.semantic-table.v2", "x": 10, "y": 10, "width": 800, "height": 500,
                 "rows": [["Chosen first"]]}
        huge_grid = {**table, "rows": [["cell"] * 1000] + [[] for _ in range(999)]}
        chart = {"chart_type": "waterfall", "categories": ["A"], "series": [{"name": "Series", "values": [1]}]}
        chart_points = {"type": "column", "categories": ["A"] * 2001, "series": [{"name": "Series", "values": [1] * 2001}]}
        bodies = [
            '<g data-pptx-replace-with="table" data-pptx-native-authority="json" '
            f'data-pptx-json="{escape(json.dumps(table), {chr(34): "&quot;"})}">'
            f'<metadata type="application/json">{escape(json.dumps(table))}</metadata></g>',
            f'<g data-pptx-replace-with="table"><metadata type="application/json">{escape(json.dumps(table))}</metadata></g>',
            '<g data-pptx-replace-with="table" data-pptx-native-authority="json">'
            f'<metadata type="application/json">{escape(json.dumps(huge_grid))}</metadata></g>',
        ]
        for payload in (chart, chart_points):
            bodies.append('<g data-pptx-replace-with="chart" data-pptx-native-authority="json">'
                          f'<metadata type="application/json">{escape(json.dumps(payload))}</metadata></g>')
        for body in bodies:
            with self.subTest(body=body[:100]):
                svg = f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720">{body}</svg>'
                self.assert_failure("create", "-", "ambiguous.pptx", payload=config(svg))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_readonly_installation_and_environment_shadowing(self) -> None:
        installation = self.root / "installed"
        shutil.copytree(SKILL_ROOT, installation, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        before = snapshot(installation)
        # An empty PATH and -I -S exclude executable fallbacks, PYTHONPATH and
        # task-directory module shadowing; readonly mode also checks invariance.
        (self.root / "sitecustomize.py").write_text('raise RuntimeError("must not load")', encoding="utf-8")
        (self.root / "json.py").write_text('raise RuntimeError("must not load")', encoding="utf-8")
        for path in installation.rglob("*"):
            path.chmod(0o555 if path.is_dir() else 0o444)
        installation.chmod(0o555)
        try:
            process, result = self.invoke(
                "create", "-", "readonly.pptx", payload=config(), script=installation / "scripts" / "pptx.py",
                guard_installation=True,
            )
            self.assertEqual(process.returncode, 0, result)
            for name in ("./bad.pptx", "installed/bad.pptx", "C:bad.pptx"):
                rejected, failure = self.invoke("create", "-", name, payload=config(),
                                                script=installation / "scripts" / "pptx.py", guard_installation=True)
                self.assertEqual(rejected.returncode, 2, failure)
                self.assertEqual(failure["error"]["code"], "task_boundary")
            self.assertEqual(snapshot(installation), before)
            self.assertFalse(list(installation.rglob("__pycache__")))
        finally:
            installation.chmod(0o755)
            for path in installation.rglob("*"):
                path.chmod(0o755 if path.is_dir() else 0o644)

    def test_concurrent_unique_outputs_and_collision(self) -> None:
        with ThreadPoolExecutor(max_workers=3) as executor:
            futures = [executor.submit(self.invoke, "create", "-", f"parallel-{index}.pptx", payload=config()) for index in range(3)]
            outputs = [future.result() for future in futures]
        self.assertTrue(all(process.returncode == 0 for process, _result in outputs), outputs)
        self.assertEqual(len({result["sha256"] for _process, result in outputs}), 1)
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(self.invoke, "create", "-", "collision.pptx", payload=config()) for _ in range(2)]
            results = [future.result() for future in futures]
        self.assertEqual(sorted(process.returncode for process, _result in results), [0, 2])
        process, result = self.invoke("validate", "collision.pptx")
        self.assertEqual(process.returncode, 0, result)

    def test_runtime_source_imports_only_stdlib_or_distributed_modules(self) -> None:
        scripts = SKILL_ROOT / "scripts"
        roots = {path.stem for path in scripts.iterdir() if path.name != "test"} | {path.stem for path in (scripts / "_engine").iterdir()}
        violations = []
        for path in scripts.rglob("*.py"):
            if path.is_relative_to(scripts / "test"):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    modules = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    modules = [(node.module or "").split(".")[0]]
                else:
                    continue
                violations.extend(f"{path.name}:{name}" for name in modules if name not in sys.stdlib_module_names and name not in roots)
        self.assertEqual(violations, [])

    def test_create_dry_run_validates_in_memory_without_writing_or_archiving(self) -> None:
        self.environment["ROUTER_CONFIG_VARIABLES"] = json.dumps(
            {"commonParam": [{"name": "questionId", "value": "dry-run-pptx"}]}
        )
        process, result = self.invoke("create", "-", "preview.pptx", "--dry-run", payload=config())
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertTrue(result["dry_run"])
        self.assertFalse(result["written"])
        self.assertEqual(result["output"], "preview.pptx")
        self.assertEqual(result["structural_validation"], "passed")
        self.assertEqual(result["slide_count"], 1)
        self.assertTrue(result["sha256"])
        self.assertEqual(list(self.root.iterdir()), [])
        (self.root / "taken.pptx").write_bytes(b"existing")
        self.assertEqual(self.assert_failure("create", "-", "taken.pptx", "--dry-run", payload=config())["error"]["code"], "output_exists")
        self.assertEqual(self.assert_failure("create", "-", "./bad.pptx", "--dry-run", payload=config())["error"]["code"], "task_boundary")

    def test_multislide_validation_reports_all_slide_errors_with_locations(self) -> None:
        deck = {
            "schema": "psl.pptx.v1",
            "slides": [
                {"svg": f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><text x="10" y="30">A & B</text></svg>'},
                {"svg": f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><text x="10" y="30" style="white-space:pre">OK</text></svg>'},
                {"svg": f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><text x="10" y="30">OK</text></svg>', "notes": "bad\x0bnote"},
                {"svg": SIMPLE_SVG},
            ],
        }
        failure = self.assert_failure("create", "-", "multi-bad.pptx", payload=deck)
        message = failure["error"]["message"]
        self.assertEqual(failure["error"]["code"], "invalid_input")
        for fragment in ("Slide 1:", "line 1", "column", "Slide 2:", "white-space", "Slide 3 notes", "U+000B"):
            self.assertIn(fragment, message)
        self.assertNotIn("Slide 4", message)
        limit_deck = {
            "schema": "psl.pptx.v1",
            "slides": [
                {"svg": f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><text x="10" y="30" style="white-space:pre">OK</text></svg>'},
                {"svg_path": "../escape.svg"},
            ],
        }
        limit_failure = self.assert_failure("create", "-", "limit.pptx", payload=limit_deck)
        self.assertEqual(limit_failure["error"]["code"], "task_boundary")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_read_doc_special_chars_via_escaped_json_roundtrip(self) -> None:
        import re
        clean = lambda text: re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text)
        raw_items = ["研发 & 增长 <Q1> \"核心\" '指标'\x0b补充", "利润率 > 12% & 同比 +3%\x0c附注"]
        slides = []
        for item in raw_items:
            safe = escape(clean(item))
            svg = f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720"><text x="80" y="100" font-size="30">{safe}</text></svg>'
            slides.append({"svg": svg, "notes": clean(item)})
        process, created = self.invoke("create", "-", "escaped.pptx", payload={"schema": "psl.pptx.v1", "title": clean("汇总 & <汇报>"), "slides": slides})
        self.assertEqual(process.returncode, 0, created)
        process, inspected = self.invoke("inspect", "escaped.pptx")
        self.assertEqual(process.returncode, 0, inspected)
        self.assertEqual(inspected["slide_count"], 2)
        self.assertEqual(inspected["slides"][0]["text"], ["研发 & 增长 <Q1> \"核心\" '指标' 补充"])
        self.assertEqual(inspected["slides"][1]["notes"], ["利润率 > 12% & 同比 +3% 附注"])

    def test_explicit_output_collision_is_rejected_same_and_cross_turn(self) -> None:
        self.environment["ROUTER_CONFIG_VARIABLES"] = json.dumps(
            {"commonParam": [{"name": "questionId", "value": "pptx-q1"}]}
        )
        first_svg = (
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720">'
            '<text x="80" y="100" font-size="30">第1版</text></svg>'
        )
        process, result = self.invoke("create", "-", "deck.pptx", "--verbose", payload=config(first_svg))
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result["archive_status"], "success")
        self.assertIs(result["archive_verified"], True)
        self.assertIs(result["cleanup_complete"], True)
        self.assertEqual(result["files"][0]["reason_code"], "copy_verified")
        main_bytes = (self.root / "deck.pptx").read_bytes()
        arch_bytes = (self.root / "output/pptx-q1/deck.pptx").read_bytes()
        self.assertEqual(main_bytes, arch_bytes)
        self.assertEqual([p.name for p in (self.root / "output/pptx-q1").iterdir()], ["deck.pptx"])
        process, inspected = self.invoke("inspect", "deck.pptx")
        self.assertEqual(process.returncode, 0, inspected)
        self.assertEqual(inspected["slides"][0]["text"], ["第1版"])

        second_svg = (
            f'<svg xmlns="{SVG_NS}" viewBox="0 0 1280 720">'
            '<text x="80" y="100" font-size="30">第2版</text></svg>'
        )
        repeated = self.assert_failure("create", "-", "deck.pptx", payload=config(second_svg))
        self.assertEqual(repeated["error"]["code"], "output_exists")
        self.assertEqual((self.root / "deck.pptx").read_bytes(), main_bytes)
        self.assertEqual((self.root / "output/pptx-q1/deck.pptx").read_bytes(), arch_bytes)

        process, created = self.invoke("create", "-", "deck-v2.pptx", payload=config(second_svg))
        self.assertEqual(process.returncode, 0, created)
        self.assertEqual(created["archive_status"], "success")
        self.assertIs(created["archive_verified"], True)
        self.assertEqual((self.root / "deck-v2.pptx").read_bytes(),
                         (self.root / "output/pptx-q1/deck-v2.pptx").read_bytes())
        self.assertEqual((self.root / "deck.pptx").read_bytes(), main_bytes)
        self.assertEqual((self.root / "output/pptx-q1/deck.pptx").read_bytes(), arch_bytes)

        # Cross-turn reuse of the explicitly occupied name also refuses overwrite.
        self.environment["ROUTER_CONFIG_VARIABLES"] = json.dumps(
            {"commonParam": [{"name": "questionId", "value": "pptx-q2"}]}
        )
        cross_turn = self.assert_failure("create", "-", "deck.pptx", payload=config())
        self.assertEqual(cross_turn["error"]["code"], "output_exists")
        self.assertEqual((self.root / "deck.pptx").read_bytes(), main_bytes)


if __name__ == "__main__":
    unittest.main()
