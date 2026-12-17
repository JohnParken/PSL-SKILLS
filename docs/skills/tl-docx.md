# tl-docx

计算结果用于自动填报前，须核对 `safe_for_automatic_handoff` 和 `review_required`。有待复核项时暂停自动填报，修正数据后重算。

本 Skill 属于允许按需使用第三方组件的 `tl-` 系列，不受“仅 Python 标准库”限制；当前实际依赖仍以下方说明及 `requirements.txt` 为准。本次政策调整未新增组件，不扩大已实现能力，路径、安全与归档清理约束不变。

新增定向表格读取、按业务键原位批量回填和合并表头数据区的模板行批量追加。

当前 Skill 版本 `20261217.1310.3007`。项目源码在 [Skill 入口](../../skills/tl-docx/SKILL.md)。Python ≥3.10，所有XML解析要求解释器内置 Expat ≥2.6.0，唯一直接依赖 `python-docx==1.2.0`。使用其文档对象及 XML 验证，标准库处理包边界、原始 XML 结构、续读、模板替换、发布和归档。`lxml`、`typing_extensions` 由上游组件传递安装。 [python-docx 1.2.0 依赖声明](https://github.com/python-openxml/python-docx/blob/v1.2.0/pyproject.toml)

对窄纵向版心、默认按内容分配列宽的 7 列以上密集公文文字表格，未显式指定字号时采用较紧凑的 10.5–12 pt；带正负号的数字与 pp/bp 词段预留宽度。保留各角色的显式字号；固定列宽、合并、含图片表格不自动收紧。

普通读、简单新建和编辑副本分别取对应参考。指定交付名时在 edit 的第二个位置参数传入该名并加 `--exact-name`；收到回执后核对实际名称。编辑副本已知原句、段号未知时，先用 `read --details` 获取精确定位。已确认正文段号后再缩小范围。长文按已确认的标题和续读游标读取。

短稿可在一次 `execute` 中将完整 JSON 送入 `tl_docx.py create` 的 stdin。长稿用 `draft start` 和 `draft append` 分次写入当前任务目录，再用 `create --draft ID --draft-bytes N` 生成、校验和归档。两种方式共用 16 MiB 配置上限。运行入口在归档尝试结束后核对草稿身份并清理，清理失败单独记录在 `cleanup.draft_removed`，保留原退出码和归档结果；生成前取消用 `draft discard ID`。独立不同名的文档可并发准备，发布与归档由任务目录锁串行。精确命名使用 `create "报告.docx" --exact-name`，同名冲突保护已有文件。正文读取回执在 coverage 报告已检查范围内的修订概况。 [分段生成示例](../../skills/tl-docx/references/create-long.md) · [原清单恢复](../../skills/tl-docx/references/writing.md#原清单恢复)

用户回复以纯文本列出已核验的实际裸文件名，并按实际状态提示归档。生成路径、归档路径、任务 ID、原始回执和日志留给模型核验或恢复。

交付 Word 文件时在正式写入命令加 `--ai-notice`。每页页脚用五号（10.5 pt）楷体_GB2312 居中显示声明。有效页脚按节确认，保留页码、原有页脚内容及正文。回执 `ai_notice_verified=true` 记录发布前的关系和格式核验，客户端分页按实际样件验收。

主标题或最后一个副标题后默认空一行，再接主送单位、正文、章节标题、表格等内容。默认公文空行固定为 28 pt。已有空段或显式分页、分节时保留原安排。 [简单新建](../../skills/tl-docx/references/create-basic.md)

创建时把表头放在 `rows` 第一行，并用 `header_rows: 1` 或 `header: true` 标记。检测到表格块的 `headers` 字段时给出改写提示。按报告需要通过 `widths_mm` 和后续标题块的 `format.space_before_pt` 显式调整。见 [高级排版](../../skills/tl-docx/references/advanced-layout.md)。

同一条用户消息内连续修改 DOCX 时，只使用该消息对应的 `questionId` 和 `./` 顶层工作稿。逐文件以最后一次写入回执的 `output` 和原始发布 `sha256` 判断结果；下一次定位和编辑直接读取该 `output`，不沿用本轮较早成功状态，也不从归档副本反向读取。后续 `edit` 在 arguments 中带上上一笔写入回执的摘要：`--expected-input-sha256 <sha256>`。摘要不匹配时停止写入，重读当前工作稿后再按原请求继续。

`same_turn_edit_ready=true` 仅表示本轮台账已确认该工作稿的归属；不代表 DOCX 格式或请求受支持编辑。字段为 false、缺失或证据不足时，不凭同名或摘要相同覆盖；另存为新的裸文件名或报告不能安全续改。跨轮首次编辑保留交接原件并生成修订副本。最新工作稿已发布但归档失败时，明确告知归档未完成，并按原回执的 `output` 与 `sha256` 单独补归档；重试使用当前消息的 `questionId`，不回填旧轮。`cleanup_complete=false` 时只处理本轮明确归属的残留，不重做生成。

## 与 docx 的能力对照

| 任务 | tl-docx 实际入口及覆盖 |
| --- | --- |
| 读取报告 | 普通阅读默认内容优先，聚焦正文、表格与图表缓存，`--full` 获取完整报告。标题支持有界样式继承，保留正文脚注/尾注/批注引用锚点，概要包含标题，章节统计与全篇诊断分列。支持原始 XML、节点树、三个修订视图、精细表头与合并定位、图形偏移、图表点分批、精简表格和重复章节消歧。`-o` 保存 JSON、文本或 XML，用户最终报告同时传 `--delivery` 并核对归档回执。见 [历史月报与安装验收](../maintenance/tl-docx/read-write-20261113.md)、[前轮回归](../maintenance/tl-docx/parity-20261113.md) 和 [首版验收](../maintenance/tl-docx/validation.md)。 |
| 创建 | 支持公文、商务、学术主题、四种 Profile、角色样式和局部格式覆盖、中西文字体、多级编号、复杂表格与表头正文格式、毫米页面/分节尺寸、首页和奇偶页眉页脚、分节页码及独立交叉引用块。 |
| 编辑及批注 | `edit` 支持定点文字和 run 格式、同格式纯文本 run 受控合并、段落插入、规则表格行和简单单元格、同类型图片；另有 `format_cell_run` / `replace_cell_run_text`，按物理单元格、段落和 run 精确定位未合并单元格，或显式expected_merge且拓扑证明通过的合并原点中的多段/多 run，保留其他文字与格式。 `format_story_run` / `replace_story_run_text` 另支持单节、显式唯一 default 引用的现存纯文本页眉页脚；拒绝共享、继承、多节、复杂内容及与正文操作混批。`replace` 按预期次数批量填充正文、指定页眉页脚的普通文字。`comments` 支持 DOCX/DOTX 的现代四部件批注查询、增加、一级回复、更新、删除及根线程解决/重开；经典简单批注可在原格式内新增、查询、更新、删除，不升级。格式参考 [Microsoft Word 扩展规范](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-docx/b839fe1f-e1ca-4fa6-8c26-5954d0abbccd)。 |
| 分页、命名及交付 | `validate --strict-pagination` 可将 12 类静态分页警告作为质量门禁。创建与编辑可自动命名，同名递增，发布时记录原清单。`resume` 只恢复该任务的收尾；`archive` 使用原始已验证发布 SHA-256，在独占发布链接前校验源文件和完整候选，摘要不符以 `archive_digest_mismatch` 拒绝，发布后仍复核。失败时按原回执 SHA-256 重试归档，不重跑生成。 |

## 复杂公文、编号和批注的使用边界

正文后可插入 `{"type":"official_signature","issuer":"办公室","date":"2026年11月19日"}`；生成两个可编辑的右对齐段落，署名与日期尽量同页，不插入硬分页。横向附件可用 `{"type":"section_break","break_type":"next_page","page":{"orientation":"landscape"}}`；原平铺字段仍支持，两种写法冲突时报错。这里不自动填日期或排印章、版记，不认证终稿版式。

`heading_numbering:"chinese"` 的四级标题使用原生编号且不注入普通列表悬挂缩进；可读回常用中文序号（1–99），超出支持范围显式诊断。有序列表首个具名零级块可设 `start`，同一 `list_id` 跨段续号，独立实例互不影响；不重复手打标签。现代根批注的 `resolve` / `reopen` 用 ID 和原文校验，仅改解决状态，保留锚点和回复，不将经典批注升级为现代线程。

[本轮验收记录与未验证范围](../maintenance/tl-docx/official-numbering-comments-20261119.md)。

## 读取、排版与交付边界

新建表格时，普通单元格可写 `"已完成"` 或 `{"text":"已完成"}`。编辑单元格时，替换操作的 `text` 只填字符串。

| 方向 | 本入口的支持范围 |
| --- | --- |
| 结构与报告 | 原始部件可按字节取出，节点树按本入口的 schema 和预算分页，显式内容缓存可跨次读取并释放。单个大 XML 树可使用无损分片，消费方需先重组完整记录。复杂属性与表格修订保留结构和诊断，实际还原仍有限。 |
| 创建样式与验证 | 提供四种 Profile、角色及局部格式、表格文字格式、分节毫米尺寸和独立 `reference`。角色使用原生样式继承，局部覆盖保留直接格式。排版审查为静态检查。 |
| 底层编辑 | 支持单 run 受控文字修订与 JSON 部件包重包。只读 `verify-format` 核验单操作的外部候选，拒绝多操作、同文件和相同字节。通用定点编辑限 DOCX，DOTX 写入支持批注和模板替换。 |
| 原清单恢复与交付 | 使用本入口生成的原清单核对和恢复收尾。 |

实际页码、断页、目录字段与字体效果需在阅读器中核验。图表回读使用文件中的保存值。可输出带 XML 定位的单元格段落和图片 SHA-256，创建时可构建受支持的行内字段。

## 新增高级入口

显式 `read --cache` / `--cache-token` 与 `release-cache` 用于跨次内容分页；默认仅读仍不写文件。`edit` 的 `tracked_replace_run` 生成受控插入/删除修订。`unpack` / `repack` 使用顶层 JSON 部件包保护非目标部件，不展开子目录。`validate --strict-layout` 可对布局警告执行门禁，仍须阅读器视觉验收。

## 构建和使用

从仓库根执行 `python3 -I -S -B tools/package_skills.py tl-docx` 构建 ZIP。按 [白名单](../../packaging/runtime-manifests/tl-docx.json) 分发，保留必要运行文件，安装后从宿主确认的任务目录使用。所有运行命令通过宿主 `execute(command=...)` 显式调用 `"<skill-root>/scripts/.venv/bin/python" -I -B`，不使用裸 Python、不加 `-S`。从本次真实读取 `SKILL.md` 的 file_path 定位并替换 `<skill-root>`，完整路径须引用。部署方预先配置该解释器及依赖，路径缺失、不可执行或自检失败即停止，不回退全局或其他 Skill 环境、不自动安装。虚拟环境不随源码或运行 ZIP 分发；上面的标准库打包工具不是 TL 业务运行入口，保留原启动约束。合成测试、真实附件和维护验收材料各自独立，附件不纳入运行包。

本轮差距补齐、测试结果与验收边界见 [维护记录](../maintenance/tl-docx/gap-fill-20261113.md)。

高级能力补齐与边界见 [后续维护记录](../maintenance/tl-docx/advanced-gap-fill-20261114.md)。


## 内容读取完整性增强

当前按关系及类型定位附加部件；孤立内容、局部非关键 XML 损坏和未处理语义显式诊断。新增可辨 OMML 文字、继承/多级编号、散点/气泡/多层类别缓存及分节引用。大记录可显式无损 JSON 分片，不等于流式解析。保留工作簿实时值、OCR、完整视觉语义和未知扩展的限制，不能宣称任意 DOCX 已完整支持。

读取完整性增强与验收见 [维护记录](../maintenance/tl-docx/read-integrity-20261114.md)。

## 面向内容的读取

使用 `--headings` 定位范围后，再单独调用 `--paragraph-range N:N --details` 查编辑位置。两种视图合用会以退出 2 返回带修正提示的 `invalid_arguments`。

普通阅读、正文摘要和问答首批使用 `read 文件.docx`，自动采用 32 KiB 预算。run 编辑先用 `--paragraph-range N:N --details` 定位，再从 `edit_locator` 和 `runs[]` 取零基索引与精确预期原文。`--full` 提供原始记录及 `part`、`path` 等来源字段，编辑定位字段由 `--details` 提供。默认内容视图精简内部结构，保留 `partial`、遗漏和续读状态。视觉与格式覆盖边界按实际诊断核对。

含长正文的政策对照表可按单表设置列宽、表内字体和行距，并启用续行分页。示例将短来源标签放进表格，完整文件名单列在表后。参数见 [长文本对照表示例](../../skills/tl-docx/references/create-basic.md#长文本对照表)。

正文 `replace_run_text` 支持在指定步骤用 `expected_paragraph_after` 校验整段成稿。若仍有重复字或缺字，整批以 `edit_result_mismatch` 退出并停止发布。跨 run 替换时在目标段的最后一步填完整预期文字。示例见 [受控编辑副本](../../skills/tl-docx/references/edit-copy.md#先定位再编辑)。

单元格文字保留段落边界和空段，避免不同段落粘连。图表显示包内保存的系列数据，缺失或稀疏缓存不补值，不读取外部工作簿或重新计算。形状与绘图存在未处理内容时明确诊断，视觉渲染及 OCR 未执行。`header.status` 区分 confirmed/candidate/none，confirmed 只说明显式范围或文档标记依据，不等于业务含义核验。表头候选不是用户确认的列含义，跨行或合并不明时不猜测。内容视图只接受 JSON，保留诊断/覆盖和分页；`--details` 可保留记录定位，其他结构与显式表头任务使用完整报告。

默认内容投影 `content-v2` 进一步移除文档属性、字段指令和嵌套内部定位，保留表头确定性、合并关系、保存的图表轴标题与自定义数据标签。诊断与完整记录仍按需使用 `--details` / `--full`；图表数据不代表工作簿实时值或完整视觉渲染。游标 `read-view-v7`、缓存 `tl-report-7` 不与旧版本混用。

本轮精简投影、完整续读及授权真实样本的范围与缺口见 [默认可见内容验收](../maintenance/tl-docx/visible-content-20261116.md)。

## 发布前独立门禁与缓存输出交接

新建按稿件实际结构选用 `title`、`subtitle`、`heading` 与 `paragraph`。纯正文稿同样可生成。发布前回读核对已声明的 OOXML 段落角色和大纲级别。 [角色样式](../../skills/tl-docx/references/typography.md#profile-与角色样式)

创建先固定规范化输入和全部图片字节，生成器只取得独立副本；发布前从候选 OOXML 核对正文顺序、列表项文字、表格逻辑单元格及合并、图片内容与替代文字、字段占位和书签、分节页眉页脚及请求的元数据。`result.content_verification` 与原有静态结构/布局结果分开，不认证视觉效果、格式保真、编号标签或字段重算。

`format_run` 及新的表格 run 操作在组件加载、每次操作和最终序列化阶段保护解析后的正文树；仅豁免所请求属性和必要新节点。其他部件仍按解压字节核对，其他编辑类型不因此获得同等守卫。重复请求按操作顺序核对，重复属性等歧义拒绝；外部候选可用只读 `verify-format` 单操作核验，详见[专门边界](../../skills/tl-docx/references/external-format-check.md)。

显式读取缓存在完整 stdout write 与 flush 成功后才交接。本轮新建/重建缓存输出失败仅清理身份可核实的原 token；复用缓存保留可重试，其他缓存、未知或变化文件保护并报告。末页仍输出前释放；输出截断或失败不能当完整结果。详见[独立门禁维护记录](../maintenance/tl-docx/verification-gates-20261116.md)。

读取定位在单次只读解析中缓存原始兄弟序号，避免大量同级段落反复扫描；记录路径与内容契约不变。合成 report API 基准见上述维护记录，不承诺端到端或固定 token 降幅。

分页只提供 `next_arguments` 数组，包含有效视图、预算、游标及当前缓存 token，不重复返回文件名或游标。末页为 null。逐参数调用 `read <next_arguments 的各元素> -- <原文件名>`。异常新增稳定 `error_code` / `retryable` / `next_action`，保留API1及原有状态/退出码；读取partial仍是可用结果而非失败。分片JSON按键规范化以保证冷读/缓存复用/重建的一致切分，旧分片游标须从首批重新读取，不能混拼；普通非分片游标保持原绑定。

本轮新增解析前XML节点/深度/字符累计预算、report构建与投影/缓存复核，以及内容投影去冗余拷贝和嵌套路径索引。资源限制不是流式解析或进程RSS保证；完整预算与收紧的Expat前提见[读取参考](../../skills/tl-docx/references/reading.md)。本轮验收另见[优化记录](../maintenance/tl-docx/resource-optimization-20261116.md)。

## 有界普通读取与指导文档

普通内容 stdout 默认使用 32 KiB 预算。`read --summary` 读取标题概况与覆盖情况，同样适用每页 32 KiB 的上限。预算包含 JSON、诊断、续读参数和末尾换行，超大记录自动分片。需要更小的响应时在首批显式收紧预算，完整概况可用 `--summary -o 概况.json` 导出。默认内容的 `coverage.body_paragraph_count` 和 `paragraph_number` 对齐 `--paragraph-range` 的正文直属段落口径。经典批注用 `edit add_comment` 与定点替换同批提交，`comments list` 核对模式。编辑预期值不匹配时报告操作序号、类型和字段。按 `next_arguments` 续读并核对连续覆盖。分页只序列化可能放入本页的记录，选区读取仍先生成全文报告。

读取支持 DOCX/DOTX；创建和通用 edit 输出 DOCX，模板替换与批注按各自契约支持 DOTX。新建参数与已有文档受控编辑分开选路，不把创建样式参数当作任意现存文档格式编辑能力。详见[指导与有界读取验收清单](../maintenance/tl-docx/acceptance-bounded-read-20261117.md)。

## 显式解释器验证

在已确认任务目录运行 `"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/tl_docx.py" check`；要求退出 0 且 `status=environment-ok`。本地维护测试使用默认解释器运行 `python3 -I -B -m unittest discover -s "<skill-root>/scripts/test" -p 'test_*.py' -q`。测试子进程的 `sys.executable` 继承此入口，不另寻解释器。当前路径约定与本机验证限制见[维护记录](../maintenance/tl-docx/explicit-python-20261117.md)。

## 中文双引号与东亚字体提示

创建默认样式与显式东亚字体设置 `w:hint="eastAsia"`，并在默认样式语言及 `settings.xml` 东亚主题语言标记中写入 `zh-CN`；创建含中文内容的文档时，可见文本（包含 `official_signature` 展开段落、跨纯文本 run、列表、表格及页眉页脚）中的成对英文双引号 `"` 会自动规范化为中文双引号 `“”`，跳过纯非 CJK 文档、JSON 键值、XML/CLI 属性、英寸标记、转义 `\"`、空 `""` 与未闭合引号，不自动转换单引号 `'`。实际客户端渲染仍待 Microsoft Word / WPS Office 实机视觉验收。

表格编辑只对用户提交的新单元格文字识别单层序列化 text 对象。普通文字、原表内容、定位条件及按键计算结果不做替换。需展示对象原文时使用 literal_text。

表格专用视图 table-rows-v2 按预算分页全部物理行，按 row_layout 读取内嵌 rows 或后续 table_row。按 next_arguments 续读，并按分片契约还原超长记录。段落数、文字片段数及整格替换建议只用于定位，写入仍执行原文和结构检查。
