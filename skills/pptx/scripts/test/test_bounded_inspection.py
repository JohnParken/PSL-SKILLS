"""CLI regressions for bounded content versus whole-package security coverage."""
from __future__ import annotations

import sys
from pathlib import Path
import os
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

import json
import contextlib
import io
import runpy
from unittest.mock import patch
import shutil
import unittest
from xml.etree import ElementTree as ET
import test_workflow
from test_workflow import config, parts, SKILL_ROOT, snapshot, image_png
from test_validation import zipped


class BoundedInspectionTests(unittest.TestCase):
    # The shared workflow fixture initializes this task directory in setUp.
    root: Path

    setUp = test_workflow.WorkflowTests.setUp
    tearDown = test_workflow.WorkflowTests.tearDown
    invoke = test_workflow.WorkflowTests.invoke
    assert_failure = test_workflow.WorkflowTests.assert_failure

    def deck(self, count=6, note="讲稿\nSecond line"):
        payload = config()
        payload["slides"] = [{**payload["slides"][0], "notes": note + str(i)} for i in range(count)]
        self.invoke("create", "-", "deck.pptx", payload=payload)

    def test_selection_and_summary(self):
        self.deck()
        _, full = self.invoke("inspect", "deck.pptx")
        self.assertEqual(full["coverage"]["validation"], "all_package_parts")
        self.assertEqual(full["coverage"]["content"], "selected_slides")
        self.assertTrue(full["pagination"]["complete"])
        self.assertIsNone(full["pagination"]["next_cursor"])
        _, unbounded = self.invoke("inspect", "deck.pptx", "--full")
        self.assertEqual(full["slides"], unbounded["slides"])
        _, selected = self.invoke("inspect", "deck.pptx", "--slides", "2-3,6", "--notes", "omit")
        self.assertEqual([p["number"] for p in selected["slides"]], [2, 3, 6])
        self.assertTrue(all("notes" not in p for p in selected["slides"]))
        _, summary = self.invoke("inspect", "deck.pptx", "--summary")
        self.assertTrue(all("text" not in p and "notes" not in p for p in summary["slides"]))
        self.assertTrue(all(p["heading_preview"] == "你好 & Hello" for p in summary["slides"]))
        self.assertTrue(all("heading_preview_truncated" not in p for p in summary["slides"]))
        self.assertEqual(summary["coverage"]["validation"], "all_package_parts")

        long_head = "标题" + ("架构细节" * 30)
        self.invoke("create", "-", "summary-edge.pptx", payload={
            "schema": "psl.pptx.v1",
            "title": "总览边界",
            "slides": [
                {"svg": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><text x="40" y="80" font-size="24">{long_head}</text></svg>'},
                {"svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><rect x="10" y="10" width="100" height="100" fill="#123456"/></svg>'},
            ],
        })
        _, edge_summary = self.invoke("inspect", "summary-edge.pptx", "--summary")
        first_slide, second_slide = edge_summary["slides"]
        self.assertEqual(len(first_slide["heading_preview"]), 80)
        self.assertTrue(first_slide["heading_preview_truncated"])
        self.assertNotIn("heading_preview", second_slide)
        self.assertNotIn("heading_preview_truncated", second_slide)

    def test_default_bounded_pagination_overview_and_full_flag(self):
        slides = []
        for idx in range(1, 21):
            slides.append({
                "layout": "bullets",
                "title": f"第 {idx} 章 架构专题",
                "bullets": [f"要点 {idx}-{item}: " + ("指标说明内容" * 18) for item in range(1, 5)],
                "notes": f"备注 {idx}: " + ("补充解释" * 40),
            })
        self.invoke("create", "-", "large.pptx", payload={"schema": "psl.pptx.v1", "title": "大型演示文稿", "slides": slides})

        summary_proc, summary = self.invoke("inspect", "large.pptx", "--summary")
        self.assertEqual(summary_proc.returncode, 0, summary)
        self.assertLessEqual(len(summary_proc.stdout.encode("utf-8")), 32768)
        self.assertTrue(summary["pagination"]["complete"])
        self.assertEqual(len(summary["slides"]), 20)
        self.assertEqual([s["heading_preview"] for s in summary["slides"]], [f"第 {idx} 章 架构专题" for idx in range(1, 21)])
        self.assertTrue(all("text" not in s and "notes" not in s for s in summary["slides"]))

        full_proc, full = self.invoke("inspect", "large.pptx", "--full")
        self.assertEqual(full_proc.returncode, 2, full)
        self.assertLessEqual(len(full_proc.stdout.encode("utf-8")), 32768)
        self.assertEqual(full["error"]["code"], "output_budget_exceeded")
        self.assertIn("rerun inspect without --full", full["error"]["message"])
        from pptx_core.runtime import read_presentation
        previous = Path.cwd()
        os.chdir(self.root)
        try:
            expected = read_presentation("large.pptx", inspect=True, inspection_options={
                "summary": False, "slides": None, "notes": "include", "max_output_bytes": None,
                "cursor": None, "within_slide": False, "view": "compact", "search": None,
            })
        finally:
            os.chdir(previous)

        collected, cursor, pages = [], None, 0
        first_cursor = None
        for _ in range(20):
            args = ["inspect", "large.pptx"] + (["--cursor", cursor] if cursor else [])
            proc, page = self.invoke(*args)
            self.assertEqual(proc.returncode, 0, page)
            self.assertLessEqual(len(proc.stdout.encode("utf-8")), 32768)
            pages += 1
            collected.extend(page["slides"])
            cursor = page["pagination"]["next_cursor"]
            first_cursor = first_cursor or cursor
            if cursor is None:
                break
        self.assertIsNone(cursor)
        self.assertGreater(pages, 1)
        self.assertEqual(collected, expected["slides"])

        for conflict in (["--max-output-bytes", "16000"], ["--cursor", first_cursor], ["--within-slide"]):
            err = self.assert_failure("inspect", "large.pptx", "--full", *conflict)
            self.assertEqual(err["error"]["code"], "invalid_arguments")

        huge_note = "超长单页说明\n" * 3500
        self.invoke("create", "-", "huge-slide.pptx", payload={
            "schema": "psl.pptx.v1",
            "title": "超大单页",
            "slides": [{"layout": "bullets", "title": "超大单页总览", "bullets": ["要点一"], "notes": huge_note}],
        })
        huge_full_proc, huge_full = self.invoke("inspect", "huge-slide.pptx", "--full")
        self.assertEqual(huge_full_proc.returncode, 2, huge_full)
        self.assertLessEqual(len(huge_full_proc.stdout.encode("utf-8")), 32768)
        self.assertEqual(huge_full["error"]["code"], "output_budget_exceeded")

        auto_cursor, auto_chunks = None, []
        for _ in range(20):
            args = ["inspect", "huge-slide.pptx"] + (["--cursor", auto_cursor] if auto_cursor else [])
            proc, page = self.invoke(*args)
            self.assertEqual(proc.returncode, 0, page)
            self.assertLessEqual(len(proc.stdout.encode("utf-8")), 32768)
            self.assertEqual(page["fragment_schema"], "psl.pptx.fragments.v1")
            auto_chunks.append(page["fragments"][0]["text"])
            auto_cursor = page["pagination"]["next_cursor"]
            if auto_cursor is None:
                break
        self.assertIsNone(auto_cursor)
        automatic_slide = json.loads("".join(auto_chunks))
        self.assertEqual("\n".join(automatic_slide["notes"]), huge_note)

        frag_cursor, frag_chunks = None, []
        for _ in range(20):
            args = ["inspect", "huge-slide.pptx", "--within-slide"] + (["--cursor", frag_cursor] if frag_cursor else [])
            proc, page = self.invoke(*args)
            self.assertEqual(proc.returncode, 0, page)
            self.assertLessEqual(len(proc.stdout.encode("utf-8")), 32768)
            frag_chunks.append(page["fragments"][0]["text"])
            frag_cursor = page["pagination"]["next_cursor"]
            if frag_cursor is None:
                break
        self.assertIsNone(frag_cursor)
        self.assertGreater(len(frag_chunks), 1)
        self.assertEqual([json.loads("".join(frag_chunks))], [automatic_slide])

    def test_pages_reassemble_and_cursor_binding(self):
        self.deck()
        _, full = self.invoke("inspect", "deck.pptx")
        options = ["--max-output-bytes", "900"]
        collected = []
        cursor = None
        first_cursor = None
        for _ in range(10):
            args = ["inspect", "deck.pptx", *options]
            if cursor:
                args += ["--cursor", cursor]
            process, result = self.invoke(*args)
            self.assertEqual(process.returncode, 0, result)
            self.assertLessEqual(len(process.stdout.encode("utf-8")), 900)
            collected.extend(result["slides"])
            cursor = result["pagination"]["next_cursor"]
            first_cursor = first_cursor or cursor
            if cursor is None:
                break
        self.assertIsNone(cursor)
        self.assertEqual(collected, full["slides"])
        self.assertIsNotNone(first_cursor)
        for extra in (["--notes", "omit"], ["--summary"], ["--allow-png-zero-padding"], ["--slides", "1-5"]):
            result = self.assert_failure("inspect", "deck.pptx", *options, "--cursor", first_cursor, *extra)
            self.assertEqual(result["error"]["code"], "invalid_cursor")
        self.assert_failure("inspect", "deck.pptx", "--max-output-bytes", "950", "--cursor", first_cursor)
        self.assert_failure("inspect", "deck.pptx", *options, "--cursor", first_cursor[:-1] + ("0" if first_cursor[-1] != "0" else "1"))
        data = (self.root / "deck.pptx").read_bytes()
        (self.root / "deck.pptx").write_bytes(zipped(parts(data)))
        # ZIP recompression can be identical; change a valid core title instead.
        members = parts(data)
        members["docProps/core.xml"] = members["docProps/core.xml"].replace(b"English", b"Changed")
        (self.root / "deck.pptx").write_bytes(zipped(members))
        self.assertEqual(self.assert_failure("inspect", "deck.pptx", *options, "--cursor", first_cursor)["error"]["code"], "invalid_cursor")

    def test_invalid_ranges_cursors_and_budgets(self):
        self.deck()
        for selection in ("", "0", "7", "3-2", "1,1", "3,2", "1-3,3", "1-", "١"):
            self.assert_failure("inspect", "deck.pptx", "--slides", selection)
        for cursor in ("", "bad", "0." + "0" * 64, "99999999." + "0" * 64):
            self.assert_failure("inspect", "deck.pptx", "--max-output-bytes", "1300", "--cursor", cursor)
        for budget in ("0", "1", "511", "32769", "67108865"):
            self.assertEqual(self.assert_failure("inspect", "deck.pptx", "--max-output-bytes", budget)["error"]["code"], "invalid_budget")

    def test_notes_table_in_summary_omission_and_pages(self):
        self.deck(2, "Speaker note")
        members = parts((self.root / "deck.pptx").read_bytes())
        name = "ppt/notesSlides/notesSlide1.xml"
        frame = (
            '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="4" name="Table"/>'
            '<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr>'
            '<p:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></p:xfrm>'
            '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
            '<a:tbl><a:tblPr/><a:tblGrid><a:gridCol w="914400"/></a:tblGrid><a:tr h="914400">'
            '<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>备注表格</a:t></a:r></a:p>'
            '</a:txBody><a:tcPr/></a:tc></a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>'
        )
        xml = members[name].decode("utf-8")
        members[name] = xml.replace('</p:spTree>', frame + '</p:spTree>').encode("utf-8")
        (self.root / "deck.pptx").write_bytes(zipped(members))
        _, full = self.invoke("inspect", "deck.pptx")
        self.assertEqual(full["slides"][0]["notes"], ["Speaker note0", "备注表格"])
        _, summary = self.invoke("inspect", "deck.pptx", "--summary")
        self.assertEqual(summary["slides"][0]["notes_paragraphs"], 2)
        _, omitted = self.invoke("inspect", "deck.pptx", "--notes", "omit")
        self.assertNotIn("notes", omitted["slides"][0])
        collected, cursor = [], None
        for _ in range(2):
            args = ["inspect", "deck.pptx", "--max-output-bytes", "1200"]
            if cursor:
                args += ["--cursor", cursor]
            process, page = self.invoke(*args)
            self.assertEqual(process.returncode, 0, page)
            self.assertLessEqual(len(process.stdout.encode("utf-8")), 1200)
            collected.extend(page["slides"])
            cursor = page["pagination"]["next_cursor"]
            if cursor is None:
                break
        self.assertIsNone(cursor)
        self.assertEqual(collected, full["slides"])

    def test_long_notes_recoverable_and_not_truncated(self):
        note = "注释和换行\n" * 1000
        self.deck(1, note)
        process, first_fragment = self.invoke("inspect", "deck.pptx", "--within-slide", "--max-output-bytes", "1300")
        self.assertEqual(process.returncode, 0, first_fragment)
        self.assertLessEqual(len(process.stdout.encode("utf-8")), 1300)
        self.assertEqual(first_fragment["fragment_schema"], "psl.pptx.fragments.v1")
        process, small = self.invoke("inspect", "deck.pptx", "--within-slide", "--max-output-bytes", "512")
        self.assertEqual(process.returncode, 2)
        self.assertEqual(small["error"]["code"], "output_budget_too_small")
        self.assertLessEqual(len(process.stdout.encode("utf-8")), 512)
        self.assertIn("No content or diagnostics were truncated", process.stderr)
        _, full = self.invoke("inspect", "deck.pptx")
        process, recovered = self.invoke("inspect", "deck.pptx", "--max-output-bytes", "30000")
        self.assertEqual(process.returncode, 0)
        self.assertEqual(recovered["slides"], full["slides"])
        process, _ = self.invoke("inspect", "deck.pptx", "--notes", "omit", "--max-output-bytes", "1300")
        self.assertEqual(process.returncode, 0)

    def test_multibyte_error_json_budget_retains_full_stderr(self):
        # Inject a long lower-layer diagnostic to exercise the actual CLI serializer.
        namespace = runpy.run_path(str(SKILL_ROOT / "scripts" / "pptx.py"))
        main = namespace["main"]
        message = "诊断😀\n" * 1500

        def fail(*args, **kwargs):
            raise ValueError(message)

        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict(main.__globals__, {"environment": lambda: None, "read_presentation": fail}):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = main(["inspect", "deck.pptx", "--max-output-bytes", "512"])
        result = json.loads(stdout.getvalue())
        self.assertEqual(code, 2)
        self.assertLessEqual(len(stdout.getvalue().encode("utf-8")), 512)
        self.assertTrue(result["error"]["message_truncated"])
        self.assertEqual(result["error"]["full_diagnostic"], "stderr")
        self.assertIn(message, stderr.getvalue())

    def test_automatic_fragment_transition_keeps_surrounding_slides_and_bounds_wire(self):
        note = ('长备注🙂"\\\\\n&<>' * 5000) + "尾标"
        self.invoke("create", "-", "mixed.pptx", payload={
            "schema": "psl.pptx.v1",
            "title": "混合大小演示",
            "slides": [
                {"layout": "bullets", "title": "前页", "bullets": ["短内容"]},
                {"layout": "bullets", "title": "超大页", "bullets": ["开始"], "notes": note},
                {"layout": "bullets", "title": "后页", "bullets": ["仍应返回"]},
            ],
        })

        process, first = self.invoke("inspect", "mixed.pptx")
        self.assertEqual(process.returncode, 0, first)
        self.assertLessEqual(len(process.stdout.encode("utf-8")), 32768)
        self.assertEqual([slide["number"] for slide in first["slides"]], [1])
        cursor = first["pagination"]["next_cursor"]
        self.assertIsNotNone(cursor)

        chunks, previous_end = [], 0
        for _ in range(30):
            process, page = self.invoke("inspect", "mixed.pptx", "--cursor", cursor)
            self.assertEqual(process.returncode, 0, page)
            self.assertLessEqual(len(process.stdout.encode("utf-8")), 32768)
            self.assertEqual(page["fragment_schema"], "psl.pptx.fragments.v1")
            fragment = page["fragments"][0]
            self.assertEqual(fragment["source_slide"], 2)
            self.assertEqual(fragment["start"], previous_end)
            previous_end = fragment["end"]
            chunks.append(fragment["text"])
            cursor = page["pagination"]["next_cursor"]
            if page["pagination"]["slide_complete"]:
                break
        self.assertTrue(page["pagination"]["slide_complete"])
        self.assertIsNotNone(cursor)
        self.assertTrue(cursor.startswith("auto-v1.2.0."))
        rebuilt_slide = json.loads("".join(chunks))
        actual_note = "\n".join(rebuilt_slide["notes"])
        first_difference = next(
            (idx for idx, (actual, expected) in enumerate(zip(actual_note, note)) if actual != expected),
            min(len(actual_note), len(note)),
        )
        self.assertTrue(
            actual_note == note,
            f"note mismatch: actual/expected lengths {len(actual_note)}/{len(note)}, first difference {first_difference}, "
            f"actual={actual_note[max(0, first_difference - 8):first_difference + 16]!r}, "
            f"expected={note[max(0, first_difference - 8):first_difference + 16]!r}",
        )

        changed_options = self.assert_failure("inspect", "mixed.pptx", "--notes", "omit", "--cursor", cursor)
        self.assertEqual(changed_options["error"]["code"], "invalid_cursor")
        process, last = self.invoke("inspect", "mixed.pptx", "--cursor", cursor)
        self.assertEqual(process.returncode, 0, last)
        self.assertLessEqual(len(process.stdout.encode("utf-8")), 32768)
        self.assertEqual([slide["number"] for slide in last["slides"]], [3])
        self.assertTrue(last["pagination"]["complete"])

        over_process, over = self.invoke("inspect", "mixed.pptx", "--max-output-bytes", "65536")
        self.assertEqual(over_process.returncode, 2, over)
        self.assertLessEqual(len(over_process.stdout.encode("utf-8")), 32768)
        self.assertEqual(over["error"]["code"], "invalid_budget")

    def test_unselected_slide_relationship_still_rejected(self):
        self.deck(2)
        members = parts((self.root / "deck.pptx").read_bytes())
        name = "ppt/slides/_rels/slide2.xml.rels"
        members[name] = members[name].replace(b'../slideLayouts/slideLayout1.xml', b'../slideLayouts/missing.xml')
        (self.root / "deck.pptx").write_bytes(zipped(members))
        self.assert_failure("inspect", "deck.pptx", "--slides", "1", "--summary", "--strict")

    def test_unselected_media_partial_diagnostics_and_budget(self):
        self.deck(2)
        members = parts((self.root / "deck.pptx").read_bytes())
        root = ET.fromstring(members["[Content_Types].xml"])
        ET.SubElement(root, "{http://schemas.openxmlformats.org/package/2006/content-types}Default",
                      {"Extension": "png", "ContentType": "image/png"})
        members["[Content_Types].xml"] = ET.tostring(root)
        members["ppt/media/填充.png"] = image_png() + bytes(46)
        (self.root / "deck.pptx").write_bytes(zipped(members))
        self.assert_failure("inspect", "deck.pptx", "--slides", "1", "--summary", "--strict")
        process, result = self.invoke("inspect", "deck.pptx", "--slides", "1", "--summary",
                                      "--allow-png-zero-padding", "--max-output-bytes", "1300")
        self.assertEqual(process.returncode, 3)
        self.assertEqual(result["structural_validation"], "partial")
        self.assertEqual(result["diagnostics"][0]["bytes"], 46)
        self.assertEqual(result["diagnostics"][0]["part"], "ppt/media/填充.png")
        again, repeated = self.invoke("inspect", "deck.pptx", "--slides", "1", "--summary",
                                       "--allow-png-zero-padding", "--max-output-bytes", "1300")
        self.assertEqual(again.returncode, 3)
        self.assertEqual(result, repeated)
        small, failure = self.invoke("inspect", "deck.pptx", "--slides", "1", "--summary",
                                     "--allow-png-zero-padding", "--max-output-bytes", "512")
        self.assertEqual(small.returncode, 2)
        self.assertEqual(failure["error"]["code"], "output_budget_too_small")
        self.assertLessEqual(len(small.stdout.encode("utf-8")), 512)
        self.assertLessEqual(len(process.stdout.encode("utf-8")), 1300)
        members["ppt/media/填充.png"] = image_png() + b"broken"
        (self.root / "deck.pptx").write_bytes(zipped(members))
        self.assert_failure("inspect", "deck.pptx", "--slides", "1", "--summary", "--strict", "--allow-png-zero-padding")

    def test_independent_readonly_without_cache(self):
        self.deck()
        install = self.root / "standalone"
        shutil.copytree(SKILL_ROOT, install, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "test"))
        self.assertFalse((install / "scripts" / "test").exists())
        before = snapshot(install)
        process, result = self.invoke("inspect", "deck.pptx", "--summary", "--max-output-bytes", "1300",
                                      script=install / "scripts" / "pptx.py", guard_installation=True)
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(before, snapshot(install))
        self.assertFalse(list(install.rglob("__pycache__")))


if __name__ == "__main__":
    unittest.main()
