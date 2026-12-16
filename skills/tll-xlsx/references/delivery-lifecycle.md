# 文件交付生命周期、复杂 JSON 调用模板与故障恢复

正式写入默认严格交付。业务成功但交付未完成退出 4，保留主文件，不重跑生成。错误、计算不完整和部分完成仍分别检查退出 1、2、3 和回执。核对 `delivery_complete`、`archive_verified` 和 `cleanup_complete`，批量还需逐项核对。按 `recovery_action` 处理，冲突保留双方并停止，宿主配置缺失等恢复后仅用原摘要补归档。禁止原样重复执行。仅旧版非 ET 运行器调用可显式指定 `--legacy-exit` 保留原退出码及精简字段。

根据 ET 数据新建文件也要核对 XLSX 自身回执。默认协议 v3 的 `publish` 已自动尝试归档。仅归档未成功时用原文件名和发布摘要补归档，禁止再次生成或覆盖。清理异常单独报告。

用户限定只有指定工作表时，每次写入均使用外层 `--ai-notice-cell 表名 单元格`，选已核实可见、无业务值及公式的空格或已有同句的位置。创建和编辑都不能额外加表。以下 `--ai-notice` 默认页示例仅适用于允许增加声明页的任务。

面向用户的交付回复以纯文本列出核验后的实际裸文件名，按实际状态给出归档提示。生成路径、归档路径、任务 ID、摘要及原始回执和日志只供模型核验或恢复。禁止在回复中输出这些内部信息或将文件名做成链接。

## 受控运行器 `run_xlsx_task.py` 与自动归档覆盖

模型修改交付文件只走受控运行器。程序协议的编辑发布也会在核验后自动归档，详见 `<skill-root>/references/cli-contract.md#公开工作簿快照`。归档失败后保留工作稿，仅以该次原始回执补归档，不要重新发布或把同一工作稿同时列为受保护原件。带审计文件的模板填报仍等整批验收后统一归档。

所有产生交付文件的标准任务优先通过 `<skill-root>/scripts/run_xlsx_task.py` 执行。普通 XLSX/CSV/TSV 导入导出、多源模板填报及专项报表均自动归档，并在顶层回执保留发布 SHA-256。发布前核验候选的文件身份、大小和字节。新输出排他发布，同轮续改原子替换。发布后及归档前后按原文件名、设备和 inode、大小及 SHA-256 再核对。摘要来自本次序列化字节，禁止用当前磁盘摘要重建发布证据。当前白名单包含 11 个写文件 CLI：
- `stdlib_xlsx.py`（`create` / `edit` / `calculate`）
- `xlsx_workflow.py`（`apply`，或外层快捷参数 `--apply-plan OUTPUT.xlsx`，需要审计文件时加 `--audit AUDIT.json`）
- `xlsx_tabular.py`（`import` / `export`）
- `xlsx_result_export.py`
- 含 `--xlsx` 报告导出的专项脚本：`xlsx_management.py`、`xlsx_dashboard.py`、`xlsx_deposits.py`、`xlsx_deposit_structure.py`、`xlsx_customers.py`、`xlsx_reconcile.py`、`xlsx_management_policy.py`

受控运行器发布 XLSX/XLSM 时，创建、编辑、重算、导入、填报和专项导出均须按表结构选择外层声明参数。参数缺失时在调用生产入口或写入临时配置前停止。它在最终工作簿序列化前写入固定文本“本内容由AI生成，仅供参考。”，发布摘要随后覆盖含声明的实际字节；运行器只把私有标记上下文绑定到最终输出路径，不影响写入入口的临时构建。没有已有声明时默认新增可见 `AI生成声明` 页；需要保留原工作表结构时传 `--ai-notice-cell 工作表 单元格`，仅接受可见工作表上非隐藏行列的空单元格、合并区域起始格或已有同一文本，公式、业务值、隐藏位置及合并区非起始格均拒绝。回执含 `ai_notice.status/sheet/cell`。CSV/TSV 固定文本输出在启动子进程前拒绝此选项。

`xlsx_daily.py` 与 `xlsx_maturity.py` 不在受控运行器白名单，其直连 `--xlsx` 输出不会应用声明。需要声明的报告应先取得 JSON 结果，再通过运行器调用 `xlsx_result_export.py`；它支持 `daily_summary_v1` 和 `management_wide_v1`，可将结果对象作为 `configs.result`，参数写为 `arguments: ["@result", "报告.xlsx"]` 并在外层加 `--ai-notice`。如果结果 schema 不符合导出器支持范围，则停止并报告，不直接生成一个未标记的 Skill 交付文件。

普通 Skill 交付创建用 `--ai-notice --create 输出.xlsx`，stdin 直接传含 `sheets` 的工作簿 JSON；仅在显式选择可读预设时，可在同一对象中并列可选的 `appearance`。默认报表布局不需要该字段。快捷入口将 `sheets` 与 `appearance` 注册到和任务封装 `@spec`、`@appearance` 相同的配置机制；封装仍支持 `@appearance`。同轮续改默认用 `--continue-edit`，首次编辑附件或跨轮交接件可用 `--edit INPUT --output OUTPUT`。需要传其他显式子命令选项时，用下面的任务封装。stdin JSON 语法错误退出 1，回执返回 `reason_code=invalid_json` 和一基 `line`、`column`，在配置落盘之前停止。

任务封装必须提供 `arguments`。对 `stdlib_xlsx.py` 的 `create`、`edit`、`calculate`，`script` 可省略并默认使用该脚本，顶层 `output` 可省略并从对应命令位置取得。显式提供的 `script` 或 `output` 不会被当作缺省值；`output` 必须是安全裸文件名并与命令输出完全一致。其他白名单脚本仍须显式提供 `script` 和 `output`。

运行器行为契约：
1. **配置预登记与独占落盘**：stdin JSON 上限 2 MiB、最多 16 个具名 `configs`（在 `arguments` 中以 `@spec`、`@query`、`@appearance` 引用）。快捷 `--create` 将输入 `sheets` 和可选顶层 `appearance` 映射为这些已登记配置。创建前先向清理清单登记独占平铺 JSON，不写临时 Python 脚本；无 `configs` 时不建空清单。
2. **输出名与原件保护**。显式提供 `output` 时，须与 `arguments` 中的输出裸文件名完全一致。仅 `stdlib_xlsx.py` 可省略顶层 `output` 并沿用命令参数。新建、独立导出、指定新名的编辑或计算以及模板填报遇工作区重名时直接拒绝，工作簿和可选审计文件分别检查。普通同名编辑若读取附件或上一轮交接件，保留原件并派生本轮修订名。同一条用户消息内继续编辑同一份成果，默认用 `--continue-edit`，传本轮最新写入回执的实际 `output` 和原始 `sha256`。回执须显示 `same_turn_edit_ready=true`。运行器核验当前 `questionId` 下的主文件和归档后同名更新。归属或摘要不符时停止续改并核对回执。同轮另存仅用于用户明确要求副本或交付独立成果。仅归档目录有异内容同名件时保留主文件与旧归档，由归档返回 `archive_conflict`。
3. **自动收尾与精简回执**：同进程写入入口返回后按原清单封存并清理可确认归属的本轮临时配置。正常写文件完成（退出 0）默认返回业务状态、实际文件名、发布 `sha256`、最终清单、归档尝试与核验状态、用户提示及可用的批次 `reason_code`、`fallback_reason` 和逐项 `archive_failures`。运行器在清理状态已确认时返回顶层布尔值 `cleanup_complete`，可与 `archive_verified` 分别核对。运行器确认无中间文件且归档无临时残留时，该值也为 true。完整 `delivery`、`child_execution`、`cleanup` 及未分组 `issues` 用 `--verbose`（或 stdin JSON 的 `"verbose": true`）。

主文件已写入且收尾状态确定时，公式 `incomplete` 和已保留特殊公式缓存的 `partial` 编辑均默认输出精简回执，分别退出 2 和 3。`issues_summary` 按原因汇总，`omitted_count` 统计省略的逐格诊断。`--preserve-caches` 的精简回执报告 `calculation_status="not_run"`。逐格诊断和清理明细使用 `--verbose`。运行器用 `cleanup_complete` 表示受控清理结果。归档已核验时按实际文件名交付并说明公式缺口。归档失败时保留原始回执，仅重试归档。清理异常或发布结果不明时检查原回执和原清理清单。

失败、部分成功或归档结果未确认时，默认回执中的 `archive_diagnostics` 给出已知原因。按原因条目的文件名和中文 `message` 说明实际发生了什么，不能确认具体原因时明确说明。批次原因可覆盖整份清单。隐藏归档路径、任务标识值和原始异常日志。

创建与编辑的精简和详细回执均保留输入告警 `input_warnings`。其中 `formula_like_literal` 表示本次规格以 `value` 写入了以 `=` 开头的文本。记录包含受影响的总数 `count`、至多五个 `cells` 示例（`sheet` 和 `cell`）和改用 `formula` 的提示。计算结果状态与归档状态仍按各自回执判断。

宿主 `questionId` 不可用时，精简回执通过 `archive_diagnostics` 给出已确认原因，并保留批次及逐项状态。原始通用告警保留在 `--verbose` 的 `delivery.warnings` 中。

## 归档状态核验与标准用户话术

仅在业务结果可交付、主文件已发布且发布核验通过后尝试归档。未就绪时返回 `archive_status=failed`、`delivery_not_ready` 和 `blocking_reasons`。发布证据缺失或主文件归档前后复核失败时如实报告，已有文件留供检查。归档使用原发布摘要核验复制内容，`same_turn_edit_ready` 还要求当前轮主文件和归档身份与台账相符。

先核验归档副本，再清理归档暂存及本轮登记的配置。`cleanup_complete` 覆盖业务候选、已登记配置和归档暂存。归档暂存有残留时继续清理可确认归属的业务配置。已核验归档保留 `archive_status=success` 和 `archive_verified=true`，清理结果另报 `cleanup_complete=false`。

归档读取本轮环境 `ROUTER_CONFIG_VARIABLES` 中的 `questionId`，核对源与目标 SHA-256。保留回执中的机器字段 `archive_message` 供内部核验，面向用户仅按完整核验后的状态逐字采用最新回执的 `archive_user_notice`（多件交付只有全部通过才显示完整成功提示）：
- 默认回执 `archive_status="success"` 且 `archive_verified=true` 表示非空完整清单的每项均已复制或为已核验同内容副本。完整回执在 `delivery.files` 中逐项核对。此时采用“🎉 文件归档成功，请到云空间查看。 ☁️✨”。
- 汇总 `partial`（部分文件成功、部分未完成）：“部分文件归档成功，请到云空间查看已归档文件；其余文件归档未完成。”
- 汇总 `failed`：“🥺 本次归档未完成，请先核对文件结果。 📄”（保留已生成主文件，绝不回滚或重跑业务生成）。
- `not_required`：“本次未执行归档，请先核对文件结果。”
- 状态缺失或不可确认：“归档结果尚未确认，请先核对文件结果。”

## 复杂 JSON 的 Python stdin 调用模板

当创建规格或分析配置包含大段批量单元格、多层嵌套结构、双引号或反斜杠时，禁止手拼长 JSON 字符串；使用同一部署解释器通过 stdin 运行内联 Python 构造 `dict/list` 并以 `json.dumps(..., ensure_ascii=False, allow_nan=False)` 字节流交给 `run_xlsx_task.py`（零临时 `.py`/`.json` 落盘，注意生产保留 `-I -B` 而绝不加 `-S`）：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B - \"<skill-root>\" \"报告.xlsx\" <<'PY_SPEC'\nimport json\nfrom pathlib import Path\nimport subprocess\nimport sys\n\nroot = Path(sys.argv[1])\noutput = sys.argv[2]\nspec = {\n    \"sheets\": [{\"name\": \"Data\", \"cells\": {\n        \"A1\": {\"value\": '说明：客户说\"已确认\"；字面文本 C:\\\\资料 与 $(echo 未执行)。'},\n        \"B1\": {\"value\": 42, \"number_format\": \"#,##0\"}\n    }}]\n}\nrequest = {\n    \"script\": \"stdlib_xlsx.py\",\n    \"arguments\": [\"create\", \"@spec\", output],\n    \"output\": output,\n    \"configs\": {\"spec\": spec}\n}\ncommand = [sys.executable, \"-I\", \"-B\", str(root / \"scripts/run_xlsx_task.py\"), \"--ai-notice\"]\ntry:\n    payload = json.dumps(request, ensure_ascii=False, allow_nan=False).encode(\"utf-8\")\nexcept (TypeError, ValueError, OverflowError):\n    print(\"spec_serialization_failed: correct the Python data structure\", file=sys.stderr)\n    raise SystemExit(2)\ntry:\n    result = subprocess.run(command, input=payload, check=False)\nexcept OSError:\n    print(\"runner_not_started: check the confirmed interpreter and Skill path\", file=sys.stderr)\n    raise SystemExit(1)\nraise SystemExit(result.returncode)\nPY_SPEC\n")
```

## 自定义临时文件登记 `xlsx_lifecycle.py` 与单独归档重试

1. **单独归档重试**。环境恢复后，使用回执中的实际文件名和原发布 SHA-256，只重试归档。每个文件都必须提供 `--sha256`；多文件脚本按文件名顺序重复提供对应摘要。只使用原发布回执中的摘要，不从当前磁盘文件生成替代值。摘要缺失或无效时归档失败且不复制；摘要不符时报告 `archive_digest_mismatch` 并保留现有文件。

模板填报（`--apply-plan OUTPUT.xlsx`）同样强制外层 `--ai-notice-cell` 或 `--ai-notice`。单文件模式只归档 XLSX。带 `--audit AUDIT.json` 时两份文件一起归档。两种模式均按实际交付清单写入同轮台账。补归档时，每个需补归档的文件均使用其原回执摘要：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/archive_delivery.py\" 报告.xlsx --sha256 回执中的SHA256 --protect-input 原件.xlsx")
```

2. **自定义中间文件生命周期**：若特殊场景确需在 `./` 下自建临时脚本或中间文件，必须在创建前先用 `xlsx_lifecycle.py plan` 登记尚不存在的相对路径，并在子进程退出后无论成败执行 `seal` 与 `clean`（禁止把清理写在仅成功才执行的 `&&` 链末尾，禁止按扩展名扫描删除未知文件）：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_lifecycle.py\" plan task.cleanup.json --file worker.py --protect 原件.xlsx --deliverable 分析报告.xlsx")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_lifecycle.py\" seal task.cleanup.json --outcome success --verified --archive-status success")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_lifecycle.py\" clean task.cleanup.json")
```

## 执行诊断、中断恢复与受追踪公共副本

- **工具回传与执行诊断**：核对宿主工具真实退出码、截断标记与 `child_execution`（当前入口返回 `exited` / `not_started`）。若宿主报告超时、中断或 `output_may_exist=true`，先在 `./` 顶层核实已生成文件与原清单状态，禁止盲目重跑有写入副作用的命令。宿主转存 `/large_tool_results/` 时仅用宿主 `read_file` 分段核对全文。
- **受控生命周期副本**。来源版本、转换后 SHA-256 及 TLL-XLSX 的摘要绑定差异记录于 `<skill-root>/references/lifecycle-upstream.json`，由仓库一致性测试核对。运行时使用本包自带实现，要求 `dir_fd`、`O_NOFOLLOW`、`O_DIRECTORY` 安全目录操作。

原生 create/edit 请求（含旧 JSON 命令）必须显式选择外层声明参数。已有唯一可见声明时，普通模式沿用其位置；显式目标与已有位置不同、已有多份或无法确认可见时拒绝发布。
