# 文件交付生命周期、复杂 JSON 调用模板与故障恢复

先遵守 `<skill-root>/SKILL.md#执行环境约束与首步自检` 中的归档展示边界：任何机器回执、日志、`archive_output`、`files[].archive_output`、内部归档目录与任务 ID 均禁止出现在面向用户的正文、代码块或链接中；主文件仅使用宿主确认的真实交付引用。

## 受控运行器 `run_xlsx_task.py` 与自动归档覆盖

所有产生交付文件的标准任务优先通过 `<skill-root>/scripts/run_xlsx_task.py` 执行。白名单覆盖全部 12 个写文件 CLI：
- `stdlib_xlsx.py`（`create` / `edit` / `calculate`）
- `xlsx_tabular.py`（`import` / `export`）
- `xlsx_result_export.py`
- 含 `--xlsx` 报告导出的专项脚本：`xlsx_management.py`、`xlsx_dashboard.py`、`xlsx_deposits.py`、`xlsx_deposit_structure.py`、`xlsx_customers.py`、`xlsx_maturity.py`、`xlsx_daily.py`、`xlsx_reconcile.py`、`xlsx_management_policy.py`

运行器行为契约：
1. **配置预登记与独占落盘**：stdin JSON 上限 2 MiB、最多 16 个具名 `configs`（在 `arguments` 中以 `@spec`、`@query`、`@appearance` 引用），创建前先向清理清单登记独占平铺 JSON，不写临时 Python 脚本；无 `configs` 时不建空清单。
2. **输出防覆盖与自动版本递增**：`output` 与 `arguments` 中的输出文件名必须一致且为任务根 `./` 下的裸文件名。若主目录或本轮归档目录已存在同名文件，自动递增为 `报告_第2版.xlsx`、`报告_第3版.xlsx`（最多尝试 1000 个候选），绝不覆盖旧文件；后续回读验收与交付均以回执返回的实际 `output` 为准。
3. **自动收尾与精简回执**：子进程退出后无论业务成功、部分计算（退出 2）、失败（退出 1）还是 120 秒超时，均立即封存并删除本次登记的临时配置与清单（成功删除后 `manifest=null`、`cleanup.cleanup_complete=true`）。正常写文件完成（退出 0）默认输出精简回执（`status`、`output`、`archive_status`、`archive_user_notice` 及非空 `warnings`/`issues_summary`，`issues` 超过 12 条时按 `(code, sheet)` 分组聚合并附 `omitted_count`）；排障或需 `child_execution`/`cleanup` 细项与完整 `issues` 时传 `--verbose`（或在 stdin JSON 中设置 `"verbose": true`）。

## 归档状态核验与标准用户话术

归档读取本轮环境 `ROUTER_CONFIG_VARIABLES` 中的 `questionId`，核对源与目标 SHA-256。保留回执中的机器字段 `archive_message` 供内部核验，面向用户仅按完整核验后的状态采用 `archive_user_notice` 或等义话术：
- 汇总 `archive_status="success"` 且非空清单全部条目为 `copied`/`already_archived`（`archive_verified=true`）：“🎉 文件归档成功，请到云空间查看。 ☁️✨”（无需等待宿主映射确认，不宣称云端上传或展示时效已验证）。
- 汇总 `partial`（部分文件成功、部分未完成）：“部分文件归档成功，请到云空间查看已归档文件；其余文件归档未完成。”
- 汇总 `failed`：“🥺 本次归档未完成，请先核对文件结果。 📄”（保留已生成主文件，绝不回滚或重跑业务生成）。
- `not_required`：“本次未执行归档，请先核对文件结果。”
- 状态缺失或不可确认：“归档结果尚未确认，请先核对文件结果。”

## 复杂 JSON 的 Python stdin 调用模板

当创建规格或分析配置包含大段批量单元格、多层嵌套结构、双引号或反斜杠时，禁止手拼长 JSON 字符串；使用同一部署解释器通过 stdin 运行内联 Python 构造 `dict/list` 并以 `json.dumps(..., ensure_ascii=False, allow_nan=False)` 字节流交给 `run_xlsx_task.py`（零临时 `.py`/`.json` 落盘，注意生产保留 `-I -B` 而绝不加 `-S`）：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B - \"<skill-root>\" \"报告.xlsx\" <<'PY_SPEC'\nimport json\nfrom pathlib import Path\nimport subprocess\nimport sys\n\nroot = Path(sys.argv[1])\noutput = sys.argv[2]\nspec = {\n    \"sheets\": [{\"name\": \"Data\", \"cells\": {\n        \"A1\": {\"value\": '说明：客户说\"已确认\"；字面文本 C:\\\\资料 与 $(echo 未执行)。'},\n        \"B1\": {\"value\": 42, \"number_format\": \"#,##0\"}\n    }}]\n}\nrequest = {\n    \"script\": \"stdlib_xlsx.py\",\n    \"arguments\": [\"create\", \"@spec\", output],\n    \"output\": output,\n    \"configs\": {\"spec\": spec}\n}\ncommand = [sys.executable, \"-I\", \"-B\", str(root / \"scripts/run_xlsx_task.py\")]\ntry:\n    payload = json.dumps(request, ensure_ascii=False, allow_nan=False).encode(\"utf-8\")\nexcept (TypeError, ValueError, OverflowError):\n    print(\"spec_serialization_failed: correct the Python data structure\", file=sys.stderr)\n    raise SystemExit(2)\ntry:\n    result = subprocess.run(command, input=payload, check=False)\nexcept OSError:\n    print(\"runner_not_started: check the confirmed interpreter and Skill path\", file=sys.stderr)\n    raise SystemExit(1)\nraise SystemExit(result.returncode)\nPY_SPEC\n")
```

## 自定义临时文件登记 `xlsx_lifecycle.py` 与单独归档重试

1. **单独归档重试**：主文件已生成并验收通过、仅归档因环境原因失败时，修复环境后直接调用归档入口重试，不重跑计算：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/archive_delivery.py\" 报告.xlsx --protect-input 原件.xlsx")
```

2. **自定义中间文件生命周期**：若特殊场景确需在 `./` 下自建临时脚本或中间文件，必须在创建前先用 `xlsx_lifecycle.py plan` 登记尚不存在的相对路径，并在子进程退出后无论成败执行 `seal` 与 `clean`（禁止把清理写在仅成功才执行的 `&&` 链末尾，禁止按扩展名扫描删除未知文件）：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_lifecycle.py\" plan task.cleanup.json --file worker.py --protect 原件.xlsx --deliverable 分析报告.xlsx")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_lifecycle.py\" seal task.cleanup.json --outcome success --verified --archive-status success")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_lifecycle.py\" clean task.cleanup.json")
```

## 子进程执行诊断、超时恢复与受追踪公共副本

- **工具回传与子进程诊断**：核对宿主工具真实退出码、截断标记与 `child_execution`（`exited` / `signaled` / `timeout` / `not_started`）。若子进程超时、被信号终止或 `output_may_exist=true`，先在 `./` 顶层核实已生成文件与原清单状态，禁止盲目重跑有写入副作用的命令。宿主转存 `/large_tool_results/` 时仅用宿主 `read_file` 分段核对全文。
- **受控公共生命周期副本**：本包 `<skill-root>/scripts/_artifact_runtime/` 源自公共 `artifact-lifecycle` 技能的受追踪副本，来源版本与转换后 SHA-256 记录于 `<skill-root>/references/lifecycle-upstream.json`，由仓库 `tests/test_xlsx_lifecycle_parity.py` 强制校验一致性，保持单包独立部署且无相邻目录隐式耦合。运行时要求平台支持 `dir_fd`、`O_NOFOLLOW`、`O_DIRECTORY` 安全目录操作，缺失时明确停止而不降级删除。
