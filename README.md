# PSL-SKILLS

日常读取遇到局部损坏时，ET 可逐处隔离部分异常值，tll-xlsx 普通读取可自动恢复可定位的保存值。恢复页须逐表核实遗漏，不作为完整业务统计依据。

ET 与 tll-xlsx 读取 OOXML 单元格时区分正文和注音，并识别布尔格中的数字与文本形式。普通文本编号和布尔字样仍按原类型保留。

任务文件参数直接使用工作目录顶层的文件名，例如 `报告 甲.docx`；不要求输入 `./` 或目录。命令需正确引用含空格的文件名。安装路径、内部归档和工具结果引用不适用此约定。

2026-11-16：移除脚本对 uname 的直接及已确认间接依赖，修复旧版 Python 在 Linux 分支导入 uuid 的阻断；[根因与验证边界](docs/validation/uname-sandbox-20261116.md)。

运行检查按任务区分：仅读只做指定最小自检，输入可读即读；实际写入才检查写入能力，纯指导不执行环境检查。不主动倾倒挂载/系统信息，不以根目录只读推断任务目录不可用，安全检查保留。详见[说明](docs/minimal-runtime-checks.md)。

ET 和 tll-xlsx 的批量统计可按文件隔离异常，按业务键及流水键核对分笔账目，并生成可分页的差异复核清单。详见 [ET 查询说明](skills/et/references/compute-query.md) 和 [XLSX 查询说明](skills/tll-xlsx/references/compute-query.md)。

面向银行材料写作、Word 文档处理、电子表格读写计算、WPS 文字读取与受控编辑、RTF 文档生成和 DOCX 兼容导出、WPS 表格（.et/.ett）有限读取、OFD 1.0/1.1/1.2 XML 结构与存储文字提取、受限 SVG 到原生 PPTX 的创建与有界读取、多源表格模板填报、交付物归档与受控清理，以及 Skill 开发规范与质量检查器的 Agent Skills 集合。每个 Skill 包含独立的 `SKILL.md`，并按需附带脚本、参考文档和资源，可按完整目录加载或独立分发。

运行包解压后可将目录和 SKILL.md 标头的 name 同步改成相同、唯一的部署名（如 gh-docx、gh-et、office-writer）。使用小写英文字母开头及小写字母、数字、内部连字符，保留其余字节和脚本路径。使用既有安装解释器和实际入口，宿主须能重新发现目录。无需路径或别名环境变量。ET 与 XLSX 仍须配对安装在同一可信只读根下，归档仍由宿主提供 questionId。源码清单、历史协议和发布工具沿用仓库名。

## 文档导航与当前基线

- [裸文件名输出契约与迁移](docs/output-filenames.md)：全 Skill 输出范围、接口版本与兼容边界。
- [架构与功能文档](docs/README.md) 汇总各 Skill 的模块、架构图、流程图和输入输出边界。
- [tl-docx](docs/skills/tl-docx.md) 提供独立的 `python-docx` 路线，普通 `read` 默认以内容优先视图 聚焦复杂报告的正文、表格与图表保存值；原完整字段通过 `--full` 分页获取，也支持创建和受控编辑及文字修订副本。
- [pptx](docs/skills/pptx.md) 使用 Python 标准库创建可编辑的 PPTX，支持内置矢量图示、原生图表与受限 SVG。有界读取可提取页内正文、表格、备注与图表保存值。
- [tl-pptx](docs/skills/tl-pptx.md) 创建可编辑的 PPTX，支持有界读取、模板、备注和受控动画，可将受支持的已有文稿导入工作区并重建。
- [tl-pdf](docs/skills/tl-pdf.md) 支持 PDF 目录和关键词定位、正文与表格读取、表单详情、单页视觉复核及有界 OCR 补读。
- [tll-xlsx](docs/skills/tll-xlsx.md) 是唯一 XLSX/XLSM Skill，固定使用 `openpyxl==3.0.7` 和 `pandas==2.3.3`，支持可见内容分页、统计、创建、受控编辑、图表、公式计算、多源模板填报和归档。可通过同一安装根下的 et 公开接口在内存中原样复制、筛选、汇总和批量交付。正式创建与编辑发布前检查明细和清空风险。
- [文档任务导航](docs/skills/document-navigation.md)：上传文档优先列出本轮附件，再交给格式专用技能；导航不直接读取文档内容。
- 当前能力与版本见下方收录表。2026-11-12（UTC）的历史导读以源码 `fb6cdff0161a137ebb0e64ebc64d09d11534d6d2` 加当时工作区变更为基线，涵盖 ET 容错读取、文档导航与归档展示契约，Skill 版本以各自 `SKILL.md` 为准。[分批提交核验](docs/maintenance/commit-preparation/validation-20261112.md) 记录当时实际检查；下文日期化验收记录只代表当时基线，不自动成为当前全量重测。
- [历史文档核验](docs/skill-docs-validation-20261107.json) 与 [文档防漂移检查](tools/check_project_docs.py) 分别记录实际检查结果和可重复检查入口。
- 本项目维护 Skill 层，不修改 Deep Agents 宿主或加载机制。基础包自包含；组合型 workflow 通过声明的公开契约协作，不能推断存在自动路由服务或 token 节省保证。
- [2026-11-10 优先优化记录](docs/maintenance/skill-review/optimization-451-20261110.md)：ET/XLSX 按需加载、七项描述与 PPTX 数学读取诊断，含实际验证及未验证范围。

- [Python 文件行数硬规范与模块拆分](docs/python-file-limit.md)：所有 Skill Python 文件最多 1000 物理行；超过为 error，1000 行允许。包含测试与内嵌引擎，不设第三方代码豁免。

## 收录内容

| Skill | 来源 | 版本 | 主要能力 |
| --- | --- | --- | --- |
| [文档任务导航（document-navigation）](skills/document-navigation/SKILL.md) | 独立纯指导文档 | 20261216.1227.4201 | 在 `./` 用 `ls -la` 核对混合格式、未指明名称或需盘点的附件，再按实际格式、操作与可用能力交接。单一明确格式可直接使用具备所需能力的入口。 |
| [通用与专业写作（general-writing）](skills/general-writing/SKILL.md) | 源自原 `bank-writing` 升级扩展 | 20261216.1227.4201 | 覆盖通用职场、新媒体、商业方案、技术学术、跨语言英文、创意演讲与银行专业材料的起草、改写、去AI味、摘要、仿写和审校，按原文核党建提法与引语。支持长文共创门控、分级占位交付与通用/银行双模月报复盘。默认交付文本，明确需要 DOCX/PPTX 时按需交接 `tl-docx`/`tl-pptx` |
| [tl-docx](skills/tl-docx/SKILL.md) | `skills/tl-docx` | 20261217.1310.3007 | 基于 python-docx 按关系读取内容、公式片段与图表缓存，默认省略内部结构，局部失败明确 partial，普通读取首批直接用默认 32 KiB，支持分页报告和无损分片；短稿直接走 stdin，长稿可在任务目录分段写入草稿后生成，发布前核对段落角色和大纲级别，主标题或最后一个副标题后默认空一行；支持 Profile、角色及表格文字样式、分节尺寸、原生编号及起号、模板填充、经典与现代线程批注、受控 run 合并。 新增定向表格读取、按业务键原位批量回填和合并表头数据区的模板行批量追加。 |
| [tll-xlsx](skills/tll-xlsx/SKILL.md) | `skills/tll-xlsx`（`openpyxl==3.0.7`、`pandas==2.3.3`） | 20261218.0612.5995 | 支持选区建议、明细行分类、金额单位证据、计量单位与筛选明细核对、空结果保护及统计勾稽复核。读取 OOXML 线程批注、图形表格和已存透视表定义。支持金额单位、业务期间、编号和多层表头核对、单元格可信度查询、受限公式链核验与显式恢复、多表预检复用、分区求和、异常隔离、分级小计、按键逐笔对账和受限的 SUM、SUBTOTAL、SUMIF、SUMIFS 核验。独立提供 XLSX/XLSM 及 CSV/TSV 读取、紧凑分页、二维 `preview`、`pandas-profile`、创建、已有 XLSX 排序、筛选、去重和删行另存，支持配对 ET 原件隔离无关错误值，按所需字段核验交接，编辑与填报默认继承并校验原格式、保留缓存的受控编辑、公式子集、原生图表、ET 维表关联、单位换算、分组排名、计算结果按键回填和表头续填、多源模板填报（`workflow`）、条件统计（`compute`）、专项分析、AI 声明及自动归档；新建默认黑色全网格和 A4 横向一页宽打印，识别出的表头使用淡蓝底，可逐表指定标题、表头或无表头。 |
| [wps](skills/wps/SKILL.md) | 本地限定实现；WPS 文字处理 | 20261217.2006.2301 | 标准库生成RTF（默认.wps后缀，显式.rtf保留，非金山原生格式），公文默认参数参照DOCX，新建写入命名标题样式和大纲级别，标题区末尾与主送单位等后续内容之间默认空一行；默认精简 content 读取文字、表格/嵌套关系、对象文字及支持的二进制/OOXML 图表保存值（含带宏 `macroEnabled.main+xml` ZIP 文档只读提取并严格忽略 `vbaProject.bin`）；显式 maximum 读取内嵌 PNG 及布局证据，--profile full保留原结构；内容重排编辑及DOCX兼容导出；发布前核对规范化文字/块顺序/单元格及支持的合并标记；CLI自动归档与受控配置清理；保留partial诊断，不承诺无损或视觉分页；导出可选 LibreOffice。支持定向表格读取与按业务键受控填表，并在 RTF 重建时保留可核验的表格样式。 支持独立 MS-DOC 格式核稿及 `--check-preset official` 公文预设校验。 |
| [et](skills/et/SKILL.md) | 本地限定实现；从原 WPS 家族读取实现拆分 | 20261218.0612.5995 | 支持选区建议、明细行分类、金额单位证据、计量单位与筛选明细核对、空结果保护及统计勾稽复核。读取 OOXML 线程批注、图形表格和已存透视表定义。支持金额单位、业务期间、编号和多层表头核对、单元格可信度查询、受限公式链核验与显式恢复、多表预检复用、分区求和、异常隔离、分级小计、按键逐笔对账和受限的 SUM、SUBTOTAL、SUMIF、SUMIFS 核验。离线读取 .et/.ett 的 BIFF5/7核心、BIFF8/OOXML 保存值与公式缓存（BIFF8 SST 异常 FormatRun 仅忽略格式并保留正文与续块）；分级恢复受损工作表和共享字符串，隔离绘图内部异常，单列文本框说明，按筛选记录、指标及透视维度核验统计，报告业务填报质量并支持 XLSX 交接。CLI 默认紧凑行聚合有界内容页（`projection_revision=7`，纯文本/布尔直存、`format_codes` 与 `numeric_interpretation_defaults` 页级去重、`merges`/`blank_ranges` 批量输出，首屏含 `value_read_summary` 区分纯元数据 partial 与真实缺口，按公式计数避免误报提示，支持 `--range`/`--visible-only`/`--search`/`--cell-items`，`--summary` 返回 `non_blank_range`），完整原 schema 用 `--profile full`；`analyze_et.py` 支持预览、筛选、排序、去重、统计及分组汇总并默认 `--source-diagnostics compact` 聚合源诊断；批量统计用 `compute` 生成按键 JSON，允许消费覆盖完整的保存值及可用公式缓存；不重算公式、不写回或转换办公文件 |
| [ofd](skills/ofd/SKILL.md) | 独立标准库限定实现 | 20261203.0802.2220 | CLI 按页提取正文和页码，通过 stdout 返回结果。支持分层筛选、长文本续读及显式结构读取，默认正文可附精简缺口分类。 |
| [tl-pdf](skills/tl-pdf/SKILL.md) | 独立只读实现，使用 pdfplumber 和 PDFium | 20261206.2056.5782 | 支持目录、关键词、表格及表单详情。默认在受保护的 CLI 进程内读取和渲染单页 PNG。显式本地 OCR 需要预装 Tesseract。 |
| [dps](skills/dps/SKILL.md) | 独立标准库实现 | 20261206.0033.0320 | WPS 演示及旧版 PPT/POT 只读。按保存页序读正文、备注、表格和支持的图表缓存，支持检索和页内续读。 |
| [pptx](skills/pptx/SKILL.md) | ppt-master v6.8.0 转换子集与标准库入口 | 20261211.2108.3030 | 受限 SVG 创建原生 PPTX；读取先 `--summary`（标题占位符优先 `heading_preview`）总览与 `--search` 全稿检索，再默认 32 KiB + `--view compact` 分页读取（`--view standard` 保留完整底层字段，`--full` 仅在结果可放入 32 KiB 时返回，超长单页自动分片、`--allow-office-compat` 支持省略本地附件链接及有限 Office 媒体与元数据兼容），提取文字/备注、隐藏页、图注、外链、SmartArt、表格、图表缓存及诊断；内置 16 种 `layout`，含主题表图及可编辑流程、分层、象限、漏斗和对比图示与 `layout_warnings` 溢出预警，支持 `--readback`/`--dry-run`，无任意编辑或视觉验收 |
| [tl-pptx](skills/tl-pptx/SKILL.md) | ppt-master main `7e0df6705de0` 核心移植与独立适配 | 20261216.1227.4201 | 通过 `quick` JSON 创建封面和原生表格、离线 SVG/PPTX 创建、只读有界 `inspect` 提取（可显式省略本地附件链接）、批量文本测量与 SVG 预检、完整 builder、结构分析、导入及重建；已验 Style 模板创建/注册/应用与离线 Deck 预览生成；固定七项直接依赖，移除旁白、字幕、视频及联网/外部渲染/旧布尔轮廓残留。 |
| [skill-development-standards](skills/skill-development-standards/SKILL.md) | 本地规范定义与质量控制工具 | 20261130.1600.4911 | Skill 新建、修改、导入、迁移、审查与发布质量规范；`<skill-root>` 资源路径与文档契约检查器、结构回归测试与环境自检基准 |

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
│   ├── fixtures/docx/             # 原 skills/ 根部的七个跨技能样本
│   └── probes/                    # 独立维护探针，不随业务包分发
├── docs/
│   ├── README.md                  # 当前版本与功能索引
│   ├── skills/                    # 架构及功能说明
│   ├── maintenance/<name>/        # 不随包的历史验收与维护证据
│   ├── validation/                # 项目重组/发布证据与历史包指纹
│   │   └── legacy/                # 已归档且保持原字节的历史快照
│   └── packaging.md               # 项目边界、构建与验证命令
├── dist/                          # 生成物；不纳入 Git
│   ├── runtime/                   # 新运行 ZIP 与逐包发布清单
│   └── archive/                   # 保留原字节的旧 ZIP，不覆盖
└── licenses/                      # 仓库来源许可
```


## 精简运行包与维护源码

各 Skill 使用[统一打包器](tools/package_skills.py)与[发布说明](docs/packaging.md)。排除测试、缓存、历史验收和维护工具；OFD 写入服务暂停并排除写入资源，运行脚本与静态资源按显式清单逐字节发布，新增未分类文件使构建失败。OFD 源码内置字体及许可保留供恢复；PPTX引擎数据、XLSX模板、生命周期副本来源信息必须保留。

```console
python3 -I -S -B tools/package_skills.py
python3 -I -S -B tools/package_skills.py tl-docx tll-xlsx --output-dir dist/runtime/review
```

输出目录必须未含同名包，工具不覆盖。旧 ZIP 已保留在 `dist/archive/`；不要用运行时归档清理器删除发布历史。`general-writing`（原 `bank-writing`）已全部是业务参考，保留完整内容；`skill-development-standards` 的自测是其维护功能的一部分，随包保留。其他业务包不含 `scripts/test`。

TL-PPTX 完整性、DOCX 入口预算和 WPS 临时文件保护的相关回归、打包及独立安装结果见 [Box Linux 复验](docs/validation/box-linux-repairs-20261118.md)。

## 环境要求

部署解压后的 WPS、OFD、DPS 与 `pptx` 可以共享宿主已准备好的标准库解释器。ET 核心使用标准库，可按需预置 lxml，使用 `-I -B` 启动。安装阶段用 [解释器配置工具](tools/provision_skill_python.py) 将指定环境接入各包的 `scripts/.venv/bin/python`，再按各入口做自检。发布 ZIP 继续独立分发业务源码和资源。

```console
python3 -I -S -B tools/provision_skill_python.py --skills-root /path/to/installed-skills --python-env /path/to/provisioned-python-env wps ofd dps pptx
```

**TL 系列依赖政策：** 名称以 `tl-` 开头的 Skill 可按需使用第三方组件，不限于 Python 标准库。实际依赖、版本和部署条件须在各 Skill 的依赖清单、入口与自检中明确；允许使用不代表组件已安装或能力已实现。非 `tl-` Skill 继续遵守各自原有约束，独立运行、路径、归档清理和验收规则不变。维护要求见 [AGENTS.md](AGENTS.md#tl-系列-skill-的组件依赖)。

- **document-navigation**：只有 `SKILL.md`；使用宿主已有的上下文、技能目录和读取/列目录能力，无脚本及 Python 依赖。所选格式 Skill 的执行条件另行自检。
- **general-writing**（原 `bank-writing`）：主要面向云端 Linux 容器的对话式文本写作，开发可用 macOS、Windows 或 Linux；包内无脚本、第三方包或办公软件依赖。按任务读取参考，精确长度用宿主已有能力只读计数，不能核验时如实说明。
- **tl-pdf**：Python 3.10+，POSIX 需支持 dir_fd 和 O_NOFOLLOW。按 [依赖清单](skills/tl-pdf/requirements.txt) 预置 PDF 解析与渲染组件。仅 OCR 另需 Tesseract 及所选语言包。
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

面向通用、专业及银行材料的起草、改写、摘要、仿写与审校；按任务选择参考，事实和来源以输入及证据为准。详见 [Skill 入口](skills/general-writing/SKILL.md)、[能力说明](docs/skills/general-writing.md)和[原导读与历史证据](docs/maintenance/history/repository-guide-20261211.md#通用与专业写作general-writing)。

### 多源表格填报

[tll-xlsx](skills/tll-xlsx/SKILL.md) 内置 `workflow` 引擎，在进程内直接完成“来源表 + 已有目标模板 → 指标映射 → 聚合与期间比较 → XLSX 副本”，并通过 `run_xlsx_task.py` 统一核验 AI 声明、发布、归档与清理，由 `same_turn_edit_ready` 标明能否同轮续改。需要交付逐格溯源文件时加 `--audit AUDIT.json`，与 XLSX 一起验收。需要发现单文件全部表名时先用 `workflow names` 续读；结构/表头定位使用有界 `workflow inspect`，再按需读取计划契约；`plan` 在内存试算，`apply` 才写入最终文件并归档。若来源包含 `.et`/`.ett` 文件，先由 `et` 通过 `et_cli.py run <文件.et> --profile full --output <临时裸文件名.json>` 导出完整只读 JSON（不加 `--delivery`，不用分页视图），再交给 `tll-xlsx` 消费并在结束后按临时文件规则清理。简单建表或单表读取不加载 `workflow`。

支持受控 one-to-one/many-to-one 维表补列后按键聚合，匹配唯一目标键；可配置业务勾稽与容差、缺期和空值政策，默认失败阻断、显式降级保留 partial。明确单位、期间、重复键、空值、小计及缓存政策；不支持任意明细级多表连接或原生ET写回。未知/数据性 partial、模板不支持公式、未刷新图表/透视/外链缓存均不得作为完整成功交付。模型负责业务语义，脚本不凭列名猜测口径。

合成集成回归见 [工作流测试](skills/tll-xlsx/scripts/test/test_xlsx_workflow.py) 与 [ET 交接测试](tests/test_et_xlsx_workflow_handoff.py)；历史拆分阶段验证记录见 [初次验证记录](tests/table_workflow_validation.json)、[针对性复核](tests/table_workflow_review.json) 与 [本轮增强记录](tests/table_workflow_quality_validation.json)。这些历史记录只代表当时 macOS 上的源码与公开 XLSX 样本，不代表 Linux、Windows、WPS/Excel 软件视觉或宿主 token 节省验收。没有修改已有发布ZIP。

### XLSX

修改交付件使用 `run_xlsx_task.py --edit` 或 `--continue-edit`。程序协议的编辑发布须选择声明位置并会自动归档，调用方应核对 `archive_verified`。迁移说明见 [XLSX 协议](skills/tll-xlsx/references/cli-contract.md#版本与兼容策略)。

唯一工作簿入口 `tll-xlsx` 可处理其支持的 XLSX/XLSM 和 CSV/TSV 操作，使用固定依赖的预置解释器。读取先自检，通过后使用工作目录中的文件名。大表按回执中的 `next_arguments` 续读，公式缓存按原文件保存值解释。

```sh
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/xlsx_cli.py" run check
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/xlsx_cli.py" run read "input.xlsx"
```

新建和受控编辑沿用目标 Skill 的 stdin 规格、交付回执和归档约定。核对实际文件名、公式计算状态及归档结果。 [TLL-XLSX 主入口](skills/tll-xlsx/SKILL.md)

已有创建或修改规格文件时，可用标准 CLI。先运行 `check --write`，再传入规格文件名、交付文件名和声明选项。固定模板使用 `--ai-notice-cell 工作表 单元格`。

```sh
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/xlsx_cli.py" run create "report.json" "report.xlsx" --ai-notice
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/xlsx_cli.py" run edit "input.xlsx" "patch.json" "edited.xlsx" --ai-notice
```

### DOCX

`tl-docx` 用于读取、创建以及在副本中受控编辑 DOCX。仅读用 `check`，创建或编辑前加 `--write` 检查写入条件。普通读取返回有界内容。修改指定 run 的文字或格式前，使用 `read --details` 取得定位及原值，再按受控编辑契约核对结果。 [TL-DOCX 主入口](skills/tl-docx/SKILL.md) · [受控编辑](skills/tl-docx/references/edit-copy.md)

```sh
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/tl_docx.py" check
"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/tl_docx.py" read "报告.docx"
```

### WPS 文字（.wps/.rtf）

使用标准库读取 WPS/RTF 与受支持的旧 DOC、创建 RTF 内容，并进行受控重排和 DOCX 导出；保留格式缺口和 partial 诊断。入口、支持范围与命令见 [WPS Skill](skills/wps/SKILL.md) 和 [WPS 说明](docs/skills/wps.md)；原详细导读见[历史归档](docs/maintenance/history/repository-guide-20261211.md#wps-文字wpsrtf)。

### WPS 表格（.et/.ett）

ET 只读提取支持的保存值、公式缓存、表格与图表内容，提供有界预览、分析及统计，不重算或写回。操作与覆盖边界见 [ET Skill](skills/et/SKILL.md) 和 [ET 说明](docs/skills/et.md)；原详细导读见[历史归档](docs/maintenance/history/repository-guide-20261211.md#wps-表格etett)。

### OFD

独立入口见 [ofd](skills/ofd/SKILL.md)。 CLI 默认返回正文投影（`ofd-body-2`，省略模板层与诊断样例，可靠行边界用换行分隔），Python `read_ofd()` 与显式 `--reading-format content` 保留原字段及默认 all，省略文档/页参数时从第1文档第1页开始；按页总数和游标继续。旧结构调用迁移到 `--view full` 或 `read_ofd_structure()`；`--capabilities` 返回接口版本2。宿主以 `execute(command=...)` 提交完整命令。先运行自检，再在任务目录按页提取正文和页码；用户明确要求结构时才使用 full。正文保留短提示、计数及有界缺口分类，逐条诊断按需读取，不恢复页面或语义阅读顺序：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_ofd.py\" --check")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_ofd.py\" './input.ofd'")
# 仅明确要求结构时：
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_ofd.py\" './input.ofd' --view full")
```

普通读取与同页游标续读由 OFD 主入口自包含指导；结构、复杂来源/故障处理按任务加载，只有明确保存并交付 JSON 时才读取 task-delivery 参考。字符统计与本轮验证见 [OFD 提示词精简记录](docs/maintenance/ofd/prompt-loading-20261118.md)，不代表真实宿主 Token 实测。

OFD 创建、生成、编辑等写入服务暂不提供。已有文件的读取与分析保留；源码中的生成实现、字体和历史证据仅供后续恢复，不属于运行包。旧 ZIP 不会自动改变，部署时应更换为按当前清单新建的只读运行包。

OFD 离线运行包由统一工具构建到 `dist/runtime/ofd-runtime-<version>.zip`；完整目录独立安装，不依赖相邻 Skill。版本化 ZIP 按现有 `.gitignore` 规则不纳入版本控制，源目录和 README 是维护入口。

### PPTX

独立入口见 [pptx](skills/pptx/SKILL.md)。普通读取直接从入口执行；创建才加载 [创建参考](skills/pptx/references/creation.md) 和输入契约，结构字段或续读按需加载对应参考，不递归预读。在满足其环境约束的解释器中先自检。用户上传文件只在任务目录顶层定位，文件名含空格时作为一个参数引用；配置中明确引用的 SVG 和图片可使用安全的任务相对路径：

```console
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" check
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" inspect "input.pptx" --summary
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/pptx.py" inspect "input.pptx" --slides 1-3 --notes omit
```

`inspect` 默认保留原文字/备注字段，并返回受支持的结构化表格和图表保存值及内容缺口；缓存不等于最新数据。选页、备注省略与字节预算仍全包验证。默认整页续读，单页过大明确失败；显式 `--within-slide` 返回可无损重建单页 JSON 的有界片段，不可独立解析或当全文。续读须原样传回 `--cursor` 并重复原选项。有限 PNG 零填充兼容需显式启用，结果保留 partial 并退出 3；不是对任意损坏文件的恢复。创建只接受声明的 SVG/配置子集并拒绝覆盖，不代表任意 PPTX 编辑或视觉验收。详细接口见 [PPTX 文档](docs/skills/pptx.md)。

### 交付物归档与受控清理

Word、WPS 与工作簿的连续修改以当前用户消息及其 `questionId` 为界，在 `./` 处理工作稿。逐个文件以最后一次写入回执的实际 `output` 和原始发布 `sha256` 为准。Word 和 WPS 在编辑参数中用 `--expected-input-sha256` 绑定该摘要。`same_turn_edit_ready=true` 确认本轮台账归属，编辑范围由各 Skill 的契约决定。跨轮首次编辑保留交接原件并另存修订稿。

TLL-XLSX 同轮继续修改同一份成果时，默认用 `--continue-edit` 更新同名工作稿及其归档。归属或摘要未核验通过时暂停续改并核对回执。同轮另存仅用于用户明确要求副本或交付独立成果。

最新工作稿已发布但归档失败时，告知用户该状态，再用原回执文件名和摘要单独补归档；重试使用当前 `questionId`，不回填旧轮。`cleanup_complete=false` 时只处理本轮明确归属的残留，不重做生成。工作区的旧版账本不自动迁移或删除。独立新建和导出仍使用各入口原有命名规则。详见[连续编辑与归档恢复](docs/maintenance/artifact-lifecycle/document-revisions.md)。

文件型 Skill 使用随包入口归档并收尾。自动归档和补归档逐件使用原始发布 SHA-256，先校验主文件和完整暂存副本，发布后再核验。原名更新还须匹配已登记的编辑版本和候选身份。整批归档尝试结束后清理本轮拥有的临时文件。已核验归档保留成功状态，清理失败单独报告。补归档传实际裸文件名和原回执摘要，多个文件按顺序各传一个 `--sha256`。跨表工作流通过声明支持发布摘要的 XLSX 提供方归档两份最终文件。回执分别保留最终清单、是否尝试、归档状态、核验结果、机器消息、用户提示及清理状态，业务入口沿用各自退出码。TL-PPTX 与跨表工作流自行创建临时输入时，使用各自随包的 `lifecycle.py` 登记、封存和清理。独立公共包已退出运行分发，代码来源和迁移范围见 [下架说明](docs/maintenance/artifact-lifecycle/retirement.md)。

失败、部分成功或归档结果未确认时，默认回执中的 `archive_diagnostics` 给出已知原因。按原因条目的文件名和中文 `message` 说明实际发生了什么，不能确认具体原因时明确说明。批次原因可覆盖整份清单。

用户回复以纯文本列出已核验的实际裸文件名，并说明真实归档状态和已确认的失败原因。文件生成与归档路径、任务 ID、原始摘要、回执和日志留给模型核验或恢复。禁止将这些内部信息写进回复或链接目标。归档回复中不把文件名做成链接。

### Skill 开发规范与检查器（skill-development-standards）

用于开发、审查与发布 Skill。主入口见 [Skill 开发规范](skills/skill-development-standards/SKILL.md)。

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
- **XLSX**：原生编辑仅支持受控单元格操作，不支持任意结构编辑；不直接读取 WPS 专有格式，ET/ETT 使用 [et](skills/et/SKILL.md) 技能。其 BIFF8 子集、样本清单与验证记录见 ET Skill；公式读取的是保存缓存，不重算。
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

本地可用 `python3 -I -S -B tools/precheck.py` 检查工作区改动。可选 `--skills <名称...>`、`--all`、`--with-tests` 和 `--json`。预检拒绝链接路径，并独立检查变更 Python 的语法。有 Python 变更且 Pylint 不可用时，报告 `incomplete` 并退出非零。分层回归 `tools/run_all_tests.py` 默认串行，可用 `--jobs 4` 并行。已选套件全部跳过会失败，未选或缺少可选依赖的层见 `not_run`。

仓库全量静态检查可用 `uv sync --locked --all-groups` 准备开发环境，再运行 `.venv/bin/python -I -B tools/precheck.py --lint-only --all-python`。预检按测试实际导入的 ET、WPS、TLL-XLSX 或组合路径分组，避免同名模块互相遮蔽。新增需要不同导入路径的仓库测试时同步 `tools/precheck.py` 的 `TEST_LINT_GROUPS`。可选 `benchmark-tokens` 组提供 `tiktoken`，已包含在 `lint` 组中，仅精确分词统计需要预置离线编码缓存。各 Skill 运行依赖不变。

仅检查 Python 时使用 `tools/precheck.py --lint-only`，默认检查工作区改动。检查全部已跟踪 Python 文件用 `--lint-only --all-python`，对比提交用 `--lint-only --diff-base REV`。与 `--all`、`--skills` 或 `--with-tests` 混用会报参数错误并返回 2。

`--layer tl` 或全量回归加 `--include-tl` 会逐项核对五个 TL 测试目录，缺失即失败。独立运行包回归请使用仓库外的 Python 环境，具体要求见[开发验证说明](docs/README.md)。

从仓库根运行文档防漂移检查及其回归：

```console
python3 -I -S -B tools/check_project_docs.py
python3 -I -S -B -m unittest discover -s tests -p 'test_project_docs.py' -v
git diff --check
```

检查覆盖当前 Skill 清单、导读版本、仓库内相对链接与锚点；不联网验证外部链接，不执行全部示例，也不代替 Mermaid 解析、图意审阅或业务测试。

仓库维护约定见 [AGENTS.md](AGENTS.md)。新建、修改、导入、迁移或发布 skill 前，先读取 [Skill 开发规范](skills/skill-development-standards/SKILL.md)。规范附带标准库检查器和测试；`.agents/skills/skill-development-standards` 通过相对符号链接指向同一份规范。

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

PPTX 的历史 Linux 基线验证记录见 [标准库 PPTX 验证记录](tests/pptx/verification.json)：92 项回归（新增 26 项）、严格结构检查，以及开发阶段独立读取器的内容核对。桌面视觉、真实业务样本、Windows 与专用宿主触发未验证；开发核对工具不属于运行依赖。

## 迁移来源与许可

`pptx` 以 `JohnParken/ppt-master` v6.8.0、提交 `5e8856be0da8e6bc85c4aa28acc614478f7b7137` 的转换子集为基线，保留上游 MIT 及形状数据的原始许可与通知；范围见 [PPTX 来源说明](skills/pptx/references/provenance.md)，逐文件来源记录见 [上游迁移清单](tests/pptx/upstream_manifest.json)。
本次从 v6.5.0 迁移文字度量与基线、图表样式及跨页包名分配、合并表格样式和公式备用显示，并同步只读与资源预算边界。运行仍仅需 Python 标准库；完整上游的浏览器、来源转换、图片 API、模板回填与动画工作流未移植。

本次于 2026-10-23 从本地相邻项目复制，首次迁移保留原目录名称及 skill 内部文件内容，排除系统缓存文件；随后将本仓库的 `minimax-xlsx` 更名为 `xlsx`，同步更新名称和路径引用，脚本及资源内容不变。复制的是来源项目**当时的工作区内容，包含未提交修改**，不是对应提交的纯净快照。来源仓库当时的 HEAD 仅供追溯：

| 本地来源项目 | HEAD |
| --- | --- |
| `minimax-skills` | `c76df1161a0ae889604da6db9d1ecb90bf12f687` |
| `skills` | `0f0895690dfde8c203e6c2f5dbbac5a2615faf5e` |

`xlsx` 声明采用 MIT，来源项目的许可文本保存在 [licenses/minimax-skills-MIT.txt](licenses/minimax-skills-MIT.txt)。`skills` 来源项目的 README 将 DOCX 等文档 skills 描述为 source-available；本次本地 DOCX 目录没有独立许可证文件，未为其补写或推定新的许可证。本仓库不以单一许可证覆盖两个来源。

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

当前技能的正反与混合选路场景见 [当前人工边界期望](tests/skill_selection_current_cases.json)，它不是模型准确率。旧四技能的 [固定正反例](tests/skill_selection_cases.json) 与 20 项选择模拟保留为历史证据，不作为当前源码或真实宿主自动触发验收。

OFD 政务原件相关验收证据已因既有 Library scope 拒绝撤回，不计为有效授权验收。此前本批 OFD ZIP 含该项派生元数据和说明，不应使用，保留但停止交付；仅从清理后的源码重建新的本地 OFD 包，不读取旧 ZIP，不上传。其他合成回归与允许样本证据单独保留。


## 自检与执行结果回传

自检成功仅证明相应环境或结构检查通过，不等于文件已生成或产物已验收。各入口保留原文本/JSON契约，环境检查增加明确范围标记 `check_kind=environment artifact_validation=not_run`。保留同次调用的可见输出、状态、退出码和截断信息；输出缺失或状态不明时如实报告，不把非零退出的结果丢弃。

宿主可能分别回传 stdout/stderr，也可能合并或添加状态文字；不要假定通道、字段或包装格式。先核对工具执行状态、可见退出码和截断，再按对应入口的契约判断业务状态、partial 与覆盖；工具调用成功不等于进程或业务成功。仅在能可靠分离且确认完整时解析 JSON，无法判断就停止依赖操作并报告。不要为了补日志盲目重跑写操作。宿主提供的虚拟结果路径只能通过其指定的读取工具访问，不能当成本机 Shell 路径。`print` 不保证宿主或模型收到输出，也不改变现有机器可读接口。

大结果先选对应入口实际提供的有界视图，逐段保留来源身份、游标、覆盖、遗漏及 partial；仅在支持续读且来源未变时继续。投影、预览和截断不是全文。OFD `reading` 支持按文档/页范围和模板来源筛选，以绑定输入哈希、范围及筛选条件的游标续读长文本；选中页仍在内存，未选XML内容不在该视图的检查范围。

仓库维护与接入可用 [run_skill_check.py](tools/run_skill_check.py) 执行固定自检入口并输出独立回传 JSON；[入口清单、用法及边界](docs/check-execution.md)列出全部 Skill 和未验证范围。该适配器不随独立 Skill 发布，不安装或修改项目专属 execute 工具；原 Skill 命令仍可直接执行，宿主按原生接口回传。

适配器登记的标准库环境自检标识为 `dps`、`et`、`wps`、`ofd`、`pptx`。完整源码目录使用 `skill-structure --skill <名称>` 检查。TLL-XLSX 的源码和解包后的安装目录均可独立进行严格结构检查。TL-DOCX 和 TLL-XLSX 使用各自的预置解释器与主入口自检。 [TLL-XLSX 验收](docs/skills/tll-xlsx.md#验收)

## 云端 Linux 生产发布验收规范

[Linux 验收清单](docs/linux-release-acceptance.md) 原方案固定于 2026-10-29 的三个历史 ZIP，不代表当前全部 Skill 均已通过验收，也不表示这些 ZIP 等同当前源码；当前源码验收应按该页新增的入口选择测试。原方案明确：
- 固定发布包 SHA-256 哈希校验与完整解包校验。
- 采用非 root 运行用户、安装目录只读、任务目录可写以及 `/tmp` 限制等真实生产环境约束。
- 业务成功、业务失败、序列化失败、语法错误、归档受阻、删除受阻等 9 类案例的独立验证标准。
- 外部控制器强制中断（SIGKILL、进程组终止、整容器强停与宿主重启）下的文件保护与恢复验收，明确被 SIGKILL 的进程无法自行执行收尾，必须由外部恢复控制器核验清单与回执后完成清理，避免使用模糊进程名或破坏交付物。
- 宿主集成 10 项能力验证（空参数/重复 call_id、双通道回传、退出码保留、结果截断标记、`/large_tool_results/` 专有读取、脱敏保护及云空间真实状态反馈）。

## 历史维护与验收记录

整理前的完整导读、历史变更和验收记录保存在[历史归档](docs/maintenance/history/repository-guide-20261211.md)。日期化证据仅代表原记录的基线与验证范围。
