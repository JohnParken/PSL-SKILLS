# 跨工作表统计与文档交接

## 目录

- 选区建议与统计复核
- 业务表头、单位、期间与编号
- 公式策略与单元格可信度
- 小范围预览及多区域统计
- 区域探测与日历期间
- 大表统计与核对
- 一对一差异复核清单
- 输入与计算
- 输出、使用和清理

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

核实合并表头、金额单位、期间或编号，用 `compute --business 原件.et --sheet 明细 --range A1:F20 --header-rows 2:3`，按 next_arguments 续查。按统计查询说明显式声明 amount、period 或 identifier。单位冲突、累计口径和编号归一化须复核，禁止自动交接。

只检查明确选区，最多 256 列、20 万个位置。表头行号是工作表物理行号。把表名、表头以上的日期和单位说明纳入选区，表头用单行或连续多行，后接数据。标题放在表头之前。业务模式保留指定表头内的整宽合并字段，按 name 查询，重名时用返回的 col:B 等名称。business_path 去除已识别的括号单位，source_headers 指向原始合并锚点。每页最多 6 列，用 --limit 缩小页长。按 SHA-256 绑定续页，核对截短标记、原表和受影响位置。角色识别仅为提示。--base-date 2025-06-30 可给“本年累计”提供日期。

例如明细的 A1:C1 是客户编号、报告期、收入（万元）。仅在业务确认金额可加且明细不含累计数或总计时，向 compute 标准输入提交以下查询。

```json
{"schema_version":"tabular_compute_v1","sources":{"f":{"file":"原件.et","sheet":"明细","range":"A1:C20","header_rows":1,"types":{"客户编号":{"type":"identifier"},"报告期":{"type":"period","boundary":"end"},"收入（万元）":{"type":"amount","target_unit":"元"}}}},"from":"f","group_by":["客户编号"],"aggregates":{"收入合计":{"op":"sum","column":"收入（万元）"}}}
```

- amount 只在人民币元、千元、万元、百万元、亿元、万亿元间换算。核对单元格文本、数字格式、表头、工作表名中的“单位：”、选区上下说明和独立单位列。default_unit 只补没有单位证据的金额，不能覆盖冲突。￥按人民币元解释。多来源同单位只换算一次。百分比、千分比、基点、户、笔、人、万元/户和外币不能转成人民币金额。仅识别受支持的格式和明确写法，不解析图片或执行汇率换算。未知单位、冲突、空白、横线、暂无、待核定和非法金额列为对应指标缺口，明确的 0 保留。页末说明可用于检查，正式求和应划出明细区，不能把说明行当明细。
- period 处理明确中文年月、季度、上下半年、月份区间和截至日，boundary 取 start 或 end。base 可用 ISO 日期限定本年累计。月累计起点只是候选，上年同期、较年初、同比和环比须另核对。多行余额、累计和时点可能不可加，按单期拆分，遇到拒绝须调整选区。没有显式标志的累计行仍须人工核实。
- identifier 默认保留原文。只按确认口径开启 trim、halfwidth 或指定 1 至 64 位 zero_pad。数值编号需有明确宽度或已保存的纯零掩码，无法找回已丢失的数字。16 位以上数值、科学计数法文本及缺失编号需要复核。不同原值在同一列归一化碰撞会停止查询。检查重复样例，跨表须用同一口径，另核对关联基数和未匹配项。原值用原件坐标查阅。
- 普通及 streaming 统计共用一次有界选区检查，不提供超大区流式转换。查看 sources 下的 business、gap_examples、逐项 metric_integrity 及 review_reasons。归类次数和风险标记可重叠，例子有上限。各列换算独立，衍生指标需先统一量纲。无显式声明的原有查询保持原口径。使用业务转换的结果均需人工复核。

## 公式策略与单元格可信度

直接用下方完整命令，替换文件名、表名、范围和字段。仅在读取指定查询文件时才传 `--query 文件名`。此处的 JSON 通过标准输入提交。统计失败时不能把手算结果说成统计回执。

查询顶层统一设 formulas，或在各 sources 条目分别设，勿重复。默认 cached 延续保存口径，即使已知缓存有争议也只代表账面数，不能自动交接。reject 拒绝所需公式。verified 仅接受 L1，recover_safe 额外采纳 L2、L3，结果须复核，不写回。L0 为无异常的非公式保存值，L1 为逐层核对相符的缓存，L2 为直接缺缓存候选，L3 为依赖推导（含上游缺缓存），L4 为冲突，L5 为无法确认。L4、L5 及其不确定下游均排除，缺失不补零。缓存核对相符也不能证明数据时效。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/et_cli.py\" compute <<'JSON'\n{\"schema_version\":\"tabular_compute_v1\",\"from\":\"f\",\"sources\":{\"f\":{\"file\":\"原件.et\",\"sheet\":\"明细\",\"range\":\"A1:F2\",\"header_rows\":1}},\"formulas\":\"recover_safe\",\"aggregates\":{\"金额\":{\"op\":\"sum\",\"column\":\"入账\"}}}\nJSON")
```

- 对同表选区执行 `compute --trust 原件.et --sheet 明细 --range A1:F2`。普通保存值只计数，公式和缺口按格列出。每页默认至多 24 项，按 next_arguments 替换 compute 之后的参数直至 null。续页校验原文件 SHA-256。报告只供核对，不能交接。usable_for_aggregation 表示无需恢复即可采用的公式证据。连续异常按列并成 intervals，至多展示 16 段，明细以分页为准。merge_examples 仅表示已存储的合并锚点和范围，不赋值。检查 confidence、upstream、references、reference_count，引用只示例前 8 个不同位置。区内公式所依赖的区外单元格视为未知。
- 核对与严格统计使用相同的受限语法。支持十进制常量、同表 A1、括号、四则、SUM 多区间、ABS、MIN、MAX、AVERAGE、COUNT、COUNTA 和三种 ROUND 舍入。COUNT 排除明确文本和布尔引用，COUNTA 计入。缺格、空串、错误、除零、非精确除法、循环、外链、特殊组公式和未支持的语法均不猜测。不执行宏、公式字符串或外部程序。单式最多 1024 字符、256 词元，每个区间至多 256 格，依赖深度至多 32，每次核对最多 5 万个引用。结果是独立十进制证据，不能代替客户端重算。
- 每个严格来源和可信度选区至多 20 万位置、256 列，含隐藏行列。即使 streaming=true，也先保留有界依赖窗口再分块统计。使用明示坐标和常量表头。特殊业务清洗、可见行过滤、批量对账、差异导出和宽松 XML 恢复不与严格策略混用。来源 formula_audit.levels、recovered_in_range 统计全选区，recovered_formula_operands 统计所需列中筛选前的恢复数。公式恢复须人工复核。
- 分开看来源 workbook_status（未查完整本时为 not_fully_checked）、selected_range_status、统计 statistics_status 和逐项 metric_integrity。上游损坏按公式结果格影响相应指标，upstream_cell_examples 给出样例对应的上游格，使用 --trust 回溯原位置。筛选或分组条件未知时，核对 filter_unknown_rows 和 group_unknown_rows。统计完整不代表可以自动交接，仍须检查 review_required 与 safe_for_automatic_handoff。
- XML 隔离仅适用于可确认坐标和边界的简单记录，工作表部件至多 16 MiB。恢复后仍验证整个部件。普通读取保留可确认的前缀并标明未知尾部，流式统计不能确认完整范围时停止。预览和统计的 xml_isolation 报告局部损坏及重复记录位置。非法合并不推断继承。

## 小范围预览及多区域统计

按主入口的解释器及脚本前缀执行 `compute --preview 明细.et --sheet 明细 --range B52000:D52001`。支持 A1 单格或至多 256 格的连续矩形，超预算时缩小选区。报告原坐标、保存值、公式和缺口，合并区域不自动填值。仅读取选区，不能替代汇总。

`compute --regions 明细.et` 默认首张可定位表，可加 --sheet。按快照摘要核对，扫描实际记录至末行、前 256 列，最多 32 个区域且受输出字节上限约束。检查 truncated、gap_cells、partial 和 region_count。候选要求相邻的多个文本字段、有字段关键词和下一行数据，适用于空列分隔的并排表、纵向换表。相同表头连续重复按分页标记，跨空行或更换字段按新表候选。无空列分隔、相同结构紧邻、复杂合并和说明性文字可能造成歧义。范围包含合计及说明，仅限定位。用 --preview 核实边界及疑似汇总，不将孤立单页、other_rows 或最后候选行当成已验证明细。

**批量明细与原表小计核验**　同表 1 至 8 区分别求和、计数和核对小计时，先执行 `compute --regions`，结合预览核实标签及边界。用当前任务目录的裸文件名执行 `compute --batch 计划.json`，完整核对清单可加 --output-differences。将示例的文件名、表名和完整 SHA-256 换成刚取得的实际值，范围和字段精确匹配候选。每区 marker 是汇总标签列，column 是求和列。多指标时用 columns 数组替代 column，不可同时给出。每区 1 至 8 个不同求和列，总共最多 16 个指标，禁止混入标记列。不能把疑似标签列表直接当作确认结果。

```json
{"file":"业务.et","sheet":"明细","sha256":"替换为实际摘要","regions":[
  {"range":"A1:B20","marker":"机构","column":"金额","confirmed_labels":["华东小计"]},
  {"range":"D1:E20","marker":"物资编号","column":"数量"}]}
```

小计结尾及本页合计按上次分段小计后的明细核对，其他合计、总计、累计按本区至当前行全部明细核对。其他分段标签如“华南合计”须在该区同时填 confirmed_labels 和 section_labels。重复表头不重置累计。只按保存值以十进制精确比较，公式范围另行核验，不执行重算。summary_checks 的 difference 为原表减明细，按异常优先列最多三例。reconciliation 只核对计算内部行数及总额，不能替代 summary_checks。检查每区 status、sum、valid_rows、matched_rows、excluded_rows、missing_operands、gap_cells 和 formula_caches_used。无汇总行时三个核验计数均为零。

计划过期、范围重复或字段不符退出 1。区域数据异常、未确认的前缀标签、缺口、缓存或差异会要求复核并退出 3，检查其他区域可用结果。仅已选区均正常且探测无缺口时退出 0。不同口径不合并，批量报告只供核对，禁止自动交接。超出输出预算时拆分计划。复杂分组或非候选范围仍用单区查询。

**多工作表计划**　同一文件用下列结构代替顶层 sheet、regions。逐表执行 `compute --regions 文件名 --sheet 表名`，确认完整摘要一致，预览核实各表表头、标签、范围。每个工作表沿用单表规则，依次处理 1 至 8 个不同工作表。无需对账时省略 ledgers。

```json
{"file":"业务.et","sha256":"替换为实际摘要","sheets":[
  {"sheet":"总账","regions":[{"range":"A1:B8","marker":"机构","column":"金额"}]},
  {"sheet":"明细","regions":[{"range":"A1:D20","marker":"机构","column":"金额","levels":[["网点小计"],["支行合计"]]}]}],
 "ledgers":[{"total":{"sheet":"总账","range":"A1:B8","column":"金额"},
             "parts":[{"sheet":"明细","range":"A1:D20","column":"金额"}]}]}
```

若某表探测失败，仅在已有独立确认的原始范围、标记列及金额列时将它列入计划。没有这类依据时不要猜测，单独报告缺表和无法完成的对账。逐项检查 sheets 的 status、regions 或 error。局部失败保留正常工作表，全部失败或文件摘要变化则停止。最多 8 组 ledgers，每组按精确表名、区域和指标引用已选结果。difference 为总账明细和减 1 至 16 个分账明细和，禁止重复引用。缺表、缺数或指标不可用时返回 unverified 和 unavailable，禁止补零。balanced 只说明选中金额相等，仍看 review_required，需独立确认单位、期间和分账之间没有重叠。

**按业务主键逐笔核对**　用户要求查错账、漏账或重复入账时，在每组 ledgers 的 total、parts 同级增加 keys。下面示例为单个 ledgers 元素，两个区域均需先列入 sheets。各表的业务键字段名须一致，使用 1 至 8 个不同字段，不能含本项金额列。同一来源指标在不同组使用相同键。运行时需要任务目录允许创建临时 SQLite 索引，退出时清理。

```json
{"total":{"sheet":"总账","range":"A1:C4","column":"金额"},
 "parts":[{"sheet":"分账","range":"A1:C4","column":"金额"}],"keys":["合同编号","机构"]}
```

**分笔核对和多文件计划**　默认 one_to_one，不因总额相等推断可以合并。业务明确一个总账键对应多笔分账时，在该 ledgers 元素增加 `"cardinality":"one_to_many","line_keys":["流水号"]`。反方向用 many_to_one，流水键在 total 侧。多笔侧同一业务键内的流水键须唯一，跨全部分账检查。流水键用 1 至 8 个不同列，与 keys 分开。空键、重复流水或单笔侧重复时需复核。按业务键比较两侧明细合计，差额始终为总账减分账。

跨文件用 `{"workbooks":[{"file":"合同.xlsx","sha256":"替换成完整摘要","sheets":[...]},{"file":"支付.xlsx","sha256":"替换成完整摘要","sheets":[...]}],"ledgers":[...]}` 结构，按当前入口支持的文件格式替换。每个 sheets 沿用单文件写法，逐文件逐表先查 --regions。每个 total 和 parts 引用都增加 file。最多 8 个不同文件，各至多 8 表。故障文件保留错误，其他文件逐项查看 workbooks 下的 sheets，受影响核对为 unverified。退出 3 表示需要复核，全部失败时停止。超出回传预算按核对组拆分，不能拆散同组来源。

完整差异用 `compute --batch 计划.json --output-differences 差异.jsonl`，每组必须指定 keys。来源失败、缓存或数据缺口时先去掉输出参数调查。回执 difference_count 数的是差异涉及的双方原始行，按 next_arguments 续读至 has_more 为 false。组差额会重复显示，不能逐行相加。退出 0 只证明清单生成成功。仅供人工复核，可交给 tll-xlsx 的 `--from-differences 差异.jsonl --expected-sha256 完整摘要 --cleanup-manifest 回执清单名 --ai-notice --output 复核.xlsx`，不得用 --from-compute。仅读完成后按回执用 compute --cleanup 清理。

按保存类型精确匹配，保留文本前导零和空格。文本 "001" 与 "1" 及数值 1 分开。显示格式补零不改变数值类型。公式键、空键或重复键不能证明唯一对应。只核对明细，先检查 amount_status 和 difference，再检查 by_key.status、paired（唯一配对数）、matched（配对且金额一致）、amount_mismatch、missing_in_total（仅分账有）、missing_in_parts（仅总账有）、duplicate_keys、invalid_keys、missing_amounts 及 examples。示例最多三条，不能代表完整异常清单。即使总额相等，逐笔不符仍退出 3。缺表或缺字段时标未核实，不自动补零、配对重复键或推断汇率。省略 keys 仅核对合计。

同一多表计划的 preflight 记录快照、压缩包检查、目录读取、共享字符串扫描与命中、BIFF8 分帧次数。单次请求内复用，跨命令重新校验。新字符串索引未命中时可增量选取并重新扫描字符串表。

levels 按从细到粗填写最多六层，每层用数组列举已确认的标签，标签不可重复或兼作 section_labels。到达某层时核对并重置该层与更细层。各层只累计明细，未分层的总计按全区域累计。summary_checks.by_level 用 1 起算层号及 cumulative 区分。未提供 levels 时继续采用单表默认规则。

**条件与可见性核验**　在区域内按业务要求写入可选的 `"expected_formulas":{"D6":"SUMIFS(D2:D4,B2:B4,\"华东\",C2:C4,\">=3\")"}`，键为指标列中的汇总格，最多 32 个。不可照抄待核验公式作为业务依据。formula_checks 比较实际范围及指定的函数、条件顺序与常量。summary_checks 对照实际公式可验证的明细计算值与保存值。即使金额一致也要报告条件差异。条件不符时 examples 中的 intended_amount 是预期口径金额，actual_formula_amount 是原公式口径金额，无法确定时为 null。区域 sum 始终为所有明细之和。

支持同表连续单列 SUBTOTAL(9/109)、SUMIF、SUMIFS，最多八对等高且同行条件，文本相等或不等、十进制数比较。109 排除已知隐藏行，9 包含手动隐藏行，筛选导致可见性不明时保留未核实。排除已识别的嵌套 SUBTOTAL。共享公式、无法安全解析的动态条件、不可转写的 BIFF8 公式和超限项保留未核实。每表最多收集 128 个此类公式，共 65536 字符。核验不更新文件缓存，保留复核提示。

条件可使用同表字面量单元格、同一 OOXML 文件的其他工作表字面量、比较符拼接和 DATE 年月日。例如 `SUMIFS(D2:D4,B2:B4,'条件表'!$A$2,C2:C4,">="&DATE(2025,1,1))`。日期按工作簿 1900 或 1904 日期系统比较数值序列。文本条件支持星号匹配任意串、问号匹配单字符、波浪号转义。每个被核验表最多收集 256 个条件地址、涉及最多 8 张表。外部文件、公式单元格作为条件来源、无法读取的条件表、跨表求和区域及任意函数求值均不支持。按解析后的条件值比较业务预期，值相同不能证明引用位置一致。

原生 BIFF8 支持同表条件单元格，并对隐藏全局 _xlfn.SUMIFS 名称占位符及对应函数令牌做有限转写，其他名称和跨表令牌保留未核实。

**多列与公式引用**　示例中某区可替换为 `{"range":"A1:C20","marker":"网点编号","columns":["贷款金额","存款余额"]}`。仍先核实实际范围。使用 columns 时逐项核对 regions[].metrics[] 的 column、sum、valid_rows、status 和两类检查，异常列不得填零。单列 column 保留原有返回层级。批量内部共用一条数据流并验证直到表尾，包安全、合并区及共享字符串预检仍可能单独扫描，独立 --regions 定位也有读取成本。

summary_checks 核对保存值。formula_checks 另外核对汇总行的简单同表同列 SUM，按实际明细行区间检查遗漏、额外及重复引用。matched、mismatch、unverified 分别为范围一致、不符、无法核实的条数，examples 最多三条异常。汇总行没有公式时三项均为零。跳过的空行、重复表头和小计不计入明细范围，范围差异需核实业务影响。引用相符也不能证明缓存最新。复杂函数、跨表引用、共享或无法转写的公式及超过 256 段的明细不作确定性结论。

例如用户明确要求只统计明细，核实“华东小计”也是小计后，在整区 compute 查询顶层加入 `"detail_policy":{"column":"客户编号","mode":"exclude","confirmed_labels":["华东小计"]}`。列名必须是本区域真实标记列。先用日期或金额等列前的文本列核对。只精确匹配去掉前后空白的已确认标签，最多 128 项。未确认的前缀小计、合计、总计、累计、汇总保留并触发复核。合计公司等普通业务值不能当作汇总。检查来源 detail_rows、matched_rows、reconciliation、review_required 和 safe_for_automatic_handoff。标记列未知禁止排除。按业务范围逐区计算，不能重复累计交叠区域。

## 区域探测与日历期间

在已确认的任务目录，按主入口使用 `compute --probe 明细.et`，可加 `--sheet 明细`。独立只读操作，不能混用计算、恢复或清理参数。默认探测首个可定位的工作表，sheet_names 最多展示 32 个。返回 tabular_probe_v1，退出 0 表示探测成功，3 表示来源或样本有缺口，1 表示失败。仅供定位，不能自动交接。可将 sha256 填到来源约束，防止两次操作之间文件变化。

扫描记录位置，仅对前 64 行、前 256 列生成表头候选，最多 3 项。优先连续文本字段、下行数据及明确合并的多层表头。columns 仅显示前 12 列，每列 40 字符。range 参考各列末行和样本内疑似合计，另用 possible_footer_row 提示列末疑似汇总标签。observed_column_end_row 保留未截断末行。核对合计、小计后的明细、隐藏行、跨区说明及样本外表尾，不能静默漏行或重复汇总。候选不可靠时按实际坐标明确选区。末列备注或说明纵向跨越合计行时，候选排除该列并列在 excluded_merged_note_columns，涉及业务说明须单独查阅。字段不唯一用 col:A 等物理列。探测会完整扫描结构，仍受解析安全预算限制。

日期声明为 date，按 month、quarter 或 year 分桶，group_by 写桶和机构等分区键。period_change 对所有其余组键做 partition_by，按日历查找，增长率为（本期−基期）/基期。月同比 offset=12，季同比 4，年同比及各粒度环比 1。缺期 on_missing 和零基数 zero_denominator 分别默认 reject，明确允许无可比值时分别填 blank，保留空值。先覆盖比较期，where 会先过滤明细。大分组用 groups 布局和 --output-pages，计算先于 Top N。示例中的同比可并列添加同样定义的环比并改 offset 为 1。

非百分比指标显式指定的 formats.decimals 随结果的 display_decimals 传递。XLSX 新建分组表按指定小数位显示，保留原始数值精度。

交给 XLSX 时，元转万元使用原始指标名“金额”，在 XLSX 导出加 `--metric-unit 金额 元 万元`，自动换算 raw 和表头。无需 formats。groups 和 keyed 的 display_scales 记录非 1 显示倍率，导出须明确匹配，不能重复缩放。分组前后行数和求和指标先核对，再截取 Top N。

筛选后逐行相乘再汇总，顶层加 `"row_products":{"销售额":["数量","单价"]}`，再在 aggregates 中对销售额求和。最多 16 个新字段，两个不同的数值列均不能为空。

普通统计与 XLSX 直出用 `"output":{"layout":"groups"}`（默认，可省略），返回 groups 数组，禁止 key_by。按键回填用 `"layout":"keyed"`，必须给非空 key_by，返回 by_key。不要使用 rows 或 table。
顶层 `"order_by":[{"field":"金额","descending":true},{"field":"机构编号"}]` 按分组键或指标稳定排序，1 至 16 个不重复字段，默认升序、空值最后。仅用于 groups。与 top_n 同用时首字段及方向匹配 metric 与 descending，分区内先排再截，include 按主指标保留并列。透视轴不受影响。
导出透视矩阵时在 XLSX 侧指定 --pivot-result，透视不配显示倍率。普通报表不加 pivot。计算使用 --output-temp，交接 result_file、sha256、cleanup_manifest，按 XLSX 主入口 --from-compute 处理。消费已返回 source_cleanup_complete=true 时不重复清理。

完成主入口只读自检后，在任务目录执行一次计算。stdin 为完整查询 JSON，也可用 `--query 查询.json`。几百行以上只预读必要表头和取数规则，再把完整范围提交给脚本。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/et_cli.py\" compute --query \"月报查询.json\" --output-temp \"月报计算.json\"")
```

`compute --capabilities` 返回接口版本、输入输出 schema 及支持的聚合、派生、筛选操作和日期桶、缺配策略、输出布局。下例先按机构编号补充区域，然后按机构和月份汇总，单位转换只作用于显示值。

```json
{
  "schema_version": "tabular_compute_v1",
  "sources": {
    "fact": {"file": "明细.et", "sheet": "明细", "range": "A1:E5001", "header_rows": 1,
      "types": {"机构编号": "text", "金额": "decimal", "日期": "date"}},
    "dim": {"file": "明细.et", "sheet": "机构", "range": "A1:B101", "header_rows": 1,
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
{"schema_version":"tabular_compute_v1","streaming":true,"sources":{"f":{"file":"明细.et","sheet":"明细","range":"A1:B100004","header_rows":1,"types":{"金额":"decimal"}}},"from":"f","group_by":["机构"],"aggregates":{"金额合计":{"op":"sum","column":"金额"},"有效笔数":{"op":"count","column":"金额"},"平均金额":{"op":"mean","column":"金额"}}}
```

- 一张事实表、一个明细矩形，表头最多 64 行，至多 256 列、1600 万位置、最多 1048576 组（受工作库预算约束）。仅取所选表及必要共享数据。压缩文件仍作有界快照，共享文本有上限。公式重算、透视、行乘积、特殊业务清洗和可见行过滤请用普通模式。支持 `types`、日期分桶、筛选、条件指标、分组及其派生和排序。数值编号补零须明确 `zero_pad`。默认只用保存值，缓存时效未核验。
- 在来源设 "header_rows":"2:3"，合并标题按锚点展开，列名如“贷款 / 客户”。单独占满选区宽度的总标题不参与多层命名。完整选中的单行横向合并保留左上角原值，其余格须为空。纵向合并须完整选中，在来源显式设 "fill_merged":["部门"]，仅继承非空文本常量，禁止用作金额等数值指标。截断、交叉或冲突合并停止统计。来源报告 header_merge_count 和 inherited_cells。
- 用 {"op":"count_distinct","column":"贷款 / 客户"} 按类型精确计数，跳过空值。省略 group_by 核算全局，指定后各组独立去重，同一客户可跨组出现。键集合估算达到 16 MiB 时将完整类型和值分批排序写入任务目录的私有临时文件，最后跨批归并，关闭即清理。至多 128 批、共 1 GiB 临时数据，来源 distinct_storage 报告 runs 和 temporary_bytes。首次创建因权限或只读文件系统受限时仍可在原 320 MiB 估算预算内计算。超限、磁盘写入或读回失败时拒绝结果。上述阈值不代表进程总内存。
- 流式 lookups 支持 many_to_one、one_to_one。最多 16 个来源，右表选区合计不超过 1600 万格。各来源分别声明范围和类型，编号前导零须两边一致。检查右表完整性和键唯一性后按左表逐批关联，再筛选聚合。缺配默认拒绝，on_missing 设为 blank 时保留并报告，须复核。禁止多对多扩行。
- 纯双表对账可省略 aggregates，在 lookups 数组放入对象 `{"source":"流水","cardinality":"one_to_one","on":[{"left":"单号","right":"流水号"}],"select":{"流水金额":"发生额"},"compare":{"left":"金额","right":"发生额"},"on_missing":"blank"}`。两侧键均须唯一，比较发生在筛选前。matched_left_total、matched_right_total 和 amount_difference 只统计匹配行，差额为左减右。分别核对 unmatched_rows、unmatched_dimension_rows 和 different_amount_rows，净差为零也须检查逐笔差异。
- 支持的分组或关联选区超过 1 万明细行时自动尝试流式统计。超过 1 万组或 10 万指标槽位后转入任务目录内私有 SQLite 工作库，每库最多 1 GiB。大维表或一对一关联也使用该机制。需标准库 sqlite3 及可写空间，失败时停止。外部分组支持 groups、排名、占比、排序与 Top N，支持 period_change。先核对全部分组，再截取 Top N。
- 普通 groups 超过回传预算时自动生成登记的 JSONL 临时文件，也可给 compute 加 `--output-pages 完整.jsonl`。结果上限 1 GiB，每组最多 24 KiB。按回执 next_arguments 调用 compute 续读，或用 `--read-page 完整.jsonl --expected-sha256 原摘要 --start 0 --limit 100`。起点从 0 开始，每页最多 500 组且受字节预算限制。每次核验全文件，单页禁止直接交接。只读结束按回执执行 compute --cleanup。
- 完整且可安全交接的 JSONL 可在 tll-xlsx 用 `--from-compute 完整.jsonl --expected-sha256 原摘要 --cleanup-manifest 原清单 --ai-notice --output 汇总.xlsx` 新建工作簿。使用原值，不支持指定显示位数、倍率、单位换算、透视或模板回填。单表含表头最多 1048576 行，压缩输出预算 64 MiB。需上述特性或文档交接时，在原有界限内使用 --output-temp JSON。
- 支持 `sum/count/count_distinct/mean/min/max`，均值按所有有效值和数量统一计算。中位数和分位数须走普通模式，禁止拆页后相加或取平均。未存储的行按物理范围保留，`count` 不指定列时也计空行。筛选未知行单列，不作为空白或零。目标表尾部损坏时不交付前半段的伪完整统计。
- OOXML 预扫描选区引用，按原索引仅保留所需共享文本，仍检查整个字符串部件的结构和预算。shared_strings_requested 和 shared_strings_retained 分别记录请求数和留存数。共享字符串 XML 语法损坏时，舍弃整张字符串表，引用这些字符串的单元格标为未知。仅使用独立数值列时仍可计算。表头无法确定、触发 XML 安全限制等情况停止。
- `reconciliation` 在 Top N 和显示换算前核对，`grouped_rows` 为全部匹配行，`control_totals` 为求和与计数原值。结合 `business_quality` 的空白、排除和待核行及 `metric_integrity` 的有效行、空白、不可用和条件排除数判断。平衡只说明本次选区内部一致，不证明范围外无遗漏。部分结果禁止自动填报。流式类型错误报告首次失败批次，修正后重新检查全范围。
- OOXML 格式的 ET/ETT 支持过渡版工作表流式解析，仍受 32 MiB 文件及单部件等原安全限制。BIFF 在原解析限制内基于保存值索引分行聚合，BIFF8 仅跳过边界可独立确认的未选表，对 NUMBER、RK、MULRK、LABELSST 与空白记录按选区建行索引并按需解码。仅含一个整数或双精度常量、缓存精确相符且无特殊标志和链的独立数值公式可按需解码。其他公式仍由完整解析器处理，计算时用偏移数组按需取记录，总计最多 200 万条，非定长和异常记录仍受 10 万条保护。按选区坐标收集各候选表的共享字符串引用，完整检查续块，保留引用文本及带丰富格式或注音的条目。普通整簿读取沿用原限制，仍保留文件快照，不承诺二进制解析恒定内存。文本表、严格版 XML 和显式恢复走普通模式。

### 一对一差异复核清单

对账只需双方范围、主键和比较金额。无其他统计选项时可省略 aggregates 和 select，默认统计左侧笔数。普通 compute 返回双方覆盖数、净差和最多 3 条带业务键、原行、双方金额及差额的短样例 sample_differences。样例可能脱敏，重复键仍拒绝一对一汇总。不要根据净差为零推断逐笔一致。

```json
{"schema_version":"tabular_compute_v1","from":"左","sources":{"左":{"file":"账面.et","sheet":"明细","range":"A3:B20000","header_row_count":1},"右":{"file":"流水.et","sheet":"明细","range":"A1:B19999","header_rows":1}},"lookups":[{"source":"右","cardinality":"one_to_one","on":[{"left":"单号","right":"流水号"}],"compare":{"left":"金额","right":"发生额"},"on_missing":"blank"}]}
```

- 需要完整明细或重复键定位时，使用同一查询执行 `compute --query 对账.json --output-differences 差异.jsonl`。只支持两张全范围来源、一次一对一金额比较，最多 16 个联合键。省略 select 或只选右侧比较金额。不得混用筛选、分组、派生或其他聚合。对账字段有缺口、空键、空金额、未核实公式缓存时停止。禁止用零替代缺失金额。
- 查看回执 totals 和 difference_count。按 next_arguments 交回 compute 读取 differences 页。left_only、right_only 为单侧记录，amount_mismatch 为双方唯一但金额不同，duplicate_left、duplicate_right 为重复侧的每条原行，ambiguous_left、ambiguous_right 为因对侧重复而无法配对的本侧原行。只有唯一匹配才计入匹配金额及差额。差额为左减右。先列左表原行，再列尚未报告的右表原行。
- 复核清单始终标记 review_required=true、safe_for_automatic_handoff=false，不能自动填报。若用户要求生成差异工作簿，读取 tll-xlsx 入口并通过写入自检后，用其 run_xlsx_task.py 执行 `--from-differences 差异.jsonl --expected-sha256 原摘要 --cleanup-manifest 原清单 --ai-notice --output 差异复核.xlsx`。仅可新建复核表，禁止 --from-compute、模板编辑及单页交接。无差异时生成匹配笔数说明。每个结果文件最多 1 GiB，每条 24 KiB，XLSX 含标题最多 1048576 行，仍受原有压缩预算限制。未交付的临时结果在任务结束后按清单 compute --cleanup。
- header_rows 始终指工作表物理行号。选区 A3:C20 第一行是表头时使用 `"header_rows":3` 或 `"header_row_count":1`。前两行是表头则用 `"header_rows":"3:4"` 或 `"header_row_count":2`。两种参数互斥，行数限 1 至 64，遇到 header_outside_selected_range 请对照预览核实建议行号。
- 实际使用公式缓存时结果附 formula_cache_summary，标注 formula_cache_freshness_unverified。可报告保存值并说明时效未核实，不得自动交给其他文档或工作簿。使用核实后的常量来源重算。只在无关列出现的公式不作为统计依据。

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
