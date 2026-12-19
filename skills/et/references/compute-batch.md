# 多区域、批次与流式核对

## 目录

- 小范围预览及多区域统计
- 区域探测与日历期间
- 大表统计与核对
- 一对一差异复核清单

完成主入口自检后，使用 `"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/et_cli.py" compute`。 先核实范围，逐项检查指标覆盖、公式引用和差异。普通查询字段及交接清理见 `<skill-root>/references/compute-query.md`。

## 小范围预览及多区域统计

按主入口的解释器及脚本前缀执行 `compute --preview 明细.et --sheet 明细 --range B52000:D52001`。支持 A1 单格或至多 256 格的连续矩形，超预算时缩小选区。报告原坐标、保存值、公式和缺口，合并区域不自动填值。仅读取选区，不能替代汇总。

`compute --regions 明细.et` 默认首张可定位表，可加 --sheet。按快照摘要核对，扫描实际记录至末行、前 256 列，最多 32 个区域且受输出字节上限约束。检查 truncated、gap_cells、partial 和 region_count。候选要求相邻的多个文本字段、有字段关键词和下一行数据，适用于空列分隔的并排表、纵向换表。相同表头连续重复按分页标记，跨空行或更换字段按新表候选。无空列时，两个等宽单行表头各含科目、项目、名称或类别首列，后续至少两个字段同序重复且组内唯一，近邻数据有不同标签及两侧数值时可分区。复杂合并或证据不足时仍须人工核实。范围包含合计及说明，仅限定位。用 --preview 核实边界及疑似汇总，不将孤立单页、other_rows 或最后候选行当成已验证明细。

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
