# 概况与有界输出

## 多文件比对（按需）

用户说“比较这两个文件”“这几份有什么不同”“核对是否一致”时，按本轮可核实附件或明确点名确定对象；对象或必要口径有歧义才问。先列要比较的指标/条款，已知位置就直达，未知才看概况/索引。比较两份或更多文件时，即按整轮累计控制读取：仅位置未知时才用本格式支持的概况、预览或索引定位；位置明确则直接取证，只补查缺口。入口支持字节预算时，可显式传 `--max-output-bytes 16384`；先缩范围，确实放不下完整证据才单独调高。证据齐即停，不默认翻完整份；不改本技能默认预算。

每份只需表名时用 `--summary`；已知范围就用 `--content-page --sheet=表名 --range A1:H20`，双预算先用 8192–16384。按可核实的业务键对齐，不以行号匹配重排数据；保留表名、格址、原值、期间和单位，区分空白、零和缺失的公式保存值。

**根据 ET 数据新建 XLSX**　按描述选择支持 ET 直接交接和正式归档的 XLSX 入口，公开名称可变。　读取双方真实入口并核对配对安装。完成 ET 只读自检和 XLSX 的 `xlsx_cli.py run check --write`。直接用 XLSX 交付入口的 `--from-et 原件.et 清单.xlsx` 复制，筛选、指定列、求和或多文件使用 `--et-plan 原件.et`。新建只接收 ET/ETT 原件。提供方缺失或不兼容时停止，禁止回退到提取 JSON 或手工转写。

混合格式比对或跨格式填报按两类路径执行：① **纯 ET/ETT 多文件只读比对与分析**直接在 本入口内完成，按同一指标、单位、期间和口径对齐证据（若有非 ET 文件未读，注明未覆盖范围）；② 单个 ET/ETT 按唯一编号回填 XLSX 或补齐表头模板时，核对双方配对安装、自检及 XLSX 交付入口的能力 `from_et_edit=1`，用其 `run_xlsx_task.py --from-et-edit 来源.et` 直接交接，映射按 XLSX 交付入口填写，无需临时 JSON。复杂多源模板填报时，先用 `et_cli.py run <文件.et> --profile full --output <临时裸文件名.json>`（不加 `--delivery`，不用分页视图 `et_content_page_v1`）导出完整只读 JSON 交由 XLSX 交付入口 消费，并在任务结束后按临时文件规则清理该 JSON。

## 目录

- 默认有界内容页
- 原概况与单元格视图
- 完整 JSON 的预算、精简与文件输出
- 宿主大结果与业务分页分开处理
- 任务分流与累计成本
- 游标投影版本
- 可选 UTF-8 字节预算
- 可选 OOXML 解析期分页（独立接口）

## 默认有界内容页


普通内容页中，formula_meta.check 给出独立十进制核对值，普通读取不重算工作簿，待核公式的 formula_meta.trust 标明等级及深度或原因，formula_levels 按表汇总。matched 表示核对相符，mismatch 表示缓存冲突，candidate 表示缺缓存候选。calculated 不替换 v。财务显示不替换保存值。没有核对证据时禁止推断。

查公式链或异常位置，用下方统计入口的 `compute --trust 原件.et --sheet 明细 --range A1:F20`。按 next_arguments 逐页续读并核对 sha256。统计默认用保存缓存，要求仅采纳核对相符的公式时设 `"formulas":"verified"`，明确授权推导才用 `"formulas":"recover_safe"`。缺失缓存的推导值必须复核，冲突和不支持的公式均不纳入这两种统计。

compute 在 sources 的 types 中可声明 `{"统计期":{"type":"date","period_start":true},"净额":{"type":"decimal","allow_thousands":true,"allow_parentheses":true},"执行率":{"type":"decimal","allow_percent":true},"机构代码":"text"}`。按季分组使用 date_buckets 的 quarter。文本编号保留前导零，金额和比例按各自原单位统计。

OOXML 普通读取可在 formula_meta.group 查看共享公式的来源、范围或数组公式的起点。derived_text 仅为简单引用的推导，不能替代保存公式、缓存值或重算结果。有隐藏行列时不推导。默认包含隐藏数据。filter_info 记录已保存的筛选证据，不重新执行筛选，也不推断隐藏原因。

区域识别和批量统计可沿嵌套合并表头保留完整列路径。统计前核对候选表头、首条明细及汇总行。BIFF5 明确声明代码页 54936 时按 GB18030 严格解码。BIFF8 普通共享字符串损坏时，只有边界明确才保留后续索引。

普通读取将支持的数字格式解释放在 ni 中。v 保留保存值，ni.iv 给出解释值，ni.dt 在显示有差异时给出显示文本。年月格式如 yyyy年m月 仅显示年月，保留序列对应的实际日期。明确的带前缀补零编号如 "京-"0000 可显示为京-0042。旧缓存和游标请从首页重新读取。

普通读取与统计预览对 OOXML 单元格文字执行单次转义解码，保留受保护的字面文本。compute --probe 可根据嵌套横向合并识别多层表头候选。核对完整列路径、首条明细和统计范围后再计算。

裸 `et_cli.py run input.et` 或 `read_et.py input.et` 默认返回 `et_content_page_v1`（`projection_revision=8`）最多 100 条内容记录，32768 字符与 32768 UTF-8 字节双预算，均含 JSON 末尾换行。保留 content 投影的源状态、诊断、缺口和缓存风险；`source_schema_version=et_content_v1`，`original_schema_version` 为原解析 schema。它不是原工作簿 schema，也不等于客户端渲染结果；可用 `--range`（配合 `--sheet`）、`--visible-only`、`--search` 或 `--cell-items`（回退逐格记录）。

`sheets` 每页给出全工作簿概况，`stored_cells` 为非压缩格数加显式 blank 数量；`returned_cell_records` 是完整内容投影中的非压缩格记录数，不是当前页条数；`stored_blank_cells` 为压缩 blank 数量；当存在非空单元时附带 `non_blank_range` 便于确定区域。首屏还包含 `value_read_summary`（`cell_values_complete`、`metadata_only_partial`、`formula_cells`、`missing_formula_caches`、`error_formula_caches`、`chart_gaps`、`non_worksheet_sheets`），用于区分纯元数据/格式差异与真实内容或公式缓存缺口。首屏 `content_scope` 仅保留 `not_rendered` 及 `formula_cache_freshness`，续页省略。静态范围说明见本节，完整 `content_scope` 与 `output_projection` 仍在 `--all-content`；内容页不再回传英文 `continuation`。续页（`start > 0`）省略首屏 `value_read_summary` 及 `sheets[]` 中零计数键。`scope` 决定本次实际分页内容，`total_items/start/returned_items` 的单位是内容记录，不是单元格数。

首屏按需给出 `recovery_summary`，记录恢复、隔离和未解决问题的动作次数、有限位置示例及剩余风险。

首屏 `value_integrity` 按需列出影响保存值的原因和位置。指定工作表及矩形后，`range_integrity` 单独说明该矩形有无已知遗漏。解析器保留工作簿原状态。内容和统计的来源诊断按代码聚合后如超过 8192 UTF-8 字节，省略样例和长消息，标记 `issue_details_omitted=true`，保留全部已返回的代码、计数和影响标记。需要偏移及详情用 `--profile full`。旧游标与当前输出结构不符时，从首屏重读。

记录按工作表原序，各表先 `worksheet` 信息，再图表、合并/批注/链接、blank 区间及按行列排序聚合的单元内容：
- **默认紧凑行模式（`kind: "row"`，宽行按 64 列切片带 `col_span`）**：`cells` 为 `{列字母: 格编码}`。无额外字段的纯文本直接存字符串（严格保留 `"001"` 前导零），纯布尔直接存 `true/false`；数值、公式、错误或带解释的格存紧凑字典 `{"t","v","f","cache","recalc","ni"}`，同页重复的 `format_code` 抽至页级 `format_codes`（以 `fc` 引用），固定免责/默认项抽至页级 `numeric_interpretation_defaults`。`merges` 与 `blank_ranges` 按每批至多 64 条聚合且去除内部二进制偏移。可用 `--cell-items` 改回逐格 `kind: "cell"`（原 `merge` / `blank_range` / `cell` 结构）。
- **超长记录**按列拆分宽行。单个记录过大时返回 `record_fragment`，按 `record_id` 和 Unicode 码点 `offset` 拼接 `text` 到 `total_chars`，再解析一次 JSON。
- **过滤选项**：`--range A1:H20`（须配 `--sheet`）限定坐标相交记录；`--visible-only` 跳过保存的隐藏工作表和隐藏行列。批注和超链接须在选区中至少覆盖一个可见单元格，并附 `omitted_hidden`；`--search "关键词"` 按大小写不敏感子串返回匹配行（及图表/批注/链接），跳过空白和无匹配表。

图表按 `sheet + chart_index` 归属，`path` 为图表内容对象内的语义路径（字符串键/整数列表位置），不是 XML 路径；将各片段的 `data` 放回对应路径可重组内容投影。空数组/对象显式保留，点的原始 `index` 和原字符串值不变，不填补稀疏点、不重算、不跟随外链。单个图表可跨页，不能只见标题或部分系列即称读完。页面只表示内容投影的交付进度，图表提取限制见 `<skill-root>/references/embedded-charts.md`。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/et_cli.py\" run input.et")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/et_cli.py\" run input.et --sheet \"Data\" --range A1:H20 --visible-only")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/et_cli.py\" run input.et --search \"关键词\"")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/et_cli.py\" run input.et --content-page --cursor \"数组末尾的游标值\"")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/et_cli.py\" run input.et --all-content")
```

CLI 内容页以 `next_arguments` 数组提供完整续读参数，不重复返回游标或入口名，末页为 null；参数含 content-page/profile/sheet/range/visible-only/search/cell-items/page-size/双预算和 cursor，不含输入路径、不拼 Shell 命令，字段本身计入预算。逐参数安全传给已定位的 read_et.py 及同一 input；使用 et_cli.py 时保留 run 前缀。若漏开关/高预算，按原完整数组补齐即可续读；scope 或数组已丢失则重取必要结果，不猜参数。三个结果族（内容页、旧单元格视图、预览/分析）的游标不能混用，preview 与 analysis 模式也不可互换。宿主截断 JSON 先恢复完整页，partial3 有可靠数据可继续，不能用 &&/check=True 无条件截断链路。

手动续读显式带 `--content-page`，保持输入、选区、过滤、布局、页长、解析参数和双预算不变。页长为 1 至 10000，字符预算为 512 至 2097152，字节预算为 512 至 32768。游标绑定输入 SHA-256、选项和投影修订号 4，旧修订与旧视图游标拒绝混用；损坏、文件/选项改变时重新开始，不手改游标。只有完整页连续覆盖且 `next_arguments=null`，才取完所选内容记录；has_more/truncated 不改变源 partial，末页不消除源遗漏或未选表。

固定的全部工作表概况和全部源诊断也受同一预算约束，不能保证任意输入都能成功返回首屏。单记录按预算无损分片。必要元数据和推进片段仍放不下时返回 `output_view_error`。可在上限内提高预算，或用 `--output <裸文件名>` 写完整文件。完整读取仍受独立 JSON/输入/解析预算约束。源 ok/partial 分别退出 0/3，视图失败退出 1，参数错误退出 2；宿主截断仍另行核对。

**兼容分流：** `--all-content` 选择完整内容投影，`--profile full` 选择完整证据投影。两者的 stdout 均须放入 32 KiB，更大的结果可用 `--output` 写文件。Python `read/read_bytes` 和公开 read/metadata 按原完整契约读取。为保护旧接口，仅传 `--summary/--sheet/--page-size/--cursor/--max-output-*` 且不带 `--content-page`、`--range`、`--visible-only`、`--search` 或 `--cell-items` 时仍选择下节 `wps_read_view_v1`；其中 `--summary` 会附带各表 `non_blank_cells` 与 `non_blank_range`（预算允许时）。完整 JSON 预算/compact 不能隐式取消默认页，应配合 `--all-content`、full 或 output；新内容页不可同时 summary/full/output。

**资源口径：** `parse_mode=full_parse_then_output_page`，先完整解析再分页；默认每次续读重扫输入，不宣称恒定内存或毫秒概况。首屏字节减少不等于总体token节省，小文件包装可能比原内容更大。全量统计直接用区域分析器，不遍历所有页。

### 显式任务内续读缓存

需要连续翻页时，给首读显式加 `--cache`（可与选区、搜索、page-size 和双预算搭配，不能与已有游标、summary/full/output 混用）。只有首屏确需续页时才尝试保存至本任务目录的 0600 私有临时快照；不改源文件、不写安装目录、不归档。快照只保存已验证的内容投影，限 16 MiB。平台缺少安全文件操作、目录不可写、快照超限或首屏预算容不下时，正常返回不带缓存的续读参数。

原样重放 `next_arguments`；快照命中时，数组含 `--cache-token=...`，不另返字段。每次仍重读并核对源字节，缓存命中只跳过源解析，页选区保持由游标校验。快照缺失时正常重解析；快照完整性、目录身份、源或解析选项不匹配时拒绝复用并保留原快照供处理。缓存不是任务沙箱隔离的替代品。到末页自动释放；提前结束时，取续读数组内 `--cache-token=` 后的值作为 `et_cli.py run --release-cache TOKEN` 的参数；强制中止后的残留由宿主按任务目录清理。不修改 32 KiB 的默认页预算。

## 原概况与单元格视图

`--summary` 对已确认不影响保存值的诊断直接返回代码计数（只折叠诊断标签空白，不动表名、格值或标识）；影响值覆盖的详细诊断仍优先保留，预算放不下时才显式压缩。退出状态和值覆盖不变；需要未压缩诊断时运行 `--profile full`（不加 `--summary`）。


大 ET/ETT 只需结构时先概况，逐格任务按需分页。本入口仅处理电子表格，拒绝 WPS 文字内容。以下旧 read_et.py 视图均是**解析后的输出投影**，仍完整解析输入，不降低安全资源上限，不代表减少底层内存或时间。不自动归档、不执行公式、宏或外链。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/read_et.py\" input.et --summary")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/read_et.py\" input.et --sheet \"Data\" --page-size 100 --max-output-chars 65536")
```

新输出使用 `schema_version=wps_read_view_v1`，原schema另存于 `source_schema_version`。保留原status/partial、issues、diagnostics、reading_assessment及已有coverage字段；源partial仍退出3，源ok退出0，失败退出1，参数错误退出2。视图省略的全局与工作表元数据逐项列于 `metadata_omitted`；未返回不表示不存在。样式、合并、超链接、批注、附加区域等完整证据仍需 `--profile full` 完整读取。不得把投影交给只接受原schema的XLSX分析器；本 Skill 区域统计直接使用 analyze_et.py；外部原 schema 消费时保留完整提取 JSON。

概况只返回表名与存储单元格数（含content压缩的显式blank），不含单元格值，`coverage=overview_only_no_values_or_text`。单元格模式保留 `items[].sheet/cell/data` 的原始值、类型、数字解释、公式及cache_status，不丢精度或把文本编号转数值；只按表原顺序及行列顺序取已存单元格，不填空白。`--sheet` 按精确名称选表，不提供range参数。

需要按明确矩形检查候选表头、空位与合并锚点时，使用 `<skill-root>/scripts/analyze_et.py` 的 `--preview --sheet "数据" --range A1:G8`；先完成主入口自检，输入仍为任务目录相对路径。它返回独立 `et_table_preview_v1`，不自动识别表头、不填值、不计算统计，也不替代完整读取 schema。参数、分页、覆盖和遗漏详见 `<skill-root>/references/table-analysis.md#表头区域预览`；不要为定位小块表头逐页取完整工作表。

旧视图修订号为 3，默认最多 200 个存储单元格，字符预算 65536，整次 stdout 最多 32768 字节。`--page-size` 为1..10000，`--max-output-chars` 为512..2097152，预算含JSON末尾换行。仅 `--summary` 在完整诊断过大时改为 `diagnostic_summary`：保留源 status/partial、值覆盖风险和 assessment 的核心结论，报告源诊断条目数、至多20类代码样本及省略字段；计数是诊断条目，不是受影响单元格或聚合事件数。摘要不提供完整诊断，`details_omitted=true` 时须按需完整读取或提高预算；摘要本身仍放不下则失败。逐格分页不省略诊断，单格或完整诊断超过预算时返回 output_view_error。字符不是token，完整 JSON 预算也不同于视图预算。

分页返回total_items/start/returned_items、truncated、next_cursor。truncated只表示当前视图还有后续，不改变源status；概况truncated=false也不表示数据已完整交付。保持文件、所有解析参数、sheet、page-size不变，将完整next_cursor作为正确引用的 `--cursor` 参数续读；字符预算可调整，字节预算保持不变。只有next_cursor=null才取完所选范围。源字节SHA256或选项变化、游标损坏会拒绝续读；从头重读，不混拼两版数据。游标不是授权或签名。

当前 CLI 默认 `--profile content`：有界视图的 `source_schema_version=et_content_v1`，原解析 schema 和投影遗漏在 `content_profile_projection` 诊断中说明；诊断概况 fallback 仍明确省略详情。保存值与缓存保留，二进制/版式证据不随默认页回传；默认诊断为代码/次数与有界定位，完整诊断或原格证据加 `--profile full`。摘要和逐格分页不返回图表，图表内容使用默认内容页并以 --content-page 续读，或显式 --all-content。游标绑定 profile，不能混用或手改，旧游标重新开始。

## 完整 JSON 的预算、精简与文件输出

完整读取的序列化预算与 stdout 的 32 KiB 上限独立执行。完整结果过大时，使用文件输出。

- `--max-json-bytes <字节>`：接受 1048576..268435456（1–256 MiB），显式调整完整 JSON 预算。
- 超过预算时先自动精简一次：去重原始字节证据并按记录种类汇总未解释元数据，保存值、类型、缓存、合并、可见性、诊断保持不变；结果附 `output_auto_compacted` 并转 partial。不会输出截断 JSON。
- `--compact`：主动选择精简输出（同上投影），适合只消费保存值、类型、缓存和诊断的场景；`output_projection` 列出省略类别、`raw_evidence_complete=false`，不能称原始字节证据完整。
- `--output <裸文件名>`：把完整 JSON 有界流式写入任务根目录的**新文件**（独占创建，不覆盖），stdout 只返回 `et_output_manifest_v1`：`status`、`partial`、`source_schema_version`、`cell_value_coverage`、`omissions_affect_cell_values`、`compacted`、`output.{file,bytes,sha256}` 与说明。参数只接受裸文件名，拒绝目录、绝对路径、父目录和已存在文件；`--output` 与有界视图不能同时使用。写入失败会删除本次未完成文件并返回失败。
- 单格或不可省略的诊断/元数据放不下时返回 `output_view_error`，不裁剪值或诊断；有效字节预算同时约束失败 JSON。提高预算或改用 `--output`；不要把错误当空结果。参数用法错误仍使用 stderr/退出2，不提供结果 JSON。

如需把完整 JSON 留作后续处理，优先使用 `--output`；使用宿主写文件能力时，同样明确任务目录内尚不存在的结果文件、不覆盖已有文件。中间结果不自动作为最终交付物归档；创建前按实际任务所有权登记，后续按生命周期清理。不以摘要代替完整核对、不将落文件视为模型已经读取，宿主结果回传和token加载仍需独立验证。

文件输出默认上限 256 MiB，可用 `--max-json-bytes` 指定更低预算，包含末尾换行；清单的 bytes/SHA-256 对应实际完整文件字节。流式写入避免在 stdout 输出大正文，但不能绕过256 MiB或输入解析资源上限。

## 宿主大结果与业务分页分开处理

- 先判断是**预览外置**还是**源输出已截断**。若宿主给出完整结果引用，使用实际可用的 `read_file` 和它的真实 schema 读取；需要分页时按其返回的范围、总量或续读提示推进，不猜参数、行号基准或固定页长。`/large_tool_results/` 是宿主引用，不作为 Shell/Python 可见文件。引用不可读时报告缺口并停止依赖，不改用 Shell 绕过。
- 记录已读取的范围，避免缺段或重复计数；只取与当前问题相关的范围。需要完整 JSON 或完整证据时，必须补齐所需全部内容后才解析/验收。宿主状态头、行号或提示不属于业务 JSON；不能把任意分段直接解析、补括号或从首尾花括号猜出“完整 JSON”。若单行过长且宿主没有可用续读能力，报告限制，不原样重复读取同一截断行。
- 捕获上限已丢弃的输出，或明确标记不完整的外置文件，不能靠读到文件末尾恢复。只读任务可按下方已支持的选区/预算重新读取；先检查来源是否变化，不能把不同版本拼接。写操作不为补回执重新执行，应先核对原任务、已有文件与发布/清理状态。
- 业务视图的 `truncated`/`next_cursor` 与宿主截断是两层状态。只有当前页完整可解析时，才按本页真实游标续读；同时核对各页来源、选择条件及 `start/returned_items/total_items` 的连续覆盖。`next_cursor=null` 只表示该投影所选范围取完，不补回 `metadata_omitted`、源 partial 或未请求区域，不据此宣称全文/全工作簿完整。

## 任务分流与累计成本

概况用于确定所需表，分页用于抽查或精确局部核对。页越小，工具调用、游标和共同诊断的累计回传可能越多。默认续读重读并解析输入。显式缓存命中时跳过解析，源字节仍须核对。

本 Skill 指定区域统计直接调用 `<skill-root>/scripts/analyze_et.py`，无需先输出完整 JSON 或拼接分页。需要把 ET 数据交给 XLSX 交付入口 参与多源计算或复杂 XLSX 模板填报时，使用 `et_cli.py run <文件.et> --profile full --output <临时裸文件名.json>`（不加 `--delivery`，不用分页视图 `et_content_page_v1`）导出完整只读提取 JSON（`ooxml_spreadsheet_readonly_v1`、`biff8_readonly_v1` 或 `biff5_readonly_v1`）；不拼造原 schema、不省略 partial/源诊断，按需落盘的 JSON 仍只是本轮受控中间数据，任务结束后按临时文件规则清理，不作为最终交付物归档。单独概况统计已读保存单元格数量（计入压缩 blank），不排序或展开 blank，但格式验证和诊断仍来自完整解析。

## 游标投影版本

默认内容页使用投影修订 4，兼容旧视图使用修订 3。旧游标须从首屏重新读取。数字格式默认项仅在该页有相应解释时返回，也覆盖非公式日期和数值。游标绑定投影修订、输入 SHA-256、选项与该入口声明的预算。Python API 保留完整默认，CLI 完整证据视图使用 `--profile full`。

字符预算按实际JSON编码（含转义和末尾换行）核对；多字节UTF-8字节数可能更多，字符不是token。单元格逐项编码累计后仍作最终完整JSON校验，诊断不裁剪；输出超预算保持原明确失败，不以空页或部分值假报成功。

## 可选 UTF-8 字节预算

每批默认使用 32 KiB 字节预算，可用 `--max-output-bytes` 显式收紧至 512 字节。它与字符预算同时生效，按**完整序列化 JSON 加末尾换行的 UTF-8 字节**计量，包含 emoji、中文、转义和游标。旧逐格视图默认字符预算为 65536，可显式调整。

分页新增 `has_more`，与本页 `next_cursor != null` 一致；旧 `truncated`、`coverage` 和所有来源诊断保留。概况的 `has_more=false` 只表示概况无后续页，不表示已经返回值或全文。旧视图续读可调整字符预算，字节预算、文件、选择和解析参数保持不变。末页移除游标后可能比前一候选页更小，实现会单独核对整个不超 page-size 的尾页。

来源追踪见 `<skill-root>/references/read-view-runtime.json`，它是维护信息，普通读取无需预读。

## 可选 OOXML 解析期分页（独立接口）

对 OOXML 容器的 ET/ETT，可使用 `<skill-root>/scripts/et_parse_page.py`。先执行主入口环境自检并确认 `ooxml-sheet=available`，再在默认任务目录运行：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/et_parse_page.py\" input.et --page-size 100 --max-output-bytes 1048576")
```

本入口提供 `--capabilities`，当前接口 `et_parse_page_v1`、`revision=1`，不替换原完整读取、分析或 `wps_read_view_v1`。只支持 OOXML 表格；BIFF5/7、BIFF8、文本容器使用原入口，不伪装为空页。

- 每次仍完整扫描并按原解析器校验/解码所有已声明工作表和单元格，保持 ZIP/XML、全局文字、单元格/行数等原限制及诊断；只保留当前页的单元格结果对象，以轻量坐标集合保留重复格“首个可读值”语义。输入字节、共享字符串、行元数据、坐标索引仍占内存，不是恒定内存或读取时间优化，不放宽原限制。
- 检测到任意已解析行/列继承样式时，自动释放窗口状态并重新使用完整读取路径，返回 `parse_mode=full_parse_fallback` 与原因。此时**未降低全量 cells 留存**；不能称优化成功。普通窗口为 `parse_time_cell_window`；显式单元格样式仍可窗口读取。无磁盘缓存，不写安装目录、不改原件。
- 顺序为声明工作表顺序及各表首个可读单元格的**存储顺序**，不是旧视图的行列排序。可用 `--sheet` 按解析后的精确表名选择；未选表仍扫描并贡献源诊断。
- `items[].sheet/cell/data` 保留原格值、类型、精度、保存缓存和格式解释；`issues`、`issues_truncated`、`text_budget` 与源值覆盖字段来自完整扫描，不从当前页推导全表正确性。原解析器的损坏恢复/截断限制仍适用。源覆盖仅表示已声明表的解析覆盖，不表示全部内容已交付。
- 结果明确列出 `metadata_omitted`，不交付完整样式、合并、可见性、批注/超链接或全局共享字符串证据；需要这些字段或 `reading_assessment` 时使用完整读取。不得把新 schema 交给只接受原 schema 的分析器。
- 核对 `source_sha256`、`start`、`returned_items`、`total_items` 和 `next_cursor`，逐页连续拼接；`source_cell_count` 是全工作簿已读保存格数。完整 `next_cursor` 传入 `--cursor`，保持输入、sheet、page-size 不变，仅输出字节预算可变。游标绑定源字节、独立接口修订与选项，不兼容旧视图游标；损坏/变更/越界明确失败，重新开始。游标不是签名或授权。
- `page-size` 为1..10000；UTF-8 字节预算为512..67108864，默认1 MiB，计入完整 JSON 和末尾换行。整页及全部源诊断放不下就失败，不悄悄少返回格或截断字段；提高预算，或从头使用更小 page-size。只有 `next_cursor=null` 才取完所选已读格，源遗漏不会因此消失。
- stdout 为单条 JSON，成功/partial/失败/参数错误分别退出0/3/1/2。每页重扫可能增加累计耗时，不建议全量统计遍历分页。平台与真实格式验收仍须单独核对。

### 文本框与业务说明

内容页的 `kind=text_box` 独立于行、单元格和图表。读取 `data.text`、`data.source` 及可用的 `name`、`anchor_cell`，全文投影见各表 `text_boxes`。长项用同一分页协议拼合，`text_truncated=true` 表示源提取已有缺口，续页无法补足。首屏 `value_read_summary.text_boxes` 统计源对象，搜索仅匹配正文。按区域只纳入锚点确定位于范围内的对象，可见模式按已知隐藏状态及锚点行列过滤。无锚点说明用不带范围的读取核对。旧游标从首屏重读。
