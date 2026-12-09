# 结果核验与交付

## 写入文件

交付 `create`、`edit`、`replace`、`comments` 写入或 `repack` 生成的 Word 文件时加 `--ai-notice`。入口在每个有效页脚放置独立的「本内容由AI生成，仅供参考。」段落，使用居中五号（10.5 pt）楷体_GB2312。按节处理默认、首页及奇偶页页脚并复用同一部件，原有正文、页脚文字和页码继续保留。已有合规声明时复用。`ai_notice_verified=true` 表示文件内页脚关系及声明格式已经回读。实际分页与显示另行检查。归档重试使用已发布文件的原摘要。

最终文件核验通过后，先归档并核验副本，再清理发布暂存和任务草稿。清理失败单独报告 `cleanup_complete=false`，保留已核验的归档状态和成功提示。

创建、编辑、替换、批注写入和重包发布的已验证最终文件会自动尝试归档。归档以本次发布回执中的原始 `sha256` 为期望摘要，发布前核对主文件及完整写入的归档候选；不匹配时以 `archive_digest_mismatch` 拒绝独占发布链接，链接发布后仍复核归档对象。`archive_attempted=true` 表示已调用归档入口，归档仍可能失败；`final_deliverables` 只列已核验的最终文件名。`status` 和写入操作的退出码继续表示业务及发布结果，归档失败时不要重跑生成。

默认紧凑回执保留 `status`、`output`、`archive_status`、`archive_user_notice` 和已有警告摘要，并提供原始发布文件的 `sha256`、`archive_verified`、`archive_message`（存在时）、`archive_attempted` 与 `final_deliverables`。`archive_verified=true` 只表示顶层状态为 `success`，且非空 `files` 清单数量等于 `requested_count`，其中每一项都为 `copied` 或 `already_archived` 并带 `archive_verified=true`。回执仅在值非空时保留顶层 `reason_code`、`fallback_reason`；`archive_failures` 兼容逐文件的 `output` 和 `reason_code`，具体原因见 `archive_diagnostics`。

失败、部分成功或归档结果未确认时，默认回执中的 `archive_diagnostics` 给出已知原因。按原因条目的文件名和中文 `message` 说明实际发生了什么，不能确认具体原因时明确说明。批次原因可覆盖整份清单。隐藏归档路径、任务标识值和原始异常日志。

仅当 `archive_verified=true` 时展示完整成功提示“🎉 文件归档成功，请到云空间查看。 ☁️✨”。部分、失败、未尝试或未确认状态按 `archive_message` 和 `archive_user_notice` 如实表述。缺少当前宿主归档信息时保留主文件。需要核对 `result.content_verification`、`publication`、`cleanup` 或完整归档明细时，在原 `create`/写入命令加 `--verbose`；不要为取得详细回执再次生成文件。

长稿的草稿最后清理。`cleanup.draft_removed=false` 只表示草稿清理未完成，已确认的归档结果和 `create` 原退出码继续有效。已归档时照常交付并展示归档成功提示，另行报告草稿残留。清理重试见 `<skill-root>/references/create-long.md`。

归档失败后只重试实际主文件，使用裸文件名和原始发布回执中的 `sha256`。独立单文件 `archive` 命令要求 `--sha256`，摘要缺失或不符时停止本次归档。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" archive \"报告.docx\" --sha256 \"<原始回执中的 SHA-256>\"")
```

面向用户的文件交付或归档回复，将回执中的实际最终文件裸文件名作为纯文本列出。生成路径和归档路径只用于模型核验。用户回复不附文件链接。按实际状态报告归档。仅在 `archive_verified=true` 时使用已批准成功提示，部分、失败或未确认时按已知原因用自然语言说明，清理未完成时另行报告。完整与紧凑机器回执及其中路径、日志、摘要和任务标识仅供模型核验与恢复。

## 报告文件

`read`、`validate` 和 `unpack` 的 `-o` 默认导出内部工作结果，不归档；`read` 的 stdout 读取不变。只有报告文件本身是用户最终交付物时才同时传 `--delivery` 和 `-o 文件名`。没有 `--delivery` 时回执标记 `archive_attempted=false`，且不声明最终交付文件；启用后核对导出回执的 `archive_status` 和非空逐文件结果。

报告导出回执保留完整详情，不使用写入操作的紧凑回执。归档失败时仍保留报告文件；用原回执中的 `sha256` 重试，不重做读取或导出。
