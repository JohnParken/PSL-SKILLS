# 项目 Skill 开发约定

全仓适用，维护路径相对仓库根。只改授权范围，保留已有改动。仅分析或审查时不改文件，给出定位、证据、影响和建议。

## 目标运行环境与跨平台开发

Skill 优先在 **openEuler（Linux）** 运行和验收，其他平台结果单列。开发工具兼顾 macOS、Windows、Linux，检测路径、权限、锁和命令入口等平台能力。缺失须报告，不降低安全要求或引入多余依赖。

## 开发与业务执行

- 维护先明确目标、不变行为和验收条件，自主实现。遇阻查因调整，只停受阻步骤。禁止削弱测试、安全检查或改预期求通过。
- 独立操作尽量合并调用，依赖项按序执行。已知位置直接读目标章节或函数。大文件、长行 JSON、差异和日志先用文件名或行号定位，再用脚本本地比对，限制合并后的总回显，只取所需字段、计数和异常上下文。保留各项退出码、失败和截断信息，全量核对须查全。
- 业务只走目标 Skill 公开入口和契约，不改定义。自检失败停依赖项，条件未变不原样重试。压缩后缺指令须重读真实入口。
- 本地回归先用默认 `python3` 和规定隔离参数，记录版本与依赖。条件不足报跳过或受阻。uv 项目环境、部署解释器、真实宿主分别验收。
- DeepAgents 执行业务用 `execute` 和部署方预置的 Skill 解释器。缺失、不可执行或依赖不符即停相关操作，不激活、不回退 PATH、不自动创建或安装。纯指导不执行环境命令。

## 必须读取的开发规范

新建、修改、导入、迁移或发布 Skill 前，须完整读取并遵循 [Skill 开发规范](skills/skill-development-standards/SKILL.md)，含仅改脚本、参考、资源、依赖或测试。未列出也按此路径读。`.agents/skills/skill-development-standards` 仅作发现用相对链接，禁止复制规范。

标头 `name`、`description`、`version` 为非空字符串。每次维护按宿主确认的 `America/New_York` 日历时间加 12 小时更新目标版本，核对描述（100–150 字符）、适用与易混淆场景。仅改导读不升 Skill 版本、不重打历史 ZIP。

## 上传办公文档的第一步

本轮上传办公文档先加载[文档任务导航](skills/document-navigation/SKILL.md)，再按指引在默认任务目录 `./` 执行 `ls -la` 并选格式专用 Skill。禁用 `read_file` 直读文档本体。独立部署需保证顺序时由宿主接入附件路由。

## 按需参考索引

操作前按任务读完下表和完成前检查的适用章节正文，混合任务取并集。标题和搜索命中仅供定位，不沿链接预读。仅同一任务中来源、版本未变且正文仍完整可用时免重读。

隔离回归先看指定用例和断言，只加载相关章节。涉及输入保护、安全、跨 Skill 交接或归档，测试和业务执行前均须读对应公开契约和细则。

| 任务 | 必读细则与关键边界 |
| --- | --- |
| 构建、发布、运行清单、跨 Skill 变更 | [源码与分发](docs/agent-guidelines/runtime-and-packaging.md#项目源码与分发边界)、[独立运行与协作](docs/agent-guidelines/runtime-and-packaging.md#skill-独立运行协作与测试边界)。基础 Skill 自包含，生产不依赖仓库工具、测试或夹具。组合只用声明的公开契约，公共副本记录来源并验证一致性。 |
| 调整依赖 | [组件依赖](docs/agent-guidelines/runtime-and-packaging.md#tl-系列-skill-的组件依赖)及下行解释器要求 |
| 选解释器、业务命令或 uv 回归 | [生产与本地命令](docs/agent-guidelines/runtime-and-packaging.md#生产命令与本地测试解释器) |
| 定位安装、脚本、资源或格式特有文件名 | [路径定位](docs/agent-guidelines/runtime-and-packaging.md#skill-路径定位规则)、[命名与映射](docs/agent-guidelines/runtime-and-packaging.md#skill-文件命名与外部格式映射)。从真实入口确定 `<skill-root>`，不猜路径。业务文件留在任务目录顶层，输出与归档只传裸文件名，不换目录、挂载或用链接绕界。 |
| 编写或执行首步自检、环境故障 | [入口与自检](docs/agent-guidelines/runtime-and-packaging.md#执行环境约束与首步自检)、[最小自检与有界诊断](docs/agent-guidelines/runtime-and-packaging.md#最小必要自检与有界环境诊断)。仅读不要求写权限，不全盘探测，核对真实退出码与必需标记。 |
| 维护入口、参考加载或读取能力 | [按需加载](docs/agent-guidelines/reading-and-delivery.md#建议运行时按需加载与注意力管理)、[默认内容输出](docs/agent-guidelines/reading-and-delivery.md#读取型-skill-的默认内容输出) |
| 生成、编辑、发布、恢复业务文件或维护交付 | [归档与清理](docs/agent-guidelines/reading-and-delivery.md#有文件交付物的归档与临时文件清理)、[统一归档与回执恢复](docs/agent-guidelines/reading-and-delivery.md#统一归档维护约束)。仅用本轮有效 `questionId`，不覆盖归档。归档失败保留已验收主件，仅重试归档。业务、归档、清理分报。 |
| 调整 CLI 输出、宿主执行、工具回传或错误处理 | [脚本输出与宿主回传](docs/agent-guidelines/reading-and-delivery.md#脚本输出与宿主回传契约) |

### TL 系列 Skill 的组件依赖

`tl-` 按需声明组件、版本和部署条件。ET 用标准库，可选 lxml。WPS 仅用标准库。名称和前缀不决定优先级。改 Python 直接依赖须同步 `requirements.txt`、入口、自检、项目说明及依赖组，执行 `uv lock`。

### 读取型 Skill 的默认内容输出

按用户范围和实际能力默认返回可见内容与来源。保留 partial、遗漏、截断、覆盖及安全提示，区分保存值、公式、重算和推断。按公开接口有界续读，摘要不作全量。OCR、外链、重算和外部工具须有能力、依赖及授权。分别验证脚本输出、宿主回传与模型实收。

## 完成前检查

必做及用户指定验证逐项执行，保留次数、顺序和分环境验收。对照断言一次采集回执与退出码。同一任务中输入、实现、环境未变时复用已通过的直接证据，仅补验缺口、失败和变更影响。要求完整、无损、保持不变或排查隐患时，独立比对断言未覆盖的关键属性，报告差异与未验证范围。

| 变更范围 | 必做验证 |
| --- | --- |
| 仓库代码、文档或接口 | 按[项目文档同步](docs/agent-guidelines/docs-and-testing.md#代码与项目文档同步维护)核对受影响的 README、docs、图表与示例，保留历史基线。运行 `python -I -S -B tools/check_project_docs.py` 和 `git diff --check`。 |
| 维护 Skill | 核对[说明与依赖](docs/agent-guidelines/docs-and-testing.md#更新时的依赖与说明一致性)和[完成前检查](docs/agent-guidelines/docs-and-testing.md#完成前检查)。用 Python 3.10+ 从仓库根运行 `python -I -S -B skills/skill-development-standards/scripts/check_skill.py <目标Skill目录> --strict`。 |
| 改执行逻辑 | 跑相关测试及实际流程，验证变化和不变行为。结构检查不能替代业务验收。 |
| 改 Python 或运行相关检查 | 遵循[Python 检查](docs/agent-guidelines/docs-and-testing.md#python-代码检查与命名规则)。修改后按项目配置跑 Pylint，修复本轮涉及的 E/F、C0103，审阅其余诊断。每行一条语句、最多 200 字符，Skill 内每个 Python 文件最多 1000 个物理行。 |
| 改分发边界或跨 Skill 行为 | 分发变更跑源码、打包安全和 `tests/test_skill_runtime_packages.py` 独立安装验收。跨 Skill 验证双方及独立组合部署。 |
| 构建或发布 | 按[打包说明](docs/packaging.md)用已审阅的白名单构建，核对文件、版本和 SHA-256，保护许可，不覆盖或清理历史包。 |
| 维护开发规范 | 仅用户明确要求时按[维护规范本身](docs/agent-guidelines/docs-and-testing.md#维护规范本身)修改规则或检查逻辑，检查器变更跑自测。 |

只清理本次创建且可安全删除的临时项，保护原件、已有文件和许可。记录平台、命令、版本及结果，区分通过、失败、跳过和未验证。
