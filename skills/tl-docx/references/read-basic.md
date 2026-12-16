# 普通读取

## 多文件比对（按需）

用户说“比较这两个文件”“这几份有什么不同”“核对是否一致”时，按本轮可核实附件或明确点名确定对象；对象或必要口径有歧义才问。先列要比较的指标/条款，已知位置就直达，未知才看概况/索引。比较两份或更多文件时，即按整轮累计控制读取：仅位置未知时才用本格式支持的概况、预览或索引定位；位置明确则直接取证，只补查缺口。入口支持字节预算时，可显式传 `--max-output-bytes 16384`；先缩范围，确实放不下完整证据才单独调高。证据齐即停，不默认翻完整份；不改本技能默认预算。

先找条款或章节：未知位置时用 `read --headings --max-output-bytes 8192`；有位置时用 `--section` 或 `--paragraph-range`，预算从 8192–16384 字节起。按章节标题、条款号或已核实的语义对应关系对齐，记录章节、段落及原文。引用的表格和图表不因读过段落就视为已核对。长条款优先细化范围，完整单条放不下才放宽该次预算。单份长文档预计连续读 6–8 个响应页以上时，同样优先用章节或段落范围定位，但不走多文件比对流程。

混合格式比对时，本入口只读取自身支持的格式。按同一指标或条款、单位、期间和口径对齐已取得的证据。若有文件未读，注明未覆盖范围及受影响的结论。输出“比对项、各文件证据与出处、差异/不可比原因”。“找出所有改动”“逐行核对”须完整覆盖请求范围，能结构化核对时只分批回传差异；局部未核对不等于相同。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" read \"文档.docx\"")
```

默认返回内容优先 JSON，聚焦正文、表格文字和图表保存值，隐藏纯结构定义、文档属性、嵌套来源定位、字段指令及重复表示。保留编号、表格合并关系与表头确定性，图表包括保存的标题、轴标题、自定义标签和系列数值；不将保存值冒充实时值或完整渲染标签。看 `status`、`issues`、`coverage`、`has_more`：partial 时先提供可靠内容并明确遗漏，不把未知形状、图片未做 OCR、图表缓存缺失当作已完整读取。诊断默认按代码汇总，`--details` 可查看完整定位和诊断；原完整记录用 `--full`，不作为普通阅读前置步骤。显式选择 `--summary`、`--report` 或其他输出格式会切换专项视图，不同时传 `--content` / `--full`。

只需检查正文顶层表格时，可读取紧凑的表头、行和合并预览：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" read \"文档.docx\" --tables-only --table-index 0")
```

省略 `--table-index` 返回所有正文顶层表格；指定索引从 0 开始，与 `edit` 的 `table_index` 及 `python-docx` 的 `Document.tables` 顺序一致，只能和 `--tables-only` 同用。此视图不包括嵌套表格或页眉页脚表格。每张表记录包含表头范围与状态、网格列标签路径、行数、网格跨度、合并关系和诊断；物理 `row_index`、`cell_index` 和 `grid_column` 均从 0 开始。所有物理行、列及单元格文字均进入分页。row_layout 为 inline 时读表内 rows，为 table_row 时按 table_index 收集后续同行类型记录。表头标签摘要仍可能标注 columns_omitted、labels_omitted 等，完整值见物理行。table_rows_omitted 为投影省略数，不能据此判断续页；按 next_arguments 读至结束，record_fragment 按 source_record_index 和 fragment_index 拼接 json_fragment 后解析。paragraph_count 和 run_count 仅统计直接子段落及文字片段。supported_operations 中的 replace_cell_text 只表示简单结构候选，不能替代正式写入校验。无法对齐时省略提示。旧版本若预览省略目标行，改用不带筛选参数的 read。

默认 JSON 内容视图的 `coverage.body_paragraph_count` 统计全文中按 `--paragraph-range` 同一选择器识别的正文直属段落，不含表格单元格和页眉页脚；原有 `coverage.counts.paragraph` 语义不变。每条正文直属 `paragraph` 记录附带 1-based `paragraph_number`；范围选择和分页保留全文中的原编号，表格单元格及附加故事段落不添加该字段。

`coverage.revision_summary` 给出读取视图、已检查故事范围、识别到的修订标记数及检查是否完整。只有 `complete=true` 且 `count=0` 才能确认该范围没有已识别的修订标记；无法审查完整范围时保留已确认计数，计数为零则返回 `null`。章节选录在 `document_coverage` 中保留这项整文档读取证据。只有需要看修订内容时才追加 `--revisions all --details`。

需要编辑正文 run 时，先用 `read --paragraph-range N:N --details` 确认目标段落，再从该记录的 `edit_locator` 与 `runs[]` 取得操作所需的零基索引和预期原文。`--headings` 与 `--details` 分开调用，先用大纲找范围，再读详细段落；视图冲突返回退出 2、`invalid_arguments` 以及可采用的调用提示。`--full` 是独立的原始记录视图，不会提供 `edit_locator` 或 `runs`；它仍可用于查看操作所需的原始 `part`、`path` 等来源信息。

普通读取从首批使用默认 32,768 字节（32 KiB）预算，包含 JSON 和末尾换行。需要更小的响应时，才在首批显式传较低的 `--max-output-bytes`。大记录自动拆成可重组的 JSON 片段。`--all-content` 只适用于能放进整包上限的结果，完整大结果通过 `-o` 显式导出。`has_more=true` 时将 `next_arguments` 的所有元素原序安全传给同一 `read`（在 `-- 原文件名` 前）。它包含原预算、全部读取选项及游标，是唯一续读入口，不要追加首批参数或用空格直接拼接。逐批核对 `start` 接前批 `end`、源与范围，直到 `has_more=false` 且 `next_arguments=null`，仍须检查 coverage/partial。详见 `<skill-root>/references/continuation.md`。失败看 `error_code`、`retryable` 和 `next_action`；允许按提示修正后重试不等于允许自动重复写入。不能拼接被宿主截断的 JSON 或以首批代替全文。单记录超限、导出、其他格式和专项报告按读取参考处理。该视图调整不等于流式解析，也不承诺固定 token 降幅。

正文摘要用普通 `read`，按摘要所需范围提取正文、表格和图表文字及数值。`--summary` 用于查看标题和覆盖，其 stdout 每页硬上限为 32 KiB，按同一 `next_arguments` 方式续读。分片和导出见 `<skill-root>/references/reading.md#普通阅读默认内容优先`。

对用户回答文档内容与具体缺口，不堆砌部件路径、XML 或格式内部信息；需要来源追溯时再取详细视图。局部非关键部件损坏可以保留其他可读内容，DTD、危险关系、加密及资源安全失败仍阻断。

**连续翻页才考虑缓存。** 预计反复读取同一原件且任务目录可写时，首个 JSON stdout 读取加 `--cache`。默认不写缓存。续读照传 `next_arguments`（含缓存 token），末页自动释放；提前结束取 token 调 `release-cache TOKEN`。命中仍重读并核验来源与包，短任务或小预算不保证更快。
