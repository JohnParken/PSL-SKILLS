# PPTX：受限 SVG 到可编辑演示文稿

本轮图示版式更新于 2026-12-09。本文历史源码参考基线 [`9fcf9fca339dd0f6491f7e64e4777f9dc57e61a7`](https://github.com/JohnParken/PSL-SKILLS/tree/9fcf9fca339dd0f6491f7e64e4777f9dc57e61a7)，当前 Skill 版本为 `20261209.1742.5087`。这是仓库级实现说明，实际业务先读取 [SKILL.md](../../skills/pptx/SKILL.md)，大表管道直通或配置文件预检时读取 [进阶创建参考](../../skills/pptx/references/creation.md)，自定义 SVG、图片与原生对象时读取 [输入契约](../../skills/pptx/references/input-contract.md)，读取分页时使用 [有界读取契约](../../skills/pptx/references/bounded-reading.md)。2026-11-10 备注读取修复的历史结果和未验证范围见 [核验记录](../maintenance/pptx/reading-20261110.md)。

显式只读兼容模式可通过演示文稿唯一的内部关系定位缺少清单的备注母版，结果保留 partial 和诊断。CustomXML 样式表与其他保留指令直接拒绝，惰性处理指令通过 XML 校验后才提示兼容重试。 [兼容读取条件](../../skills/pptx/references/bounded-reading.md)

交付演示文稿时，`create` 加 `--ai-notice`。声明作为每页可编辑的原生文本写入候选演示文稿，文件验收和归档均使用包含声明的字节。

声明式饼图默认显示底部分类图例与扇区外的百分比，使用主题文字颜色；显式隐藏或自定义设置优先。非饼图的默认图例规则不变。

新稿有真实数据时优先使用原生图表或指标卡。流程、架构、优先级、筛选与方案对比可分别使用 `process`、`layers`、`quadrant`、`funnel` 与 `comparison`。结构漏斗可省略数值，几何宽度只表达层级。完整稿件可用 `cover` 和 `closing` 首尾呼应。指标卡支持有来源的进度与趋势，图标可用于指标、流程、卡片和要点。内置页码、内容区与 AI 声明预留空间。 [字段和示例](../../skills/pptx/references/creation.md)

用户上传文件和待查交付物只在任务目录顶层发现；配置明确引用的 SVG 和图片可使用安全的任务相对路径。执行器可直接访问主入口真实路径时无需臆造路径映射；文件名含空格或中文须作为完整参数引用。

所有业务交付文件入口只接收裸文件名，脚本固定写入已确认任务根目录 `./`；`./文件名`、子目录、绝对/父目录及 Windows 路径均拒绝。输入路径、内部归档与受控临时工作区保持原规则，多产物分别提供不同裸文件名。旧带目录输出的 CLI/API 调用需迁移，不通过切换到输入或安装目录规避。

Python 模块拆分及文件行数规则见 [行数规范与重构记录](../python-file-limit.md)；该记录保留其验收时的历史基线，不等同于当前版本重测。运行能力和安全边界不因拆分扩大。

宿主返回的 `/large_tool_results/` 是结果引用，仅使用宿主 `read_file` 和实际 schema 补读并核对覆盖；不交给 execute、cat、Shell 或 Python，不猜映射或使用路径掩码。读取工具缺失或结果不完整时报告缺口并停止依赖。普通业务文件和 Skill 资源仍遵循各自路径规则。

新建或导出时使用未占用的文件名。即使在同一轮，也不能用同名的新建操作替换已有主文件。

## 功能与适用范围

本 Skill 使用 Python 标准库读取现有 PPTX，并用内置版式或受限 SVG 创建可编辑的 PPTX。

显式只读兼容可省略本地附件的超链接目标并返回正文，结果以 `local_hyperlink_target_omitted` 汇总次数并标为 partial。创建时，内置表格布局按连续文本长度分配列宽，右侧要点卡按所需文字高度排版。 [读取契约](../../skills/pptx/references/bounded-reading.md)

PPTX Skill 将已确认内容与受限 SVG 页面转换为新 `.pptx`。文本、形状、图片、有限原生图表、语义表格和 Office 数学对象可在兼容客户端中继续编辑。JSON 负责稿件配置与备注，SVG 负责显式页面布局，转换器生成 DrawingML 并在内存组装 OOXML 包。

它还可读取受支持的现有 Transitional PPTX，提取标题、逐页文本、备注、结构化表格、图表保存值和对象计数，或仅检查包结构。备注的受支持文本形状和原生表格按对象及段落顺序返回，形状占位符按所选 MCE 分支过滤；原 text/notes 段落保持，另有结构化表格行列和合并标记；不保证视觉阅读顺序或任意图表完整语义。不提供任意现有 PPTX 导入、原位编辑、模板回填、无损转换、旧式 `.ppt`、OCR、PDF 导出或桌面页面渲染。

转换逻辑来自 PPT Master v6.8.0 的选定子集，不能将上游完整产品能力视为本 Skill 的能力。源码虽然包含形状和 SVG 辅助模块，公开入口仍只有 `check`、`create`、`inspect`、`validate`。

## 架构

```mermaid
flowchart TD
    A["JSON 配置、SVG 与 PNG/JPEG"] --> B["pptx.py：公开 CLI"]
    B --> C["runtime.py：环境、路径与严格输入校验"]
    C --> D["svg_limits.py：引用展开预算"]
    C --> E["images.py：图片结构检查"]
    C --> F["SVG 到 DrawingML 转换子集"]
    C --> Q["内置版式、图示与图标生成受限 SVG"]
    Q --> F
    F --> G["原生图表、表格、公式与文字度量"]
    G --> H["共享 PackagePartRegistry：跨页部件命名"]
    F --> I["package.py：内存 OOXML 组包"]
    H --> I
    I --> J["validation.py：结构与关系检查"]
    J --> K["runtime.py：独占写出并读回比对"]
    K --> L["新 PPTX 与 JSON 回执"]
    M["已有受支持 PPTX"] --> B
    C --> N["validation.py：inspect 或 validate"]
    J --> X["xml_validation.py：有界 XML 解析与 MCE 分支处理"]
    N --> X
    N -->|"inspect"| O["全包校验、表格与图表保存值提取；默认 32 KiB 投影或 --summary 总览"]
    O --> P["默认 32 KiB 整页分页，超长页自动分片；源与选项绑定游标；不渲染"]
```

`runtime.render_deck()` 为整稿共享 `PackagePartRegistry`，按页调用 `convert_svg_to_slide_shapes()`（无 `<use>`/内联几何改动时跳过重复 SVG 预检，多页转换非阻断失败最多聚合 10 条 `Slide N:`），再将转换结果交给 `build_presentation()`。创建开启 `--readback` 时写前 `inspect_presentation()` 一次完成结构校验与摘要提取，落盘后读回磁盘字节校验一致并直接产出回读摘要。转换中的诊断重定向到 stderr，避免污染 JSON stdout。随包的 pptx_core、_engine 与静态度量资源组成自包含运行时，不依赖相邻 Skill 或上游源码仓库；最终归档使用本包受追踪归档运行时，不依赖外部技能。SVG 以字符串在内存传递，创建、读取和转换不落业务中间文件；没有旧稿编辑入口。归档暂存先在进程内登记名称，再独占创建于任务根目录；写入探针也在根目录，归档目录不建立临时文件。清理前核对身份，变化或失败时保留并报告；强杀后内存登记丢失，核对与删除之间不具备原子绑定，不能保证抵抗任务目录中的恶意并发修改。外部工具的临时文件不受本包控制。

### 主要模块与入口

| 源码 | 职责 |
|---|---|
| [pptx.py](../../skills/pptx/scripts/pptx.py) | 参数分发、统一结果 schema 和错误 JSON；严格成功退出 0，有限 PNG 容错 partial 退出 3，失败退出 2 |
| [pptx_core/runtime.py](../../skills/pptx/scripts/pptx_core/runtime.py) | 环境与目录边界、严格 JSON/SVG 校验、资源准备、创建及读取编排、独占发布 |
| [pptx_core/slide_composer.py](../../skills/pptx/scripts/pptx_core/slide_composer.py) | 纯标准库声明式 `layout`/`theme` 排版器（16 种版式，含原生矢量图示、主题配色原生表/图、英文按词折行与转义、截断/溢出/表格拥挤 `layout_warnings`，生成受限白名单 SVG） |
| [pptx_core/slide_diagrams.py](../../skills/pptx/scripts/pptx_core/slide_diagrams.py) 与 [pptx_core/slide_icons.py](../../skills/pptx/scripts/pptx_core/slide_icons.py) | 内置业务图示、封面几何装饰、固定矢量图标与趋势箭头 |
| [pptx_core/svg_limits.py](../../skills/pptx/scripts/pptx_core/svg_limits.py) | 在展开 `use` 等引用前限制节点、深度和成本，拒绝循环/异常引用 |
| [pptx_core/images.py](../../skills/pptx/scripts/pptx_core/images.py) | 标准库 PNG/JPEG 验证，保留原始图像字节 |
| [_engine/svg_to_pptx/drawingml/converter.py](../../skills/pptx/scripts/_engine/svg_to_pptx/drawingml/converter.py)、[converter_slide.py](../../skills/pptx/scripts/_engine/svg_to_pptx/drawingml/converter_slide.py) | 前者保留兼容入口，页面转换在后者及其分发、分组和校验模块实现，将受支持 SVG 转为可编辑 DrawingML。 |
| [_engine/svg_to_pptx/native_objects](../../skills/pptx/scripts/_engine/svg_to_pptx/native_objects/) | 原生图表/表格、嵌入数据工作簿和有限公式转换 |
| [_engine/pptx_ooxml/package.py](../../skills/pptx/scripts/_engine/pptx_ooxml/package.py) | `PackagePartRegistry`，在整稿分配不冲突的图表等部件名 |
| [pptx_core/package.py](../../skills/pptx/scripts/pptx_core/package.py) | 幻灯片、母版、主题、备注、内容类型与关系的内存组包 |
| [pptx_core/content.py](../../skills/pptx/scripts/pptx_core/content.py) | 原生表格网格/合并、经典图表 XML 保存缓存及内容缺口；全稿共享资源预算 |
| [pptx_core/master_roster.py](../../skills/pptx/scripts/pptx_core/master_roster.py) | 幻灯片与备注母版清单、内部关系及只读兼容诊断 |
| [pptx_core/inspection_fragments.py](../../skills/pptx/scripts/pptx_core/inspection_fragments.py) | 显式页内 JSON 文本片段、Unicode 码点续读与独立游标 |
| [pptx_core/inspection.py](../../skills/pptx/scripts/pptx_core/inspection.py) | 全包验证后的返回投影、默认 32 KiB 整页 UTF-8 预算、`--summary` `heading_preview` 预览、源/选项绑定续读与 coverage |
| [pptx_core/validation.py](../../skills/pptx/scripts/pptx_core/validation.py) | ZIP、媒体、关系、内嵌工作簿与演示文稿结构校验，编排内容提取 |
| [pptx_core/xml_validation.py](../../skills/pptx/scripts/pptx_core/xml_validation.py) | 有界 UTF-8 XML 解析、MCE 命名空间检查、分支选择与内容遍历 |

### 引擎文件行数与职责拆分

原 `drawingml/elements.py`、`utils.py`、`converter.py` 保留兼容导出，分别委托图片/形状/文本、几何/样式/字体度量、页面遍历/图表/表格职责模块。`native_objects` 的图表、表格、公式与 marker 模块同样保留旧入口，以显式模块导入共享实现；公式解析按参数、分隔符、环境和化学表达式分解。所有新增模块随同一运行包安装，不读取源码仓库。来源及许可证保留，派生路径在上游清单和 provenance 中追踪，不以第三方身份豁免 1000 行硬规范。

## 任务流程

```mermaid
flowchart TD
    A["确认内容依据、任务目录与 Skill 位置"] --> B["check 环境及内存样例导出"]
    B --> C{"自检标记与真实退出码满足？"}
    C -->|"否"| X["报告缺口并停止"]
    C -->|"是"| D{"创建还是读取？"}
    D -->|"创建"| E["整理逐页内容并构造 JSON 与受限 SVG"]
    E --> F["严格校验、引用预算、图片和原生对象检查"]
    F --> G["内存转换与 OOXML 组包"]
    G --> H["结构验证后独占写出新文件并读回"]
    H --> I["inspect 最终文件，核对内容、页数和哈希"]
    I --> J["说明视觉未验收，随包归档并核对状态"]
    D -->|"读取"| K["inspect --summary（先读总览）或 validate"]
    K --> L{"全包结构与安全检查结果"}
    L -->|"拒绝"| Y["明确失败，不返回假空内容"]
    L -->|"通过或显式有限 PNG partial"| M["保留结构/内容诊断与退出码；默认 32 KiB 整页分页，超长页自动分片"]
    M --> O{"inspect 的 pagination.next_cursor 是否非空"}
    O -->|"是"| P["同路径及相同选项续读（--cursor），重新验证全包"]
    P --> M
    O -->|"否"| Q["重建并核对所选页面；不是视觉验收"]
```

自检通过后仍需对实际最终文件验收。布局修订从原始内容创建不同输出文件，不能称作任意原 PPTX 编辑。文件哈希与创建回执不一致时停止交付并调查变化，不用对象数量代替数据与文本核对。

## 输入与调用契约

命令中的 `<skill-root>` 从本轮实际读取 PPTX `SKILL.md` 的真实路径确定；相对路径先按宿主确认的读取基准解析，再去掉文件名并整体替换。业务工作目录始终是宿主确认的任务目录；无法定位安装根时停止，不猜路径。

```console
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" check
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" create presentation.json report.pptx
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" inspect report.pptx --summary
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" inspect report.pptx
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" inspect report.pptx --slides 1-3,5 --notes omit
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" inspect report.pptx --full
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" validate report.pptx
```

配置也可通过 `create - report.pptx` 的实际进程 stdin 传入。创建配置与读取 PPTX 是不同输入，现有 PPTX 不能当作创建配置或可编辑模板。

| 配置字段 | 约束 |
|---|---|
| `schema` | 固定 `psl.pptx.v1` |
| `title` | 默认 `Presentation`，最多 512 字符 |
| `width` / `height` | 默认 1280 × 720；每边 96–5376 px |
| `text_flow` | `preserve`、`reflow` 或 `split`；默认保留 SVG 布局意图 |
| `native_objects` | 默认 true；原生图表和表格要求开启 |
| `slides` | 1–200 页；每页必须且只能有 `svg` 或 `svg_path`，可有纯文本 `notes` |

未知字段、重复键、非法 Unicode、非有限数字和超过 64 层的 JSON 拒绝。每页 SVG 标准命名空间和 `viewBox` 必须与统一画布一致。配置、SVG 及其图片路径都相对任务工作目录，而不是配置或 SVG 所在目录；拒绝绝对路径、父目录、盘符、反斜杠与符号链接。

输出必须是 `.pptx` 裸文件名，固定写任务根目录。已占用的输出名会被拒绝，即使同一轮曾成功生成该文件。入口不自动改名或创建父目录。正常创建在内存完成转换和结构验证后写最终文件并读回字节比较。不得把这一过程描述成原文件原位修改或任意时点的原子整文件可见性保证。

### SVG 与原生对象子集

- 允许基本形状、路径、文本/tspan、组、图片、同文档引用、有限渐变、裁剪和标记等；采用元素及属性允许列表，不是浏览器 SVG 渲染器。拒绝 CSS 类、style 元素、filter、mask、事件、动画和外部图标库标记。
- 图片只支持 PNG/JPEG，保留原字节嵌入，尺寸/裁剪由 DrawingML 表达，不重编码或像素裁剪。拒绝 APNG、GIF、WebP、SVG/EMF 图片和 EXIF orientation 非 1 的 JPEG。PNG 检查 CRC 与展开扫描线，JPEG 不完整解码像素。
- 原生标记使用 `data-pptx-replace-with`，类型为 `chart`、`table`、`formula`，每个标记只能有一个受限 JSON 载体，不能嵌套。图表和表格须声明 JSON 为原生内容依据。
- 图表仅开放 column、bar、line、area、pie、doughnut、scatter，数据保存于内嵌工作簿，不接入外部数据源；不提供已有图表原位编辑。
- 表格使用 `ppt-master.semantic-table.v2`，上限 100 行、50 列、5000 个解析后单元格。合并覆盖格可有样式但必须没有独立正文，不静默丢弃被遮盖内容。
- 公式转换成原生 Office 数学对象，LaTeX 最多 8192 字符且只支持有限语法。备用显示由提供的 SVG 或行内文本形成，不自动绘制缺失预览，也不承诺任意 LaTeX 支持。
- 文字布局依赖随包字宽和字体度量数据，没有随包字体文件、系统字体扫描或外部字体塑形；客户端字体替代仍影响最终显示。

初次构造原生对象可参考 [四页配置示例](../../skills/pptx/assets/example.json)，具体字段以 [输入契约](../../skills/pptx/references/input-contract.md) 为准。示例覆盖不等于任意对象类型均支持。

## 输出、读取与失败边界

正常业务 stdout 是单个 `psl.pptx.result.v1` JSON。严格成功 `ok=true`、退出 0；显式有限 PNG 容错为 `ok=true`、`structural_validation=partial`、退出 3，不能仅凭 ok 判断完整成功；失败 `ok=false`、退出 2，并附 `error.code`、`error.message`，stderr 给出诊断。参数错误也经 JSON 契约处理；`--help` 为文本帮助，其成功不证明业务环境可用。

创建回执包含 `output`、`bytes`、`sha256`、`slide_count` 和 `structural_validation=passed`；`visual_validation=not_run` 与 `temporary_files` 报告的未清理暂存数量必须保留；强杀后状态未知不能据此断言无残留。创建入口自动调用随包归档运行时；归档状态与业务验收分别核对。

声明式原生表格优先为较长连续文件名预留列宽和边距，再分配可换行说明文字所需空间。列宽不足时仍按实际客户端渲染核对换行。

`inspect` 已执行结构验证，额外返回标题及逐页 `text`、`notes`、`objects` 和非空的 `tables/charts/notes_tables/notes_charts`；只需要结构结论时使用 `validate`，无需为同一结论重复执行两种读取。二者均返回页数、部件数、画布及哈希，不渲染页面，不验证全部 OOXML 语义。

读取有以下重要限制：

1. 文本包括支持的段落、表格单元格和数学文本；默认另返回结构化表格及经典图表保存缓存，不返回完整工作簿或数学树。分式 `12/15` 的拼接可能成为 `1215`，不能据摘要证明数学结构正确。
2. 对 MCE `AlternateContent` 只读取首个支持的 Choice，否则读取 Fallback，避免重复文本/计数；所有分支仍接受安全与关系检查。没有可读分支则失败，不是完整 MCE 解释器。
3. 宏、ActiveX、OLE、非 XLSX 嵌入对象、不支持的媒体、危险外部数据关系、损坏引用和资源超限明确失败。
4. `inspect --allow-png-zero-padding` 只容许每张 PNG 的 IEND 后至多 1024 个零字节，仍校验数据与 CRC，并返回 `structural_validation=partial`、逐文件 diagnostics 和退出码 3。非零尾随、超限或损坏仍拒绝。`create` 与 `validate` 保持严格；这不是通用错误恢复，也不证明非标准 PNG 可在客户端显示。

### inspect 的内容与有界续读

结构化表格返回保存的行列、逐格文字及合并标记，空格与覆盖格保留，不补造网格。经典图表返回标题、类型、系列、分类、数值/XY/气泡缓存、可用单位及格式；值保留原始字符串/索引和来源。ChartEx、缺失/稀疏缓存及未解释扩展明确诊断；不访问外链、不读工作簿补值、不重算。新增内容全稿共享 100000 项和 4 Mi Unicode 字符预算，超限保留已读内容并报告缺口；诊断有上限和遗漏数，具体以内容契约为准。

页级 `content_assessment.status=partial` 与结构状态及退出码独立，summary、notes omit、选页/续读仍保留。不能以结构通过或退出 0 掩盖内容缺口，也不以缺少诊断证明所有可见内容均支持。


- 推荐读取流程为“先总览再默认分页”：先执行 `--summary` 保留标题、包摘要及各页 `number`、首段非空正文预览 `heading_preview`（规范化空白并截断至 80 个 Unicode 码点，超长附 `heading_preview_truncated=true`）、`objects`、`text_paragraphs`、`notes_paragraphs` 和 `text_assessment`/`content_assessment`，不返回正文或备注原文；再按需全量分页或用 `--slides` 定向读取。正文默认保留原 text/notes/objects，并新增非空表格/图表内容及缺口；详情见 [内容字段契约](../../skills/pptx/references/reading-content.md)。结构化表格与原段落文字有重叠，不重复计数；保存缓存不等于最新数据。`--notes omit` 删除 notes、notes_tables、notes_charts 字段，不用空数组伪装不存在。
- `--slides` 使用 1 起算、两端包含、升序无重叠的页号/范围（如 `1-3,5`），拒绝重复、倒序、越界与空选择。选择只控制返回，**所有模式仍验证全包**，包括未选页、关系、媒体、内嵌工作簿及 MCE 分支；不承诺降低解析内存。
- CLI `inspect` 默认使用 `32768` 字节（32 KiB）预算并返回 `coverage`/`pagination`。显式 `--max-output-bytes` 范围 512 至 32768，计算整个 stdout JSON、外壳、诊断、游标和末尾换行的 UTF-8 字节。`--full` 仅在完整结果放得下时返回，且与 `--max-output-bytes`、`--cursor`、`--within-slide` 互斥。默认优先返回完整幻灯片，单页超限时自动续读页内分片；`--within-slide` 可显式对所有选中页使用无损分片。
- `pagination.start/end` 是所选页列表的零起算半开位置，`total` 是所选页数；`complete` 只表示到达所选结果末尾，不是全演示文稿完整或结构完全通过。保留 `coverage.validation=all_package_parts`、所选页、内容及备注返回范围。
- 将 `pagination.next_cursor` 原样传给 `--cursor`，重复相同路径、summary、slides、notes、**相同预算**（省略时同用默认 32 KiB）和 PNG 容错选项；每次重新读取并验证全包。源变化、选项变化、损坏游标拒绝。按位置拼接 slides，核对 sha256 一致，不把最后一页当全文。
- 默认模式碰到超长单页时沿同一命令和游标读取片段，拼齐后解析一次，并继续下一页。预算装不下必要元数据或片段时返回 `output_budget_too_small`、退出 2。可在上限内提高预算重新开始，或缩小范围、省略备注。
- 合法或默认预算也限制错误 JSON：过长消息用 `message_truncated` 标记，完整诊断留在 stderr。显式传入非法预算或参数尚未解析完成不承诺预算。游标不是访问授权；宿主自身截断不等于合法分页。

显式 `--within-slide`（默认 32 KiB，可用 `--max-output-bytes` 收紧）保留顶层结果 schema，另附 `fragment_schema=psl.pptx.fragments.v1`，不返回 slides 数组。每次 fragments 仅一个片段，path=["slides",所选页零起算索引]、source_slide 为原 1 起算页号，text 为整页 JSON 的 Unicode 码点半开区间 start/end/total。片段可能切开转义，不能独立解析；按相同 path、哈希及连续偏移拼齐后 JSON 解码一次恢复单页。

页内 pagination 含 mode、selected_index、total_slides、slide_complete、complete、next_cursor，不能套用默认 start/end 字段。每次重复完整包元数据/诊断和当前 slide_assessments，coverage 标明 json_text_fragments；不足以容纳必要诊断与最小推进片段仍失败。独立 v2 游标绑定源、路径、选项、预算和位置，不与整页游标混用；其校验不是访问授权。分页未完成不是结构 partial，也不能凭最后一片宣称全文已读。

详见 [有界读取契约](../../skills/pptx/references/bounded-reading.md)、[分页实现](../../skills/pptx/scripts/pptx_core/inspection.py) 和 [有界读取测试](../../skills/pptx/scripts/test/test_bounded_inspection.py)。测试源码覆盖整页拼接、源/选项变化拒绝、中文预算、未选页面安全校验和 partial 诊断，2026-11-07 历史执行范围见 [核验记录](../skill-docs-validation-20261107.json)，不代表全量回归或真实业务验收。

主要预算：配置 32 MiB、单页 SVG 8 MiB、全稿展开/原生预留保守预算 128 MiB；预计展开节点每页 20000、深度 128。单图 32 MiB、最大单边 32768 px、总像素 6400 万。读取 ZIP 上限 128 MiB、单成员 64 MiB；外层及内嵌包共用 256 MiB 展开和 5000 成员预算，单 XML 16 MiB、深度 128、节点 100000。预算是安全上限，不是进程峰值内存承诺；以源码和输入契约中的各阶段限制共同约束。

## 依赖、归档与验证限制

- [requirements.txt](../../skills/pptx/requirements.txt)：Python 3.10+、仅标准库，需 zlib、Expat 2.6+ 和 POSIX 描述符相对文件操作。当前目标为 Linux，Windows 不支持；不安装包、不调用外部程序或网络服务。
- `check` 必须实际退出 0，完整 JSON 含 `ok=true`、`status=environment-ok`、`in_memory_export=passed`。`check_kind=environment`、`artifact_validation=not_run` 表明这里只验内存样例，不是用户产物。
- 写入任务可用 `check --write-probe` 独占创建、读回并清理探针，要求 `write_probe=passed`；不接受输出子目录，纯读取无需探针。
- 执行结果按宿主真实 schema 与可见证据消费；stdout/stderr 可能合并并附状态说明，不假定固定外层字段。只解析边界明确且完整的业务 JSON；工具层 `status=success`、调用完成或存在 artifact 不等于业务成功。核对真实退出码与截断/转存提示，缺失、为空或不可判断时如实说明并停止依赖步骤，不伪造退出码。
- 转存引用（如 `/large_tool_results/`）只用宿主提供的 `read_file` 按真实 schema 补读，核对顺序、覆盖及结束；不能用 Shell/Python、换路径或复制绕过。缺工具、仍截断或无法确认完整性时报告缺口，不为补日志重复有副作用操作。补读不消除原结果的摘要、partial 或遗漏；本地捕获不能证明真实宿主回传已验证。 宿主转存补读与 PPTX 原生分页分别核对，不凭预览交付或重复创建。
- 业务验收后自动调用随包归档运行时，不依赖相邻 Skill；归档以原始已验证发布 SHA-256 绑定源文件和完整候选，在独占发布链接前比对，摘要不符以 `archive_digest_mismatch` 拒绝，发布后仍复核。失败保留主文件，仅用实际裸文件名和原始回执 SHA-256 重试归档，不重建。归档与业务成功分别判断。
- [来源记录](../../skills/pptx/references/provenance.md) 固定 PPT Master v6.8.0 来源提交 `5e8856be0da8e6bc85c4aa28acc614478f7b7137`，记录保留的标准库适配、静态数据与 MIT/Apache 等许可。没有移植上游完整工作流、浏览器审查、渲染、任意模板导入或媒体流程。
- [源码测试](../../skills/pptx/scripts/test/) 不随业务运行包分发；它与仓库级来源清单属于维护证据。结构、合成对象、独立内容预期、真实业务样本、PowerPoint/WPS 显示、只读安装及宿主触发验收必须分别报告，不能相互替代。

本文当前能力按本轮入口、实现及契约核对；2026-11-07 已执行的历史有界读取合成回归与限制见 [核验记录](../skill-docs-validation-20261107.json)。历史结果不自动代表当前全量重测；本轮未对真实用户文件、Linux、Office/WPS 或 DeepAgents 执行验收。源码中的步骤不等于全部已执行。

## 归档结果与用户提示

归档未确认或失败时以 `archive_diagnostics` 说明已知具体原因。短回执核对 `archive_status=success` 且 `archive_verified=true` 后采用 `archive_user_notice`。完整回执可另核对实际 `files` 列表。单独检查 `cleanup_complete`，存在暂存残留时该字段为 false。缺少有效当前 questionId 时，短回执显式返回 `archive_status=failed`、`archive_verified=false` 和 `reason_code=current_question_id_unavailable`，主文件保留。归档排障从原始回执取证，发布时可用 `--verbose` 获取完整结构。归档成功时用纯文本列出已核验的实际裸文件名，并提示“🎉 文件归档成功，请到云空间查看。 ☁️✨”。生成路径、归档路径和原始回执留给模型核验。

执行调用维护：业务脚本示例使用宿主的 `execute(command=...)`，执行前核对完整命令、stdin、路径及结果；这不改变 CLI 或协议，不代表真实宿主链路已经验收。


## 2026-11-10 描述与读取路径优化

本轮为 inspect 检测到的 OMML 数学内容附加逐页 text_assessment：status=math_structure_not_preserved，诊断 math_text_flattened，并分别计数正文和备注中含数学标记的段落。分数 12/15 仍可能拼为 1215，上下标也不保留；文本、包结构状态及退出码保持原契约。概况、选页、分页和省略备注仍保留返回页的诊断，计数范围为投影前的所选语义分支；未检出不证明其他数学表达形式准确。向用户报告时须说明限制，不用拼接字符串精确转录或计算。详见 [有界读取](../../skills/pptx/references/bounded-reading.md#结果状态)。

当前变更基于 `65bff45`；本轮实际验证与未验证范围见 [维护记录](../maintenance/skill-review/optimization-451-20261110.md)。上文日期化记录继续代表各自历史基线。

2026-11-12 的历史归档回复约定记载了完整/精简回执只供内部核验，正文及链接目标均不得暴露归档路径或任务 ID；保留主文件真实引用与失败/部分结果说明。能力范围、CLI 与内部机器字段未改；本轮核验见 [归档展示复核](../maintenance/artifact-lifecycle/archive-reply-privacy-20261112.md)。

## 2026-11-17 任务直达与默认内容

入口保留常用读取闭环及始终适用的环境、安全、数学损失、结果回传与归档隐私要求；创建流程独立为随包参考，表格/图表字段和页内续读只在需要时加载。链接不要求递归预读，也不保证宿主缓存、模型路由或 token 节省。description 按当前能力同步；新增文件随独立包分发，不依赖仓库 docs 或相邻 Skill。历史测试数量不变成本轮结论；本轮验证由维护记录报告，未宣称真实用户文件、Linux、Office/WPS 或 DeepAgents 已验收。

## 2026-11-17 本轮验证证据

结构化内容与显式页内续读已实现。本轮 Mac PPTX 源码 148 项通过、适配器 3 项通过、通用打包安全 11 项通过、PPTX 定向独立包 3 项通过；全技能包集成仍有 TL-DOCX 范围外失败及依赖缺失跳过，不称全量通过。Pylint 未安装，目标 Linux、真实业务文件、Office/WPS 与真实宿主链路未验证。详见 [本轮核验记录](../maintenance/pptx/reading-20261117.md)。

## 2026-11-25 读后生成链路稳定性与提速优化

为稳定并加速“先读取文档（如 `wps`/`et`/`pptx`）、再生成新演示文稿”的混合链路，在保持现有安全边界、标准库 `-I -S -B` 隔离与公开子命令集（`check`/`create`/`inspect`/`validate`）不变的前提下，新增以下能力与指引：
- **声明式版式排版器（[slide_composer.py](../../skills/pptx/scripts/pptx_core/slide_composer.py)）**：顶层可选 `theme`（`business_blue`/`slate_dark`/`executive_light`/`emerald_clean`），每页可用 `layout`（`cover`/`section`/`bullets`/`two_column`/`cards`/`timeline`/`metrics`/`table`/`chart`/`image`/`process`/`layers`/`quadrant`/`funnel`/`comparison`/`closing`，与 `svg`/`svg_path` 互斥，`table`/`chart` 自动注入主题配色并支持右侧 `bullets` 解读），在运行期纯标准库完成坐标缩放、CJK 换行、XML 转义与原生表格/图表标记生成，并继续经过 `prepare_svg()` 严格白名单与资源预算校验。`two_column`、`cards`、`timeline`、`metrics` 依据文字换行和要点计算卡片高度；超量内容仍通过 `layout_warnings` 报告。 封面用 `layout: "cover"` 并填写 `title`。表格页在页面对象直接填写 `columns` 和 `rows`。字段填错时返回改写提示。
- **可选控制符清洗与一步回读/预检**：`sanitize_control_chars: true`（默认关闭）将 JSON 字符串中的 XML 1.0 非法控制符替换为空格并在回执报告 `sanitized_control_chars`；`--readback` 在写出并归档后于同次命令内从磁盘独立回读产物、比对 `sha256` 并返回紧凑 `readback` 摘要，减少单独 `inspect` 轮次；`--dry-run` 完成内存全检与组包但不写盘、不归档（二者互斥）。
- **多页与底层精准定位**：`load_deck()` 在多页非安全/非资源超限错误时聚合最多 10 条 `Slide N:` 诊断；`render_deck()` 为转换异常补充页码前缀；`_text()` 在严格模式下报告 XML 1.0 非法字符码点与偏移；`safe_xml()` 报告 `line`/`column`；`prepare_svg()` 补充 `viewBox` 期望与实际尺寸、重复 `id`、不支持的命名空间/CSS 属性名；`_load_package()` 对可启用 `--allow-png-zero-padding` 的尾随零 PNG 与不支持媒体给出具体部件与提示。
- **入口精简与大表直通路径**：精简 `SKILL.md` 冗余表述，补充 `wps`（`--format text`/`--heading-only`/`--section`）与 `et`（`--summary`/表头预览/基础统计）速取指引；为常规汇报和 `wps`/`et` 转演示提供“无需额外读取创建参考”的 `layout` + `--readback` 闭环，并在 `creation.md` 补充标准库大表数据直通管道示例。
- **2026-11-26 默认 32 KiB 分页与“先总览后分页”读取路径**：CLI `inspect` 默认启用 `32768` 字节整页有界分页（返回 `coverage`/`pagination`），并新增 `--full` 显式全量参数（与 `--max-output-bytes`/`--cursor`/`--within-slide` 互斥，而 `--cursor`/`--within-slide` 可继承默认 32 KiB）；`--summary` 新增每页 `heading_preview`（规范化空白、上限 80 Unicode 码点，超长附加 `heading_preview_truncated=true`），入口及有界读取契约固定为“先 `--summary` 把握全稿架构，再默认分页/`--slides` 提取详情”。
- **2026-11-26 创建提示词按需分层与注意力优化**：精简 `SKILL.md` 冗余命令示例、复写规则与重复字段清单；解耦 `creation.md` 与 `input-contract.md`（常规 `layout` 零额外参考；多文档管道/配置文件预检只读 `creation.md`，仅手写 SVG/图片/原生对象读 `input-contract.md`）；移除 `creation.md` 维护边界段落并将 `input-contract.md` 中的 PPTX 读取格式上限迁入 `bounded-reading.md`，消除创建与读取间的跨任务提示词污染（字符/字节降幅为可复现代理指标，不等同真实宿主 token 实测）。
- **2026-11-26 PPTX 读取人体工学与精简视图优化**：新增 `--view compact` 内容精简视图（去重表格内正文段落、二维表格仅在含合并时附 `merges`、上提同值密集图表分类并收敛 `ptCount`/Excel 公式与空字段冗余，保留原始数值精度、`data_policy`、`source` 与所有内容/数学诊断）；新增 `--search <关键词>` 全稿跨正文/表/图/未省略备注检索（命中页写入 `coverage.matched_slides`，`--summary` 附加 `match_source` 与 100 码点 `match_preview`，仍校验全包）；`--summary` 的 `heading_preview` 与 `compact` 的 `title` 优先提取原生 `<p:ph type="title|ctrTitle"/>` 标题占位符，避免装饰形状抢占总览标题。
- **2026-11-26 全链路读写深度增强**：① CLI `inspect` 默认视图正式切换为 `--view compact`（`--view standard` 保留完整底层契约）；② 补齐隐藏页（`hidden: true`）、图片 `image_descriptions`、外链 `links` 与页面对象引用的 SmartArt 文本提取（附 `smartart_structure_flattened`）；③ 新增只读 `--allow-office-compat`（容错被动 SVG/EMF/WMF/GIF/WebP/BMP/TIFF 媒体、`ppt/fonts/` 嵌入字体与页间跳转 `ppaction://`，退出 3/`partial`，仍严格拒绝宏/ActiveX/OLE/非 XLSX 嵌入/`ppaction://program`/危险外链）；④ [slide_composer.py](../../skills/pptx/scripts/pptx_core/slide_composer.py) 新增第 10 种 `image` 图文版式、英文/数字按词折行及溢出截断预警 `layout_warnings`（仅合成测试已验，真实 Office/WPS 样本与 openEuler 目标环境仍未验证）。

### 本轮 CLI 回执

`create` 清洁归档成功默认折叠逐项细节；用 `--verbose` 保留完整机器回执。校验仍只读。

- **2026-11-28 只读 Office 元数据兼容**：仅显式 `inspect --allow-office-compat` 可忽略规范路径的打印设置、包级 JPEG 缩略图有界尾部及自定义 XML 惰性处理指令；按类型、范围计数，报告 `partial`/退出 3，不改变默认读取或 `validate`。详见[维护与验收记录](../maintenance/pptx/office-metadata-20261128.md)。
