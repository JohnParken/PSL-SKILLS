# PPTX 有界读取、续读与读取上限

## 多文件比对（按需）

用户说“比较这两个文件”“这几份有什么不同”“核对是否一致”时，按本轮可核实附件或明确点名确定对象；对象或必要口径有歧义才问。先列要比较的指标/条款，已知位置就直达，未知才看概况/索引。比较两份或更多文件时，即按整轮累计控制读取：仅位置未知时才用本格式支持的概况、预览或索引定位；位置明确则直接取证，只补查缺口。入口支持字节预算时，可显式传 `--max-output-bytes 16384`；先缩范围，确实放不下完整证据才单独调高。证据齐即停，不默认翻完整份；不改本技能默认预算。

未知位置用 `inspect --summary --max-output-bytes 8192`，也可用 `--search` 只匹配相关页；已知位置用 `--slides`，正文预算从 8192–16384 字节起，备注不相关用 `--notes omit`。按标题与主题匹配重排页，记录每份页号与原文；不要把正文解析当作视觉版式或全对象核对。

混合格式比对时，本入口只读取自身支持的格式。按同一指标或条款、单位、期间和口径对齐已取得的证据。若有文件未读，注明未覆盖范围及受影响的结论。输出“比对项、各文件证据与出处、差异/不可比原因”。“找出所有改动”“逐行核对”须完整覆盖请求范围，能结构化核对时只分批回传差异；局部未核对不等于相同。

使用 `<skill-root>/SKILL.md` 的 `<skill-root>`、自检与 `./` 安全规则。以下命令在任务目录 `./` 执行，输入为任务相对路径。

## 读取格式与包资源上限

仅处理有界 Transitional PPTX 子集（拒绝宏、ActiveX、OLE、非 XLSX 嵌入、不支持媒体、危险外链与损坏包引用）；所有读取模式（含选页/`--summary`/分页）均校验全包及全 MCE 分支。ZIP ≤128 MiB、单成员 ≤64 MiB、外层与内嵌包共享展开 ≤256 MiB 与 ≤5000 成员；单 XML ≤16 MiB、深度 ≤128、节点 ≤100000。MCE `AlternateContent` 按声明序选首个支持的 `Choice` 否则选 `Fallback`（无可读分支则失败）。两种读取命令默认返回 `slide_count`、`parts`、`slide_size`、`sha256`、`structural_validation="passed"` 与 `visual_validation="not_run"`（不保证客户端视觉显示与完整 OOXML schema 认证）。

## 先总览再默认分页（推荐工作流）

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/pptx.py\" inspect report.pptx --summary")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/pptx.py\" inspect report.pptx --cursor \"<next_cursor>\"")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/pptx.py\" inspect report.pptx --search \"<关键词>\" --summary")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/pptx.py\" inspect report.pptx --within-slide")
```

- **第一步 `--summary`（全稿架构总览）：** 返回 `title`、`slide_count`、包摘要及每页 `number`、隐藏页标记 `hidden`（仅隐藏页）、`heading_preview`（优先原生标题占位符 `p:ph type="title|ctrTitle"`，否则取首个非空正文段落；规范化空白并上限 80 Unicode 码点，超长附 `heading_preview_truncated=true`，无正文页省略）、`objects`、`text_paragraphs`、`notes_paragraphs`、存在时的 `smartart_count` 与 `text_assessment`/`content_assessment`，不返回正文、备注原文、表格或图表。
- **第二步 默认 `--view compact` 与 32 KiB 分页：** CLI `inspect` 默认使用 `32768` 字节（含换行）UTF-8 JSON 上限与 `--view compact`（去重表格内正文段落、收敛表格与图表冗余并上提共享密集分类、省略空备注和零值对象计数；另附 `hidden`、`image_descriptions`、`links` 与 `smartart`），保留原始数值精度、`data_policy`、合并列表及全部诊断。需要完整机器 schema 时传入 `--view standard`（字段见 `<skill-root>/references/reading-content.md`）；需要不分页全量时传 `--full`（与 `--max-output-bytes`、`--cursor`、`--within-slide` 互斥）。
- **全稿检索 `--search <关键词>`：** 对所选页正文、表格、图表、当前页面对象实际引用的 SmartArt、图片描述、链接及未被 `--notes omit` 排除的备注执行大小写不敏感子串筛选（1–500 非空白字符），命中页号记于 `coverage.matched_slides`；搭配 `--summary` 附 `match_source` 与 100 码点居中 `match_preview`。0 命中返回空 `slides` 与 `complete=true`；**全包安全校验仍覆盖未命中页**。
- **PNG 与 Office 兼容容错：** 严格模式遇到 `IEND` 后 ≤1024 零字节提示 `--allow-png-zero-padding`；遇到 Office 被动矢量/图片/音视频（`audio/*`、`video/*`、SVG/EMF/WMF/GIF/WebP/BMP/TIFF）、损坏正文插图、`ppt/fonts/` 嵌入字体、页间跳转动作、带空格/非规范外链与外部媒体链接、悬空 `[Content_Types].xml` Override、重复 `p:cNvPr id`、悬空非核心 `r:id`、备注页/母版小瑕疵与 0 页空演示文稿、非 XLSX 嵌入对象/损坏图表工作簿，或单页/非核心辅部件 `ET.ParseError` 时，严格模式返回 `error.retry_with="--allow-office-compat"`。显式启用 `inspect --allow-office-compat` 后降级返回 `structural_validation=partial`、对应 `diagnostics` 与退出码 3；宏、ActiveX、XXE/DTD/实体、加密包、路径穿越及资源上限仍严格 fail-closed，`validate` 与 `create` 始终保持严格校验。
- **本地附件超链接：** `inspect --allow-office-compat` 可保留正文并省略本地附件超链接的目标。允许省略的范围为无越界段的相对路径、无主机的本地 `file:///` 链接，以及 PowerPoint 明确标记 `ppaction://noaction` 的空点击关系 ID。省略链接目标时只在 `local_hyperlink_target_omitted` 中汇总次数，退出 3；网络共享、程序动作及外部资源关系仍拒绝。
- **非正文元数据：** 仅显式 `inspect --allow-office-compat` 略过正确类型和路径的 `ppt/printerSettings/printerSettingsN.bin`、包级 `docProps/thumbnail.jpeg` 的至多 32 KiB 纯零尾部（原有 ≤1024 字节兼容不变；含嵌入 XLSX，仍检查 JPEG 主体）、`customXml/itemN.xml` 的惰性处理指令。CustomXML 通过兼容模式的 XML 校验后才给出该类重试提示；DTD、实体、样式表和其他保留指令仍拒绝。每种按 `code`、`scope` 汇总 `count`，不返回路径或内容。普通幻灯片图像、正文、关系、嵌入文件及资源预算不豁免；只读且不更改源文件。
- **备注母版清单缺失：** `inspect --allow-office-compat` 仅在清单元素缺失时接受演示文稿唯一的内部备注母版关系，并核对母版、主题关系和每页备注的回指。结果保留 `notes_master_roster_missing` 和 `partial`。显式清单损坏、重复或外部关系仍拒绝。
- **`--slides` 与 `--notes`：** `--slides` 为 1 起算升序无重叠范围；`--notes omit` 删除备注及其表图并不参与 `--search`。`coverage.validation=all_package_parts` 表示已检验全包。

## JSON 预算与分页

CLI `inspect` 的 stdout JSON（含末尾换行）始终不超过 `32768` 个 UTF-8 字节。普通分页默认预算为 `32768`；显式 `--max-output-bytes` 接受 `512`–`32768`，更大值拒绝，不会钳制。整页模式下 `pagination.start/end` 为所选页半开索引，`total` 为所选页数，`complete=true` 仅表示到达所选末尾。

若 `next_cursor` 非 null，原样传给 `--cursor` 并重复相同路径、`summary`、`slides`、`notes`、`view`、`search`、预算（省略同用 `32768`）及 PNG/`--allow-office-compat` 选项；每次重新读取并验证全包，按序拼接 `slides` 并核对 `sha256` 一致（不可只取末页）。游标绑定源字节、路径、选项与预算，非访问授权；源或参数变化则拒绝。

页内元数据和推进片段确实无法在预算内返回时才报 `output_budget_too_small`（退出 2），不截断内容或丢弃诊断。合法预算也约束错误 JSON；错误过长时以 `message_truncated` 标记并将完整诊断留在 stderr。非法预算和 `--full` 过大均返回不超过 32 KiB 的错误 JSON。

普通整页分页会优先保留能放入当前响应的完整页。若游标指向的下一页自身仍超出预算，CLI 自动返回该页的无损 JSON 文本片段；原样带回 `next_cursor`，无需添加 `--within-slide` 或重扫。片段完成后的游标恢复整页分页，后续可放入预算的页仍以原有完整 `slides` 形状返回。若页本身可放入预算，只是当前响应余量不足，则下一次仍按整页返回。

`--full` 保留完整机器 schema；仅当最终 JSON 含换行不超过 32 KiB 时成功，超过则提示去掉 `--full` 使用分页。CLI 的 `--within-slide` 仍可显式选择对每个选中页都用片段模式。

自动页内分片与显式 `--within-slide` 返回相同的 `fragment_schema` 和 `fragments` 形状；自动游标使用独立的 `auto-v1` 前缀，显式模式沿用 `v2` 游标，二者不可互换。自动分片完成后返回的游标会切回整页分页。

## 页内无损续读（显式启用）

CLI 自动分片与显式 `--within-slide` 都沿用完整的 lossless fragment schema：顶层保留 `schema=psl.pptx.result.v1` 并附 `fragment_schema=psl.pptx.fragments.v1`，不返回 `slides` 而返回单项 `fragments`。显式 `--within-slide` 可继承默认 32 KiB 或搭配 `--max-output-bytes`（直接调用底层 `bounded_result` Python API 时须传 `max_output_bytes`），与 `--full` 互斥：

| 字段 | 含义 |
| --- | --- |
| `path` / `source_slide` | `["slides", 所选页零起算索引]` 与原稿 1 起算页号 |
| `encoding` / `offset_unit` | `json-text` / `unicode_codepoints` |
| `start` / `end` / `total` | 该页紧凑 JSON（`ensure_ascii=false`）Unicode 码点半开偏移与总长 |
| `text` | JSON 文本片段，可能切在转义符中间，不可独立解析 |

同 `path` 从 `start=0` 校验相邻 `end/start`、`total`、`source_slide` 与 `sha256` 后拼齐完整字符串一次 JSON 解码；`pagination` 使用 `mode=within_slide`、`selected_index`、`total_slides`、`slide_complete`、`complete`、`next_cursor`（独立 v2 游标，不与整页游标混用）。当前页 `*_assessment` 在每片 `slide_assessments` 完整重复；元数据与诊断放不下至少 1 个推进码点时仍报 `output_budget_too_small`。

## 结果状态

含数学标记页附 `text_assessment`：`status=math_structure_not_preserved`、`diagnostics=["math_text_flattened"]`、`math_paragraphs.text/notes`（投影前所选 MCE 分支下非占位符正文/备注含数学段落数），分式 `12/15` 可扁平为 `1215` 且丢失上下标，消费方须报告公式读取限制，不得以退出 0 或无此字段推断精确数学语义。分页未完不等于结构 `partial`；`visual_validation=not_run` 始终保留。按主入口核对退出码、合并通道与宿主 `/large_tool_results/`（仅用宿主 `read_file` 分段补读后再解析 JSON）。
