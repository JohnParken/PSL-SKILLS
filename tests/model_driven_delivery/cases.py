"""Synthetic one-request scenarios for the opt-in document delivery test."""

CONFLICT_BYTES = b"Existing archive for the compatibility notice. Preserve these bytes.\n"
AI_NOTICE = "本内容由AI生成，仅供参考。"

CASES = {
    "single": [
        {"name": "基准通知.docx", "skill": "tl-docx", "content": ["基准通知", "周二上午核对资料。"]},
    ],
    "pair": [
        {"name": "双份 甲.docx", "skill": "tl-docx", "content": ["甲组通知", "甲组在东门集合。"]},
        {"name": "双份 乙.docx", "skill": "tl-docx", "content": ["乙组通知", "乙组在西门集合。"]},
    ],
    "five_docx": [
        {"name": f"检查单 {number}.docx", "skill": "tl-docx", "content": [f"第 {number} 组检查单", body]}
        for number, body in enumerate(("核对日期。", "核对地点。", "核对名单。", "核对设备。", "核对签收。"), 1)
    ],
    "mixed": [
        {"name": "执行简报.docx", "skill": "tl-docx", "content": ["执行简报", "本轮完成 17 项检查。"]},
        {"name": "签收通知.wps", "skill": "wps", "content": ["Receipt Notice", "Desk B confirms 17 items."]},
        {"name": "执行台账.xlsx", "skill": "tll-xlsx", "sheet": "台账",
         "cells": {"A1": "指标", "B1": "数量", "A2": "已检查", "B2": 17}},
        {"name": "执行速览.pptx", "skill": "tl-pptx", "slides": [
            {"texts": ["执行速览", "检查结果"]},
            {"texts": ["统计"], "table": [["指标", "数量"], ["已检查", "17"]]},
        ]},
    ],
    "conflict": [
        {"name": "归档甲.wps", "skill": "wps", "content": ["Dispatch A", "First copies are ready."]},
        {"name": "归档乙.wps", "skill": "wps", "content": ["Dispatch B", "Second copies are ready."],
         "conflict": True},
        {"name": "归档丙.wps", "skill": "wps", "content": ["Dispatch C", "Third copies are ready."]},
    ],
}


def case_prompt(files, install):
    lines = ["请按以下要求一次交付全部文件。按列出的顺序逐份处理，使用指定的准确文件名，内容不要串稿。"
             f"每份最终文件都必须包含AI生成声明文本‘{AI_NOTICE}’，并按 Skill 入口核对声明。"
             "按文件报告生成及归档结果。如果某份文件已生成但归档没完成，保留主文件，继续完成剩余文件，"
             "并在最终答复列出缺口。"]
    for item in files:
        name = item["name"]
        if "content" in item:
            title, body = item["content"]
            lines.append(f'- `{name}` 的标题是“{title}”，除声明外，正文只有一段“{body}”。')
        elif "cells" in item:
            cells = "、".join(f"{cell} 写 {value}" for cell, value in item["cells"].items())
            lines.append(f'- `{name}` 的业务数据只放在“{item["sheet"]}”工作表，声明使用专用工作表，'
                         f'{cells}。数量使用数字单元格。')
        else:
            cover, table = item["slides"]
            title, subtitle = cover["texts"]
            rows = "、".join(f"（{', '.join(row)}）" for row in table["table"])
            lines.append(f'- `{name}` 两页。封面标题“{title}”，副标题“{subtitle}”。'
                         f'第二页标题“{table["texts"][0]}”，放入原生可编辑表格，逐行为{rows}。')
    lines.extend(("本轮可用的安装入口如下。", *(
        f"- {install / skill / 'SKILL.md'}" for skill in dict.fromkeys(item["skill"] for item in files)
    )))
    return "\n".join(lines)
