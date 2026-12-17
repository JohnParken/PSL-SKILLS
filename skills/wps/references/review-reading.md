# 二进制文档格式核稿

从已确认的任务目录执行，输入使用任务目录内的文件名；将 `<skill-root>` 替换为主入口确认的真实根目录。只读 Python 3.10+ 标准库流程保留 `-I -S -B`，无需启动外部程序。结果为 JSON stdout。

```python
execute(command='"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/read_wps.py" "待核稿.wps" --profile review')
execute(command='"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/read_wps.py" "待核稿.wps" --profile review --check-preset official')
execute(command='"<skill-root>/scripts/.venv/bin/python" -I -S -B "<skill-root>/scripts/read_wps.py" "待核稿.wps" --profile review-details --paragraph-range 3:8')
```

## 结果字段

- `wps_review_v2` 先看 `document_baseline` 和 `sections` 的共性、页纸、页边距、方向、装订线、页眉页脚距离及分栏。缺少可移植的默认值时字段值为 null。上下边距保留固定或最小值语义及符号原始值。
- `role_baselines` 按节、可验证的正文/标题/表格角色、样式索引和大纲级别分组。每组采用出现次数最多的解码格式，次数相同取最早段落。`outline_level` 采用 MS-DOC 0 基存储值：`0` 对应一级标题、`1` 对应二级标题、……、`8` 对应九级标题、`9` 为正文文本；内置标题样式（`builtin_id` 1–9）按 MS-DOC 规范固定对应大纲级别 0–8 并忽略 `sprmPOutLvl`，非内置样式按样式继承与段落直接 `sprmPOutLvl` 解析。`deltas` 用 `baseline_id` 指回该组，列出偏离的属性、字符格式集合和闭区间段号。概况中字符格式集合按段内内容去重，按覆盖的 UTF-16 单元数降序排列。定向详查用于核对具体 run 的位置。
- `font_table` 提供字体索引、存储主名和别名。`styles` 提供样式名称、类型、内置样式号和继承关系。字体实际安装和替代由客户端决定。
- `numbering.configurations` 保存相同的原生编号配置一次，包含列表引用、级别、编号类型、起始号、覆盖、原始模板及可用性证据。按首次遇到的段落分配从 1 起的 `id`。`numbering.paragraphs` 按段号返回 `configuration_id`；`text_prefix_candidate` 记录直接保留原文 `prefix`。由 v1 迁移时，通过 `configuration_id` 取回同 `id` 的配置即可还原逐段编号证据。模板可能包含 UTF-16 级别占位符，渲染后的编号和视觉连续性需独立核查。
- `tables` 给出存储行及行标记位置、已确认的表组、列边界与宽度、行对齐和缩进、表行内外框线、单元格边框和覆盖。列宽使用存储边界差，显示宽度还受合并、自动调整和未解码的表格属性影响。单元格的本地边线和行级回退有各自的状态，跨单元格边框冲突未求值。
- `headers.slots` 按节给出首页、奇数页和偶数页页眉的配置、存储或继承来源、段落下边框及图形对象提示。下边框是结构证据，邻接段落的边框合并和显示须由客户端核查。无法映射的页眉区域有独立诊断。
- `wps_review_details_v1` 以 `paragraphs[].format` 和 `runs[].format` 返回已解码属性。每项带 `value` 和 `source`，来源为 `default`、`style` 或 `direct`。可用时提供样式号、流偏移、SPRM 编号及原始操作数。段号从 1 开始，闭区间，超尾时读至末段。MS-DOC 段号基于存储正文，包括空段和表格单元格/行结束标记；用同一核稿模式的段号续查。CP 按全局 UTF-16 单元计数，`cp_end` 不含末端，`text_cp_end` 指向段落结束标记。保留逻辑与物理缩进的存储证据及原始单位。
- `revision_and_hidden_text` 汇总选中正文范围内已解码的插入、删除、隐藏、域隐显和 Web 隐藏标记覆盖的 UTF-16 单元数。保留存储视图，未验证接受或拒绝修订后的当前视图。

## 公文预设校验

`--check-preset official` 仅适用于全文概况 `--profile review`。组合错误退出 2。命令在 `wps_review_v2` 概况增加 `preset_check`。已读文件沿用 `partial`（退出 3），违规与待核项在 JSON 中报告。

| 检查范围 | 规范与取证 |
|---|---|
| 页面与分节 | A4 纵向。纸宽 595.3 pt、纸高 841.9 pt。上下各 72 pt，左 89.86 pt，右 74.27 pt。页眉、页脚距边界分别为 42.5 pt 和 49.6 pt。 |
| 主标题、副标题 | 优先依据内置样式号或命名样式。文首居中且字号为 18 pt ±0.5 pt 的段落可识别为主标题。直接接在已识别主标题或副标题后、符合相同格式条件的段落可识别为副标题，识别依据为 `opening_centered_18pt_subtitle`。主副标题用方正小标宋简体和 Times New Roman，18 pt，居中，常规字重，零缩进，固定 28 pt 行距，段前段后均为零。 |
| 标题后空行 | 检查最后一个已识别副标题的下一段。只有主标题时检查主标题的下一段。须恰有一个无实质文字的空段，且可读行距为固定 28 pt。缺失、多余、额外手动换行及行距偏差按段号报告。标题归属、域或修订影响空行判断时列为待核。 |
| 一级至九级标题 | 一级黑体，二级楷体_GB2312，三级至九级仿宋_GB2312。西文 Times New Roman，16 pt，左对齐，常规字重，零缩进，固定 28 pt 行距，段前段后均为零。级别依据存储的 `outline_level` 或标题样式判定，不按“一、”等正文前缀覆盖底层级别；若正文“一、……”被按 `role: heading_2` 报楷体偏离，须用 `review-details` 核对原文并指出其样式或大纲级别错设为了二级，不得误报为一级标题要求楷体。 |
| 正文 | 中文仿宋_GB2312，西文 Times New Roman，16 pt，两端对齐，常规字重，首行缩进 2 字符或 32 pt，固定 28 pt 行距，段前段后均为零。 |
| 落款与成文日期 | 按右对齐和可识别的机构名或日期识别。中文仿宋_GB2312，西文 Times New Roman，16 pt，右对齐，常规字重，首行零缩进，固定 28 pt 行距，段前段后均为零。偏离使用 `body.*` 规则并标记 `role`，段落分别计入 `summary.paragraph_roles.signature` 和 `summary.paragraph_roles.date`。 |
| 表格 | 文字用仿宋_GB2312 和 Times New Roman，16 pt，固定 28 pt。能确认紧邻文末落款及日期的表格可用固定 25 pt。用已保存的重复表头标记核对居中、加粗，并核对可识别的数据行是否左对齐。四周和内部边框须为 0.5 pt 单实线。存储列宽总和须在该节纸宽扣除左右边距和装订线后的版心范围内。 |
| 编号、页眉和风险 | 报告原生编号与手打编号候选同时出现、可观察的列表或大纲跳级。汇总各页眉槽位的段落下边线线型、粗细和未解码图形。插入、删除、隐藏等保存标记以告警列出。 |

页面尺寸、边距、间距、字号和点值缩进允许 ±0.5 pt（约 ±0.18 mm）。字符缩进允许 ±0.02 字符，边框线宽允许 ±0.0625 pt。字体按保存名称和别名核对。RTF 可核对内容读取器已返回的页面尺寸、边距及适用的段落控制，OOXML 可检查已读大纲及隐藏标记。其余规则依证据列为待核。

- `preset_check.preset` 为 `official`。`status` 为 `violations_found`（有违规或告警）、`incomplete`（有待核项且未发现违规）或 `pass`（全部完成且通过）。本工具保留渲染及字体替代缺口，合规保存样本仍可返回 `incomplete`。
- `summary.categories` 汇总各类检查的 `passed`、`failed`、`unverified` 次数。`summary.paragraph_roles` 按角色统计段落数。
- `violations` 按规则给出 `rule_id`、`severity`、`actual`、`expected`、`message` 和适用位置。段号为从 1 开始的闭区间，表号及节号也从 1 开始。标题违规（`headings.*`）除保留 0 基 `outline_level` 外，同时提供 1 基 `heading_level`（`1..9`）和 `role`（`heading_1..heading_9`）；大纲跳级（`numbering.outline_level_jump`）同步提供 1 基 `heading_levels`。判读标题级别时以 1 基 `heading_level`/`role` 为准，勿把 0 基 `outline_level: 1` 误读为一级标题。相邻段落的偏离及定位字段一致时合并，最多返回 96 组，省略组数见 `summary.violation_groups_omitted`。
- `unverified_rules` 给出未核验原因、次数和可用位置。`titles` 给出已识别段落和依据。`header_slots` 保留各已映射槽位的存储线型、粗细及图形提示。

## 续读与缺口

内联结果的 `next_arguments` 为 null。分页沿用 `wps_maximum_page_v1` 的 `payload_fragment` 和 `next_arguments`，默认按实际 JSON 转义、续读字段和换行尽量用满 32 KiB UTF-8 字节预算。显式指定 `--page-size` 可收紧片段的字符数。对同一入口和原文件逐参数传入该页的 `next_arguments` 直到完成，按页重组并核对源、顺序及摘要。Python 可用 `assemble_pages`。游标绑定模式、范围、预设、兼容策略和页大小，续读参数保留字符和字节预算以及已启用的 `--check-preset official`。持有 v1 概况游标的调用方需从首屏重新获取 v2 结果。输出分片按 JSON 切分，实际文档页码另行核对。超过总结果上限时详查应缩小段号范围。

读取结果以 `diagnostics`、`diagnostic_counts` 和 `review_limitations` 标明证据缺口。未知 SPRM、非零片表 PRM、条件表样式、复杂嵌套表及对象可能影响属性求值。核稿读取没有进行字体替代、修订生效视图、字段计算、图形渲染、实际页码或分页及图文重叠验证，可读结果以 `partial`（退出 3）交付。截断、结构越界、重叠及超限按原错误状态拒绝（退出 1）。无效命令组合退出 2。

核稿兼容模式识别旧 MS-DOC 内联 PAPX 中由 `cb=0`、`cb′` 计长的属性组。如果读完完整属性后只余一个 `00`，保留已解码的属性，并以 `papx_trailing_zero_padding` 记录流偏移。`--compatibility strict` 继续要求属性组完全由属性记录组成。不完整的操作数、非零尾字节、外置属性组截断和页边界越界仍按 `corrupt` 拒绝。

RTF 和 OOXML 使用原内容安全路由。保留原读取器提供的存储段落格式或大纲级别、可用表格几何及详查文字；二进制专属求值项通过 `unsupported_in_container` 列出。内容读取和核稿分开调用。需要原正文、对象保存值或完整文本时使用对应的内容读取入口。
