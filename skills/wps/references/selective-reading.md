# WPS 文档选择性读取与高阶检索指南

## 多文件比对（按需）

用户说“比较这两个文件”“这几份有什么不同”“核对是否一致”时，按本轮可核实附件或明确点名确定对象；对象或必要口径有歧义才问。先列要比较的指标/条款，已知位置就直达，未知才看概况/索引。比较两份或更多文件时，即按整轮累计控制读取：仅位置未知时才用本格式支持的概况、预览或索引定位；位置明确则直接取证，只补查缺口。入口支持字节预算时，可显式传 `--max-output-bytes 16384`；先缩范围，确实放不下完整证据才单独调高。证据齐即停，不默认翻完整份；不改本技能默认预算。

未知位置时用 `--heading-only`（或 `--summary`），已知用 `--section` 或 `--paragraph-range` 逐块取正文。JSON 选择性读取可加 `--max-output-bytes 8192` 或 `16384`；超预算时先缩小段落范围，不把失败当作无正文。若片段不包含所需附属故事或图表，单独获取证据或说明缺口；不要因没找到而读取每份全部正文。记录章节、段落和原文。

混合格式只用当前任务已提供的专业读取入口分别取证，再按同一指标/条款、单位、期间和口径对齐。不要求导航 Skill；缺少读取器时保留已核实证据，注明哪份未读和哪些结论无法判断，不猜内容、不改后缀、不擅自转换。输出“比对项、各文件证据与出处、差异/不可比原因”。“找出所有改动”“逐行核对”须完整覆盖请求范围，能结构化核对时只分批回传差异；局部未核对不等于相同。

## 概述

在处理大篇幅或历史复杂的金山 WPS（`.wps/.rtf`）文档时，直接全量读取容易造成 Token 消耗过大或模型上下文溢出。`read_wps.py` 提供了选择性投影读取能力，允许精准按大纲层级、段落范围或指定章节提取内容。

## 选择性读取模式

未指定 `--reading-mode` 时，`--summary`、`--heading-only`、`--paragraph-range`、`--section` 自动选择 standard；与显式 content 或 maximum 冲突。无选择性参数时仍默认 content；需要旧主文分页时显式选择 standard。

### 1. 仅提取大纲目录（`--heading-only`）

快速抓取文档中的各级标题。

```python
# 输出结构化 JSON
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" 长篇汇报.wps --heading-only")

# 输出精简纯文本大纲
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" 长篇汇报.wps --heading-only --format text")
```

### 2. 按段落范围切片（`--paragraph-range START:END`）

按 1-based 包含两端的段落序号进行范围截取，便于分批审阅长文档：

```python
# 精简 JSON，只读正文第 1 到第 30 段
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" 长篇汇报.wps --paragraph-range 1:30")
```

### 3. 按章节标题定向提取（`--section EXACT_HEADING`）

从匹配的章节标题开始读取，直至遇到同级或更高级别的标题为止，返回该章节的完整上下文：

```python
# 定向读取“总体要求”章节
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" 通知.wps --section \"总体要求\" --format text")
```

## 适用场景与建议

- **长文档审阅**：先执行 `--heading-only` 确认章节名称，再针对关键章节执行 `--section`。返回量取决于文档和所选范围；没有宿主 usage 测量时，不宣称具体 token 节省比例。底层仍完整解析输入，不降低解析内存或资源校验。
- **分页抽查**：使用 `--paragraph-range` 快速定位特定段落，核验修改结果或局部数据。

## 定位与部分结果契约

概况/有界分页与大纲/段落/章节选择是不同输出模式，不叠加；每次只选一个选择性模式，冲突参数在读取前退出2，不在分页片段上伪装全篇定位。

可获取时优先使用 RTF outlinelevel 或 OOXML 段落样式继承后的 outlineLvl；没有可靠大纲时才按标题文本启发式识别，`heading_basis` 标明来源。已确认的表格单元格、带内部制表符的行，以及有参数值或句子特征的数字编号项不作启发式标题；存储大纲优先。`--section` 使用同一筛选判断边界，但仍保留命中章节内的普通正文和参数。没有识别出标题不代表没有正文或表格；可用概况、段落范围或全文取证。目录不是视觉分页结果。重复标题不任意选第一个：JSON 返回 `selection_status=ambiguous` 及候选段落序号，再传 `--section "标题" --section-index 12`（12 为候选实际段落序号）消歧。无匹配返回 `selection_status=not_found`。

投影保留源 `partial`、issues、omitted_regions、reading_assessment 和可用诊断，`source_status` 是源读取状态；`projection_scope` 说明只选取主段落。`reading_assessment` 描述源文件，不代表投影覆盖全文。完整源上的歧义/未找到退出1；源本身partial时保留退出3和诊断，仍须先核对selection_status再消费选中内容。需要诊断时使用JSON，纯文本不能替代结果契约。

standard JSON 的概况、大纲、段落和章节默认使用精简投影；兼容别名 `--compact-selection` 等同默认。大纲或正文只在带编号的 `headings` / `paragraphs` 中出现一次；状态、选择范围、正文和章节消歧不变。诊断改为 `reading_assessment.schema_version=wps_compact_assessment_v1`：问题按代码汇总（`count` 是去掉镜像后的不同记录数，不等于未读对象数），遗漏按类型和原因汇总，保留各覆盖项的状态、证据数、最多 1 个位置样例及未展示的位置数量。源诊断本身已截断时有 `source_events_truncated`，不能当作全量。排障时加 `--verbose` 恢复详细诊断及旧 JSON 字段；这两个参数互斥，只用于上述 standard JSON 选择视图。普通内容、全文、缓存、纯文本及 Python API 保持原行为。字节预算按所选投影核算。

`--heading-only`、`--section`（含消歧参数）、`--paragraph-range` 可加 `--max-output-bytes N`（仅 JSON，512–32768 字节，包含末尾换行）。默认 32768 字节。选区超限时返回 `wps_maximum_page_v1`，按 `next_arguments` 原样续读并拼接 `payload_fragment`，得到完整选区 JSON。诊断与选区来源随同重组。预算限制序列化，不限制源解析开销。
