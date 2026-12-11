# 创建样式与页面

各主题在标题区末尾与后续内容之间默认插入一个空段落。只有主标题时放在主标题后，有副标题时放在最后一个副标题后。空段采用正文样式的行距，默认公文为固定 28 pt。已有空段或显式分页、分节时，保留原安排。

## Profile 与角色样式

未指定主题时，公文全文统一固定行距 28 pt、段前段后均为 0 pt（靠空行分段）；正文使用仿宋_GB2312 / Times New Roman 16 pt（三号）、首行原生缩进 2 字（不是固定 32 pt）、两端对齐。仅改正文字号仍保留字符缩进。A4 纵向，上下边距 25.4 mm、左边距 31.7 mm、右边距 26.2 mm，页眉距边界 1.5 cm、页脚距边界 1.75 cm，默认页眉页脚均空白且无页码。主、副标题均用方正小标宋简体居中、18 pt（小二号）、段前段后 0 pt；一、二、三四级标题分别用黑体、楷体_GB2312、仿宋_GB2312，均为 16 pt（三号）。以上是项目默认值，不替代单位模板；字体实际显示取决于客户端。默认样式与显式东亚字体（含受控编辑修改 `font_east_asia` 时）同步写入 `w:hint="eastAsia"`，确保中文双引号 `“”` 与所在段落保持相同字体格式；模板默认语言标记同步设置东亚语言为 `zh-CN`；创建含中文内容的文档时，可见正文、标题、列表、表格、页眉页脚及签名块中的成对英文双引号 `"` 会自动规范化为中文双引号 `“”`（自动跳过纯非 CJK 文档、JSON 键值、XML/CLI 属性、英寸数字标记、转义 `\"`、空 `""` 与未闭合引号，不自动转换单引号 `'`；实际渲染效果仍取决于阅读器客户端）。

`profile` 可选 `official-basic`、`business-report`、`academic`、`presentation-material`。省略时不改变已有默认公文行为。Profile 仅是排版预设，不表示公文标准认证；明确 `theme` 可覆盖 Profile 主题。

`styles` 接受 `body`、`title`、`subtitle`、`heading1`–`heading4`、`table_body`、`table_header`。每项为部分格式对象；普通段落和标题还可使用 `format`，块级 `align` 单独覆盖对齐。

新建接受无章节的正文稿。已有或拟定的章节标题用 `heading` 和实际层级表达，标题样式可以局部调整。生成后回读核对已声明的主标题、副标题、各级章节和正文角色，并检验章节的大纲级别。

覆盖顺序：主题默认值 → Profile → 对应 `styles` → 块 `format` → 块级对齐及分页开关 → run 字符字段。同层固定和倍数行距互斥；跨层切换时替换原模式。首行字符、首行磅值、悬挂缩进同理。缺省字段继承，`null`、未知键、非有限数、布尔冒充数字均不接受。

| 格式字段 | 范围 |
| --- | --- |
| `font_east_asia`、`font_latin` | 非空单行字体名，最多 64 字符；只记录名称，不安装字体 |
| `size_pt`、`bold`、`color` | 字号 1–200 pt；布尔加粗；六位 RGB |
| `align` | `left`、`center`、`right`、`justify` |
| `first_line_chars` | 0–20 字；0 清除首行字符缩进 |
| `left_indent_pt`、`right_indent_pt`、`first_line_indent_pt`、`hanging_indent_pt` | 0–400 pt |
| `line_spacing_pt` / `line_spacing_multiple` | 1–400 pt 固定行距 / 0.5–10 倍 |
| `space_before_pt`、`space_after_pt` | 0–400 pt |
| `keep_with_next`、`keep_together`、`widow_control`、`page_break_before` | 布尔值；保留显式分页意图 |

`runs` 支持 `font_east_asia`、`font_latin` 分别覆盖中西文字体；旧 `font` 同时指定两者，专用字段优先。`bold`、`italic`、`underline` 可用 `false` 取消。制表位继续使用块级 `tab_stops`，不是 `format` 字段。

```json
{"profile":"academic","styles":{"body":{"font_east_asia":"宋体","size_pt":12}},"blocks":[{"type":"paragraph","text":"正文","format":{"line_spacing_multiple":1.5},"align":"justify"}]}
```

## 页面参数

首节 `page` 与 `section_break` 支持 `width_mm`、`height_mm`、`margin_mm`、`margin_top_mm`、`margin_bottom_mm`、`margin_left_mm`、`margin_right_mm`。保留原有 `margins_cm`，不要混淆单位；同一侧同时用 cm 和 mm 时须一致，否则报错。单边设置优先于统一边距，显式用户设置优先于 Profile。尺寸和边距必须保留正的页面可用空间；`orientation` 调整宽高方向。

```json
{"page":{"width_mm":210,"height_mm":297,"margin_mm":20,"margin_top_mm":25.4},"blocks":[{"type":"paragraph","text":"自定义页面"}]}
```

角色格式写入原生 `styles.xml`，段落引用 BodyText、Title、Subtitle、Heading1–9、TableBody、TableHeader；这些角色基于 Normal。主题、Profile 与 `styles` 写入角色，块和 run 显式覆盖才使用直接格式，因此修改角色样式可传播到没有对应局部覆盖的内容。不提供任意自定义继承图；列表、图片说明、页眉页脚等仍沿用各自格式。实际字体替换、目录更新、断页和视觉排版须在阅读器验证。已有文档改字体时仍使用 `edit` 定点修改，不把读取内容重新 `create` 为替代品。
