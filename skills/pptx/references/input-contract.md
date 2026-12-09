# 自定义 SVG、图片与原生对象契约

使用 `<skill-root>/SKILL.md#执行环境约束与首步自检` 的 `<skill-root>` 定位、自检及 `./` 安全规则（路径仅限相对 `./`，禁止 `..`、绝对路径、反斜杠、盘符、符号链接或写安装目录）。`inspect` 读取格式上限见 `<skill-root>/references/bounded-reading.md`。

## JSON 配置与路径输出

`create CONFIG OUTPUT` 读取任务 `./` 内 UTF-8 JSON（`CONFIG` 为 `-` 读 stdin）；拒绝未知字段、重复键、非有限数字、非法 Unicode 及深度 >64。`--dry-run` 仅内存验证；`--readback` 写出并从磁盘回读校验 `sha256`，不改变后续归档规则；两种模式互斥。自动归档以原始已验证发布摘要为期望值，在独占发布链接前核对源文件和完整候选；摘要不符以 `archive_digest_mismatch` 拒绝，发布后仍复核。多页非安全/非超限校验或转换错误最多聚合 10 条 `Slide N:` 定位；内置 `layout` 发生文字超行截断、要点溢出或表格拥挤（`table_crowded`）时在回执附 `layout_warnings`。配置、SVG 内引用的相对路径均从 `./` 解析；`OUTPUT` 必须是尚不存在的 `.pptx` 裸文件名（拒 `./` 与目录，不覆盖）；`<skill-root>/assets/example.json` 仅供理解示例，不可直接作输入路径传 CLI。

| 字段 | 要求 |
| --- | --- |
| `schema` / `slides` | 必填：`psl.pptx.v1`；`slides` 1–200 页，每页互斥选 `svg`、`svg_path` 或 `layout`，可选纯文本 `notes` |
| `title` / `theme` | `title` 默认 `Presentation`（≤512 字符）；`theme` 仅作用于 `layout` 页（`business_blue` 默认/`slate_dark`/`executive_light`/`emerald_clean`） |
| `width` / `height` | 数值（非布尔），默认 `1280`×`720`，每边 `96–5376` px |
| `text_flow` / `native_objects` | `preserve`（默认）/`reflow`/`split`（字体度量随包提供，不查系统字体）；原生图/表要求 `native_objects: true`（默认） |
| `sanitize_control_chars` | 默认 `false`；设 `true` 将 JSON 中 XML 1.0 非法控制符替换为空格并在回执报告 `sanitized_control_chars` |
| `slides[].layout` / `notes` | 16 种内置版式及字段见 `<skill-root>/references/creation.md#内置版式速览`；`notes` 纯文本 ≤200000 字符（不解释 Markdown） |

新增 `process`、`layers`、`quadrant`、`funnel`、`comparison`、`closing` 继续使用现有 `psl.pptx.v1`。图示中的图标仅按内置名称选择。新字段的类型、数量、未知键和枚举在创建前校验，版面容量不足通过 `layout_warnings` 报告。统计图表与带数值的指标只写入已核验数据。

- **输入预算**：配置 ≤32 MiB、单页 SVG ≤8 MiB、全稿展开与原生对象预留保守预算 128 MiB；单页预计展开节点 ≤20000、源及展开深度 ≤128（引用展开前查循环、缺失与重名 ID）；公式先按编译结构、UTF-8 字节与样式成本加 64 KiB 预留（保守估算可能先于字面大小拒绝）。

## SVG 子集（手写 SVG 必读）

- 根元素使用标准 SVG 命名空间，`viewBox` 严格等于 `0 0 width height`。采用封闭允许列表（未知属性即失败，不静默忽略），非完整浏览器渲染器。
- 支持元素：`g`、`defs`、基本形状、`path`、`polyline`、`polygon`、`text`、`tspan`、`a`、`image`、`use`、`symbol`、渐变、`stop`、`clipPath`、`marker` 及说明性元素。
- 拒绝 CSS 类、`<style>`、`filter`、`mask`、事件、动画及外部图标库 `data-icon`。同文档 `#id` 供 `use`/渐变/样式引用；`href` 与 `xlink:href` 同在须一致；`use` 禁克隆原生标记或公式。普通链接受包关系安全校验。

## 图片、原生表格、图表与公式

- **图片**：仅限 PNG/JPEG（任务相对路径或 base64 data URI），保留原字节生成原生图片，`meet`/`slice` 用 DrawingML 尺寸/裁剪，不重压缩/重编码。每图 ≤32 MiB、单边 ≤32768 px、总像素 ≤6400 万、PNG 展开扫描线 ≤128 MiB（校验 PNG 块/CRC/扫描线与 JPEG 帧头，不做像素全解码）。拒绝 APNG、GIF、WebP、SVG/EMF 及 EXIF orientation ≠ 1 的 JPEG。
- **原生对象载体**：在元素标记 `data-pptx-replace-with`（`chart` / `table` / `formula`，禁止嵌套），且仅用一个 JSON 载体（≤1 MiB）：`data-pptx-json`、`data-pptx-data` 或直接子级 `<metadata type="application/json">` 三选一，具体语法见四页示例。
- **图表**：须带 `data-pptx-native-authority="json"`，仅用 `"type"`（`column`/`bar`/`line`/`area`/`pie`/`doughnut`/`scatter`，拒 `chart_type`）；最多 50 系列、每系列 ≤2000 点、总 ≤10000 点（散点用 `x`/`y`），数据存于内嵌工作簿。部件名全稿统一分配。原生饼图默认加分类图例和外侧百分比；可用 `show_legend: false`、`data_labels: false` 分别关闭。图表底色优先，若饼图直接紧跟根级纯色全页矩形，默认文字也能适配该背景；复杂背景请显式设置 `style.text_color`。
- **表格**：须带 `data-pptx-native-authority="json"` 且 `schema: "ppt-master.semantic-table.v2"`，上限 100 行、50 列、5000 单元格。合并被覆盖格可设填色/边框/内边距/对齐，但**必须留空正文**（非空即失败，不丢弃）。
- **公式**：LaTeX ≤8192 字符（仅支持有限语法），转原生 Office 数学对象；未知命令须报告而非擅自改写。块公式可附 SVG 预览子节点生成 `mc:Fallback`；行内公式用 `<tspan data-pptx-inline-formula="x^2">x²</tspan>` 保留备用显示（预览仍受相同 SVG/图片/链接边界限制）。
