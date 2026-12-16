# 通用数据分析、多级表头与表间匹配

只读分析脚本输出精确 `Decimal` JSON 到 stdout（上限 200,000 选中格、查询配置 64 KiB），不修改输入文件。CSV/TSV 互转、分析结果导出 XLSX 与消费 ET 提取 JSON 见 `<skill-root>/references/et-and-tabular.md`。

## 统一分析口径与公式策略

1. **严格类型区分**：仅存储为数值的 `Decimal` 参与求和/均值；文本 `"12"`、前导零编码 `"001"`、布尔值、空字符串 `""` 与缺失空白格互不隐式转换，分组与去重严格区分类型且文本大小写敏感。
2. **公式处理三模式**：分析脚本默认 `--formulas reject`（选区内含任何公式立即报错，防止误用陈旧缓存）；用户确认使用既有保存值时传 `--formulas cached`（缺缓存或错误缓存仍拒绝，输出记录 `unverified_formula_caches`）；`xlsx_analysis.py` 另支持 `--formulas calculate`，先在内存对全簿执行公式子集重算再统计（存在不支持公式则拒绝，不回退旧缓存）。
3. **明细与合计行隔离**：Excel 隐藏行/筛选行默认仍纳入区域读取；若工作表底部或中间含“小计/合计”行，必须在 `--range` 或行排除参数中显式剔除，严禁把明细与合计行重复相加。

## 区域画像与分组汇总 `xlsx_analysis.py`

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_analysis.py\" profile input.xlsx --sheet Sales --range A1:F200")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_analysis.py\" summarize input.xlsx --sheet Sales --range A1:F200 --query query.json --formulas calculate")
```

- `profile`：默认首行为表头（无表头加 `--no-header`），输出每列类型分布、缺失格数、空文本数、非空唯一值/重复值数、整行重复数及数值列 `count/sum/min/max/mean`（1000 位精确求和，34 位 `ROUND_HALF_EVEN` 均值）。
- `summarize`：`query.json` 结构示例：`{"group_by": ["A"], "measure": "C", "mixed": "reject", "filters": [{"column": "C", "op": "ge", "value": 10}]}`。
  - `filters` 以 AND 组合。`eq`/`ne` 保留类型，`gt`/`ge`/`lt`/`le` 支持数值阈值或合法的 `YYYY-MM-DD` 日期，混合类型不匹配。`startswith` 以非空字符串匹配文本前缀，保留大小写和空格。
  - `mixed` 默认 `"reject"`（度量列出现非空文本/布尔时报错并指出单元格坐标）；显式设为 `"ignore"` 才忽略非数值并记录省略笔数。
  - 自动执行源总体与各组之和的零容差勾稽 `reconciliation`（`source_sum == group_sum`），勾稽通过才退出 0。

## 描述统计、分位数与期间对比 `xlsx_advanced.py`

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_advanced.py\" describe input.xlsx --sheet Sales --query desc_query.json")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_advanced.py\" compare input.xlsx --sheet Sales --query cmp_query.json")
```

- `describe`：支持按分组计算精确计数、总和、均值、总体/样本方差与标准差（`variance_p`/`variance_s`/`stdev_p`/`stdev_s`）、中位数与线性插值分位数（`quantiles` 如 `[0.25, 0.5, 0.75]`）、极值及显式倍数 IQR/Z-score 异常值标记（不自动删除异常值）。查询键：`group_by`、`measures`（或 `measure`）、`mixed`、`filters`、`quantiles`、`outlier_iqr_multiplier`。
- `compare`：同一张表内按显式期间列（如 `"YYYY-MM"`、`"YYYY-QN"` 或 `"YYYY"`）做基期与当期对比（环比/同比变动额与变动率），零基期或负基期明确返回不可除诊断，不伪造百分比。查询键：`keys`、`period_column`、`base_period`、`current_period`、`measure`、`aggregation`（`unique`/`sum`）、`filters`。

## 组内排名与占比 `xlsx_rank_share.py`

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_rank_share.py\" input.xlsx --sheet Sales --query rank_query.json")
```

- 在每个 `partition_by` 分区内（省略则为全表），按聚合后的 `measure` 计算占比 `share`、累计占比 `cumulative_share`、竞争排名/密集排名（`competition`/`dense`）、升降序 `order`（`desc`/`asc`）及 `top_n` 截取。分母含负值或为零时不计算无意义占比并明确标记。

## 行筛选去重排序 `xlsx_rows.py` 与复合键匹配 `xlsx_match.py`

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_rows.py\" input.xlsx --sheet Sales --query rows_query.json")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_match.py\" left.xlsx right.xlsx --query match_query.json")
```

- `xlsx_rows.py` 仅读，依次筛选、去重、稳定排序，输出带原始物理行号的类型化行 JSON。查询示例 `{"filters":[{"column":"B","op":"gt","value":0}],"deduplicate":{"columns":["A"],"keep":"first"},"sort":[{"column":"C","descending":true,"blanks":"last"}]}`。三个字段均可省略，keep 可选 first、last、unique。排序默认升序，空值默认最后，可用 `"blanks":"first"`。自定义顺序用 `"custom_order":["高","中","低"]`，须覆盖全部非空值。此 JSON 不含完整样式。保存已有 XLSX 时把查询条件交回原文件，用 `--rows` 或 `--sort`，禁止用 JSON 重建。见 `<skill-root>/references/write-and-edit.md#已有-xlsx-整行排序`。
- `xlsx_match.py`：对左右两份工作簿（或 ET 提取 JSON）的指定表/范围按复合键 `keys`（`[{"left": "A", "right": "A"}]`）与预期基数 `cardinality`（`one_to_one`、`many_to_one`、`one_to_many`）做精确匹配诊断，输出匹配数、左右未匹配键、空键与重复键报告，以及可选数值核对 `compare_columns` 差异，不做模糊文本匹配或多对多笛卡尔积。

## 多级合并表头发现与重建

当工作表顶部存在说明标题行或跨列合并多级表头时，先扫描候选行，再显式指定 `--header-rows` 重建列路径（所有分析脚本均支持相同的 `--header-rows`、`--header-exclude` 与 `--include-spanning-headings` 参数）：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_header_candidates.py\" input.xlsx --sheet 报表 --scan-rows 15 --scan-columns 30")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_headers.py\" input.xlsx --sheet 报表 --range A1:H100 --header-rows 3:4")
```

- `xlsx_header_candidates.py` 仅给出候选表头行区间评分与合并提示，绝不自动替用户决定数据起止边界。
- `xlsx_headers.py` 输出每列稳定的 `column_id`（如 `col:B`）与层级路径 `path`（如 `["当期业绩", "存款余额"]`），供后续查询精确引用同名子列。
