# CSV/TSV 受控互转、分析结果导出与消费 ET/ETT 提取 JSON

写文件导出脚本优先经 `run_xlsx_task.py` 执行。指定工作区未占用的裸文件名，发布后按回执核对归档与临时配置清理。Skill 交付的 XLSX 导入表或分析结果报表在运行器外层加 `--ai-notice`。CSV/TSV 固定文本导出不带声明，传入该选项会在调用写入入口前拒绝。

## CSV/TSV 受控互转 `xlsx_tabular.py`

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" --ai-notice <<'JSON'\n{\"script\":\"xlsx_tabular.py\",\"arguments\":[\"import\",\"source.csv\",\"导入表.xlsx\",\"--sheet\",\"明细\",\"--numeric-columns\",\"C,D\"],\"output\":\"导入表.xlsx\"}\nJSON\n")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" <<'JSON'\n{\"script\":\"xlsx_tabular.py\",\"arguments\":[\"export\",\"input.xlsx\",\"导出.csv\",\"--sheet\",\"明细\",\"--formulas\",\"cached\"],\"output\":\"导出.csv\"}\nJSON\n")
```

- `import` 默认将所有字段保留为安全文本以保护前导零编码，仅对 `--numeric-columns` 显式列解析十进制数（可选 `--boolean-columns`、`--header-rows`、`--appearance`）；支持 `--encoding`（如 `utf-8-sig`/`gb18030`）与 `--delimiter`。
- `export` 支持 `--range` 与 `--formulas`（默认 `reject`，可选 `cached`），默认保护以 `= + - @` 开头的文本单元格免触发外部软件公式注入风险。

## 分析结果导出静态 XLSX `xlsx_result_export.py`

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" --ai-notice <<'JSON'\n{\"script\":\"xlsx_result_export.py\",\"arguments\":[\"analysis_result.json\",\"统计结果.xlsx\"],\"output\":\"统计结果.xlsx\"}\nJSON\n")
```

- 支持导出 `xlsx_analysis.py`、`xlsx_advanced.py`、`xlsx_rank_share.py`、`xlsx_rows.py`、`xlsx_match.py`、`xlsx_maturity.py` 等已知结果 schema；超过 Excel 15 位有效数字精度的数值自动存为精确文本并附带告警（可用 `--plain` 取消默认可读样式）。

## 消费 ET/ETT 完整提取 JSON

对 `.et/.ett` 提取产生的完整类型化只读 JSON（schema 为 `ooxml_spreadsheet_readonly_v1`、`biff8_readonly_v1` 或 `biff5_readonly_v1`，上限 16 MiB），`xlsx_analysis.py`、`xlsx_advanced.py`、`xlsx_rank_share.py`、`xlsx_rows.py`、`xlsx_match.py`、银行业务分析脚本以及多源模板填报（`xlsx_cli.py run workflow` / `run_xlsx_task.py --apply-plan`）均可将该 JSON 作为输入路径读取；`xlsx_wps_result.py` 校验完整性与覆盖标记：
- 不接受分页片段（`et_content_page_v1` / `et_content_v1` / `wps_read_view_v1` / `tl_xlsx_content_page_v1`）或分析衍生视图（`et_table_analysis_v1`）充当完整工作簿输入；
- ET 提取结果不支持 `--formulas calculate` 本地重算；源 JSON 为 `status="partial"` 时，除非白名单元数据缺口被显式允许，否则默认拒绝统计以防遗漏。
