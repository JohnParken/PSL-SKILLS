# 有界可见内容分页读取、预览、公式审计与格式识别

先遵守 `<skill-root>/SKILL.md#执行环境约束与首步自检` 完成只读自检与路径替换。所有命令在默认任务目录 `./` 执行，只读 stdout，不修改输入，不建立临时清理清单。

## 紧凑行分页读取与续读

默认 `read` 输出 `schema_version="tl_xlsx_content_page_v1"`（`projection_revision=4`），在 32768 字符与 32768 UTF-8 字节双预算内返回结构概况与确定性顺序内容记录：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read ./input.xlsx")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read ./input.xlsx --sheet=明细 --range A1:H200 --page-size 80")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read ./input.xlsx --visible-only")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read ./input.xlsx --cell-items")
```

- **续读规则**：当 `has_more=true` 时，`next_arguments` 返回纯选项参数列表（不含 `read` 子命令和输入路径），可直接追加在 `xlsx_cli.py run read ./input.xlsx`（或 `<skill-root>/scripts/stdlib_xlsx.py` 的 `read ./input.xlsx`）之后逐元素续读同一输入。游标绑定文件字节 SHA-256、选区（`sheet`/`range`）、`page-size`、`visible-only`、行/格模式与投影修订号；CSV/TSV 还绑定解码方式和分隔符；旧投影游标、源文件变更或切换这些参数时必须从首页重读。`start > 0` 的续读页自动省略静态 `content_scope`、`output_projection` 与 `sheets[]` 中的 0 值计数键以减少重复上下文。
- **预算与辅助模式**：`--max-output-chars`（512..2097152，默认 32768）与 `--max-output-bytes`（512..67108864，默认 32768）可按宿主单次返回上限下调；首条记录即超预算时返回 `output_view_error`（退出 1），不输出残缺 JSON。仅看工作簿结构用 `--summary`（不含单元格值）；多文件（1..16 份 `.xlsx`/`.xlsm`/`.csv`/`.tsv`）一次性盘点用 `batch-summary ./a.xlsx ./b.xlsx`（返回 `tl_xlsx_batch_summary_v1`，单文件损坏隔离报告为 `partial`/退出 3）；小工作簿一次取完所有可见内容用 `--all-content`（返回 `tl_xlsx_content_v1`）；旧版原始 `Workbook.inspect()` 兼容视图用 `--profile full`。
- **超大表流式只读（`--streaming`）**：当工作簿超过 200,000 存储单元格（或显式传入 `--streaming`）时，`read --summary`、`preview` 与 `read --sheet <表名> [--range A1:Z200]` 自动切换为经 Expat 安全校验后的 `openpyxl(read_only=True)` 流式分支（`parse_mode="streaming_readonly"` / `"streaming_sheet_slice"`），仅解码目标表和目标窗口；`--all-content` 对超限大表仍拒绝以防止静默截断。
- **以连字符开头的工作表名**：如表名为 `--Summary`，必须使用等号形式 `--sheet=--Summary`。

## 可见对象记录结构

`items[]` 按工作表顺序依次输出以下 `kind`：
1. `defined_name`（工作簿级与选定工作表级名称均列在工作表记录之前）：包含 `name`、`scope`、`value`（引用表达式或常量），跳过 `_xlnm._FilterDatabase` 等纯内部隐藏名称或标记 `hidden=true`。
2. `worksheet`：`hidden_state`（`visible`/`hidden`/`veryHidden`）、`dimension`、`frozen_panes`、`auto_filter`、`hidden_rows`、`hidden_columns`（连续区间压缩如 `"4:6"`）。
3. `chart` / `chart_fragment`：仅提取 `worksheet -> rels -> drawing -> chart` 引用链可达且未标记 `cNvPr@hidden=1` 的可见图表。紧凑编码 ≤ 4096 字符的图表直接输出单条 `kind="chart"`；超大图表按语义路径 `path` 无损分片输出 `chart_fragment`，保留标题、坐标轴标题、系列名称、引用公式与保存的 `strCache`/`numCache` 点（保留显式 `idx`，稀疏缓存不补零）。隐藏图表或缺失缓存返回 `status="partial"`（退出 3）并在 `issues` 说明。
4. `textbox` / `image`：`textbox` 提取可见 DrawingML 形状/文本框段落纯文本；`image` 提取可见内嵌图片（`<xdr:pic>`）的 `position`、`anchor_cell`、`name` 与 `description` 元数据（不输出二进制图片字节），跳过隐藏对象。
5. `table` / `conditional_format` / `data_validation`：`table` 输出 Excel 结构化表（`xl/tables/table*.xml`）的 `name`、`display_name`、`ref`、`header_row_count`、`totals_row_count` 与 `columns`；`conditional_format` 输出条件格式 `sqref` 与规则列表；`data_validation` 输出数据验证 `sqref`、`type`、`formula1` 与 `allow_blank`。
6. `merge`、`comment`、`hyperlink`：合并区域范围、批注（单元格、作者、正文）、超链接（单元格、目标地址/内部 `location`、`followed=false`）；`--visible-only` 同时过滤隐藏行列中的批注和链接。
7. `blank_range`：存储有纯样式空白格时压缩为矩形区间，存储空格总数见工作表概况中的 `stored_blank_cells`，不逐格刷屏。
8. `row`（默认）或 `cell`（`--cell-items`）：
   - `row` 记录结构：`{"kind": "row", "sheet": "Sheet1", "row": 2, "cells": {"A": "001", "B": {"t": "n", "v": "100.5", "fmt": "#,##0.00"}, "C": {"t": "n", "v": "201", "f": "B2*2", "cache": "unverified"}}}`。其中纯文本格直接为 JSON 字符串，纯布尔格直接为 JSON 布尔值；其他单元格使用紧凑字典（`t` 为 `n`/`inlineStr`/`s`/`str`/`b`/`e`/`blank`，`v` 为保存值，`f` 为保存的公式文本，`cache` 为 `unverified` 或 `missing`，`fmt` 为非 General 数字格式，`pct`/`iso`/`time`/`dur` 分别为百分比、ISO 日期时间、时刻与累计时长解释，`leap=true`/`neg_date=true` 仅在特殊日期时标注，`hidden` 标记隐藏行或列中的单元格）。宽行超过 64 个非空存储格时稳定切片并标注 `col_span`。
   - 需要调用侧辅助展开为标准单元格字典时，Python 内部可调用 `tl_content_page.expand_row_cells(item)`，或直接在 CLI 加 `--cell-items` 获取逐格 `{"kind": "cell", "sheet": ..., "cell": "A2", "data": {...}}`。

## 二维布局预览与 pandas 画像

定位多行复杂表头、合并说明行或快速判断数据质量时，优先用有界 `preview`（仅支持 `.xlsx`/`.xlsm`）或 `pandas-profile`（支持 `.xlsx`/`.xlsm`/`.csv`/`.tsv`），避免拉取多页明细：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run preview ./input.xlsx --sheet 报表 --range A1:L15 --max-rows 15")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run pandas-profile ./input.xlsx --sheet 报表")
```

- `preview` 返回 `tl_xlsx_table_preview_v1`（`--max-rows` 为 `1..50`，默认 10；最多 64 列）：输出 `window`、`columns`、二维紧凑 `rows`（每行含物理 `row` 与非空 `cells` 映射）、交叠区域内 `merges`、`tables`、`formula_cells`（公式与缓存值）、`frozen_panes` 及 `truncated_rows`/`truncated_columns` 标记。`preview` 仅供识别表头与版式，禁止用于金额求和。
- `pandas-profile` 返回 `tl_xlsx_pandas_profile_v1`：基于安全校验后的字节流给出行列规模、推断列名、空值率、重复行数及数值列描述统计，不改变精确统计契约。

## 静态公式审计

排查外部工作簿的公式错误缓存、断链工作表引用、孤立共享公式或未定义名称引用时，使用只读 `audit-formulas`：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run audit-formulas ./input.xlsx")
```

- 返回 `tl_xlsx_formula_audit_v1`（可选 `--sheet` 限定单表）：汇总 `sheets_checked`、`total_formulas`、`shared_formula_groups`、`array_formula_cells`、`missing_cache_count`、`error_count`、`warning_count`、`errors_by_type`、最多 500 条 `errors`（`error_value`、`malformed_error_cell`、`broken_sheet_ref`、`orphan_shared_formula`）与 `warnings`（`unknown_name_ref`）。总数和分类覆盖整个选区，`errors_omitted` 与 `warnings_omitted` 分别给出明细省略数。数值公式保存的空缓存计入缺失，字符串公式保存的空串可用。无错误返回 `status="ok"`（退出 0）；检出任意错误返回 `status="errors_found"`（退出 1）。

## CSV/TSV 读取与容器识别

- **CSV/TSV 读取**：`read` 与 `pandas-profile` 按扩展名选择逗号或制表符，可通过 `--encoding` 指定编码。二维 `preview` 接受 XLSX/XLSM。CSV 默认分页同样保留前导零文本（如 `"001"` 不转整数 `1`）。
- **未知容器识别**：后缀可疑或疑似伪装文件时，运行只读识别工具：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_identify.py\" ./candidate.xlsx")
```

该工具按魔数与部件结构区分原生 OOXML（`xlsx`/`xlsm`）、WPS/ET 专有 CFB 容器、旧版 XLS 与纯文本，不解码专有二进制内容。识别为 `.et/.ett` 交 `et` 技能，`.wps` 交 `wps` 技能。
