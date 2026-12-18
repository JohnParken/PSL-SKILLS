# 自检结果与执行回传

## 入口盘点

以下脚本路径以各 Skill 的实际安装根为基准，任务目录由宿主确认。表中标有适配器 ID 的入口可由仓库适配器调用，其余按主入口自检。

| Skill | 脚本与参数 | 通过条件 |
|---|---|---|
| dps（适配器 `dps`） | `scripts/dps_cli.py --check` | 退出 0，stdout 仅一行 `environment-ok` |
| et（适配器 `et`） | `scripts/et_cli.py run --check` | 退出 0，stdout 含 `environment-ok` 和 `pandas=not_required`，另报可选 lxml 状态。OOXML 任务还要求 `ooxml-sheet=available` |
| wps（适配器 `wps`） | `scripts/read_wps.py --check` | 退出 0，stdout 含 `environment-ok`；按输入格式核对 OOXML 可用性 |
| ofd（适配器 `ofd`） | `scripts/read_ofd.py --check` | 退出 0，stdout 含 `environment-ok` |
| pptx（适配器 `pptx`） | `scripts/pptx.py check` | 退出 0，JSON 含 `ok=true`、`status=environment-ok` 和内存样例通过信息 |
| tl-docx | `scripts/tl_docx.py check` | 退出 0，`status=environment-ok`、`xml_resource_budget_available=true`；写入加 `--write` 并确认 `task_write_check=passed` |
| tll-xlsx | `scripts/xlsx_cli.py run check` | 退出 0，`status=ready`，要求 `openpyxl==3.0.7`。写入加 `--write` 并核对 `task_write_check=passed`，仅 pandas-profile 需 `pandas==2.3.3` |
| tl-pdf | `scripts/tl_pdf.py --check` | 退出 0，stdout 为 `environment-ok`。渲染及 OCR 另按入口自检 |
| tl-pptx | `scripts/tl_pptx.py check` | 退出 0，`status=environment-ok`、`api_version=1.0`。写入加 `--write` 并核对 `task_write_check=passed` |
| skill-development-standards | `scripts/check_skill.py 目标 --strict` | 退出 0，报告目标结构通过 |

TL-DOCX 和 TLL-XLSX 由宿主使用各自的预置解释器直接运行，保留 `-I -B`。TL-PDF、TL-PPTX 的专项自检见各主入口。general-writing 与 document-navigation 使用宿主检查，无进程输出。

环境自检的范围是依赖、运行条件及必要的能力探针。业务产物、视觉效果和归档需按实际任务分别验收。导入、语法或参数错误可能只返回 stderr 与非零退出码，仍须保留实际状态和输出。

## 仓库级回传适配器

`tools/run_skill_check.py`用于仓库维护与宿主接入测试。它调用固定环境入口，也可以检查完整的 Skill 源码目录。ET 使用同一解释器的 `-I -B` 以检测可选 lxml，无需 pandas，标准库环境入口及结构检查使用 `-I -S -B`。TLL-XLSX 源码完整，源码目录和解包后的安装目录均可执行严格检查。 [TLL-XLSX 验收](skills/tll-xlsx.md#验收)

在宿主已确认的任务目录运行以下命令，先将`<repo_dir>`替换为已确认的仓库真实路径，不能按独立Skill安装位置猜测仓库路径：

```console
python -I -S -B "<repo_dir>/tools/run_skill_check.py" dps --task-dir .
python -I -B "<repo_dir>/tools/run_skill_check.py" et --task-dir .
python -I -S -B "<repo_dir>/tools/run_skill_check.py" wps --task-dir .
python -I -S -B "<repo_dir>/tools/run_skill_check.py" ofd --task-dir .
python -I -S -B "<repo_dir>/tools/run_skill_check.py" pptx --task-dir .
python -I -S -B "<repo_dir>/tools/run_skill_check.py" skill-structure --skill tl-docx --task-dir .
python -I -S -B "<repo_dir>/tools/run_skill_check.py" skill-structure --skill tll-xlsx --task-dir .
```

以上为独立调用示例，按需要选择，不要求全部执行。`--task-dir`必填，仅允许当前已确认工作目录及其子目录，不接收绝对/父目录路径；不为适配器另建无用目录。不得把独立Skill安装目录当任务目录。`--timeout`默认30秒，必须大于0且不超过60秒。

适配器输出一个JSON，包含：

| 字段 | 含义 |
|---|---|
| invocation_id、check_id、argv | 对应调用标识、固定入口、实际参数；仅供内部诊断 |
| check_kind | environment或skill_structure，不冒充业务产物验收 |
| artifact_validation | 固定not_run，不能据自检声称产物已验收 |
| execution_status | completed、not_started、timed_out、signaled |
| exit_code | 子进程正常结束的真实退出码；无正常退出码时null |
| returncode、signal | 实际取得的子进程返回值及信号（如有）；信号终止不伪装成正常退出 |
| stdout、stderr | 分离的原输出文本，非零退出仍保留；空通道为字符串空值 |
| stdout_bytes、stderr_bytes | 实际捕获的通道字节数；超时仅表示已捕获部分，不声称进程全部输出长度 |
| *_truncated、*_decode_errors | 每通道最多回传65536字节；截断或UTF-8替换明确标记，不把残缺JSON判成功 |
| check_status | passed需正常退出0、完整可解码输出及预期标记/JSON；非零为failed；输出不全/标记缺失/超时/信号为unconfirmed；未启动为not_run |
| message | 适配层诊断，不伪装为子脚本stdout/stderr |

适配器自己的进程退出码：检查确认通过为0，其余结果为1，适配器参数解析错误为2。不要把适配器退出码当成JSON里的子进程exit_code。成功但有可选stderr警告仍保留该通道，不能因有stderr就宣称全部失败。

对JSON入口，原JSON以完整字符串保存在stdout，只有通道未截断且解码完整时才进一步解析。适配器使用`check=False`，不会因非零退出丢弃stdout。超时会终止并等待它启动的子进程，保留已捕获输出；仅覆盖这些不启动后台后代的固定自检命令，不宣称通用进程树管理能力。

## 专属execute的接入边界

本仓库没有用户项目专属execute实现。维护验证直接执行`execute(command=...)`里的Python命令，不调用execute表示式，也不修改其专属模式。独立Skill继续使用原命令；若宿主原生支持可靠的stdout/stderr/退出码结果，优先直接使用，不要求额外包装。

宿主需把完整结果作为对应调用的工具返回消息送给模型，不能仅打印到服务端日志或只返回“执行成功”。可以接入上面的适配器，或让现有执行器直接构造等价结果；仓库脚本不能替代该最后一步。参数验证失败、进程未启动与脚本执行失败必须分层。宿主在适配器之外取消、强杀或截断时也须明确状态，不能依赖已被中止的脚本自行报告。

模型同时检查执行状态、真实退出码、成功标记和检查范围，缺字段或缺少工具返回时报告无法确认，不重跑生成来掩盖不确定性。最终用户只看到必要结论，内部路径、配置、敏感正文和完整诊断不直接转贴。现有归档提示边界继续适用。

仓库维护者可按需执行[单次请求的多文件生成与归档验收](../tests/model_driven_delivery/README.md)。它使用真实 Luna low、Fast 回合驱动独立 Skill 安装包，并按文件复核原回执、生成内容及归档字节。

## 历史验证证据与限制（2026-10-29）

2026-10-29，macOS，宿主提供Python3.12.14、Expat2.8.3，全部命令在仓库根运行并保留`-I -S -B`，未新增依赖。以下`python`为该已确认解释器，不是系统默认旧版Python：

- `python -I -S -B -m unittest discover -s tests -p 'test_check_execution.py' -v`：12项通过，退出0。真实受控子进程覆盖双通道/非零退出、超时已有输出、信号终止、标记缺失、截断、非UTF-8输出；模拟启动失败；真实WPS/XLSX适配器CLI及结构检查。测试不代表远程宿主送达验证。
- `python -I -S -B tests/test_self_check_contracts.py -v`：8项通过，退出0。每项包含独立子进程成功与故障注入，覆盖全部8个环境入口、WPS旧Python、OFD不支持状态、JSON可解析、历史文件保持、没有业务产物生成。
- `python -I -S -B -m unittest discover -s skills/<目标>/scripts -p 'test_*.py' -q`：docx 249、xlsx 293、wps 424、ofd 38、artifact-lifecycle 15项均通过，退出0，无跳过。既有生成/编辑/读取JSON与产物行为回归保持。
- 5个修改Skill的严格结构检查通过；新增Python标识符及引用人工复核，未执行专用命名linter。description的使用范围不变，保留原文，依赖不变。
- `python -I -S -B -m unittest discover -s tests -p 'test_artifact_lifecycle_parity.py' -v`：DOCX与公共副本/来源哈希一致，1项通过，退出0；`git diff --check`通过。
- 额外执行`python -I -S -B -m unittest discover -s tests -p 'test_xlsx_lifecycle_parity.py' -v`：退出1，router_config.py、artifact_files.py、controlled_cleanup.py三个子项失败。公共版本与XLSX内置副本已有差异；相关双方源码及该测试相对HEAD无修改，确认不是本次自检变更引入。保留为范围外既有例外，不更新哈希或复制实现掩盖失败。

三个层次分别记录：脚本层由子进程测试捕获stdout/stderr/真实退出码；适配层JSON载荷包含分离通道及状态；本次工具实际返回8个环境检查载荷和1个参数未启动载荷，主代理收到全部字段（包括DOCX可选归档警告的stderr和空通道）。这只证明当前本地工具链；用户专属execute、真实Linux宿主及其模型消息投递未验证。

未执行Linux容器、Windows、真实用户文档验收、视觉验收或自动选Skill测试，未修改分发ZIP。公共生命周期修改仅涉及自有CLI与说明，共享实现及来源哈希保持原样。没有修改开发规范规则/检查器，也没有接管或删除历史任务文件。

Subagent execution record：一次调用luna__check_contract_tests，luna_worker / gpt-6-luna / max，仅负责tests/test_self_check_contracts.py。Main-agent work：入口盘点、行为与边界决定、实现、适配器及其测试、说明、回归、证据解释、代码审查和最终验收。

