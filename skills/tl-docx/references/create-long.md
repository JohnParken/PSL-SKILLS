# 长稿分段生成

先按主入口运行 `check --write`。`blocks`、段落角色及交付核验见 `<skill-root>/references/create-basic.md`。

预计完整 JSON 在一次宿主命令中容易过长，或已遇到命令截断时，按章节、段落块或完整表格行分段。每次 `execute` 只提交一小段，按实际宿主能稳定传输的长度划分。仍使用同一份 `create` JSON；各段按顺序构成单个 UTF-8 JSON 对象，合计最多 16 MiB。可在 JSON 标记间换行，保留段间逗号和最终闭合符号；不要在 JSON 字符串内断开 here-document。

1. 选择本轮唯一的 32 位小写十六进制 ID，用 `draft start` 在 `./` 顶层独占开立草稿。核对退出 0、`status=draft_open`、`draft_id` 和 `bytes=0`。以下 ID 和内容均为示例。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" draft start 3b597eab1b9c48b19784df648916e142")
```

2. 用 `draft append 草稿ID 上次返回的bytes` 按顺序追加。每次等退出 0 和新的 `bytes` 后再继续。偏移用回执的 UTF-8 字节数，包含 here-document 末尾换行。上一次追加的结果未确认时，可在原偏移原样重放同一段，已写入的相同字节不会重复追加。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" draft append 3b597eab1b9c48b19784df648916e142 0 <<'DOCX_PART'\n{\"blocks\":[{\"type\":\"title\",\"text\":\"工作报告\"},\nDOCX_PART\n")
```

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" draft append 3b597eab1b9c48b19784df648916e142 51 <<'DOCX_PART'\n{\"type\":\"heading\",\"level\":1,\"text\":\"工作概况\"},{\"type\":\"paragraph\",\"text\":\"这里填写正文。\"}]}\nDOCX_PART\n")
```

3. 确认需要的章节和内容均已提交，用最后一次回执的 `bytes` 执行 `create --draft … --draft-bytes …`。此次调用只有参数。示例第二段完成后累计 156 字节。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" create \"报告.docx\" --exact-name --draft 3b597eab1b9c48b19784df648916e142 --draft-bytes 156 --ai-notice")
```

`create` 先生成、校验并发布 DOCX，完成归档尝试后再清理草稿。生成失败时，在失败收尾阶段清理。草稿清理失败时，回执保留原退出码、主文件和归档结果，以 `cleanup.draft_removed=false` 和 `cleanup.cleanup_complete=false` 报告残留。归档成功时按 `<skill-root>/references/delivery.md` 的用户回复规则列出纯文本文件名并展示成功提示，另外报告草稿清理未完成。

生成前取消、进程异常中断或需要重试草稿清理时，确认对应进程已退出，再用 `draft discard 草稿ID` 清理原登记草稿。草稿身份无法确认时保留文件。归档或主文件发布需要恢复时，按原回执处理。
