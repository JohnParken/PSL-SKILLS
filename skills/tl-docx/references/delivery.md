# 结果核验与交付

## 写入文件

创建、编辑、替换、批注写入和重包发布的已验证最终文件会自动尝试归档。归档以本次发布回执中的原始 `sha256` 为期望摘要，发布前核对主文件及完整写入的归档候选；不匹配时以 `archive_digest_mismatch` 拒绝独占发布链接，链接发布后仍复核归档对象。`archive_attempted=true` 表示已调用归档入口，归档仍可能失败；`final_deliverables` 只列已核验的最终文件名。`status` 和写入操作的退出码继续表示业务及发布结果，归档失败时不要重跑生成。

默认紧凑回执保留 `status`、`output`、`archive_status`、`archive_user_notice` 和已有警告摘要，并提供原始发布文件的 `sha256`、`archive_verified`、`archive_message`（存在时）、`archive_attempted` 与 `final_deliverables`。`archive_verified=true` 只表示顶层状态为 `success`，且非空 `files` 清单数量等于 `requested_count`，其中每一项都为 `copied` 或 `already_archived` 并带 `archive_verified=true`。回执仅在值非空时保留顶层 `reason_code`、`fallback_reason`；逐文件失败只提供 `archive_failures` 的 `output` 和 `reason_code`，不展示归档路径、标识或详细诊断。

仅当 `archive_verified=true` 时展示完整成功提示“🎉 文件归档成功，请到云空间查看。 ☁️✨”。部分、失败、未尝试或未确认状态按 `archive_message` 和 `archive_user_notice` 如实表述。缺少当前宿主归档信息时保留主文件。需要核对 `result.content_verification`、`publication`、`cleanup` 或完整归档明细时，在原 `create`/写入命令加 `--verbose`；不要为取得详细回执再次生成文件。

长稿的草稿最后清理。`cleanup.draft_removed=false` 只表示草稿清理未完成，已确认的归档结果和 `create` 原退出码继续有效。已归档时照常交付并展示归档成功提示，另行报告草稿残留。清理重试见 `<skill-root>/references/create-long.md`。

归档失败后只重试实际主文件，使用裸文件名并传入原始发布回执中的 `sha256`，不重跑生成。独立单文件 `archive` 命令的 `--sha256` 是可选参数；省略仍兼容旧调用，安全重试应传原始摘要：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" archive \"报告.docx\" --sha256 \"<原始回执中的 SHA-256>\"")
```

使用宿主确认的主文件链接交付，禁止以归档副本替代。

## 报告文件

`read`、`validate` 和 `unpack` 的 `-o` 默认导出内部工作结果，不归档；`read` 的 stdout 读取不变。只有报告文件本身是用户最终交付物时才同时传 `--delivery` 和 `-o 文件名`。没有 `--delivery` 时回执标记 `archive_attempted=false`，且不声明最终交付文件；启用后核对导出回执的 `archive_status` 和非空逐文件结果。

报告导出回执保留完整详情，不使用写入操作的紧凑回执。归档失败时仍保留报告文件；用原回执中的 `sha256` 重试，不重做读取或导出。
