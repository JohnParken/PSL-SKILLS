# CSV/TSV 受控互转、分析结果导出与 ET/ETT 交接

## ET 单表直接回填 XLSX

使用主入口配对安装和自检步骤。`--from-et-edit 来源.et` 搭配 `--edit 模板.xlsx --output 结果.xlsx`，本轮已发布文件改用 `--continue-edit 文件.xlsx 上笔sha256`。只传裸文件名，声明位置按模板要求指定。stdin 传一个不超过 64 KiB 的对象，例如

```json
{"sheet":"数据","target":"台账","key":"编号","target_key":"代码","columns":{"金额":"余额","分类":"类别"}}
```

- 单个 ET/ETT 和单个 XLSX 工作表，首行是列名。key 是来源列名，target_key 默认同名。按保存值和类型精确匹配，文本前导零有效。两侧非空数据行均需唯一且非公式的编号。列名必须唯一可解析。受来源提取 16 MiB、20 万单元格等限制，不拼接分页数据。
- 默认 mode=match，目标每个编号必须命中。用户允许保留未匹配行时可加 `"unmatched":"keep"`，全未匹配仍拒绝。多余来源行不追加。默认 overwrite=blank_only，明确允许更新已有值才用 replace_values。不能覆盖公式，不能用缺失值清空。请确认单位、日期和模板显示格式一致，不自动换算或复制来源样式。
- 仅表头模板用 `"mode":"fill_rows"`，编号无需写入 columns，按源表行序自动填充。任何已有业务明细、overwrite 或 unmatched 参数都会拒绝。已有编号的模板用默认匹配模式。
- 可选外层 `--expected-sha256` 绑定 ET 原件，JSON 顶层 template_sha256 绑定模板。沿用新建的元数据缺口和公式缓存授权规则。只接受可完整重算的模板。要求最低匹配数用外层 `--min-data-rows N`。不支持空交付、清空、保留缓存或旧版退出方式。
- 核对 et_transfer 的来源摘要、模板摘要、source_status 和缓存状态。content_summary 给出 source_data_rows、matched_rows、unused_source_rows、unmatched_target_rows 和实际回填行数。发布失败保留原件，交付退出 4 时按原发布回执仅补归档。

## ET 原件直接交付与批量计划

先读取双方入口并完成自检。仅在同一受信任、只读的安装根目录下配对安装 `et` 和 `tll-xlsx`，任务目录与两者分离。新建和编辑入口核对 ET 公开接口 `ET_TRANSFER_VERSION=1` 后调用 `transfer_values(data, source, limit)`。能力查询返回 `from_et_edit=1`、`from_et=1`、`et_plan=2`、`et_transfer_required=1`，仅说明消费者协议。实际调用时核对提供方。新建只接收 ET/ETT 原件。提供方缺失或不兼容时停止，禁止回退到提取 JSON 或手工转写。

- 原样复制使用 `run_xlsx_task.py --ai-notice --from-et 原件.et 清单.xlsx`。需要业务明细加 `--require-data`，默认跳过首行，或指定 `--header-rows 2 --min-data-rows 3`，对每张输出表生效。只保留安全的补零、固定小数、千分位、百分比、日期时间和文本格式，核对 `unsupported_formats`。原数值不缩放。
- 筛选、投影、分组求和、多个文件使用 `run_xlsx_task.py --ai-notice --et-plan 原件.et`。stdin 是一个 JSON 对象。最多 12 份输出，64 KiB 计划。只要筛选或只要求和时仅保留对应项。只传 output 表示原样复制所有表。单份汇总也可用。按用户要求指定 target 工作表和 label 合计列名。

```json
{"outputs":[{"output":"清单.xlsx"},{"output":"筛选.xlsx","sheet":"明细","filters":[{"column":"金额","op":">","value":100}],"columns":["编号","金额"]},{"output":"合计.xlsx","sheet":"明细","target":"汇总","sum":"金额","label":"总金额"}]}
```

首行须有不重复的文本列名，多个 filters 同时满足，支持 =、!=、>、>=、<、<=。sum 可配 group_by 文本列名数组，金额必须为数值。未匹配时拒绝发布该项，用户明确要求保留空清单才用 `--allow-empty-data`。派生计划固定一行表头。核对每项 matched_rows、output_data_rows、归档及实际文件，部分失败只处理缺口。可选 `--expected-sha256` 只校验原件摘要。

派生结果的 `source_cached_formulas_unverified` 统计整份输入的未验证公式缓存，`cached_formulas_unverified` 只统计直接复制到输出的缓存。汇总后后者可能为零，不能据此认定源公式已经重算。

原件提取限 16 MiB、20 万格。核对 `business_content_verified`、`et_transfer`、`delivery_complete`。仅复制保存值，不复刻合并、图表或公式。仅在业务允许未验证缓存时加 `--use-cached-values` 并说明风险。值缺失或截断时停止。退出 4 保留主件，只恢复未完成的归档或清理。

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
