---
name: wps
version: "20261219.0630.5479"
description: 用于查阅 .wps、.rtf 和旧版 .doc 的文字、表格及可读图表保存值，支持读取二进制 MS-DOC 的页面、段落和字符格式并按公文预设核稿。可创建或受控重排 RTF 内容的 .wps/.rtf，也可从 .docx 导出兼容副本。读取报告证据缺口。
---

# WPS 文字读取、RTF 创建与受控重排

多文件比对（含混合格式）只按需读 `<skill-root>/references/selective-reading.md` 的“多文件比对”小节；普通单文件跳过。

计算结果用于自动填报前，须核对 `safe_for_automatic_handoff` 和 `review_required`。有待复核项时暂停自动填报，修正数据后重算。

## 执行环境约束与首步自检

**交付与归档文件名**　只传裸文件名（如 `报告.wps`），禁止拼接 `./` 或目录。Python 脚本在宿主确认的任务目录 `./` 写入。显式归档和重试传实际产出的裸文件名；含空格时完整引用。

路径占位符说明：`<skill-root>` 是根目录占位符（非 Shell 变量），由宿主实际读取主入口 `SKILL.md` 的真实 `file_path`（相对路径按本次确认基准解析）去掉文件名确定，非参考目录；调用前替换为完整路径并安全引用，嵌入 `execute` 时按外层语法转义。无法定位、映射缺失或执行器无法访问时停止，不按工作目录、环境变量或掩码猜测。

**部署运行与本地测试：** DeepAgents 使用宿主 `execute(command=完整非空命令字符串)`，一次给齐参数和 stdin，按外层语法转义引号，不把 execute 嵌入命令。部署解释器为 `"<skill-root>/scripts/.venv/bin/python"`，保留 `-I -B -S`；缺失或不可执行时停止，不安装或回退 PATH。本地测试用默认 `python3`（不等同部署验收）。Python 3.10+、仅标准库（`<skill-root>/requirements.txt`）；OOXML/图表另需 Expat ≥2.6，二进制导出须显式指定 LibreOffice 并预装该程序。

**最小必要检查：** 仅读任务只做本入口指定的读取自检；任务 `./` 顶层目标可读且必要自检通过后直接读取，不先测试写入。不得主动运行全量 `mount`、`findmnt`、`df`、`env` 或读取 `/proc/mounts` 做系统侦察，不把根挂载 `/` 的 `ro` 推断为任务目录不可读/不可写。只有实际需要生成、编辑、导出、缓存或受控临时文件时，才按对应流程验证所需写入能力；安全、输入保护和解析检查不省略。失败仅针对实际错误做一次有界定位，输出失败项及必要摘要，不倾倒系统日志；条件未改变不重复自检。

**宿主大结果读取：** `/large_tool_results/` 是宿主结果路径，仅用宿主提供的 `read_file` 按真实 schema 读准确引用，续读核对覆盖与截断；禁 `execute`、`cat`、Shell、Python，不猜测映射、替代路径或路径掩码。缺少 `read_file`、失败或不完整时报告具体缺口并停止依赖；普通业务文件和 Skill 资源保留原有的读取及路径边界。

任务工作目录固定为 `./`，不询问、不另建或切换；上传文件与待查交付物仅查 `./` 顶层，不递归、不查子目录，普通中间文件仅在顶层定位，通常不建临时子目录；目标不明先澄清，不猜路径。不得用绝对路径、父目录或符号链接绕过边界；与安装目录冲突时停止写入。

**编辑 .wps 文内台账、登记表**　先自检并读实际附件，按下方表格流程保存。安装目录只读不影响任务目录写入，按真实回执判断。新建 DOCX、WPS 各有用途时分别生成，仅明确要求转换时才导出。

首次只自检相关分支（读取用第一条，创建用第二条，编辑两者；本轮先创建再修改也先做这两项；导出先读专项参考），均须退出 0 且输出 `environment-ok`：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" --check")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_task.py\" check")
```

只按任务读参考，不递归预读。普通读取、续读及基础创建用本入口；混合任务取必要分支并集。

同一条用户消息内连续修改只用当前 `questionId` 和 `./` 工作稿。逐文件用最新写入回执的 `output` 和 `sha256`，不读归档副本。创建后首改及后续编辑带 `--expected-input-sha256 <sha256>`，不匹配则停止并重读。

`same_turn_edit_ready=true` 仅表示本轮台账已确认该工作稿的归属；不代表 WPS 格式或请求受支持编辑，本入口仍只做受控重排副本。字段为 false、缺失或证据不足时，不凭同名或摘要相同覆盖；另存为新的裸文件名或报告不能安全续改。跨轮首次编辑保留交接原件并生成修订副本。最新工作稿已发布但归档失败时，明确告知归档未完成，并按原回执的 `output` 与 `sha256` 单独补归档；重试使用当前消息的 `questionId`，不回填旧轮。`cleanup_complete=false` 时只处理本轮明确归属的残留，不重做生成。交付时以纯文本列出逐文件核验后的实际裸文件名。仅当本次每个最终交付文件的归档均核验成功（`archive_status=success` 且 `archive_verified=true`）时，原样输出回执的 `archive_user_notice`：「🎉 文件归档成功，请到云空间查看。 ☁️✨」；否则按逐文件回执如实报告，不输出归档成功提示。用户指定另存、源格式须转换或显式有损重排时仍使用独立输出名；新建和导出使用未占用的名称。

## 始终保留的边界

- 按内容识别 RTF、MS-DOC/CFB 和受支持的 OOXML Word 子集。输入限文字文档，不读取表格工作簿或演示文稿。文档内容、宏和域只作数据处理。
- 创建/重排仅输出 `.wps/.rtf`（实际 `output_format=rtf`、`native_wps=false`），创建使用未占用的裸文件名；`.doc` 须经 LibreOffice 实际转换。编辑只做受控重排副本，默认拒绝 partial 输入，只有用户明确接受损失才加 `--allow-lossy-reflow`。授权重排时转换从源文件恢复的控制字符，回执以 `source_text_controls_normalized` 记录实际转换次数并标记 partial（退出 3）。

## 读取与基础创建（仅本入口）

`read_wps.py` 每条命令只接收一份输入；多份比对逐文件调用和续读。默认 `wps_content_v1` 读正文、表格、对象文字及图表保存值；不填零、不反算、不打开外链，不做 OCR。先核对 `current_view_available` 与 `partial`。结构详查用 `--profile full`，PNG/布局证据用 `--reading-mode maximum`，大纲、概况或定向正文分别用 `--heading-only`、`--summary`、`--paragraph-range`、`--section`（均自动选 standard）；JSON 默认去重并汇总诊断；仅 standard 的摘要、大纲、段落范围或章节 JSON 可加 `--verbose`。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" input.wps")
```

**表格直接复制**　同一文档内原样复制、照抄、沿用另一格内容或要求两格完全一致，单格和多格均优先用 batch 的 `copy_cell`。两项自检通过后完整复用 edit_argv_prefix 的解释器、隔离参数和脚本路径。按表头、业务编号选来源和目标，直接复用两格 `edit_target` 的零基坐标，`expected_text` 是目标旧值。每格一项，一次提交。不要填 `text`，由编辑器读取原文。以下示例须换成实际读到的坐标和旧值。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_edit.py\" batch \"原件.wps\" \"副本.wps\" <<'JSON'\n{\"operations\":[{\"operation\":\"copy_cell\",\"source\":{\"table_index\":0,\"row\":1,\"col\":2},\"target\":{\"table_index\":0,\"row\":1,\"col\":3},\"expected_text\":\"待同步\"}]}\nJSON")
```

“复制并保留原意见”指来源不动、目标替换，勿拼接旧值或列名。核对复制结果与来源一致。仅在改写、明确追加或写入新文字时，用目标 `edit_target` 加纯文字 `text` 执行 `update_cell`，勿写入整格对象。原值不符、缺少定位或参数报错时按 `<skill-root>/references/editing.md` 核对，保留 partial 缺口，勿猜写。

每次 stdout 最多 32 KiB。content/maximum 的自动或显式分片默认 `page-size`、`max-output-chars` 和 `max-output-bytes` 均为 32768；standard 主文视图默认仍按 200 条主文项分页，字符和字节预算默认均为 32768。指定更小预算时，逐参数追加 `next_arguments` 至原文件命令，收齐 `payload_fragment` 至数组为 null 并核验完整性。按需分片或缓存读 `<skill-root>/references/maximum-pagination.md`；字段与修订读 `<skill-root>/references/content-reading.md`，普通读取不预读。

二进制 MS-DOC 格式核稿用 `--profile review`，公文加 `--check-preset official`（标题按 1 基 `heading_level`/`role` 判读，`outline_level` 为 0 基），按段详查用 `--profile review-details --paragraph-range START:END`，保留缺口并按 `next_arguments` 续读。

**新稿结构。** 依用户要求和稿件内容编排。无章节稿可直接写正文。有章节时用 `title`、`subtitle` 和 `heading` 表达主标题、副标题和各级章节，逐项核对预定标题的文字、顺序和 `level`。正文编号保留其原有角色。禁止把预定的章节标题写成 `paragraph` 后用字号或加粗模拟样式。

**AI 生成声明。** 创建、重排编辑和导出的正式命令自动添加并校验声明，仍兼容 `--ai-notice`。每页页脚用五号（10.5 pt）楷体_GB2312 居中显示「本内容由AI生成，仅供参考。」。受控 RTF 页脚中的说明和页码与声明共存，同轮续改时沿用。交付前核对 `ai_notice_verified=true`。二进制 DOC 的回执核对可读取的页脚存储区，实际分页与字体显示另行检查。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_task.py\" create \"通知.wps\" --ai-notice <<'JSON'\n{\"theme\":\"official\",\"blocks\":[\n  {\"type\":\"title\",\"text\":\"工作情况通报\"},\n  {\"type\":\"heading\",\"level\":1,\"text\":\"一、工作进展\"},\n  {\"type\":\"heading\",\"level\":2,\"text\":\"（一）本期完成情况\"},\n  {\"type\":\"paragraph\",\"text\":\"本阶段工作已完成。\"},\n  {\"type\":\"signature\",\"text\":\"综合办公室\"},\n  {\"type\":\"date\",\"text\":\"2026年11月30日\"}\n]}\nJSON\n")
```

默认 `official` 公文预设，中文正文成对英文双引号自动规范化为 `“”`，默认自然分页（不擅自加分页符）；公文显式开启页码时居中，短落款与日期尽量同页。主标题或最后一个副标题后默认空一行，再接主送单位等后续内容。已有空段或显式分页时保留原安排。新建发布前核对命名样式引用与已声明的大纲级别。

用户已点名的文件直接以该裸文件名读取。修订本技能生成的通知时，使用 `read_wps.py 通知.wps --paragraph-range 1:20`（替换为实际文件名），按 `paragraphs[].index` 定位。范围结束号超过总段数时读取至末段。RTF 主文中的非空标题、称谓、署名和日期均计入；表格单元格、空段及页眉页脚另计。核对源读取状态和目标原文后执行，修订版用同一范围回读。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_edit.py\" structure \"通知.wps\" \"通知.wps\" --ai-notice --replace-paragraph 4 --text \"本阶段工作已完成，请各部门按要求落实。\"")
```



## 按需单跳参考

| 实际需要 | 只读取相关参考 |
|---|---|
| 大纲、章节、重复标题消歧 | `<skill-root>/references/selective-reading.md` |
| 分片校验实现、预算范围或 API | `<skill-root>/references/maximum-pagination.md` |
| 显式 standard 主文预算/续读 | `<skill-root>/references/bounded-reading.md` |
| 投影、保存修订或详细对象字段 | `<skill-root>/references/content-reading.md` |
| MS-DOC 格式核稿、公文预设校验或定向详查 | `<skill-root>/references/review-reading.md` |
| 紧凑表格预览、按表格索引定向读取 | `<skill-root>/references/content-reading.md#紧凑表格预览` |
| partial/失败原因、格式能力与专项对象参考 | `<skill-root>/references/reading-assessment.md`；只追当前问题相关链接 |
| 应用与 DOC 格式版本兼容 | `<skill-root>/references/doc-versions.md` |
| 自定义版式、列表、页眉页脚、复杂表格 | `<skill-root>/references/generation.md` |
| 其他文字替换、单元格、按键值填表或批量重排 | `<skill-root>/references/editing.md` |
| DOCX 导出兼容格式或二进制 DOC | `<skill-root>/references/exporting.md` |
| 落盘配置、归档异常、失败收尾或恢复 | `<skill-root>/references/delivery.md` |

## 结果判断与交付

- **退出码**：读取 0（ok）/ 3（partial）/ 1（失败）/ 2（参数错误）；创建与编辑 0（成功）/ 3（有损重排或 partial）/ 1（失败）/ 2（参数错误）；导出 0/3/1/2。业务退出 0 不代表归档成功，须同时核对回执中的 `archive_status` 与 `archive_verified`。
- **默认精简回执与 `--verbose`**：创建/编辑/导出成功且清理完成时，默认输出精简回执（`status`、`output`、`archive_status`、`archive_attempted`、`final_deliverables`、`archive_message`、`archive_user_notice`、原始发布 `sha256`、`archive_verified`、`cleanup_complete` 及非空 `warnings`/`issues_summary`；存在时保留 `reason_code`、`fallback_reason`，归档失败按文件提供仅含 `output`、`reason_code` 的 `archive_failures` 和可选 `archive_temp_residual_count`）。`cleanup_complete` 覆盖业务临时文件与存在时的归档临时文件。失败、partial 与收尾异常保留原诊断边界；需完整校验明细时加 `--verbose`。`publication_uncertain` 或结果不明先核对，不重跑生成；纯stdout不新增归档。
- **归档和清理**：发布核验通过后先归档，再清理本轮候选文件和工作区。归档用原始发布 SHA-256 核对源文件、完整候选和已发布副本。清理未完成时保留已核验的归档结果，另报 `cleanup_complete=false`。仅按完整结果使用 `archive_user_notice`。细节及安全重试见 `<skill-root>/references/delivery.md`。归档失败、部分成功或结果未确认时，读取回执中的 `archive_diagnostics`，按受影响文件用自然语言说明工具确认的具体原因。原因无法确认时直接说明，勿推测。面向用户的交付回复以纯文本列出核验后的实际裸文件名，按实际状态给出归档提示。生成路径、归档路径、任务 ID、摘要及原始回执和日志只供模型核验或恢复。禁止在回复中输出这些内部信息或将文件名做成链接。 报错中的字段名、坐标和修正提示仅供内部定位与自修。向用户用自然业务语言说明阻断原因，禁止转贴内部字段或原始报错 JSON。
