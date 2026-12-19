# ET：WPS 表格只读提取与统计

配对安装时，兼容的旧版 XLS 可经 ET 直接复制、生成报表或回填 XLSX。完整扫描的 OOXML 选区内，公式核对允许 SUM 区间含空白格。并排预算表的分区建议仍需预览核实。数字格式 `0_ ` 和 `0.00_ ` 保留原值，显示文本省略对齐占位。

使用文件、工作表、行和列定位原值。金额单位没有依据时保留未知，计量单位以实际明细列为准。参见[单位和坐标核对](../maintenance/et/unit-review-20261217.md)。

统计筛选先确认原列类别，再指定指标。全局 where 的 `filter_check` 分别报告筛选前行数、各条件命中与未知行数、组合匹配结果。无匹配时保留 count 的零与金额的 null，暂停自动交接。相似词只供核对。分组笔数与金额应使用同一次 group_by 查询。详见[筛选和百例验收](../maintenance/et/filter-review-20261217.md)。 原生 BIFF8 工作表仅对结构完整的 Sort 记录保留排序设置，不排序或刷新数据。

统计笔数时先确认一笔业务的必备字段，在查询的 `quality.required_fields` 声明。用 `compute --review` 查看 `detail_check` 中的明细候选、空行、缺字段、重复表头、疑似说明或汇总和未知行，按原表行号复核。独立已知笔数可用 `verification.detail_rows` 核对。未声明必备字段时不提供已确认的业务笔数。详见[明细口径和双端验证](../maintenance/et/business-detail-20261217.md)。

普通内容页中，formula_meta.check 给出独立十进制核对值，待核公式的 formula_meta.trust 标明等级及深度或原因，formula_levels 按表汇总。matched 表示核对相符，mismatch 表示缓存冲突，candidate 表示缺缓存候选。calculated 不替换 v。财务显示不替换保存值。没有核对证据时禁止推断。

查 OOXML 报表口径先用普通读取，按 next_arguments 续页。threaded_comment 按表、thread_part 和 number 关联回复，print_text 保留页眉页脚代码。图形表格、图表缓存及 pivot_table 仅供核对，统计只取已确认的工作表单元格，不刷新缓存。

普通内容页新增 [报表说明](../../skills/et/scripts/tabular_context.py) 与 [组合图形](../../skills/et/scripts/tabular_drawing.py)。单元格范围按批注坐标或对象范围相交过滤，按可见性筛选时仅保留可定位的可见批注，省略无法逐格判断的新结构说明。图形表格按行保留制表符及锚点，多层分类按保存顺序及点索引读取，不用缺失点补零。透视表返回位置、字段、筛选描述与缓存定义，结果值仍查原表。未知 WPS 工作表扩展保留未解释提示。详见[第三批验收](../maintenance/et/report-context-20261217.md)。

统计区域不明时用 `compute --probe` 配合 `--intent statistics` 查看候选及选择依据。合并冲突仍拒绝执行。用 `compute --review` 在 Top N 前查全部入选行的汇总标签，核对独立控制数、加总等式及主键。详见[跨列复核与盲测](../maintenance/et/summary-review-20261217.md)。见[选区和复核验收](../maintenance/et/selection-review-20261217.md)。

核实合并表头、金额单位、期间或编号，用 `compute --business 原件.et --sheet 明细 --range A1:F20 --header-rows 2:3`，按 next_arguments 续查。按统计查询说明显式声明 amount、period 或 identifier。单位冲突、累计口径和编号归一化须复核，禁止自动交接。

查公式链或异常位置，按[统计查询说明](../../skills/et/references/compute-evidence.md)执行 `compute --trust 原件.et --sheet 明细 --range A1:F20`。按 next_arguments 逐页续读并核对 sha256。统计默认用保存缓存，要求仅采纳核对相符的公式时设 `"formulas":"verified"`，明确授权推导才用 `"formulas":"recover_safe"`。缺失缓存的推导值必须复核，冲突和不支持的公式均不纳入这两种统计。

严格策略按当前工作表选区建立依赖链，最多 20 万个位置、256 列。页内 `intervals` 依次为列、等级、原因或等级、起止行。合并区域只显示锚点和末格。严格统计排除推断坐标，取值前检查 `inferred_coordinate`。分别核对 `workbook_status`、`selected_range_status`、`statistics_status` 和 `metric_integrity`。

compute 在 sources 的 types 中可声明 `{"统计期":{"type":"date","period_start":true},"净额":{"type":"decimal","allow_thousands":true,"allow_parentheses":true},"执行率":{"type":"decimal","allow_percent":true},"机构代码":"text"}`。按季分组使用 date_buckets 的 quarter。文本编号保留前导零，金额和比例按各自原单位统计。

OOXML 普通读取可在 formula_meta.group 查看共享公式的来源、范围或数组公式的起点。derived_text 仅为简单引用的推导，不能替代保存公式、缓存值或重算结果。有隐藏行列时不推导。默认包含隐藏数据。filter_info 记录已保存的筛选证据，不重新执行筛选，也不推断隐藏原因。

区域识别和批量统计可沿嵌套合并表头保留完整列路径。统计前核对候选表头、首条明细及汇总行。BIFF5 明确声明代码页 54936 时按 GB18030 严格解码。BIFF8 普通共享字符串损坏时，只有边界明确才保留后续索引。

普通读取将支持的数字格式解释放在 ni 中。v 保留保存值，ni.iv 给出解释值，ni.dt 在显示有差异时给出显示文本。年月格式如 yyyy年m月 仅显示年月，保留序列对应的实际日期。明确的带前缀补零编号如 "京-"0000 可显示为京-0042。旧缓存和游标请从首页重新读取。

普通读取与统计预览对 OOXML 单元格文字执行单次转义解码，保留受保护的字面文本。compute --probe 可根据嵌套横向合并识别多层表头候选。核对完整列路径、首条明细和统计范围后再计算。

OOXML 工作表及共享字符串表增加多处异常值隔离，保留原始格址与共享字符串索引。超过修复上限或结构不可靠时仍可能只保留可信前缀。

OOXML 读取兼容性更新。普通读取与 compute --preview 区分注音和正文，布尔格支持 0、1、false、true 及其外侧 XML 空白。未知布尔值在选区预览中标记为 invalid_boolean，不推断为否。有效的 rPh 注音按原始 sb、eb 偏移保存在共享字符串格式或单元格 rich_text 的 phonetics 中。注音错误不替代、不清空正文，格式未渲染时仍可能提示 partial。

计算结果用于自动填报前，须核对 `safe_for_automatic_handoff` 和 `review_required`。有待复核项时暂停自动填报，修正数据后重算。 机构归属缺失时分别报告已分配和未分配金额。

纯一对一金额对账可省略 aggregates，使用 --output-differences 生成完整差异清单，tll-xlsx 通过 --from-differences 新建复核工作簿。header_row_count 按选区首行计算表头行数。使用未核实公式缓存的统计不得自动填报。

批量计划支持最多 8 个文件独立统计。分笔核对需指定方向与流水键，可分页查看双方差异原行或导出复核清单。

多表计划复用同一文件快照和已校验结构。ledgers 中指定 keys 可逐笔核对复合业务键，分别报告金额抵消、单边缺失及重复键。条件核验支持单元格、日期序列及文本通配符。

同一文件多工作表可用 `compute --batch` 按表隔离失败，按 levels 核验分级小计，按 ledgers 比对总分账明细和。支持受限的 SUBTOTAL、SUMIF 和 SUMIFS 核验，业务条件需独立指定。

局部核验用 `compute --preview`，多表候选与中间汇总定位用 `compute --regions`，可用 `compute --batch 计划.json` 共用数据流核对同表最多八区、十六项指标的明细、小计和累计差额，并检查简单 SUM 对明细的引用范围。BIFF8 常规首次读取超出记录上限时可返回部分定位样本，退出 3。统计前可用 `compute --probe` 发现候选表头及业务范围，需复核表尾。大分组支持按日历月、季、年分区的同比及环比。大表支持按键关联大维表、一对一逐笔金额核对、SQLite 外部分组及带 SHA-256 的 JSONL 分页。可通过 tll-xlsx 的 --from-compute 从完整分页文件新建未缩放的汇总表。共享字符串按选区保留，精确去重超过内存阈值后写入任务内私有排序文件并归并。统计通过 `compute` 对完整选区分批聚合。超过 20 万格自动尝试流式路径，支持多行合并表头、指定列纵向文本继承、筛选、分组、全局或组内精确去重、计数、求和、均值和极值。BIFF8 普通统计跳过选区外的定长值，流式统计对常见数字、共享字符串引用与空白记录按行索引，缓存与单个数值常量精确匹配的独立公式可按需解码，其他公式仍用原解码器。OOXML 按声明的工作表解压并扫描到末尾，未选表不构成全簿完整性证明。结果在 Top N 之前核对物理行数、筛选去向、分组行数及金额与计数。详见[计算契约](../../skills/et/references/compute-batch.md)。

ET 与 XLSX 交接支持按键汇总、分区排名、关联维表和带单位的金额导出。共享计算先核对关联前后行数、分组成员数和求和指标，再执行排序与 Top N。XLSX 可消费完整 groups、keyed 及显式选择的透视矩阵。单键结果支持受控回填。详见[报表交接](../../skills/tll-xlsx/references/et-and-tabular.md)。

仅在同一受信任、只读的安装根目录下配对安装 `et` 和 `tll-xlsx`，任务目录与两者分离。tll-xlsx 新建或通过 `--from-et-edit` 回填单表时直接调用 ET 公开内存接口 `ET_TRANSFER_VERSION=1`。复制用 `--from-et`，筛选、分组求和与多文件用 `--et-plan`。直接复制和投影只接收 ET/ETT 原件。提供方缺失或不兼容时停止，禁止回退到提取 JSON 或手工转写。

ET 与原生 XLSX 共享 tabular_quality 指标证据及未知条件处理，ET 仍独立解析原件。

核对日期：2026-12-17。本文历史源码参考基线 [`9fcf9fca339dd0f6491f7e64e4777f9dc57e61a7`](https://github.com/JohnParken/PSL-SKILLS/tree/9fcf9fca339dd0f6491f7e64e4777f9dc57e61a7)，当前 Skill 版本为 `20261219.1222.4390`（默认紧凑行聚合有界内容页 `projection_revision=8`，首屏附 `value_read_summary`，按项保留公式缓存风险，支持 `--range`/`--visible-only`/`--search`/`--cell-items`，可见区域同时过滤隐藏单元格的批注和链接，分析命令支持 `--source-diagnostics compact`，完整内容与证据按需）。这是仓库级架构与接口说明，不替代业务执行前必须读取的 [SKILL.md](../../skills/et/SKILL.md)。

共享 `compute` 支持全量条件聚合、日期分桶、透视、只读维表关联和按键 JSON。已保存且可读取的公式缓存可参与完整计算，元数据缺口仍保留原来源状态和诊断。读取仍按整本文件报告缺口。BIFF8 和 OOXML 按工作表、单元格区间独立记录漏读位置，`value_integrity` 提供原因和示例。指定范围读取、预览、分析及计算报告 `range_integrity`。统计另报 `field_integrity`，核对全部表头和实际使用的数据列。未使用的备注列缺缓存不阻断金额合计。相关列缺值、截断工作表或全局风险未排除时不能确认统计完整。部署用 `-I -B`，读取和计算使用标准库，可选 lxml 6.0.4。类型转换失败时报告有界物理格址，显式授权的清洗按来源计数。参见 [查询契约](../../skills/et/references/compute-query.md)。

OOXML 公式有文本但缺保存缓存时，`missing_formula_cache` 说明公式已保留、未求值及缓存缺口，单元格仍提供公式文本和缺失状态。参见 [OOXML 读取边界](../../skills/et/references/ooxml-spreadsheet.md)。

普通读取、工作表概况及常规续页可只读 Skill 入口；复杂查询、原 schema 消费、最终文件交付分别按任务取对应说明，不递归预读。

本 Skill 默认只向 stdout 输出结果；完整读取可用 `--output <裸文件名>` 在任务根目录独占创建 JSON 文件并只在 stdout 返回 `et_output_manifest_v1` 清单。授权交接或另存结果时只指定裸文件名，交付文件固定在任务根目录 `./`；输入与仓库维护目标路径保持原规则。

用户回复以纯文本列出已核验的实际裸文件名，并按实际状态提示归档。生成路径、归档路径、任务 ID、原始回执和日志留给模型核验或恢复。

Python 模块拆分及文件行数规则见 [行数规范与重构记录](../python-file-limit.md)；该记录保留其验收时的历史基线，不等同于当前版本重测。运行能力和安全边界不因拆分扩大。

宿主返回的 `/large_tool_results/` 是结果引用，仅使用宿主 `read_file` 和实际 schema 补读并核对覆盖；不交给 execute、cat、Shell 或 Python，不猜映射或使用路径掩码。读取工具缺失或结果不完整时报告缺口并停止依赖。普通业务文件和 Skill 资源仍遵循各自路径规则。

新建或导出时使用未占用的文件名。即使在同一轮，也不能用同名的新建操作替换已有主文件。

ET 直接交接提供方通过 scripts/skill_identity.json 声明 psl.spreadsheet.et 与 spreadsheet.et.transfer v1。安装目录和 name 可同步改名，脚本名与协议不变。


## ET 统计范围与结果交接

ET compute 对事实表按原始行号和已编译筛选条件核验各指标。全局与指标条件无法确认时保留风险，透视轴另行判断。物理行数、业务键完整行数、必填项质量分别报告。显式选列可隔离无关错误值，计算文件按摘要和完整性证据交接。复杂筛选优先用 compute。参见[大文件按需读取与流式统计设计](../maintenance/et/streaming-design-20261216.md)。

## ET 保存值与图形说明的交接

ET 与 XLSX 配对支持按原件核实范围。对 BIFF8/OOXML 原件，`--et-plan` 显式选列或汇总须核验完整首行表头、明细行范围、筛选、关联键、维表取值、分组和指标。按表头精确匹配。仅在未选列有值的行或无法排除漏行时拒绝。直接回填 `--from-et-edit` 核验键和映射列。通用模板计划核验声明矩形，`et_sum_fill_v1` 使用首行表头和明确物理列时可核验键与指标。核对 `et_transfer.verified_regions` 或计划回执 `verified_regions`，并说明原件仍有缺口。整本复制、隐式全列和旧版提供方仍需完整值覆盖。禁止用元数据确认选项绕过值缺失、隐藏内容、缓存或截断检查。

ET 内容页独立返回 `text_box`，统计读取保存值。缺口索引按表、原因、列合并，最多 65,536 段，超限保护受影响整表。恢复报告提供中文提示，保留原始风险。配对接口为可选的 `ET_SELECTION_VERSION=1`，原完整交接接口继续有效。见[第二阶段读取与交接验收](../maintenance/et/recovery-handoff-20261216.md)。

## 功能与适用范围

ET Skill 离线读取 `.et/.ett` 中的工作表、单元格保存值和公式缓存，并对明确指定的矩形区域进行预览、筛选、排序、去重、列统计和分组汇总。它按内容识别格式，不根据扩展名推断 WPS 版本或内部结构。

- 二进制分支：读取 CFB 容器内的 `Workbook` / `Book` 流（多个候选时选首条通过 BIFF8 globals BOF 校验者并记 issue），在统一容错策略下解析受支持的 BIFF8 记录子集。
- ZIP 分支：按安全 OPC 关系识别并读取受支持的 OOXML 电子表格子集；未知关系只记录不读取，外部目标不跟随。输入范围为 `.et/.ett` 工作簿。
- 输出分支：run 默认 `et_content_page_v1` 有界内容页（100条记录，字符/UTF-8字节均32768），`--content-page --cursor` 续读，宽行和超大记录可无损分片；`--all-content` 返回完整 `et_content_v1`，`--profile full` 返回原完整提取。模型侧读取 stdout 整包最多 32 KiB，完整结果较大时可用 `--output` 导出；旧视图/预览/分析使用各自入口。
- 分析分支：使用已读取的类型化保存值生成派生 JSON，不修改原表或输入提取对象。
- 跨表计算后填入另一份 XLSX 模板由 `tll-xlsx` 的 `workflow` 完成；ET 只通过 `et_cli.py run <文件.et> --profile full --output <临时裸文件名.json>` 导出完整只读 JSON（不加 `--delivery`，不用分页视图），任务结束后按临时文件规则清理。名称发现可使用仅元数据接口。

不提供新建、编辑、办公格式转换、版面恢复、公式重算、宏执行或外链访问。读取统一采用内容优先的容错策略：容器头差异、记录分帧尾、非单元格元数据、扩展关系或输出预算问题降级为 partial + issues + 原始证据；安全硬边界（加密、记录帧无法继续、无法安全建立基础分配表、ZIP/XML 安全、资源上限、输入变化）仍拒绝。CFB 容器识别、BIFF8 子集读取和完整 WPS 兼容是三个不同层次；未知容器、原生私有格式和未解码记录不能被当作已支持。

## 架构

```mermaid
flowchart TD
    A["宿主确认的 ET 或 ETT 输入"] --> B["et_cli.py：run / read / metadata"]
    B --> C["read_et.py：按内容路由"]
    C --> D["et_cfb.py：CFB 容器校验"]
    D --> E["wps_biff8.py：BIFF8 子集"]
    E --> ER["wps_biff8_records.py：分帧与已知记录集合"]
    E --> EG["wps_biff8_globals.py：容错 Globals 子流"]
    E --> ES["wps_biff8_sheet.py：容错工作表子流"]
    E --> EC["wps_biff8_cells.py：单元格与公式缓存"]
    E --> ED["wps_biff8_drawing.py：绘图/对象/图表保留"]
    E --> ER2["wps_biff8_result.py：工作表定位与结果装配"]
    E --> EH["wps_biff8_headers.py：表头重建"]
    E --> EV["wps_biff8_values.py：数值、字符串和 SST"]
    E --> EE["wps_biff8_errors.py：共享异常与断言"]
    E --> ERe["wps_biff8_retain.py：有界原始证据保留"]
    E --> EHy["wps_biff8_hyperlinks.py：HLink/HLinkTooltip 只读元数据"]
    EV --> EE
    ER --> EE
    C --> F["wps_ooxml_sheet.py：OOXML 包与关系"]
    F --> FW["wps_ooxml_worksheet.py：容错工作表/单元格"]
    F --> FT["wps_ooxml_text.py：保存文本解码与预算"]
    F --> FEs["wps_ooxml_escape.py：_xHHHH_ 单次解码"]
    F --> G["et_ooxml.py：ZIP 与 XML 安全原语"]
    E --> H["et_diagnostics.py：范围与缺口诊断"]
    F --> H
    H --> I["原始完整提取对象"]
    I --> CP["et_content.py：保存内容投影"]
    CP --> PG["et_content_page.py：默认32KiB内容页/可续读"]
    CP --> O2
    I --> O2["et_result.py：预算/精简/文件清单"]
    I --> J["et_read_view.py：ET 概况降级"]
    J --> JV["et_page_view.py：公共概况与分页投影"]
    I --> K["et_table_data.py：明确区域与类型"]
    K --> L["et_table_preview.py：物理网格预览"]
    K --> M["et_table_analysis.py：统计与分组"]
    M --> N["et_table_quality.py：质量诊断"]
    L --> P["et_output_page.py：UTF-8 字节预算与游标"]
    M --> P
    I --> O["公开能力契约：跨 Skill 消费"]
```

ET 内部使用 `et_access`、`et_cfb`、`et_ooxml`、`et_diagnostics`、`et_result` 和 `et_page_view`，不再通过旧名称导入。旧脚本 `read_wps.py`、`wps_cfb.py` 保留命令行兼容。维护测试将两个脚本目录同时加入 Python 搜索路径时，WPS 目录在前，以便 `read_wps` 指向文字入口，ET 通过 `read_et` 加载。生产调用仍按各自公开入口定位。

标准入口、跨 Skill 接口及分析 CLI 共用 `read_et.read_bytes()`。OOXML 电子表格解析使用 `et_ooxml.py` 提供的 ZIP 和 XML 校验。

本轮兼容修复：损坏图表在明确工作表记录处恢复，合法 SERIESDATA 缓存不进入表格，歧义边界保留覆盖风险；重复 OOXML 数据段/行读取不同坐标，冲突采用首个可读值并标 partial。普通统计与预览不因重叠合并终止，歧义填充或表头重建仍拒绝。已确认只影响展示的元数据错误不再一律标成值丢失；AutoFilterInfo 先校验再更新状态。

概况诊断超过预算时可显式汇总条目数和代码样本，保留源风险与省略说明；逐格分页和完整 read/metadata 协议仍保留诊断。完整文件清单按含换行的实际字节计算 SHA-256，文件上限仍为256 MiB。精简输出用 `output_projection` 明示原始证据缺失。当前验收与限制见 [兼容读取补强记录](../maintenance/et/compatibility-recovery-20261111.md)。

[重复值判定](../../skills/et/scripts/et_duplicates.py)、[BIFF8 边界校验](../../skills/et/scripts/et_biff_recovery.py)及 [XML 分级恢复](../../skills/et/scripts/et_xml_recovery.py)保留能确认的值和位置，独立绘图异常仅影响元数据。读取及计算来源通过 `recovery_summary` 报告动作、样例与剩余风险。[字段依赖](../../skills/et/scripts/et_fields.py)包含条件汇总、关联键和取值列。丢失的公式结果不会重算。

### 主要模块与入口

| 源码 | 主要职责 |
|---|---|
| [et_cli.py](../../skills/et/scripts/et_cli.py) | `run` 兼容原读取 CLI；`capabilities` 查询接口；`read/metadata` 从 stdin 接收协议请求 |
| [read_et.py](../../skills/et/scripts/read_et.py) | `read_bytes` / `read`、环境检查、容器识别、原始 JSON 编码与状态退出码 |
| [et_access.py](../../skills/et/scripts/et_access.py) | 受限文件读取、容器策略和错误上下文 |
| [et_cfb.py](../../skills/et/scripts/et_cfb.py) | CFB 容器读取；头部/尾缀/未引用分配等非值差异记 issue，基础分配表无法安全建立仍拒绝；流链异常保留已验证前缀并报告覆盖风险；用户流上限 32 MiB |
| [wps_biff8.py](../../skills/et/scripts/wps_biff8.py) | BIFF8 入口、资源上限、结果装配；容错实现分布在下列模块 |
| [wps_biff8_globals.py](../../skills/et/scripts/wps_biff8_globals.py)、[wps_biff8_sheet.py](../../skills/et/scripts/wps_biff8_sheet.py) | 容错 Globals / 工作表子流：未知与坏记录保留原始证据并继续，工作表偏移异常记 issue |
| [wps_biff8_cells.py](../../skills/et/scripts/wps_biff8_cells.py)、[wps_biff8_result.py](../../skills/et/scripts/wps_biff8_result.py) | 单元格/公式缓存解码（单条坏记录跳格+omissions）与工作表定位、结果装配 |
| [wps_biff8_drawing.py](../../skills/et/scripts/wps_biff8_drawing.py)、[wps_biff8_drawing_notes.py](../../skills/et/scripts/wps_biff8_drawing_notes.py)、[wps_biff8_retain.py](../../skills/et/scripts/wps_biff8_retain.py) | 绘图/对象/图表有界 opaque 保留、已确认 Note 批注文字/作者/单元格读取及共享原始证据助手；不执行、不渲染 |
| [wps_biff8_hyperlinks.py](../../skills/et/scripts/wps_biff8_hyperlinks.py) | HLink/HLinkTooltip 有界只读元数据（ref/display/target/location/tooltip）；目标不解析、不跟随、不联网 |
| [wps_ooxml_sheet.py](../../skills/et/scripts/wps_ooxml_sheet.py) | OOXML 包/关系/内容类型/样式入口；未知关系忽略、外来扩展属性允许、诊断聚合 |
| [wps_ooxml_worksheet.py](../../skills/et/scripts/wps_ooxml_worksheet.py)、[wps_ooxml_worksheet_meta.py](../../skills/et/scripts/wps_ooxml_worksheet_meta.py)、[et_ooxml.py](../../skills/et/scripts/et_ooxml.py) | 值承载工作表、合并/批注/绘图元数据与单元格容错解析，及有界 ZIP/XML 安全原语 |
| [wps_ooxml_text.py](../../skills/et/scripts/wps_ooxml_text.py)、[wps_ooxml_escape.py](../../skills/et/scripts/wps_ooxml_escape.py) | OOXML 保存文本的 `_xHHHH_` 单次解码、字面保护、编码证据与统一保留文字预算 |
| [et_result.py](../../skills/et/scripts/et_result.py) | 完整 JSON 预算（默认64 MiB/上限256 MiB）、一次自动精简、`--output` 清单写入 |
| [et_diagnostics.py](../../skills/et/scripts/et_diagnostics.py)、[et_page_view.py](../../skills/et/scripts/et_page_view.py) | 提取评估、遗漏诊断、绑定来源的有界输出 |
| [et_content_page.py](../../skills/et/scripts/et_content_page.py) | 默认有界内容页：全表概况、单元格/blank/图表语义碎片与游标；完整解析后投影 |
| [et_read_view.py](../../skills/et/scripts/et_read_view.py) | ET 概况超预算时显式汇总诊断；组合公共投影，逐格分页不降级诊断 |
| [analyze_et.py](../../skills/et/scripts/analyze_et.py) | 分析或预览 CLI；查询文件读取和源文件 SHA-256 |
| [et_output_page.py](../../skills/et/scripts/et_output_page.py) | 预览/分析结果的可选 UTF-8 字节预算分页；保留完整统计和源诊断 |
| [et_table_data.py](../../skills/et/scripts/et_table_data.py) | schema、选区、表头、类型、缓存策略与合并区域处理 |
| [et_table_analysis.py](../../skills/et/scripts/et_table_analysis.py) | `analyze(result, query)`、类型化过滤、稳定排序、统计和分组 |
| [et_table_preview.py](../../skills/et/scripts/et_table_preview.py)、[et_table_quality.py](../../skills/et/scripts/et_table_quality.py) | 物理网格预览及有界位置样本、统计分母、缓存缺口 |

BIFF8 读取器调用 [记录分帧模块](../../skills/et/scripts/wps_biff8_records.py) 做有界分帧（无法成帧的尾缀单独保留，负载 >8224 字节仍硬拒绝），再由 `wps_biff8_globals.py` / `wps_biff8_sheet.py` / `wps_biff8_cells.py` / `wps_biff8_drawing.py` / `wps_biff8_drawing_notes.py` / `wps_biff8_hyperlinks.py` / `wps_biff8_result.py` 按容错策略解码或保留原始证据，[表头模块](../../skills/et/scripts/wps_biff8_headers.py) 重建指定区域表头。数值、字符串和 SST 解码由 `wps_biff8_values.py` 提供，异常类别由 `wps_biff8_errors.py` 提供。OOXML 值承载解析在 `wps_ooxml_worksheet.py`；完整输出预算与文件清单在 `et_result.py`。`wps_biff8.py` 保留读取和表头入口及资源上限，所需模块随同一运行清单分发。

OOXML 工作表流式读取在 Expat 安全预检后执行。当 lxml 在交付首行前报告语法错误时，使用标准库重读同一部件。交付行之后的失败仍保留工作表读取缺口。参见 [工作表流式读取](../../skills/et/scripts/wps_ooxml_stream.py)。

## 任务流程

```mermaid
flowchart TD
    A["确认任务目录、附件映射与输入"] --> B["运行环境自检"]
    B --> C{"基础条件满足？"}
    C -->|"否"| X["报告环境缺口并停止"]
    C -->|"是"| D["按内容识别并执行完整解析"]
    D --> E{"解析状态"}
    E -->|"失败"| Y["报告错误，不当作空表"]
    E -->|"ok 或 partial"| F{"任务需要"}
    F -->|"读取或抽查"| G["默认有界内容页/按需续读，完整结果须显式请求"]
    F -->|"统计"| H["明确工作表、矩形、表头与缓存政策"]
    H --> L["compute 核对完整表头和实际依赖列"]
    L --> K
    H --> I["排除指定行、可选文本填充、筛选、去重、排序"]
    I --> J["全体匹配行统计与分组，再按可选字节预算分页"]
    G --> K["核对类型、覆盖、来源与诊断"]
    J --> K
    K --> L["交付结果并保留源 partial 和计算缺口"]
```

表头不明确时先预览小矩形；预览不自动发现表头、合计行或业务口径。隐藏行和已筛选行仍属于物理选区，不自动排除。需要排除重复表头或总计行时，由任务明确 `exclude_rows` 中的原始行号。

完整读取的 `visibility` 提供可解释的保存行高 `height_pt` 与列宽 `width_chars`。预览的 `display_text` 来自数字解释，`formula_text` 来自 OOXML 保存文本或受支持的 BIFF8 公式转写。数值与统计使用精确的保存值，公式缓存继续带缓存状态。

BIFF8 和 OOXML 完整读取的 `sheets[].views` 按保存窗口报告冻结行数 `freeze_row`、冻结列数 `freeze_col`、活动窗格 `active_pane` 以及当前单元格 `selected_cell`。视图数据仅供查看，预览和分析仍由调用方明确给出范围及所需表头行。 [保存视图字段](../../skills/et/references/saved-visibility.md#保存的工作表视图)

## 输入、输出与公开契约

### 常用入口

以下 `<skill-root>` 须由本轮实际读取 ET `SKILL.md` 的路径定位；执行前确认读取后端与执行器的路径映射，并以执行器可访问的路径整体替换；无法确认映射或任务工作目录时停止。相对读取路径先按宿主确认的基准解析。脚本路径使用已确认的安装根，数据路径相对宿主任务工作目录。无法定位时停止，不切换到 Skill 安装目录执行。

```console
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/et_cli.py" run --check
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/et_cli.py" run input.et
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/et_cli.py" run input.et --profile full --max-json-bytes 134217728 --compact
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/et_cli.py" run input.et --output result.json
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/analyze_et.py" --check
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/analyze_et.py" input.et --sheet "数据" --range A1:D8 --preview
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/analyze_et.py" input.et --sheet "数据" --range A1:D100 --header-rows 1 --query query.json
```

以上 run 默认返回有界内容页（完整内容用 `--all-content`），`--output result.json` 也不改变 profile。向 XLSX 原 schema 分析器交接须显式 `--profile full`；`--compact` 仅压缩 full 原始证据，content 已是独立投影。公开 `et_cli.py read/metadata` 与分析 API 保持 full，不改成普通 run。

CLI 的读取和分析结果默认写入 stdout；参数错误及诊断仍按各入口契约使用 stderr。它不写回 ET。run 完整文件导出默认 JSON 上限 64 MiB，可用 `--max-json-bytes`（1–256 MiB）调整、`--compact` 精简；需要完整逐格 JSON 时用 `--output <裸文件名>`，脚本在任务根目录独占创建新文件并在 stdout 只返回 `et_output_manifest_v1` 清单。有界视图与 `--output` 不能同时使用；纯 stdout 任务不建立无用归档清单。

用户要求最终 JSON 时同时传 `--delivery`。按导出回执的 `final_deliverables`、`archive_attempted`、原始 `sha256` 和 `archive_verified` 核对归档。补归档要求实际文件名和原始摘要，业务 partial 仍按原退出码和缺口交付。 [ET 最终交付](../../skills/et/references/result-delivery.md)

### 不同结果不能互换

| 结果 | schema | 消费约束 |
|---|---|---|
| BIFF8 原始完整提取 | `biff8_readonly_v1` | 按 `type` 使用 `value`，保留缓存、覆盖、诊断 |
| OOXML 原始完整提取 | `ooxml_spreadsheet_readonly_v1` | 同上；不能据读取成功推断完整格式支持 |
| 完整 JSON 文件输出清单 | `et_output_manifest_v1` | 仅清单（文件名、字节数、SHA-256、状态），完整 JSON 在任务根目录新文件中；不能把清单当数据 |
| 默认可续读内容页 | `et_content_page_v1` | 完整解析后分页，含图表语义碎片和显式blank；不冒充完整投影或原schema |
| 概况或单元格分页 | `wps_read_view_v1` | 输出投影；保留原 schema、遗漏字段和源状态，不能代替原始提取 |
| 矩形物理网格预览 | `et_table_preview_v1` | 含空位、保存值与合并锚点，可选数字显示文本和 OOXML 原公式文本 |
| 统计结果 | `et_table_analysis_v1` | 派生结果；`rows`、`groups` 是预览，统计覆盖全部匹配行 |

原始提取中的数字及分析输出必须保留精度，文本编号 `"001"` 不转为数字；`blank`、`missing`、空文本和布尔分别处理。`numeric_interpretation` 是格式解释，不能替换原始保存值。

BIFF8 数字格式在父样式引用有效且保存 ID 一致时会返回继承依据。两种格式的数字解释均支持受限科学计数、分数、可选小数、位置段颜色和明确日期格式。格式冲突或超出解释范围的样式返回 `unknown`。 [数字解释范围](../../skills/et/references/numeric-interpretation.md)

完整读取提供被引用的共享富文本分段，OOXML 还可返回内联富文本。BIFF8 `CondFmt/CF` 的保存证据可包含常量比较和仅含填充的格式信息。 [BIFF8 读取范围](../../skills/et/references/biff8-readonly.md) · [OOXML 读取范围](../../skills/et/references/ooxml-spreadsheet.md)

公式默认 `formula_policy=exclude`：展示保存值，但排除出计算并报告缺口。显式采用 `cached` 才使用可用保存缓存；缓存未验证是否最新，错误或缺失缓存不当作零。分析采用 Decimal；均值使用 34 位有效数字和 `ROUND_HALF_EVEN`，并报告舍入，不承诺复现 Excel 二进制运算。

分析顺序为选区/表头、显式排除行、可选 `fill_text` 合并标签填充、过滤、去重、稳定排序、统计/分组、预览分页。`fill_text` 仅传播普通非公式文本锚点到许可范围内的缺失/blank 位置，记录来源；不会填充数字、公式或覆盖已有正文。`quality_report` 提供统计分母、类型/缓存分布和有界位置样本，不给业务正确性评分。

### 跨 Skill 接口

[CLI 契约](../../skills/et/references/cli-contract.md) 定义 `psl_capabilities_v1`、`interface_version=1`、`operations=[read,metadata]`，接口版本与 Skill 时间戳版本分开管理。

- `read` 请求含 `raw: bytes`、`source: str` 及可选 `compatibility`；`compatibility` 仅为兼容接受、不改变行为并附 `compatibility_option_ignored`。`source` 只是标签，不会触发文件扫描；raw 传输上限 64 MiB、读取器输入预算 32 MiB。
- 响应 `result.extraction` 是原生产者编码的完整 UTF-8 JSON 字节，另有 `exit_code`；read 不自动精简，按128 MiB帧扣除封装并计算 Base64 开销后的预算（略低于96 MiB）编码。超限返回结构化 resource_limit、退出1；metadata 与错误诊断也核验最终帧，诊断不得不省略时明确标记 diagnostics_omitted。不能只检查协议层 ok。
- `metadata` 接受与 `read` 相同的输入，执行完整解析与安全/结构校验，但**不再序列化完整提取结果**；返回 `workbook_metadata_v1` 的原序表名（1–128 个合法唯一名）、源状态/诊断/覆盖及 `exit_code`，不传输单元格。未知 schema 或不完整解析标记拒绝，不能用名称元数据统计。
- 编码器 [et_cli_protocol.py](../../skills/et/scripts/et_cli_protocol.py) 保留 Decimal、bytes、tuple 和字典类型；禁用浮点字面量、重复键和对象执行式反序列化。
- 消费方先查询能力，再核对协议、请求 ID、schema、退出码和 partial。分页、预览及分析结果不能冒充原始工作簿。

## partial、拒绝与资源边界

| 状态 / 退出码 | 处理方式 |
|---|---|
| `ok` / 0 | 声明范围内完成，允许空工作表；不等于格式认证 |
| `partial` / 3 | 保留可靠结果及 `issues`、`reading_assessment`、源诊断；分析不得升级为完整成功 |
| 读取或分析失败 / 1 | 停止依赖操作，不将失败当作空表；失败状态可能细分原因 |
| 参数错误 / 2 | 常规 usage 与 stderr，不能假定有业务 JSON |

文件 API、读取 CLI 及程序协议统一使用内容优先的容错策略；旧 `--compatibility` / `--salvage-unknown-metadata` / `--chart-policy` 仅为 no-op 并附 issue，失败后不切换策略。非单元格元数据（部分条件格式、批注绘图分片、数据验证、表样式、行列表、视图、合并、公式组、DXF、图表等）校验失败时保留有界原始证据并报告 partial；已确认 Note 批注文字/作者与 HLink/HLinkTooltip 元数据分别返回在 `sheets[].comments` / `sheets[].hyperlinks`，不应用到保存值，也不表示完整规则语义、打印布局、批注显示或链接目标已验证。单条值承载记录损坏时跳过该记录/单元格并设置 `omissions_affect_cell_values=true`；未知记录使覆盖不确定时标记 `unverified_due_to_best_effort_salvage` 与源 partial。未知容器的结构无法建立、加密、记录帧无法继续、无法安全建立基础分配表、ZIP/XML 安全禁止项、输入变化和资源耗尽仍拒绝。

CFB 文件头 FAT 数量为 0 时，可从 DIFAT 明确列出的 FAT 扇区推导数量；通过扇区、分配链、目录和 BIFF8 校验后返回 `partial`（退出 3）并附 `cfb_zero_fat_count_recovered`，索引缺失导致分配无法建立仍失败。完整扇区前缀通过目录、分配链和声明长度校验后，不足一扇区的尾缀（全零或非零）被忽略并保留尾缀诊断；头 CLSID/minor/保留字节/未引用分配/不可达目录项/非法流名等非值差异同样降级为 issue。流级分配链循环/交叉引用、指针越界或声明长度不符会停止问题链并保留已验证前缀及诊断；基础 FAT/DIFAT 无法安全建立时仍拒绝。

对受支持的静态内部 `NAME` 容忍隐藏位以及规范要求读取时忽略的保留字段，保留原始记录及 `defined_name_passive_header_fields_ignored` 并返回 `partial`；已识别名称继续校验作用域和重复。不受支持的名称表达式、宏标志名称及不可解释的调色板保留原始记录，覆盖不确定。宏存储只读不加载、宏/图表/对话框子表跳过并附 issue，不执行宏。外部工作簿与加载项的链接记录按原 SupBook/XTI 顺序保留，仅验证并解析内部引用；外部缓存不参与单元格赋值，公式继续使用 Workbook 内未核验的保存缓存。条件格式、数据验证及嵌入图表保留有界语义证据并降级为 partial。

关键预算包括：默认内容页100条记录、32768字符和32768 UTF-8字节（均含末尾换行）；输入文件 32 MiB、CFB 用户流 32 MiB、CFB 聚合 32 MiB；完整 JSON 默认 64 MiB（`--max-json-bytes` 1–256 MiB）、协议帧 128 MiB、raw 传输 64 MiB；查询 64 KiB；分析矩形最多 200000 个位置、256 列；最多 10000 组；旧读取视图同时受 65536 字符与整次 stdout 32 KiB 限制。分析行/组预览默认各 100，物理网格预览默认 10 行、最多 50 行及 10000 个位置。完整边界以 [格式边界](../../skills/et/references/format.md#预算与输出)、[表格分析](../../skills/et/references/table-analysis.md) 和源码常量为准。

[有界读取](../../skills/et/references/bounded-reading.md) 在完整解析后投影，每页都会重新读取和解析输入，不是底层流式读取或缓存快照。游标绑定来源 SHA-256、选项和投影修订；源变化须重启。截断 JSON、单元格或诊断超预算均不能假报完整成功。旧矩形预览采用 offset，须核对各页 `source_sha256` 一致；新增游标模式进一步绑定来源及查询。

### UTF-8 字节预算与续读

- 读取 CLI `--max-output-bytes`（512 至 32768）与默认字符预算 65536 同时生效；真实 JSON、转义和末尾换行都计入。仅指定字节预算也启用视图；`has_more` 与 `next_cursor` 一致，概况无后续页不表示已返回全部值。字符/字节都不是 token。
- `analyze_et.py` 的分析和 `--preview` 同样接受 `--max-output-bytes` 与 `--cursor`，保留原 schema，增加 `output_page_revision=1`、coverage、has_more/next_cursor。只传游标时预算默认 32768 字节。无分页参数时返回完整分析结果。
- 游标绑定源 SHA-256、完整查询、范围、表头与模式；续读可调整预算，不能更改统计口径。每次仍完整解析并计算全部匹配数据，只有 rows/groups 分页，profiles/totals/质量报告及源 partial 不裁剪。limit/group_limit 是每页上限；0 表示不请求该结果流。
- 分析入口逐整行或整组输出，行优先、组可后续返回；顶层 `has_more=false` 才结束所请求的全部流。不可省略的元数据或单行/组放不下时明确 `output_view_error`/退出1，不切开值、不返回无法推进的空成功页。有效字节预算也约束失败 JSON。

详见 [读取预算](../../skills/et/references/bounded-reading.md)、[分析续读](../../skills/et/references/table-analysis.md#可选字节预算与续读) 和 [预览](../../skills/et/references/table-preview.md)。BIFF 未解释绘图对象仍保留诊断并传播源 partial，不因输出投影或统计完成升级为完整支持。

## 依赖、验证与维护限制

- [Edge 新增八份公开 ET 审计（2026-11-12）](../maintenance/et/edge-real-samples-20261112.md)：五个政府发布方，599 个非空保存值（含 83 个缓存）、712 个空白、102 处合并和 31 个富文本字符串核对一致；621 项源码测试通过。原始审计发现宁夏资金表 cUse=0 共享公式组缺口，后续已按 [ShrFmla cUse=0 兼容修复](../maintenance/et/shared-formula-zero-use-20261112.md) 保留组定义、恢复值覆盖完整，并保留 metadata-only 未指定诊断；当前全量 643 项通过。仅 macOS，均为 BIFF8，非 WPS 原生 OOXML 验收。
- [requirements.txt](../../skills/et/requirements.txt)：Python 3.10+。OOXML 分支另需 Expat 2.6+，lxml 可选。禁止安装包、运行时联网或调用外部办公软件。
- 自检必须退出 0 且包含 `environment-ok`。OOXML 还须 `ooxml-sheet=available`；基础自检成功不代表输入可读或产物正确，`artifact_validation=not_run` 必须保留。
- 运行输入、查询和结果位于确认的任务目录，保护原件和安装目录；宿主须回传完整 stdout、stderr 和真实退出码，不能分析截断响应。
- [真实 ET/ETT 验证记录](../maintenance/et/et-real-validation.md) 包含固定来源、哈希、独立保存值预期和历史平台范围。容错重构后四份固定原件均 partial 成功（198 个冻结保存值一致，Schedule.ett 343 格/12 缓存/1 图表）；5 份真实 xlsx 资产 partial 可读；真实 WPS 原生 OOXML `.et` 仍未验证。
- 真实保存值一致性不证明公式重新计算、缓存新鲜度、WPS/Excel 渲染或完整私有流语义。参考中的早期 Linux 记录不能替代后续仅在 macOS 运行的迭代验收；本轮重构的云端 Linux 与 Pylint 检查未验证。
- 本文初版只审阅固定基线源码与引用契约；后续实际自检、业务读取和回归以各次维护记录为准。已有测试文件的存在和历史记录不能替代当前运行证据；办公软件视觉验证仍未执行。

## 延伸源码与说明

- [任务入口与范围](../../skills/et/SKILL.md)
- [ET/ETT 格式说明](../../skills/et/references/et-ett-readonly.md)
- [表格分析及统计口径](../../skills/et/references/table-analysis.md)
- [公开能力与编码契约](../../skills/et/references/cli-contract.md)
- [结果预算编码](../../skills/et/scripts/et_result.py)
- [字节预算与分页定点回归](../../skills/et/scripts/test/test_et_output_budget.py)、[元数据回归](../../skills/et/scripts/test/test_metadata_api.py)
- [源码测试目录](../../skills/et/scripts/test/)（不随业务运行包分发）

## 归档提示更新（2026-11-07）

本节与全文均按 2026-11-07 的上述源码基线核对；历史测试记录不代表本轮重跑。

纯文本或仅 stdout 不归档；文件交接继承提供方已验证的归档状态与用户提示，成功即提示去云空间查看，非成功如实报告，不虚构文件链接或暴露内部归档信息。

本轮字节预算/分析分页合成回归的命令、数量和结果见 [文档核验记录](../skill-docs-validation-20261107.json)，不替代真实 ET 样本或全量回归。

## 执行结果与大结果读取说明更新（2026-11-09）

本轮仅更新结果判读与续读说明，不改执行路径、首步自检或 CLI 行为。工具调用成功、进程退出与业务 JSON 分别核对；允许宿主合并 stdout/stderr 并附状态文字，不要求不存在的字段或固定分隔符，退出码未知不补成0。保留非零退出的结果、partial、诊断以及业务/归档/清理边界；状态不明不盲目重跑写操作。

宿主外置预览与已截断捕获分别处理。结果引用按真实 `read_file` schema 逐段读取并核对覆盖，不作为 Shell 路径；已丢弃内容不能靠读取不完整文件恢复。业务投影按实际游标和来源绑定续读，末页只证明所选投影取完，不消除遗漏或源 partial。详见 [有界读取](../../skills/et/references/bounded-reading.md#宿主大结果与业务分页分开处理)。本轮说明依据 CLI 与本机 Deep Agents 源码核对；真实目标宿主回传、Linux 容器和客户端验收仍需独立验证。

执行调用维护：业务脚本示例使用宿主的 `execute(command=...)`，执行前核对完整命令、stdin、路径及结果；这不改变 CLI 或协议，不代表真实宿主链路已经验收。


## 2026-11-10 描述与读取路径优化

本轮入口保留定位、自检、常用命令、partial、公式缓存与安全边界。CFB/NAME/DXF 等详细记录诊断移至 [高级路由](../../skills/et/references/advanced-spreadsheet-routing.md#默认读取诊断与容器恢复)；显示、行列尺寸和保存视图只在对应任务读取 [显示与保存视图](../../skills/et/references/advanced-spreadsheet-routing.md#显示与保存视图)。本轮未改变读取器策略或退出码。

当前变更基于 `65bff45`；本轮实际验证与未验证范围见 [维护记录](../maintenance/skill-review/optimization-451-20261110.md)。上文日期化记录继续代表各自历史基线。

## 2026-11-11 内容优先容错重构

本轮把读取器重构为统一的“内容优先容错”策略（Skill 版本 `20261112.0626.4896`），不再需要 strict/legacy 兼容开关：

- **容器**：头 CLSID、minor、保留字节、未引用分配、不可达目录项、非法流名与任意尾缀降级为 issue；用户流上限由 8 MiB 提高到 32 MiB；FAT/MiniFAT 链冲突、越界、加密仍拒绝。
- **BIFF8**：未知记录与 Continue 保留原始证据；非单元格元数据 fatal 改为 partial；结构化 Row/ColInfo 使用独立预算；单条坏单元格跳格并置 `omissions_affect_cell_values`；XF 索引无效回退样式 0；宏存储只读不加载；图表/宏/对话框子表跳过；缺 Date1904/WsBool/CodePage 容错；`0x00EC` 按声明长度拼接；诊断超限截断。实现拆分为 `wps_biff8_globals.py`、`wps_biff8_sheet.py`、`wps_biff8_cells.py`、`wps_biff8_result.py`、`wps_biff8_drawing.py`、`wps_biff8_retain.py`。
- **OOXML**：允许 `mc/xr/x14/x14ac` 外来属性与元素；未知工作簿/工作表关系忽略不读；外部目标不跟随；未知工作表元素 issue 后继续；诊断聚合；SST 200000、合并 65536、XML 预算提升；模板主类型接受；单格容错。值承载解析拆分到 `wps_ooxml_worksheet.py`。
- **输出**：完整 JSON 默认 64 MiB、`--max-json-bytes` 1–256 MiB、`--compact`、`--output <裸文件名>` + `et_output_manifest_v1`；`metadata` 不再全量序列化；读取视图默认字符预算 65536。

实测（由重构维护会话报告）：ET 全量 570 项 `test_*.py` 通过；4 份固定 ET/ETT 的 198 个冻结保存值通过（Schedule.ett 现在默认 partial，343 格/12 缓存/1 图表）；2 份真实 Excel-97 零尾 BIFF8 原件 partial 可读；5/5 真实 xlsx 资产 partial（420/26546/401035/68495/1399 格）；3/3 真实 ET 默认 `--summary` 可用。**未验证**：云端 Linux 容器、真实 WPS 原生 OOXML `.et`、Pylint；执行平台与解释器未在交接中逐项记录。维护记录见 [ET 验证方法](../maintenance/et/validation.md#内容优先容错重构验证) 与 [真实 ET/ETT 记录](../maintenance/et/et-real-validation.md#default-tolerance-acceptance)。

### 2026-11-12 公式字面量、XF 槽位与覆盖状态

修复三个已复现问题：BIFF8 PtgStr 字符串字面量现在有界转写为 Excel 公式文本，外层加双引号、内部 `"` 双写；malformed XF 记录保留不可用占位槽和 raw，后续 XF 索引不前移，引用坏槽的单元格保留值、标记 `xf_slot_invalid` 并按 General 回退；BIFF/OOXML 的缺失公式缓存与覆盖状态改为显式解析状态，不再从可能截断的诊断列表反推，因此 `issues_truncated=true` 时不会误报完整覆盖。新增四项回归（公式转义、XF 槽位、两种读取器截断下的覆盖率）。ET 607 项通过；check_skill/文档/运行包/维护探针/跨表 pipeline 通过；198 个冻结保存值、零尾 BIFF8 与 5 份真实 xlsx 保持既有结果。无真实 WPS 公式字符串/坏 XF 原件对照；Pylint 未执行。详见 [维护记录](../maintenance/et/coverage-escaping-xf-20261112.md)。

### 2026-11-12 批注与超链接读取

在既有容错读取上新增 BIFF8 内容兼容：已确认 note 链的批注文字/作者/单元格关联返回 `sheets[].comments`（`kind='biff8_note'`），HLink/HLinkTooltip 返回 `sheets[].hyperlinks`（ref、display、target、location、tooltip 等），目标只记录不解析、不跟随、不联网；OLE moniker 与无法安全继续的字段保留有界 raw。两者都不并入单元格值；原始 note 记录和 `note_drawings` 证据继续保留。新增 `wps_biff8_hyperlinks.py`（`scripts/`）并加入运行清单；相关参考、CLI/消费说明与版本同步。合成回归新增 8 项，ET 全量 603 项通过；4 份固定 ET/ETT 的 198 个冻结保存值、2 份零尾 BIFF8、check_skill/文档检查/运行包回归通过。仅合成批注/超链接，无真实 WPS 原件对照；OLE moniker 目标、客户端显示、Linux/Windows、真实宿主和 Pylint 未验证。详见 [维护记录](../maintenance/et/comments-hyperlinks-20261112.md)。

### 2026-11-12 规范扫描修复

read 协议改为按真实封装和 Base64 开销约束完整结果；超限及错误诊断异常返回结构化失败。同步流链降级边界、旧策略和资源限制提示，保留 run 自动精简契约；本次594项ET、177项跨表及独立包回归通过。详见 [规范修复记录](../maintenance/et/standards-fixes-20261112.md)。后续已明确Mixin计数器初始化契约，595项ET回归通过；Pylint全量113文件Error/Fatal均为0，仍有W/C/R诊断，未宣称全量合规；其他系统及真实宿主仍未验收。

### 2026-11-12 文本解码、覆盖与缓存契约修复

针对外部复核复现的问题修复三处读取正确性并统一文字预算：

- OOXML 保存文本按 `_xHHHH_` 单次解码，共享字符串、内联字符串、富文本和单元格文本值统一处理；`_x005F_` 保护的字面序列不再被误解，代理对合并，孤立代理项保留字面转义并附 issue。单元格 `text_encoding` 与工作簿 `shared_string_encoding` 保留原始编码证据；共享、内联、富文本和 `t="str"` 的保留文字统一按 Unicode 代码点计费，超限返回前缀并标记 `text_truncated`/`text_budget`，覆盖状态随不确定文字变为不完整。
- BIFF8 声明工作表偏移不匹配、偏移重叠或 BOF 无效时，不再返回“空骨架 + 完整覆盖”；每张表增加 `read_status`，结果增加 `sheet_coverage`，未读表显式设置 omissions 与覆盖不确定。
- 统计/预览消费端接受读取器已合法返回的空文本公式缓存 `unverified_empty_string`，同时保留其与 `missing`、错误缓存、未知编码的区别。

该轮新增 14 项回归（7 项 OOXML 文本、3 项跳表/缺 EOF 覆盖、1 项文字预算、1 项空缓存消费、1 项空缓存契约拒绝、1 项诊断截断保存值不变量），ET 全量 621 项通过；4 份固定 ET/ETT 的 198 个冻结保存值、2 份零尾 BIFF8、5 份真实 xlsx 保持既有结果；check_skill/文档检查/运行包/维护探针/跨表 pipeline 通过。独立生成器（XlsxWriter 3.2.9）样本复现了修复前的错误文本，修复后值正确。无真实 WPS 原生 OOXML `.et` 语义对照；云端 Linux、Windows、客户端视觉与 Pylint 未验证。详见 [维护记录](../maintenance/et/reading-correctness-20261112.md)。

### 2026-11-12 共享公式 cUse=0 兼容

Edge 扩样中的宁夏资金分配表包含两条 `ShrFmla` 声明 `cUse=0` 但实际有成员的 WPS 变体。修复按“异常字段保留、成员一致性与保存值覆盖分开”处理：其余结构检查通过时保留组定义、标 `use_count_unspecified`，成员按范围和共享标志关联，使用次数只作为 metadata-only 诊断；不把 0 当正常值。真实原件当前仍为 447 个保存单元格、211 个非空值、79 个公式缓存，值覆盖恢复完整，组语义/缓存新鲜度仍未认证。新增 3 项组回归，ET 全量 624 项通过；详见 [专项记录](../maintenance/et/shared-formula-zero-use-20261112.md)。

### 2026-11-12 元数据损坏与值覆盖分离

继续 cUse=0 的原则，把已知非值元数据损坏与保存单元格值覆盖分开：BIFF8 合并、公式组定义、条件格式/验证组、孤立规则、绘图外 Note、HLink/HLinkTooltip，以及 OOXML 合并数量上限，损坏时只保留 issue 和 partial，不再单独设置值遗漏，`cell_value_coverage` 可保持完整。仅 XF 索引越界时保留原值，不计作漏读。通过结构、身份及边界验证的绘图扩展、简单对象和批注链保留诊断，允许按保存值统计。未知 BIFF 记录、未核实的绘图或图表边界、跳过的值记录、跳表、缺 EOF 和文字截断仍标记覆盖风险。

新增 `test_et_metadata_value_coverage.py` 8 项回归；ET 全量 632 项通过。Edge 8 份公开 ET 重读保存格数全部匹配且 8/8 值覆盖完整，固定 4 份 ET/ETT 的 198 冻结值/33 缓存不变。无专门包含这些元数据损坏的真实 WPS 原件；`complete` 仅表示已读保存值未因元数据失败而缺失，不表示元数据语义已验证。详见 [维护记录](../maintenance/et/metadata-value-coverage-20261112.md)。

### 2026-11-12 展示预算拆分与 RString 读取

BIFF8 单元格值文字与展示文字改为独立预算：值上限 8Mi UTF-16 单位，自定义格式/批注/链接展示上限 2Mi，格式文本按 number-format id 去重；OOXML 自定义格式也使用独立展示预算并按 numFmtId 去重。展示超限只省略格式/链接/批注展示字段并附诊断，保存值继续返回；`output_text_budget` 明确两套预算。修复前 32,897 个 Number 共用 255 字符格式会耗尽值预算并 `resource_limit` 整本失败；修复后全部 32,897 格返回，`display_units=255`。OOXML 自定义格式也使用独立展示预算并按 numFmtId 去重。

新增 BIFF8 `RString (0x00D6)` 纯文字与有界 run 读取：run 尾部异常保留文字并作为 metadata-only 诊断；文字本体损坏才设置值遗漏。新增 11 项回归，ET 全量 643 项通过。详见 [维护记录](../maintenance/et/display-budget-rstring-20261112.md)。

2026-11-12 的历史归档回复约定记载了完整/精简回执只供内部核验，正文及链接目标均不得暴露归档路径或任务 ID；保留主文件真实引用与失败/部分结果说明。能力范围、CLI 与内部机器字段未改；本轮核验见 [归档展示复核](../maintenance/artifact-lifecycle/archive-reply-privacy-20261112.md)。

### 最终交付入口边界

显式最终导出优先直接调用 `execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/et_cli.py\" run ./input.et --output 读取结果.json --delivery")`（归档需 Python 3.10+）。`--delivery` 必须与 `--output` 同用，不接受概况/分页或自检；写后核对文件字节数和 SHA-256，再保护原件并归档。stdout 清单包含 `final_deliverables`、`output_written` 和 `delivery`；读取 partial/退出 3 保留，归档状态独立检查。缺失 questionId 或归档失败仍保留已写 JSON，不重跑读取覆盖文件，改用显式归档入口重试。未加 `--delivery` 的 `--output` 仅为内部交接文件，不能把它交给用户后省略归档。分析器 stdout 另存最终文件也须验收后显式归档。

## 公式缓存容错补充（2026-11-14）

完整的 22 字节 BIFF8 Formula 固定头已经包含独立保存的缓存。缺少表达式 token 时保留该缓存及后续 String 文本缓存，并报告 partial/公式表达式缺口，不再整格丢弃；固定头截断仍跳过受损记录，后续有效单元格继续读取。缓存可能过期，不能当作重新计算结果。

本轮 macOS / Python 3.12.12 验证：ET 653 项测试通过；4 份既有公开 ET/ETT 样本哈希与冻结预期核验通过，覆盖 198 个保存值、其中 33 个公式缓存。新增缺 token 场景为合成测试，不代表真实生产文件出现率或全格式/版本认证。

## 文本导出与 CJK 日期证据（2026-11-15）

`read_et.py` 新增自包含 `wps_text_tables.py` 分支，以内容而非后缀识别 UTF-8/带 BOM UTF-16 的 HTML table、SpreadsheetML 2003、矩形 CSV/TSV。
返回 `text_spreadsheet_readonly_v1`，区域分析接受该 schema；文本和编号不自动转数值，XML 明示 Number 保留 raw_value 与 Decimal，公式仅保留保存缓存。
HTML 跨行/跨列布局未重建时按源单元格顺序返回并标 partial，嵌套表格分表返回，不可把此时坐标当视觉布局：顶层、工作表及单元格显式标记坐标未验证，区域统计/预览拒绝消费，文本内容仍可读取。XML 合并布局同样处理。
CSV/TSV 至少两行两列且列数一致，歧义、未知编码及非表正文拒绝；不宣称支持 GB18030、所有网页表格或完整 SpreadsheetML。
输入限 8 MiB、100000 行/单元格、4 Mi 字符、256 表；XML 复用 DTD/实体及 Expat 安全校验，资源超限拒绝。无网络、宏、外链或公式执行。
CJK 内置格式 ID 27–36、50–58 新增 date_time_candidate 证据，保留原值及日期系统，不猜地区显示；明确格式字符串仍优先。
验收：macOS/Python 3.14，15 项新增合成文本/CJK测试、文本读取阶段全 ET 668 项测试通过；严格 Skill/项目文档/差异检查通过；按运行清单复制的只读独立包 smoke 通过并清理。Pylint 模块缺失，未执行且未安装；真实文件、Linux/DeepAgents 宿主与视觉效果未验证。

## OOXML 安全逐行解析（2026-11-15）

新增自包含 `wps_ooxml_stream.py`：先对完整工作表部件复用既有安全预检和累计 XML 预算，再逐行消费并释放行子树，保留元数据与现有输出协议。无新依赖、不放宽文件上限；共享字符串、部件字节及最终结果仍驻留。现有页大小/游标继续是全解析后的输出投影，不是随机访问或解析期分页。

macOS/Python 3.14 合成 2000×100 单元格基准：同一 5,965,605 字节 XML / 567,548 字节 ZIP，完整读取 200000 格，进程峰值 RSS 从 422.16 MiB 降至 340.31 MiB，单次耗时 1.920 秒至 1.844 秒；仅单次本机观察，不保证其他样本/平台的降幅。新增7项安全、元数据和分页回归，加2项读取/XML失败诊断契约回归；未进行真实用户文件、Linux或DeepAgents宿主验收。

## 2026-11-15 首轮集成验收

macOS / Python 3.14.10 / Expat 2.7.4：本 Skill 全量 677 项测试通过，无失败、无跳过；仓库集成 379 项通过，其中 1 项跳过为 TL-DOCX 独立读写所需 python-docx 1.2.0 缺失，与 ET/WPS 运行依赖无关。
全 12 个 Skill 严格结构检查、项目文档检查、git diff --check、ET/WPS 显式清单检查通过；只读独立安装自检与新增模块导入通过，测试临时副本已清理。
当前选路预期与静态加载快照在人工复核后刷新，新增 3 项 ET 文本导出/合并布局与 WPS 嵌套读取边界预期；历史快照未改。该结果不等于模型选择或宿主调用实测。
Pylint 模块缺失，未安装、未执行，不能宣称 Pylint Error 为零。未新增真实用户文档、Linux/DeepAgents 宿主或 Office/WPS 渲染验收；未提交或推送。

### Astra 复核坐标修正

SpreadsheetML 2003 的 Table TopCell/LeftCell 已作为坐标起点处理，Row/Cell Index 按该起点偏移并检查最终网格边界。HTML 提前 tfoot 或滞后 thead 的视觉行序尚未还原时，保留源序文字、标 partial 与 coordinates_verified=false，禁止按未验证坐标分析。新增 3 项测试方法覆盖 UTF-8/BOM UTF-16LE/BE、单轴/双轴/显式索引、非法和越界偏移及 HTML 行组顺序。

Astra 修正后最终验收：ET 全量 **680 项通过**，仓库集成 **379 项通过（1 项 TL-DOCX 缺 python-docx 1.2.0 跳过）**；本轮 ET 没有跳过。全 12 技能严格检查、项目文档与差异检查通过；集成内 ET/WPS 独立复制各 8 项通过。版本为 `20261115.2251.2082`，当前静态加载/选路快照已同步；依旧不代表真实模型、宿主或客户端验收。Pylint 未安装、未执行；未提交推送。

## SST 非规范头有限恢复与旧 BIFF 边界（2026-11-15）

只对 SST 的 XLUnicodeRichExtendedString 忽略规范指定的保留位，完整保留 fHighByte、fRichSt、fExtSt 及对应长度字段；cRun=0 时不猜格式、不吞后续字节。返回原 flags/索引/位置诊断及 partial。声明总引用数小于 unique 时不再按 total 截断，仍只解析非负 unique 指定的有界条目数；unique 超预算仍拒绝，负 unique 不扫描猜条目。压缩文字仍是 Unicode 低字节，与 CodePage 无关。

固定头跨记录、UTF-16 半单元、非法 Continue 编码、负 ExtRst 长度与字符截断仍不猜测恢复；保存完整前缀，受损条目后不扫描重新同步索引。公式 String 与普通 Label 不借用 SST 的富格式/注音标志规则。

BIFF5/7 尚未实现，继续明确拒绝，不仅放宽 BOF。已核对 Microsoft 旧版规范的 8 字节 BOF/0x0500；旧字节字符串、CodePage、BoundSheet、XF、Dimensions、公式及缓存等须另建版本化解析和独立验收，不可套用 BIFF8 Unicode。此轮只交付可验证 SST 部分，无真实旧 BIFF 或非规范 SST 文件验收，不接触私人样本。新增证据为明确合成的 `skills/et/scripts/test/test_wps_sst_noncanonical.py`。

规范依据：[MS-XLS XLUnicodeRichExtendedString](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/173d9f51-e5d3-43da-8de2-be7f22e119b9)、[SST](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/b6231b92-d32e-4626-badd-c3310a672bab)、[Microsoft Excel 97–2007 Binary Specification，BOF 页 43–44](https://download.microsoft.com/download/5/0/1/501ED102-E53F-4CE0-AA6B-B0F93629DDC6/Office/Excel97-2007BinaryFileFormat%28xls%29Specification.pdf)。仅开发查询，运行时不联网。

本轮 SST 验证：macOS / Python 3.14.10 / Expat 2.7.4，ET 全量 **691 项通过**（新增 11 项合成回归）；ET 严格结构及差异检查通过。仓库集成阶段性 **380 项总计，3 失败、1 跳过**：两项当前入口哈希快照待并发维护全部冻结后统一更新，一项并发 WPS 参考目录检查失败；其中 ET/WPS 独立复制各 8 项通过。此阶段结果不是仓库全通过，最终集成结果由统一验收另记。Pylint 未安装、未执行；未安装依赖、未重打 ZIP、未提交推送。未执行 Linux/Windows 或真实旧 BIFF/非规范 SST 验收。描述人工核对仍准确，保持原文；代码、入口、参考、README 与 docs 同步，历史验收基线保留。

## OOXML 解析期分页（2026-11-15）

独立 `et_parse_page.py` 提供 `et_parse_page_v1`：完整扫描校验、只留当前页格对象，重复格坐标索引仍完整；行/列继承样式自动回退全量解析并标记 `full_parse_fallback`，不宣称内存优化。顺序为存储顺序，游标绑定输入/选项/接口修订，与旧输出视图不兼容；新schema不交给原工作簿分析器。SST/行元数据等仍有界留存，不是恒定内存。详见 [运行契约](../../skills/et/references/bounded-reading.md) 与 [实测记录](../maintenance/et/parse-page-20261115.md)。

## 后续推进：BIFF5/7 独立核心已实现

后续新增独立旧版读取路径，替代上一阶段“BIFF5/7 未实现”的当前状态；历史阶段记录仍保留。返回 `biff5_readonly_v1`/`biff5_subset`，仅保存值核心，严格CodePage、不套BIFF8结构，partial和遗漏保留。ET read/metadata/区域预览与分析显式支持新schema；跨技能table-workflow通过公开能力协商支持新schema，要求XLSX提供方显式声明；默认拒绝partial，accept_partial不能绕过未知值遗漏及缺失/错误缓存，保存缓存仍须cached，不改schema绕过门禁。完整边界与实物/合成证据见 [BIFF5与SST维护记录](../maintenance/et/biff5-sst-20261115.md) 和 [运行参考](../../skills/et/references/biff5-readonly.md)。公开Excel95原件195格读取，25项显式跨格式保存值对照通过；两个年代测试表101同坐标有37差异，不宣称整表相同或完整旧格式验收。

BIFF5/7 记录流末尾无法组帧时，返回已读取的保存值及 `partial` 状态。结果保留 `biff5_unframed_tail` 诊断，并记录偏移、字节数和对保存值覆盖范围的未知影响。

## 2026-11-15 最终整合验收

四技能最终版本、完整套件、独立包、仓库回归和未验范围见 [统一验收记录](../maintenance/et/final-integration-20261115.md)。仓库集成390项总计，389通过、1项TL-DOCX缺依赖跳过；全仓聚合另有TL-DOCX导入受阻，不能宣称全仓全绿。

## 2026-11-16 声明编码与工作表 BOF 兼容

HTML 表格支持头部前 8192 字节、body/table 之前的显式 meta charset 或 http-equiv Content-Type 声明 GB18030、GBK、GB2312，严格解码且不以替代字符掩盖损坏。返回 encoding_source=html_meta_declaration、encoding_declaration_verified=false 及 html_declared_legacy_encoding/partial，表示按文件声明读取而非独立验证原始编码。注释、script 内容、正文和过晚声明不作编码依据；冲突/未知声明、重复属性、UTF-8 BOM 冲突和非法字节拒绝。无声明旧编码 HTML/CSV、旧编码 XML 不猜测；既有 UTF-8/BOM UTF-16 路线与入口不变。

BIFF5/7 globals 仍要求 8 字节、0x0500。工作表 BOF 可兼容同为 8 字节的 0x0600，依 globals 选择旧版结构，保留原始头和版本差异诊断；不放宽其它版本/类型/长度、CodePage、缓存或资源限制。依据为 [OpenOffice BOF 说明](https://www.openoffice.org/sc/excelfileformat.pdf#page=135)，不据此声称完整旧格式兼容。

本轮验证与未验证范围见 [专项记录](../maintenance/et/declared-encoding-bof-20261116.md)。

## 2026-11-16 默认内容读取

以下保留该轮历史基线；当前默认已改为 `et_content_page_v1`，完整 `et_content_v1` 用 `--all-content`，见后文“默认有界读取优化”。

常用 `read_et.py`/`et_cli.py run` 默认 `--profile content`：保留文字、类型化保存值、公式缓存风险、数字解释、合并、引用图表内容及诊断摘要/覆盖；省略内部结构、版式、富文本格式及非必要二进制证据。新 schema 为 `et_content_v1`，`source_schema_version` 和 `output_projection` 明示来源与遗漏，不得当原工作簿 schema。`--profile full` 是旧 CLI 与高级证据的迁移入口；Python API、公开 read/metadata、区域分析的原契约不变。文件清单也标记投影。

BIFF 内容路径在解析时免生成一般 opaque payload_hex，Font 暂保留给已有富文本校验；字节/记录预算、未知记录诊断和安全扫描不变。尚未完全跳过绘图/样式解码，OOXML/文本主要为输出减少，不声称全解析内存或运行时间已优化。图片及绘图文字不在内容覆盖保证内。具体实测与限制见 [内容读取验收](../maintenance/et/content-profile-20261116.md)。

## 2026-11-16 面向模型的可用内容与图表

当时默认 content 的投影 revision 2 去掉逐格样式/来源/偏移和重复 assessment，只保留类型化保存值、数值/日期含义、公式缓存风险、批注/链接、合并及必要定位。诊断以代码/次数和最多两处表格位置汇总；所有完整诊断与内部结构仍由 --profile full 显式获取，不静默改变程序 full 协议。

新增 OOXML 工作表引用链图表的标题、轴标题、系列名、分类和保存点；隐藏对象/孤立部件/外链不读，工作表隐藏状态保留。缺缓存/稀疏点不补值、不重算。BIFF图表、独立图表表、图片内文字、一般绘图文字和版式在该轮未覆盖。当前版本可另读受支持的文本框。常规内容含所有已读保存单元格，包括隐藏行/表，不冒充屏幕渲染。该轮旧摘要与单元格分页不附图表；当前默认内容页及 `--content-page` 可续读图表，完整内容使用 `--all-content`。

本轮证据与平台边界见 [内容与图表验收](../maintenance/et/visible-content-20261116.md)。

默认内容中的无公式纯 blank 格以 `stored_blank_cells.count/ranges` 无损合并坐标区间，保留已读显式空白与未读/缺失的区别；非空保存值、空文本、缺缓存公式和合并范围不改。不能把区间外未返回坐标推成空白；如需逐格原结构使用 full。

## 2026-11-16 默认有界读取优化

裸 `run` 首屏改为 `et_content_page_v1`，`--content-page` 显式续读/选表/调整页长及字符与字节预算。旧视图参数不带该开关仍保留 `wps_read_view_v1`；`--summary` 的存储格数计入压缩显式blank。完整内容用 `--all-content` 或 `--output`，full/Python/read/metadata不变。历史默认内容验收记录保留其当时基线，不作为本次分页验收结果。

默认页含全部表概况，所选内容按表序分页；单元格、blank区间、合并、批注/链接、图表标题/系列/分类/保存点可续读。图表片段以同表chart_index及语义path归属重组，空容器和稀疏点索引保留。source partial和缺口不由页面结束消除；隐藏表/行仍在保存内容中，不等同客户端视觉范围。单记录或共同诊断超预算明确失败，可提高预算或写完整文件，不静默裁值。

所有默认页仍完整解析输入，每页重扫，无跨调用缓存；此优化限制输出与模型首屏加载，不证明解析内存或耗时下降，不将概况/预览称为毫秒能力。运行参数、迁移和覆盖核对见 [有界输出](../../skills/et/references/bounded-reading.md#默认有界内容页)。实际平台、公开样本、性能和未验范围见 [默认有界读取验收](../maintenance/et/bounded-default-20261116.md)。

## 2026-11-16 连续执行与续读参数

默认内容页和分析/预览字节分页CLI新增continuation_entrypoint与next_arguments数组，在当前预算内返回完整续读参数，不含输入路径、不拼Shell，末页null。范围明确直接调用，不强制先概况后预览；确需选表/定表头时三步都读取同一原文件并核对source_sha256，不将投影传给分析。表头是物理行号/范围，不是数量。partial3可靠结果继续保留，宿主截断先恢复完整页；无持久化状态，不猜游标。

本轮独立于上轮首屏性能测量，真实公开CLI链路与未验边界见 [连续执行记录](../maintenance/et/read-chain-20261116.md)。

## 2026-11-27 提示与内容投影诊断降噪

在保持底层解析契约（`status=partial`/退出 3、`issues`、`cell_value_coverage`、`omissions_affect_cell_values`、`cache_status`、`--profile full` 与公开协议）不变的前提下，在 `et_content.py` 新增 `value_read_summary`（`cell_values_complete`、`metadata_only_partial`、`formula_cells`、`missing_formula_caches`、`error_formula_caches`、`chart_gaps`、`non_worksheet_sheets`），由 `et_content_page.py` 在首屏返回、续页省略；无公式单元格时将 `content_scope.formula_cache_freshness` 标为 `no_formula_cells`。同步调整 `SKILL.md` 与参考说明，避免值完整读出时向用户模板式回显内部解析术语，仅在存在真实影响结论的缺口或涉及公式缓存时按需提示。

## ET 与 XLSX 交接

同一安装根配对后，可按编号保留合法空白、按多键排序、组合汇总与明细，并通过 workflow 的 et_transfer 直接读取 ET 原件。跨表计算的完整 groups 结果可按摘要导入。仅确认无损的元数据提示允许业务完成，来源 partial 仍保留。临时交接使用创建前登记的清单，交付、归档与清理分别核验。
