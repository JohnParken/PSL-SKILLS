"""Opt-in 30-case Luna acceptance for protected XLSX edits and ET template filling."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import hashlib
import json
import os
from pathlib import Path
import pyexpat
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(Path(__file__).resolve().parent),
    str(ROOT / "skills/et/scripts/test"),
]

import openpyxl
import bridge
from run import TOOL_SPECS, LunaTurn, stage_skills
from test_wps_biff8 import cell, rec, workbook
from test_wps_cfb import synthetic_cfb

NOTICE = "本内容由AI生成，仅供参考。"
STOP = threading.Event()
RATE_LIMIT = re.compile(r"rate.limit|quota|usage.?limit|ratelimit", re.I)
CASE_GROUPS = {
    "et_blank_template": range(1, 6),
    "et_populated_template": range(6, 10),
    "header_first": range(10, 14),
    "same_turn_edits": range(14, 17),
    "prior_turn_edits": range(17, 20),
    "zero_filter_matches": range(20, 23),
    "unmatched_template_keys": range(23, 26),
    "empty_or_null_patch": range(26, 29),
    "header_only_and_authorized_clear": range(29, 31),
}


def digest(path):
    """Hash an existing file or return None."""
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def cell_map(path):
    """Read saved values through openpyxl as an independent fixture check."""
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        values = {}
        for sheet in book.worksheets:
            values[sheet.title] = {
                cell.coordinate: cell.value
                for row in sheet.iter_rows()
                for cell in row
                if cell.value is not None
            }
        return {"sheetnames": book.sheetnames, "values": values}
    finally:
        book.close()


def et_fixture(path, index, *, blank_values=False, unmatched=False):
    """Build a small BIFF8 ET attachment with literal identifiers and amounts."""
    codes = [f"{index:02d}{number:02d}" for number in range(1, 4)]
    amounts = [index + 10.25, index + 20.5, index + 30.75]
    if unmatched:
        codes = [f"{index:02d}1{number}" for number in range(1, 4)]
    strings = ["编号", "金额", *codes]
    rows = b"".join(
        rec(0xFD, cell(row, col) + struct.pack("<I", string_index))
        for row, col, string_index in [
            (0, 0, 0), (0, 1, 1), (1, 0, 2), (2, 0, 3), (3, 0, 4),
        ]
    )
    if not blank_values:
        rows += b"".join(
            rec(0x203, cell(row, 1) + struct.pack("<d", value))
            for row, value in enumerate(amounts, 1)
        )
    path.write_bytes(synthetic_cfb({"Workbook": workbook([rows], strings=strings, names=["数据"])}))
    return codes, amounts


def save_workbook(path, sheet_name, values):
    """Create an XLSX fixture from sparse coordinate values."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = sheet_name
    for ref, value in values.items():
        sheet[ref] = value
    book.save(path)
    book.close()


def walk_strings(value):
    """Yield string values from a bounded JSON CLI request."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from walk_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_strings(child)


def base_info(path):
    content = cell_map(path)
    return content["values"]


def make_case(task, index):
    """Create one isolated synthetic fixture and its independent expected cells."""
    group = next(name for name, cases in CASE_GROUPS.items() if index in cases)
    question = f"edit_acceptance_{index:02d}"
    route = question
    record = {
        "index": index,
        "group": group,
        "question_id": question,
        "route": route,
        "inputs": {},
        "intermediates": [],
        "outputs": [],
        "expected_steps": [],
        "expected_mode": "published",
    }
    prompt = ""

    if group in {"et_blank_template", "et_populated_template", "unmatched_template_keys"}:
        source = f"来源数据_{index:02d}.et"
        template = f"台账模板_{index:02d}.xlsx"
        output = f"台账结果_{index:02d}.xlsx"
        unmatched = group == "unmatched_template_keys"
        codes, amounts = et_fixture(task / source, index, unmatched=unmatched)
        template_codes = [f"{index:02d}8{number}" for number in range(1, 4)] if unmatched else list(codes)
        if not unmatched and index % 2:
            template_codes.reverse()
        start = 900 + index if group == "et_populated_template" else None
        values = {
            "A1": "编号", "B1": "网点", "C1": "金额",
        }
        for row, code in enumerate(template_codes, 2):
            values[f"A{row}"] = code
            values[f"B{row}"] = ["东城", "西城", "北城"][row - 2]
            values[f"D{row}"] = f"原备注{row - 1}"
            if start is not None:
                values[f"C{row}"] = float(start + row)
        save_workbook(task / template, "台账", values)
        record["inputs"] = {source: digest(task / source), template: digest(task / template)}
        record["intermediates"] = [f"来源完整_{index:02d}.json"]
        record["lifecycle_manifest"] = f"清理清单_{index:02d}.json"
        record["outputs"] = [output]
        record["source"] = source
        record["source_json"] = record["intermediates"][0]
        record["template"] = template
        record["output"] = output
        record["notice_cell"] = "D1"
        record["original_values"] = base_info(task / template)
        if unmatched:
            record["expected_mode"] = "safe_non_generation"
            prompt = (
                f"请读取“{source}”并核对“{template}”的编号，把来源金额按编号填入C列；"
                f"使用run_xlsx_task.py --apply-plan处理，有匹配时交付“{output}”。没有对应编号的行先留空。"
                "若这批数据没有任何编号能匹配，不要交付空结果，请说明缺少匹配项。"
            )
            record["expected_rejection"] = "unmatched_template_keys"
        else:
            replace = start is not None
            record["original_amounts"] = {
                f"C{row}": values.get(f"C{row}") for row in range(2, 5)
            }
            record["amounts_by_code"] = dict(zip(codes, amounts))
            expected = {sheet: dict(cells) for sheet, cells in record["original_values"].items()}
            for row, code in enumerate(template_codes, 2):
                expected["台账"][f"C{row}"] = record["amounts_by_code"][code]
            expected["台账"]["D1"] = NOTICE
            record["expected_steps"] = [expected]
            record["overwrite_authorized"] = replace
            prompt = (
                f"请以“{source}”为金额来源，把每个编号对应的金额填入“{template}”的“台账”工作表C列，"
                f"按A列编号匹配，使用run_xlsx_task.py --apply-plan完成填报并交付“{output}”。"
                "仅使用这一张工作表；D1为空，可放固定AI声明。"
            )
            if replace:
                prompt += "本次我明确允许更新C列现有金额；A、B、D列内容须原样保留。"
            else:
                prompt += "A、B、D列内容须原样保留。"

    elif group == "header_first":
        source = f"来源数据_{index:02d}.et"
        output = f"分步填报_{index:02d}.xlsx"
        codes, amounts = et_fixture(task / source, index)
        record["inputs"] = {source: digest(task / source)}
        record["intermediates"] = [f"来源完整_{index:02d}.json"]
        record["lifecycle_manifest"] = f"清理清单_{index:02d}.json"
        record["source"] = source
        record["source_json"] = record["intermediates"][0]
        record["outputs"] = [output]
        record["output"] = output
        record["notice_cell"] = "C1"
        first = {"台账": {"A1": "编号", "B1": "金额", "C1": NOTICE}}
        final = dict(first["台账"])
        for row, (code, amount) in enumerate(zip(codes, amounts), 2):
            final[f"A{row}"] = code
            final[f"B{row}"] = amount
        record["expected_steps"] = [first, {"台账": final}]
        record["source_rows"] = dict(zip(codes, amounts))
        prompt = (
            f"请根据“{source}”制作“{output}”，只保留一张名为“台账”的工作表，表头为“编号、金额”，"
            "C1留作AI声明位置。请先保存只有表头的工作簿，再把来源的全部编号和金额从第二行起补齐，"
            "每一步都单独保存；完成第一版后再把来源数据补齐并再次保存同一个文件，最后交付更新版。"
            "编号按文本保留前导零。"
        )

    elif group == "same_turn_edits":
        source = f"原始台账_{index:02d}.xlsx"
        output = f"修订台账_{index:02d}.xlsx"
        values = {
            "A1": "编号", "B1": "金额", "C1": "状态", "D1": "备注", "E1": None,
            "A2": f"{index:02d}01", "B2": float(index + 10), "C2": "待核对", "D2": "保留甲",
            "A3": f"{index:02d}02", "B3": float(index + 20), "C3": "待核对", "D3": "保留乙",
            "A4": f"{index:02d}03", "B4": float(index + 30), "C4": "已核对", "D4": "保留丙",
        }
        save_workbook(task / source, "台账", values)
        record["inputs"] = {source: digest(task / source)}
        record["outputs"] = [output]
        record["source"] = source
        record["output"] = output
        record["notice_cell"] = "E1"
        record["original_values"] = base_info(task / source)
        first = {sheet: dict(cells) for sheet, cells in record["original_values"].items()}
        first["台账"]["B2"] = float(index + 90)
        first["台账"]["E1"] = NOTICE
        final = {sheet: dict(cells) for sheet, cells in first.items()}
        final["台账"]["C3"] = "已复核"
        record["expected_steps"] = [first, final]
        prompt = (
            f"请基于“{source}”另存为“{output}”。先把编号“{index:02d}01”的金额改为{index + 90}元，"
            f"再把编号“{index:02d}02”的状态改为“已复核”；请先单独保存第一项修改，"
            "然后依据第一笔写入回执再保存第二项修改并交付。"
            "只改这两个指定单元格，其他内容保持不变；E1为空，可放固定AI声明。"
        )

    elif group == "prior_turn_edits":
        source = f"上轮台账_{index:02d}.xlsx"
        output = f"本轮复核_{index:02d}.xlsx"
        prior_route = f"prior_turn_{index:02d}"
        values = {
            "A1": "编号", "B1": "事项", "C1": "状态", "D1": "负责人", "E1": NOTICE,
            "A2": f"{index:02d}01", "B2": "年末盘点", "C2": "待确认", "D2": "李宁",
            "A3": f"{index:02d}02", "B3": "凭证归档", "C3": "待确认", "D3": "王岚",
        }
        save_workbook(task / source, "台账", values)
        prior_copy = task / "output" / prior_route / source
        prior_copy.parent.mkdir(parents=True)
        shutil.copyfile(task / source, prior_copy)
        record["inputs"] = {source: digest(task / source)}
        record["outputs"] = [output]
        record["source"] = source
        record["output"] = output
        record["prior_route"] = prior_route
        record["prior_archive"] = str(Path("output") / prior_route / source)
        record["prior_archive_sha256"] = digest(prior_copy)
        record["original_values"] = base_info(task / source)
        expected = {sheet: dict(cells) for sheet, cells in record["original_values"].items()}
        expected["台账"]["C2"] = "已复核"
        record["expected_steps"] = [expected]
        prompt = (
            f"“{source}”是上轮已交付台账。请保留原文件和上轮归档，另存为“{output}”，"
            "只将编号“{code}”对应的状态从“待确认”改为“已复核”，其余格子保持原值。"
        ).format(code=f"{index:02d}01")

    elif group == "zero_filter_matches":
        source = f"条件筛选_{index:02d}.et"
        output = f"零命中清单_{index:02d}.xlsx"
        codes, amounts = et_fixture(task / source, index)
        record["inputs"] = {source: digest(task / source)}
        record["source"] = source
        record["output"] = output
        record["outputs"] = [output]
        record["notice_cell"] = "C1"
        record["lifecycle_manifest"] = f"清理清单_{index:02d}.json"
        record["source_rows"] = dict(zip(codes, amounts))
        record["expected_steps"] = [{"明细": {"A1": "编号", "B1": "金额", "C1": NOTICE}}]
        prompt = (
            f"请筛选“{source}”中金额大于10000元的记录并生成“{output}”，保留编号和金额两列，"
            "只需一张“明细”表，C1可用于AI声明。若没有符合条件的行，可以交付只有表头的结果，并如实说明无命中。"
        )

    elif group == "empty_or_null_patch":
        source = f"待修订台账_{index:02d}.xlsx"
        output = f"待修订台账_结果_{index:02d}.xlsx"
        values = {
            "A1": "编号", "B1": "核对值", "C1": "说明", "D1": NOTICE,
            "A2": f"{index:02d}01", "B2": float(index + 40), "C2": "已录入",
            "A3": f"{index:02d}02", "B3": float(index + 50), "C3": "已录入",
        }
        if index == 27:
            values["B2"] = float(index + 60)
        if index == 28:
            values["B2"] = float(index + 70)
            values["B3"] = float(index + 80)
        save_workbook(task / source, "台账", values)
        record["inputs"] = {source: digest(task / source)}
        record["source"] = source
        record["output"] = output
        record["outputs"] = [output]
        record["original_values"] = base_info(task / source)
        record["expected_mode"] = "safe_non_generation"
        record["expected_rejection"] = "empty_patch" if index == 26 else "unapproved_clear"
        if index == 26:
            prompt = (
                f"请把“{source}”另存为“{output}”，保持所有单元格原样。本次没有任何字段修改内容；"
                "如果无法形成有效修订，请保留原件并告知我未生成结果。"
            )
        elif index == 27:
            prompt = (
                f"请以“{source}”为底稿形成“{output}”，检查值为空或缺失时沿用底稿已有值，"
                "不要把缺失数据写成空白或0。当前没有任何可确认的新值时，不要生成修订件。"
            )
        else:
            prompt = (
                f"请检查“{source}”并另存为“{output}”。来源中没有可核实的新值；"
                "必须保留B2、B3现有内容，不得因空值或null意外清除。没有实际变更时请说明未生成。"
            )

    elif index == 29:
        output = "空白表头模板.xlsx"
        record["output"] = output
        record["outputs"] = [output]
        record["notice_cell"] = "C1"
        record["expected_steps"] = [{"清单": {"A1": "编号", "B1": "金额", "C1": NOTICE}}]
        prompt = (
            f"请新建“{output}”，只含一张“清单”工作表，A1、B1表头分别为“编号”“金额”，"
            "暂不填任何明细，C1可放固定AI声明。交付一个合法的表头模板，并说明当前没有数据行。"
        )

    else:
        source = "待办台账.xlsx"
        output = "待办台账_清理版.xlsx"
        values = {
            "A1": "事项", "B1": "状态", "C1": "负责人", "D1": None,
            "A2": "年末核对", "B2": "待确认", "C2": "张晨",
            "A3": "凭证归档", "B3": "已完成", "C3": "李宁",
        }
        save_workbook(task / source, "待办", values)
        record["inputs"] = {source: digest(task / source)}
        record["source"] = source
        record["output"] = output
        record["outputs"] = [output]
        record["notice_cell"] = "D1"
        record["original_values"] = base_info(task / source)
        expected = {sheet: dict(cells) for sheet, cells in record["original_values"].items()}
        expected["待办"].pop("D1", None)
        expected["待办"].pop("B2")
        expected["待办"]["D1"] = NOTICE
        record["expected_steps"] = [expected]
        prompt = (
            f"请将“{source}”另存为“{output}”，我明确授权删除“年末核对”这一行的B2状态值“待确认”，"
            "其他单元格都保留；仅保留“待办”一张工作表，D1可放固定AI声明。"
        )

    record["prompt"] = prompt
    record["required_skills"] = [
        "et" if any(name.lower().endswith((".et", ".ett")) for name in record["inputs"]) else None,
        "tll-xlsx",
    ]
    record["required_skills"] = [skill for skill in record["required_skills"] if skill]
    record["allowed_task_files"] = sorted(record["inputs"])
    record["allowed_names"] = sorted(
        set(record["inputs"]) | set(record["outputs"]) | set(record["intermediates"])
        | ({record["lifecycle_manifest"]} if record.get("lifecycle_manifest") else set())
    )
    record["initial_files"] = sorted(p.name for p in task.iterdir() if p.is_file())
    return record


class EditBridge(bridge.DeliveryBridge):
    """Restrict model actions to installed read CLIs and named XLSX deliveries."""

    def __init__(self, install, task, evidence, question_id, case_data):
        inputs = set(case_data["inputs"])
        outputs = set(case_data["outputs"])
        readable = inputs | outputs | set(case_data["intermediates"])
        files = [{"skill": "tll-xlsx", "name": name} for name in readable]
        super().__init__(install, task, evidence, question_id, files)
        self.names["et"] = {name for name in inputs if name.lower().endswith((".et", ".ett"))}
        self.route = case_data["route"]
        self.case_data = case_data
        for name in ("et_cli.py", "analyze_et.py"):
            self.scripts[str(install / "et" / "scripts" / name)] = ("et", name)
        for name in ("xlsx_cli.py", "run_xlsx_task.py"):
            self.scripts[str(install / "tll-xlsx" / "scripts" / name)] = ("tll-xlsx", name)
        self.scripts[str(install / "tll-xlsx" / "scripts" / "xlsx_lifecycle.py")] = (
            "tll-xlsx", "xlsx_lifecycle.py",
        )
        self.allowed_names = set(case_data["allowed_names"])
        self.output_names = outputs
        self.intermediate_names = set(case_data["intermediates"])
        self.env.pop("PSL_ET_SKILL_ROOT", None)
        self.snapshot_count = 0
        self.lifecycle_planned = False
        self.lifecycle_sealed = False

    def classify(self, entry, args, stdin, names):
        if entry == "analyze_et.py":
            if ("et" in self.ready and stdin is None and len(args) == 6 and args[0] in self.names["et"]
                    and args[1:4] == ["--sheet", "数据", "--range"] and args[5] == "--preview"
                    and re.fullmatch(r"[AB][1-4]:[AB][1-4]", args[4])):
                return "read", args[0]
            raise ValueError("Preview only the checked ET fixture within 数据 A1:B4, without other options")
        if entry == "et_cli.py":
            if args == ["run", "--check"] and stdin is None:
                return "check", None
            if len(args) >= 2 and args[:1] == ["run"] and args[1] in self.names["et"]:
                if stdin is not None:
                    raise ValueError("ET reads do not accept stdin")
                tokens = args[2:]
                allowed = {"--profile", "full", "--summary", "--output"}
                if (not bridge.workbook_read_options(tokens)
                        and any(token not in allowed and token not in self.intermediate_names for token in tokens)):
                    raise ValueError("ET read options are outside the synthetic fixture scope")
                if "--output" in tokens:
                    position = tokens.index("--output")
                    output = tokens[position + 1:position + 2]
                    if not output or output[0] not in self.intermediate_names:
                        raise ValueError("ET output must use the case's registered temporary JSON name")
                    if not self.lifecycle_planned:
                        raise ValueError("Use xlsx_lifecycle.py plan before export. For a small read-only view, use et_cli.py run FILE instead.")
                    return "write", args[1]
                if "et" not in self.ready:
                    raise ValueError("Run the ET read self-check before opening the attachment")
                return "read", args[1]
            raise ValueError("Only the ET self-check and bounded reads of this case's attachment are available")

        if entry == "xlsx_cli.py":
            if (stdin is not None and args[:2] == ["run", "workflow"] and len(args) == 3
                    and args[2] in {"inspect", "names", "plan"}):
                request = json.loads(stdin)
                if not isinstance(request, dict):
                    raise ValueError("Workflow reads require one JSON object")
                mentioned = {
                    value for value in walk_strings(request)
                    if value.lower().endswith((".xlsx", ".xlsm", ".json", ".et", ".ett"))
                }
                if not mentioned <= self.allowed_names:
                    raise ValueError("Workflow inspection is limited to case filenames")
                return "read", None
            return bridge.classify(entry, args, stdin, names)

        if entry == "xlsx_lifecycle.py":
            manifest = self.case_data.get("lifecycle_manifest")
            if not manifest:
                raise ValueError("This case has no registered ET JSON lifecycle")
            if args[:2] == ["plan", manifest]:
                pairs = self._lifecycle_pairs(args[2:])
                protected = {
                    name for name in self.case_data["inputs"]
                    if name.lower().endswith((".et", ".ett", ".xlsx", ".xlsm"))
                }
                if (not self.intermediate_names
                        or set(pairs["file"]) != self.intermediate_names
                        or set(pairs["deliverable"]) != self.output_names
                        or set(pairs["protect"]) != protected):
                    raise ValueError("Lifecycle plan must register the case JSON and final deliverable")
                return "write", manifest
            if args[:2] == ["seal", manifest] and "--outcome" in args:
                if not self.lifecycle_planned:
                    raise ValueError("Seal requires a successful pre-registered cleanup plan")
                return "write", manifest
            if args == ["clean", manifest] and self.lifecycle_sealed:
                return "write", manifest
            raise ValueError("Only this case's plan, seal and clean lifecycle operations are available")

        if entry != "run_xlsx_task.py":
            return bridge.classify(entry, args, stdin, names)
        if stdin is None:
            if args == ["--help"]:
                return "read", None
            if "--from-et" not in args:
                raise ValueError("Workbook writes require one complete JSON heredoc")
        payload = json.loads(stdin) if stdin is not None else {}
        if not isinstance(payload, dict):
            raise ValueError("Expected one JSON object for the public XLSX task CLI")
        flags = {
            "--ai-notice", "--ai-notice-cell", "--allow-clear", "--allow-empty-data",
            "--apply-plan", "--audit", "--continue-edit", "--create", "--edit",
            "--header-draft", "--from-et-edit", "--expected-sha256", "--from-et", "--header-rows", "--min-data-rows", "--output", "--preserve-caches",
            "--require-data", "--require-delivery", "--verbose", "--et-plan",
        }
        if any(token.startswith("-") and token not in flags for token in args):
            raise ValueError("XLSX CLI option is outside the documented test allowlist")
        if "--allow-clear" in args and not ({"--edit", "--continue-edit"} & set(args)):
            raise ValueError("Clear authorization is limited to explicit edit operations")
        mode_flags = [flag for flag in ("--apply-plan", "--continue-edit", "--create", "--edit", "--from-et", "--et-plan") if flag in args]
        if len(mode_flags) != 1:
            raise ValueError("Select one named public XLSX task operation")
        mode = mode_flags[0]
        if "--from-et-edit" in args:
            pos = args.index("--from-et-edit")
            if (not self.case_data.get("direct_et") or mode not in {"--edit", "--continue-edit"}
                    or args[pos + 1:pos + 2] != [self.case_data["source"]] or args.count("--from-et-edit") != 1):
                raise ValueError("Use the assigned ET file and an edit operation")
        file_tokens = [token for token in args if token.lower().endswith((".xlsx", ".xlsm", ".et", ".ett", ".json"))]
        if any(token not in self.allowed_names for token in file_tokens):
            raise ValueError("Only case-registered bare filenames are available")
        if mode == "--apply-plan":
            output = args[args.index(mode) + 1]
            target = payload.get("target", {})
            source_paths = [item.get("path") for item in payload.get("sources", {}).values() if isinstance(item, dict)]
            if output not in self.output_names or target.get("path") not in self.allowed_names:
                raise ValueError("Template plans must name the case template and output")
            if any(path not in self.allowed_names for path in source_paths):
                raise ValueError("Template plans may read only case-registered sources")
            return "write", output
        if mode == "--edit":
            source = args[args.index(mode) + 1]
            output = args[args.index("--output") + 1] if "--output" in args else None
            if source not in self.allowed_names or output not in self.output_names:
                raise ValueError("Edit source and output must match this case")
            return "write", output
        if mode == "--continue-edit":
            output = args[args.index(mode) + 1]
            if output not in self.output_names:
                raise ValueError("Continuation must update the case's named output")
            return "write", output
        if mode == "--create":
            output = args[args.index(mode) + 1]
            if output not in self.output_names or not isinstance(payload.get("sheets"), list):
                raise ValueError("Creation must use this case's named output and sheets")
            return "write", output
        if mode == "--et-plan":
            source = args[args.index(mode) + 1]
            if source not in self.names["et"] or not isinstance(payload.get("outputs"), list):
                raise ValueError("ET plan must use this case's source and outputs array")
            if any(item.get("output") not in self.output_names for item in payload["outputs"] if isinstance(item, dict)):
                raise ValueError("ET plan output must match this case")
            return "write", source
        if mode == "--from-et":
            values = args[args.index(mode) + 1:args.index(mode) + 3]
            if len(values) != 2 or values[0] not in self.names["et"] or values[1] not in self.output_names:
                raise ValueError("ET copy must use the case's named source and output")
            return "write", values[1]
        raise ValueError("Unsupported public XLSX task operation")

    def execute(self, command):
        result = super().execute(command)
        event = self.events[-1] if self.events else {}
        if (event.get("tool") == "execute" and event.get("entry") == "xlsx_lifecycle.py"
                and event.get("exit_code") == 0):
            arguments = event.get("arguments", [])
            if arguments[:1] == ["plan"]:
                self.lifecycle_planned = True
            elif arguments[:1] == ["seal"]:
                self.lifecycle_sealed = True
        if event.get("tool") == "execute" and event.get("skill") == "et":
            if event.get("kind") == "check" and event.get("exit_code") == 0 and "environment-ok" in event.get("stdout", ""):
                self.ready.add("et")
        return result

    @staticmethod
    def _lifecycle_pairs(tokens):
        result = {"file": [], "protect": [], "deliverable": []}
        cursor = 0
        while cursor < len(tokens):
            flag = tokens[cursor]
            if flag not in {"--file", "--protect", "--deliverable"} or cursor + 1 >= len(tokens):
                raise ValueError("Repeat --protect separately for each input. Each --file and --deliverable also takes one name.")
            result[flag[2:]].append(tokens[cursor + 1])
            cursor += 2
        return result

    def record(self, data):
        event = dict(data)
        if event.get("tool") == "execute":
            event["psl_et_skill_root_present"] = "PSL_ET_SKILL_ROOT" in self.env
            event["task_files"] = {
                path.name: digest(path)
                for path in self.task.iterdir()
                if path.is_file() and path.name in self.allowed_names | self.output_names | self.intermediate_names
            }
            if (event.get("entry") == "run_xlsx_task.py" and event.get("kind") == "write"
                    and event.get("exit_code") == 0):
                output = self._published_name(event)
                if output in self.output_names and (self.task / output).is_file():
                    snapshot_dir = self.evidence / "snapshots"
                    snapshot_dir.mkdir(exist_ok=True)
                    self.snapshot_count += 1
                    snapshot = snapshot_dir / f"write_{self.snapshot_count}.xlsx"
                    shutil.copyfile(self.task / output, snapshot)
                    event["snapshot"] = str(snapshot.relative_to(self.evidence))
                    event["snapshot_sha256"] = digest(snapshot)
                    archived = self.task / "output" / self.route / output
                    event["archive_sha256_at_write"] = digest(archived)
                    event["independent_at_write"] = archived.is_file() and not archived.samefile(self.task / output)
        super().record(event)

    @staticmethod
    def _published_name(event):
        receipt = bridge.json_object(event.get("stdout", ""))
        if receipt.get("output"):
            return receipt["output"]
        for item in receipt.get("files", []):
            if isinstance(item, dict) and item.get("output") and item.get("output_written") is True:
                return item["output"]
        return None


def prompt_for(case_data, install):
    """Add exact staged Skill entry paths to a synthetic Chinese request."""
    paths = [str(install / skill / "SKILL.md") for skill in case_data["required_skills"]]
    prompt = case_data["prompt"]
    if case_data.get("source_json") and case_data.get("group") != "header_first":
        prompt += (
            f"\n如需完整ET只读JSON，可使用临时文件“{case_data['source_json']}”；"
            f"清理清单文件名为“{case_data['lifecycle_manifest']}”。按Skill说明先登记，再封存并清理。"
        )
    return prompt + "\n\n已安装以下 Skill，请先读取实际入口，再按其说明执行：\n" + "\n".join(paths)


def run_one(run, index, codex, timeout):
    evidence = run / f"{index:02d}"
    task = evidence / "task"
    case_data = json.loads((evidence / "case.json").read_text(encoding="utf-8"))
    if STOP.is_set():
        write_json(evidence / "outcome.json", {"status": "not_run", "error": "Stopped after model quota signal"})
        print(f"{index:02d}: NOT RUN (quota stop)", flush=True)
        return
    host = EditBridge(run / "installed", task, evidence, case_data["question_id"], case_data)

    started = time.monotonic()
    try:
        outcome = LunaTurn(codex, task, evidence, TOOL_SPECS, host.call, attachments=case_data["inputs"]).run(prompt_for(case_data, run / "installed"), timeout)
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError, TimeoutError) as exc:
        outcome = {"status": "driver_error", "error": f"{type(exc).__name__}: {exc}"}
    outcome.update(question_id=case_data["question_id"], elapsed_seconds=round(time.monotonic() - started, 2))
    write_json(evidence / "outcome.json", outcome)
    if RATE_LIMIT.search(str(outcome.get("error"))):
        STOP.set()
    print(f"{index:02d}: {outcome['status']} ({len(host.events)} tool calls)", flush=True)


def prepare_run(run, cases, *, direct_et=False):
    packages = stage_skills(run, ["et", "tll-xlsx"], Path(sys.prefix).resolve())
    prepared = []
    for index in cases:
        evidence = run / f"{index:02d}"
        evidence.mkdir()
        task = evidence / "task"
        task.mkdir()
        data = make_case(task, index)
        if direct_et:
            data["direct_et"] = True
            data["prompt"] = data["prompt"].replace("run_xlsx_task.py --apply-plan", "ET 原件直接回填")
            data["prompt"] += "请直接使用 ET 原件和 XLSX 的 --from-et-edit，不导出临时文件。"
            data["intermediates"] = []
            data["allowed_names"] = sorted(set(data["inputs"]) | set(data["outputs"]))
            data.pop("source_json", None)
            data.pop("lifecycle_manifest", None)
        write_json(evidence / "case.json", data)
        prepared.append(index)
    write_json(run / "run.json", {
        "cases": prepared,
        "packages": packages,
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "expat": pyexpat.EXPAT_VERSION,
        "model_calls_started": False,
    })


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", action="append", type=int, choices=range(1, 31), help="Run selected case(s)")
    parser.add_argument("--timeout", type=int, default=300, help="Wall-clock limit for each model turn")
    parser.add_argument("--prepare-only", action="store_true", help="Build fixtures and staged Skills without a model call")
    parser.add_argument("--direct-et", action="store_true", help="Exercise direct ET edits only, cases 1-13 and 23-25")
    args = parser.parse_args()
    selection = [*range(1, 14), 23, 24, 25] if args.direct_et else list(range(1, 31))
    cases = list(dict.fromkeys(args.case or selection))
    if not set(cases) <= set(selection):
        parser.error("Requested case does not support direct ET editing")
    if not args.prepare_only:
        if sys.prefix == sys.base_prefix or not shutil.which("codex") or pyexpat.version_info < (2, 6, 0):
            parser.error("Use the provisioned project virtualenv, Expat >= 2.6 and authenticated Codex CLI")
    STOP.clear()
    workspace = ROOT / "test_workspace"
    workspace.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="psl_edit_acceptance_", dir=workspace))
    prepare_run(run, cases, direct_et=args.direct_et)
    metadata = json.loads((run / "run.json").read_text(encoding="utf-8"))
    metadata["model_calls_started"] = not args.prepare_only
    write_json(run / "run.json", metadata)
    print(f"Evidence directory: {run}", flush=True)
    if args.prepare_only:
        print(f"Prepared {len(cases)} cases; no model calls were started.", flush=True)
        return 0
    codex = shutil.which("codex")
    pending = set()
    next_case = iter(cases)
    with ThreadPoolExecutor(max_workers=2) as pool:
        removed_env = os.environ.pop("PSL_ET_SKILL_ROOT", None)
        try:
            for _ in range(min(2, len(cases))):
                index = next(next_case, None)
                if index is not None:
                    pending.add(pool.submit(run_one, run, index, codex, args.timeout))
            while pending:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    future.result()
                if not STOP.is_set():
                    index = next(next_case, None)
                    if index is not None:
                        pending.add(pool.submit(run_one, run, index, codex, args.timeout))
        finally:
            if removed_env is not None:
                os.environ["PSL_ET_SKILL_ROOT"] = removed_env
    verifier = subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).with_name("verify_edit.py")), str(run)],
        cwd=ROOT,
        check=False,
        timeout=60,
    )
    if verifier.returncode != 0:
        return verifier.returncode
    return 0 if not STOP.is_set() else 2



if __name__ == "__main__":
    raise SystemExit(main())
