"""Focused allowlist and artifact checks for the real-model delivery harness."""

from __future__ import annotations

from hashlib import sha256
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TEST_ROOT = Path(__file__).resolve().parent
DELIVERY_ROOT = TEST_ROOT / "model_driven_delivery"
sys.path.insert(0, str(DELIVERY_ROOT))

from bridge import DeliveryBridge  # noqa: E402
from revisions import RevisionBridge  # noqa: E402
from run import published_name  # noqa: E402
from verify_files import AI_NOTICE, _content_errors, verify_files  # noqa: E402


def _document_bytes(paragraphs: list[str], *, notice: bool = False) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    document = Document()
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)
    if notice:
        paragraph = document.sections[0].footer.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.left_indent = Pt(0)
        paragraph.paragraph_format.right_indent = Pt(0)
        paragraph.paragraph_format.first_line_indent = Pt(0)
        num_id = OxmlElement("w:numId")
        num_id.set(qn("w:val"), "0")
        paragraph._p.get_or_add_pPr().get_or_add_numPr().append(num_id)  # pylint: disable=protected-access
        run = paragraph.add_run(AI_NOTICE)
        run.font.name = "楷体_GB2312"
        run.font.size = Pt(10.5)
        run.font.hidden = False
        props = run._r.get_or_add_rPr()  # pylint: disable=protected-access
        for name in ("eastAsia", "cs"):
            props.rFonts.set(qn("w:" + name), "楷体_GB2312")
        for name, value in (("webHidden", "0"), ("szCs", "21")):
            child = OxmlElement("w:" + name)
            child.set(qn("w:val"), value)
            props.append(child)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def _rtf_unicode(text: str) -> str:
    return "".join(r"\u" + str(ord(char) if ord(char) < 32768 else ord(char) - 65536) + "?"
                   for char in text)


def _rtf_document(first: str, second: str) -> bytes:
    return (r"{\rtf1\ansi\uc1{\fonttbl{\f10\fnil\fcharset134 KaiTi_GB2312;}}"
            + r"{\footer\pard\qc\fi0\f10\fs21 " + _rtf_unicode(AI_NOTICE) + r"\par}"
            + r"\pard " + first + r"\par\pard " + second + r"\par}").encode("ascii")


def _workbook_bytes(*, include_extra_cell: bool = False, notice: str = AI_NOTICE) -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "台账"
    for coordinate, value in {"A1": "指标", "B1": "数量", "A2": "已检查", "B2": 17}.items():
        sheet[coordinate] = value
    if include_extra_cell:
        sheet["C3"] = "unexpected"
    notice_sheet = workbook.create_sheet("AI生成声明")
    notice_sheet["A1"] = notice
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def _presentation_bytes(*, include_extra_text: bool = False, notice: str = AI_NOTICE) -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    for index, text in enumerate(("执行速览", "检查结果") + (("unexpected",) if include_extra_text else ())):
        shape = slide.shapes.add_textbox(Inches(1), Inches(1 + index), Inches(5), Inches(0.5))
        shape.text_frame.text = text
    notice_shape = slide.shapes.add_textbox(Inches(1), Inches(4), Inches(5), Inches(0.5))
    notice_shape.text_frame.text = notice
    output = io.BytesIO()
    presentation.save(output)
    return output.getvalue()


class DeliveryBridgeContractTests(unittest.TestCase):
    def test_wps_path_typo_reports_registered_entry_without_running(self):
        """Do not automatically execute a corrected command."""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            host = RevisionBridge(root, root, root, "q", "wps", "input.wps", None)
            with patch("bridge.subprocess.run") as execute:
                result, accepted = host.call("execute", {"command": "python -I -S -B typo/run_wps_edit.py batch input.wps out.wps"})
            execute.assert_not_called()
            self.assertFalse(accepted)
            self.assertIn(str(root / "wps/scripts/run_wps_edit.py"), result)

    def test_wrong_paths_return_only_registered_entries_and_do_not_execute(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            bridge = DeliveryBridge(root, root, root, "q", [{"skill": "wps", "name": "报告.wps"}])
            for tool, args in [("read_file", {"file_path": str(root / "typo/SKILL.md")}),
                               ("execute", {"command": "python -I -S -B typo.py check"})]:
                with patch("bridge.subprocess.run") as execute:
                    reply, accepted = bridge.call(tool, args)
                self.assertFalse(accepted)
                self.assertIn(str(root / "wps/SKILL.md"), reply)
                self.assertFalse(bridge.ready)
                execute.assert_not_called()

    def test_wps_detailed_receipt_requires_verified_publication_target(self):
        receipt = {"publication_target": "通知.wps", "output_written": True,
                   "publication_outcome": "published_verified"}
        self.assertEqual("通知.wps", published_name("wps", receipt))
        self.assertIsNone(published_name("wps", {**receipt, "output_written": False}))
        self.assertIsNone(published_name("wps", {"target": "通知.wps"}))

    def test_create_public_clis_accept_notice_flag(self):
        names = {"结果.docx", "结果.wps", "结果.xlsx", "结果.pptx"}
        commands = (
            ("tl_docx.py", ["create", "结果.docx", "--ai-notice"], "结果.docx"),
            ("run_wps_task.py", ["create", "结果.wps", "--ai-notice"], "结果.wps"),
            ("run_xlsx_task.py", ["--ai-notice", "--create", "结果.xlsx"], "结果.xlsx"),
            ("tl_pptx.py", ["quick", "结果.pptx", "--ai-notice"], "结果.pptx"),
        )
        for entry, args, filename in commands:
            with self.subTest(entry=entry):
                self.assertEqual(DeliveryBridge.classify(entry, args, "{}\n", names), ("write", filename))

    def test_notice_flag_does_not_expand_other_invocations(self):
        names = {"结果.docx"}
        for entry, args, stdin in (
            ("tl_docx.py", ["read", "结果.docx", "--ai-notice"], None),
            ("tl_docx.py", ["create", "结果.docx", "--ai-notice", "--ai-notice"], "{}\n"),
            ("tl_docx.py", ["create", "结果.docx", "--unknown-write-mode"], "{}\n"),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                DeliveryBridge.classify(entry, args, stdin, names)

    def test_no_write_xlsx_check_and_help_remain_reads(self):
        with tempfile.TemporaryDirectory(prefix="delivery-bridge-") as temporary:
            root = Path(temporary)
            install, task, evidence = root / "installed", root / "task", root / "evidence"
            task.mkdir()
            evidence.mkdir()
            bridge = DeliveryBridge(install, task, evidence, "contract-question", [
                {"skill": "tll-xlsx", "name": "结果.xlsx"},
            ])
            bridge.read_entries.add("tll-xlsx")
            interpreter = install / "tll-xlsx/scripts/.venv/bin/python"
            cli = install / "tll-xlsx/scripts/xlsx_cli.py"
            runner = install / "tll-xlsx/scripts/run_xlsx_task.py"
            success_like_check = json.dumps({"status": "ready", "task_write_check": "passed"}) + "\n"
            completed = subprocess.CompletedProcess([], 0, success_like_check.encode(), b"")
            with patch("bridge.subprocess.run", return_value=completed) as run:
                output = bridge.execute(f'"{interpreter}" -I -B "{cli}" run check')
                self.assertEqual(json.loads(output)["exit_code"], 0)
                self.assertEqual(bridge.execute(f'"{interpreter}" -I -B "{runner}" --help')[:1], "{")
                self.assertEqual(run.call_count, 2)
                self.assertEqual(run.call_args.kwargs["cwd"], task)
            self.assertNotIn("tll-xlsx", bridge.ready)
            create = f'"{interpreter}" -I -B "{runner}" --ai-notice --create "结果.xlsx" <<\'JSON\'\n{{}}\nJSON'
            with self.assertRaisesRegex(ValueError, "self-check must pass"):
                bridge.execute(create)

    def test_et_preview_requires_checked_registered_rectangle(self):
        """Accept a read-only preview without granting arbitrary analysis or export."""
        from edit_acceptance import EditBridge, make_case
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            case = make_case(root, 1)
            host = EditBridge(root, root, root, "q", case)
            args = [case["source"], "--sheet", "数据", "--range", "A1:B4", "--preview"]
            with self.assertRaises(ValueError):
                host.classify("analyze_et.py", args, None, set())
            host.ready.add("et")
            self.assertEqual(host.classify("analyze_et.py", args, None, set()), ("read", case["source"]))
            for bad in [["other.et", *args[1:]], [*args[:4], "A1:B5", "--preview"], args + ["--output", "extra.json"]]:
                with self.assertRaises(ValueError):
                    host.classify("analyze_et.py", bad, None, set())
            with self.assertRaises(ValueError):
                host.classify("analyze_et.py", args, "{}", set())

    def test_workbook_summary_preview_and_sheet_slice_are_read_only(self):
        prefix = ["run", "read", "台账.xlsx"]
        for flags in (["--summary", "--preview-rows", "5"], ["--sheet=台账", "--range", "A1:B2"]):
            self.assertEqual(DeliveryBridge.classify("xlsx_cli.py", prefix + flags, None, {"台账.xlsx"}),
                             ("read", "台账.xlsx"))
        for flags in (["--summary", "--preview-rows", "6"], ["--summary", "--cache"], ["--output", "out.json"]):
            with self.assertRaises(ValueError):
                DeliveryBridge.classify("xlsx_cli.py", prefix + flags, None, {"台账.xlsx"})

    def test_wps_attachment_discovery_is_only_exact_task_root_listing(self):
        with tempfile.TemporaryDirectory(prefix="delivery-bridge-") as temporary:
            root = Path(temporary)
            task, evidence = root / "task", root / "evidence"
            task.mkdir()
            evidence.mkdir()
            bridge = DeliveryBridge(root / "installed", task, evidence, "question", [
                {"skill": "wps", "name": "结果.wps"},
            ])
            completed = subprocess.CompletedProcess(["ls", "-la"], 0, b"listed\n", b"")
            with patch("bridge.subprocess.run", return_value=completed) as run:
                self.assertEqual(json.loads(bridge.execute("ls -la"))["stdout"], "listed\n")
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0], ["ls", "-la"])
                self.assertEqual(run.call_args.kwargs["cwd"], task)
            self.assertNotIn("wps", bridge.ready)
            for command in ("ls -la ..", "ls -la subdir", "find ."):
                with self.subTest(command=command), self.assertRaises(ValueError):
                    bridge.execute(command)


class DeliveryContentContractTests(unittest.TestCase):
    def test_workbook_revision_shorthands_keep_file_and_digest_boundaries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "原件.xlsx").touch()
            bridge = RevisionBridge(root, root, root, "q", "tll-xlsx", "原件.xlsx", None)
            for flags in [
                ["--ai-notice", "--edit", "原件.xlsx", "--output", "副本.xlsx"],
                ["--continue-edit", "原件.xlsx", "a" * 64, "--ai-notice-cell", "台账", "F1"],
            ]:
                self.assertEqual(bridge.classify("run_xlsx_task.py", flags, '{"sheets":[]}', set()),
                                 ("write", "原件.xlsx"))
            for flags in [["--continue-edit", "原件.xlsx", "bad"],
                          ["--edit", "原件.xlsx", "--output", "../副本.xlsx"]]:
                with self.assertRaises(ValueError):
                    bridge.classify("run_xlsx_task.py", flags, '{"sheets":[]}', set())

    def test_revision_gate_rejects_a_second_archive_even_with_correct_content(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            task, evidence = root / "task", root / "evidence"
            evidence.mkdir()
            archive = task / "output/q"
            archive.mkdir(parents=True)
            bridge = RevisionBridge(root, task, evidence, "q", "tl-docx", "通知.docx", None)
            for name, location in [("通知.docx", "东楼"), ("中间稿.docx", "西楼")]:
                data = _document_bytes([location, "周二"], notice=True)
                (task / name).write_bytes(data)
                (archive / name).write_bytes(data)
                receipt = {"status": "verified", "output": name, "archive_verified": True, "same_turn_edit_ready": True,
                           "archive_status": "success", "cleanup_complete": True, "sha256": sha256(data).hexdigest()}
                bridge.record({"tool": "execute", "kind": "write", "name": "通知.docx", "arguments": ["--ai-notice"],
                               "exit_code": 0, "truncated": False, "stdout": json.dumps(receipt)})
            self.assertNotIn("error", bridge.steps[0])
            self.assertIn("Extra version", bridge.steps[1]["error"])

    def test_docx_requires_exact_business_paragraphs_and_notice(self):
        spec = {"content": ["执行简报", "本轮完成 17 项检查。"]}
        self.assertEqual(_content_errors("tl-docx", _document_bytes(spec["content"], notice=True), spec), [])
        errors = _content_errors("tl-docx", _document_bytes([*spec["content"], AI_NOTICE]), spec)
        self.assertIn("DOCX business content differs", errors)
        self.assertIn("DOCX effective footers must each contain one formatted AI notice", errors)

    def test_wps_decodes_and_checks_exact_business_paragraphs_and_notice(self):
        encoded_notice = _rtf_unicode(AI_NOTICE)
        payload = _rtf_document("Dispatch A", "First copies are ready.")
        spec = {"content": ["Dispatch A", "First copies are ready."]}
        self.assertEqual(_content_errors("wps", payload, spec), [])
        missing_notice = payload.replace(encoded_notice.encode("ascii"), b"extra")
        self.assertIn("WPS effective footers must each contain one formatted AI notice",
                      _content_errors("wps", missing_notice, spec))
        misaligned = payload.replace(br"\qc", br"\ql")
        self.assertIn("WPS effective footers must each contain one formatted AI notice",
                      _content_errors("wps", misaligned, spec))
        title_page_without_footer = payload.replace(br"{\footer", br"\titlepg{\footer")
        self.assertIn("WPS effective footers must each contain one formatted AI notice",
                      _content_errors("wps", title_page_without_footer, spec))

    def test_xlsx_requires_exact_business_cells_and_notice_sheet(self):
        spec = {"sheet": "台账", "cells": {"A1": "指标", "B1": "数量", "A2": "已检查", "B2": 17}}
        self.assertEqual(_content_errors("tll-xlsx", _workbook_bytes(), spec), [])
        errors = _content_errors("tll-xlsx", _workbook_bytes(include_extra_cell=True), spec)
        self.assertIn("XLSX business cell coordinates differ", errors)
        self.assertIn("XLSX must contain one dedicated AI notice sheet with the exact notice text",
                      _content_errors("tll-xlsx", _workbook_bytes(notice="missing"), spec))

    def test_pptx_requires_exact_business_text_and_notice(self):
        spec = {"slides": [{"texts": ["执行速览", "检查结果"]}]}
        self.assertEqual(_content_errors("tl-pptx", _presentation_bytes(), spec), [])
        errors = _content_errors("tl-pptx", _presentation_bytes(include_extra_text=True), spec)
        self.assertIn("PPTX slide 1 text differs", errors)
        self.assertIn("PPTX slide 1 must contain exactly one required AI notice text",
                      _content_errors("tl-pptx", _presentation_bytes(notice="missing"), spec))

    def test_archive_ledger_layout_and_file_identities_are_exact(self):
        with tempfile.TemporaryDirectory(prefix="delivery-ledger-") as temporary:
            task = Path(temporary)
            question_id = "contract-question"
            name = "结果.wps"
            spec = {"name": name, "skill": "wps", "content": ["Dispatch", "Body"]}
            archive = task / "output" / question_id
            archive.mkdir(parents=True)
            primary_bytes = _rtf_document("Dispatch", "Body")
            primary = task / name
            archived = archive / name
            primary.write_bytes(primary_bytes)
            archived.write_bytes(primary_bytes)
            main_stat, archive_stat = os.lstat(primary), os.lstat(archived)
            digest = sha256(primary_bytes).hexdigest()
            ledger_path = task / "output" / f".psl-archive-ledger-{sha256(question_id.encode()).hexdigest()}.json"
            ledger_path.write_text(json.dumps({
                "schema": "psl-archive-ledger-v1", "question_id": question_id,
                "files": {name: {
                    "main_sha256": digest, "main_dev": main_stat.st_dev, "main_ino": main_stat.st_ino,
                    "archive_sha256": digest, "archive_dev": archive_stat.st_dev, "archive_ino": archive_stat.st_ino,
                }},
            }), encoding="utf-8")
            observed, errors = verify_files(task, question_id, [spec], b"unused conflict bytes")
            self.assertEqual(errors, [])
            self.assertEqual(observed[0]["errors"], [])

            (task / "output" / "unlisted.txt").write_text("unexpected", encoding="utf-8")
            _, errors = verify_files(task, question_id, [spec], b"unused conflict bytes")
            self.assertIn("output must contain only the simulated question_id and its archive ledger", errors)
            (task / "output" / "unlisted.txt").unlink()
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
            ledger["files"][name]["main_ino"] += 1
            ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
            _, errors = verify_files(task, question_id, [spec], b"unused conflict bytes")
            self.assertTrue(any("ledger does not match file bytes and identities" in error for error in errors), errors)


if __name__ == "__main__":
    unittest.main()
