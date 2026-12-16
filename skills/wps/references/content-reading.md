# 内容投影与高级读取解释

同文档原样复制使用 batch 的 `copy_cell`。例如 `{"operation":"copy_cell","source":{"table_index":0,"row":1,"col":2},"target":{"table_index":0,"row":1,"col":3},"expected_text":"待同步"}`。来源、目标也可直接传各自完整的 `edit_target`。目标原值必填，可放在外层或目标内，两处都有时均须匹配。来源可带原值核对。按编辑前原文快照复制文字，目标保留自身样式处理规则。仅限已确认网格的无合并 RTF 正文表格。禁止自复制、空白来源、重复目标及额外传入 `text`。要保留来源时勿将其列为另一项修改目标。

默认读取和完整的 `--tables-only` 视图可为明确网格、无合并的 RTF 正文表格返回 `edit_target`。仅提供不超过 128 字符的完整格，部分读取、截断预览或预算不足时可能省略。按业务键核对源和目标，写入新内容时取目标的 `edit_target` 并追加 `text`，作为 batch 的一项。保留从 0 开始的整数 `table_index`、`row`、`col` 及字符串 `expected_text`。原值不匹配时整批停止，重新读取。原值检查不能区分相同文本的行，也不替代文件摘要校验。缺少提示时按原定向读取流程核对编辑范围。


仅在需要详细字段、对象、修订或兼容解释时读取；普通 content 读取不需要本参考。先按主入口完成自检，仍在任务 `./` 执行，不改变授权、安全与交付边界。

## 内容与保存视图

CLI 默认 `--profile content` 返回 `wps_content_v1`：正文、保留分组/合并的精简表格、可确认父子单元格的 `nested_content`、附加区域、图表保存值与归并遗漏提示，不倾倒关系ID、XML路径、二进制记录及密集诊断。OOXML 含表格时用 `body` 顺序引用 `tables`，表格文字不再重复进入正文 `text`；嵌套单元格的 `content` 保留段落/子表顺序，同文但独立段落不会删除。`--profile full` 返回原详细结构；显式 standard/maximum 未指定 profile 时保持原详细输出。API `read()`、`read_bytes()` schema 不变。短结果省略固定 `scope` 说明（仅解析支持的保存内容，不验证版式、OCR、域时效或视觉系列）。`--all-content` 请求保留 `scope` 的完整 content 投影，整次 stdout 仍受 32 KiB 限制。超限后移除 `--all-content`，从首屏开始按 `next_arguments` 无损续读。分页对所选 profile 的完整结果无损分片，游标不能跨 profile 复用。

CLI、`read()`、`read_bytes()` 默认 `reading_mode=content`，不先跑摘要、渲染、转换或图片提取。正文、表格、文本框与附加区域分别按既有结构返回，保留原始文字、来源、可确认分组/合并及缺口，不把 `text` 一栏当作全文。`drawing_objects` 保留支持的 OfficeArt 描述/艺术字，`related_stories` 保留文本框、页眉页脚、脚尾注等支持区域；不猜页面、阅读顺序或未知对象内容。二进制 `binary_table_structure` 保留单元格文字、表格分组和可确认合并，嵌套内容按 `nested_row_evidence` 和 `nested_tables` 读取，缺父范围或边界不猜归属。

二进制 content 默认有界读取浮动/内联图表保存缓存，不解析 PNG，也不为纯段落读取 PAPX 布局；含表格时仍验证必要属性、结构和共享范围，只省略非必要布局明细。`content_reading.not_requested` 和 `binary_optional_content_not_requested` 明示未检查项目；图片/内嵌图表中独有的文字或数值可能遗漏，不能称全格式完整。PNG或布局证据需显式 maximum，图片专有内容仍不做OCR；`binary_images` 为有界 PNG 元数据，原始字节再加 `--include-image-bytes`；`binary_charts.charts[].presentation` 为可用保存值、格式及缺值范围，不补零、不反算、不访问外部工作簿。两模式都不做 OCR、渲染或版式复原。CFB/ZIP/XML、加密、重叠、大小和资源门禁不降低；没有新增依赖。

OOXML 的 content/maximum 同时返回 `ooxml_charts` 中原生图表的标题、系列名、类别与数值保存缓存，保留原始字符串、格式代码、点索引和缺值诊断；不刷新、反算、打开外链或内嵌工作簿，不把缓存等同已验证可见值。图片图表不做 OCR。MC AlternateContent 按 Requires 在真实 XML 作用域解析的命名空间选择受支持 Choice，否则 Fallback；未能选择时明确 partial 与分支来源，不称已确认当前视图，不按相同文字删除独立对象。

两种全文模式均保留隐藏文字与域缓存但不执行。OOXML/RTF 正文用受支持 accepted 当前视图，不同的 all 存储视图在 full/API 另放 `revision_content`，内容投影仅提示另有存储修订，不混入当前正文；显式 all 标 `all_stored_revisions_not_current`，不可当当前内容。MS-DOC 与无法可靠过滤的已分类 RTF 修订返回存储文字，但 `current_view_available=false` 且 partial。关联区域缺失/损坏保留可靠正文并明确缺口；未知块、公式、图片与对象未解码仍报告，不以空数据伪装完整。完整边界与诊断见 `<skill-root>/references/reading-assessment.md#最大化读取模式`，仅需要细节时加载。

RTF 默认读取遇到已知字体、节或表格排版控制时可继续验证当前视图。未识别的控制符阻碍验证时，默认保留可读的存储正文和表格，标为 partial（退出 3），并报告修订视图未验证。显式 `--revisions accepted`、`--revisions original` 或 `--hidden-text exclude` 在无法保证过滤时拒绝。

概况不含正文；段落范围只投影主段落，核对 `selection_status/source_status/projection_scope`。全文结果必须保留 JSON 与诊断；宿主截断不是完整 JSON。显式 standard 的 `--format text` 仅在确实不需结构时用，partial 诊断仍在 stderr；RTF 纯文本按块顺序包含表格，JSON `text` 仅段落，表格及顺序在 `tables/blocks`。standard 的附加区域需 `--include-related`，正文投影不得冒充全文。


## 专项直达

仅为当前问题加载对应资料，不递归预读：容器字段 `<skill-root>/references/format.md`；对象文字/PNG `<skill-root>/references/binary-shapes.md`；修订和隐藏文字 `<skill-root>/references/word-visibility.md`；表格结构 `<skill-root>/references/ooxml-tables.md` 或 `<skill-root>/references/binary-tables.md`；附加区域 `<skill-root>/references/ms-doc-stories.md` 或 `<skill-root>/references/ooxml-related-stories.md`。

## 紧凑表格预览

需要定位表头、物理单元格及已证实的网格/合并坐标时，显式使用 `--tables-only`。需要聚焦某一张表时用 `--table-index N`，索引指正文顶层表格。

**`read_wps.py --tables-only` 与 `run_wps_edit.py` 的 `table_index` 均从 0 开始。默认内容视图的 `"table"` 从 1 开始，禁止直接将该序号传给编辑命令。**

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" input.wps --tables-only")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" input.wps --table-index 0")
```

结果为 `wps_table_view_v1`，每表包含索引、行总数、预览行数、表头行、物理列和可确认的网格列、合并范围及网格状态。表格过大时仅显示有界行和单元格文本：优先包含已识别的表头行；没有表头标记时显示第一行作为候选。`omitted_rows`、单元格/文字/合并截断计数和诊断保留预览缺口；未选中的表格可用 `--table-index N` 单独查看。输出仍遵守 32 KiB 字节预算，较小自定义预算无法容纳预览时会返回 `table_count`、请求索引和预算诊断，供下一次按索引读取。

`physical_column` 是该行内存储单元格序号，`grid_column` 仅在网格可证实时提供；`grid_status=unknown|partial` 时不能据物理序号推断跨行逻辑列。旧版 MS-DOC 有已分组的二进制行记录时，预览会标为只读，保留来源行序号与合并证据，但其预览索引不被证明等同编辑接口索引。分组不完整和未知网格保持 partial；无法确认分组时返回诊断，不拼造表格。

OOXML 表格仅在正文块顺序、规则网格和物理单元格完整可核验且无合并、无嵌套时可用于受控重排。无法验证时，表格标记 `editable=false`，顶层 `diagnostics` 返回 `ooxml_reflow_structure_unavailable`。该诊断说明重排限制，读取状态按表格文字和网格的实际覆盖判定。

需要完整内容或超过紧凑预览范围的所有单元格时，使用正常 content 读取或显式 `--profile full`；紧凑预览不是完整表格导出，也不改变默认读取结果。
