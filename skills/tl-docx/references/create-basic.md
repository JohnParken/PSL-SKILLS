# 简单新建

先运行前述 `check --write`。短稿使用安全序列化生成完整 JSON，在同一个 `execute` 的 `command` 中用带单引号的 here-document 送入 `create` 的 stdin。输出参数只传新文件裸文件名。长稿按 `<skill-root>/references/create-long.md` 分段提交。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" create \"报告.docx\" --exact-name --ai-notice <<'JSON'\n{\"blocks\":[{\"type\":\"title\",\"text\":\"工作报告\"},{\"type\":\"heading\",\"level\":1,\"text\":\"工作概况\"},{\"type\":\"paragraph\",\"text\":\"在这里填写正文。\"},{\"type\":\"table\",\"header\":true,\"rows\":[[\"项目\",\"结果\"],[\"示例项目\",\"已完成\"]]}]}\nJSON\n")
```

主标题与连续副标题组成标题区。标题区末尾与主送单位、正文、章节标题、列表或表格等后续内容之间默认空一行。主送单位用 `paragraph` 表达，例如 `{"type":"paragraph","text":"各部门、各分支机构："}`。已有空段或显式分页、分节时保留原安排。

`blocks` 按顺序组成文档；普通段落使用 `paragraph`，小节标题使用 `heading` 和 1–9 的 `level`，表格使用等长的 `rows`。表头单元格放在 `rows[0]`，可设置 `header_rows: 1`；本例中的 `header: true` 仍是受支持的简写。不要传 `headers` 字段。不需要表格时删除该块。中文正文应使用中文双引号 `“”`；创建中文文档时成对英文双引号也会自动规范化为中文双引号。默认公文样式和自然分页，不自动添加分页块；其他格式需求按路由读取一份相关参考。用户给出名称时优先使用；省略输出名时由标题拟定。同名默认按升序编号，从 2 开始，不覆盖原件；精确名称命令将 `--exact-name` 放在输出文件名后，如 `create "报告.docx" --exact-name`，目标已存在时失败，不自动改名。互不依赖且目标名不同的任务可并行准备；任务目录锁会串行化发布与归档。同一文档的创建、后续编辑或批注按依赖顺序执行。文件发布后会自动尝试归档。默认回执含输出名、原始文件 SHA-256、归档核验摘要及失败原因码；需要完整发布和清理明细时在本次命令加 `--verbose`。按 `<skill-root>/references/delivery.md` 核验回执或重试归档，不重跑生成。

创建检查 `status=verified`，编辑和批注写入检查 `status=edited`；需要查看 `result.content_verification`、`publication` 和 `cleanup` 明细时使用原命令的 `--verbose`。创建的输入内容门禁独立核对文字顺序、段落角色与大纲级别、表格合并、图片、字段和分节页眉页脚，不代表视觉排版、编号标签或字段重算通过。归档状态及用户提示按 `<skill-root>/references/delivery.md` 处理，不向用户显示内部归档位置或诊断。缺少当前宿主归档信息时保留主文件；需重试时仅处理归档。用户回复按该交付规则列出纯文本文件名和实际归档状态。模型按回执核验实际主文件。

## 长文本对照表

政策对照、证据摘要等表格预留宽列放正文，来源和状态用短标签。需要保留准确文件名时，在表后用一段来源说明列出短标签和完整文件名。在默认公文版心中，可用下面这组单表参数，让长单元格紧凑排版并允许跨页续行。项目交接等同时有长表头和长备注的四列表格，可用 `<skill-root>/references/advanced-layout.md#复杂表格` 中的单表列宽示例。其他页面宽度按实际版心调整各列总宽。

```json
{
  "type": "table",
  "header_rows": 1,
  "widths_mm": [38, 76, 38],
  "header_format": {"size_pt": 12, "line_spacing_multiple": 1.2},
  "body_format": {"size_pt": 12, "line_spacing_multiple": 1.2},
  "format": {"allow_row_split": true},
  "rows": [
    ["来源", "核验内容", "读取边界"],
    ["材料 A · 第 1 页", "填写可核实的内容", "仅覆盖首页"]
  ]
}
```
