# tll-xlsx：固定 openpyxl 3.0.7 的独立 XLSX Skill

配对安装时，兼容的旧版 XLS 可经 ET 直接复制、生成报表或回填 XLSX。完整扫描的 OOXML 选区内，公式核对允许 SUM 区间含空白格。并排预算表的分区建议仍需预览核实。合计列可沿用统一的常用数字格式。超出 15 位有效数字的统计原值默认写文本。

使用文件、工作表、行和列定位原值。金额单位没有依据时保留未知，计量单位以实际明细列为准。参见[单位和坐标核对](../maintenance/et/unit-review-20261217.md)。

统计筛选先确认原列类别，再指定指标。全局 where 的 `filter_check` 分别报告筛选前行数、各条件命中与未知行数、组合匹配结果。无匹配时保留 count 的零与金额的 null，暂停自动交接。相似词只供核对。分组笔数与金额应使用同一次 group_by 查询。详见[筛选和百例验收](../maintenance/et/filter-review-20261217.md)。

统计笔数时先确认一笔业务的必备字段，在查询的 `quality.required_fields` 声明。用 `compute --review` 查看 `detail_check` 中的明细候选、空行、缺字段、重复表头、疑似说明或汇总和未知行，按原表行号复核。独立已知笔数可用 `verification.detail_rows` 核对。未声明必备字段时不提供已确认的业务笔数。详见[明细口径和双端验证](../maintenance/et/business-detail-20261217.md)。

普通内容页中，formula_meta.check 给出独立十进制核对值，待核公式的 formula_meta.trust 标明等级及深度或原因，formula_levels 按表汇总。matched 表示核对相符，mismatch 表示缓存冲突，candidate 表示缺缓存候选。直接区域公式核对相符时用 verified_decimal 简写独立计算值。calculated 不替换 v。财务显示不替换保存值。没有核对证据时禁止推断。

查 OOXML 报表口径先用普通读取，按 next_arguments 续页。threaded_comment 按表、thread_part 和 number 关联回复，print_text 保留页眉页脚代码。图形表格、图表缓存及 pivot_table 仅供核对，统计只取已确认的工作表单元格，不刷新缓存。

普通内容页新增 [报表说明](../../skills/tll-xlsx/scripts/tabular_context.py) 与 [组合图形](../../skills/tll-xlsx/scripts/tabular_drawing.py)。单元格范围按批注坐标或对象范围相交过滤，按可见性筛选时仅保留可定位的可见批注，省略无法逐格判断的新结构说明。图形表格按行保留制表符及锚点，多层分类按保存顺序及点索引读取，不用缺失点补零。透视表返回位置、字段、筛选描述与缓存定义，结果值仍查原表。未知 WPS 工作表扩展保留未解释提示。详见[第三批验收](../maintenance/et/report-context-20261217.md)。

统计区域不明时用 `compute --probe` 配合 `--intent statistics` 查看候选及选择依据。合并冲突仍拒绝执行。用 `compute --review` 在 Top N 前查全部入选行的汇总标签，核对独立控制数、加总等式及主键。详见[跨列复核与盲测](../maintenance/et/summary-review-20261217.md)。见[选区和复核验收](../maintenance/et/selection-review-20261217.md)。

核实合并表头、金额单位、期间或编号，用 `compute --business 原件.xlsx --sheet 明细 --range A1:F20 --header-rows 2:3`，按 next_arguments 续查。按统计查询说明显式声明 amount、period 或 identifier。单位冲突、累计口径和编号归一化须复核，禁止自动交接。

查公式链或异常位置，按[统计查询说明](../../skills/tll-xlsx/references/compute-evidence.md)执行 `compute --trust 原件.xlsx --sheet 明细 --range A1:F20`。按 next_arguments 逐页续读并核对 sha256。统计默认用保存缓存，要求仅采纳核对相符的公式时设 `"formulas":"verified"`，明确授权推导才用 `"formulas":"recover_safe"`。缺失缓存的推导值必须复核，冲突和不支持的公式均不纳入这两种统计。

严格策略按当前工作表选区建立依赖链，最多 20 万个位置、256 列。页内 `intervals` 依次为列、等级、原因或等级、起止行。合并区域只显示锚点和末格。严格统计排除推断坐标，取值前检查 `inferred_coordinate`。分别核对 `workbook_status`、`selected_range_status`、`statistics_status` 和 `metric_integrity`。

compute 在 sources 的 types 中可声明 `{"统计期":{"type":"date","period_start":true},"净额":{"type":"decimal","allow_thousands":true,"allow_parentheses":true},"执行率":{"type":"decimal","allow_percent":true},"机构代码":"text"}`。按季分组使用 date_buckets 的 quarter。文本编号保留前导零，金额和比例按各自原单位统计。

OOXML 普通读取可在 formula_meta.group 查看共享公式的来源、范围或数组公式的起点。derived_text 仅为简单引用的推导，不能替代保存公式、缓存值或重算结果。流式读取仅保留组标记，不推导成员公式。默认包含隐藏数据。filter_info 记录已保存的筛选证据，不重新执行筛选，也不推断隐藏原因。

区域识别和批量统计可沿嵌套合并表头保留完整列路径。统计前核对候选表头、首条明细及汇总行。按可见范围读取时排除起始锚点落在隐藏行列的图形，文本框保留显式换行与制表符。

普通及流式内容页的 v 保留原数值和日期序列，fmt 是格式，display 可给出补零编号、带中文单位金额或年月标签。iso 保留序列对应的日期，pct 是百分比解释，leap 标记 Excel 虚构的 1900-02-29。不要对照显示值重复换算单位或替换原始统计值。

普通读取与统计预览对 OOXML 单元格文字执行单次转义解码，保留受保护的字面文本。compute --probe 可根据嵌套横向合并识别多层表头候选。核对完整列路径、首条明细和统计范围后再计算。

普通 read 及指定单表读取会自动尝试恢复，逐表标记 saved_values、gaps 或 unreadable。恢复只提供原始保存值，不能保证日期、格式、隐藏状态、附属对象和汇总完整。

OOXML 读取兼容性更新。普通读取与 compute --preview 区分注音和正文，布尔格支持 0、1、false、true 及其外侧 XML 空白。未知布尔值在选区预览中标记为 invalid_boolean，不推断为否。混排的普通文本和富文本片段按原始顺序拼接。openpyxl 所需的兼容处理只作用于内存中的读取副本。普通与流式内容页版本为 11，旧游标和缓存须重新开始。

计算结果用于自动填报前，须核对 `safe_for_automatic_handoff` 和 `review_required`。有待复核项时暂停自动填报，修正数据后重算。 机构归属缺失时分别报告已分配和未分配金额。

纯一对一金额对账可省略 aggregates，使用 --output-differences 生成完整差异清单，tll-xlsx 通过 --from-differences 新建复核工作簿。header_row_count 按选区首行计算表头行数。使用未核实公式缓存的统计不得自动填报。

批量计划支持最多 8 个文件独立统计。分笔核对需指定方向与流水键，可分页查看双方差异原行或导出复核清单。

多表计划复用同一文件快照和已校验结构。ledgers 中指定 keys 可逐笔核对复合业务键，分别报告金额抵消、单边缺失及重复键。条件核验支持单元格、日期序列及文本通配符。

同一文件多工作表可用 `compute --batch` 按表隔离失败，按 levels 核验分级小计，按 ledgers 比对总分账明细和。支持受限的 SUBTOTAL、SUMIF 和 SUMIFS 核验，业务条件需独立指定。

局部核验用 `compute --preview`，多表候选与中间汇总定位用 `compute --regions`，可用 `compute --batch 计划.json` 共用数据流核对同表最多八区、十六项指标的明细、小计和累计差额，并检查简单 SUM 对明细的引用范围。统计前可用 `compute --probe` 发现候选表头及业务范围，需复核表尾。大分组支持按日历月、季、年分区的同比及环比。大表支持按键关联大维表、一对一逐笔金额核对、SQLite 外部分组及带 SHA-256 的 JSONL 分页。可通过 tll-xlsx 的 --from-compute 从完整分页文件新建未缩放的汇总表。共享字符串按选区保留，精确去重超过内存阈值后写入任务内私有排序文件并归并。统计通过 `compute` 对完整选区分批聚合。超过 20 万格自动尝试流式路径，支持多行合并表头、指定列纵向文本继承、筛选、分组、全局或组内精确去重、计数、求和、均值和极值。OOXML 按声明的工作表解压并扫描到末尾，未选表不构成全簿完整性证明。结果在 Top N 之前核对物理行数、筛选去向、分组行数及金额与计数。详见[计算契约](../../skills/tll-xlsx/references/compute-batch.md)。

ET 与 XLSX 交接支持按键汇总、分区排名、关联维表和带单位的金额导出。ET 与原生 XLSX 使用同一指标质量判断。原生 compute 按表和选区核对地址、重复值、共享字符串及缓存，隔离未使用的工作表和附属对象，普通范围读取可退回仅恢复保存值的部分结果。支持显式中文金额、期间、编号转换、可见行、合并文本、汇总行策略和选区内有限重算。详见[业务统计与恢复](../../skills/tll-xlsx/references/compute-query.md)。原件编辑不使用恢复结果。共享计算先核对关联前后行数、分组成员数和求和指标，再执行排序与 Top N。XLSX 可消费完整 groups、keyed 及显式选择的透视矩阵。单键结果支持受控回填。详见[报表交接](../../skills/tll-xlsx/references/et-and-tabular.md)。

本页记录唯一 XLSX Skill `tll-xlsx` 的源码、依赖和验收方式。Skill 版本 `20261219.1222.4390`。主入口为 [SKILL.md](../../skills/tll-xlsx/SKILL.md)，直接依赖见 [requirements.txt](../../skills/tll-xlsx/requirements.txt)，运行配置见 [xlsx_runtime_profile.py](../../skills/tll-xlsx/scripts/xlsx_runtime_profile.py)。

本 Skill 的 `run_xlsx_task.py compute` 使用类型化谓词和日期序列边界。自检要求 `openpyxl==3.0.7`。类型转换失败时报告有界物理格址，显式授权的清洗按来源计数。参见 [查询契约](../../skills/tll-xlsx/references/compute-query.md)。

批量摘要逐文件报告读取结果。工作簿部件或样式索引异常时，该文件标记为失败，其余文件继续处理。流式读取在分页结束或异常退出时释放行迭代器、工作簿和输入流。多指标统计在各自的 Decimal 精度上下文内运算，分别保留样本量、舍入和分母判断。

处理已有 Excel 默认以原件或指定目标模板为底稿，即使用户说“生成新文件”也走副本编辑。改值、补列、续改、重算和模板填报共用发布前格式检查，核对原工作表布局、行列属性、样式定义及逐格样式。排序和筛选按原行号追踪样式。检查失败时停止发布。单独的新报表使用新布局，不能代替原表副本。只读行 JSON 不含完整格式。

筛选、去重、删除指定行和按条件分别另存用 `--rows 原表.xlsx --output 明细.xlsx`。缩减行数限安全的平面明细，保留其他工作表，不能用作隐私脱敏。详见[格式保护和行操作](../../skills/tll-xlsx/references/write-and-edit.md#发布前内容校验)。

已有 XLSX 可用 `run_xlsx_task.py --ai-notice --sort 原表.xlsx --output 排序.xlsx` 按表头或列字母稳定排序，保留整行样式及行高。排序前后重算支持的公式，发布前按来源行核验。合并明细、隐藏行或不能安全重算时停止。参考[排序计划和保护范围](../../skills/tll-xlsx/references/write-and-edit.md#已有-xlsx-整行排序)。

模板填报使用同一 `--apply-plan` 入口。默认交付 XLSX，只有传入 `--audit AUDIT.json` 时才额外交付审计文件。参见 [计划契约](../../skills/tll-xlsx/references/plan-contract.md)。

ET 按键回填默认拒绝缺失源值；业务明确允许时可选择跳过或仅保留原本为空的目标格。模板填报中经接受且确认值完整的非单元格元数据缺口保留 partial 告警，核验、归档和清理成功后单独报告交付完成。

提供工作簿概况、区域预览和创建诊断。主入口包含使用预置解释器的双表创建示例。 [常用入口](../../skills/tll-xlsx/SKILL.md)

受控运行器的 XLSX/XLSM 交付及标准 CLI 的原生写命令均须选择声明位置。`--ai-notice` 可在可见说明工作表写入声明。只建指定工作表或使用固定模板时，声明落在原表的可见空格。此时可以通过 `--ai-notice-cell` 指定已预留的单元格，声明与工作簿一起验收和归档。

新建、独立导出、模板填报及指定新名的编辑只使用所填的裸文件名。工作区同名时停止并保留已有文件。只有归属和摘要核验通过的同轮同名编辑或计算才原地更新主文件并同步归档。普通同名编辑遇到上一轮交接件或上传原件时，先保留原件并派生本轮修订名。仅归档有异内容同名件时，保留主文件和旧归档，按 `archive_conflict` 报告。

**同轮续改同一份成果。** 同一条用户消息内继续编辑同一份交付工作簿时，沿用当前 `questionId`，默认更新 `./` 顶层的最新工作稿及其同名归档。首笔创建或编辑发布后，逐文件取最后一次写入回执的实际 `output` 和原始发布 `sha256`。回执显示 `same_turn_edit_ready=true` 时，用 `run_xlsx_task.py --continue-edit "实际文件名" "上次发布摘要"`，沿用声明选项，从 stdin 提交补丁。适合一起交付的修改合并到同一次写入。同轮另存仅用于独立成果或用户明确要求的副本，使用未占用的裸文件名。

`same_turn_edit_ready=true` 确认本轮台账归属，具体操作仍须符合 XLSX 编辑范围。字段缺失、为 `false`、摘要不符或续改失败时，暂停续改并核对最新回执及工作稿。跨轮首次编辑以 `./` 顶层交接件为输入，保留原件并生成本轮修订副本。

最新工作稿已发布但归档失败时，明确告知归档未完成，并按原回执的 `output` 与 `sha256` 单独补归档；重试使用当前消息的 `questionId`，不回填旧轮。`cleanup_complete=false` 时只处理本轮明确归属的残留，不重做生成。

直接累计支持从单张 ET 按编号汇总一列增量并加到原模板余额，须显式使用 `group_sum` 和 `add_values`。单项求和换算可按来源列名或投影列名指定，始终校验原表头单位。多指标统计走 ET compute 交接。

直接交接只检查同一受信任只读安装根的直属项（上限 256）。通过稳定能力声明发现唯一 ET 提供方，拒绝冲突和不兼容声明。旧版无声明只兼容原名 et。公开名称取自实际入口，内部缓存协议不改。


## ET 统计范围与结果交接

ET compute 对事实表按原始行号和已编译筛选条件核验各指标。全局与指标条件无法确认时保留风险，透视轴另行判断。物理行数、业务键完整行数、必填项质量分别报告。显式选列可隔离无关错误值，计算文件按摘要和完整性证据交接。复杂筛选优先用 compute。参见[大文件按需读取与流式统计设计](../maintenance/et/streaming-design-20261216.md)。

## ET 保存值与图形说明的交接

ET 与 XLSX 配对支持按原件核实范围。对 BIFF8/OOXML 原件，`--et-plan` 显式选列或汇总须核验完整首行表头、明细行范围、筛选、关联键、维表取值、分组和指标。按表头精确匹配。仅在未选列有值的行或无法排除漏行时拒绝。直接回填 `--from-et-edit` 核验键和映射列。通用模板计划核验声明矩形，`et_sum_fill_v1` 使用首行表头和明确物理列时可核验键与指标。核对 `et_transfer.verified_regions` 或计划回执 `verified_regions`，并说明原件仍有缺口。整本复制、隐式全列和旧版提供方仍需完整值覆盖。禁止用元数据确认选项绕过值缺失、隐藏内容、缓存或截断检查。

ET 内容页独立返回 `text_box`，统计读取保存值。缺口索引按表、原因、列合并，最多 65,536 段，超限保护受影响整表。恢复报告提供中文提示，保留原始风险。配对接口为可选的 `ET_SELECTION_VERSION=1`，原完整交接接口继续有效。见[第二阶段读取与交接验收](../maintenance/et/recovery-handoff-20261216.md)。

## 创建、编辑和模板回填的内容检查

正式写入在候选工作簿序列化后、提交工作区或替换同轮归档前，重新解析并检查目标工作表的业务值、公式与非目标区域。ET 原件默认首行表头，派生计划固定一行表头。普通表自动识别多列文本表头及其前置单行标题。单列、无表头或复杂标题需要明确给出表头范围。按列回填只统计映射格，模板已有编号不算填入的值。

`--require-data`、`--header-rows`、`--min-data-rows` 可用于创建、编辑、续改、ET 计划和模板填报。空补丁拒绝。仅用户明确允许空模板或零行结果时使用 `--allow-empty-data`，明确授权清除已有值时使用 `--allow-clear`。核对 `content_summary`、目标值和交付回执，行数不能证明业务选择正确。详见[写入契约](../../skills/tll-xlsx/references/write-and-edit.md)。

## ET 原件转写及批量交付

仅在同一受信任、只读的安装根目录下配对安装 `et` 和 `tll-xlsx`，任务目录与两者分离。调用 `--from-et`、`--from-et-edit` 或 `--et-plan` 时，以运行器所属安装根定位 et 的公开 `read_et.py`，校验 v1 接口并直接读取原件。无需环境变量、临时文件或子进程。旧的提取 JSON 新建入口已移除，计划接口升至 v2，调用方改传原件，可选摘要对应原件。单表按编号直接填报和表头模板续填见[编辑映射](../../skills/tll-xlsx/references/et-and-tabular.md)。用 `--from-et-edit` 配合 `--edit` 或 `--continue-edit`，核对匹配数、未命中数、非空写入和归档。复杂多源模板填报和分析仍支持完整提取 JSON。

- 工作表保存值复制支持常用补零、百分比、固定小数、千分位及日期时间掩码。检查 `unsupported_formats`，复杂格式不保证显示等价。明细任务使用 `--require-data` 或指定标题行和最低数据行数。
- [计划示例](../../skills/tll-xlsx/references/et-and-tabular.md) 支持一次读取、指定列、类型匹配的多条件筛选、十进制求和与分组，按文件逐一核验。上限 12 份输出、64 KiB 计划、16 MiB 提取 JSON、20 万单元格。方案减少模型数据转写，不提供超限流式解析。
- 单个归档冲突不会覆盖旧归档或阻止后续项。检查每份文件和最终计数。已有归档冲突保留双方，缺少路由先恢复宿主配置，文件身份变化需重新核对，禁止重跑已成功创建的文件。

## 适用范围与公开接口

编辑后直接调用 `Workbook.save()` 会在写入前停止。正式修改使用受控运行器。协议调用方执行 `patch` 或重算已打开的工作簿后，`publish` 必须指定声明位置，写出副本并核验后自动归档。归档成功无需重复交付，失败时使用原回执单独补归档。正式运行器默认严格交付，写出成功但交付未完成时退出 4，核对 `recovery_action` 后只处理未完成事项。原有非 ET 调用可显式选择 `--legacy-exit`。默认协议 v3 新建时同样要求声明并自动归档。仅显式选择 v2 的未编辑发布保留两步交付。详见 [编辑发布与兼容策略](../../skills/tll-xlsx/references/cli-contract.md#版本与兼容策略)。

- 支持 XLSX/XLSM 的读取、创建、受控编辑与交付，以及 CSV/TSV 数据交换。可直接读取单个工作簿、分组汇总或新建汇总表。运行时使用本包声明的组件版本。
- 公开能力接口使用 `psl_capabilities_v1` 与 `interface_version=2`，以 `skill: "tll-xlsx"` 标识自身。内容分页使用 `tl_xlsx_content_page_v1`。公式审计回报缺缓存总数、有界的工作表与单元格坐标及省略数。
- 普通内容和 `--legacy-view` 的 CLI 分页默认预算均为 32 KiB。`--cache`、`release-cache`、`--profile full` 与 `--all-content` 按各入口契约使用。归档回执和清理状态按实际结果处理，面向用户的输出不得包含归档目录、任务 ID 或原始日志。用户回复以纯文本列出已核验的实际裸文件名，并按实际状态提示归档。生成路径、归档路径、任务 ID、原始回执和日志留给模型核验或恢复。
- `pandas-profile` 复用空白行并交由 `pandas==2.3.3` 推断类型、计算分位数、缺失值与重复行。选定工作表合计最多允许展开 100 万个位置，空位置计入预算。全簿校验仍限制最多 20 万个物理存储单元格。
- 流式回读和普通回读使用同一累计时长格式解释。数组公式保留公式文本，已保存的缓存标为 `unverified`，缺少缓存标为 `missing`。旧流式游标须从首屏开始。
- 定向读取的 `--range` 须搭配 `--sheet`。快捷创建接受与 `sheets` 同级的可选 `appearance`。默认布局可自动识别或逐表指定标题、表头及无表头，`readable` 预设可配置冻结窗格、分组底色及表头合并。组合任务可为明确要求的目标格指定显示格式，并在精简回执读到逐件归档核验及清理状态。
- 工作表名不符时回报有限数量的真实标签。快捷创建可在默认报表上对单表指定 `column_widths`。按需使用只读 `check-layout` 核对合并、网格、折行、纸型和页向，并核对同一产物的 SHA-256。 [版式说明](../../skills/tll-xlsx/references/appearance-and-formats.md)
- `edit --preserve-caches` 可只修改普通格并保留公式缓存，共享公式保护后的 `partial` 写入使用精简回执。数据验证以工作表原始 XML 为准。 [写入与编辑契约](../../skills/tll-xlsx/references/write-and-edit.md)

详细参数和参考内容随安装包提供，可从运行时根目录查看 [CLI 协议契约](../../skills/tll-xlsx/references/cli-contract.md)、[有界读取](../../skills/tll-xlsx/references/bounded-reading.md) 及其他参考。公开 CLI 来源为 [xlsx_cli.py](../../skills/tll-xlsx/scripts/xlsx_cli.py)，画像入口为 [tl_pandas_tabular.py](../../skills/tll-xlsx/scripts/tl_pandas_tabular.py)，交付收尾实现为 [run_xlsx_task.py](../../skills/tll-xlsx/scripts/run_xlsx_task.py)。

## 运行依赖与安装

- 目标解释器为 Python 3.10 或更新版本，Expat 至少 2.6.0。
- 直接依赖固定为 `openpyxl==3.0.7` 和 `pandas==2.3.3`。仅 `pandas-profile` 加载 pandas。传递依赖包括 `et-xmlfile`、`numpy`、`python-dateutil`、`pytz` 和 `tzdata`，由部署环境解析。
- 部署方需将依赖预装到运行时解释器 `<skill-root>/scripts/.venv/bin/python` 可见的环境。业务命令保留 `-I -B`，不要加 `-S`；Skill 不会安装或回退依赖。
- 安装时将 ZIP 内的 `tll-xlsx/` 目录作为独立 Skill 安装。安装目录、缓存和业务工作目录相互隔离；运行所需的资源均由安装包提供。

## 源码与构建

`skills/tll-xlsx/` 包含完整的 Skill 入口、运行脚本、参考、静态资源和直接依赖。[运行清单](../../packaging/runtime-manifests/tll-xlsx.json) 以平铺的显式文件列表从该目录发布运行内容，排除 `scripts/test/` 与缓存，不使用 `shared_runtime`，也不装配其他 Skill 的源码。运行包不包含仓库测试和缓存。

从仓库根目录构建：

~~~console
python3 -I -S -B tools/package_skills.py tll-xlsx
~~~

默认新建 `dist/runtime/tll-xlsx-runtime-<version>.zip`；版本取自 Skill 入口。目标已存在时构建器拒绝覆盖。安装或验收前完整解压 ZIP 顶层目录。打包器会检查 CRC、成员清单和源码快照字节一致性；这不替代运行行为验收。

## 验收

完整源码目录与解压后的独立运行目录都可执行严格结构检查。源码检查从仓库根目录运行：

~~~console
python3 -I -S -B skills/skill-development-standards/scripts/check_skill.py skills/tll-xlsx --strict
~~~

构建后核对 ZIP 清单、CRC、源码快照和排除项。解压到独立目录后再次运行严格检查，并在独立安装环境运行入口自检，要求返回码为 0 且 `status=ready`：

~~~console
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/xlsx_cli.py" run check
~~~

源码回归使用已配置 `openpyxl==3.0.7`、`pandas==2.3.3` 的 Python 3.12 项目组。运行包验收可将 `TLL_XLSX_TEST_PYTHON` 设为另行安装这两个精确版本的解释器绝对路径：

~~~console
uv run --locked --group tll-xlsx --python 3.12 python -I -B tools/run_skill_tests.py skills/tll-xlsx/scripts/test
TLL_XLSX_TEST_PYTHON="<absolute-path-to-tll-python>" uv run --locked --group tll-xlsx --python 3.12 python -I -B tools/run_skill_tests.py tests -p test_skill_runtime_packages.py
~~~

测试覆盖应分别记录源码回归、精确依赖自检、独立安装、只读安装与无相邻目录依赖；没有运行的项目标记为未验证。严格检查通过仅说明结构规则满足，不等于所有业务流程已通过。

验收脚本在独立任务目录调用已安装 Skill。若需要留存首次执行证据，用仓库的捕获工具包住当次真实命令。工具继承当前工作目录和 stdin，只保存本轮 stdout、stderr、命令与退出码到任务目录之外、预先确认的私有证据目录。复核直接使用该记录。 [首次调用取证工具](../../tools/capture_skill_call.py)

```console
python -I -S -B "<repo-root>/tools/capture_skill_call.py" "<evidence-dir>" -- "<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/xlsx_cli.py" run read 结果.xlsx --sheet 清单 --range A1:D8
```

## 20261201.2032.1485 版实测

- macOS arm64、Python 3.12.12、Expat 2.6.3。两版独立包使用 Drive v5 同一批 24 个原始工作簿。各有 23 份完整通过。DOJ 文件的 269 个兼容分支形状被识别为隐藏，仍记录部分结果。FIU 的 14 个 `#N/A` 保留为图表错误点。比对原始工作表 XML 后，兼容版的 30 个 `allow_blank` 错误全部纠正。两版 24 份首屏采样一致。
- DOJ 说明页换标题时，`edit --preserve-caches` 保留全部 826 个公式节点及其保存值。ZIP 内仅目标工作表部件发生变化。LibreOffice 将原表和修订表均渲染为 144 页，逐页像素比较仅第一页变化。另测 `--allow-shared-formulas`，两版均退出 3，默认回执为 722 字符并报告归档核验与清理。
- openEuler 25.09 aarch64、Python 3.11.13、Expat 2.7.1。`tll-xlsx` 独立包使用 openpyxl 3.0.7 和 pandas 2.3.3 通过缓存保留编辑、退出 3 的精简回执、原始数据验证与两个图表样本回读。本地模拟归档摘要与主文件一致。
- macOS 共享源码回归 522 项全过，独立包回归 28 项通过，1 项 TL-PDF 依赖检查跳过。归档验证使用本地模拟参数。
- GPT-6 Luna 从两版入口完成预算表局部编辑和采购清单重算。预算表两版各保留 826 个公式和缓存。采购清单两版修订后均得到 5,196 和 10,578，审计零错误。同轮四个场景有三个首次业务写入通过，标准版预算表首个请求因 JSON 语法错误在写盘前被拒绝，修正后写入成功。标准版采购清单首次审计提交了两个文件名，改为逐份审计后通过，共 8 次调用，高于该场景的 6 次预算。

## 20261201.1910.2127 版实测

- macOS arm64、Python 3.12.12、Expat 2.6.3。`tl-xlsx` 和 `tll-xlsx` 在独立运行包中分别用 openpyxl 3.1.5 和 3.0.7 执行同一份双工作表样例。两版各记录 7 次真实命令的首次输出和退出码。核对了根据错误回执中的“进度”重试、默认和自定义列宽、版式核验通过及错误页向失败，以及模拟 `questionId` 下的文件归档摘要和临时清理回执。
- LibreOffice 在 macOS 导出默认列宽和加宽样表，逐页检查图像。两份均为单页 A4 横向，淡蓝多级表头、黑色细网格和两行说明完整显示。加宽样表占用更多横向空间。
- openEuler 25.09 aarch64、Python 3.11.13、Expat 2.7.1。`tll-xlsx` 独立包使用 openpyxl 3.0.7 和 pandas 2.3.3，复跑自定义列宽创建、模拟归档与清理、版式核验和错表名提示。首调用取证记录 3 次调用，验收退出码为 0。
- 共享源码回归 510 项全部通过，独立包回归 29 项中 28 项通过，1 项 TL-PDF 依赖检查跳过。真实模型选路、宿主云空间和 Excel 客户端显示未在本轮验收。

## 20261201.1826.3231 版实测

- macOS arm64、Python 3.12.12、Expat 2.6.3。GPT-6 Luna / low 从独立安装读取新版入口，整簿画像和制表各一次成功。流式范围读取传了 `--sheet`，首次将“进度表”误作精确标签，读取概况后用“进度”成功。回读核对 36 小时、数组公式无缓存、稀疏表及三种百分比格式。LibreOffice 核验 A4 横向、淡蓝多级表头、黑色完整网格、跨列标题和两行长说明。
- `table-workflow` 20261201.1823.2541 联合兼容版用同一模型配置实跑，首次试算及发布成功。带 `0.00` 的六个目标格固定显示两位小数。简洁回执逐件显示 `archive_verified=true`，批次显示 `cleanup_complete=true`。三件样表交付的本地模拟归档副本与主文件及回执摘要一致。
- openEuler 25.09 aarch64、Python 3.11.13、Expat 2.7.1，使用兼容版独立包和固定三方依赖复跑原始快捷创建请求、默认报告版式及模拟归档与清理。工作流组合及 LibreOffice 验收在 macOS 完成。

## 20261201.1759.0202 版实测

- macOS arm64、Python 3.12.12、Expat 2.6.3。在两套独立解释器和解压的运行包中，同一合成工作簿的普通读取与流式读取均保留 `36:00:00`、数组公式文本，以及缺失和已保存的公式缓存状态。既有的两表公开资料样表中，两版的流式概况、预览和四页内容一致。
- 200,005 个展开位置的稀疏样本在两版均返回 40,000 行 × 5 列，列类型、缺失、重复与数值统计一致。兼容版按预算拒绝 1,000,005 个展开位置，以及多表合计超限。
- 使用独立安装的 `table-workflow` 显式选用 `tll-xlsx`，通过模板填报、源文件摘要校验、输出回读及模拟归档文件比对。无部署解释器时自检明确失败。严格结构检查对解压后的完整运行包执行，因为兼容版源码目录通过清单在构建时组装共享文件。
- openEuler 25.09 aarch64、Python 3.11.13、Expat 2.7.1。独立兼容包用 `openpyxl==3.0.7` 和 `pandas==2.3.3` 通过环境自检。合成样本的流式时长和数组公式、40,000 行 × 5 列稀疏画像均通过。组合工作流本轮在 macOS 验证。

## 上一版实测（20261201.1733.3129）

- macOS arm64、Python 3.12.12、Expat 2.6.3。只读独立包对照通过创建、图表、命名区域、普通回读、`pandas-profile`、受控编辑及模拟归档。仓库已有的两表合成样本在原版和兼容版中的两页回读、概况、预览与画像结果完全一致。样本来源和摘要见 [样表记录](../maintenance/tl-xlsx/write-visual-20261130.md)。
- openEuler arm64、Python 3.11.13、Expat 2.7.1。用于交付的独立包以固定依赖完成写入自检、创建含原生图表的工作簿、回读与画像、编辑和复核。本地模拟归档摘要与主文件一致，临时文件清理通过。
- 本次核验覆盖上述环境和样本。真实云空间、模型自动选路和桌面视觉效果未在本次验收中测量。

## 项目来源

`tll-xlsx` 的当前工作簿代码由 `skills/tll-xlsx/` 自身维护，运行清单不从其他 Skill 选取源码。随包 [生命周期来源记录](../../skills/tll-xlsx/references/lifecycle-upstream.json) 只记录生命周期基础运行时的来源。`docs/maintenance/tl-xlsx/` 保留为历史档案，其中的历史测试数量、名称、日期、平台和结果保持原样，不代表当前源码基线。

同轮继续修改同一份交付工作簿时，默认用 `run_xlsx_task.py --continue-edit 文件名 上次发布摘要`。文件名取最后一次写入回执的 `output`，摘要取其原始 `sha256`，沿用声明选项并从 stdin 提交补丁。确认 `same_turn_edit_ready=true` 后才续改，归属或摘要不符时暂停。

首次编辑附件或上一轮交接件可用 `run_xlsx_task.py --edit 原件.xlsx --output 修订件.xlsx`，从标准输入提交补丁并选择声明位置。目标须为未占用的裸文件名，冲突时保留原件和已有交付。

正式原生新建、编辑和同名续改均须选择外层声明参数。普通模式复用唯一可见的完整声明，显式改位置或原有多处声明时保留原文件并停止。

## ET 连续填报与初稿验收

本轮附件名由宿主清单确认。明确先存表头再填明细时使用 `--header-draft --create`，随后使用 `--from-et-edit 来源.et --continue-edit 文件.xlsx 上次发布摘要` 和 fill_rows 映射。只交付空模板仍用 `--allow-empty-data`。普通补丁误传映射返回 `et_edit_source_required`，错误套用任务封装返回 `edit_patch_required`，均不写入。归档和 delivery_complete 描述单次保存。初稿的 requires_continuation 为真且 task_complete 为假，后续以最终回执、预期行数和匹配数验收。

## ET 与 XLSX 交接

同一安装根配对后，可按编号保留合法空白、按多键排序、组合汇总与明细，并通过 workflow 的 et_transfer 直接读取 ET 原件。跨表计算的完整 groups 结果可按摘要导入。仅确认无损的元数据提示允许业务完成，来源 partial 仍保留。临时交接使用创建前登记的清单，交付、归档与清理分别核验。
