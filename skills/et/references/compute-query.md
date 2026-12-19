# 业务统计与结果交接

## 目录

- 原件统计
- 查询与结果核对
- 输入与计算
- 输出、使用和清理
- 筛选、指标与填报质量

完成主入口自检后，使用 `"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/et_cli.py" compute`。 特殊选区、单位或公式可信度读 `<skill-root>/references/compute-evidence.md`。多区域、跨文件、流式或批次核对读 `<skill-root>/references/compute-batch.md`。

## 原件统计

单纯回答时不传输出路径。用带引号的 heredoc 提交完整查询，例如

```json
{"schema_version":"tabular_compute_v1","sources":{"f":{"file":"明细.et","sheet":"明细","range":"A1:C501","header_rows":1}},"from":"f","aggregates":{"合计":{"op":"sum","column":"金额"},"笔数":{"op":"count"}}}
```

按更新日期分月汇总并计算环比。date_buckets 是数组，as 命名的月份列同时用于 group_by 和 period_change 的 period。缺上月时留空。

```json
{"schema_version":"tabular_compute_v1","sources":{"f":{"file":"明细.et","sheet":"明细","range":"A1:B3","header_rows":1,"types":{"更新日期":"date"}}},"from":"f","date_buckets":[{"column":"更新日期","unit":"month","as":"更新月份"}],"group_by":["更新月份"],"aggregates":{"合计":{"op":"sum","column":"金额"}},"derived":{"环比":{"op":"period_change","metric":"合计","period":"更新月份","partition_by":[],"offset":1,"on_missing":"blank"}}}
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

ET 接受当前解析器支持的 ET/ETT 及有限兼容旧 XLS。BIFF 数字受保存的二进制精度约束。可选 lxml 为已通过安全校验的较大工作表提供流式解析，包含空白命名空间 URI 的工作表走标准库。lxml 在交付首行前拒绝已通过安全校验的 XML 时，自动用标准库重读同一部件。已交付行后发生解析错误时，报告工作表读取缺口。默认用标准库核对 XML 边界，补齐唯一缺失的外层结束标签、隔离可定位的单个损坏值或保留已闭合的记录前缀。前缀恢复仍使该表统计为 `partial`。显式 `--recover-xml` 需 lxml，优先尝试更宽松的工作表语法恢复，一旦使用该恢复结果就按整表未核实处理。解析与恢复共用同一资源预算，超限按资源错误返回。

`source_status` 和 `source_partial` 保留原件状态。每个来源的 `range_integrity` 覆盖整个声明矩形，`field_integrity` 另外核对全部表头和查询依赖的数据列，`required_columns` 给出物理列。依赖包括分组、筛选、条件聚合、日期分桶、逐行乘积、关联两侧的键及维表取值。透视行、列维度也参与核验。仅计物理行时核验表头、范围与结构，返回 `row_basis=physical_range`，无需取值列。显式类型、所用列公式政策、合并和关联校验继续执行。

例如 A1:C100 中 A 是机构，B 是金额，C 是备注。C2 无公式缓存时，按 A 汇总 B 可返回 `ok`，同时保留 `range_integrity.status=unverified`。若按 C 筛选或分组，该缺口仍影响统计。所有来源的字段均完整且其他检查通过才可交接。已保存的可用公式缓存计入 `formula_caches_used`，时效未经核验。无法定位的风险不得按列排除。

按原件计算后，若 `source_partial=true`，分别核对整本、矩形和实际字段状态。已核实所用字段且计算整体成功时，可按计算回执的 SHA-256 交接原始结果文件，保留来源缺口。表头、关联、筛选、分组、指标任一未核实则不发布。图形说明不作为计算列。

### 筛选、指标与填报质量

查询顶层可选 `"quality":{"business_key":["机构编号","合同号"],"required_fields":["贷款余额"]}`，两组均使用事实表原字段名，各最多 16 项。只报告填报质量，不删除记录或更改数值。通过 `compute --capabilities` 核对 `metric_integrity_version=1`。

- `business_quality` 的 physical_rows、nonempty_rows、blank_rows、unknown_rows 描述声明范围内数据行。selected_rows、excluded_rows、filter_unknown_rows 区分入选、已排除及无法判断。key_valid_rows 是入选行中键完整的行数，不去重。required_valid_rows、required_blank_rows、required_unknown_rows 区分必填项完整、空白及有缺口。去重使用 count_distinct。计数仍含保存时隐藏的物理行。counts_provisional 表示来源有未定位或结构风险。
- `metric_integrity` 逐项核对基础指标和派生依赖，`group_integrity` 核对公共分组和筛选，`pivot_integrity` 另核验透视轴和选用的指标。明确排除的行不影响其金额列，损坏的条件字段不按空白匹配。联查先于筛选，维表异常、显式类型错误、合并冲突及未定位风险保守处理。
- 未核实的数字只代表可读取部分。排序或 Top N 受影响时需重新查询。需要交接已核实的部分时，按原始业务条件单独请求相应指标并确认整体 ok。不得手改计算文件。
