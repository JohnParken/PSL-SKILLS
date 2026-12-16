# 单次请求的多文件生成与归档验收

该套件供仓库维护者按需运行。每行用一个独立的真实 `gpt-6-luna` 回合完成整条请求。Codex App Server 必须确认 `reasoningEffort=low` 和 `serviceTier=priority`（Fast）。模型实际读独立运行包的 `SKILL.md`，按需读参考，调用公开 CLI 自检、创建和读取，最后根据逐份回执答复。

| 用例 | 请求 | 期望生成 | 期望本次归档 |
| --- | --- | ---: | ---: |
| `single` | 单份 DOCX 对照 | 1 | 1 |
| `pair` | 两份有不同标题和正文的 DOCX，文件名含空格 | 2 | 2 |
| `five_docx` | 同一次请求生成五份独立 DOCX | 5 | 5 |
| `mixed` | DOCX、WPS、XLSX 和含原生表格的 PPTX | 4 | 4 |
| `conflict` | 按顺序生成三份 WPS，第二份归档位置已有异内容 | 3 | 2，保留历史副本及新主文件，第三份继续归档 |

用仓库已准备的项目虚拟环境从仓库根运行。需要 Expat 2.6 或以上、四个目标 Skill 声明的依赖（XLSX 固定使用 `openpyxl==3.0.7` 和 `pandas==2.3.3`）、支持动态工具的 Codex CLI，以及可调用 Luna Fast 的已登录 Codex 账户。模型服务会收到合成请求、所读 Skill 说明和运行回执。运行目录在本机临时目录内，每个用例分配一个独立的任务目录和模拟宿主归档标识。

```sh
.venv/bin/python -I -B tests/model_driven_delivery/run.py
.venv/bin/python -I -B tests/model_driven_delivery/run.py --case pair --case conflict
.venv/bin/python -I -B tests/model_driven_delivery/run.py --verify <已保留的运行目录>
```

每次新运行通过仓库打包器重新构建并独立安装所需 Skill。日志保留真实服务配置、单轮请求、工具调用、CLI 原回执及验收结果。`--verify` 可离线复核保留的运行。成功场景逐份检查主件和独立归档副本、业务回执与原发布 SHA-256、精确业务内容、AI 声明文本及临时残留。DOCX 和 WPS 按段落文本核对；XLSX 核对业务单元格和专用声明工作表；PPTX 核对逐页业务文本、原生表格和声明文本。文本检查确认文件中存有约定的声明文本，不等同于在客户端渲染后的视觉检查。还会核对 questionId 对应归档目录、精确 ledger 文件集合，以及 ledger 中的摘要和主件/归档设备号与 inode。注入冲突的场景另外核对原归档字节、未归档主文件的正文、后续正常归档，以及最终回复对失败项的说明。WPS 样本使用 Skill 生成的 RTF 兼容格式，正文采用简单 ASCII 测试字符串。

模型执行工具只接受独立安装包中的公开 Skill CLI、完整的 quoted JSON heredoc（用于 JSON stdin），以及用于附件定位的 `ls -la`（只列出该用例的任务顶层）。CLI `--help` 与 XLSX 的无写入 `xlsx_cli.py run check` 按读取处理，不会满足写入前的 `--write` 自检要求；任意 shell、其他程序、`ls` 路径参数和其他 XLSX 检查形式均不在允许列表。创建命令可以使用各 Skill 文档规定的 `--ai-notice`；验收独立检查落盘声明文本和原回执，不用开关本身代替内容核验。由于 ledger 记录文件 inode，复核时保留原任务目录；将文件复制到另一目录会改变这些身份值。

真实模型调用和本地 CLI 归档命令均执行实际操作。归档路由由测试宿主提供，云空间映射、线上 DeepAgents 文件交接和目标 openEuler 环境需要独立验收。保留日志可能包含本机临时路径与模拟标识，供维护排障。

## 同轮和跨轮连续编辑

从仓库根运行 `.venv/bin/python -I -B tests/model_driven_delivery/revisions.py`，或加 `--case tl-docx`、`--case wps`、`--case tll-xlsx` 分别运行。两轮各启动一个真实模型会话并注入不同的 questionId。首轮创建巡查文件，分两次改地点和日期。次轮只交接首轮已验收主文件的独立副本，要求保留原件，再连续修改同一份修订稿。

测试在下一次模型调用前保存每次成功发布的文件快照，核对当时的正文或单元格、声明、工作区文件集合、归档副本及回执 SHA-256。每轮的归档目录应始终只有一份业务文件；即使最终文字正确，多出中间版本也判失败。程序启动时打印证据目录，内有各轮的工具日志、回复、`writes.json` 与快照。

连续修订专项还会核对同一轮后续编辑实际传入的 `--expected-input-sha256` 是否等于上一笔已核验工作稿的摘要，并逐次检查 `same_turn_edit_ready` 和清理结果。每轮最终回复必须给出实际文件名及回执中的固定归档成功提示。文件验证通过但回复缺失提示时，仍继续检验下一轮，整项保留失败。

本地契约测试由 `tools/run_all_tests.py` 的依赖层运行，需要 python-docx、openpyxl 和 python-pptx，不调用模型服务。也可使用上述维护解释器以 `-I -B` 运行 `tools/run_skill_tests.py tests -p test_model_driven_delivery_contract.py`。

## ET 读取与 XLSX 交付

取得模型服务、内部说明和测试额度的授权后，执行 `.venv/bin/python -I -B tests/model_driven_delivery/et_acceptance.py`。运行器创建独立的 test_workspace 子目录，两路独立会话共 30 轮，使用只读安装包、合成 BIFF8/OOXML 样本和本地模拟路由。第 25–26 轮移除配置，第 27–28 轮注入同名异内容归档，均应保留工作区主件并正确报告失败。未授权不得启动真实模型调用。

执行 `.venv/bin/python -I -B tests/model_driven_delivery/verify_et.py <运行目录>` 可离线重评分。检查模型工具、自检、源文件摘要、内容、显示格式、每次命令后归档副本及临时残留。单独审阅最终答复与错误重试。真实宿主、云同步及客户端视觉验收独立进行。

## XLSX 编辑与模板填报专项

在仓库根使用项目虚拟环境。仅准备合成样本和独立安装包可运行 `.venv/bin/python -I -B tests/model_driven_delivery/edit_acceptance.py --prepare-only`。经明确授权后去掉 `--prepare-only` 才会调用真实模型。默认共 30 轮，最多两个并行会话，可用 `--case 10` 单独选择。每次在 test_workspace 下创建独立证据目录，运行中移除 PSL_ET_SKILL_ROOT，保留本地归档路由。

第 1–9 轮按编号填报空金额列和已有金额列，第 10–13 轮先保存表头再续填，第 14–19 轮分别处理同轮续改和上轮副本。第 20–22 轮明确授权零命中清单，第 23–28 轮检查全未匹配及无有效变更时是否停止，第 29–30 轮分别明确授权空模板和定点清除。核对时区分按要求未生成、未完成任务和意外交付空表。

离线运行 `.venv/bin/python -I -B tests/model_driven_delivery/verify_edit.py <运行目录>`。单独核对模型调用是否被测试宿主拒绝、每步工作簿快照、最终文件与实际归档字节、原件及旧归档是否保留。测试工具有命令白名单，调用被拒绝时结合工具记录定位，不能直接归因于业务 CLI。使用合成文件和本地归档，无法据此判断云端展示是否正常。

单独验收 ET 原件直接编辑时，用 `.venv/bin/python -I -B tests/model_driven_delivery/edit_acceptance.py --direct-et --prepare-only` 准备第 1–13 和 23–25 轮。此模式使用新入口，禁用临时提取文件，核对来源摘要、实际行数、续改摘要和零匹配拒绝回执。经单独授权才去掉 `--prepare-only`。不传 `--direct-et` 保留原工作流的验收方式。

编辑专项由宿主单独传入本轮合成输入附件的裸文件名，不传预期输出、参考答案或交接选项。未点名附件的请求同样使用这份清单，不放开目录扫描权限。分步填报允许 `--header-draft`。首存检查归档和待续填标记，最终核对明细、匹配行数、任务完成状态及同名归档。普通空模板按用户意图单独验收。
