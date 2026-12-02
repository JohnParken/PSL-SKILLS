# ET 结果文件的交付、归档与恢复

**归档展示边界（始终适用）**　面向用户的交付回复以纯文本列出核验后的实际裸文件名，按实际状态给出归档提示。生成路径、归档路径、任务 ID、摘要及原始回执和日志只供模型核验或恢复。禁止在回复中输出这些内部信息或将文件名做成链接。

使用核对后的 `archive_user_notice` 或等义话术。`archive_output`、`files[].archive_output` 和主文件实际位置只用于模型核验，文件名取已核验的交付回执。

回复前分别核对业务、归档与清理。失败、部分成功、跳过、待交接、未知与清理未完成时说明实际影响，用自然语言概括已确认原因。纯文本和只读任务不归档。

失败、部分成功或归档结果未确认时，默认回执中的 `archive_diagnostics` 给出已知原因。按原因条目的文件名和中文 `message` 说明实际发生了什么，不能确认具体原因时明确说明。批次原因可覆盖整份清单。隐藏归档路径、任务标识值和原始异常日志。

## 最终交付与读取中间结果

归档副本核验完成后清理本轮归档暂存。暂存清理失败时，已核验归档仍报成功，另报 `cleanup_complete=false`。

纯读取 stdout、模型分析用 JSON 与调试结果不自动归档。只有用户明确要求交付的文件才列入最终清单；保留输入原件，验收后由本包统一归档入口处理。每次使用宿主当次最新 questionId，缺失报告失败并保留主文件；归档目录及子目录不放临时文件。成功须完整非空清单全部核验通过，才提示“🎉 文件归档成功，请到云空间查看。 ☁️✨”。不复用历史回执，不声称已验证云端上传。

用户明确要求 ET 完整读取结果 JSON 时，直接用 `--output <实际裸文件名> --delivery` 完成写入与归档；核对顶层 `final_deliverables`、`archive_attempted`、`archive_verified`、`archive_status`、`archive_message`、`archive_user_notice`、`sha256` 和 `cleanup_complete`，同时保留供诊断使用的 `output` 与嵌套 `delivery` 对象。有效成功还要求顶层 `archive_verified=true`、`archive_status=success`，以及非空嵌套 `delivery.files` 全部为 `copied`/`already_archived` 且 `archive_verified=true`、`completed_count=requested_count>0`。读取 `partial`/退出 3 与归档状态分别判断，保留业务状态、输出和错误证据。`archive_attempted=false` 表示预归档验收失败，应保留诊断并停止归档；已经尝试但归档失败时，保留主文件与元数据，只重试归档，不重跑读取覆盖文件。重试使用原回执顶层 `sha256`，不能从当前文件重新计算并替代已发布摘要：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/archive_delivery.py\" '读取结果.json' --protect-input 'input.et' --sha256 '<原始 ET 发布回执中的 SHA-256>'")
```

其他宿主保存的最终文件（例如用户要求交付的分析结果）必须按顺序：用宿主保存工具写入任务目录 `./` 的新裸文件名；读回核对实际内容、来源及用户要求范围，并保留该次已验证保存回执中的原始 `sha256`；再用宿主 execute 显式归档。宿主保存成功但没有本次归档回执属于待交接，不是无需归档。归档重试须传入保存回执中的原始摘要，不能在重试时重新计算并替代已发布摘要。替换为实际文件名、原始 SHA-256 并安全引用动态参数：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/archive_delivery.py\" '分析结果.json' --protect-input '用户原件.et' --sha256 '<已验证保存回执中的 SHA-256>'")
```

批次状态 success/partial/failed/not_required，归档 CLI 分别退出 0/3/1/0，参数错误退出 2；每个最终文件必须按清单顺序传入一个 `--sha256` 原始发布摘要。单项 copied/already_archived/failed。仅分析中间 JSON 不执行归档。

显式最终导出示例（归档需 Python 3.10+）：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/et_cli.py\" run 'input.et' --output '读取结果.json' --delivery")
```

`--delivery` 必须与 `--output` 同用，不接受概况/分页或自检；写后核对文件字节数和 SHA-256。stdout 保留原 `output` 元数据和嵌套 `delivery` 诊断，并提供统一顶层归档回执及原始 `sha256`；清理状态未知时 `cleanup_complete` 为 null。未加 `--delivery` 的 `--output` 仅为内部交接文件，不能把它交给用户后省略归档。
