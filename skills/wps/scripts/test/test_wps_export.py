#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Comprehensive unit tests for wps-export script functions, RTF engine, and CLI commands."""
import contextlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock
import sys
from pathlib import Path

# Test-only bootstrap: support discovery and direct execution with -I.
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from test_task_cli_support import task_api



import export_wps
import wps_rtf_builder
import docx_to_wps_rtf


def create_mock_cfb_with_word_document(sector_shift=9, w_ident=0xA5EC, n_fib=0x00C1):
    """Valid synthetic CFB/FIB/piece table, independent of the export inspector."""
    from test_wps import document, replace_word, synthetic_cfb
    streams = replace_word(document(), 0, w_ident, 2)
    streams = replace_word(streams, 2, n_fib, 2)
    return synthetic_cfb({name[0]: data for name, data in streams.items()}, major=3 if sector_shift == 9 else 4)


def _allow_exec_if_noexec(path):
    """Allow executable check in tempfs mounted with noexec while still testing os.path.isfile."""
    if os.access(path, os.X_OK):
        return contextlib.nullcontext()
    return patch(
        "export_wps.os.access",
        side_effect=lambda p, m: bool(os.path.exists(p) and os.path.samefile(p, path)),
    )


class TestWpsExport(unittest.TestCase):

    def test_find_soffice_custom(self):
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(b"#!/bin/sh\necho 1.0\n")
            custom_path = tf.name
        os.chmod(custom_path, 0o755)
        try:
            with _allow_exec_if_noexec(custom_path):
                found = export_wps.find_soffice(custom_path)
            self.assertEqual(found, str(Path(custom_path).resolve()))
            with patch("export_wps.os.access", return_value=False):
                self.assertIsNone(export_wps.find_soffice(custom_path))
        finally:
            os.remove(custom_path)

    def test_find_soffice_env(self):
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(b"#!/bin/sh\necho 1.0\n")
            env_path = tf.name
        os.chmod(env_path, 0o755)
        try:
            with patch.dict(os.environ, {"SOFFICE_PATH": env_path, "LIBREOFFICE_PATH": ""}):
                with _allow_exec_if_noexec(env_path):
                    found = export_wps.find_soffice()
                self.assertEqual(found, str(Path(env_path).resolve()))
                with patch("export_wps.os.access", return_value=False):
                    self.assertIsNone(export_wps.find_soffice())
        finally:
            os.remove(env_path)

    def test_find_soffice_override_beats_system_and_does_not_fallback(self):
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(b"#!/bin/sh\necho custom\n")
            custom_path = tf.name
        os.chmod(custom_path, 0o755)
        try:
            with patch("export_wps.shutil.which", return_value="/usr/bin/soffice"), patch(
                "export_wps.os.path.isfile",
                side_effect=lambda p: str(p) in (custom_path, "/usr/lib/libreoffice/program/soffice", "/usr/bin/soffice"),
            ), patch(
                "export_wps.os.access",
                side_effect=lambda p, m: str(p) in (custom_path, "/usr/lib/libreoffice/program/soffice", "/usr/bin/soffice"),
            ):
                self.assertEqual(export_wps.find_soffice(custom_path), str(Path(custom_path).resolve()))
                with patch.dict(os.environ, {"SOFFICE_PATH": custom_path}):
                    self.assertEqual(export_wps.find_soffice(), str(Path(custom_path).resolve()))
                self.assertIsNone(export_wps.find_soffice("/nonexistent/custom/soffice"))
                with patch.dict(os.environ, {"SOFFICE_PATH": "/nonexistent/env/soffice"}):
                    self.assertIsNone(export_wps.find_soffice())
        finally:
            os.remove(custom_path)

    def test_compact_conversion_issues_groups_and_caps_samples(self):
        issues = [
            {"code": "source_format_not_mapped", "path": f"/document/p[{i}]", "property": "keepNext"}
            for i in range(15)
        ] + [
            {"code": "nested_table_flattened_in_rtf"},
            {"code": "source_format_diagnostics_truncated", "total": 20, "omitted": 4},
        ]
        sampled, summary, omitted = export_wps._compact_conversion_issues(issues)
        self.assertEqual(len(sampled), 12)
        self.assertEqual(omitted, 8)
        self.assertEqual({item["code"] for item in sampled}, {"source_format_not_mapped", "nested_table_flattened_in_rtf"})
        self.assertEqual(summary[0], {"code": "source_format_not_mapped", "count": 15, "part": "document", "property": "keepNext"})
        self.assertEqual(summary[1], {"code": "nested_table_flattened_in_rtf", "count": 1})

    @patch('export_wps.find_soffice', return_value=None)
    def test_check_environment(self, _find_soffice):
        res = export_wps.check_environment()
        self.assertIn("status", res)
        self.assertEqual(res["status"], "environment-ok")
        self.assertIn("python_ok", res)
        self.assertTrue(res["python_ok"])
        self.assertIn("backends_available", res)
        self.assertIn("rtf", res["backends_available"])

    def test_inspect_missing_file(self):
        res = export_wps.inspect_wps_structure("/nonexistent/file.wps")
        self.assertFalse(res["valid"])
        self.assertIn("No such file", res["error"])

    def test_inspect_truncated_file(self):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wps") as tf:
            tf.write(b"short")
            tmp_name = tf.name
        try:
            res = export_wps.inspect_wps_structure(tmp_name)
            self.assertFalse(res["valid"])
            self.assertEqual(res["container"], "unknown")
        finally:
            os.remove(tmp_name)

    def test_inspect_zip_signature(self):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wps") as tf:
            tf.write(b"PK\x03\x04" + b"\x00" * 600)
            tmp_name = tf.name
        try:
            res = export_wps.inspect_wps_structure(tmp_name)
            self.assertFalse(res["valid"])
            self.assertEqual(res["container"], "zip")
        finally:
            os.remove(tmp_name)

    def test_inspect_invalid_signature(self):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wps") as tf:
            tf.write(b"\x00" * 600)
            tmp_name = tf.name
        try:
            res = export_wps.inspect_wps_structure(tmp_name)
            self.assertFalse(res["valid"])
            self.assertEqual(res["container"], "unknown")
        finally:
            os.remove(tmp_name)

    def test_inspect_valid_mock_cfb(self):
        mock_data = create_mock_cfb_with_word_document(sector_shift=9, w_ident=0xA5EC, n_fib=0x00C1)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wps") as tf:
            tf.write(mock_data)
            tmp_name = tf.name
        try:
            res = export_wps.inspect_wps_structure(tmp_name)
            self.assertTrue(res["valid"])
            self.assertEqual(res["format"], "MS-DOC / WPS Binary CFB")
            self.assertEqual(res["word_document"]["fib"]["wIdent"], "0xa5ec")
            self.assertEqual(res["word_document"]["fib"]["nFib"], "0xc1")
            self.assertEqual(res["word_document"]["fib"]["version_name"], "Word 97")
        finally:
            os.remove(tmp_name)

    def test_inspect_invalid_wident(self):
        mock_data = create_mock_cfb_with_word_document(sector_shift=9, w_ident=0x1234, n_fib=0x00C1)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wps") as tf:
            tf.write(mock_data)
            tmp_name = tf.name
        try:
            res = export_wps.inspect_wps_structure(tmp_name)
            self.assertFalse(res["valid"])
            self.assertIn("signature", res["error"].lower())
        finally:
            os.remove(tmp_name)

    def test_inspect_valid_rtf(self):
        doc = wps_rtf_builder.RtfDocument()
        doc.add_title("测试标题")
        doc.add_body_paragraph("这是正文测试段落。")
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wps") as tf:
            os.unlink(tf.name)
            task_api(doc.save, tf.name)
            tmp_name = tf.name
        try:
            res = export_wps.inspect_wps_structure(tmp_name)
            self.assertTrue(res["valid"])
            self.assertEqual(res["format"], "RTF-stream WPS Compatible Document")
            self.assertTrue(res["has_font_table"])
        finally:
            os.remove(tmp_name)

    @patch("export_wps.find_soffice")
    @patch("subprocess.run")
    def test_convert_docx_to_wps_libreoffice_success(self, mock_run, mock_find):
        mock_find.return_value = "/usr/bin/soffice"

        with tempfile.TemporaryDirectory() as td:
            in_docx = (Path(td) / "sample.docx").resolve()
            from test_wps_ooxml import package
            in_docx.write_bytes(package("<w:p><w:r><w:t>Hello 中文</w:t></w:r></w:p><w:p><w:r><w:t>第二段</w:t></w:r></w:p>"))
            out_wps = (Path(td) / "sample.wps").resolve()

            def side_effect(*args, **kwargs):
                mock_data = create_mock_cfb_with_word_document()
                command = args[0]
                private = Path(command[command.index("--outdir") + 1])
                (private / "sample.doc").write_bytes(mock_data)
                m = MagicMock()
                m.returncode = 0
                m.stdout = "Converted successfully"
                m.stderr = ""
                return m

            mock_run.side_effect = side_effect

            res = task_api(export_wps.convert_docx_to_wps, str(in_docx), backend="libreoffice")
            self.assertEqual(res["status"], "success")
            self.assertEqual(res["backend"], "libreoffice")
            self.assertTrue(res["structure_check"]["valid"])
            self.assertEqual(res["output_file"], str(out_wps))

    @patch("export_wps.find_soffice")
    def test_convert_docx_missing_soffice(self, mock_find):
        mock_find.return_value = None
        with tempfile.NamedTemporaryFile(suffix=".docx") as tf:
            res = task_api(export_wps.convert_docx_to_wps, tf.name, backend="libreoffice")
            self.assertEqual(res["status"], "missing-dependency")

    def test_convert_docx_rtf_backend_real_sample(self):
        sample_path = Path("tests/fixtures/docx/01_基础打开_中文字体与样式.docx")
        if not sample_path.is_file():
            self.skipTest("Sample docx not found")

        with tempfile.TemporaryDirectory() as td:
            out_wps = (Path(td) / "result.wps").resolve()
            res = task_api(export_wps.convert_docx_to_wps, str(sample_path), output_path=str(out_wps), backend="rtf")
            self.assertEqual(res["status"], "partial")
            unmapped = {issue.get('property') for issue in res['conversion_issues'] if issue['code'] == 'source_format_not_mapped'}
            self.assertTrue({'keepNext', 'numPr', 'szCs'} <= unmapped)
            self.assertEqual(res['source_format_mapping']['status'], 'detected_omissions')
            self.assertEqual(res["backend"], "rtf")
            self.assertTrue(out_wps.is_file())
            self.assertGreater(out_wps.stat().st_size, 500)

            # Inspect structure
            ins = export_wps.inspect_wps_structure(str(out_wps))
            self.assertTrue(ins["valid"])
            self.assertEqual(ins["format"], "RTF-stream WPS Compatible Document")

            # Verify readback
            rb = export_wps.verify_readback(str(out_wps))
            self.assertEqual(rb["status"], "readback-ok")
            self.assertGreater(rb["paragraph_count"], 5)

    @patch('export_wps.find_soffice', return_value=None)
    def test_convert_docx_complex_table_sample(self, _find_soffice):
        sample_path = Path("tests/fixtures/docx/03_复杂表格_跨行跨列合并.docx")
        if not sample_path.is_file():
            self.skipTest("Sample table docx not found")

        with tempfile.TemporaryDirectory() as td:
            out_wps = (Path(td) / "table_result.wps").resolve()
            res = task_api(export_wps.convert_docx_to_wps, str(sample_path), output_path=str(out_wps), backend="auto")
            self.assertEqual(res["status"], "partial")
            self.assertFalse(res["fallback_used"])
            self.assertFalse(res["binary_doc"])
            self.assertTrue(out_wps.is_file())

            # Read back text
            rb = export_wps.verify_readback(str(out_wps))
            self.assertEqual(rb["status"], "readback-partial")
            self.assertEqual(rb["returncode"], 3)
            self.assertIn("rtf_merge_geometry_not_reconstructed", [item["code"] for item in rb["issues"]])

    def test_rtf_builder_escaping(self):
        text = "Hello {World} \\ 汉字测试 123"
        escaped = wps_rtf_builder.escape_rtf_text(text)
        self.assertIn("\\{World\\}", escaped)
        self.assertIn("\\\\", escaped)
        self.assertIn("\\u27721?", escaped)

    def test_verify_readback_missing_file(self):
        res = export_wps.verify_readback("/nonexistent/test.wps")
        self.assertEqual(res["status"], "error")

    @patch("export_wps.find_soffice")
    @patch("subprocess.run")
    def test_convert_docx_to_wps_libreoffice_storage_end_start(self, mock_run, mock_find):
        mock_find.return_value = "/usr/bin/soffice"
        from test_wps import document, replace_word
        from test_wps_cfb import synthetic_cfb, FREE, END
        import struct

        streams = replace_word(document(), 0, 0xA5EC, 2)
        streams = replace_word(streams, 2, 0x00C1, 2)
        payload = {name[0]: data for name, data in streams.items()}
        payload["ObjectPool"] = b""
        payload["Equation Native"] = b"eq"
        cfb = bytearray(synthetic_cfb(payload, major=3))
        # Entry 0 is Root; find ObjectPool entry and set kind=1 (storage), start=END, size=0, child=Equation Native
        dir_start = struct.unpack_from("<I", cfb, 48)[0]
        dir_off = (dir_start + 1) * 512
        pool_idx = None
        eq_idx = None
        for idx in range(16):
            blk = cfb[dir_off + idx * 128 : dir_off + (idx + 1) * 128]
            if blk[66] == 0:
                continue
            nlen = struct.unpack_from("<H", blk, 64)[0]
            name = blk[: nlen - 2].decode("utf-16le")
            if name == "ObjectPool":
                pool_idx = idx
            elif name == "Equation Native":
                eq_idx = idx
        self.assertIsNotNone(pool_idx)
        self.assertIsNotNone(eq_idx)
        # Rewire ObjectPool as storage containing Equation Native, and unlink Equation Native from root siblings
        prev_off = dir_off + (pool_idx - 1) * 128
        pool_off = dir_off + pool_idx * 128
        eq_off = dir_off + eq_idx * 128
        eq_right = struct.unpack_from("<I", cfb, eq_off + 72)[0]
        struct.pack_into("<I", cfb, pool_off + 72, eq_right)
        cfb[pool_off + 66] = 1
        struct.pack_into("<I", cfb, pool_off + 76, eq_idx)
        struct.pack_into("<IQ", cfb, pool_off + 116, END, 0)
        struct.pack_into("<II", cfb, eq_off + 68, FREE, FREE)

        with tempfile.TemporaryDirectory() as td:
            in_docx = (Path(td) / "formula.docx").resolve()
            from test_wps_ooxml import package
            in_docx.write_bytes(package("<w:p><w:r><w:t>Hello 中文</w:t></w:r></w:p><w:p><w:r><w:t>第二段</w:t></w:r></w:p>"))
            out_wps = (Path(td) / "formula.wps").resolve()

            def side_effect(*args, **kwargs):
                command = args[0]
                private = Path(command[command.index("--outdir") + 1])
                (private / "formula.doc").write_bytes(bytes(cfb))
                m = MagicMock()
                m.returncode = 0
                m.stdout = ""
                m.stderr = ""
                return m

            mock_run.side_effect = side_effect
            res = task_api(export_wps.convert_docx_to_wps, str(in_docx), output_path=str(out_wps), backend="libreoffice")
            self.assertEqual(res["status"], "success", res)
            self.assertEqual(res["backend"], "libreoffice")

    def test_convert_docx_rtf_nested_table_hyphens_and_cell_spaces(self):
        from test_wps_ooxml import package
        body = (
            "<w:p><w:r><w:t>A</w:t><w:br w:type=\"page\"/><w:t>B</w:t>"
            "<w:noBreakHyphen/><w:t>C</w:t><w:softHyphen/><w:t>D</w:t></w:r></w:p>"
            "<w:tbl><w:tr><w:tc>"
            "<w:p><w:r><w:t>  spaced cell  </w:t></w:r></w:p>"
            "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>nested1</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>nested2</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
            "</w:tc></w:tr></w:tbl>"
        )
        with tempfile.TemporaryDirectory() as td:
            in_docx = (Path(td) / "complex.docx").resolve()
            in_docx.write_bytes(package(body))
            out_wps = (Path(td) / "complex.wps").resolve()
            res = task_api(export_wps.convert_docx_to_wps, str(in_docx), output_path=str(out_wps), backend="rtf")
            self.assertEqual(res["status"], "partial", res)
            self.assertTrue(out_wps.is_file())
            codes = {item.get("code") for item in res.get("conversion_issues", [])}
            self.assertIn("nested_table_flattened_in_rtf", codes)
            rb = export_wps.verify_readback(str(out_wps))
            self.assertIn(rb["status"], ("readback-ok", "readback-partial"))


if __name__ == "__main__":
    unittest.main()
