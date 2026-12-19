# PSL-SKILLS 架构与功能文档

Office 高密度中文渲染：[首批修复与验证](maintenance/rendering/high-density-20261129.md) · [卡片、页码和合计行后续](maintenance/rendering/high-density-followup-20261129.md) · [饼图、宽表和同行双图](maintenance/rendering/extreme-layouts-20261129.md)。

2026-11-16：移除脚本对 uname 的直接及已确认间接依赖，修复旧版 Python 在 Linux 分支导入 uuid 的阻断；[根因与验证边界](validation/uname-sandbox-20261116.md)。

运行检查按任务区分：仅读只做指定最小自检，输入可读即读；实际写入才检查写入能力，纯指导不执行环境检查。不主动倾倒挂载/系统信息，不以根目录只读推断任务目录不可用，安全检查保留。详见[说明](minimal-runtime-checks.md)。

本文档集逐一说明仓库中的 12 个 Skill：功能范围、实际模块、执行流程、输入输出、依赖、失败与部分结果边界。架构图描述当前实现与任务交接，不表示存在统一的自动路由服务。

文档读取 CLI 的整次 stdout 预算与续读验收见 [读取预算验证](maintenance/reading-budget/validation.md)。

当前输出契约：业务交付只接收裸文件名，固定写任务根目录 `./`，不接受 `./文件名` 或任何输出目录。输入、内部归档和受控临时工作区不变；详见各技能当前入口与 [输出契约和迁移](output-filenames.md)。裸文件名迁移曾发布至 `9fcf9fc`；旧日期验收记录不代表当前测试。

宿主返回的 `/large_tool_results/` 仅由宿主 `read_file` 按实际 schema 读取；不可用或不完整时报告缺口并停止依赖，不把结果引用交给执行器或猜路径。普通业务文件仍遵循各自约定。

## 组件依赖政策

项目中以 `tl-` 开头的 Skill 允许按需使用第三方组件，不限于 Python 标准库；实际使用范围、版本、部署与自检条件以各 Skill 当前声明为准。独立 XLSX Skill `tll-xlsx` 固定使用 `openpyxl==3.0.7` 和 `pandas==2.3.3`。ET 核心使用标准库，可选 lxml，WPS 的 Python 运行时仅使用标准库。各 Skill 均适用独立运行、路径和交付约束。当前 `tl-docx` 使用 `python-docx==1.2.0`，这不是所有 TL 技能的统一依赖。所有执行型业务 Skill 的部署命令均显式调用 `"<skill-root>/scripts/.venv/bin/python"`，部署方预先配置，缺失即停止且不自动安装；启动参数仍按各技能自检约定。详见 [项目约定](../AGENTS.md#tl-系列-skill-的组件依赖) 与 [运行包说明](packaging.md)。

## 阅读基线

- 2026-11-12 新增纯指导 `document-navigation`，保留其他 Skill 独立入口；[本轮记录](maintenance/document-navigation/validation-20261112.md) 单列实际测试与真实 DeepAgents 宿主尚未验证的条件，不改写以下历史基线。
- 同日按用户建议将导航选择条件扩为通用文档处理意图，无需格式或位置已知；[更新验证](maintenance/document-navigation/intent-trigger-20261112.md) 保留前版记录。
- 仓库：[JohnParken/PSL-SKILLS](https://github.com/JohnParken/PSL-SKILLS)。
- 当前相关复验基线为 `7b505998d2be1db7a91ecb43813c9ad3926e858c` 加本轮工作区变更，见 [Box Linux 复验](validation/box-linux-repairs-20261118.md)。
- 2026-11-12 的 ET 容错读取、文档导航与归档展示证据见 [分批提交记录](maintenance/commit-preparation/validation-20261112.md)。裸文件名迁移结果见 [当时记录](output-filenames-validation.json)。
- 此前对全部 10 个 Skill 进行运行包与维护材料分离；当时验收基于 `e86522e` 加当时变更，记录于分批提交前。当前源码版本以表中为准，历史包与验收以各自记录和 Git 历史为准；详情见 [项目结构和运行包](packaging.md)。
- DOCX 字体编辑路由、独立差异保护与相关历史回归见 [TL-DOCX 编辑契约](../skills/tl-docx/references/edit-copy.md)；历史记录的基线、平台和范围不能自动推广到当前版本。
- 覆盖依据：当前工作树中所有 `skills/*/SKILL.md`，不将历史分发 ZIP、测试夹具或参考文件当作额外 Skill。
- 本目录是仓库维护文档，链接相对于当前 Markdown 文件。不是新的 Skill 入口，也不改变各 Skill 的主入口、版本、运行时依赖或授权要求。
- 图表使用 Mermaid。支持 Mermaid 的 Markdown 阅读器可直接显示；不支持时，代码块仍保留完整结构与连线说明。

- [Python 文件行数规范与拆分](python-file-limit.md) 保留当时的维护与验收基线；历史发行记录不作为当前版本验收。

## 按 Skill 阅读

| Skill | 基线版本 | 文档内容与核心边界 |
| --- | --- | --- |
| [document-navigation](skills/document-navigation.md) | 20261216.1227.4201 | 在 `./` 用 `ls -la` 核对混合格式、未指明名称或需盘点的附件，再按实际格式、操作与可用能力交接。单一明确格式可直接使用具备所需能力的入口。 |
| [general-writing](skills/general-writing.md) | 20261216.1227.4201 | 原 `bank-writing` 更名升级：通用职场、新媒体、商业方案、技术学术、跨语言英文、创意演讲及银行材料写作、去AI味与错别字核稿，党建表述按原文、主体和时点审校。支持长文共创门控、分级占位交付及通用/银行双模月报复盘。默认交付文本，DOCX/PPTX 按需交接 `tl-docx`/`tl-pptx`。 |
| [tl-docx](skills/tl-docx.md) | 20261217.1310.3007 | 基于 python-docx 的独立 Word 入口。普通读取默认有用内容与图表，整次 stdout 最多 32 KiB，编辑 run 用 `--details` 定位，超长记录自动续读；新增长稿分段写入任务目录草稿后生成，支持继承标题、表格/图表缓存、报告导出、Profile、分节尺寸、模板替换与受控编辑。 新增定向表格读取、按业务键原位批量回填和合并表头数据区的模板行批量追加。 |
| [tll-xlsx](skills/tll-xlsx.md) | 20261219.1222.4390 | 支持选区建议、明细行分类、金额单位证据、计量单位与筛选明细核对、空结果保护及统计勾稽复核。读取 OOXML 线程批注、图形表格和已存透视表定义。支持业务表头、期间、金额单位和编号核对。固定 `openpyxl==3.0.7` 与 `pandas==2.3.3`，作为自包含 Skill 提供 XLSX/XLSM 与 CSV/TSV 读写、紧凑分页、预览、画像、已有 XLSX 排序、筛选、去重和删行另存，支持配对 ET 原件隔离无关错误值，按所需字段核验交接，编辑与填报默认继承并校验原格式、保留缓存的受控编辑、公式和图表、ET 原件按键回填和表头续填、多源模板填报（`workflow`）、条件统计（`compute`）、专项分析与自动归档。支持同一安装根下与 et 直接进行内存交接和多文件核验，发布前检查明细和清空风险。 |
| [wps](skills/wps.md) | 20261219.0630.5479 | 默认精简 content 读取文字、表格/嵌套关系、对象文字及支持的二进制/OOXML 图表保存值（含带宏 `macroEnabled.main+xml` ZIP 文档只读提取并严格忽略 `vbaProject.bin`）；PNG和布局证据显式 maximum，原结构显式 --profile full；创建或重排 RTF，从 DOCX 导出 RTF/MS-DOC。 新增定向表格读取与按业务键受控填表，并在 RTF 重建时保留可核验的表格样式。 支持独立 MS-DOC 格式核稿及 `--check-preset official` 公文预设校验。 |
| [et](skills/et.md) | 20261219.1222.4390 | 支持选区建议、明细行分类、金额单位证据、计量单位与筛选明细核对、空结果保护及统计勾稽复核。读取 OOXML 线程批注、图形表格和已存透视表定义。支持业务表头、期间、金额单位和编号核对。ET/ETT 的 BIFF5/7核心、BIFF8/OOXML 保存值（BIFF8 SST 异常 FormatRun 仅忽略格式并保留正文与续块）；分级恢复受损工作表和共享字符串，隔离绘图内部异常，单列文本框说明，按筛选记录、指标及透视维度核验统计，报告业务填报质量并支持 XLSX 交接。CLI 默认紧凑行聚合有界内容页（含首屏 `value_read_summary` 与按需提示降噪，支持 `--range`/`--visible-only`/`--search` 与 `--summary` `non_blank_range`），原 schema 用 `--profile full`；表头预览与统计默认 `--source-diagnostics compact` 聚合源诊断；不重算公式、不写回办公文件。 支持统一 `compute` 与按业务键输出。 |
| [ofd](skills/ofd.md) | 20261203.0802.2220 | 只读 CLI 按页提取正文和页码，通过 stdout 返回内容、续读游标及有界缺口分类。 |
| [tl-pdf](skills/tl-pdf.md) | 20261206.2056.5782 | PDF 目录和关键词定位，正文、表格与表单详情，进程内自检和有界读取、单页 PNG 及显式本地 OCR。 |
| [dps](skills/dps.md) | 20261206.0033.0320 | 读取 WPS 演示、模板及旧版 PPT/POT，支持当前页序与页内续读。 |
| [pptx](skills/pptx.md) | 20261211.2108.3030 | 受限 SVG 创建；读取支持 `--summary` 总览、`--search` 全稿检索与默认 32 KiB + `--view compact` 分页（`--view standard` 取完整字段，`--full` 仅在结果可放入 32 KiB 时返回，`--allow-office-compat` 可省略本地附件链接，并兼容有限 Office 媒体和元数据），提取隐藏页、图注、外链、SmartArt、表格/图表缓存与诊断；内置 16 种 `layout`，含原生矢量流程、分层、象限、漏斗与对比图示、`layout_warnings` 与 `--readback` 一步校验；不任意编辑。 |
| [tl-pptx](skills/tl-pptx.md) | 20261216.1227.4201 | 完整原生能力与安全入口迁移；纯离线本地执行且无浏览器渲染预览，支持只读有界 `inspect`（可显式省略本地附件链接）、批量文本测量/SVG 预检、`quick` JSON 速览、SVG 新建/完整 builder/导入、工作区 SVG 读取与副本、重建，保留模板和普通备注，移除旁白/字幕/视频及旧布尔轮廓残留。 |
| [skill-development-standards](skills/skill-development-standards.md) | 20261130.1600.4911 | Skill 维护规范与静态检查器；结构检查不能替代真实业务、视觉或宿主验收。 |

分层回归使用兼容的 Python 运行 `tools/run_all_tests.py`，默认串行，`--jobs 4` 可并行执行独立套件。标准库套件使用 `-I -S -B`，TL 源码与依赖型验收驱动使用 `-I -B`，独立包测试仍按各自生产条件启动子进程。已选套件全部跳过会失败，未运行的可选套件见 `not_run`。选择 `--layer tl` 或全量回归加 `--include-tl` 时，缺少任何已声明的 TL 测试目录都会失败。

完整验收使用 `--include-tl --include-runtime --tl-python <外部解释器>`，并按 TL-PPTX 独立验收要求预置 `TL_PPTX_TEST_VENV`。运行时验收会核对 `--tl-python` 与可选的 `TLL_XLSX_TEST_PYTHON`，启动路径、符号链接目标、实际环境前缀和模块搜索路径都应位于仓库外。仅将仓库内的 Python 可执行文件链接到外部解释器仍会被拒绝。

变更驱动检查使用 `tools/precheck.py`，可选 `--skills`、`--all`、`--with-tests` 和 `--json`。前三个参数不能与 `--lint-only` 混用。仅检查 Python 时可用 `--all-python` 或 `--diff-base REV` 指定范围，默认检查工作区改动。预检独立检查变更 Python 的语法，有 Python 变更且 Pylint 不可用时报告 `incomplete` 并退出非零。

## 整体架构图

```mermaid
flowchart TB
    U["用户任务与已授权输入"] --> H["宿主与模型：确认任务、素材和实际 Skill 路径"]
    U -.->|"上传文档优先导航"| N["document-navigation：列出附件并选择格式技能"]
    N -.->|"交接已核实上下文，仍有缺口则停止依赖操作"| H
    H --> B["general-writing：通用与银行纯文本写作及经营解读"]
    H --> TD["tl-docx：使用 python-docx 的独立 Word 入口"]
    H --> W["wps：文字读取、RTF 重排、DOCX 转 RTF/MS-DOC"]
    H --> LX["tll-xlsx：固定 openpyxl 3.0.7 与 pandas 2.3.3 的独立表格 Skill"]
    H --> E["et：ET/ETT 只读与统计"]
    H --> O["ofd：正文优先；显式结构"]
    H --> PDF["tl-pdf：PDF 定位、读取与复核"]
    H --> DP["dps：WPS 演示与旧版 PPT/POT 只读"]
    H --> P["pptx：受限 SVG 创建与整包验证、有界读页"]
    H --> TP["tl-pptx：演示文稿创建、读取和工作区重建"]
    B -.->|"已授权 DOCX 交接"| TD
    B -.->|"已授权 PPTX 交接"| TP
    B -.->|"批量读取计算按需交接，保留来源和部分结果"| LX
    B -.->|"ET 来源按需交接，遵守提供方能力范围"| E
    H -.->|"需显式归档时调用任务所属包"| R["各包自带生命周期运行时：独立分发"]
    TD --> R
    TP --> R
    LX --> R
    W --> R
    S["skill-development-standards：维护规范与静态检查"] -.->|"仓库维护时约束上述 Skill"| H
```

- 实线表示当前调用、能力组合或入口选择；虚线表示条件性交接或维护约束。连线不是无条件自动执行，也不扩张用户授权。
- 导航是可选的指导步骤；图中的交接由宿主与模型完成，没有新增调度程序。具体选择见 [导航说明](skills/document-navigation.md)，格式 Skill 保留原有自检和独立执行能力。
- 多份交付先列齐目标，按依赖逐件生成或编辑并核对回执。答复前检查全部实际文件及收尾状态。
- `tll-xlsx` 在进程内集成 `workflow` 多源模板填报引擎，经 `run_xlsx_task.py` 发布、归档与清理；涉及 ET 来源时，由 `et` 导出完整只读 JSON（`--profile full --output <临时文件.json>`）交接，不在跨 Skill 间传递目录或启子进程。
- general-writing（原 bank-writing）的表格与文档/演示连线表示宿主按实际能力组织的可选交接，纯文本写作无需安装提供方；没有新增自动调用接口、私有导入或表格写入授权。
- 文件型 Skill 使用随包归档；组合型流程可调用已声明提供方。仓库维护基线用于校验随包副本。见 [下架与来源说明](maintenance/artifact-lifecycle/retirement.md)。
- 宿主持久化发布回执供上下文压缩后恢复，按发布摘要核对补归档结果。见 [原回执恢复与宿主验收](maintenance/artifact-lifecycle/receipt-recovery-20261130.md)。
- OFD 是独立标准库只读实现，通过 stdout 返回提取结果，无需归档。

## 共同任务流程图

下图是阅读各 Skill 的共同检查顺序，具体命令、状态字段和退出码以对应主入口为准，不能统一套用。

```mermaid
flowchart TD
    A["确认用户目标、输入来源与交付格式"] --> B["读取目标 SKILL.md 并定位真实根目录"]
    B --> C["确认任务目录、输入权限与适用环境"]
    C --> D{"该 Skill 的首步自检通过且结果完整？"}
    D -->|"否或不明"| E["停止依赖操作，报告具体缺口"]
    D -->|"是"| F["按任务直达参考；有界读取保留绑定续读与覆盖"]
    F --> OP["执行实际任务或调用适用入口"]
    OP --> G["检查可见执行状态、退出与截断；按入口核对业务状态"]
    G --> H{"内容与产物按约定完成核验？"}
    H -->|"失败"| I["保留真实失败状态，按原清单安全收尾"]
    H -->|"部分结果"| J["保留 partial、覆盖与遗漏；仅按允许范围继续"]
    H -->|"通过"| K["文本交付或文件交付"]
    J --> K
    K --> L["有文件时分别核对主文件、归档与清理；完整归档即提示云空间"]
    L --> M["提供真实结果，说明未验证范围"]
```

## 阅读时容易混淆的边界

1. **自检与内容验收不同。** 解释器可用、目录可写或内存样例导出成功，不代表用户文件已验收。静态包结构检查也不代表办公软件视觉显示、分页或跨平台兼容通过。
2. **退出码不能跨入口通用解释。** 例如 DOCX runner 的新建、编辑或恢复路径在业务未失败但清理未完成时退出 3；归档状态仍须另行检查。WPS 不同操作对 `partial` 有不同退出契约；应同时读取该命令的 JSON/诊断。
3. **有界视图不是完整数据。** 概况、分页、前几行或有限表格预览用于定位。完整统计必须基于声明的完整区域，并保留截断和数据质量信息。
4. **格式识别不是完整支持。** WPS、ET、OFD、PPTX 都声明格式子集或读取边界。存储文字不一定可见，缓存不一定最新，文件后缀不一定等于内部格式。
5. **发布、归档、清理分别报告。** 主文件成功但归档失败时保留主文件；不能通过重复生成掩盖收尾问题，不删除未知历史文件。
6. **版本与契约版本不同。** 时间戳 Skill 版本用于发布追溯，CLI 的 schema/protocol 用于接口兼容检查，二者不可互换。
7. **核对文件内 AI 声明。** 首批 Word/WPS、XLSX/XLSM 和 PPTX 的交付入口使用 `--ai-notice`。发布前核对文件内的可见声明，再按相应入口核对归档。文件回读和客户端视觉检查各自记录。

## 最新实现中的读取与协作

- DOCX compact 表格摘要默认仅前两行；完整表格用 rows 模式或原全文接口。DOCX、ET/WPS 与 PPTX 的可选字节预算计算实际 UTF-8 JSON（含元数据、游标及换行），不是 token 计量；默认块/页放不下明确失败，PPTX 可显式启用页内 JSON 文本片段续读。
- 新续读按各接口绑定源身份和选择条件。ET 分析保留全区域统计、质量分母和源 partial；PPTX 有界输出仍验证整包。旧默认和兼容游标不等于新接口，按对应页面核对。
- `tll-xlsx` 的 `workflow names`/`inspect`/`plan`/`apply` 在进程内直接调用随包工作簿与公式模块，不猜相邻安装布局。
- XLSX 写入索引仅活在一次操作内，不缓存跨任务数据；既有错误与非目标保护保持。维护基准中的耗时、字节和计划读取场景不等于真实宿主轨迹或 token 节省。
- PPTX、TL-PPTX、WPS 与 TL-DOCX 自动归档以原始已验证发布 SHA-256 绑定源文件与完整候选，在独占发布链接前拒绝摘要不符并保留发布后核验；失败重试沿用原回执摘要，不重做生成。细节见各篇 [PPTX](skills/pptx.md)、[TL-PPTX](skills/tl-pptx.md)、[WPS](skills/wps.md) 与 [TL-DOCX](skills/tl-docx.md)。
- 归档成功时，以纯文本列出回执核验后的实际裸文件名，并提示“🎉 文件归档成功，请到云空间查看。 ☁️✨”。部分、失败、跳过或未知分别按实际报告。生成路径、归档路径及原始回执留给模型核验，用户回复不附文件路径或文件链接。

## 已有资料及本次核验

- [月报分析路由与增长分析增强](maintenance/bank-writing/monthly-analysis-20261110/validation.md)：当前 bank-writing 的判断分流、贡献/质量/机会流程与独立虚构请求执行，实际验证与宿主自动选择、真实月报等未验证项分开记录。
- [银行写作草稿与高压场景验证](maintenance/bank-writing/pressure-scenarios-20261115.md)：基于`3b81b0a`的9组13轮Codex合成观察，区分主代理语义评阅、证据一致性测试及未执行的真实DeepAgents验收；不修改Skill规则。
- [2026-11-10 描述与读取路径优化](maintenance/skill-review/optimization-451-20261110.md)：ET/XLSX 按需加载、七项描述、PPTX 数学结构缺口诊断；本机回归与未验证范围单独记录，不代表真实宿主选路或 token 节省。
- [自检与宿主回传契约](check-execution.md)：保留原有记录，注意其中日期和历史版本。
- [Linux 发布验收清单](linux-release-acceptance.md)：既有待执行方案，不因新增本组文档而自动变成通过报告。
- [2026-11-07 文档核验记录](skill-docs-validation-20261107.json)：当时的基线、版本、链接、图表核验、相关回归和未验证范围；不冒充当前全部业务重测。
- [2026-11-05 文档基线证据](skill-docs-validation.json) 原样保留，其中 Mermaid 12.3.0 解析结果和本机落地检查只对应旧文档。
- [文档防漂移检查](../tools/check_project_docs.py) 复核版本、覆盖及仓库内链接；该自动检查不证明图意、示例运行或业务语义。
- 各篇末尾列出实际主入口、核心模块和参考契约。源码内部仍沿用各 Skill 的路径占位符规则；本文相对链接只用于仓库浏览。

2026-11-07 的文档核验仅维护仓库级说明与文档检查工具，不更改 Skill 定义、业务代码、既有验收文件或历史发布包；后续 DOCX 运行包维护范围见上方单独记录。发现参考与实现不一致时在对应篇目中标注，不据文档任务擅自修补业务实现。


## 2026-11-09 路径契约维护验证

本轮明确 Skill 读取路径与执行器路径空间及映射的确认要求，保留任务数据边界；修复受控清理对安全 `./` 保护输入的处理，并同步 DOCX、XLSX、WPS 与公共生命周期的受控副本和来源哈希。历史验收和基线快照保留原记录，不作为本轮结果。

在 macOS 27.2 arm64、Python 3.13.12、Expat 2.6.3 上，`tools/run_all_tests.py` 运行 2444 项，0 失败、0 跳过；仓库级测试 327 项通过，含 11 个独立只读包与跨技能测试。在同机 Python 3.12.12 上，真实生成 XLSX 和 RTF 的测试在修复前复现带 configs 的 `./` 输入错误，修复后各自的 delivery 测试分别为 30/30 和 21/21；核对了输入不变、临时文件清理、无 configs 成功及危险路径拒绝。

未运行 Linux、Windows 或真实 DeepAgents 验证；Pylint 未安装，未执行。ET 和 WPS 源码目录的严格检查因先前已有缓存警告未通过；独立包严格检查通过。本机测试及静态检查不证明未测平台或真实宿主行为。

归档回复展示边界已统一：内部回执用于核验，最终回复及下载链接不得带出归档地址；实际主文件引用仍可交付。范围、检查证据与未验证项见 [归档展示复核](maintenance/artifact-lifecycle/archive-reply-privacy-20261112.md)。

当前内容优先读取与缓存清理的迁移、独立包验收及未验证项见 [集成复核](validation/content-reading-integration-20261116.md)。

DOCX 表内编号/公式文本及 WPS OOXML 图表/兼容分支的本轮边界与验收见 [报告要素集成复核](validation/report-elements-integration-20261116.md)。
