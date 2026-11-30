# ET 结果文件的交付、归档与恢复

**归档展示边界（始终适用）：** 工具回执是内部核验材料，不是最终回复模板；完整或精简回执均不得整段转贴。面向用户的正文、进度、表格、代码块、链接文字及链接目标都不得包含归档路径、目录或任务 ID，也不展示带这些信息的原始警告/错误。不能仅把链接文字改为文件名而仍链接归档副本。

用户归档提示只采用已核对完整状态的 `archive_user_notice` 或等义安全话术，不追加“归档位置”等说明。主文件链接仅使用宿主确认可交付的实际主文件引用；`archive_output`、`files[].archive_output` 及任何归档位置字段不得用作下载地址，也不得据其拼接链接。缺少主文件交付引用时如实说明，不用归档地址代替。

回复前分别核对业务、归档与清理状态，并检查可见文字和链接目标均无内部归档信息。失败、部分成功、跳过、待交接、未知与清理未完成仍须说明实际影响；必要原因用不含路径/ID的自然语言概括，不因隐藏路径省略失败。内部机器字段、完整诊断和原退出码保留供核验，不修改或删除来伪装成功；纯文本和只读任务不新增归档。

## 最终交付与读取中间结果

纯读取 stdout、模型分析用 JSON 与调试结果不自动归档。只有用户明确要求交付的文件才列入最终清单；保留输入原件，验收后由本包统一归档入口处理。每次使用宿主当次最新 questionId，缺失报告失败并保留主文件；归档目录及子目录不放临时文件。成功须完整非空清单全部核验通过，才提示“🎉 文件归档成功，请到云空间查看。 ☁️✨”。不复用历史回执，不声称已验证云端上传。

用户明确要求 ET 完整读取结果 JSON 时，直接用 `--output <实际裸文件名> --delivery` 完成写入与归档；核对 `final_deliverables`、`archive_attempted=true`，以及非空嵌套 `delivery.files` 全部为 `copied`/`already_archived` 且 `archive_verified=true`。有效成功还要求 `delivery.archive_status=success`、`completed_count=requested_count>0` 和 `archive_message=归档完成`。读取 `partial`/退出 3 与归档状态分别判断，保留业务状态、输出和错误证据。`archive_attempted=false` 表示预归档验收失败，应保留诊断并停止归档；已经尝试但归档失败时，保留主文件与元数据，只重试归档，不重跑读取覆盖文件。

其他宿主保存的最终文件（例如用户要求交付的分析结果）必须按顺序：用宿主保存工具写入任务目录 `./` 的新裸文件名；读回核对实际内容、来源及用户要求范围；再用宿主 execute 显式归档。宿主保存成功但没有本次归档回执属于待交接，不是无需归档。替换为实际文件名并安全引用动态参数：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/archive_delivery.py\" '分析结果.json' --protect-input '用户原件.et'")
```

批次状态 success/partial/failed/not_required，归档 CLI 分别退出 0/3/1/0，参数错误退出 2；单项 copied/already_archived/failed。仅分析中间 JSON 不执行归档。

显式最终导出示例（归档需 Python 3.10+）：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/et_cli.py\" run 'input.et' --output '读取结果.json' --delivery")
```

`--delivery` 必须与 `--output` 同用，不接受概况/分页或自检；写后核对文件字节数和 SHA-256。stdout 清单包含 `final_deliverables`、`output_written`、`archive_attempted` 和 `delivery`。未加 `--delivery` 的 `--output` 仅为内部交接文件，不能把它交给用户后省略归档。
