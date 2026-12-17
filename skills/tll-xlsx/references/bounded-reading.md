# 有界可见内容分页读取、预览、公式审计与格式识别

## 目录

- 普通读取自动恢复
- 多文件比对（按需）
- 紧凑行分页读取与续读
- 4 KiB 概况目录
- 连续阅读缓存（可选）
- 可见对象记录结构
- 二维布局预览与 pandas 画像
- 静态公式审计
- CSV/TSV 读取与容器识别

## 普通读取自动恢复

默认 read 和只选 --sheet 的普通内容页在常规解析失败后尝试逐表提取可定位的保存值。遇到 status=partial、cell_value_coverage=recovered_saved_cells_only 时，按 next_arguments 读完，检查各 worksheet 记录中的 recovery_status、warnings 和 gaps。saved_values 表示可定位的保存值，gaps 表示有缺口或截断，unreadable 表示工作表未读，stored_cells 为 null。缺口示例最多 16 个区间，按 count、interval_count 和 truncated 判断是否完整。坐标仅在相邻明确格址能唯一确定时恢复。尾部截断最多保留完整闭合的行或共享字符串条目。

恢复页只供核实，数值可能实际表示日期、百分比或带前导零的编号。缺失或损坏的公式缓存不得充当零。可见性筛选、缓存、全量诊断、流式读取和编辑不自动采用此恢复路径。若需要保留可见性条件，不要移除 --visible-only 重试。声明安全或资源上限失败仍停止。

## 多文件比对（按需）

用户说“比较这两个文件”“这几份有什么不同”“核对是否一致”时，按本轮可核实附件或明确点名确定对象；对象或必要口径有歧义才问。先列要比较的指标/条款，已知位置就直达，未知才看概况/索引。比较两份或更多文件时，即按整轮累计控制读取：仅位置未知时才用本格式支持的概况、预览或索引定位；位置明确则直接取证，只补查缺口。入口支持字节预算时，可显式传 `--max-output-bytes 16384`；先缩范围，确实放不下完整证据才单独调高。证据齐即停，不默认翻完整份；不改本技能默认预算。

多份原生表还不知道表名时，用 `batch-summary`（8,192 UTF-8 字节起）；已知则直接用 `read --sheet=表名 --range A1:H20`，双预算先用 8192–16384。`read --range` 始终要求显式 `--sheet`，包括使用 `--streaming` 时；若表名未知，先用 `read --summary`，再从结果选择实际表名。单文件同时需要目录和首表表头时，先用 `read --summary --preview-rows 5`；目标不在短预览中或需要确认复杂表头，再单独 `preview`。按唯一业务键对齐行。不以行号匹配重排数据，重复键或无法核对同口径时报告缺口。保留表名、格址、原值、单位、期间；空白、零、公式保存值不可互换。

工作表名称不匹配时，`unknown_worksheet` 回执返回最多 8 个可直接传给 `--sheet` 的真实标签。唯一候选可能标为 `suggested_sheet`。先按任务核对候选，再用该标签重试原范围。`available_sheets_omitted` 说明候选省略数量，超出展示范围时按需查工作表概况。错误回执没有单元格内容。

混合格式只对本入口能读取的文件取证，再按同一指标/条款、单位、期间和口径对齐。缺少某格式的读取能力时保留已核实证据，注明未读文件和结论限制；不猜内容、不改后缀、不擅自转换。输出“比对项、各文件证据与出处、差异/不可比原因”。“找出所有改动”“逐行核对”须完整覆盖请求范围，能结构化核对时只分批回传差异；局部未核对不等于相同。

先遵守 `<skill-root>/SKILL.md#执行环境约束与首步自检` 完成只读自检与路径替换。所有命令在默认任务目录 `./` 执行，默认只读 stdout，不修改输入，不建立临时清理清单；显式缓存单独按下文生命周期处理。

## 紧凑行分页读取与续读


普通内容页中，formula_meta.check 给出独立十进制核对值，普通读取不重算工作簿，待核公式的 formula_meta.trust 标明等级及深度或原因，formula_levels 按表汇总。matched 表示核对相符，mismatch 表示缓存冲突，candidate 表示缺缓存候选。直接区域公式核对相符时用 verified_decimal 简写独立计算值。calculated 不替换 v。财务显示不替换保存值。没有核对证据时禁止推断。

查公式链或异常位置，用下方统计入口的 `compute --trust 原件.xlsx --sheet 明细 --range A1:F20`。按 next_arguments 逐页续读并核对 sha256。统计默认用保存缓存，要求仅采纳核对相符的公式时设 `"formulas":"verified"`，明确授权推导才用 `"formulas":"recover_safe"`。缺失缓存的推导值必须复核，冲突和不支持的公式均不纳入这两种统计。

compute 在 sources 的 types 中可声明 `{"统计期":{"type":"date","period_start":true},"净额":{"type":"decimal","allow_thousands":true,"allow_parentheses":true},"执行率":{"type":"decimal","allow_percent":true},"机构代码":"text"}`。按季分组使用 date_buckets 的 quarter。文本编号保留前导零，金额和比例按各自原单位统计。

OOXML 普通读取可在 formula_meta.group 查看共享公式的来源、范围或数组公式的起点。derived_text 仅为简单引用的推导，不能替代保存公式、缓存值或重算结果。流式读取仅保留组标记，不推导成员公式。默认包含隐藏数据。filter_info 记录已保存的筛选证据，不重新执行筛选，也不推断隐藏原因。

区域识别和批量统计可沿嵌套合并表头保留完整列路径。统计前核对候选表头、首条明细及汇总行。按可见范围读取时排除起始锚点落在隐藏行列的图形，文本框保留显式换行与制表符。

普通及流式内容页的 v 保留原数值和日期序列，fmt 是格式，display 可给出补零编号、带中文单位金额或年月标签。iso 保留序列对应的日期，pct 是百分比解释，leap 标记 Excel 虚构的 1900-02-29。不要对照显示值重复换算单位或替换原始统计值。

普通读取与统计预览对 OOXML 单元格文字执行单次转义解码，保留受保护的字面文本。compute --probe 可根据嵌套横向合并识别多层表头候选。核对完整列路径、首条明细和统计范围后再计算。

默认 `read` 输出 `schema_version="tl_xlsx_content_page_v1"`（普通和流式 `projection_revision=15`），在 32768 字符与 32768 UTF-8 字节双预算内返回结构概况与确定性顺序内容记录：

原生工作簿的数据验证规则直接读取工作表 XML，`allow_blank` 取存储的 `allowBlank` 值或其缺省值。绘图兼容分支选择受支持的锚点。图表中已保存的错误点（例如 `#N/A`）保留原文本并标为 `numeric_status="saved_error"`，真实的不可读或不完整内容仍报告 `partial`。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read input.xlsx")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read input.xlsx --sheet=明细 --range A1:H200 --page-size 80")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read input.xlsx --sheet=明细 --range A1:H200 --streaming")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read input.xlsx --visible-only")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read input.xlsx --cell-items")
```

- **续读规则**：普通与流式内容页只使用 `next_arguments`（末页为 null），不返回独立游标或入口名称。当 `has_more=true` 时，该字段返回纯选项参数列表（不含 `read` 子命令和输入路径），可直接追加在 `xlsx_cli.py run read ./input.xlsx`（或 `<skill-root>/scripts/stdlib_xlsx.py` 的 `read ./input.xlsx`）之后逐元素续读同一输入。游标绑定文件字节 SHA-256、选区（`sheet`/`range`）、`page-size`、双预算、`visible-only`、行/格模式与投影修订号；CSV/TSV 还绑定解码方式和分隔符；旧投影游标、源文件变更或切换这些参数时必须从首页重读。`start > 0` 的续读页自动省略静态 `content_scope`、`output_projection` 与 `sheets[]` 中的 0 值计数键以减少重复上下文。
- **预算与辅助模式**：`--max-output-chars`（512..2097152，默认 32768）与 `--max-output-bytes`（512 至 32768，默认 32768）计算完整 UTF-8 stdout，包括 JSON 转义、诊断、游标与换行。显式更大值会被拒绝。首条超预算时自动分片。必要元数据和推进片段仍放不下时返回 `output_view_error`（退出 1）。仅看工作簿结构用 `--summary`（独立目录预算 ≤ 4 KiB，不含单元格值；按 `next_arguments` 续读全部表名）；多文件（1..16 份 `.xlsx`/`.xlsm`/`.csv`/`.tsv`）一次性盘点用 `batch-summary ./a.xlsx ./b.xlsx`（返回 `tl_xlsx_batch_summary_v1`，单文件损坏隔离报告为 `partial`/退出 3）；小工作簿一次取完所有可见内容用 `--all-content`（返回 `tl_xlsx_content_v1`）；旧版原始 `Workbook.inspect()` 视图用 `--profile full`。两种完整视图均受 32 KiB 上限。`--legacy-view` 的独立 `xlsx_read_view_v1` 也遵守上限，用原选项和 `next_cursor` 续读。
- **超大表流式只读（`--streaming`）**：当工作簿超过 200,000 存储单元格（或显式传入 `--streaming`）时，`read --summary`、`preview` 与 `read --sheet <表名> [--range A1:Z200]` 自动切换为经 Expat 安全校验后的 `openpyxl(read_only=True)` 流式分支（`parse_mode="streaming_readonly"` / `"streaming_sheet_slice"`），仅解码目标表和目标窗口。带 `--range` 时仍必须显式提供 `--sheet`。宽行可在行内续读，逐格模式按单元格推进。长工作表目录可能收拢至已选表，并返回 `sheet_count` 和 `sheet_coverage`；其他表名可从概况目录续读。
- 流式回读保留累计时长和数组公式文本。例如 `[h]:mm:ss` 的数值 `1.5` 回报 `dur="36:00:00"`。公式保存值为 `cache="unverified"`，无保存值为 `cache="missing"`。更新后请从首屏重新开始旧流式续读。
- **以连字符开头的工作表名**：如表名为 `--Summary`，必须使用等号形式 `--sheet=--Summary`。

## 4 KiB 概况目录

`read --summary` 返回表名、已知行列规模和可用计数，不回传命名区域记录、诊断明细或单元格正文；完整详情仍从内容入口查。流式概况不遍历内容以补算计数，未知规模为 null。每页上限 4,096 UTF-8 字节和 4,096 字符，仍可显式收紧；普通正文 32 KiB 不变。若名称列表太长，`sheet_count` 为筛选后的总表数，`sheet_start` 为零基页起点。追加原 `next_arguments` 到同一 CLI 和输入；末页为 null。游标绑定源文件和概况参数，不与正文游标混用。带 partial 的概况可以继续定位，但不代表解析全部成功。

`read 输入.xlsx --summary --preview-rows 5` 在同次读取内取首个可见工作表（或 `--sheet=表名` 指定表）的左上角，参数接受 1–5 行、固定 A:H。仅目录首屏可有 `preview`，续读仍绑定原参数。目录不因样本减少；整体仍 ≤4 KiB，样本单独 ≤1 KiB。放不下即保留目录，空间允许时标出 `preview_status=omitted_budget`。长文本截到 80 字符，标 `value_truncated`；`omitted_cells` 仅计窗口内预算放不下的格，不计窗口外。只用于定位，不用于总计或核对全文。只报告公式保存值状态，不重算；流式模式不会从无缓存推断零，且流式短预览不能和 `--visible-only` 混用，避免纳入隐藏行列。需合并表头、不同范围或更完整证据时仍用 `preview` / `read --sheet=表名 --range A1:Z200`。


## 连续阅读缓存（可选）

- 普通原生 XLSX/XLSM 分页预计会翻多页时，可在首屏显式加 `--cache`。完整首屏、普通默认读取、CSV/TSV、概况、原始全量和超限流式不创建快照；不修改工作簿，不写安装目录，不归档缓存。
- 跨调用只在同一任务目录复用。续页原样逐元素追加 `next_arguments`；数组内如有 `--cache-token=…`，它计入既有预算，无额外回执字段。源字节 SHA-256、输入名、可见性解析选项、投影修订和任务根绑定缓存；游标继续绑定选区和记录模式。文件变化、快照损坏或权限身份异常立即拒绝，不读取可疑快照、不删除它。升级后从首页重读，旧缓存仍可使用原 token 执行 `release-cache`。
- 空间不足、平台无安全文件操作能力、缓存超过 16 MiB 或首批预算容不下携带 token 时，继续无缓存分页。缓存已不存在但普通游标仍有效时重新解析，不重新建缓存。
- 跨表跳读：已有普通 `read --cache` 的 `next_arguments` 时，把其中单个 `--cache-token=…` 参数交给 `preview input.xlsx --sheet "Budget Summary" --range A1:L10`。同份源、同一目录可换表名和范围，不传读游标。仅复用未加 `--visible-only` 的快照，不能和 `--streaming` 同用；命中与冷读输出同一契约，不消耗快照。缓存已不存在则重新解析、不创建缓存；现存但不匹配或损坏仍拒绝。
- 末页移除本次验证过的缓存。需要复用时在末页前完成跳读。提前结束时，将最后一个续页参数中的 token 值（不带 `--cache-token=`）作为 `xlsx_cli.py run release-cache TOKEN` 的单个参数移除。任务被强制中止而未释放时由宿主清理任务工作区；不复制、分享或归档缓存。
- 缓存按任务沙箱隔离设计，不替代宿主权限控制。命中仍重读并核验源文件，不等于减少模型读到的正文。

## 可见对象记录结构

`items[]` 先输出按工作表顺序的内容记录，最后输出工作簿级与选定工作表级的 `defined_name`（仅未用 `--range` 时）。命名区域的原有顺序、索引、范围及保存表达式（含 `#REF!`）不变；不自动执行或修复。普通及流式内容页使用修订 9，兼容旧视图使用修订 3。旧修订游标须从首屏重读。
1. `worksheet`：`hidden_state`（`visible`/`hidden`/`veryHidden`）、`dimension`、`frozen_panes`、`auto_filter`、`hidden_rows`、`hidden_columns`（连续区间压缩如 `"4:6"`）。
2. `chart` / `chart_fragment`：仅提取 `worksheet -> rels -> drawing -> chart` 引用链可达且未标记 `cNvPr@hidden=1` 的可见图表。紧凑编码 ≤ 4096 字符的图表直接输出单条 `kind="chart"`；超大图表按语义路径 `path` 无损分片输出 `chart_fragment`，保留标题、坐标轴标题、系列名称、引用公式与保存的 `strCache`/`numCache` 点（保留显式 `idx`，稀疏缓存不补零）。隐藏图表或缺失缓存返回 `status="partial"`（退出 3）并在 `issues` 说明。
3. `textbox` / `image`：`textbox` 提取可见 DrawingML 形状/文本框段落纯文本；`image` 提取可见内嵌图片（`<xdr:pic>`）的 `position`、`anchor_cell`、`name` 与 `description` 元数据（不输出二进制图片字节），跳过隐藏对象。
4. `table` / `conditional_format` / `data_validation`：`table` 输出 Excel 结构化表（`xl/tables/table*.xml`）的 `name`、`display_name`、`ref`、`header_row_count`、`totals_row_count` 与 `columns`；`conditional_format` 输出条件格式 `sqref` 与规则列表；`data_validation` 输出数据验证 `sqref`、`type`、`formula1` 与 `allow_blank`。
5. `merge`、`comment`、`hyperlink`：合并区域范围、批注（单元格、作者、正文）、超链接（单元格、目标地址/内部 `location`、`followed=false`）；`--visible-only` 同时过滤隐藏行列中的批注和链接。
6. `blank_range`：存储有纯样式空白格时压缩为矩形区间，存储空格总数见工作表概况中的 `stored_blank_cells`，不逐格刷屏。
7. `row`（默认）或 `cell`（`--cell-items`）：
   - `row` 记录结构：`{"kind": "row", "sheet": "Sheet1", "row": 2, "cells": {"A": "001", "B": {"t": "n", "v": "100.5", "fmt": "#,##0.00"}, "C": {"t": "n", "v": "201", "f": "B2*2", "cache": "unverified"}}}`。其中纯文本格直接为 JSON 字符串，纯布尔格直接为 JSON 布尔值；其他单元格使用紧凑字典（`t` 为 `n`/`inlineStr`/`s`/`str`/`b`/`e`/`blank`，`v` 为保存值，`f` 为保存的公式文本，`cache` 为 `unverified` 或 `missing`，`fmt` 为非 General 数字格式，`pct`/`iso`/`time`/`dur` 分别为百分比、ISO 日期时间、时刻与累计时长解释，`leap=true`/`neg_date=true` 仅在特殊日期时标注，`hidden` 标记隐藏行或列中的单元格）。宽行超过 64 个非空存储格时稳定切片并标注 `col_span`。
   - 宽行可细分到单元格。超长单条返回 `record_fragment`，按 `record_id` 与 Unicode 码点 `offset` 拼接 `text` 到 `total_chars` 后解析 JSON。
   - `pct` 按百分比段的总小数位四舍五入，保留 `0` 占位的位数并省略 `#` 对应的末尾零。省略后没有小数位时也省略小数点。`0.##%` 对保存值 `0.781` 显示 `78.1%`，对 `0.78` 显示 `78%`。`0.##%;(0.00%);0%` 按正数、负数、零选择格式，`-0.78` 显示 `(78.00%)`，零显示 `0%`。颜色和对齐占位留在 `fmt`。条件表达式等复杂格式沿用数值换算摘要。活动段无百分比符号时不产生 `pct`。`v`、`fmt` 和公式缓存状态独立保留。
   - 需要调用侧辅助展开为标准单元格字典时，Python 内部可调用 `tl_content_page.expand_row_cells(item)`，或直接在 CLI 加 `--cell-items` 获取逐格 `{"kind": "cell", "sheet": ..., "cell": "A2", "data": {...}}`。

## 二维布局预览与 pandas 画像

定位多行复杂表头、合并说明行或快速判断数据质量时，优先用有界 `preview`（仅支持 `.xlsx`/`.xlsm`）或 `pandas-profile`（支持 `.xlsx`/`.xlsm`/`.csv`/`.tsv`），避免拉取多页明细：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run preview input.xlsx --sheet 报表 --range A1:L15 --max-rows 15")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run pandas-profile input.xlsx --sheet 报表")
```

- `preview` 返回 `tl_xlsx_table_preview_v1`（`--max-rows` 为 `1..50`，默认 10；最多 64 列）：输出 `window`、`columns`、二维紧凑 `rows`（每行含物理 `row` 与非空 `cells` 映射）、交叠区域内 `merges`、`tables`、`formula_cells`（公式与缓存值）、`frozen_panes` 及 `truncated_rows`/`truncated_columns` 标记。`preview` 仅供识别表头与版式，禁止用于金额求和。
- `pandas-profile` 返回 `tl_xlsx_pandas_profile_v1`：基于安全校验后的字节流给出行列规模、推断列名、空值率、重复行数及数值列描述统计，不改变精确统计契约。

## 静态公式审计

排查外部工作簿的公式错误缓存、断链工作表引用、孤立共享公式或未定义名称引用时，使用只读 `audit-formulas`：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run audit-formulas input.xlsx")
```

- 返回 `tl_xlsx_formula_audit_v1`（可选 `--sheet` 限定单表）：汇总 `sheets_checked`、`total_formulas`、`shared_formula_groups`、`array_formula_cells`、`missing_cache_count`、`missing_cache_cells`、`missing_cache_cells_omitted`、`error_count`、`warning_count`、`errors_by_type`、最多 500 条 `errors`（`error_value`、`malformed_error_cell`、`broken_sheet_ref`、`orphan_shared_formula`）与 `warnings`（`unknown_name_ref`）。`missing_cache_count` 保留选区内所有缺失缓存公式格总数；`missing_cache_cells` 按工作表和 XML 单元格顺序列出最多 100 个仅含 `sheet`、`cell` 的定位项，不含公式或值；`missing_cache_cells_omitted` 为总数减去已列定位项。共享公式从属格也逐格计数和列出，因此缺失缓存数可能与只统计含公式文本格的 `total_formulas` 不同。总数和分类覆盖整个选区，`errors_omitted` 与 `warnings_omitted` 分别给出明细省略数。数值公式保存的空缓存计入缺失，字符串公式保存的空串可用。无错误返回 `status="ok"`（退出 0）；检出任意错误返回 `status="errors_found"`（退出 1）。

## CSV/TSV 读取与容器识别

- **CSV/TSV 读取**：`read` 与 `pandas-profile` 按扩展名选择逗号或制表符，可通过 `--encoding` 指定编码。二维 `preview` 接受 XLSX/XLSM。CSV 默认分页同样保留前导零文本（如 `"001"` 不转整数 `1`）。
- **未知容器识别**：后缀可疑或疑似伪装文件时，运行只读识别工具：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_identify.py\" candidate.xlsx")
```

该工具按魔数与部件结构区分原生 OOXML（`xlsx`/`xlsm`）、WPS/ET 专有 CFB 容器、旧版 XLS 与纯文本，不解码专有二进制内容。它只识别容器类型；本入口可读取原生 `.xlsx`/`.xlsm` 与纯文本 `.csv`/`.tsv`，不读取 `.et`、`.ett`、`.wps` 或旧版 `.xls`。
