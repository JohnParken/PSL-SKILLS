# 二进制文档格式核稿

从已确认的任务目录执行，输入使用任务目录内的文件名；将 `<skill-root>` 替换为主入口确认的真实根目录。只读 Python 3.10+ 标准库流程保留 `-I -S -B`，无需启动外部程序。结果为 JSON stdout。

```console
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/read_wps.py" "待核稿.wps" --profile review
"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/read_wps.py" "待核稿.wps" --profile review-details --paragraph-range 3:8
```

## 结果字段

- `wps_review_v1`：先看 `document_baseline` 和 `sections` 的共性、页纸、页边距、方向、装订线、页眉页脚距离及分栏。缺少可移植的默认值时字段值为 null。上下边距保留固定或最小值语义及符号原始值。
- `role_baselines` 按节、可验证的正文/标题/表格角色、样式索引和大纲级别分组。每组采用出现次数最多的解码格式，次数相同取最早段落。`deltas` 用 `baseline_id` 指回该组，列出偏离的属性、字符格式集合和闭区间段号。概况中字符格式集合按段内内容去重，按覆盖的 UTF-16 单元数降序排列。定向详查用于核对具体 run 的位置。
- `font_table` 提供字体索引、存储主名和别名。`styles` 提供样式名称、类型、内置样式号和继承关系。字体实际安装和替代由客户端决定。
- `numbering` 给出段号、列表引用、级别、编号类型、起始号、覆盖和原始模板。模板可能包含 UTF-16 级别占位符。纯文本编号前缀标记为候选，渲染后的编号和视觉连续性需独立核查。
- `tables` 给出存储行及行标记位置、已确认的表组、列边界与宽度、行对齐和缩进、表行内外框线、单元格边框和覆盖。列宽使用存储边界差，显示宽度还受合并、自动调整和未解码的表格属性影响。单元格的本地边线和行级回退有各自的状态，跨单元格边框冲突未求值。
- `headers.slots` 按节给出首页、奇数页和偶数页页眉的配置、存储或继承来源、段落下边框及图形对象提示。下边框是结构证据，邻接段落的边框合并和显示须由客户端核查。无法映射的页眉区域有独立诊断。
- `wps_review_details_v1` 以 `paragraphs[].format` 和 `runs[].format` 返回已解码属性。每项带 `value` 和 `source`，来源为 `default`、`style` 或 `direct`。可用时提供样式号、流偏移、SPRM 编号及原始操作数。段号从 1 开始，闭区间，超尾时读至末段。MS-DOC 段号基于存储正文，包括空段和表格单元格/行结束标记；用同一核稿模式的段号续查。CP 按全局 UTF-16 单元计数，`cp_end` 不含末端，`text_cp_end` 指向段落结束标记。保留逻辑与物理缩进的存储证据及原始单位。
- `revision_and_hidden_text` 汇总选中正文范围内已解码的插入、删除、隐藏、域隐显和 Web 隐藏标记覆盖的 UTF-16 单元数。保留存储视图，未验证接受或拒绝修订后的当前视图。

## 续读与缺口

内联结果的 `next_arguments` 为 null。超过 32 KiB 字符或 UTF-8 字节预算时，沿用 `wps_maximum_page_v1` 的有界 `payload_fragment` 和 `next_arguments`。同一入口和原文件逐参数传入该页的 `next_arguments`，直到最后一页。按页拼接 JSON 片段并核对源、顺序及摘要，Python 可用既有的 `assemble_pages`。游标绑定模式、范围、兼容策略和页大小，续读参数同时保留字符和字节预算。输出分片不对应实际文档页。超过总结果上限时详查应缩小段号范围。

读取结果以 `diagnostics`、`diagnostic_counts` 和 `review_limitations` 标明证据缺口。未知 SPRM、非零片表 PRM、条件表样式、复杂嵌套表及对象可能影响属性求值。核稿读取没有进行字体替代、修订生效视图、字段计算、图形渲染、实际页码或分页及图文重叠验证，可读结果以 `partial`（退出 3）交付。截断、结构越界、重叠及超限按原错误状态拒绝（退出 1）。无效命令组合退出 2。

核稿兼容模式识别旧 MS-DOC 内联 PAPX 中由 `cb=0`、`cb′` 计长的属性组。如果读完完整属性后只余一个 `00`，保留已解码的属性，并以 `papx_trailing_zero_padding` 记录流偏移。`--compatibility strict` 继续要求属性组完全由属性记录组成。不完整的操作数、非零尾字节、外置属性组截断和页边界越界仍按 `corrupt` 拒绝。

RTF 和 OOXML 使用原内容安全路由。保留原读取器提供的存储段落格式或大纲级别、可用表格几何及详查文字；二进制专属求值项通过 `unsupported_in_container` 列出。内容读取和核稿分开调用。需要原正文、对象保存值或完整文本时使用对应的内容读取入口。
