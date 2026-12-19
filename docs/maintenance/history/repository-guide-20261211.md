> 历史归档：保留整理前的仓库导读内容，版本和验收描述仅代表原记录的时间与基线。当前入口请返回 [项目主页](../../../README.md)。

# PSL-SKILLS

任务文件参数直接使用工作目录顶层的文件名，例如 `报告 甲.docx`；不要求输入 `./` 或目录。命令需正确引用含空格的文件名。安装路径、内部归档和工具结果引用不适用此约定。

2026-11-16：移除脚本对 uname 的直接及已确认间接依赖，修复旧版 Python 在 Linux 分支导入 uuid 的阻断；[根因与验证边界](../../../docs/validation/uname-sandbox-20261116.md)。

运行检查按任务区分：仅读只做指定最小自检，输入可读即读；实际写入才检查写入能力，纯指导不执行环境检查。不主动倾倒挂载/系统信息，不以根目录只读推断任务目录不可用，安全检查保留。详见[说明](../../../docs/minimal-runtime-checks.md)。

面向银行材料写作、Word 文档处理、电子表格读写计算、WPS 文字读取与受控编辑、RTF 文档生成和 DOCX 兼容导出、WPS 表格（.et/.ett）有限读取、OFD 1.0/1.1/1.2 XML 结构与存储文字提取、受限 SVG 到原生 PPTX 的创建与有界读取、多源表格模板填报、交付物归档与受控清理，以及 Skill 开发规范与质量检查器的 Agent Skills 集合。每个 Skill 包含独立的 `SKILL.md`，并按需附带脚本、参考文档和资源，可按完整目录加载或独立分发。

## 文档导航与当前基线

- [裸文件名输出契约与迁移](../../../docs/output-filenames.md)：全 Skill 输出范围、接口版本与兼容边界。
- [架构与功能文档](../../../docs/README.md) 汇总各 Skill 的模块、架构图、流程图和输入输出边界。
- [tl-docx](../../../docs/skills/tl-docx.md) 提供独立的 `python-docx` 路线，普通 `read` 默认以内容优先视图 聚焦复杂报告的正文、表格与图表保存值；原完整字段通过 `--full` 分页获取，也支持创建和受控编辑及文字修订副本。
- [pptx](../../../docs/skills/pptx.md) 使用 Python 标准库创建可编辑的 PPTX，支持内置矢量图示、原生图表与受限 SVG。有界读取可提取页内正文、表格、备注与图表保存值。
- [tl-pptx](../../../docs/skills/tl-pptx.md) 创建可编辑的 PPTX，支持有界读取、模板、备注和受控动画，可将受支持的已有文稿导入工作区并重建。
- [tl-pdf](../../../docs/skills/tl-pdf.md) 支持 PDF 目录和关键词定位、正文与表格读取、表单详情、单页视觉复核及有界 OCR 补读。
- [tll-xlsx](../../../docs/skills/tll-xlsx.md) 是唯一 XLSX/XLSM Skill，固定使用 `openpyxl==3.0.7` 和 `pandas==2.3.3`，支持可见内容分页、统计、创建、受控编辑、图表、公式计算、多源模板填报和归档。
- [文档任务导航](../../../docs/skills/document-navigation.md)：上传文档优先列出本轮附件，再交给格式专用技能；导航不直接读取文档内容。
- 当前导读以 2026-11-12（UTC）的源码 `fb6cdff0161a137ebb0e64ebc64d09d11534d6d2` 加本轮工作区变更为基线，涵盖 ET 容错读取、文档导航与归档展示契约，Skill 版本以各自 `SKILL.md` 为准。[分批提交核验](../../../docs/maintenance/commit-preparation/validation-20261112.md) 记录本轮实际检查；下文日期化验收记录只代表当时基线，不自动成为当前全量重测。
- [历史文档核验](../../../docs/skill-docs-validation-20261107.json) 与 [文档防漂移检查](../../../tools/check_project_docs.py) 分别记录实际检查结果和可重复检查入口。
- 本项目维护 Skill 层，不修改 Deep Agents 宿主或加载机制。基础包自包含；组合型 workflow 通过声明的公开契约协作，不能推断存在自动路由服务或 token 节省保证。
- [2026-11-10 优先优化记录](../../../docs/maintenance/skill-review/optimization-451-20261110.md)：ET/XLSX 按需加载、七项描述与 PPTX 数学读取诊断，含实际验证及未验证范围。

- [Python 文件行数硬规范与模块拆分](../../../docs/python-file-limit.md)：所有 Skill Python 文件最多 1000 物理行；超过为 error，1000 行允许。包含测试与内嵌引擎，不设第三方代码豁免。

## 收录内容

| Skill | 来源 | 版本 | 主要能力 |
| --- | --- | --- | --- |
| [文档任务导航（document-navigation）](../../../skills/document-navigation/SKILL.md) | 独立纯指导文档 | 20261202.2022.4980 | 在 `./` 用 `ls -la` 核对混合格式、未指明名称或需盘点的附件，再按实际格式、操作与可用能力交接。单一明确格式可直接使用具备所需能力的入口。 |
| [通用与专业写作（general-writing）](../../../skills/general-writing/SKILL.md) | 源自原 `bank-writing` 升级扩展 | 20261202.2306.4000 | 覆盖通用职场、新媒体、商业方案、技术学术、跨语言英文、创意演讲与银行专业材料的起草、改写、去AI味、摘要、仿写和审校，按原文核党建提法与引语。支持长文共创门控、分级占位交付与通用/银行双模月报复盘。默认交付文本，明确需要 DOCX/PPTX 时按需交接 `tl-docx`/`tl-pptx` |
| [tl-docx](../../../skills/tl-docx/SKILL.md) | `skills/tl-docx` | 20261210.2041.4595 | 基于 python-docx 按关系读取内容、公式片段与图表缓存，默认省略内部结构，局部失败明确 partial，普通读取首批直接用默认 32 KiB，支持分页报告和无损分片；短稿直接走 stdin，长稿可在任务目录分段写入草稿后生成，发布前核对段落角色和大纲级别，主标题或最后一个副标题后默认空一行；支持 Profile、角色及表格文字样式、分节尺寸、原生编号及起号、模板填充、经典与现代线程批注、受控 run 合并。 新增定向表格读取、按业务键原位批量回填和合并表头数据区的模板行批量追加。 |
| [tll-xlsx](../../../skills/tll-xlsx/SKILL.md) | `skills/tll-xlsx`（`openpyxl==3.0.7`、`pandas==2.3.3`） | 20261210.1350.4132 | 独立提供 XLSX/XLSM 及 CSV/TSV 读取、紧凑分页、二维 `preview`、`pandas-profile`、创建、保留缓存的受控编辑、公式子集、原生图表、多源模板填报（`workflow`）、条件统计（`compute`）、专项分析、AI 声明及自动归档；新建默认黑色全网格和 A4 横向一页宽打印，识别出的表头使用淡蓝底，可逐表指定标题、表头或无表头。 |
| [wps](../../../skills/wps/SKILL.md) | 本地限定实现；WPS 文字处理 | 20261211.0506.4219 | 标准库生成RTF（默认.wps后缀，显式.rtf保留，非金山原生格式），公文默认参数参照DOCX，新建写入命名标题样式和大纲级别，标题区末尾与主送单位等后续内容之间默认空一行；默认精简 content 读取文字、表格/嵌套关系、对象文字及支持的二进制/OOXML 图表保存值（含带宏 `macroEnabled.main+xml` ZIP 文档只读提取并严格忽略 `vbaProject.bin`）；显式 maximum 读取内嵌 PNG 及布局证据，--profile full保留原结构；内容重排编辑及DOCX兼容导出；发布前核对规范化文字/块顺序/单元格及支持的合并标记；CLI自动归档与受控配置清理；保留partial诊断，不承诺无损或视觉分页；导出可选 LibreOffice。支持定向表格读取与按业务键受控填表，并在 RTF 重建时保留可核验的表格样式。 支持独立 MS-DOC 格式核稿及 `--check-preset official` 公文预设校验。 |
| [et](../../../skills/et/SKILL.md) | 本地限定实现；从原 WPS 家族读取实现拆分 | 20261210.1350.4132 | 离线读取 .et/.ett 的 BIFF5/7核心、BIFF8/OOXML 保存值与公式缓存（BIFF8 SST 异常 FormatRun 仅忽略格式并保留正文与续块）；CLI 默认紧凑行聚合有界内容页（`projection_revision=4`，纯文本/布尔直存、`format_codes` 与 `numeric_interpretation_defaults` 页级去重、`merges`/`blank_ranges` 批量输出，首屏含 `value_read_summary` 区分纯元数据 partial 与真实缺口，按公式计数避免误报提示，支持 `--range`/`--visible-only`/`--search`/`--cell-items`，`--summary` 返回 `non_blank_range`），完整原 schema 用 `--profile full`；`analyze_et.py` 支持预览、筛选、排序、去重、统计及分组汇总并默认 `--source-diagnostics compact` 聚合源诊断；批量统计用 `compute` 生成按键 JSON，允许消费覆盖完整的保存值及可用公式缓存；不重算公式、不写回或转换办公文件 |
| [ofd](../../../skills/ofd/SKILL.md) | 独立标准库限定实现 | 20261203.0802.2220 | CLI 按页提取正文和页码，通过 stdout 返回结果。支持分层筛选、长文本续读及显式结构读取，默认正文可附精简缺口分类。 |
| [tl-pdf](../../../skills/tl-pdf/SKILL.md) | 独立只读实现，使用 pdfplumber 和 PDFium | 20261206.2056.5782 | 支持目录、关键词、表格及表单详情。默认在受保护的 CLI 进程内读取和渲染单页 PNG。显式本地 OCR 需要预装 Tesseract。 |
| [dps](../../../skills/dps/SKILL.md) | 独立标准库实现 | 20261206.0033.0320 | WPS 演示及旧版 PPT/POT 只读。按保存页序读正文、备注、表格和支持的图表缓存，支持检索和页内续读。 |
| [pptx](../../../skills/pptx/SKILL.md) | ppt-master v6.8.0 转换子集与标准库入口 | 20261209.1833.5190 | 受限 SVG 创建原生 PPTX；读取先 `--summary`（标题占位符优先 `heading_preview`）总览与 `--search` 全稿检索，再默认 32 KiB + `--view compact` 分页读取（`--view standard` 保留完整底层字段，`--full` 仅在结果可放入 32 KiB 时返回，超长单页自动分片、`--allow-office-compat` 支持省略本地附件链接及有限 Office 媒体与元数据兼容），提取文字/备注、隐藏页、图注、外链、SmartArt、表格、图表缓存及诊断；内置 16 种 `layout`，含主题表图及可编辑流程、分层、象限、漏斗和对比图示与 `layout_warnings` 溢出预警，支持 `--readback`/`--dry-run`，无任意编辑或视觉验收 |
| [tl-pptx](../../../skills/tl-pptx/SKILL.md) | ppt-master main `7e0df6705de0` 核心移植与独立适配 | 20261206.2131.0778 | 通过 `quick` JSON 创建封面和原生表格、离线 SVG/PPTX 创建、只读有界 `inspect` 提取（可显式省略本地附件链接）、批量文本测量与 SVG 预检、完整 builder、结构分析、导入及重建；已验 Style 模板创建/注册/应用与离线 Deck 预览生成；固定七项直接依赖，移除旁白、字幕、视频及联网/外部渲染/旧布尔轮廓残留。 |
| [skill-development-standards](../../../skills/skill-development-standards/SKILL.md) | 本地规范定义与质量控制工具 | 20261130.1600.4911 | Skill 新建、修改、导入、迁移、审查与发布质量规范；`<skill-root>` 资源路径与文档契约检查器、结构回归测试与环境自检基准 |

## 目录结构

```text
PSL-SKILLS/
├── AGENTS.md                       # 项目维护约定；不等同于单 Skill 目录规范
├── .agents/skills/skill-development-standards  # 唯一规范的相对发现链接
├── README.md
├── skills/<name>/                  # 可安装 Skill 源码与必要运行资源
│   ├── SKILL.md
│   ├── requirements.txt            # 有脚本时声明实际依赖
│   ├── scripts/                    # 正式运行时；scripts/test 保留源码测试
│   ├── references/                 # 当前操作、契约、边界和来源记录
│   └── assets/                     # 运行模板、示例、字体与许可证
├── packaging/runtime-manifests/    # 每个 Skill 的显式发布文件白名单
├── tools/                         # 仓库构建、检查和测试入口，不随业务包分发
├── tests/                         # 跨 Skill 回归、发布验收与测试样本
│   └── fixtures/docx/             # 原 skills/ 根部的七个跨技能样本
├── docs/
│   ├── README.md                  # 当前版本与功能索引
│   ├── skills/                    # 架构及功能说明
│   ├── maintenance/<name>/        # 不随包的历史验收与维护证据
│   ├── validation/                # 项目重组/发布证据与历史包指纹
│   └── packaging.md               # 项目边界、构建与验证命令
├── dist/                          # 生成物；不纳入 Git
│   ├── runtime/                   # 新运行 ZIP 与逐包发布清单
│   └── archive/                   # 保留原字节的旧 ZIP，不覆盖
└── licenses/                      # 仓库来源许可
```


## 精简运行包与维护源码

各 Skill 使用[统一打包器](../../../tools/package_skills.py)与[发布说明](../../../docs/packaging.md)。排除测试、缓存、历史验收和维护工具；OFD 写入服务暂停并排除写入资源，运行脚本与静态资源按显式清单逐字节发布，新增未分类文件使构建失败。OFD 源码内置字体及许可保留供恢复；PPTX引擎数据、XLSX模板、生命周期副本来源信息必须保留。

```console
python3 -I -S -B tools/package_skills.py
python3 -I -S -B tools/package_skills.py tl-docx tll-xlsx --output-dir dist/runtime/review
```

输出目录必须未含同名包，工具不覆盖。旧 ZIP 已保留在 `dist/archive/`；不要用运行时归档清理器删除发布历史。`general-writing`（原 `bank-writing`）已全部是业务参考，保留完整内容；`skill-development-standards` 的自测是其维护功能的一部分，随包保留。其他业务包不含 `scripts/test`。

TL-PPTX 完整性、DOCX 入口预算和 WPS 临时文件保护的相关回归、打包及独立安装结果见 [Box Linux 复验](../../../docs/validation/box-linux-repairs-20261118.md)。

## 环境要求

部署解压后的 WPS、OFD、DPS 与 `pptx` 可以共享宿主已准备好的标准库解释器。ET 核心使用标准库，可按需预置 lxml，使用 `-I -B` 启动。安装阶段用 [解释器配置工具](../../../tools/provision_skill_python.py) 将指定环境接入各包的 `scripts/.venv/bin/python`，再按各入口做自检。发布 ZIP 继续独立分发业务源码和资源。

```console
python3 -I -S -B tools/provision_skill_python.py --skills-root /path/to/installed-skills --python-env /path/to/provisioned-python-env wps ofd dps pptx
```

**TL 系列依赖政策：** 名称以 `tl-` 开头的 Skill 可按需使用第三方组件，不限于 Python 标准库。实际依赖、版本和部署条件须在各 Skill 的依赖清单、入口与自检中明确；允许使用不代表组件已安装或能力已实现。非 `tl-` Skill 继续遵守各自原有约束，独立运行、路径、归档清理和验收规则不变。维护要求见 [AGENTS.md](../../../AGENTS.md#tl-系列-skill-的组件依赖)。

- **document-navigation**：只有 `SKILL.md`；使用宿主已有的上下文、技能目录和读取/列目录能力，无脚本及 Python 依赖。所选格式 Skill 的执行条件另行自检。
- **general-writing**（原 `bank-writing`）：主要面向云端 Linux 容器的对话式文本写作，开发可用 macOS、Windows 或 Linux；包内无脚本、第三方包或办公软件依赖。按任务读取参考，精确长度用宿主已有能力只读计数，不能核验时如实说明。
- **tl-docx**：Python 3.10 及以上、`python-docx==1.2.0`（唯一直接依赖）及任务目录的安全文件操作。部署时提供该组件的上游依赖，所有 TL-DOCX 生产命令显式使用 `"<skill-root>/scripts/.venv/bin/python" -I -B`；该路径由真实入口定位，缺失则停止，不回退全局 Python、不自动安装。
- **tll-xlsx**：Python 3.10 及以上、Expat ≥2.6.0，直接依赖固定为 `openpyxl==3.0.7` 和 `pandas==2.3.3`。生产命令使用 `"<skill-root>/scripts/.venv/bin/python" -I -B`（禁止 `-S`），缺少指定依赖时停止，不自动安装。
- **wps**：Python 3.10 及以上，纯 Python 创建、读取、编辑与 RTF 导出仅用标准库；OOXML 读取另需 Expat >=2.6；二进制导出可选系统 LibreOffice。
- **et**：Python 3.10+。OOXML 另需 Expat 2.6+，可选 lxml。
- **ofd**：读取需 Python >=3.10、Expat >=2.6.0、内置 zlib 和安全文件操作能力；仅用标准库。OFD 写入服务暂不可用。
- **dps**：Python ≥3.10、Expat ≥2.6.0、zlib 及目录相对的安全文件读取，只向 stdout 返回内容。
- **pptx**：Python >=3.10 标准库，含 zlib、Expat >=2.6.0 及 POSIX 描述符相对安全 I/O；Linux 为目标平台，Windows 不支持，不依赖外部程序。macOS 上已有维护回归不等于目标 Linux 当前版本验收。
- **tl-pptx**：Python ≥3.10、Expat >=2.6.0、无跟随链接文件操作及 `skills/tl-pptx/requirements.txt` 声明的 7 项固定第三方依赖（使用 `"<skill-root>/scripts/.venv/bin/python" -I -B`，禁止 `-S`）。
- **skill-development-standards**：Python 3.10 及以上标准库（需系统 IANA 时区支持以生成规范版本时间戳）；零第三方包依赖。
- 上述明确为标准库实现的主流程使用 `-I -S -B`；`tl-` 系列按自身声明加载第三方组件，例如 `tl-docx` 使用 `-I -B`，不加屏蔽 site-packages 的 `-S`。WPS 二进制导出可选使用系统 LibreOffice；纯文本写作不需要 Python。

## 如何使用

将目标 skill 的**完整目录**交给支持 Agent Skills 的宿主加载；具体安装位置由宿主决定。也可以让代理先读取对应 `SKILL.md`，再根据任务读取其引用文档并调用脚本。含运行资源的 Skill 只复制入口或单个脚本会丢失必要模块和模板；`document-navigation` 的完整目录只有 `SKILL.md`。

收到上传文档时优先选择 `document-navigation`，在默认工作目录用 `ls -la` 核对附件后加载专业技能。禁止用 `read_file` 直接读取 DOCX、ET、PDF 等文档。独立 Markdown 不保证宿主先加载；格式 Skill 保留独立入口。

一次任务包含多份交付时，先列出全部目标，按依赖顺序完成生成或编辑、验收与收尾。答复前逐件核对实际文件和发布回执，整单汇总一次归档状态。只有全部请求件均核验归档成功时才使用全量成功提示。用户回复中的文件只写核验后的实际裸文件名，用纯文本逐件列出。

宿主返回的 `/large_tool_results/` 是结果引用，仅用宿主 `read_file` 按实际 schema 读取并核对覆盖；不交给 execute、cat、Shell 或 Python，不猜映射、不把路径掩码当真实路径。缺少读取工具或结果不完整时报告缺口并停止依赖。此约束不改变普通业务文件的读取规则。

对于 Skill 资源等普通路径，Deep Agents 等宿主的 `read_file` 路径属于读取后端，不必然是 `execute` 的实际文件路径。运行脚本前应确认两者映射，使用执行器可访问的实际路径；还须确认执行器当前目录为任务目录且输入可见。无法确认则停止，不猜路径或切换目录。此说明不改变宿主加载机制。

用户上传文件与待查交付物仅在已确认任务 `./` 顶层定位，优先附件映射和指定文件名；无映射仅列顶层候选，有歧义询问，找不到或指定位置不在顶层则报告，不递归搜索。此约定不改变内部归档、Skill 资源或程序原有输入安全边界。

模型给生成、导出、显式归档及归档重试传参时只填写裸文件名。脚本固定在宿主确认的任务根目录 `./` 写入；入口拒绝 `./文件名`、子目录、绝对、父目录及 Windows 路径，不自动截取 basename。输入路径保持原契约，内部归档 `output/{questionId}` 和受控临时工作区不变；不把内部目录或临时文件作为交付物。业务输入、输出和临时文件不写入 skill 安装目录。脚本和资源以实际读取的 `SKILL.md` 所在目录定位；任务数据使用任务目录内的相对路径。下文的 `<skill-root>` 是占位符，须从对应 Skill 主入口 `SKILL.md` 的真实 `file_path`（相对读取路径先按宿主确认的读取基准解析）去掉文件名确定并整体替换，不能取参考文档目录；无法定位时停止，完整路径须正确引用。`python3` 必须指向满足版本要求的解释器。

### 通用与专业写作（general-writing）

原 `bank-writing` 已正式更名为 [general-writing](../../../skills/general-writing/SKILL.md)，新增 7 份通用写作与语感按需参考（`workplace-general.md`、`new-media-content.md`、`business-proposals.md`、`technical-and-longform.md`、`english-and-bilingual.md`、`creative-and-public-speaking.md`、`humanize-and-style.md`），合并收敛了 `length-check.md`、`summary-and-imitation.md`、`business-topic.md` 三份碎片参考，并将公共操作页及月报/经营复盘解耦为通用与银行双模底座；新增 3000+ 字长文分阶段共创门控、个人风格锚定（Voice 画像）、轻协议/招投标偏离表及即发类干净正文+文末【待核与补充建议】分级交付，同时扩展支持 `tl-docx` 与 `tl-pptx` 双格式授权交接。

读取 [general-writing](../../../skills/general-writing/SKILL.md) 完成经营解读、构思、起草、改写、整合或审校。月报任务先判断是否需要新经营判断：根据数据总结表现、找亮点/拖累或增长机会，即使只要三句话，也读取 [独立月报参考](../../../skills/general-writing/references/monthly-report.md)；仅提炼原文结论要点走摘要，压缩并改写原稿走编辑，按已确认结论写工作总结才走综合写作。月报分析与成稿由独立参考完成；只在复杂分解需要时追加经营分析，不把纯摘要或润色升级为分析。

写作指导先核对受众、决策目的和证据，区分事实、假设、建议及已批安排；不以合规措辞粉饰风险，不套用未核验准入或制度阈值。文种最小要素与三级审校见[专业写作增强说明](../../../docs/maintenance/bank-writing/professional-writing-20261114.md)。

经营分析依次核对口径、比较基期、贡献与拖累、增长质量及用户需要的机会；区分数据事实、计算结果、原因假设与建议。批量表格计算按需由宿主定位已有 XLSX/ET 公开能力，保留来源、缓存和部分结果限制，不新增计算引擎或强制依赖。当前独立月报路线、合成演练与未验证范围见 [月报写作增强验收](../../../docs/maintenance/bank-writing/monthly-writing-20261114.md)。

非月报经营复盘按实际频率比较本期与前一可比期间，月报仍明确对比上月。常见邮件直接使用通用页的场景结构表；详细示例可选，客户服务/投诉专业内容按需追加。邮件示例均注明合成素材并保留审批、部署、收益与单据审查的证据边界，见[本轮精修验收](../../../docs/maintenance/bank-writing/period-email-refinement-20261115.md)。

摘要、参考范文仿写和先摘要再仿写按需读取专项参考；组合页只保留阶段与事实交接，不把范文摘要当成目标事实，也不保证素材已核实。范文与目标事实分开，摘要保留关键限定，严格篇幅实际计数，直接交付文本。

用户授权导出 DOCX 或转演示文稿 PPTX 后，将终稿、标题层级（或分页大纲与讲者备注）交给 `tl-docx` / `tl-pptx` 生成。经确认的无章节稿保留原结构。导出后按实际回执核对归档状态。目标技能不可用时保留正文并说明限制。[DOCX/PPTX 交接规则](../../../skills/general-writing/references/docx-handoff.md)

业务参考按实际证据区分金额口径、交易特征、审计状态与审批权限；制度、工时、会议、活动和项目排期示例不作统一规则，规划中的服务与接口不默认已部署。仿写可保留目标素材独立支持的同名实体与数值，不凭范文补事实。对外文稿核对承诺与披露边界，排名证据不自动证明宣传用语合法，共情也不代替责任认定。修订与合成任务验证见[参考证据边界验收](../../../docs/maintenance/bank-writing/reference-evidence-refinement-20261115.md)。

基于稳定版本的[草稿、正式稿与高压场景验证](../../../docs/maintenance/bank-writing/pressure-scenarios-20261115.md)覆盖一句话/无素材模板、关键缺口可见性、粉饰事实、越权赔付和跨任务污染，并配正常润色、建议与共情对照。保存9组13轮真实Codex合成输入输出与主代理评阅；仓库静态检查和真实DeepAgents未执行状态分别记录，本轮未增加写作规则或运行脚本。

前次多轮编辑升级的同素材新旧执行、匿名评阅和读者检查见[写作评测记录](../../../tests/bank_writing_upgrade_evaluation/summary.json)，结果包含持平与退步。摘要与仿写三路径的完整输入输出、计数和内容检查、独立评阅及本地分发校验见[专项评测记录](../../../tests/bank_writing_summary_imitation_evaluation/summary.json)。两组记录均限于虚构场景，不等同于宿主自动触发验收；当时在 macOS 实测，云端 Linux 与 Windows 未验证。

描述调整时的独立选择模拟见[描述评测记录](../../../tests/bank_writing_description_evaluation/summary.json)，不代表宿主自动注册或触发验收。当前入口还包含按任务直达参考与归档交接约定；纯文本写作本身不触发文件归档。

[错别字核稿](../../../skills/general-writing/references/typo-review.md)和[党建核稿](../../../skills/general-writing/references/party-building-review.md)均可独立使用；混合核稿先逐段查基础文字，再只核相关党建句段；普通起草不预载。党建核稿还对照《人民日报》、学习强国所载正式文件和新华社通稿，核对主体、动词、引语归属及稿件所指的年份。能裁定的给出处和最小修改，原文不足的保留原句并指出待核段落。专项按需读取，无需运行脚本。[党建核稿规则](../../../skills/general-writing/references/party-building-review.md) · [原文出处](../../../docs/skills/general-writing.md#党建核稿的原文依据)

### 多源表格填报

[tll-xlsx](../../../skills/tll-xlsx/SKILL.md) 内置 `workflow` 引擎，在进程内直接完成“来源表 + 已有目标模板 → 指标映射 → 聚合与期间比较 → XLSX 副本”，并通过 `run_xlsx_task.py` 统一核验 AI 声明、发布、归档与清理，由 `same_turn_edit_ready` 标明能否同轮续改。需要交付逐格溯源文件时加 `--audit AUDIT.json`，与 XLSX 一起验收。需要发现单文件全部表名时先用 `workflow names` 续读；结构/表头定位使用有界 `workflow inspect`，再按需读取计划契约；`plan` 在内存试算，`apply` 才写入最终文件并归档。若来源包含 `.et`/`.ett` 文件，先由 `et` 通过 `et_cli.py run <文件.et> --profile full --output <临时裸文件名.json>` 导出完整只读 JSON（不加 `--delivery`，不用分页视图），再交给 `tll-xlsx` 消费并在结束后按临时文件规则清理。简单建表或单表读取不加载 `workflow`。

支持受控 one-to-one/many-to-one 维表补列后按键聚合，匹配唯一目标键；可配置业务勾稽与容差、缺期和空值政策，默认失败阻断、显式降级保留 partial。明确单位、期间、重复键、空值、小计及缓存政策；不支持任意明细级多表连接或原生ET写回。未知/数据性 partial、模板不支持公式、未刷新图表/透视/外链缓存均不得作为完整成功交付。模型负责业务语义，脚本不凭列名猜测口径。

合成集成回归见 [工作流测试](../../../skills/tll-xlsx/scripts/test/test_xlsx_workflow.py) 与 [ET 交接测试](../../../tests/test_et_xlsx_workflow_handoff.py)；历史拆分阶段验证记录见 [初次验证记录](../../../tests/table_workflow_validation.json)、[针对性复核](../../../tests/table_workflow_review.json) 与 [本轮增强记录](../../../tests/table_workflow_quality_validation.json)。这些历史记录只代表当时 macOS 上的源码与公开 XLSX 样本，不代表 Linux、Windows、WPS/Excel 软件视觉或宿主 token 节省验收。没有修改已有发布ZIP。

### XLSX

唯一工作簿入口 `tll-xlsx` 可处理其支持的 XLSX/XLSM 和 CSV/TSV 操作，使用固定依赖的预置解释器。读取先自检，通过后使用工作目录中的文件名。大表按回执中的 `next_arguments` 续读，公式缓存按原文件保存值解释。

```sh
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/xlsx_cli.py" run check
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/xlsx_cli.py" run read "input.xlsx"
```

新建和受控编辑沿用目标 Skill 的 stdin 规格、交付回执和归档约定。核对实际文件名、公式计算状态及归档结果。 [TLL-XLSX 主入口](../../../skills/tll-xlsx/SKILL.md)

已有创建或修改规格文件时，可用标准 CLI。先运行 `check --write`，再传入规格文件名、交付文件名和声明选项。固定模板使用 `--ai-notice-cell 工作表 单元格`。

```sh
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/xlsx_cli.py" run create "report.json" "report.xlsx" --ai-notice
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/xlsx_cli.py" run edit "input.xlsx" "patch.json" "edited.xlsx" --ai-notice
```

### DOCX

`tl-docx` 用于读取、创建以及在副本中受控编辑 DOCX。仅读用 `check`，创建或编辑前加 `--write` 检查写入条件。普通读取返回有界内容。修改指定 run 的文字或格式前，使用 `read --details` 取得定位及原值，再按受控编辑契约核对结果。 [TL-DOCX 主入口](../../../skills/tl-docx/SKILL.md) · [受控编辑](../../../skills/tl-docx/references/edit-copy.md)

```sh
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/tl_docx.py" check
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/tl_docx.py" read "报告.docx"
```

### WPS 文字（.wps/.rtf）

独立入口见 [wps](../../../skills/wps/SKILL.md)。简单读取、含署名和日期的通知创建及按段落号修订只需主入口；其他任务按操作直达参考，不递归预读全部指南。支持读取受限的 WPS 文字/RTF、内容重排编辑，以及生成 RTF 文档（可使用 `.wps` 后缀）和将 DOCX 导出为 WPS 兼容格式。生成结果默认使用 `.wps` 后缀，用户显式请求 `.rtf` 时保留；内容仍是 RTF 流，回执明确标注，不能称为金山原生 WPS 二进制。首次操作按任务类型分别自检：

```console
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/read_wps.py" --check
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/run_wps_task.py" check
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/export_wps.py" check
```

默认 content 返回全文结构 JSON；纯文本、大纲或章节切片须显式 --reading-mode standard，不能当全文；RTF 全文纯文本按顺序包含表格，JSON 的 text 保持段落口径，表格及顺序见 tables/blocks；超限及不支持的筛选不会静默冒充完整结果。可选 `--max-output-bytes` 为有界视图增加真实 UTF-8 JSON 字节预算，保留完整诊断及源绑定续读，详见 [有界读取](../../../skills/wps/references/bounded-reading.md)；创建命令和共同边界见 WPS 主入口，编辑/导出按需加载其直达参考；仅创建支持 `--compact-receipt`，不省略现有 partial/警告。文字入口仅处理受支持的文字文档。纯 Python 工作流无需第三方包；系统安装 LibreOffice 时可选择二进制导出后端。读取及导出退出码 3 表示 `status=partial`，须保留已读内容、降级原因和缺口诊断。输入按内容识别，`.doc` 内装 RTF/OOXML 仍可读取；创建/重排/纯 Python 导出只写 `.rtf/.wps`，`.doc` 必须实际取得 MS-DOC 字节。`auto` 仅对 `.wps` 允许明确标记的 RTF 回退；检查与回读不能证明视觉或原生格式完整性。

格式核稿使用 `--profile review` 获取 MS-DOC 文档和分节基线、角色主格式、偏离及专项证据；使用 `--profile review-details --paragraph-range START:END` 追查指定段落和字符 run。两者均可无损续读并保留未确认项。 [核稿读取契约](../../../skills/wps/references/review-reading.md)

默认 content 保留 MS-DOC 的表格分组、可确认的横向和纵向合并、绘图文字及组内文本框关联；图表保存值默认读取；直接段落属性和 PNG 须显式 `--reading-mode maximum`。`binary_images` 返回存储 PNG 元数据，显式加 `--include-image-bytes` 可取得有界原始字节。`binary_charts` 返回可定位的图表缓存及缺值范围，外部工作簿只记录引用状态。 [最大化读取](../../../skills/wps/references/reading-assessment.md#最大化读取模式) · [图表缓存](../../../skills/wps/references/binary-shapes.md#存储图表缓存)

WPS 图表读取新增保存值展示：按分类索引对齐原始数值与简单百分比/小数格式，逐字段报告缺失，保留缓存来源和未刷新标记。不得自动访问外部工作簿、反算缺失计数或把存储系列当成已验证的视觉系列；不做图片 OCR。合法内嵌 XLSX 可按明确单行/列引用补读已存值，不覆盖图表缓存；外链、缺失单元格和不支持格式保持明确缺口。

WPS CLI 默认 content 返回精简有用内容，显式 `--profile full` 保留详细结构；Python `read/read_bytes` 保持原机器接口。content 默认有界读取支持的二进制及 OOXML 图表保存值，跳过 PNG 和非必要布局明细；maximum、standard 显式选择时维持原详细输出。OOXML/RTF 按结构返回正文与表格顺序，不按文字盲删重复；二进制存储文字与结构表格仍可能重复。修订存储视图不混入当前正文，无法确认当前视图则明确 partial。两种全文模式均支持无损分片，游标绑定源、模式和投影；片段须收齐重组。仍完整解析，CFB 流物化及 OOXML/RTF 双视图尚未优化，不宣称流式解析或内存/Token 降幅；不做 OCR、渲染或缓存重算。创建/编辑/导出内部回读保持 standard。

读取容错：OOXML 主文按合法包关系定位；独立附加部件损坏保留正文和其他可读内容，standard 未请求的关联文字明确提示。公式、未知块内容与损坏位置保留诊断。MS-DOC content/maximum 对已分类的独立映射/文字损坏返回部分结果；安全、资源及共享结构错误不放宽。content/maximum 支持完整 JSON 或 [全结果无损分片](../../../skills/wps/references/maximum-pagination.md)，不把仅正文分页当完整附加区域读取。

WPS 新建公文与 TL-DOCX 使用相同的默认页边距，上下 25.4 mm、左 31.7 mm、右 26.2 mm。正文使用仿宋 16 pt 与 Times New Roman、固定 28 pt、首行缩进 2 字、段前段后 0 pt。默认页眉页脚留白并关闭页码。未明确要求新页时自然分页，保留用户显式配置。RTF与OOXML不是同一格式，不保证字体回退或跨阅读器分页一致；现有DOCX→RTF导出不解析完整样式继承，不作为统一排版的捷径。仓库公文预设回归见 [测试](../../../tests/test_wps_docx_official_parity.py)，350项历史测试结果、缓存告警与未验证范围见 [排版对齐记录](../../../tests/wps_docx_official_alignment_20261104.json)。后续 DOC 回读与格式匹配修复的377项 WPS、2项对照测试、8份已有输入回归及真实二进制导出未通过的范围，见 [导出契约验证](../../../tests/wps_export_contract_validation_20261104.json)。默认 `.wps`、显式 `.rtf` 的命名与回读回归见 [后缀验证记录](../../../tests/wps_default_suffix_validation_20261104.json)。

### WPS 表格（.et/.ett）

CLI 默认有界内容读取 `et_content_page_v1`（100条记录，字符/UTF-8字节均32768），显式 `--all-content` 使用完整 `et_content_v1` 投影，超出 stdout 预算时以 `--output` 导出；默认页及可续读记录保留文字、保存值、缓存状态、数值含义、合并、批注/超链接和覆盖诊断，省略样式/绘图/原始二进制证据。需要原始完整 schema 时用 `--profile full`；Python API、分析与跨技能协议仍默认原 schema，不将内容投影作为原工作簿交接。BIFF 内容路径不构造不必要元数据 hex，安全扫描与预算不省略；其余路径仍完整解析后投影；默认分页每页仍重扫，不承诺普遍降低解析内存或时间。续读优先安全逐参数使用页内 `next_arguments`（同一原输入，保留entrypoint/mode/范围/预算），手动时显式使用 `--content-page --cursor`；旧视图参数未带 `--content-page` 时保留原 `wps_read_view_v1`。

真实扩样（2026-11-12）：通过 Edge 新下载五个政府发布方的 8 份 ET 原件，599 个非空保存值（含 83 个缓存）、712 个空白及 102 处合并核对一致；发现并修复一处共享公式 cUse=0 的兼容性缺口，保存值未丢失。详见 [本轮审计与限制](../../../docs/maintenance/et/edge-real-samples-20261112.md) 与 [专项修复](../../../docs/maintenance/et/shared-formula-zero-use-20261112.md)；这不是完整格式或 WPS 版本认证。

独立入口见 [et](../../../skills/et/SKILL.md)。离线提取工作表、单元格保存值与公式缓存；使用实际文件结构识别 BIFF8 或 OOXML 子集。支持候选表头区域预览，还可对指定区域按物理行号排除行、筛选、排序、去重、做列统计和分组汇总，并返回统计质量报告，输出派生 JSON；不重算公式，不修改原表，也不转换办公文件。可安全定界的非单元格元数据异常保留证据并继续；损坏图表和重复数据段恢复明确可读值，同时报告覆盖歧义，图表缓存不冒充单元格。BIFF8 Note 批注与 HLink/HLinkTooltip 元数据分别返回在 comments/hyperlinks，目标不解析、不跟随。重叠合并不阻断普通统计；加密、安全和硬资源边界仍保留。概况大诊断可显式摘要，不能代替完整读取。当前实现、xlrd 样本对照与验收限制见 [兼容读取补强记录](../../../docs/maintenance/et/compatibility-recovery-20261111.md)。

```console
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/read_et.py" --check
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/read_et.py" ./input.et
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/analyze_et.py" --check
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/analyze_et.py" ./input.et --sheet "数据" --range A1:D8 --preview
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/analyze_et.py" ./input.et --sheet "数据" --range A1:D100 --header-rows 1
```

尚不确定表头时，先用 `--preview` 查看明确矩形内的物理位置、空白/缺失、保存缓存与合并锚点，再选择表头和数据范围。预览返回独立 `et_table_preview_v1`，不推断表头、不填值、不计算统计；默认最多 10 行，分页和遗漏见 [表头区域预览](../../../skills/et/references/table-preview.md)。

区域内穿插已确认的小计、总计或重复表头时，可在 `--query` 的 JSON 中用 `exclude_rows` 列出原始物理行号；不自动识别这些行。排除项必须位于所选数据行内，结果保留原始行号和单独的排除计数；被排除的合并锚点不会向其他行填充标签。选区诊断与最终匹配数据数量分别报告，排除行不会隐藏源 partial。

分析默认排除公式参与计算；显式选择缓存政策才使用已保存缓存，错误或缺失缓存保留诊断，不补零。合并区域默认不填充；可显式填充普通文本标签并记录来源，数字和公式标签不扩散。统计覆盖全部匹配行，行与分组预览有界，源 partial 不升级为完整成功。筛选、排序、去重、分组等查询及限制见 [统计与结果表处理](../../../skills/et/references/table-analysis.md)。

基础表头和统计可按入口直达 [基础统计](../../../skills/et/references/basic-statistics.md)，复杂筛选/排序/分组再读完整查询参考。读取、预览和分析可选 UTF-8 字节预算；分析分页保留全区域统计、质量分母、覆盖及绑定游标，不以返回页缩小计算范围。

分析的 `quality_report` 覆盖全部匹配数据，报告数值纳入/排除分母、缺失与缓存状态、有界位置样本、表头标签及分组覆盖；样本截断不缩小统计范围。它是事实诊断，不是业务正确性评分，也不证明公式缓存最新；仍需保留源 partial 和选区诊断。字段与边界见 [统计质量报告](../../../skills/et/references/table-analysis.md#统计质量报告)。

退出码 0 表示当前声明范围的操作完成；退出码 3 保留结果，读取/预览保留源诊断，分析同时保留源诊断和 `analysis_issues`；退出码 1 表示读取、查询或资源失败，退出码 2 表示参数错误。

### OFD

独立入口见 [ofd](../../../skills/ofd/SKILL.md)。 CLI 默认返回正文投影（`ofd-body-2`，省略模板层与诊断样例，可靠行边界用换行分隔），Python `read_ofd()` 与显式 `--reading-format content` 保留原字段及默认 all，省略文档/页参数时从第1文档第1页开始；按页总数和游标继续。旧结构调用迁移到 `--view full` 或 `read_ofd_structure()`；`--capabilities` 返回接口版本2。宿主以 `execute(command=...)` 提交完整命令。先运行自检，再在任务目录按页提取正文和页码；用户明确要求结构时才使用 full。正文保留短提示、计数及有界缺口分类，逐条诊断按需读取，不恢复页面或语义阅读顺序：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_ofd.py\" --check")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_ofd.py\" './input.ofd'")
# 仅明确要求结构时：
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_ofd.py\" './input.ofd' --view full")
```

普通读取与同页游标续读由 OFD 主入口自包含指导；结构、复杂来源/故障处理按任务加载，只有明确保存并交付 JSON 时才读取 task-delivery 参考。字符统计与本轮验证见 [OFD 提示词精简记录](../../../docs/maintenance/ofd/prompt-loading-20261118.md)，不代表真实宿主 Token 实测。

OFD 创建、生成、编辑等写入服务暂不提供。已有文件的读取与分析保留；源码中的生成实现、字体和历史证据仅供后续恢复，不属于运行包。旧 ZIP 不会自动改变，部署时应更换为按当前清单新建的只读运行包。

OFD 离线运行包由统一工具构建到 `dist/runtime/ofd-runtime-<version>.zip`；完整目录独立安装，不依赖相邻 Skill。版本化 ZIP 按现有 `.gitignore` 规则不纳入版本控制，源目录和 README 是维护入口。

### PPTX

独立入口见 [pptx](../../../skills/pptx/SKILL.md)。普通读取直接从入口执行；创建才加载 [创建参考](../../../skills/pptx/references/creation.md) 和输入契约，结构字段或续读按需加载对应参考，不递归预读。在满足其环境约束的解释器中先自检。用户上传文件只在任务目录顶层定位，文件名含空格时作为一个参数引用；配置中明确引用的 SVG 和图片可使用安全的任务相对路径：

```console
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" check
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" inspect "input.pptx" --summary
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" inspect "input.pptx" --slides 1-3 --notes omit
```

`inspect` 默认保留原文字/备注字段，并返回受支持的结构化表格和图表保存值及内容缺口；缓存不等于最新数据。选页、备注省略与字节预算仍全包验证。默认整页续读，单页过大明确失败；显式 `--within-slide` 返回可无损重建单页 JSON 的有界片段，不可独立解析或当全文。续读须原样传回 `--cursor` 并重复原选项。有限 PNG 零填充兼容需显式启用，结果保留 partial 并退出 3；不是对任意损坏文件的恢复。创建只接受声明的 SVG/配置子集并拒绝覆盖，不代表任意 PPTX 编辑或视觉验收。详细接口见 [PPTX 文档](../../../docs/skills/pptx.md)。

### 交付物归档与受控清理

Word、WPS 与工作簿的连续修改以当前用户消息及其 `questionId` 为界，在 `./` 处理工作稿。逐个文件以最后一次写入回执的实际 `output` 和原始发布 `sha256` 为准。Word 和 WPS 在编辑参数中用 `--expected-input-sha256` 绑定该摘要。`same_turn_edit_ready=true` 确认本轮台账归属，编辑范围由各 Skill 的契约决定。跨轮首次编辑保留交接原件并另存修订稿。

TLL-XLSX 同轮继续修改同一份成果时，默认用 `--continue-edit` 更新同名工作稿及其归档。归属或摘要未核验通过时暂停续改并核对回执。同轮另存仅用于用户明确要求副本或交付独立成果。

最新工作稿已发布但归档失败时，告知用户该状态，再用原回执文件名和摘要单独补归档；重试使用当前 `questionId`，不回填旧轮。`cleanup_complete=false` 时只处理本轮明确归属的残留，不重做生成。工作区的旧版账本不自动迁移或删除。独立新建和导出仍使用各入口原有命名规则。详见[连续编辑与归档恢复](../../../docs/maintenance/artifact-lifecycle/document-revisions.md)。

文件型 Skill 使用随包入口归档并收尾。自动归档和补归档逐件使用原始发布 SHA-256，先校验主文件和完整暂存副本，发布后再核验。原名更新还须匹配已登记的编辑版本和候选身份。整批归档尝试结束后清理本轮拥有的临时文件。已核验归档保留成功状态，清理失败单独报告。补归档传实际裸文件名和原回执摘要，多个文件按顺序各传一个 `--sha256`。跨表工作流通过声明支持发布摘要的 XLSX 提供方归档两份最终文件。回执分别保留最终清单、是否尝试、归档状态、核验结果、机器消息、用户提示及清理状态，业务入口沿用各自退出码。TL-PPTX 与跨表工作流自行创建临时输入时，使用各自随包的 `lifecycle.py` 登记、封存和清理。独立公共包已退出运行分发，代码来源和迁移范围见 [下架说明](../../../docs/maintenance/artifact-lifecycle/retirement.md)。

失败、部分成功或归档结果未确认时，默认回执中的 `archive_diagnostics` 给出已知原因。按原因条目的文件名和中文 `message` 说明实际发生了什么，不能确认具体原因时明确说明。批次原因可覆盖整份清单。

用户回复以纯文本列出已核验的实际裸文件名，并说明真实归档状态和已确认的失败原因。文件生成与归档路径、任务 ID、原始摘要、回执和日志留给模型核验或恢复。禁止将这些内部信息写进回复或链接目标。归档回复中不把文件名做成链接。

### Skill 开发规范与检查器（skill-development-standards）

用于开发、审查与发布 Skill。主入口见 [Skill 开发规范](../../../skills/skill-development-standards/SKILL.md)。

首次检查前确认目标目录及 `SKILL.md` 可读，执行下列两项只读自检；两条均须退出 0，第一条输出 `environment-ok`，第二条显示用法。使用已确认的 Python 3.10+：

```console
python3 -I -S -B -c "import sys; assert sys.version_info >= (3, 10), 'Python >=3.10 required'; print('environment-ok')"
python3 -I -S -B "<skill-root>/scripts/check_skill.py" --help
```

以下示例在已确认的仓库根目录执行，对指定 Skill 目录进行严格结构检查（检查 `<skill-root>` 资源路径规范、YAML 标头、依赖声明、文件名规范与链接有效性）：

```console
python3 -I -S -B "<skill-root>/scripts/check_skill.py" skills/tl-docx --strict
```

运行检查器自身的单元测试：

```console
python3 -I -S -B -m unittest discover -s "<skill-root>/scripts/test" -p 'test_check_skill.py' -v
```

## 能力边界

- **PPTX**：受限 SVG 创建可编辑的原生对象，支持 PNG/JPEG、有限图表、表格和公式；可读取 Transitional PPTX 子集的文本、备注、结构化表格及图表保存值并检查包结构，内容缺口单独诊断。不提供任意既有 PPTX 编辑、完整格式导入或桌面显示验证；创建拒绝覆盖同名文件，归档由随包运行时自动完成。
- **XLSX**：原生编辑仅支持受控单元格操作，不支持任意结构编辑；不直接读取 WPS 专有格式，ET/ETT 使用 [et](../../../skills/et/SKILL.md) 技能。其 BIFF8 子集、样本清单与验证记录见 ET Skill；公式读取的是保存缓存，不重算。
- **WPS**：读取受支持的 WPS 文字/RTF，并可生成 RTF 文档（可使用 `.wps` 后缀）、受控编辑及 DOCX 兼容导出；RTF 流不是金山原生 WPS 格式，不承诺无损编辑或页面视觉还原。未知私有记录、加密、损坏结构与资源错误按入口契约拒绝并报告。
- **ET**：支持 .et/.ett 的 BIFF8 与 OOXML 有限读取、表头区域预览，以及按物理行号排除行、区域筛选、排序、去重、列统计和分组汇总，并提供统计质量报告；保留源 partial 与缓存缺口，不自动识别表头、小计或总计，不认证业务正确性。处理的是保存值与派生 JSON，不重算公式、不写回原格式或转换办公文件，不将有限子集表述为完整格式支持。
- **DOCX**：支持受控的生成和编辑子集，不提供任意复杂文档的排版还原、页面预览或 PDF 导出。WPS 文字由独立 wps 技能提供，ET/ETT 由 et 技能提供。
- **失败立即清理**：生成或编辑失败、子进程超时同样立即清理本轮中间辅助文件与清单，不因待重试保留临时材料；重试需从原始输入重新发起。
- 更详细的限制、错误处理、验收和中间文件清理规则以各 skill 的 `SKILL.md` 为准。

## 版本规则

所有 Skill 的 `version` 使用带引号的 `YYYYMMDD.HHmm.ssff` 时间戳，末四位表示秒和百分之一秒。以当前纽约时间（`America/New_York`）的日历时间加 12 小时，跨日时日期同步进位。例如原时间 `2026-10-22 18:08:11.20` 生成 `20261023.0608.1120`。每次维护目标 Skill 时更新其版本；同批修改可共用一个采样时间。

使用 Python 3.10 及以上生成版本（需要系统可用的 IANA 时区数据；缺失时报告环境问题，不回退到机器默认时区）：

```python
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

now = datetime.now(ZoneInfo("America/New_York"))
shifted = now.replace(tzinfo=None) + timedelta(hours=12)
version = shifted.strftime("%Y%m%d.%H%M.%S%f")[:-4]
print(version)
```

这是日历时间加 12 小时的版本编码，不是时区转换。检查器验证格式与日历合法性，不验证历史版本与当前时刻相等。规则及校验逻辑由本项目维护，已不同于最初迁移的来源版本。

## 开发验证

维护中的业务主流程保持各自声明的依赖边界，不将维护工具依赖混入独立包。每次功能或代码优化，必须检查并同步相关 README、docs、架构/流程图、示例和验证记录，核对 description、正文、引用说明、依赖及实际 CLI 行为；无需文档变更时说明已检查及原因，不强制无关改动。结构检查不能替代能力与证据核对。

本地可用 `python3 -I -S -B tools/precheck.py` 检查工作区改动；可选 `--skills <名称...>`、`--all`、`--with-tests` 和 `--json`。Pylint 不可用时报告跳过。分层回归 `tools/run_all_tests.py` 默认串行，可用 `--jobs 4` 并行；未运行的依赖层仍须核对 `not_run`。

从仓库根运行文档防漂移检查及其回归：

```console
python3 -I -S -B tools/check_project_docs.py
python3 -I -S -B -m unittest discover -s tests -p 'test_project_docs.py' -v
git diff --check
```

检查覆盖当前 Skill 清单、导读版本、仓库内相对链接与锚点；不联网验证外部链接，不执行全部示例，也不代替 Mermaid 解析、图意审阅或业务测试。

仓库维护约定见 [AGENTS.md](../../../AGENTS.md)。新建、修改、导入、迁移或发布 skill 前，先读取 [Skill 开发规范](../../../skills/skill-development-standards/SKILL.md)。规范附带标准库检查器和测试；`.agents/skills/skill-development-standards` 通过相对符号链接指向同一份规范。

规范及检查器从本地 `skills` 项目迁移；本项目已增加时间戳版本校验，并为规范补充了“执行环境约束与首步自检”章节。使用 Python 3.10 及以上，从仓库根目录检查本次维护的目标，例如：

```console
python3 -I -S -B skills/skill-development-standards/scripts/check_skill.py skills/tl-docx --strict
python3 -I -S -B -m unittest discover -s skills/skill-development-standards/scripts/test -p 'test_check_skill.py' -v
```

各 Skill 自带测试位于 `scripts/test/`，生产流程不调用测试。仓库维护可使用 `tools/run_skill_tests.py <测试目录> [更多测试目录…]`：显示各目录的发现数量，零发现、导入错误或测试失败均返回非零；一次传多个目录时各开独立 Python 进程，避免同名模块互相污染。下列标准库 unittest 命令用于源码维护；业务运行包不携带测试，独立安装由仓库发布验收从包外驱动。开发规范 Skill 保留其流程必需的自测，避免删减维护能力。跨 Skill 集成及仓库适配器测试留在仓库 `tests/`。

在仓库根目录运行 ET 自带测试：

```console
python3 -I -S -B -m unittest discover -s skills/et/scripts/test -p 'test_*.py' -v
```

ET 与 WPS 都有名为 `read_wps` 的模块，不要在同一个 Python 进程里对两者连续调用 `unittest.discover`。可以从仓库根目录一次启动两套：

```console
python3 -I -S -B tools/run_skill_tests.py skills/et/scripts/test skills/wps/scripts/test
```

TLL-XLSX 依赖固定版本的第三方库，使用预置了该依赖组的 Python 3.12 环境并保留 `-I -B`（不加 `-S`）。从仓库根目录运行源码回归：

```console
uv run --locked --group tll-xlsx --python 3.12 python -I -B tools/run_skill_tests.py skills/tll-xlsx/scripts/test
```

DOCX 与 TLL-XLSX 源码回归分别使用各 Skill 声明的预置依赖，在仓库根目录执行。TLL-XLSX 项目组固定为 `openpyxl==3.0.7` 和 `pandas==2.3.3`。

```console
python -I -B tools/run_skill_tests.py skills/tl-docx/scripts/test skills/tll-xlsx/scripts/test
```

PPTX 从仓库根目录运行隔离环境回归；要求满足其 Linux/Python/Expat 与描述符操作条件。测试覆盖的结构与内容不等于桌面软件显示或真实宿主触发验收：

```console
python3 -I -S -B tools/run_skill_tests.py skills/pptx/scripts/test
python3 -I -S -B tools/run_skill_tests.py tests/pptx
```

PPTX 的历史 Linux 基线验证记录见 [标准库 PPTX 验证记录](../../../tests/pptx/verification.json)：92 项回归（新增 26 项）、严格结构检查，以及开发阶段独立读取器的内容核对。桌面视觉、真实业务样本、Windows 与专用宿主触发未验证；开发核对工具不属于运行依赖。

## 迁移来源与许可

`pptx` 以 `JohnParken/ppt-master` v6.8.0、提交 `5e8856be0da8e6bc85c4aa28acc614478f7b7137` 的转换子集为基线，保留上游 MIT 及形状数据的原始许可与通知；范围见 [PPTX 来源说明](../../../skills/pptx/references/provenance.md)，逐文件来源记录见 [上游迁移清单](../../../tests/pptx/upstream_manifest.json)。
本次从 v6.5.0 迁移文字度量与基线、图表样式及跨页包名分配、合并表格样式和公式备用显示，并同步只读与资源预算边界。运行仍仅需 Python 标准库；完整上游的浏览器、来源转换、图片 API、模板回填与动画工作流未移植。

本次于 2026-10-23 从本地相邻项目复制，首次迁移保留原目录名称及 skill 内部文件内容，排除系统缓存文件；随后将本仓库的 `minimax-xlsx` 更名为 `xlsx`，同步更新名称和路径引用，脚本及资源内容不变。复制的是来源项目**当时的工作区内容，包含未提交修改**，不是对应提交的纯净快照。来源仓库当时的 HEAD 仅供追溯：

| 本地来源项目 | HEAD |
| --- | --- |
| `minimax-skills` | `c76df1161a0ae889604da6db9d1ecb90bf12f687` |
| `skills` | `0f0895690dfde8c203e6c2f5dbbac5a2615faf5e` |

`xlsx` 声明采用 MIT，来源项目的许可文本保存在 [licenses/minimax-skills-MIT.txt](../../../licenses/minimax-skills-MIT.txt)。`skills` 来源项目的 README 将 DOCX 等文档 skills 描述为 source-available；本次本地 DOCX 目录没有独立许可证文件，未为其补写或推定新的许可证。本仓库不以单一许可证覆盖两个来源。

## 当前办公格式范围

| 后缀/输入 | 读取 | 生成或编辑 | 验证与边界 |
|---|---|---|---|
| .pdf | tl-pdf 按目录和关键词定位，读取正文、表格、表单及批注 | 只读 | 默认 32 KiB JSON，支持单页 PNG 和预装 Tesseract OCR |
| .dps/.dpt/.ppt/.pot | dps 按实际 CFB/MS-PPT 或 Transitional PresentationML 结构读取当前页及备注 | 只读 | 32 KiB JSON 分页，返回缓存来源与具体内容缺口 |
| .pptx | Transitional 子集文本、备注、结构化表格、图表保存值与内容缺口 | 从受限 SVG 新建原生 PPTX；不编辑现有文件 | 标准库结构验证及内容回读；PNG/JPEG、有限图表/表格/公式；无桌面视觉验收 |
| .docx | 正文、显式结构和复杂报告元素 | 生成及受控编辑；标准入口定点防同名递增版本命名，失败立即清理中间文件 | 原生行为回归；图表为保存值，实际排版由客户端决定 |
| .dotx | ZIP/XML读取 | 同后缀定点编辑，不生成DOTX | 规则受控，不以改后缀转换 |
| .xlsx | 原生读取与分析 | 新建、导出和指定新名的写入遇工作区重名即拒绝。同轮受控续改更新原名及其归档。跨轮首次同名编辑保留交接件并生成修订副本 | 计算覆盖公式子集 |
| .xlsm | 原生读取 | 保留宏包的受控编辑 | 不执行宏、不创建宏工程 |
| .csv/.tsv | 数据读取与交换 | 按已实现数据导出路径交换 | 无工作簿样式/结构保真 |
| .ofd | 1.0/1.1/1.2 XML 结构、存储文字、页资源与复合引用 | 暂不提供创建、生成或编辑 | 无 OCR、格式转换或页面渲染；不作全文/视觉或全规范认证 |
| .wps/.rtf/.doc | 按真实 RTF、MS-DOC 或 OOXML 结构读取有限子集 | 新建/重排及纯 Python 导出只写 .rtf/.wps；.doc 导出需 LibreOffice 实际生成并核对文件格式签名 | 输入读取不按后缀拒绝可靠内容；RTF 不是二进制 DOC 或金山原生 WPS；不承诺完整格式或视觉还原 |
| .et/.ett | et 按实际结构读取 BIFF8/OOXML 有限子集及保存值/公式缓存；支持表头区域预览、按物理行号排除行、区域筛选、排序、去重、统计、分组汇总及质量报告 | 只读预览或分析输出派生 JSON；不生成、编辑或转换办公文件 | 不自动识别表头、小计或总计；质量报告不认证业务正确性；公式默认排除，显式使用的缓存未证明最新；保留 partial，不写回原表 |
| 约定schema的.json | 配置、读取结果、分析衔接 | 按各入口固定schema写出 | 非任意JSON编辑器 |

仓库没有 ODT/ODS/ODP 专用技能或通用转换器；PPTX 的新建与读取仅覆盖上表明确子集。旧 DOC 的有限 MS-DOC 文字子集由 wps 读取；ET/ETT 的 BIFF8/OOXML 表格子集由独立 et 读取，不因此扩大为通用旧式 XLS 支持。外部同名软件生成的真实DOCX/XLSX仍按原生格式处理。后续优先补充有合法来源的真实样本与独立内容预期，再按实际办公需求规划 PDF、PPTX 扩展等能力；不要通过后缀或依赖推断已支持。

当前技能的正反与混合选路场景见 [当前人工边界期望](../../../tests/skill_selection_current_cases.json)，它不是模型准确率。旧四技能的 [固定正反例](../../../tests/skill_selection_cases.json) 与 20 项选择模拟保留为历史证据，不作为当前源码或真实宿主自动触发验收。

OFD 政务原件相关验收证据已因既有 Library scope 拒绝撤回，不计为有效授权验收。此前本批 OFD ZIP 含该项派生元数据和说明，不应使用，保留但停止交付；仅从清理后的源码重建新的本地 OFD 包，不读取旧 ZIP，不上传。其他合成回归与允许样本证据单独保留。


## 自检与执行结果回传

自检成功仅证明相应环境或结构检查通过，不等于文件已生成或产物已验收。各入口保留原文本/JSON契约，环境检查增加明确范围标记 `check_kind=environment artifact_validation=not_run`。保留同次调用的可见输出、状态、退出码和截断信息；输出缺失或状态不明时如实报告，不把非零退出的结果丢弃。

宿主可能分别回传 stdout/stderr，也可能合并或添加状态文字；不要假定通道、字段或包装格式。先核对工具执行状态、可见退出码和截断，再按对应入口的契约判断业务状态、partial 与覆盖；工具调用成功不等于进程或业务成功。仅在能可靠分离且确认完整时解析 JSON，无法判断就停止依赖操作并报告。不要为了补日志盲目重跑写操作。宿主提供的虚拟结果路径只能通过其指定的读取工具访问，不能当成本机 Shell 路径。`print` 不保证宿主或模型收到输出，也不改变现有机器可读接口。

大结果先选对应入口实际提供的有界视图，逐段保留来源身份、游标、覆盖、遗漏及 partial；仅在支持续读且来源未变时继续。投影、预览和截断不是全文。OFD `reading` 支持按文档/页范围和模板来源筛选，以绑定输入哈希、范围及筛选条件的游标续读长文本；选中页仍在内存，未选XML内容不在该视图的检查范围。

仓库维护与接入可用 [run_skill_check.py](../../../tools/run_skill_check.py) 执行固定自检入口并输出独立回传 JSON；[入口清单、用法及边界](../../../docs/check-execution.md)列出全部 Skill 和未验证范围。该适配器不随独立 Skill 发布，不安装或修改项目专属 execute 工具；原 Skill 命令仍可直接执行，宿主按原生接口回传。

适配器登记的标准库环境自检标识为 `wps`、`ofd`、`pptx`。完整源码目录使用 `skill-structure --skill <名称>` 检查。TLL-XLSX 的源码和解包后的安装目录均可独立进行严格结构检查。TL-DOCX 和 TLL-XLSX 使用各自的预置解释器与主入口自检。 [TLL-XLSX 验收](../../../docs/skills/tll-xlsx.md#验收)

## 云端 Linux 生产发布验收规范

[Linux 验收清单](../../../docs/linux-release-acceptance.md) 原方案固定于 2026-10-29 的三个历史 ZIP，不是当前十技能已通过报告，也不表示这些 ZIP 等同当前源码；当前源码验收应按该页新增的入口选择测试。原方案明确：
- 固定发布包 SHA-256 哈希校验与完整解包校验。
- 采用非 root 运行用户、安装目录只读、任务目录可写以及 `/tmp` 限制等真实生产环境约束。
- 业务成功、业务失败、序列化失败、语法错误、归档受阻、删除受阻等 9 类案例的独立验证标准。
- 外部控制器强制中断（SIGKILL、进程组终止、整容器强停与宿主重启）下的文件保护与恢复验收，明确被 SIGKILL 的进程无法自行执行收尾，必须由外部恢复控制器核验清单与回执后完成清理，避免使用模糊进程名或破坏交付物。
- 宿主集成 10 项能力验证（空参数/重复 call_id、双通道回传、退出码保留、结果截断标记、`/large_tool_results/` 专有读取、脱敏保护及云空间真实状态反馈）。

## 历史维护与验收记录

以下日期化记录保留各轮版本、测试数、平台及发布状态，后续源码变更不回写历史事实。当前使用以本文前半部、各 Skill 主入口及 [当前架构文档](../../../docs/README.md) 为准。

## 三技能上线修复（2026-10-29）

本次版本为20261029.2043.2946。bank-writing明确素材指令边界及按需导出，保持纯文本交付；DOCX明确简单占位符和已支持的结构验证范围；XLSX明确公式子集与编辑边界。三个description均为100–150字符，人工核对适用/不适用场景；未声明已完成新版模型触发评测。

XLSX十个受支持写文件CLI在业务处理前检查输入、配置和输出路径；DOCX读取/兼容生成与五类编辑CLI检查任务文件路径，公开生成交付及标准runner同时检查图片资源路径。拒绝绝对路径、父目录、符号链接组件及输出输入别名。低层库仍保留显式路径能力，调用方负责任务隔离；不是同权限恶意并发写者沙箱。

路由配置诊断默认关闭，开启时只输出是否配置和脱敏标记。XLSX 运行器同进程调用写入入口，保留退出码及通道省略记录，不回显任意stderr或无效JSON正文。清理仅覆盖登记项；DOCX新建、受控编辑和XLSX配置runner在业务验收后删除本轮中间文件及清单，归档失败/跳过也收尾。保留材料可能含业务数据，归属核实及宿主留存策略不可省略。


本轮验证记录：[上线修复与分发包验收](../../validation/legacy/production_readiness_20261029_20432946.json)。源码回归共579项通过；运行平台为macOS/Python3.12.14，不能替代目标Linux生产宿主验收。

## 最终收尾规则（20261029.2053.4764）

任务结束时必须清理本轮全部中间文件，包括脚本、配置、回读结果、日志、暂存、锁、回执和清单；仅将当前与历史交付物作为任务生成的留存文件。用户原件、主文件与其他任务文件仍受保护，不属于可删除中间文件。创建前完整登记，普通内部暂存由创建函数收尾；生成或编辑失败后，待生产进程退出立即按原清单清理归属明确且安全可删的临时项，不因可能重试而保留。删除失败、仍占用、身份变化或状态不明时保护相关文件并报告收尾未完成，不扫描删除未知文件；再次生成从原始输入建立新任务。

自动DOCX新建/编辑与XLSX在主文件验收后，即使归档失败/跳过也清理。公共CLI clean最后删除清单；底层cleanup_task只是内部阶段，最终API使用finalize_cleanup。清单删除后不能继续resume/clean；实际残留返回cleanup_incomplete，DOCX与XLSX自动入口退出3，不能把主文件成功当成收尾完成。

本版验证记录：[最终清理与发布包验收](../../validation/legacy/terminal_cleanup_20261029_20534764.json)。macOS/Python3.12.14源码回归581项通过，4个Skill严格检查通过；只读解压目录56项回归通过，执行前后安装文件哈希一致，4个ZIP的CRC与源码逐字节核对通过。目标Linux生产容器、Windows、真实宿主回传/下载、强杀与宿主崩溃恢复、Office视觉验收、模型触发评测及专用命名检查器未验证。

## 失败立即清理（20261029.2101.4877）

生成或编辑失败、子进程超时也自动清理本轮脚本、配置和清单，不再默认保留待重试材料；重试从原始输入重新建立任务。原失败退出码保留。用户原件及已有交付物不删除；锁占用、归属变化或删除失败明确报告清理未完成。旧版retry协议仅用于历史中断状态兼容，不是新任务失败策略。

本版macOS源码回归575项通过；四包严格检查、CRC和源码逐字节比对通过；只读解包回归58项通过，安装内容哈希未变。验证证据：[failure_cleanup_20261029_2101_4877.json](../../validation/legacy/failure_cleanup_20261029_2101_4877.json)。Linux生产容器、Windows、真实宿主回传和强杀恢复、Office视觉验收、模型触发及专用命名检查仍未验证。

## 任务路径专项复核（20261029.2106.1859）

扫描全部7个Skill的98份Markdown，并核对相关入口实现。修正DOCX虚设输入子目录的示例及图片基准的入口歧义；写作、DOCX、XLSX明确工作目录始终为宿主确认的`./`，仅按真实附件路径使用子目录，不为示例创建或切换输入目录。运行时代码未改动，三个description能力与触发范围未变。

全部7个Skill严格检查通过，8项路径回归通过；从测试任务根目录实际验证兼容CLI、字典API与标准stdin入口均读取根目录图片并生成DOCX，输入未变，无虚设输入子目录或辅助文件残留。三份新ZIP的CRC及源码逐字节核对通过。详见[路径审查证据](../../validation/legacy/task_path_audit_20261029_2106_1859.json)。仅macOS验证，未做生产Linux/Windows或真实模型路径选择评测。

## 最终发布包复核（20261029.2109.3562）

原三个2106发布包均与当时源码完全一致。复核修正DOCX失败重试/清理的残留旧说明、归档暂存位置说明，以及XLSX部分计算或无配置调用时归档残留可能误报清理完成的问题；DOCX/XLSX更新为20261029.2109.3562，纯文本写作包保持20261029.2106.1859。描述能力与触发范围未扩大。

最终三个包完整成员、CRC与源码逐字节一致；源码及解包严格检查通过。只读安装目录执行DOCX258项、XLSX302项回归全部通过，2项共享实现一致性检查通过；安装文件哈希未变。成功、失败、超时及清理拒绝分别核对，不将cleanup_incomplete视作完成。写作包不生成本地中间文件；旧CLI及调用方自建辅助文件仍需显式登记收尾。验证限macOS，生产Linux/Windows、真实宿主回传下载、强杀恢复、Office视觉验收、模型选择与路径理解、专用命名linter未验证。详见[最终复核证据](../../validation/legacy/prelaunch_final_20261029_2109_3562.json)。

## 工具调用故障规避（20261029.2116.5828）

业务 Skill 的脚本执行示例采用 `execute(command=完整命令)`；宿主需提供可执行后端，完整提交 stdin 并按实际回传核对结果。没有执行能力时停止并报告，Python API 与协议接口仍保留原契约。


针对用户提供的五类历史故障，更新三个Skill的调用与结果读取说明：阻止空参数调用、JSON改正后才重试、任务临时文件仅用./、退出3按完整摘要区分业务与清理、大结果引用使用指定读取工具。宿主侧需实现call_id去重、完成参数后再调度、非零退出完整回传及明确文件可见性；未声称这些宿主问题已由文档修复。运行时代码未修改，描述能力与触发范围不变。

严格检查与34项相关回归通过；实际验证错误列表JSON在生成前拒绝且无残留，文档中的合法列表和解码后的heredoc命令生成通过，保留产物并清理辅助文件。三个ZIP完整成员、CRC及源码字节一致。仅macOS本地执行，不替代真实execute/read_file隔离、重复注入、模型调用成功率或生产Linux验收。[验证记录](../../validation/legacy/tool_stability_20261029_2116_5828.json)。

大结果读取契约（20261029.2119.1860）：按用户确认，三个Skill统一明确`/large_tool_results/`必须由`read_file`读取；不可用时报告缺口，不回退到execute/Python/Shell。严格检查及三个ZIP完整成员、CRC、源码字节核对通过；仅文档变更，未执行真实宿主read_file调用。

## 复杂JSON调用模板（20261029.2126.3558）

简单JSON可直接写；复杂JSON使用Python dict/list与json.dumps序列化。DOCX/XLSX提供经过验证的源码和完整execute调用表示，默认Python源码及JSON均走stdin，复用既有runner，不新增运行时生成器。写作仍为纯文本，导出时交接DOCX模板。实际保存Python临时文件时创建前登记，由外层等待退出后在成功、业务失败、序列化失败及语法错误下seal/clean，不自删、不用成功条件链跳过清理。

7项模板测试覆盖20个子场景，源码和只读解包均通过；另34项现有清理/边界回归通过。三个Skill源码及解包严格检查通过，ZIP完整成员/CRC/源码字节一致，安装内容哈希未变；运行时Python与上版逐字节一致，描述触发范围保持不变。验证为macOS，生产Linux/Windows、真实宿主与模型效果、强杀清理及专用命名linter未验证。[验证记录](../../validation/legacy/complex_json_templates_20261029_2126_3558.json)。

上线前复核（20261029.2132.0838）：修正DOCX复杂JSON模板缺失official主题、旧失败收尾retain/retry示例、旧JSON非独占落盘示例，并移除XLSX模板中误带的DOCX专用说明。复杂输入统一引用已验证的Python序列化模板；临时文件成功和失败均收尾，清理受阻仍如实报告。DOCX/XLSX更新包，写作保持20261029.2126.3558；原有修改及历史包保留，三个最终包完整成员、CRC和源码字节一致。三个源码及只读解包严格检查通过；模板7项/20子场景在源码与最终解包均通过，两项生命周期副本一致性检查通过；本轮只读解包完整回归DOCX 258项、XLSX 302项通过，随后仅补充文档，运行时Python字节未变。description适用范围人工复核无须调整。macOS结果不替代云端Linux验收；真实宿主execute/read_file、模型路由、强杀或宿主崩溃清理、Windows及命名linter未验证。详见[复核记录](../../validation/legacy/prelaunch_review_20261029_2132_0838.json)。

## 路径与自检规范标准化及仓库适配器（2026-10-29）

规范与测试演进更新为 20261029.2024.0082。统一全仓库 7 个 Skill 共 98 份 Markdown 的 `<skill-root>` 资源路径占位符说明，禁止内部使用相对 Markdown 资源链接。

实现了仓库级回传适配器 [run_skill_check.py](../../../tools/run_skill_check.py) 及自检回归 [test_self_check_contracts.py](../../../tests/test_self_check_contracts.py) 与 [test_check_execution.py](../../../tests/test_check_execution.py)。支持 8 个环境自检入口，统一回传 `execution_status`、`stdout`/`stderr` 分离通道、真实 `exit_code` 及 `check_kind=environment artifact_validation=not_run` 契约，防止模型将环境通过误判为业务产物验收。

## WPS DXF 记录校验与格式增强（2026-10-29）

支持 MS-XLS 0x088D DXF（差异格式）标准结构校验与属性保留，新增 [test_wps_dxf.py](../../../skills/et/scripts/test/test_wps_dxf.py) 与 [test_wps_dxf_integration.py](../../../skills/et/scripts/test/test_wps_dxf_integration.py)。WPS 电子表格在读取时将 DXF 记录保留于元数据，不将格式混入单元格值，不将其误判为 WPS 私有记录。WPS 技能全量 424 项回归测试通过。

## 同名保护与递增版本命名（20261029.2203.2365）


源码回归 591 项通过（DOCX 269、XLSX 304、公共生命周期 16、来源一致性 2）；三包严格检查、CRC、源码逐字节核对及只读安装回归 52 项通过，安装内容哈希未变。description 能力与适用范围人工核对后保持不变。验证为 macOS/Python 3.12.14 和隔离合成样本，未执行云端 Linux/Windows、真实生产宿主、Office 视觉或模型触发验收；专用命名 linter 不可用。新版本三包保留于 skills 目录，旧包未覆盖。证据：[同名保护验收](../../validation/legacy/archive_collision_20261029_2203_2365.json)。本轮主代理完成实现、审查与验收，未调用子代理。


### Skill 层按需加载优化验收

XLSX 简单静态创建改为单入口闭环，WPS 保留读取/基础创建并按任务直达低频参考；不修改 Deep Agents 加载机制。评测方法及真实宿主复验清单见 [加载评测说明](../../../tests/skill_loading_benchmark.md)，当前静态计划见 [读取快照](../../../tests/runtime_loading_profiles.json)，上一轮 XLSX/WPS 的 macOS/Linux 回归、独立复制及公开样本核对见 [上一轮验收记录](../../../docs/validation/legacy/skill_loading_validation_20261107.json)。字符/字节变化不是 token 节省；真实模型路由与 provider usage 尚未测量。


### 有界读取与跨表迭代

- ET 按概况、矩形预览、直接区域统计、完整证据分流；有界参考仅描述电子表格，不再示例 WPS 文字。
- DOCX 入口明确 compact 表格默认仅前两行、`--tables rows` 与 `next_block` 续读。保留原安全、归档与创建约束；入口7458字节，静态回归上限从7000调整为8000并增加完整性断言，字节不是token。
- PPTX inspect 保留原完整默认，新增 summary、slides、notes、UTF-8字节预算和整页续读。未选页、关系和媒体仍全包检查；超大单页明确拒绝，不静默截断，源partial继续退出3。
- table-workflow 新增 names 单文件有界表名发现及SHA绑定续读；inspect继续保留原最多8表预览。XLSX公开接口v1增添address_many，每批最多10000地址；新workflow明确要求该能力。金额舍入复用既有evaluate_many，保留Decimal和错误边界。

计划加载评测扩展至39个场景，包括PPTX、跨表、ET直接统计、OFD创建和partial。新能力的baseline缺口单独注明，静态读取计划、工具输出和RPC测试不替代真实模型路由或token计量。本轮验证范围和限制见 [迭代验收记录](../../../docs/validation/legacy/skill_reading_iteration_validation_20261107.json)。该记录保留当时验收快照；后续源码分批发布不更新发布ZIP。


### 大表写入与跨进程传输优化

XLSX 的 create/patch/calculate 使用单次操作内的行与单元格索引，操作结束即丢弃；非规范DOM结构沿用原查找路径，保留插入、错误和非目标保护规则。公开接口v1增添 typed_values 与 open_metadata，ET增添metadata；旧操作不变。table-workflow的目标键批量转换、names元数据路径显式协商新能力，完整解析/安全校验、SHA、partial及公式缓存门禁保持。

同输入基准与本轮真实样本/平台/独立部署范围见 [大表优化验收](../../../docs/validation/legacy/large_workbook_optimization_validation_20261107.json)。耗时与字节是指定样本的维护测量，不是通用加速或token保证；未修改Deep Agents或替换发布ZIP。两份验收记录中的 publication 字段均为各自 checked_utc 时的历史状态，不代表后续 Git 发布状态。


## Skill 级 Deep Agents 适配补强（2026-11-07）

本轮只维护 Skill、说明与仓库验收工具，不修改 Deep Agents 宿主或加载机制。WPS 有界读取只说明文字能力；当前十技能中文正反与混合场景使用人工能力边界期望，历史四技能模型选择记录原样保留，不将新期望称为模型准确率。

DOCX 新增可选 UTF-8 字节预算及源/参数绑定续读；ET/WPS 输出支持可选字节预算，ET 预览与分析使用明确的 has_more、覆盖和绑定游标，保留旧默认契约、源 partial、全区域统计和质量分母。新预算计算实际 JSON 与末尾换行，元数据或单块无法容纳时明确失败。XLSX 专项从入口直达共同契约与命中参考，ET 表头/基础统计独立成页，四个易混淆入口重新划分文本、原生格式、兼容处理与自动收尾职责。

加载快照仍为计划读取，不是实际模型轨迹；新增新旧快照哈希与路径集合过期检查，旧快照保留历史副本。当前人工期望见 [当前选路场景](../../../tests/skill_selection_current_cases.json)，复现与边界见 [加载评测说明](../../../tests/skill_loading_benchmark.md)。最终自动回归见 [本轮统一验收](../../../tests/deepagents_adaptation_validation.json)，真实样本、只读独立安装与组合流程见 [独立验收详情](../../../tests/deepagents_adaptation_acceptance_details.json)。这些记录区分通过、失败与未验证；字符/字节不是 token，真实宿主 usage 和未执行平台不作通过声明。该验收记录反映当时仅本地修改、未提交和未推送的状态；后续分批发布验收见下节，历史发布 ZIP 未替换。

## 归档提示更新（2026-11-07）

本次九个业务 Skill 版本为 20261107.1943.5370。完整归档成功即提示“归档完成”，无需等待后续宿主映射确认；部分、失败、跳过及未知按真实结果报告，不宣称已验证上传或展示时效。纯文本/stdout 不虚构归档。

验收见 [归档提示统一验证](../../../tests/archive_notice_validation_20261107.json)：macOS 上 2209 项回归通过，9 份无缓存独立副本 strict 通过；源码目录已有 WPS/ET 缓存告警保留，未清理未知文件。该记录中的未提交、未推送为当时的历史状态，后续 Git 发布单独记录；未更新发布 ZIP，上传及展示时效未验证。

## 分批发布验收（2026-11-07）

按读取分页、任务路由、归档契约、评测证据四批整理；前三批分别为 `4cae8b3`、`d387e86`、`a21b30a`。每批从精确暂存树重算加载快照并执行对应检查，不改写用户工作区来拆分提交。最终 57 个计划读取场景快照为 fresh；历史快照原样保留并预期为 stale。

本次最终组合在 macOS/Python 3.12.12 上执行 28 个测试进程，共 2282 项、0 失败、0 跳过；14 项嵌套预算执行另记，不重复计入总数。九份干净副本 strict 通过，八个只读生产安装的十一项自检通过，跨技能副本与独立归档行为在回归中覆盖。原工作区 WPS/ET strict 仍因原有缓存分别产生 56/70 项警告，未删除或提交这些缓存。详细证据见 [分批发布验证](../../validation/legacy/batched_publish_validation_20261107.json)。

保留历史 OFD 验收目录和两份归属不明旧报告为未跟踪，不提交真实样本、不替换 ZIP。Linux/Windows、真实宿主模型选路与 usage、Office 视觉、云端上传和可见时效未验证；Pylint 未安装，AST/定点格式检查不替代完整 lint。仓库现有 CI 仅由 pull request 或 workflow_dispatch 触发，直接推 main 不等于已通过远端 CI；提交与推送结果以 Git 历史和精确远端 SHA 为准。

## 裸文件名输出分批发布（2026-11-07）

输出约束已按 DOCX/公共归档、WPS/PPTX/OFD、XLSX/workflow、公共文档及证据四批提交：`ebf67ad`、`ff27f9b`、`fdc8765`、`9fcf9fc`。四批普通快进推送后核实当时远端 main 为 `9fcf9fca339dd0f6491f7e64e4777f9dc57e61a7`，未强推。随后补正仓库导读的三个旧输出示例及发布基线，增加文档示例回归；补正后的 14 项文档测试及 429 个本地链接检查通过，加载快照仍为 fresh；业务源码和 Skill 版本不变。

提交前重新执行 29 个测试进程，共 2317 项全部通过；十份干净独立副本 strict 通过，当前加载快照 fresh，文档版本与 427 个本地链接检查通过。已保存的 [输出验证记录](../../../docs/output-filenames-validation.json) 中“未提交/未推送”描述的是采样时状态，保留为历史证据；发布结果以 Git 历史为准。原三项未知文件和既有缓存未提交或清理，历史 ZIP 未替换。远端精确提交的 status 与 PR workflow 查询均为空，仓库现有工作流仅由 PR 或手动触发，不能称为远端 CI 已通过。

归档回复展示边界已统一：内部回执用于核验，最终回复及下载链接不得带出归档地址；实际主文件引用仍可交付。范围、检查证据与未验证项见 [归档展示复核](../../../docs/maintenance/artifact-lifecycle/archive-reply-privacy-20261112.md)。

### 最终交付入口与完整性边界

文件写入不是归档完成。业务入口先声明用户最终交付清单，区分工作文件、读取中间结果与最终文件，再验证并收尾；禁止扫描工作目录把所有文件自动归档。

首批办公文件交付使用目标 Skill 的 `--ai-notice`，在正式发布前写入并回读「本内容由AI生成，仅供参考。」。Word/WPS 在每页页脚用五号楷体_GB2312 居中显示，工作簿使用可见说明区，PPTX 在每页角落显示。工作簿限单表或固定模板时用 `--ai-notice-cell` 指向原表可见空格。Word 编辑指定交付名时须把该名传给 `edit` 并核对回执。同一个已核验的文件参与发布与归档；归档重试沿用原发布摘要。

| 场景 | 归档方式与完成条件 |
| --- | --- |
| DOCX、WPS、XLSX 的正式创建/编辑/导出 CLI；PPTX 创建/重建 | 正式入口调用随包归档实现；分别核对业务、发布、归档与清理，不以退出 0 代替归档成功 |
| DOCX 读取落盘 | 用户要求最终交付时用 `--delivery`；普通 `-o` 仍是内部读取结果 |
| ET 读取落盘 | 用户要求最终 JSON 时使用 `--output 文件名 --delivery`；普通读取中间 JSON 不归档 |
| OFD 提取 | 只读，结果通过 stdout 返回，无需归档 |
| DOCX 底层 pack/comment/merge_runs、XLSX 内存 API 或协议 publish | 属内部步骤，不等于完成交付；执行相应验收后显式调用正式收尾，协议 publish 后必须另执行 delivery |
| 跨表工作流 | XLSX 与审计 JSON 是固定两件最终清单，两件均准备校验好才归档；准备失败保留已生成文件并标记整批未就绪，不擅自作为单件交付 |

`pptx`、`tl-pptx`、`wps` 与 `tl-docx` 的自动归档使用原始已验证发布 SHA-256 校验源文件和完整候选，在独占发布链接前拒绝摘要不符，并保留发布后核验；失败重试传原回执摘要，不重做生成。各技能参考分别见 [PPTX](../../../skills/pptx/references/creation.md)、[TL-PPTX](../../../skills/tl-pptx/references/usage.md)、[WPS](../../../skills/wps/references/delivery.md) 和 [TL-DOCX](../../../skills/tl-docx/references/delivery.md)。

WPS 已声明交付但业务、发布或内部清理未就绪时，返回 failed 与阻塞原因，不能误报 not_required。跨表逐件归档可部分成功，整批完成必须全部核验且没有清理残留；失败时只重试归档，不重新生成覆盖原件。每次归档读取宿主当前 questionId，宿主仍须保证它确为最新轮次。归档目录和子目录不放临时校验文件；云上传及真实模型是否完整执行这些步骤仍需宿主验收，不能由单元测试证明绝无遗漏。

WPS 11 / 12.1 生成的 `.doc` 直接按实际内容读取，不以应用版本或扩展名代替格式判断。默认 maximum 保留可读内容与局部缺口；五种 FIB 结构和内容路由有合成回归，但不等于所有软件构建、对象及版式均获兼容认证。

WPS maximum 的可选图表检查保留64候选上限：达到上限不再解析后续候选，正文和已读图表保持可用，明确partial与未检查数量，不把候选数当图表数。其他共享结构和资源安全门禁保持拒绝。分页消费者区分standard主文text与maximum全JSON片段，不混用契约或游标。

银行写作入口本轮精简为素材读取与纯文本指导，不要求执行环境自检；文件制作细节只在DOCX交接时读取，精确长度规则独立按需加载且不新增脚本。字符/字节与验证范围见 [精简记录](../../../docs/maintenance/bank-writing/entry-slimming-20261114.md)。

无脚本指导 Skill 可在入口集中说明资源定位，执行型仍按完整路径规范；bank-writing参考头及专业组合已按此调整，边界与验证见[无脚本指导验收](../../../docs/maintenance/bank-writing/scriptless-guidance-20261114.md)。

银行写作按专业判断风险而非句数决定是否追加专项，纯摘要/编辑不背书原结论；本轮章节、描述及路由核查见[记录](../../../docs/maintenance/bank-writing/routing-priority-20261114.md)。

银行写作路由按局部与结构性编辑区分，月报摘要转分析直达月报；同类缺口可合并但审批状态不降格，锚点只作定位提示。见[精简与边界验收](../../../docs/maintenance/bank-writing/route-cleanup-20261114.md)。

ET 工作表 XML 在完整安全预检后逐行解析；减少临时 DOM 峰值，但完整结果仍按已保留单元格增长，不承诺恒定内存。

ET OOXML 另提供可选解析期窗口分页，完整扫描且只保留当前页格对象；继承样式自动回退全量并明示未优化。接口与旧投影分页分开，详见 [ET 说明](../../../docs/skills/et.md)。

跨表workflow现可经公开能力消费ET的BIFF5/7完整提取schema；XLSX提供方须显式声明支持，原partial、覆盖与缓存门禁不变。

DOCX 表内编号/公式文本及 WPS OOXML 图表/兼容分支的本轮边界与验收见 [报告要素集成复核](../../../docs/validation/report-elements-integration-20261116.md)。
