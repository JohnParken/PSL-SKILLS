# 业务统计与结果交接

## 目录

- 原生业务统计与恢复
- 查询与结果核对
- 输入与计算
- 输出、使用和清理

完成主入口自检后，使用 `"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/run_xlsx_task.py" compute`。 特殊选区、单位或公式可信度读 `<skill-root>/references/compute-evidence.md`。多区域、跨文件、流式或批次核对读 `<skill-root>/references/compute-batch.md`。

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

按更新日期分月汇总并计算环比。date_buckets 是数组，as 命名的月份列同时用于 group_by 和 period_change 的 period。缺上月时留空。

```json
{"schema_version":"tabular_compute_v1","sources":{"f":{"file":"明细.xlsx","sheet":"明细","range":"A1:B3","header_rows":1,"types":{"更新日期":"date"}}},"from":"f","date_buckets":[{"column":"更新日期","unit":"month","as":"更新月份"}],"group_by":["更新月份"],"aggregates":{"合计":{"op":"sum","column":"金额"}},"derived":{"环比":{"op":"period_change","metric":"合计","period":"更新月份","partition_by":[],"offset":1,"on_missing":"blank"}}}
```

## 查询与结果核对

选区首行作表头用 `"header_row_count":1`，指定工作表物理行用 `header_rows`，二选一。区域边界不明先探测。候选表头、分段和合计行须核实后再用。

保留文本编号前导零和十进制原值。缺失、冲突和推导值分别说明。逐项检查 metric_integrity、business_quality、reconciliation、有效行与缺口。退出 3 仅报告已确认部分，待核行数用 filter_unknown_rows。自动填报须同时满足 safe_for_automatic_handoff=true、review_required=false，缓存时效未核实不得自动交接。

## 输入与计算

compute 在 sources 的 types 中可声明 `{"统计期":{"type":"date","period_start":true},"净额":{"type":"decimal","allow_thousands":true,"allow_parentheses":true},"执行率":{"type":"decimal","allow_percent":true},"机构代码":"text"}`。按季分组使用 date_buckets 的 quarter。文本编号保留前导零，金额和比例按各自原单位统计。

日期字符串类型 date 仍只接受 ISO 日期文本及有效日期序列。对象形式 {"type":"date"} 还接受年在前的中文、斜线或短横线日期及可选时分秒，按日统计，校验时钟范围。period_start 为 true 才将 2025年6月、2025-06、2025年第二季度、2025-Q2 等期间映射到期初，仅用于相应粒度或更粗的分组。期初不代表实际发生日。累计区间和含时区文本不猜测。

allow_parentheses 将 (1,250.25) 解释为负数，千分位要同时开启 allow_thousands。allow_percent 只将带 % 或 ％ 的文本除以一百，数值格和无百分号文本按原值统计。隐式数值聚合拒绝带前导零的整数文本和至少 16 位的整数文本。已确认是金额时显式声明 decimal。分组、关联和去重使用原始文本或明确的 text 类型。

**明细与金额口径**　以下可选项放在查询顶层，普通及流式计算共用。仅主表使用明细策略和类型隔离。关联表仍严格校验。

- 默认检查第一列的完整合计标签和多列重复表头，不自动删除。先查看来源下的 `detail_rows`。指定 `"detail_policy":{"column":"机构","mode":"report"}` 可检查其他标记列。有明确的明细统计要求时用 `"mode":"exclude"`，在声明类型转换前排除标记列去空格后完整匹配的合计、小计、总计、累计、全行合计等行，以及所有列完全重现表头的行。保留“合计公司”等名称，不猜测带机构前缀的汇总行。标记字段有缺口时禁止据此排除。被排除行数和行号示例在 `detail_rows`，`business_quality.physical_rows` 按排除后的行计。
- `types` 类型转换默认遇错停止。明确允许保留可用数据时设 `"type_errors":"isolate"`，查看来源下 `type_errors.count` 和前八个格址。缺口不按零填补，不作普通空白匹配。受影响指标标为未核实。此选项不放宽文件安全、表头、查询配置、关联和专用业务类型检查。
- 默认按原始精度求和。明确舍入规则后才设 `"amount_policy":{"column":"金额","decimal_places":2,"rounding":"half_up","round_at":"after_sum"}`。仅对指定列的 sum 生效，支持 0 至 12 位、half_up 或 half_even。per_row 逐笔舍入再加，after_sum 每组完整汇总后舍入，保留舍入前核对，派生和排名采用舍入后的组值。均值、筛选和分组键仍用原值。不与透视混用。查看 `rounding_totals` 中原合计、舍入后总额和差额，组舍入之和与总额舍入可能不同。
- 分组依据有缺口时，`matched_rows` 只计可分配行。分别报告 `group_coverage.sum_metrics` 下的 all_known_amount、allocated_amount、unallocated_amount，口径为全局筛选及指标条件已确认、Top N 截取前、汇总后舍入前的已知和。无可确认金额时为 null。无法分配的行单列，结果为 partial。空白分组键若属于必填项，请声明 quality.business_key。
- `formulas: reject` 检查统计依赖列，未使用的备注公式不阻断统计。查看 `review_required`、`review_reasons` 和 `safe_for_automatic_handoff`，包括临时计算回执。必填或业务键缺失、未核实结果及尚未排除的疑似汇总行均暂停自动填报。先核实或修正原始数据再重算。balanced 只表示内部核对平衡。各消费入口的公式缓存、完整性和文件指纹限制仍生效。


| 字段 | 约定 |
|---|---|
| `sources`、`from` | 提供 1–16 个命名来源和事实来源名。每个来源要求 `file`、`sheet`、A1 `range`、物理 `header_rows`（整数或如 `"2:3"`）或相对 `header_row_count`。输入为任务顶层裸文件名。可用 `sha256` 绑定输入，`formulas` 选 `cached`（默认）、`reject`、`verified` 或 `recover_safe`。范围包括保存时隐藏与筛掉的物理行。 |
| 列名和类型 | 类型转换失败时停止计算，`diagnostics` 返回选区内的异常格总数及最多 10 个样例，含工作表和从 1 开始的物理格址（如 `C5`）。使用唯一表头路径，路径分量用 ` / ` 连接。无表头或重名使用输出于物理预览的列号，例如 `col:A`。可声明 `text`、`decimal`、`date`、`boolean`。文本编号原样保留；数字编号仅在已识别简单零掩码或声明 `{"type":"text","zero_pad":6}` 时补零。数值用原读取得到的精确保存值，明确使用的公式缓存时效未核验。 `types` 清洗默认关闭，获授权后按列开启。实际清洗的格数记在结果 `sources` 对应来源的 `cleaning_applied`，公式错误缓存仍按 `partial` 或拒绝处理。 |
| `types` 清洗示例 | `{"types":{"id":{"type":"text","trim":true},"amount":{"type":"decimal","allow_thousands":true,"strip_prefix":"￥"}}}`（`strip_prefix` 为单个字符串）。 |
| `lookups` | 按序补列，`select` 为“新列名 → 维表列名”。维表键唯一；`one_to_one` 同时验证事实键唯一。空键拒绝。缺配默认 `reject`，在 `diagnostics` 报联查来源、全部缺配行数及最多 10 个去重键样例和对应的首个物理行号（从 1 开始）。长值或路径样式值会遮蔽。可显式选 `blank` 保留未匹配行并核对计数。 |
| `where` | `and` 或 `or` 包含子条件数组，可嵌套。条件含 `column`、`op`、可选 `value`。比较支持 `eq/ne/lt/le/gt/ge`，列表支持 `in/not_in`，文本支持文字字面量 `contains/startswith`，无值条件为 `is_blank/not_blank`。空格和大小写原样比较；空值不满足普通比较。未声明类型时维持保存值与条件各自的类型，整数和十进制数可精确比较，文字与数字不会互相强转。不同类型的非空值不满足标量比较。声明 `decimal` 时支持十进制字符串常量。 |
| `date_buckets` | 日期类型接受 ISO `YYYY-MM-DD` 文本与工作簿 1900/1904 的保存序列。序列的小数时间部分不影响日期分桶；1900 系统从序列 1 起算并拒绝伪日期 60，1904 系统从序列 0 起算。超出各纪元可表示日期范围或未知纪元时拒绝。桶单位为 `year/quarter/month`。 |
| `group_by` | 顶层传列名数组，如 `"group_by":["机构"]`。省略时计算全局指标。核对分组键缺口与未分配金额。 |
| `aggregates` | `sum/count/count_distinct/min/max/mean/median/quantile`。`count` 省略 `column` 时计行，指定列时计非空。分位数传 0–1 的 `q`，相邻排序值线性插值。无可用数字时数值指标为空。指标级 `where` 作用于全局筛选后的组。多对一联查补入的固定数值（如年度预算），按维表键分组后用 `max` 或 `min` 取值，避免事实明细重复累加。 |
| `derived` | 依声明顺序计算。四则 `add/subtract/multiply/divide` 的 `left/right` 接收十进制常量或 `{"metric":"金额"}`。同比与环比共用 `period_change`，按日历桶回看 `offset`，声明其余组键为 `partition_by`。缺期 `on_missing` 默认 `reject`，可设 `blank`。`share` 用本组 `metric` 除以同一 `partition_by` 内该指标的和，省略分区时以全部组为分母。比率与 `share` 的零分母默认 `reject`，可设 `blank`。 |
| 排名与 TopN | `derived` 的 `rank` 必填 `metric`，可选布尔值 `descending`（默认 `true` 降序，`false` 升序）。指定 `partition_by`（如 `["月份"]`）时在各分区内排名，省略或传空数组时在全部分组结果上排名。同值同名次，后续名次跳号（如 1、1、3）。 空值不参与排名。顶层 `top_n` 在派生完成后应用，必填 `metric`、`n`，可选 `partition_by`、`descending` 和 `ties`（默认 `include`，或 `truncate`）。未指定 order_by 时并列截断沿源分组顺序。 |
| `pivot` | 可选 `{"rows":["区域"],"columns":["月份"],"metrics":["金额","笔数"]}`。在匹配事实行上按两轴重新聚合，支持基础指标及其条件，空交叉为 null。按轴首次出现顺序输出；顶层 TopN 只作用于分组结果。若用 `fill_table_by_key` 回填 WPS 宽表，用 `output.layout="keyed"` 按行键输出，在同一次查询用指标级 `where` 将各季度或类别展开为 `by_key` 指标。 |
| `formats` | 可选十进制 `scale`、0–20 位 `decimals`、`thousands`、`percent`、`suffix`。保留未放缩的 `raw`；`display` 执行设置。金额求和使用精确十进制，均值和除法使用 34 位有效数字，格式化采用 half-even。 |

联查键校验失败时，`diagnostics` 给出 `lookup_index`、`lookup_source` 与 `side`。重复键报告冲突键数与涉及的总行数，最多列出 10 个键及每键前 5 个物理行号。空键报告空键行总数及前 10 个物理行号。行号从 1 开始，超出任一样例上限时 `sample_truncated=true`。请先在数据源中补全或排除空键行，查询的 `where` 在联查之后执行。

## 输出、使用和清理

- `tabular_compute_result_v1` 输出完整分组或按键结果、可选透视矩阵、来源范围、摘要、覆盖和公式缓存依据。按键字段应为非空文本或日期，必须唯一。索引用有序 JSON 数组编码，例如 `["001","2026-11"]`。每项 `values` 以指标名定位，含 `raw` 和 `display`。十进制 `raw` 为字符串。
- 退出 0 为 `ok`，退出 3 为 `partial`，退出 1 为拒绝或失败，CLI 参数错误为 2。核对来源局部缺口；文档回填只接受 `ok`。若 stdout 的完整结果超过 32 KiB，计算命令返回预算错误，不返回截断 JSON。
- 大分组新建原值汇总表选 --output-pages。普通结果需要文档或模板回填时，在同一调用给 `--output-temp`（上限 16 MiB）。文件预登记并独占创建，回执含 `result_file`、`sha256`、`bytes`、`cleanup_manifest`。将前两个字段交给文档编辑脚本。该文件仅用于任务交接。
- 未由消费者清理时，消费、停止或失败后调用原提供方的 `compute --cleanup <回执中的清理清单裸文件名>`。要求 `cleanup_complete=true`；文件身份变化报告清理未完成。清单只登记计算中间件，文档的发布和归档仍由文档入口处理。
