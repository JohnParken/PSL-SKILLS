"""Tests for declarative layout composition and single-call --readback verification."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[1] / "_engine")]

import json
import os
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from diagram_cases import diagram_slides

import test_workflow
from test_workflow import NAMESPACES, parts


class SlideComposerTests(unittest.TestCase):
    root: Path

    setUp = test_workflow.WorkflowTests.setUp
    tearDown = test_workflow.WorkflowTests.tearDown
    invoke = test_workflow.WorkflowTests.invoke
    assert_failure = test_workflow.WorkflowTests.assert_failure

    def test_diagrams_compile_to_editable_geometry_in_four_themes(self):
        for theme in ("business_blue", "slate_dark", "executive_light", "emerald_clean"):
            with self.subTest(theme=theme):
                slides = diagram_slides()
                process, result = self.invoke("create", "-", f"{theme}.pptx", "--readback",
                                              payload={"schema": "psl.pptx.v1", "theme": theme,
                                                       "width": 960, "height": 540, "slides": slides})
                self.assertEqual(process.returncode, 0, result)
                self.assertNotIn("layout_warnings", result)
                package = parts((self.root / f"{theme}.pptx").read_bytes())
                self.assertFalse(any(name.startswith("ppt/media/") for name in package))
                for index, (slide, expected) in enumerate(zip(
                    slides, ("确认范围 & <输入>", "能力装配", "投入", "12 项", "跨节点恢复", "研发团队"),
                ), 1):
                    root = ET.fromstring(package[f"ppt/slides/slide{index}.xml"])
                    text = [node.text for node in root.findall(".//a:t", NAMESPACES)]
                    self.assertIn(slide["title"], text)
                    self.assertIn(expected, text)
                    self.assertTrue(root.findall(".//a:custGeom", NAMESPACES), slide["layout"])
                    if slide["layout"] in ("layers", "funnel", "closing"):
                        self.assertTrue(root.findall(".//a:gradFill", NAMESPACES), slide["layout"])

    def test_icons_and_metric_indicators_remain_native(self):
        from pptx_core.slide_icons import ICON_PATHS

        icons = list(ICON_PATHS)
        self.assertGreaterEqual(len(icons), 12)
        slides = [
            {"layout": "bullets", "title": "要点", "bullets": [
                {"text": icon, "icon": icon} for icon in icons[:8]]},
            {"layout": "bullets", "title": "更多要点", "bullets": [
                {"text": icon, "icon": icon} for icon in icons[8:]] + ["旧格式"]},
            {"layout": "cards", "title": "能力", "cards": [
                {"heading": "规则", "icon": "shield", "badge": "审核"}, {"heading": "动作", "icon": "bolt"}]},
            {"layout": "metrics", "title": "指标", "metrics": [
                {"label": direction, "value": f"{progress:.0%}", "progress": progress,
                 "trend": direction, "icon": "chart"}
                for direction, progress in zip(("up", "down", "flat"), (0, 0.5, 1))]},
        ]
        process, result = self.invoke("create", "-", "icons.pptx", payload={
            "schema": "psl.pptx.v1", "slides": slides})
        self.assertEqual(process.returncode, 0, result)
        self.assertNotIn("layout_warnings", result)
        package = parts((self.root / "icons.pptx").read_bytes())
        for index, expected in enumerate((8, len(icons) - 8, 2, 6), 1):
            root = ET.fromstring(package[f"ppt/slides/slide{index}.xml"])
            glyphs = [shape for shape in root.findall(".//p:spPr", NAMESPACES)
                      if shape.find("a:custGeom", NAMESPACES) is not None
                      and shape.find("a:noFill", NAMESPACES) is not None
                      and shape.find("a:ln[@cap='rnd']/a:solidFill", NAMESPACES) is not None]
            self.assertEqual(len(glyphs), expected)
        metric_xml = ET.fromstring(package["ppt/slides/slide4.xml"])
        bars = [int(extent.get("cx")) for extent in metric_xml.findall(".//a:xfrm/a:ext", NAMESPACES)
                if int(extent.get("cy")) == 5 * 9525]
        self.assertEqual(len(bars), 5)
        self.assertAlmostEqual(min(bars) * 2, max(bars), delta=100)

    def test_diagram_field_and_count_validation_and_overflow_warnings(self):
        from copy import deepcopy

        cases = [
            (0, {"steps": [{"title": "单步"}]}, "steps"),
            (0, {"steps": [{"title": "开始", "icon": "external"}, {"title": "结束"}]}, "icon"),
            (1, {"layers": [{"name": "入口", "items": []}, {"name": "执行", "items": ["运行"]}]}, "items"),
            (1, {"layers": [{"name": "入口", "items": ["有效"], "color": "blue"}] * 2}, "layers[1]"),
            (2, {"quadrants": [{"title": "少一项"}] * 3}, "quadrants"),
            (3, {"stages": [{"label": "阶段", "value": True}] * 3}, "value"),
            (3, {"stages": [{"label": "阶段"}] * 6}, "stages"),
            (4, {"highlight": "both"}, "highlight"),
            (5, {"summary": "无此字段"}, "summary"),
        ]
        slides = diagram_slides()
        for index, fields, fragment in cases:
            with self.subTest(fields=fields):
                result = self.assert_failure("create", "-", "invalid.pptx", "--dry-run", payload={
                    "schema": "psl.pptx.v1", "slides": [{**slides[index], **fields}]})
                self.assertIn(fragment, str(result))
        for field, value in (("progress", True), ("progress", 1.1), ("trend", []), ("icon", None)):
            with self.subTest(field=field, value=value):
                result = self.assert_failure("create", "-", "invalid.pptx", "--dry-run", payload={
                    "schema": "psl.pptx.v1", "slides": [{"layout": "metrics", "title": "指标",
                    "metrics": [{"label": "指标", "value": "1", field: value}]}]})
                self.assertIn(field, str(result))

        crowded = deepcopy(slides)
        long = "较长的内容用于检查溢出" * 80
        crowded[0]["steps"][0]["detail"] = long
        crowded[1]["layers"][0]["items"][0] = long
        crowded[2]["quadrants"][0]["detail"] = long
        crowded[3]["stages"][0]["detail"] = long
        crowded[4]["left"]["bullets"] = [long] * 8
        crowded[5]["subtitle"] = long
        process, result = self.invoke("create", "-", "crowded.pptx", "--dry-run", payload={
            "schema": "psl.pptx.v1", "slides": crowded})
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual({item["slide"] for item in result["layout_warnings"]}, set(range(1, 7)))
        self.assertTrue(any(item["code"] == "bullets_overflow" for item in result["layout_warnings"]))

    def _deck(self, theme: str = "business_blue") -> dict:
        return {
            "schema": "psl.pptx.v1",
            "title": "经营汇报 & <季度总结>",
            "theme": theme,
            "slides": [
                {
                    "layout": "cover",
                    "title": "2026 Q3 经营分析 & 行动计划",
                    "subtitle": "来自 WPS 文本与 ET 指标汇总",
                    "meta": "汇报人：经营分析组 · 2026-11",
                    "notes": "开场说明 & 总体背景",
                },
                {
                    "layout": "section",
                    "section_number": "01",
                    "title": "核心业绩指标",
                    "subtitle": "收入、利润与客户增长概览",
                },
                {
                    "layout": "bullets",
                    "title": "重点结论 <R&D & 交付>",
                    "subtitle": "自动换行与特殊字符转义验证",
                    "bullets": [
                        "整体营收同比增长 18.4%，其中核心产品线贡献超过 65% 的增量收入并保持稳定现金流。",
                        "重点客户留存率 > 92% & 续约周期缩短 12 天，\"标杆项目\" 交付质量评分达 4.8/5.0。",
                    ],
                    "summary": "结论：收入结构持续优化，交付效率提升",
                },
                {
                    "layout": "two_column",
                    "title": "优势与待改进项",
                    "left": {"heading": "主要亮点", "bullets": ["重点区域增速 +24%", "高毛利产品占比提升"]},
                    "right": {"heading": "风险与对策", "bullets": ["二线渠道库存偏高", "Q4 加强回款考核"]},
                },
                {
                    "layout": "metrics",
                    "title": "关键经营指标卡",
                    "metrics": [
                        {"label": "营业收入", "value": "1.28 亿", "delta": "+18.4%", "note": "超预算 4.2%"},
                        {"label": "毛利率", "value": "42.6%", "delta": "+1.8pp"},
                        {"label": "活跃客户", "value": 3420, "note": "净增 310 家"},
                    ],
                    "bullets": ["核心指标均按计划推进"],
                },
                {
                    "layout": "table",
                    "title": "区域达成明细表",
                    "columns": ["区域", "目标(万元)", "实际(万元)", "达成率"],
                    "rows": [["华东", 5000, 5420, "108.4%"], ["华南", 3200, 3150, "98.4%"]],
                    "summary": "华东区域超额完成季度目标",
                },
                {
                    "layout": "chart",
                    "title": "季度收入趋势与解读",
                    "chart": {
                        "type": "column",
                        "categories": ["Q1", "Q2", "Q3"],
                        "series": [{"name": "收入", "values": [95, 110, 128]}],
                    },
                    "bullets": ["连续三个季度保持环比正增长", "Q3 创近一年新高"],
                },
            ],
        }

    def test_card_layouts_fit_actual_content_and_dense_metrics_read_back(self) -> None:
        from pptx_core.slide_composer import compose_layout_slide

        sparse = [
            {"layout": "two_column", "title": "双栏",
             "left": {"heading": "亮点", "bullets": ["稳定运行", "服务升级"]},
             "right": {"heading": "展望", "bullets": ["扩大覆盖"]}},
            {"layout": "cards", "title": "卡片", "cards": [
                {"heading": "进展", "body": "现有功能保持可用"},
                {"heading": "计划", "body": "后续功能分批验证"},
            ]},
            {"layout": "timeline", "title": "路线", "steps": [
                {"title": "启动", "detail": "确定实施路径"}, {"title": "执行", "detail": "按批次回归"},
            ]},
            {"layout": "metrics", "title": "指标", "metrics": [
                {"label": "样本量", "value": 286}, {"label": "覆盖率", "value": "98.6%"},
            ]},
        ]
        dense = {
            "layout": "metrics", "title": "全量指标验证\n高密度场景第二行",
            "subtitle": "必须保留业务版式\n支持两行副标题", "summary": "结论：保留总结与页脚安全边距",
            "bullets": ["单独核对下排指标明细不与此条要点相交"],
            "metrics": [{"label": f"指标{i}", "value": f"{i},460.00", "delta": "+9%",
                         "note": f"上半段{i}\n下半段{i}"} for i in range(1, 7)],
        }
        dense_warnings = []
        ns = {"s": "http://www.w3.org/2000/svg"}
        for index, slide in enumerate([*sparse, dense], 1):
            svg = compose_layout_slide(slide, width=1280, height=720, theme="business_blue",
                                       slide_index=index, slide_count=5, native_objects=True,
                                       text_validator=lambda text, label, maximum: text, warnings_out=dense_warnings)
            tree = ET.fromstring(svg)
            rects = [r for r in tree.findall("s:rect", ns)
                     if r.get("stroke") and float(r.get("height")) > 60]
            if slide is not dense:
                self.assertTrue(rects)
                self.assertTrue(all(float(r.get("height")) < 220 for r in rects))
                self.assertTrue(all(float(r.get("y")) > 200 for r in rects))
            else:
                self.assertEqual(len(rects), 6)
                text = {span.text: float(span.get("y")) for span in tree.findall(".//s:tspan", ns)}
                for idx, card in enumerate(rects, 1):
                    self.assertLess(text[f"下半段{idx}"] + 7, float(card.get("y")) + float(card.get("height")))
                lower_edge = max(float(card.get("y")) + float(card.get("height")) for card in rects)
                self.assertLess(lower_edge, text[dense["bullets"][0]])
                self.assertLess(text[dense["bullets"][0]], text[dense["summary"]])
        self.assertEqual(dense_warnings, [])
        proc, result = self.invoke("create", "-", "adaptive.pptx", "--readback",
                                   payload={"schema": "psl.pptx.v1", "slides": [*sparse, dense]})
        self.assertEqual(proc.returncode, 0, result)
        self.assertEqual(result["readback"]["slide_count"], 5)
        self.assertFalse(result.get("layout_warnings"))
        proc, inspected = self.invoke("inspect", "adaptive.pptx", "--slides", "5")
        self.assertEqual(proc.returncode, 0, inspected)
        joined = "\n".join(inspected["slides"][0]["text"])
        self.assertIn("下半段6", joined)
        self.assertIn(dense["bullets"][0], joined)

    def test_dark_pie_defaults_to_category_legend_and_percent_labels(self) -> None:
        for name, options, legend, label_flag in (
            ("default", {}, "b", "showPercent"),
            ("none", {"show_legend": False, "data_labels": False}, None, None),
            ("custom", {"legend_position": "top", "dataLabels": {"show_value": True}}, "t", "showVal"),
        ):
            with self.subTest(name=name):
                chart = {"type": "pie", "categories": ["结算", "投融资", "授信", "资金", "其他"],
                         "series": [{"name": "占比", "values": [35, 26, 19, 13, 7]}], **options}
                payload = {"schema": "psl.pptx.v1", "theme": "slate_dark",
                           "slides": [{"layout": "chart", "title": "五类业务占比", "chart": chart}]}
                proc, result = self.invoke("create", "-", name + ".pptx", payload=payload)
                self.assertEqual(proc.returncode, 0, result)
                archive = parts((self.root / (name + ".pptx")).read_bytes())
                chart_path, = [key for key in archive if key.startswith("ppt/charts/chart") and key.endswith(".xml")]
                tree = ET.fromstring(archive[chart_path])
                pos = tree.find(".//c:legend/c:legendPos", NAMESPACES)
                self.assertEqual(pos.get("val") if pos is not None else None, legend)
                labels = tree.find(".//c:pieChart/c:dLbls", NAMESPACES)
                if not label_flag:
                    self.assertIsNone(labels)
                    continue
                self.assertEqual(labels.find("c:" + label_flag, NAMESPACES).get("val"), "1")
                if label_flag == "showPercent":
                    self.assertEqual(labels.find("c:showVal", NAMESPACES).get("val"), "0")
                    self.assertEqual(labels.find("c:dLblPos", NAMESPACES).get("val"), "outEnd")
                    rgb = labels.find(".//a:srgbClr", NAMESPACES)
                    self.assertEqual(rgb.get("val"), "F8FAFC")

    def test_pie_ink_contrasts_with_explicit_area_fill_and_preserves_style(self) -> None:
        for name, theme, style, ink in (
            ("dark", "business_blue", {"chartAreaFill": "#0F172A"}, "FFFFFF"),
            ("light", "slate_dark", {"chart_fill": "#FFFFFF"}, "000000"),
            ("explicit", "business_blue", {"chart_fill": "#0F172A", "textColor": "#FEDCBA"}, "FEDCBA"),
        ):
            with self.subTest(name=name):
                chart = {"type": "pie", "title": "原生图表标题", "categories": ["结算", "投融资", "授信", "资金", "其他"],
                         "series": [{"name": "占比", "values": [35, 26, 19, 13, 7]}], "style": style}
                payload = {"schema": "psl.pptx.v1", "theme": theme,
                           "slides": [{"layout": "chart", "title": "业务占比", "chart": chart}]}
                proc, result = self.invoke("create", "-", name + ".pptx", payload=payload)
                self.assertEqual(proc.returncode, 0, result)
                archive = parts((self.root / (name + ".pptx")).read_bytes())
                chart_path, = [key for key in archive if key.startswith("ppt/charts/chart") and key.endswith(".xml")]
                tree = ET.fromstring(archive[chart_path])
                for section in ("title", "legend", "dLbls"):
                    rgb = tree.find(f".//c:{section}//a:srgbClr", NAMESPACES)
                    self.assertEqual(rgb.get("val"), ink, section)

    def test_chart_layout_defaults_to_legend_only_for_multiple_series(self) -> None:
        single = {"name": "读取解析量", "values": [95, 110]}
        multi = [single, {"name": "新建编辑量", "values": [52, 60]}]
        cases = (
            ("single", [single], {}, None, False),
            ("multi", multi, {}, "b", False),
            ("hide", multi, {"show_legend": False}, None, False),
            ("styleno", multi, {"style": {"show_legend": False}}, None, False),
            ("options", multi, {"legend_position": "top", "data_labels": {"show_value": True}}, "t", True),
        )
        for name, series, options, legend_position, labels_enabled in cases:
            with self.subTest(name=name):
                deck = {
                    "schema": "psl.pptx.v1",
                    "slides": [{
                        "layout": "chart",
                        "title": "季度业务量",
                        "chart": {"type": "column", "categories": ["第一季度", "第二季度"], "series": series, **options},
                    }],
                }
                _, result = self.invoke("create", "-", name + ".pptx", payload=deck)
                self.assertTrue(result["ok"], result)
                archive = parts((self.root / (name + ".pptx")).read_bytes())
                chart_path, = [key for key in archive if key.startswith("ppt/charts/chart") and key.endswith(".xml")]
                chart = ET.fromstring(archive[chart_path])
                legend = chart.find(".//c:legend", NAMESPACES)
                if legend_position is None:
                    self.assertIsNone(legend)
                else:
                    self.assertIsNotNone(legend)
                    self.assertEqual(legend.find("c:legendPos", NAMESPACES).get("val"), legend_position)
                    self.assertEqual(legend.find("c:overlay", NAMESPACES).get("val"), "0")
                labels = chart.findall(".//c:dLbls/c:showVal", NAMESPACES)
                self.assertEqual(any(node.get("val") == "1" for node in labels), labels_enabled)

    def test_all_layouts_and_readback_roundtrip(self) -> None:
        process, result = self.invoke("create", "-", "composed.pptx", "--readback", payload=self._deck())
        self.assertEqual(process.returncode, 0, result)
        self.assertEqual(result["slide_count"], 7)
        self.assertEqual(result["structural_validation"], "passed")
        readback = result["readback"]
        self.assertTrue(readback["verified"])
        self.assertTrue(readback["sha256_match"])
        self.assertEqual(readback["sha256"], result["sha256"])
        self.assertEqual(readback["slide_count"], 7)
        self.assertEqual(readback["title"], "经营汇报 & <季度总结>")
        self.assertEqual(len(readback["slides"]), 7)
        self.assertIn("2026 Q3 经营分析", readback["slides"][0]["first_text"])

        archive_parts = parts((self.root / "composed.pptx").read_bytes())
        table_slide = ET.fromstring(archive_parts["ppt/slides/slide6.xml"])
        self.assertEqual(len(table_slide.findall(".//a:tbl", NAMESPACES)), 1)
        self.assertIn("108.4%", [n.text for n in table_slide.findall(".//a:t", NAMESPACES)])
        chart_xmls = [n for n in archive_parts if n.startswith("ppt/charts/chart") and n.endswith(".xml")]
        self.assertEqual(len(chart_xmls), 1)
        chart = ET.fromstring(archive_parts[chart_xmls[0]])
        self.assertEqual([n.text for n in chart.findall(".//c:numCache/c:pt/c:v", NAMESPACES)], ["95", "110", "128"])
        self.assertEqual(len([n for n in archive_parts if n.endswith(".xlsx")]), 1)

        _, inspected = self.invoke("inspect", "composed.pptx")
        self.assertEqual(inspected["sha256"], readback["sha256"])
        self.assertEqual(inspected["coverage"]["view"], "compact")
        self.assertEqual(inspected["slides"][5]["tables"][0]["rows"][1][2], "5420")
        self.assertEqual(inspected["slides"][6]["charts"][0]["series"][0]["values"]["values"][2], "128")
        _, std_inspected = self.invoke("inspect", "composed.pptx", "--view", "standard")
        self.assertEqual(std_inspected["slides"][5]["tables"][0]["rows"][1]["cells"][2]["text"], "5420")
        self.assertEqual(std_inspected["slides"][6]["charts"][0]["series"][0]["values"]["points"][2]["value"], "128")

    def test_all_themes_and_default_create_compatibility(self) -> None:
        for theme in ("business_blue", "slate_dark", "executive_light", "emerald_clean"):
            deck = {
                "schema": "psl.pptx.v1",
                "theme": theme,
                "slides": [{"layout": "cover", "title": f"Theme {theme}"}],
            }
            process, result = self.invoke("create", "-", f"theme-{theme}.pptx", payload=deck)
            self.assertEqual(process.returncode, 0, result)
            self.assertNotIn("readback", result)

    def test_layout_validation_rejects_invalid_inputs(self) -> None:
        bad_theme = {"schema": "psl.pptx.v1", "theme": "neon_rainbow", "slides": [{"layout": "cover", "title": "T"}]}
        self.assertEqual(self.assert_failure("create", "-", "bad1.pptx", payload=bad_theme)["error"]["code"], "invalid_input")

        bad_layout = {"schema": "psl.pptx.v1", "slides": [{"layout": "carousel", "title": "T"}]}
        self.assertEqual(self.assert_failure("create", "-", "bad2.pptx", payload=bad_layout)["error"]["code"], "invalid_input")

        old_title_layout = {"schema": "psl.pptx.v1", "slides": [{"layout": "title", "title": "T"}]}
        title_error = self.assert_failure("create", "-", "bad-title-layout.pptx", payload=old_title_layout)
        self.assertEqual(title_error["error"]["code"], "invalid_input")
        self.assertIn("layout 'cover'", title_error["error"]["message"])
        self.assertIn("'title' field", title_error["error"]["message"])

        bad_field = {"schema": "psl.pptx.v1", "slides": [{"layout": "cover", "title": "T", "bullets": ["x"]}]}
        self.assertEqual(self.assert_failure("create", "-", "bad3.pptx", payload=bad_field)["error"]["code"], "invalid_input")

        for invalid_table_field in ("table", "headers"):
            table_error = self.assert_failure(
                "create", "-", f"bad-table-{invalid_table_field}.pptx",
                payload={
                    "schema": "psl.pptx.v1",
                    "slides": [{
                        "layout": "table", "title": "T", invalid_table_field: ["A"],
                        "columns": ["A"], "rows": [["value"]],
                    }],
                },
            )
            self.assertEqual(table_error["error"]["code"], "invalid_input")
            self.assertIn("unsupported fields", table_error["error"]["message"])
            self.assertIn("slide-level 'columns' and 'rows'", table_error["error"]["message"])

        mixed = {"schema": "psl.pptx.v1", "slides": [{"layout": "cover", "title": "T", "svg": "<svg/>"}]}
        self.assertEqual(self.assert_failure("create", "-", "bad4.pptx", payload=mixed)["error"]["code"], "invalid_input")

        bad_ctrl = {"schema": "psl.pptx.v1", "slides": [{"layout": "bullets", "title": "T", "bullets": ["bad\x0bchar"]}]}
        msg = self.assert_failure("create", "-", "bad5.pptx", payload=bad_ctrl)["error"]["message"]
        self.assertIn("U+000B", msg)

        no_native = {
            "schema": "psl.pptx.v1",
            "native_objects": False,
            "slides": [{"layout": "table", "title": "T", "rows": [["A"]]}],
        }
        self.assertEqual(self.assert_failure("create", "-", "bad6.pptx", payload=no_native)["error"]["code"], "invalid_input")

        both_flags = self.assert_failure("create", "-", "bad7.pptx", "--dry-run", "--readback", payload=self._deck())
        self.assertEqual(both_flags["error"]["code"], "invalid_arguments")

        for bad_payload in (
            {"schema": "psl.pptx.v1", "slides": [{"layout": "cards", "title": "T", "cards": [{"heading": "Only one"}]}]},
            {"schema": "psl.pptx.v1", "slides": [{"layout": "cards", "title": "T", "cards": [{"heading": "A"}] * 5}]},
            {"schema": "psl.pptx.v1", "slides": [{"layout": "cards", "title": "T", "cards": [{"heading": "A", "unknown": 1}, {"heading": "B"}]}]},
            {"schema": "psl.pptx.v1", "slides": [{"layout": "timeline", "title": "T", "steps": [{"title": "Only one"}]}]},
            {"schema": "psl.pptx.v1", "slides": [{"layout": "timeline", "title": "T", "steps": [{"title": "S"}] * 7}]},
            {"schema": "psl.pptx.v1", "slides": [{"layout": "timeline", "title": "T", "steps": [{"title": "A", "extra": 1}, {"title": "B"}]}]},
            {"schema": "psl.pptx.v1", "sanitize_control_chars": "yes", "slides": [{"layout": "cover", "title": "T"}]},
        ):
            self.assertEqual(self.assert_failure("create", "-", "bad8.pptx", payload=bad_payload)["error"]["code"], "invalid_input")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_cover_and_table_layouts_accept_slide_level_fields(self) -> None:
        deck = {
            "schema": "psl.pptx.v1",
            "slides": [
                {"layout": "cover", "title": "季度汇报"},
                {
                    "layout": "table",
                    "title": "项目进度",
                    "columns": ["项目", "状态"],
                    "rows": [["示例项目", "已完成"]],
                },
            ],
        }
        process, result = self.invoke("create", "-", "valid-layouts.pptx", "--readback", payload=deck)
        self.assertEqual(process.returncode, 0, result)
        self.assertTrue(result["readback"]["verified"])
        archive_parts = parts((self.root / "valid-layouts.pptx").read_bytes())
        first_slide = ET.fromstring(archive_parts["ppt/slides/slide1.xml"])
        table_slide = ET.fromstring(archive_parts["ppt/slides/slide2.xml"])
        self.assertIn("季度汇报", [node.text for node in first_slide.findall(".//a:t", NAMESPACES)])
        self.assertIn("项目", [node.text for node in table_slide.findall(".//a:t", NAMESPACES)])
        self.assertIn("示例项目", [node.text for node in table_slide.findall(".//a:t", NAMESPACES)])

    def test_table_redistributes_space_for_long_unbroken_filenames(self) -> None:
        filename = "bank_big4_2026_governance_deck.dps"
        longer_filename = "cn_gov_procurement_change_design.pptx"
        slide = {"layout": "table", "title": "格式核验", "columns": ["文件", "格式", "状态", "备注"],
                 "rows": [[filename, "DPS", "已读", "正文"],
                          [longer_filename, "PPTX", "兼容 partial", "80页，本地链接省略17处，部分EMF媒体跳过"]],
                 "bullets": ["核对格式与覆盖"]}
        control = {**slide, "rows": [["报告", "DPS", "已读", "正文"]]}
        proc, result = self.invoke("create", "-", "widths.pptx", "--readback",
                                   payload={"schema": "psl.pptx.v1", "slides": [slide, control]})
        self.assertEqual(proc.returncode, 0, result)
        archive_parts = parts((self.root / "widths.pptx").read_bytes())
        root = ET.fromstring(archive_parts["ppt/slides/slide1.xml"])
        widths = [int(col.get("w")) for col in root.findall(".//a:tblGrid/a:gridCol", NAMESPACES)]
        short_root = ET.fromstring(archive_parts["ppt/slides/slide2.xml"])
        short = [int(col.get("w")) for col in short_root.findall(".//a:tblGrid/a:gridCol", NAMESPACES)]
        self.assertEqual(len(widths), 4)
        self.assertAlmostEqual(sum(widths), sum(short), delta=4)
        self.assertLessEqual(max(short) - min(short), 1)
        self.assertGreater(widths[0], short[0] * 1.5)
        self.assertGreaterEqual(widths[0] / 9525, len(longer_filename) * 15 * 0.56 + 2 * 9.6)
        self.assertGreaterEqual(min(widths), short[0] * 0.60)
        table = root.find(".//p:graphicFrame/p:xfrm", NAMESPACES)
        top = table.find("a:off", NAMESPACES).get("y")
        table_x = int(table.find("a:off", NAMESPACES).get("x"))
        panel = next(transform for transform in root.findall(".//p:sp/p:spPr/a:xfrm", NAMESPACES)
                     if transform.find("a:off", NAMESPACES).get("y") == top
                     and int(transform.find("a:off", NAMESPACES).get("x")) > table_x)
        table_height = int(table.find("a:ext", NAMESPACES).get("cy"))
        self.assertLess(int(panel.find("a:ext", NAMESPACES).get("cy")), table_height / 2)
        text = [n.text for n in root.findall(".//a:t", NAMESPACES)]
        self.assertIn(filename, text)
        self.assertIn(longer_filename, text)
        self.assertIn("核对格式与覆盖", text)

    def test_cards_timeline_table_bullets_and_theme_styling(self) -> None:
        deck = {
            "schema": "psl.pptx.v1",
            "title": "深色主题专项汇报",
            "theme": "slate_dark",
            "slides": [
                {
                    "layout": "cards",
                    "title": "三大核心举措",
                    "cards": [
                        {"badge": "举措一", "heading": "降本增效", "body": "压缩非核心采购支出", "bullets": ["云资源利用率提升至 78%"]},
                        {"badge": "举措二", "heading": "产品升级", "bullets": ["上线自动化报表模块", "响应延迟降低 45%"]},
                        {"heading": "客户深耕", "body": "聚焦头部客户续约与增购"},
                    ],
                    "summary": "三项举措协同推进 Q4 目标达成",
                },
                {
                    "layout": "timeline",
                    "title": "项目实施路线图",
                    "steps": [
                        {"step": "M1", "title": "需求调研", "detail": "完成业务访谈与指标对齐"},
                        {"title": "方案评审", "detail": "冻结接口与数据结构"},
                        {"title": "灰度上线", "detail": "重点区域试点验证"},
                        {"step": "M4", "title": "全面推广", "detail": "覆盖全量业务单元"},
                    ],
                },
                {
                    "layout": "table",
                    "title": "分区域预算执行",
                    "columns": ["区域", "预算", "实际"],
                    "rows": [["华东", 500, 540], ["华南", 300, 295], ["华北", 200, 218]],
                    "bullets": ["华东、华北均超额完成", "华南受季节性因素影响略低于预算"],
                },
                {
                    "layout": "chart",
                    "title": "月度趋势",
                    "chart": {"type": "line", "categories": ["10月", "11月", "12月"], "series": [{"name": "增速", "values": [12, 18, 24]}]},
                },
            ],
        }
        process, result = self.invoke("create", "-", "styled.pptx", "--readback", payload=deck)
        self.assertEqual(process.returncode, 0, result)
        self.assertNotIn("sanitized_control_chars", result)
        self.assertEqual(result["readback"]["slide_count"], 4)
        archive_parts = parts((self.root / "styled.pptx").read_bytes())
        table_xml = archive_parts["ppt/slides/slide3.xml"].decode("utf-8")
        self.assertIn("38BDF8", table_xml)
        self.assertIn("273549", table_xml)
        self.assertIn("华东、华北均超额完成", table_xml)
        chart_xml_name = next(n for n in archive_parts if n.startswith("ppt/charts/chart") and n.endswith(".xml"))
        chart_xml = archive_parts[chart_xml_name].decode("utf-8")
        self.assertIn("38BDF8", chart_xml)
        self.assertIn("F8FAFC", chart_xml)

    def test_sanitize_control_chars_opt_in_and_default_rejection(self) -> None:
        dirty_deck = {
            "schema": "psl.pptx.v1",
            "title": "含控制符\x0b标题",
            "slides": [
                {"layout": "bullets", "title": "要点", "bullets": ["第一条\x0c内容"], "notes": "备注\x0b一"},
                {"layout": "table", "title": "明细", "columns": ["列\x0bA"], "rows": [["值\x0c1"]]},
                {"layout": "chart", "title": "趋势", "chart": {"type": "column", "categories": ["Q1\x0b"], "series": [{"name": "S1", "values": [10]}]}},
            ],
        }
        default_fail = self.assert_failure("create", "-", "dirty-fail.pptx", payload=dirty_deck)
        self.assertEqual(default_fail["error"]["code"], "invalid_input")
        self.assertIn("U+000B", default_fail["error"]["message"])

        clean_deck = {**dirty_deck, "sanitize_control_chars": True}
        dry_proc, dry_res = self.invoke("create", "-", "dirty-dry.pptx", "--dry-run", payload=clean_deck)
        self.assertEqual(dry_proc.returncode, 0, dry_res)
        self.assertEqual(dry_res["sanitized_control_chars"], 6)

        proc, res = self.invoke("create", "-", "dirty-ok.pptx", "--readback", payload=clean_deck)
        self.assertEqual(proc.returncode, 0, res)
        self.assertEqual(res["sanitized_control_chars"], 6)
        self.assertTrue(res["readback"]["verified"])
        _, inspected = self.invoke("inspect", "dirty-ok.pptx")
        self.assertEqual(inspected["title"], "含控制符 标题")
        self.assertEqual(inspected["slides"][0]["notes"], ["备注 一"])

    def test_image_layout_word_wrapping_and_layout_warnings(self) -> None:
        from pptx_core.slide_composer import _wrap_text
        wrapped = _wrap_text("Revenue reached 2026-Q3 target of 18.5% in APAC", 140.0, 18.0)
        joined_tokens = [token for line in wrapped for token in line.split()]
        for word in ("Revenue", "reached", "2026-Q3", "18.5%", "APAC"):
            self.assertIn(word, joined_tokens)

        (self.root / "arch.png").write_bytes(test_workflow.image_png())
        img_deck = {
            "schema": "psl.pptx.v1",
            "title": "图文汇报",
            "slides": [
                {"layout": "image", "title": "系统架构图", "image_path": "arch.png", "caption": "生产拓扑图",
                 "bullets": ["核心链路双活部署", "延迟稳定在 20ms 内"]},
                {"layout": "image", "title": "全屏截图", "image_path": "arch.png", "fit": "slice"},
            ],
        }
        proc, res = self.invoke("create", "-", "img.pptx", "--readback", payload=img_deck)
        self.assertEqual(proc.returncode, 0, res)
        self.assertNotIn("layout_warnings", res)
        self.assertEqual(res["readback"]["slides"][0]["objects"]["images"], 1)
        self.assertEqual(res["readback"]["slides"][1]["objects"]["images"], 1)
        img_parts = parts((self.root / "img.pptx").read_bytes())
        self.assertTrue(any(p.startswith("ppt/media/") and data == test_workflow.image_png() for p, data in img_parts.items()))

        bad_fit = {"schema": "psl.pptx.v1", "slides": [{"layout": "image", "title": "T", "image_path": "arch.png", "fit": "cover"}]}
        self.assertEqual(self.assert_failure("create", "-", "bad-fit.pptx", payload=bad_fit)["error"]["code"], "invalid_input")
        missing_img = {"schema": "psl.pptx.v1", "slides": [{"layout": "image", "title": "T", "image_path": "missing.png"}]}
        self.assertEqual(self.assert_failure("create", "-", "miss-img.pptx", payload=missing_img)["error"]["code"], "input_missing")

        overflow_deck = {
            "schema": "psl.pptx.v1",
            "slides": [{
                "layout": "bullets",
                "title": "这是一段非常非常长的标题用于验证标题超过两行后是否会向调用方返回截断警告而非静默丢弃末尾文字" * 2,
                "bullets": [f"要点 {i}: " + ("详细说明内容" * 12) for i in range(1, 18)],
                "summary": "这是一句超过单行容量的总结文字" * 8,
            }],
        }
        dry_p, dry_w = self.invoke("create", "-", "warn-dry.pptx", "--dry-run", payload=overflow_deck)
        self.assertEqual(dry_p.returncode, 0, dry_w)
        codes = {item["code"] for item in dry_w["layout_warnings"]}
        self.assertEqual(codes, {"text_truncated", "bullets_overflow"})
        cr_p, cr_w = self.invoke("create", "-", "warn.pptx", payload=overflow_deck)
        self.assertEqual(cr_p.returncode, 0, cr_w)
        self.assertEqual(cr_w["layout_warnings"], dry_w["layout_warnings"])

    def test_p0_warnings_single_pass_readback_and_error_aggregation(self) -> None:
        from pptx_core import runtime

        warn_deck = {
            "schema": "psl.pptx.v1",
            "slides": [
                {"layout": "section", "section_number": "核心章节指标体系与跨区域业务增长全景分析" * 3, "title": "S1"},
                {"layout": "cards", "title": "Cards", "cards": [
                    {"badge": "重点专项" * 15, "heading": "H1"},
                    {"heading": "H2"},
                ]},
                {"layout": "timeline", "title": "Timeline", "steps": [
                    {"step": "STEP-VERY-LONG-PILL", "title": "T1"},
                    {"title": "T2"},
                ]},
                {"layout": "metrics", "title": "Metrics", "metrics": [
                    {
                        "label": "核心业务年度累计同比增长率及区域贡献指标名称超长测试文本",
                        "value": "999999999999999999999999999",
                        "delta": "+99.9% YoY",
                        "note": "对比说明细节文字" * 12,
                    },
                    {"label": "M2", "value": "100"},
                    {"label": "M3", "value": "200"},
                ]},
                {"layout": "table", "title": "Tall Table", "columns": ["A", "B"], "rows": [[str(i), "v"] for i in range(27)]},
                {"layout": "table", "title": "Wide Table", "columns": [f"C{i}" for i in range(16)],
                 "rows": [[str(i) for i in range(16)]], "bullets": ["Compact right panel"]},
            ],
        }
        dry_p, dry_res = self.invoke("create", "-", "p0-warn.pptx", "--dry-run", payload=warn_deck)
        self.assertEqual(dry_p.returncode, 0, dry_res)
        warnings = dry_res["layout_warnings"]
        warn_pairs = {(item["slide"], item["field"], item["code"]) for item in warnings}
        for expected in (
            (1, "section_number", "text_truncated"),
            (2, "cards[1].badge", "text_truncated"),
            (3, "steps[1].step", "text_truncated"),
            (4, "metrics[1].label", "text_truncated"),
            (4, "metrics[1].value", "text_truncated"),
            (4, "metrics[1].detail", "text_truncated"),
            (5, "table", "table_crowded"),
            (6, "table", "table_crowded"),
        ):
            self.assertIn(expected, warn_pairs, warnings)
        crowded = [item for item in warnings if item["code"] == "table_crowded"]
        self.assertEqual(crowded[0]["rows"], 28)
        self.assertGreater(crowded[1]["columns"], 15)

        normal_table = {"schema": "psl.pptx.v1", "slides": [
            {"layout": "table", "title": "Normal", "columns": ["A", "B", "C"], "rows": [["1", "2", "3"], ["4", "5", "6"]]}
        ]}
        norm_p, norm_res = self.invoke("create", "-", "p0-norm.pptx", "--dry-run", payload=normal_table)
        self.assertEqual(norm_p.returncode, 0, norm_res)
        self.assertNotIn("layout_warnings", norm_res)

        cfg_path = self.root / "in.json"
        cfg_path.write_text(json.dumps(self._deck(), ensure_ascii=False), encoding="utf-8")
        previous_cwd = Path.cwd()
        try:
            os.chdir(self.root)
            with patch.object(runtime, "inspect_presentation", wraps=runtime.inspect_presentation) as mock_inspect, \
                 patch.object(runtime, "validate_presentation", wraps=runtime.validate_presentation) as mock_validate:
                res = runtime.create("in.json", "singlepass.pptx", readback=True)
            self.assertEqual(mock_inspect.call_count, 1)
            self.assertEqual(mock_validate.call_count, 0)
            self.assertTrue(res["readback"]["verified"])
            self.assertTrue(res["readback"]["sha256_match"])

            orig_read_limited = runtime.read_limited

            def tampered_read(path: Path, maximum: int) -> bytes:
                if path.suffix == ".pptx":
                    return b"tampered-pptx-bytes"
                return orig_read_limited(path, maximum)

            with patch.object(runtime, "read_limited", side_effect=tampered_read):
                with self.assertRaises(runtime.TaskError) as ctx:
                    runtime.create("in.json", "tampered.pptx", readback=True)
            self.assertEqual(ctx.exception.code, "write_failed")
        finally:
            os.chdir(previous_cwd)

        bad_svg = (
            f'<svg xmlns="{test_workflow.SVG_NS}" viewBox="0 0 1280 720">'
            '<rect x="10" y="10" width="100" height="100" fill="url(#missing-grad)"/></svg>'
        )
        agg_deck = {"schema": "psl.pptx.v1", "slides": [
            {"svg": bad_svg}, {"layout": "cover", "title": "Valid Middle Slide"}, {"svg": bad_svg},
        ]}
        agg_fail = self.assert_failure("create", "-", "agg3.pptx", payload=agg_deck)
        self.assertEqual(agg_fail["error"]["code"], "conversion_or_validation_failed")
        self.assertIn("2 slide conversion errors:", agg_fail["error"]["message"])
        self.assertIn("Slide 1:", agg_fail["error"]["message"])
        self.assertIn("Slide 3:", agg_fail["error"]["message"])

        early_fail = self.assert_failure("create", "-", "agg12.pptx", payload={
            "schema": "psl.pptx.v1", "slides": [{"svg": bad_svg}] * 12,
        })
        self.assertEqual(early_fail["error"]["code"], "conversion_or_validation_failed")
        self.assertIn("10+ slide conversion errors (stopped early):", early_fail["error"]["message"])
        self.assertIn("Slide 10:", early_fail["error"]["message"])
        self.assertNotIn("Slide 11:", early_fail["error"]["message"])

        use_bad_svg = (
            f'<svg xmlns="{test_workflow.SVG_NS}" viewBox="0 0 1280 720">'
            '<defs><g id="bad-ref"><rect x="0" y="0" width="20" height="20" fill="url(#missing-grad)"/></g></defs>'
            '<use href="#bad-ref"/></svg>'
        )
        use_fail = self.assert_failure("create", "-", "usebad.pptx", payload={"schema": "psl.pptx.v1", "slides": [{"svg": use_bad_svg}]})
        self.assertEqual(use_fail["error"]["code"], "conversion_or_validation_failed")


if __name__ == "__main__":
    unittest.main()
