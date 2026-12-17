# 跨工作表统计与文档交接

## 目录

- 原生业务统计与恢复
- 统计与交接
- 大表统计与核对
- 输入与计算
- 输出、使用和清理

## 原生业务统计与恢复

单纯回答统计结果时使用 `"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/run_xlsx_task.py" compute`，以带引号的 heredoc 提交完整 JSON，不传输出路径。最小示例：

```json
{"schema_version":"tabular_compute_v1","sources":{"f":{"file":"明细.xlsx","sheet":"明细","range":"A1:C501","header_rows":1}},"from":"f","aggregates":{"合计":{"op":"sum","column":"金额"},"笔数":{"op":"count"}}}
```

- 普通模式单个选区最多 20 万位置，多来源累计数据最多 40 万位置。包资源限制仍适用。仅核对目标表，附表与非单元格对象不作完整性证明。多个独立区域分别指定范围，不将空行分隔的区域自动并表。查看 `recovery_summary.rows.nonempty_row_blocks` 核实连续非空行段。
- 业务选项放在每个来源内部。例如 `"sources":{"f":{"file":"明细.xlsx","sheet":"明细","range":"A1:C501","header_rows":1,"visible_only":true,"exclude_totals":"机构","business_types":{"金额":"yuan"}}}`。仅一个来源时也接受顶层 business_types、visible_only、exclude_totals、fill_merged，禁止重复设置。
- 在来源对象 f 内可加 `"business_types":{"金额":"yuan","比例":"percent","日期":"date_cn","期间":"period_cn","机构编号":"identifier"}`，不能对同一字段再设 types。人民币文本单位换算为元，数值按元，百分比数值按比例，期间输出年月或季度文本。单位仅见于标题时须另核实。编号无可靠格式时禁止猜零。
- 多行表头如 `"header_rows":"2:3"`，按 `贷款 / 余额` 引用。仅确定为维度的纵向合并文本可设 `"fill_merged":["机构"]`。按要求设 `"visible_only":true` 排除已保存隐藏行，隐藏表拒绝，不重放筛选条件。默认含隐藏行。明确排除汇总行才设 `"exclude_totals":"机构"`，仅匹配该列去首尾空格后的合计、小计、总计、汇总、本页小计、本月合计、本年累计，核对排除数和行号。
- `"formulas":"cached"` 默认使用已保存结果，时效未核实。明确要求重算才设 `"formulas":"calculate"`，仅限当前选区内可支持的公式，不访问外链、跨表或选区外依赖。未能重算的依赖视为未知。用 reject 拒绝所需字段中的公式。
- 顶层 `"quality":{"business_key":["编号"],"required_fields":["金额"]}` 检查选中行填报情况，不自动去重。空值筛选用 `"where":{"column":"备注","op":"is_blank"}`。未知条件不参与匹配，报告 filter_unknown_rows。count 不指定列时按筛选后物理行计，包含空行。
- 指标看 metric_integrity，选区缺口看 sources 下的 recovery_summary.gaps，区间依次为列、原因、首行、末行。仅展示前 16 段，完整判断使用所有缺口。源文件的局部异常可与当前指标完整并存。partial、未核实缓存不得用于正式交接。

## 统计与交接

非百分比指标显式指定的 formats.decimals 随结果的 display_decimals 传递。XLSX 新建分组表按指定小数位显示，保留原始数值精度。

交给 XLSX 时，元转万元使用原始指标名“金额”，在 XLSX 导出加 `--metric-unit 金额 元 万元`，自动换算 raw 和表头。无需 formats。groups 和 keyed 的 display_scales 记录非 1 显示倍率，导出须明确匹配，不能重复缩放。分组前后行数和求和指标先核对，再截取 Top N。

筛选后逐行相乘再汇总，顶层加 `"row_products":{"销售额":["数量","单价"]}`，再在 aggregates 中对销售额求和。最多 16 个新字段，两个不同的数值列均不能为空。

普通统计与 XLSX 直出用 `"output":{"layout":"groups"}`（默认，可省略），返回 groups 数组，禁止 key_by。按键回填用 `"layout":"keyed"`，必须给非空 key_by，返回 by_key。不要使用 rows 或 table。
顶层 `"order_by":[{"field":"金额","descending":true},{"field":"机构编号"}]` 按分组键或指标稳定排序，1 至 16 个不重复字段，默认升序、空值最后。仅用于 groups。与 top_n 同用时首字段及方向匹配 metric 与 descending，分区内先排再截，include 按主指标保留并列。透视轴不受影响。
导出透视矩阵时在 XLSX 侧指定 --pivot-result，透视不配显示倍率。普通报表不加 pivot。计算使用 --output-temp，交接 result_file、sha256、cleanup_manifest，按 XLSX 主入口 --from-compute 处理。消费已返回 source_cleanup_complete=true 时不重复清理。

完成主入口只读自检后，在任务目录执行一次计算。stdin 为完整查询 JSON，也可用 `--query 查询.json`。几百行以上只预读必要表头和取数规则，再把完整范围提交给脚本。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" compute --query \"月报查询.json\" --output-temp \"月报计算.json\"")
```

`compute --capabilities` 返回接口版本、输入输出 schema 及支持的聚合、派生、筛选操作和日期桶、缺配策略、输出布局。下例先按机构编号补充区域，然后按机构和月份汇总，单位转换只作用于显示值。

```json
{
  "schema_version": "tabular_compute_v1",
  "sources": {
    "fact": {"file": "明细.xlsx", "sheet": "明细", "range": "A1:E5001", "header_rows": 1,
      "types": {"机构编号": "text", "金额": "decimal", "日期": "date"}},
    "dim": {"file": "明细.xlsx", "sheet": "机构", "range": "A1:B101", "header_rows": 1,
      "types": {"机构编号": "text"}}
  },
  "from": "fact",
  "lookups": [{"source": "dim", "on": [{"left": "机构编号", "right": "机构编号"}],
    "cardinality": "many_to_one", "select": {"区域": "区域"}, "on_missing": "reject"}],
  "where": {"and": [
    {"column": "机构编号", "op": "not_blank"},
    {"column": "业务类型", "op": "in", "value": ["对公", "零售"]}
  ]},
  "date_buckets": [{"column": "日期", "as": "月份", "unit": "month"}],
  "group_by": ["机构编号", "月份"],
  "aggregates": {
    "金额": {"op": "sum", "column": "金额", "where": {"column": "状态", "op": "eq", "value": "已入账"}},
    "笔数": {"op": "count"}
  },
  "derived": {
    "同比": {"op": "period_change", "metric": "金额", "partition_by": ["机构编号"],
      "period": "月份", "offset": 12, "on_missing": "blank", "zero_denominator": "blank"},
    "当月占比": {"op": "share", "metric": "金额", "partition_by": ["月份"], "zero_denominator": "blank"}
  },
  "formats": {
    "金额": {"scale": "0.0001", "decimals": 2, "thousands": true, "suffix": "万元"},
    "同比": {"percent": true, "decimals": 2},
    "当月占比": {"percent": true, "decimals": 2}
  },
  "output": {"layout": "keyed", "key_by": ["机构编号", "月份"]}
}
```

## 大表统计与核对

查询顶层可设 `"streaming":true`。单个选区超过 20 万格自动尝试，`false` 强制普通模式并沿用原上限。示例按机构汇总，范围必须换成实际数据范围，不要把合计行或表尾空行纳入计行口径。

```json
{"schema_version":"tabular_compute_v1","streaming":true,"sources":{"f":{"file":"明细.xlsx","sheet":"明细","range":"A1:B100004","header_rows":1,"types":{"金额":"decimal"}}},"from":"f","group_by":["机构"],"aggregates":{"金额合计":{"op":"sum","column":"金额"},"有效笔数":{"op":"count","column":"金额"},"平均金额":{"op":"mean","column":"金额"}}}
```

- 一个来源、一个矩形，首行单层表头，至多 256 列、1600 万位置、1 万组。仅取所选表及必要共享数据。压缩文件仍作有界快照，共享文本有上限。选区内合并单元格、公式重算、多源联查、透视、行乘积、特殊业务清洗和可见行过滤请用普通模式。支持 `types`、日期分桶、筛选、条件指标、分组及其派生和排序。数值编号补零须明确 `zero_pad`。只用保存值，缓存时效未核验。
- 支持 `sum/count/mean/min/max`，均值按所有有效值和数量统一计算。去重计数、中位数、分位数无法在此路径保证精确时拒绝，禁止拆页后相加或取平均。未存储的行按物理范围保留，`count` 不指定列时也计空行。筛选未知行单列，不作为空白或零。目标表尾部损坏时不交付前半段的伪完整统计。
- 共享字符串 XML 语法损坏时，舍弃整张字符串表，引用这些字符串的单元格标为未知。仅使用独立数值列时仍可计算。表头无法确定、触发 XML 安全限制等情况停止。
- `reconciliation` 在 Top N 和显示换算前核对，`grouped_rows` 为全部匹配行，`control_totals` 为求和与计数原值。结合 `business_quality` 的空白、排除和待核行及 `metric_integrity` 的有效行、空白、不可用和条件排除数判断。平衡只说明本次选区内部一致，不证明范围外无遗漏。部分结果禁止自动填报。流式类型错误报告首次失败批次，修正后重新检查全范围。
- 只支持过渡版 XLSX/XLSM，在原 ZIP 预算内执行。未选表内容不核验。普通模式保留原有样式识别与恢复能力。

## 输入与计算

| 字段 | 约定 |
|---|---|
| `sources`、`from` | 提供 1–16 个命名来源和事实来源名。每个来源要求 `file`、`sheet`、A1 `range`、物理 `header_rows`（整数或如 `"2:3"`）。输入为任务顶层裸文件名。可用 `sha256` 绑定输入，`formulas` 选 `cached`（默认）或 `reject`。范围包括保存时隐藏与筛掉的物理行。 |
| 列名和类型 | 类型转换失败时停止计算，`diagnostics` 返回选区内的异常格总数及最多 10 个样例，含工作表和从 1 开始的物理格址（如 `C5`）。使用唯一表头路径，路径分量用 ` / ` 连接。无表头或重名使用输出于物理预览的列号，例如 `col:A`。可声明 `text`、`decimal`、`date`、`boolean`。文本编号原样保留；数字编号仅在已识别简单零掩码或声明 `{"type":"text","zero_pad":6}` 时补零。数值用原读取得到的精确保存值，明确使用的公式缓存时效未核验。 `types` 清洗默认关闭，获授权后按列开启。实际清洗的格数记在结果 `sources` 对应来源的 `cleaning_applied`，公式错误缓存仍按 `partial` 或拒绝处理。 |
| `types` 清洗示例 | `{"types":{"id":{"type":"text","trim":true},"amount":{"type":"decimal","allow_thousands":true,"strip_prefix":"￥"}}}`（`strip_prefix` 为单个字符串）。 |
| `lookups` | 按序补列，`select` 为“新列名 → 维表列名”。维表键唯一；`one_to_one` 同时验证事实键唯一。空键拒绝。缺配默认 `reject`，在 `diagnostics` 报联查来源、全部缺配行数及最多 10 个去重键样例和对应的首个物理行号（从 1 开始）。长值或路径样式值会遮蔽。可显式选 `blank` 保留未匹配行并核对计数。 |
| `where` | `and` 或 `or` 包含子条件数组，可嵌套。条件含 `column`、`op`、可选 `value`。比较支持 `eq/ne/lt/le/gt/ge`，列表支持 `in/not_in`，文本支持文字字面量 `contains/startswith`，无值条件为 `is_blank/not_blank`。空格和大小写原样比较；空值不满足普通比较。未声明类型时维持保存值与条件各自的类型，整数和十进制数可精确比较，文字与数字不会互相强转。不同类型的非空值不满足标量比较。声明 `decimal` 时支持十进制字符串常量。 |
| `date_buckets` | 日期类型接受 ISO `YYYY-MM-DD` 文本与工作簿 1900/1904 的保存序列。序列的小数时间部分不影响日期分桶；1900 系统从序列 1 起算并拒绝伪日期 60，1904 系统从序列 0 起算。超出各纪元可表示日期范围或未知纪元时拒绝。桶单位为 `year/quarter/month`。 |
| `aggregates` | `sum/count/count_distinct/min/max/mean/median/quantile`。`count` 省略 `column` 时计行，指定列时计非空。分位数传 0–1 的 `q`，相邻排序值线性插值。无可用数字时数值指标为空。指标级 `where` 作用于全局筛选后的组。多对一联查补入的固定数值（如年度预算），按维表键分组后用 `max` 或 `min` 取值，避免事实明细重复累加。 |
| `derived` | 依声明顺序计算。四则 `add/subtract/multiply/divide` 的 `left/right` 接收十进制常量或 `{"metric":"金额"}`。同比与环比共用 `period_change`，按日历桶回看 `offset`，声明其余组键为 `partition_by`。缺期 `on_missing` 默认 `reject`，可设 `blank`。`share` 用本组 `metric` 除以同一 `partition_by` 内该指标的和，省略分区时以全部组为分母。比率与 `share` 的零分母默认 `reject`，可设 `blank`。 |
| 排名与 TopN | `derived` 的 `rank` 必填 `metric`，可选布尔值 `descending`（默认 `true` 降序，`false` 升序）。指定 `partition_by`（如 `["月份"]`）时在各分区内排名，省略或传空数组时在全部分组结果上排名。同值同名次，后续名次跳号（如 1、1、3）。 空值不参与排名。顶层 `top_n` 在派生完成后应用，必填 `metric`、`n`，可选 `partition_by`、`descending` 和 `ties`（默认 `include`，或 `truncate`）。未指定 order_by 时并列截断沿源分组顺序。 |
| `pivot` | 可选 `{"rows":["区域"],"columns":["月份"],"metrics":["金额","笔数"]}`。在匹配事实行上按两轴重新聚合，支持基础指标及其条件，空交叉为 null。按轴首次出现顺序输出；顶层 TopN 只作用于分组结果。若用 `fill_table_by_key` 回填 WPS 宽表，用 `output.layout="keyed"` 按行键输出，在同一次查询用指标级 `where` 将各季度或类别展开为 `by_key` 指标。 |
| `formats` | 可选十进制 `scale`、0–20 位 `decimals`、`thousands`、`percent`、`suffix`。保留未放缩的 `raw`；`display` 执行设置。金额求和使用精确十进制，均值和除法使用 34 位有效数字，格式化采用 half-even。 |

联查键校验失败时，`diagnostics` 给出 `lookup_index`、`lookup_source` 与 `side`。重复键报告冲突键数与涉及的总行数，最多列出 10 个键及每键前 5 个物理行号。空键报告空键行总数及前 10 个物理行号。行号从 1 开始，超出任一样例上限时 `sample_truncated=true`。请先在数据源中补全或排除空键行，查询的 `where` 在联查之后执行。

## 输出、使用和清理

- `tabular_compute_result_v1` 输出完整分组或按键结果、可选透视矩阵、来源范围、摘要、覆盖和公式缓存依据。按键字段应为非空文本或日期，必须唯一。索引用有序 JSON 数组编码，例如 `["001","2026-11"]`。每项 `values` 以指标名定位，含 `raw` 和 `display`。十进制 `raw` 为字符串。
- 退出 0 为 `ok`，退出 3 为 `partial`，退出 1 为拒绝或失败，CLI 参数错误为 2。核对来源局部缺口；文档回填只接受 `ok`。若 stdout 的完整结果超过 32 KiB，计算命令返回预算错误，不返回截断 JSON。
- 预计输出较大或需要直接回填时，在同一调用给 `--output-temp`（上限 16 MiB）。文件预登记并独占创建，回执含 `result_file`、`sha256`、`bytes`、`cleanup_manifest`。将前两个字段交给文档编辑脚本。该文件仅用于任务交接。
- 未由消费者清理时，消费、停止或失败后调用原提供方的 `compute --cleanup <回执中的清理清单裸文件名>`。要求 `cleanup_complete=true`；文件身份变化报告清理未完成。清单只登记计算中间件，文档的发布和归档仍由文档入口处理。
