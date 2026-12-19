# CSV/TSV 受控互转、分析结果导出与 ET/ETT 交接

## 目录

- 配对自检与操作选择
- 多份 ET 按编号求和填报
- ET 单表直接回填 XLSX
- 同轮分步填报
- ET 原件直接交付与批量计划
- 计划排序、公式与同簿多表
- ET 关联、单位、分区排名与公式
- 原件缺口与交付核验
- 局部值缺口的交接
- 完整计算结果
- CSV/TSV 受控互转 `xlsx_tabular.py`
- 分析结果导出静态 XLSX `xlsx_result_export.py`
- 消费 ET/ETT 完整提取 JSON

## 配对自检与操作选择

配对 ET 能读取的旧版 `.xls`（如 BIFF8）与 `.et/.ett` 同走以下原件交接入口，包括 workflow inspect 的 `et_transfer:true` 和 et_sum_fill_v1。只传任务根目录裸文件名，仍须核验实际格式和来源覆盖。

`--from-compute` 按 raw 写入，超过 15 位有效数字时保真写文本，核对 exact_text_metrics。`formats.decimals` 只控制显示。需要数值型金额且允许舍入时，对指定列的 sum 设置 amount_policy 并核对舍入差额及最终精度。该策略不直接舍入 share 等派生比率。

按双方实际读取的 SKILL.md 路径核对配对安装，任务目录与安装目录分离。完成 ET 只读自检和 XLSX 的 `xlsx_cli.py run check --write`，确认 `task_write_check=passed`。直接交接无需配置 ET 路径或导出临时 JSON。

仅在受信任的只读安装根（至多 256 个直属项）内检查相邻提供方声明。目录和 name 保持一致。按 psl.spreadsheet.et 的 spreadsheet.et.transfer v1 识别，旧版无声明仅兼容原 et 目录和名称。遇到同能力冲突、版本不符或来源不可信时停止，不从任务目录或环境变量加载代码。

新建和编辑入口核对 `ET_TRANSFER_VERSION=1` 后调用 `transfer_values(data, source, limit)`。消费者声明 `from_et_edit=1`、`from_et=1`、`et_plan=2`、`et_transfer_required=1`，实际调用还须核对提供方。直接复制和计划只接收 ET/ETT 或兼容的 XLS 原件，提供方缺失或不兼容时停止，禁止手工转写或用提取 JSON 冒充原样复制。

其他能力由 `xlsx_cli.py capabilities` 返回 et_lookup、metric_unit、et_report_ops、compute_fill、pivot_result、et_sum_fill，版本各为 1。使用前核对所需能力。以下均在任务根执行，命令前缀和发布检查遵循主入口。

- 单个来源按键回填用 `--from-et-edit`，多源模板用 `--apply-plan`。
- 新建原样副本用 `--from-et`，筛选、分组求和、排序、排名、动态比率及同簿多表用 `--et-plan`。
- 多指标或逐行计算先用 ET compute，再按“完整计算结果”交接。

## 多份 ET 按编号求和填报

核对同一单位、各表范围、表头和编号列。值完整的元数据提示无需额外确认。模板已有编号时不用 fill_rows。复杂表头和多源计划见 `<skill-root>/references/plan-contract.md`。

用 `run_xlsx_task.py --ai-notice-cell 汇总 D1 --apply-plan 月报.xlsx`，D1 须为空。stdin 如下，按实际来源增减 sources。用户要求某期没有记录就保持空白时，顶层加 `"missing_target":"keep_blank"`，不清除已有值。

```json
{"schema_version":"et_sum_fill_v1","unit":"元","target":{"path":"模板.xlsx","sheet":"汇总","range":"A1:C4","key":"A"},"sources":[{"path":"本期.et","sheet":"数据","range":"A1:B5","key":"A","measure":"B","column":"B","period":"本期"},{"path":"上期.et","sheet":"数据","range":"A1:B4","key":"A","measure":"B","column":"C","period":"上期"}]}
```

## ET 单表直接回填 XLSX

先确认两表名称、首行列名及编号类型。上传模板或上轮交接件用 `--edit 模板.xlsx --output 结果.xlsx`，只传裸文件名。示例中双方用“编号”匹配，D1 是已核实可放声明的空格。stdin 只传一个不超过 64 KiB 的映射对象。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" --ai-notice-cell 台账 D1 --from-et-edit 来源.et --edit 模板.xlsx --output 结果.xlsx <<'JSON'\n{\"sheet\":\"数据\",\"target\":\"台账\",\"key\":\"编号\",\"columns\":{\"金额\":\"金额\"}}\nJSON\n")
```

`columns` 从来源列名映射到目标列名，不含编号。目标键名不同时用 target_key，例如

```json
{"sheet":"数据","target":"台账","key":"编号","target_key":"代码","columns":{"金额":"余额","分类":"类别"}}
```

- 单个 ET/ETT 和单个 XLSX 工作表，首行是列名。key 是来源列名，target_key 默认同名。按保存值和类型精确匹配，文本前导零有效。按键匹配时，两侧非空数据行均需唯一且非公式的编号。列名必须唯一可解析。受来源提取 16 MiB、20 万单元格等限制，不拼接分页数据。
- 默认 mode=match，目标每个编号必须命中。用户允许保留未匹配行时可加 `"unmatched":"keep"`，全未匹配仍拒绝。多余来源行不追加。默认 overwrite=blank_only，明确允许更新已有值才用 replace_values。不能覆盖公式，不能用缺失值清空。请确认单位、日期和模板显示格式一致，不自动换算或复制来源样式。
- 映射列存在合法空白时默认拒绝。经业务确认可加 `"on_missing_source":"skip"` 保留目标原值；`"keep_blank"` 要求目标原本为空，否则拒绝。不会清空已有值，来源不完整、缺缓存或公式错误仍不可按空白放行。同一行其他字段照填，不用空字符串代替空格。回执 `missing_source_cells` 统计跳过的映射格。
- 仅表头模板用 `"mode":"fill_rows"`，编号无需写入 columns，从第二行起按源表行序自动填充。任何已有业务明细、overwrite 或 unmatched 参数都会拒绝。已有编号的模板用默认匹配模式。
- 可选外层 `--expected-sha256` 绑定 ET 原件，JSON 顶层 template_sha256 绑定模板。沿用新建的元数据缺口和公式缓存授权规则。只接受可完整重算的模板。要求最低匹配数用外层 `--min-data-rows N`。不支持空交付、清空、保留缓存或旧版退出方式。
- 核对 et_transfer 的来源摘要、模板摘要、source_status 和缓存状态。content_summary 给出 source_data_rows、matched_rows、unused_source_rows、unmatched_target_rows 和 output_data_rows。发布失败保留原件，交付退出 4 时按原发布回执仅补归档。
- 直接累计多笔流水时，用 `--from-et-edit 来源.et --edit 原始台账.xlsx --output 新台账.xlsx` 配声明参数和 `{"sheet":"到账","target":"台账","key":"编号","columns":{"到账金额":"累计金额"},"mode":"group_sum","overwrite":"add_values"}`。只在用户明确要求按键求和再累加时使用。限一列完整数值增量、唯一目标键，源键全部须能匹配，未到账的目标键如须保留另加 unmatched=keep。禁止续改重复累加，勿把已累加结果再次当原始模板。回执核对 source_data_rows、source_groups、matched_rows。

## 同轮分步填报

1. 用户明确要求分步保存才用 `--header-draft --create 台账.xlsx` 创建表头初稿。核对归档和 `same_turn_edit_ready=true`，记录回执中的 output、sha256。初稿的 `requires_continuation=true`，不能当作填好版交付。用户只要空模板时用 `--allow-empty-data`。
2. 用实际来源、文件名、上次摘要、空白声明位置和预期行数替换下面的示例。沿用同名文件及原声明位置。仅表头续填用 fill_rows，已有编号按键匹配时省略 mode。

```text
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" --ai-notice-cell 台账 D1 --from-et-edit 来源.et --continue-edit 台账.xlsx 上次发布摘要 --min-data-rows 3 <<'JSON'\n{\"sheet\":\"数据\",\"target\":\"台账\",\"key\":\"编号\",\"columns\":{\"金额\":\"金额\"},\"mode\":\"fill_rows\"}\nJSON")
```

3. 核对最终数据行数、匹配数、归档和 task_complete。收到 et_edit_source_required 时核对来源和最新回执，补齐上述参数重新提交映射。禁止把映射套入 arguments/configs。续填未完成须说明只保留了初稿。

## ET 原件直接交付与批量计划

先用 ET 概况确认表名。sheet 是源表名，target 是目标表名。发布前核对表名、列名和运算。允许新增声明页用 `--ai-notice`，限定单表改用 `--ai-notice-cell 明细 D1` 等已核实空格。各文件声明位置不同时分开执行。

- 仅当目标内容与原表一致时用 `run_xlsx_task.py --ai-notice --from-et 原件.et 清单.xlsx`，无需 stdin。仅复制空模板用 `--allow-empty-data`。需要业务明细加 `--require-data`，默认跳过首行，或指定 `--header-rows 2 --min-data-rows 3`，对每张输出表生效。只保留安全的补零、固定小数、千分位、百分比、日期时间和文本格式，核对 `unsupported_formats`。原数值不缩放。
- 筛选、投影、分组求和、多个文件使用 `run_xlsx_task.py --ai-notice --et-plan 原件.et`。文件名写在 stdin 的 outputs 数组中，命令末尾不追加输出名、`--create` 或 `--apply-plan`。最多 12 份输出，64 KiB 计划。只要筛选或只要求和时仅保留对应项。只传 output 表示原样复制所有表。单份汇总也可用。按用户要求指定 target 工作表和 label 合计列名。

```json
{"outputs":[{"output":"清单.xlsx"},{"output":"筛选.xlsx","sheet":"明细","filters":[{"column":"金额","op":">","value":100}],"columns":["编号","金额"]},{"output":"合计.xlsx","sheet":"明细","target":"汇总","sum":"金额","label":"总金额"}]}
```

首行须有不重复的文本列名，多个 filters 同时满足，支持 =、!=、>、>=、<、<=。sum 可配 group_by 文本列名数组，金额必须为数值。零匹配先核实条件，仅当用户明确允许空清单时给外层命令加 `--allow-empty-data`，不要把 allow_empty_data 放进 outputs。未获授权则停止。派生计划固定一行表头。核对每项 matched_rows、output_data_rows、归档及实际文件，部分失败只补未生成项。可选 `--expected-sha256` 只校验原件摘要。

### 计划排序、公式与同簿多表

`et_report=1` 支持按投影后的表头排序，空值最后。指定 `rank_by` 追加降序的静态排名（1、1、3）。`ratio` 只生成同一行两列数值相除的动态公式，分母为零或缺值停止。`total` 在首列写合计，其他指定数值列写 SUM 公式，合计行不计入明细。同簿汇总和明细须在同一 output 用 sheets 指定 1 至 12 张非空且不重名的目标表，不嵌套。
```json
{"outputs":[{"output":"报表.xlsx","sheets":[{"sheet":"数据","target":"汇总","group_by":["区域"],"sum":"完成"},{"sheet":"数据","target":"明细","order_by":[{"field":"完成","descending":true},{"field":"编号"}],"rank_by":"完成","ratio":{"numerator":"完成","denominator":"目标","label":"完成率"},"total":["完成","目标"]}]}]}
```

## ET 关联、单位、分区排名与公式

- `--et-plan` 的顶层 lookups 最多四项，例如 `{"sheet":"流水","dimension":"机构","file":"机构.et","on":{"网点编号":"机构编号"},"select":{"区域名称":"区域"}}`。省略 file 使用同一工作簿，可指定外部文件 sha256。on 从明细列名映射到维表键，select 从维表列名映射到新增列名，允许联合键。先关联再筛选，缺失、重复维表键、目标重名、未匹配或非字面量选择值均停止。每条明细只追加列。
- 明细关联机构表并汇总换算可一次 `--et-plan 收款.et`。先确认首行表头，例中先按原单位求和，再换算数值和表头，用换算后列名排序。工作表声明必须使用输出的实际 target。只读概况不含明细也能提交完整计划。源列“收入（元）”要换算为万元并四舍五入到两位小数，可在输出表加 `"units":{"收入（元）":{"from_unit":"元","to_unit":"万元","label":"金额（万元）","decimals":2,"rounding":"half_up"}}`。
  `{"lookups":[{"sheet":"流水","dimension":"机构表","on":{"编号":"编号"},"select":{"区域":"区域"}}],"outputs":[{"output":"汇总.xlsx","sheet":"流水","target":"区域汇总","sum":"金额","group_by":["区域"],"label":"金额","units":{"金额":{"from_unit":"元","to_unit":"万元"}},"order_by":[{"field":"金额（万元）","descending":true},{"field":"区域"}]}]}`
- 下述字段放到每个工作表的投影中。先筛选和汇总，再换算、排序、公式、排名和合计。金额汇总用 `"sum":"金额","label":"金额","units":{"金额":{"from_unit":"元","to_unit":"万元","decimals":2}}`，结果名为“金额（万元）”。单项求和时，units 键可用原金额列名或汇总列名，二选一。换算前仍按原表头核验单位。后续按新列名引用。decimals 默认只设置显示小数位。明确要求舍入时同一字段加 rounding=half_up，按每个已投影或汇总的结果舍入，合计核对在舍入前执行。源表头已有单位时须吻合。支持元/百元/千元/万元/百万元/亿元，个/千个/万个/亿个，人/千人/万人，克/千克/吨/万吨，平方米/万平方米/公顷，小数/百分比/千分比/基点，秒/分钟/小时同类换算。百分比输出为百分数值（0.12 转成 12），不再套 Excel 百分比格式。无法精确表示、超过 15 位有效数字或合计不符时停止。
- 自定义顺序 `"order_by":[{"field":"等级","custom_order":["高","中","低"],"unknown":"last","nulls":"last"},{"field":"编号"}]`。未知值默认 reject，空白可选 first。排名 `"rank":{"field":"余额","partition_by":["区域"],"descending":true,"method":"competition","label":"区内排名"}`，五项必填。全表用空数组。competition 并列跳号，dense 不跳号，ordinal 按顺序，average 取平均名次。排名为静态值。
- 同行公式 `"formula_columns":[{"label":"差额","op":"subtract","left":"本期","right":"上期"}]`，可选 add、subtract、multiply、divide 或 growth_rate（left 为上期，right 为本期，按 (right-left)/left 计算）。多表引用另一张输出表的明细列合计可用 `{"label":"总额","op":"sheet_sum","sheet":"明细","field":"金额"}`。分母为零停止，不能上送外部公式。
- 结构化合计 `"totals":{"label":"合计","columns":{"余额":{"op":"sum"},"不良率":{"op":"ratio_of_sums","numerator":"不良余额","denominator":"余额"}}}`。支持 sum、average、min、max、count、ratio_of_sums。首列保留给合计标签，不与 total 混用。

## 原件缺口与交付核验

派生结果的 `source_cached_formulas_unverified` 统计整份输入的未验证公式缓存，`cached_formulas_unverified` 只统计直接复制到输出的缓存。汇总后后者可能为零，不能据此认定源公式已经重算。

原件提取限 16 MiB、20 万格。核对 `business_content_verified`、`et_transfer`、`delivery_complete`。仅复制保存值，不复刻合并、图表或公式。仅在业务允许未验证缓存时加 `--use-cached-values` 并说明风险。所需值缺失或截断时停止。退出 4 保留主件，只恢复未完成的归档或清理。

- 提示元数据缺口时，按 ET 入口执行 `et_cli.py run 原件.et --profile full --summary`。若已确认值完整、只有与任务无关或用户允许的元数据缺口，给原命令加 `--accept-metadata-partial` 再执行，核对 `unsupported_formats` 并说明缺口。值有缺口时仅可使用下面经核验的范围。
- 完整来源的常规文档属性、主题和样式提示可自动识别，保留来源 partial。核对业务、归档和清理。`accepted_metadata_only=true` 且 `delivery_complete=true` 时无需重复生成或续改。

### 局部值缺口的交接

ET 与 XLSX 配对支持按原件核实范围。对 BIFF8/OOXML 原件，`--et-plan` 显式选列或汇总须核验完整首行表头、明细行范围、筛选、关联键、维表取值、分组和指标。按表头精确匹配。仅在未选列有值的行或无法排除漏行时拒绝。直接回填 `--from-et-edit` 核验键和映射列。通用模板计划核验声明矩形，`et_sum_fill_v1` 使用首行表头和明确物理列时可核验键与指标。核对 `et_transfer.verified_regions` 或计划回执 `verified_regions`，并说明原件仍有缺口。整本复制、隐式全列和旧版提供方仍需完整值覆盖。禁止用元数据确认选项绕过值缺失、隐藏内容、缓存或截断检查。

配对方可选支持 `ET_SELECTION_VERSION=1`。仅接受受信任提供方在本次快照上返回且与请求、原件摘要和返回区域匹配的证据。明确隔离的 BIFF8 图形故障仅在同表同记录、无值风险且诊断未截断时自动识别。计算文件须核验回执摘要和各来源完整性，保留原有公式缓存使用条件。

显式选列可隔离无关 Excel 错误值和公式。全量复制、涉及错误字段的选列或筛选仍受限。单输出、单表、无关联的直接计划可用配对 ET 的筛选接口核验条件列，独立复核排除行集合。多表、多输出或联查按所需列联合核验，存在无关行缺口时先用 ET compute 按条件计算，再通过回执交接。计算文件中 `metric_integrity`、`group_integrity` 和 `pivot_integrity` 如存在须完整。空行维度和空列维度均不能作为透视归属导出。旧结果缺少证据时建议用当前 ET 重算。

明细列统一使用 `0`、`0.00`、`#,##0` 或 `#,##0.00` 中的一种格式时，total 和 totals 的 sum 合计格沿用该格式。混合格式不推断。

## 完整计算结果

- 同时要笔数和金额时用 compute 的 count、sum，金额显示两位用 formats 中该指标的 decimals=2。逐行相乘再求和时在顶层声明 `"row_products":{"销售额":["数量","单价"]}`，再对销售额求和。不要把 aggregates 或 row_products 放进 --et-plan。
- 原值大分组用 ET `compute --output-pages 汇总.jsonl`，普通有界结果用 `compute --output-temp 统计.json`。取回执的 result_file、sha256、cleanup_manifest，新建工作簿无需 stdin。只交接整体成功且指标和透视维度已核实的结果，保留异常标记。

`from_compute=1` 支持 `run_xlsx_task.py --ai-notice --from-compute 统计.json --expected-sha256 摘要 --cleanup-manifest 原清单名 --output 结果.xlsx`。仅接受完整非空的 tabular_compute_result_v1，拒绝未验证公式缓存。分组键保留前导零，指标取 raw，超出安全精度按文本保留。按需指定 --result-sheet 和 --metric-scale 指标名 0.0001，使用十进制数量级倍率。若 groups 含 display_scales，必须显式匹配这些倍率。业务单位换算优先使用 --metric-unit 自动补全列名。只在最后一次消费传原清单；归档未核验时保留交接源，核对 pending_source_manifests，按原回执补归档后用 `et_cli.py compute --cleanup 原清单名` 清理统计源并核对 cleanup_complete。workflow_et_transfer=1 允许计划按原件摘要直接读 ET。

- 指定表名用 `--result-sheet 统计`。元转万元按原始聚合名加 `--metric-unit 金额 元 万元`，自动得到“金额（万元）”，同一指标不能再传 --metric-scale。完整 keyed 或 groups 单键回填另加 `--edit 模板.xlsx`，传 stdin `{"sheet":"统计","target":"台账","key":"编号","columns":{"合计":"余额"}}`。键须唯一且类型相同，覆盖已有值还需授权并加 overwrite=replace_values。按业务键把汇总值加到原有数值使用 overwrite=add_values，原值和增量必须为数值，不能遗漏增量。已汇总的增量不再分组。透视结果仅新建，用 --pivot-result 选择矩阵，列名由列轴与指标组成，交叉缺项留空。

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

- 仅供独立静态报表。已有 XLSX 明细处理默认用原件加 `--rows` 或 `--sort`。用户明确要求独立静态行报表时，才在 arguments 中追加 `--data-only`，此时不会继承原工作簿格式。
- 支持导出 `xlsx_analysis.py`、`xlsx_advanced.py`、`xlsx_rank_share.py`、`xlsx_rows.py`、`xlsx_match.py`、`xlsx_maturity.py` 等已知结果 schema；超过 Excel 15 位有效数字精度的数值自动存为精确文本并附带告警（可用 `--plain` 取消默认可读样式）。

## 消费 ET/ETT 完整提取 JSON

对 `.et/.ett` 提取产生的完整类型化只读 JSON（schema 为 `ooxml_spreadsheet_readonly_v1`、`biff8_readonly_v1` 或 `biff5_readonly_v1`，上限 16 MiB），`xlsx_analysis.py`、`xlsx_advanced.py`、`xlsx_rank_share.py`、`xlsx_rows.py`、`xlsx_match.py`、银行业务分析脚本以及多源模板填报（`xlsx_cli.py run workflow` / `run_xlsx_task.py --apply-plan`）均可将该 JSON 作为输入路径读取；`xlsx_wps_result.py` 校验完整性与覆盖标记：
- 不接受分页片段（`et_content_page_v1` / `et_content_v1` / `wps_read_view_v1` / `tl_xlsx_content_page_v1`）或分析衍生视图（`et_table_analysis_v1`）充当完整工作簿输入；
- ET 提取结果不支持 `--formulas calculate` 本地重算；源 JSON 为 `status="partial"` 时，除非白名单元数据缺口被显式允许，否则默认拒绝统计以防遗漏。
