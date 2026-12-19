# 选区、业务口径与公式证据

## 目录

- 选区建议与统计复核
- 业务表头、单位、期间与编号
- 公式策略与单元格可信度

完成主入口自检后，使用 `"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/run_xlsx_task.py" compute`。

## 选区建议与统计复核

先按主入口自检。入口已知时直接使用。范围或入口不明时，给 `compute --probe` 加 `--intent statistics`（统计）、`cells`（查值）、`content`（含说明）或 `trust`（查缺口）。可加 `--sheet 明细 --range A1:D30`，范围仅供推荐，不改变首 64 行、256 列探测范围。recommendation.entry 表示下一步，不执行推荐操作。ordinary_summary、ordinary_read、ordinary_range 对应普通概况、读取、按表和范围读取。preview、regions、business、trust 对应 compute 同名双横线选项。split_range 需先分区。compute 需另交完整查询。

detail_blocks 只提出连续文字标签和数字列、下方出现同名金额或数量表头且左侧字段改变的未合并子区。boundary_row 不计入候选。小计、空白、错误及公式中断时不据此切表。选区截断合并或跨表头时仍退出 1，按 diagnostics.conflicting_merges、candidates 及原文复核。多个候选不指定唯一范围。流式统计若截断跨行的末列备注，先核对 excluded_note_column 和原备注是否影响口径，未确认时不要删列。确认后复用 sha256 约束来源，业务核对加 --expected-sha256，计算放在对应 source 中。

`compute --review` 通过 stdin 或 --query 接收原统计查询，仅回传 tabular_review_v1，不生成交接文件。最多 16 项含派生指标。可在查询顶层另加独立已知的核对值，例如：

```json
{"verification":{"matched_rows":2,"control_totals":{"支出":"30.50"}}}
```

按实际类别值筛选。例如“专项债支出”先预览资金类别，确认值为“专项债”后用 where 等值筛选，另对支出金额求和。分组笔数和金额用 group_by、count 和 sum。查不到记录时检查筛选前后范围，不把空集合或未知结果解释为零。

全局 where 的 filter_check 在筛选前独立观察前 8 个叶条件，path 对应查询位置。hits 不相加，unknown 不作未命中。相似类别 similar 仅为复核提示，不改原条件。truncated 表示条件诊断不全。空选区、筛选后无行、条件缺口和组合不相交应分别核对。无入选行、等值分支未命中或条件指标无命中时暂停自动交接，保留原统计值。明细笔数按业务条件确定。普通多表页的 cell_identity 指明定位键。先按来源哈希和工作表过滤，再拼列和行号。禁止用其他表同坐标补空。

复核时 detail_check 的 sheet 和 matched_row_examples 指向全局 where 入选行，不含指标自身条件的二次筛选。measure_units 按计量单位列列出入选值、数量和行号样例，空缺、混用、截断须核实。例如床笠按“个”计时，筛选“床”不能计入床笠。按计量单位筛选或分组后再汇总数量。金额单位与实物单位分开。“计量单位”列为个、床等实物标记时，不能据此确认金额倍率。数量、总量、单价等列跨计量单位聚合时，完整计算会以 check_measure_units 暂停交接。按单位分组可分开列报，禁止再合计不同单位的组。指标 unit_evidence 只列原字段标注或显式 amount 目标单位，未声明返回 null。表头仅为线索，另用 --business 核对说明、格式和冲突。未证实不补元，不能用 target_unit 反推原单位。只要某类时用 where，不用全部类别行数。确认名称与数量均为必备条件时可用 `"where":{"and":[{"column":"车辆类型","op":"not_blank"},{"column":"采购数量（辆）","op":"not_blank"}]}`。只有业务允许时才排除缺值，不能借筛选隐藏未核定数据。用 `"quality":{"required_fields":["车辆类型","采购数量（辆）"]}` 声明明细必备字段，用 `verification.detail_rows` 核对独立预期笔数。全部记录数与无条件数值指标有效数不同会暂停自动交接。单列 count 统计非空，零仍有效。

复核 detail_check 按入选行给出疑似汇总、重复表头、说明、空行、缺失、未知及候选明细计数。声明 required_fields 后按这些字段判断 valid_business_rows，未声明仅提供候选，默认参考无条件指标字段。缺口、筛选或分组未知时保留复核状态。仅检查选区内可见于查询的数据，不还原已排除行。分类为核对提示，不能直接用候选数代替正式统计。分指标查看 valid_rows 和 condition_excluded_rows。对单位、期间、其中项和口径仍须核对原件。

上例是追加字段。control_totals 只接受已有 sum、count 指标，按转换后的原始统计单位、展示缩放与 Top N 前的控制数比较。不要拿查询本身的结果充当独立预期。comparison 为 matched、mismatch 或 unverified。statistics_status 与复核状态分开看。按 metrics 查看具体受影响字段和坐标。缺口不按零处理。内部分组平衡不证明原表完整。group_label_check 在 Top N 前检查所有入选行的分组标签。summary_row_check 跨字段提示疑似汇总行，最多列出 8 个行号及字段示例，不自动删除。可在 verification 加入 equations，如 [{"total":"总支出","parts":["基本","项目"]}]，最多 8 式，各项须为同口径同单位的不同 sum 指标，缺口时不确认等式，出现疑似汇总时核对所有列的汇总标识，不能只排除项目编号列的小计。all_groups_inspected 为假时仍有未查标签。仅单字段 quality.business_key、未分组且同字段有无条件 count_distinct 时核对所选记录唯一性；其他情况保留未验证状态。退出 0 表示本次已执行检查未发现复核项，3 保留未确认或不符，1 为请求或计算失败。复核摘要本身始终禁止自动交接，按普通 compute 的完整结果及交接契约判断。

## 业务表头、单位、期间与编号

核实合并表头、金额单位、期间或编号，用 `compute --business 原件.xlsx --sheet 明细 --range A1:F20 --header-rows 2:3`，按 next_arguments 续查。按统计查询说明显式声明 amount、period 或 identifier。单位冲突、累计口径和编号归一化须复核，禁止自动交接。

只检查明确选区，最多 256 列、20 万个位置。表头行号是工作表物理行号。把表名、表头以上的日期和单位说明纳入选区，表头用单行或连续多行，后接数据。标题放在表头之前。业务模式保留指定表头内的整宽合并字段，按 name 查询，重名时用返回的 col:B 等名称。business_path 去除已识别的括号单位，source_headers 指向原始合并锚点。每页最多 6 列，用 --limit 缩小页长。按 SHA-256 绑定续页，核对截短标记、原表和受影响位置。角色识别仅为提示。--base-date 2025-06-30 可给“本年累计”提供日期。

例如明细的 A1:C1 是客户编号、报告期、收入（万元）。仅在业务确认金额可加且明细不含累计数或总计时，向 compute 标准输入提交以下查询。

```json
{"schema_version":"tabular_compute_v1","sources":{"f":{"file":"原件.xlsx","sheet":"明细","range":"A1:C20","header_rows":1,"types":{"客户编号":{"type":"identifier"},"报告期":{"type":"period","boundary":"end"},"收入（万元）":{"type":"amount","target_unit":"元"}}}},"from":"f","group_by":["客户编号"],"aggregates":{"收入合计":{"op":"sum","column":"收入（万元）"}}}
```

- amount 只在人民币元、千元、万元、百万元、亿元、万亿元间换算。核对单元格文本、数字格式、表头、工作表名中的“单位：”、选区上下说明和独立单位列。default_unit 只补没有单位证据的金额，不能覆盖冲突。￥按人民币元解释。多来源同单位只换算一次。百分比、千分比、基点、户、笔、人、万元/户和外币不能转成人民币金额。仅识别受支持的格式和明确写法，不解析图片或执行汇率换算。未知单位、冲突、空白、横线、暂无、待核定和非法金额列为对应指标缺口，明确的 0 保留。页末说明可用于检查，正式求和应划出明细区，不能把说明行当明细。
- period 处理明确中文年月、季度、上下半年、月份区间和截至日，boundary 取 start 或 end。base 可用 ISO 日期限定本年累计。月累计起点只是候选，上年同期、较年初、同比和环比须另核对。多行余额、累计和时点可能不可加，按单期拆分，遇到拒绝须调整选区。没有显式标志的累计行仍须人工核实。
- identifier 默认保留原文。只按确认口径开启 trim、halfwidth 或指定 1 至 64 位 zero_pad。数值编号需有明确宽度或已保存的纯零掩码，无法找回已丢失的数字。16 位以上数值、科学计数法文本及缺失编号需要复核。不同原值在同一列归一化碰撞会停止查询。检查重复样例，跨表须用同一口径，另核对关联基数和未匹配项。原值用原件坐标查阅。
- 普通及 streaming 统计共用一次有界选区检查，不提供超大区流式转换。查看 sources 下的 business、gap_examples、逐项 metric_integrity 及 review_reasons。归类次数和风险标记可重叠，例子有上限。各列换算独立，衍生指标需先统一量纲。无显式声明的原有查询保持原口径。使用业务转换的结果均需人工复核。

## 公式策略与单元格可信度

直接用下方完整命令，替换文件名、表名、范围和字段。仅在读取指定查询文件时才传 `--query 文件名`。此处的 JSON 通过标准输入提交。统计失败时不能把手算结果说成统计回执。

查询顶层统一设 formulas，或在各 sources 条目分别设，勿重复。默认 cached 延续保存口径，即使已知缓存有争议也只代表账面数，不能自动交接。reject 拒绝所需公式。verified 仅接受 L1，recover_safe 额外采纳 L2、L3，结果须复核，不写回。L0 为无异常的非公式保存值，L1 为逐层核对相符的缓存，L2 为直接缺缓存候选，L3 为依赖推导（含上游缺缓存），L4 为冲突，L5 为无法确认。L4、L5 及其不确定下游均排除，缺失不补零。缓存核对相符也不能证明数据时效。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" compute <<'JSON'\n{\"schema_version\":\"tabular_compute_v1\",\"from\":\"f\",\"sources\":{\"f\":{\"file\":\"原件.xlsx\",\"sheet\":\"明细\",\"range\":\"A1:F2\",\"header_rows\":1}},\"formulas\":\"recover_safe\",\"aggregates\":{\"金额\":{\"op\":\"sum\",\"column\":\"入账\"}}}\nJSON")
```

- 对同表选区执行 `compute --trust 原件.xlsx --sheet 明细 --range A1:F2`。普通保存值只计数，公式和缺口按格列出。每页默认至多 24 项，按 next_arguments 替换 compute 之后的参数直至 null。续页校验原文件 SHA-256。报告只供核对，不能交接。usable_for_aggregation 表示无需恢复即可采用的公式证据。连续异常按列并成 intervals，至多展示 16 段，明细以分页为准。merge_examples 仅表示已存储的合并锚点和范围，不赋值。检查 confidence、upstream、references、reference_count，引用只示例前 8 个不同位置。区内公式所依赖的区外单元格视为未知。
- 核对与严格统计使用相同的受限语法。支持十进制常量、同表 A1、括号、四则、SUM 多区间、ABS、MIN、MAX、AVERAGE、COUNT、COUNTA 和三种 ROUND 舍入。COUNT 排除明确文本和布尔引用，COUNTA 计入。完整扫描的 OOXML 选区内，SUM 区间跳过空白格（包括未存储的位置），文本仍待核。选区外引用、其他缺格、空串、错误、除零、非精确除法、循环、外链、特殊组公式和未支持的语法均不猜测。不执行宏、公式字符串或外部程序。单式最多 1024 字符、256 词元，每个区间至多 256 格，依赖深度至多 32，每次核对最多 5 万个引用。结果是独立十进制证据，不能代替客户端重算。
- 每个严格来源和可信度选区至多 20 万位置、256 列，含隐藏行列。即使 streaming=true，也先保留有界依赖窗口再分块统计。使用明示坐标和常量表头。特殊业务清洗、可见行过滤、批量对账、差异导出和宽松 XML 恢复不与严格策略混用。来源 formula_audit.levels、recovered_in_range 统计全选区，recovered_formula_operands 统计所需列中筛选前的恢复数。公式恢复须人工复核。
- 分开看来源 workbook_status（未查完整本时为 not_fully_checked）、selected_range_status、统计 statistics_status 和逐项 metric_integrity。上游损坏按公式结果格影响相应指标，upstream_cell_examples 给出样例对应的上游格，使用 --trust 回溯原位置。筛选或分组条件未知时，核对 filter_unknown_rows 和 group_unknown_rows。统计完整不代表可以自动交接，仍须检查 review_required 与 safe_for_automatic_handoff。
- XML 隔离仅适用于可确认坐标和边界的简单记录，工作表部件至多 16 MiB。恢复后仍验证整个部件。普通读取保留可确认的前缀并标明未知尾部，流式统计不能确认完整范围时停止。预览和统计的 xml_isolation 报告局部损坏及重复记录位置。非法合并不推断继承。
