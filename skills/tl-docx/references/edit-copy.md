# 修改副本

replace_cell_text、replace_cell_run_text 的 text 及 insert_row 的 cells/rows 支持识别单层字符串包装。整格为 `{"text":"已完成"}` 或 `{'text': '已完成'}` 形式的字符串时只写入“已完成”。普通正文和带前后说明的示例不变。需要原样展示时将该值写成 `{"literal_text":"{'text': '已完成'}"}`。清空请直接传空字符串。

## 先定位，再编辑

表格专用视图将所有物理行纳入分页。小表从 rows 取值，大表还要按 table_index 收集 table_row 并跟随 next_arguments。单元格的 supported_operations 仅推荐安全的整格候选。索引、expected_text 和实际结构仍由编辑器核验。

先读取目标段落及其 run 细节，再把读取结果用于编辑请求。已知目标原句、段号未知时，短文直接使用下例。长文先用 `--headings` 确认相关章节，再按实际标题缩小读取范围。只有掌握有效段号才添加 `--paragraph-range`。读取范围从 1 开始，编辑索引 `paragraph_index`、`run_index` 从 0 开始。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" read \"原报告.docx\" --details")
```

在返回记录中核对目标标题和段落文字。若响应有 `has_more=true`，按 `next_arguments` 续读后再选记录；不要用不完整的片段或相邻的同文段落定位。`edit_locator.paragraph_index` 与 `edit_locator.expected_text` 提供段落索引和精确段落原文；选定的 `runs[]` 项提供 `run_index` 与精确 run `text`，分别填入操作的 `paragraph_index`、`expected_text`、`run_index`、`expected_run_text`。不得改写预期文本、从展示文字推断 run，或增加读取结果中没有的定位字段。`--details` 提供这些字段；`--full` 是独立的原始记录视图，不会附加 `edit_locator` 或 `runs`。

用户指定输出名时，按示例同时传输入名、指定输出名及 `--exact-name`。只有用户没有要求另一个名字时才可省略输出名。续改刚发布的文件，从最新回执取 `output` 和 `sha256`，把摘要作为 `--expected-input-sha256` 传入。将读取值代入 `edit` 的 `operations` 后再提交。`text` 只填所选 run 的新文字。先把所有保留和替换的 run 按原顺序拼起来，核对空格、单位和标点。有明确整段目标时，在最后一次修改本段的 `replace_run_text` 加 `expected_paragraph_after`，填用户要求的完整成稿段落。例如旧 run 为 `['(     ', '年度', ')']`，目标 `（2026 年度）`，保留中间 `年度`，首 run 改为 `（2026 `，末 run 改为 `）`。末步的 `expected_text` 使用第一步后的中间段落，`expected_paragraph_after` 用完整目标。下例仅示意字段关系。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" edit \"原报告.docx\" \"续办通知.docx\" --exact-name --ai-notice <<'JSON'\n{\"operations\":[{\"type\":\"replace_run_text\",\"paragraph_index\":5,\"expected_text\":\"第六段原文\",\"run_index\":0,\"expected_run_text\":\"第六段原文\",\"text\":\"替换文字\",\"expected_paragraph_after\":\"替换文字\"},{\"type\":\"add_comment\",\"paragraph_index\":5,\"expected_text\":\"替换文字\",\"run_index\":0,\"expected_run_text\":\"替换文字\",\"text\":\"请核对这处修改。\",\"author\":\"复核人\"}]}\nJSON\n")
```

`add_comment` 在此批次中创建经典正文批注，第二步以第一步的替换结果重新核对 `expected_text` 和 `expected_run_text`。写入后用实际 `output` 替换下例的文件名，确认格式、批注文字与定位：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" comments \"修订版.docx\" <<'JSON'\n{\"action\":\"list\"}\nJSON\n")
```

确认返回 `mode=classic` 且列出的批注与目标一致。现代线程批注的新增、回复、解决状态或独立操作按 `<skill-root>/references/comments.md` 处理。

`replace_run_text`、`format_run` 和 `tracked_replace_run` 使用上述段落/run 定位及两项精确预期文本；文字替换传单行 `text`，格式操作传 `format`，修订替换另传 `author` 和 UTC `date`。单元格或页眉页脚 run 操作还须按下表传入 `edit_locator` 提供的相应表格索引或 `part`，并遵循各自限制。`edit_locator.scope` 仅供判断定位范围，不是 `edit` 操作字段。若目标不是普通正文段落，先确认读取记录对应的实际部件和操作类型，再按下表提交。

`operations` 按顺序应用，索引从零开始，按每步当时的位置核对。未另述时段落和表格索引取正文直属元素，run 索引取段落直属 run。正文、run 或批注等预期文字不匹配时返回安全字段 `operation_index`（从 1 开始）、已知的 `operation_type` 和 `failed_field`，不回显原文或预期文本。若编辑结果与 `expected_paragraph_after` 不符，返回 `edit_result_mismatch`、退出 1。任一失败均停止发布和归档，整批不产生副本，可从原件纠正规格后重试。

| 操作 | 定位和允许的修改 |
| --- | --- |
| `format_run` | `paragraph_index`、`expected_text`、`run_index`、`expected_run_text`。`format` 可选 `font_east_asia`、`font_latin`（兼容别名 `font_ascii`，两者同传须一致）、`size_pt`、`bold`、`italic`、`underline`、`color`，仅改所列属性。 |
| `replace_run_text` | 同上定位，传单行新 `text`（不含换行符，换行请用 `insert_paragraph`）。目标 run 须为普通文本。可选 `expected_paragraph_after` 核验本步之后的段落全文。 |
| `tracked_replace_run` | 与 `format_run` 相同定位，另传新 `text`、`author`、UTC `date`（`YYYY-MM-DDTHH:MM:SSZ`）。生成删除/插入修订并保留字体和段落格式；限正文纯文本单 run，目标段已有修订、字段、范围锚点时拒绝。不接受/拒绝既有修订，不创建移动或格式修订。 |
| `merge_runs` | `paragraph_index`、`expected_text`、`start_run` 及至少两个 `expected_runs` 文本。只合并连续、显式格式及属性相同的纯文本 run，保留原文字节点与空白；有字段、书签、批注范围、修订或分节的段落拒绝，不能跨不同格式合并。 |
| `insert_paragraph` | `paragraph_index`、`expected_text`、`text`，可选 `style` 和 `position`（`before`、`after`）；省略 `style` 时继承锚点段落的 `w:pPr`（剔除分节、`pageBreakBefore`、编号 `numPr` 与修订）及首 run 的 `w:rPr`；若锚点为标题或列表项，回退到正文样式（`Body Text`）且不继承标题字符格式。 |
| `replace_cell_text` | `table_index`、`row_index`、物理 `cell_index`、`expected_text`、`text`。目标为未合并的单段单 run 单元格。 |
| `format_cell_run`、`replace_cell_run_text` | `table_index`、`row_index`、物理 `cell_index`，再用该单元格内的 `paragraph_index`、`run_index`、段落 `expected_text` 和 `expected_run_text` 定位。前者传与 `format_run` 相同的 `format`，后者传新 `text`；支持未合并单元格的多个普通段落和多个普通 run；合并原点另须传下述 `expected_merge`，只改所选 run。 |
| `format_story_run`、`replace_story_run_text` | 实际 `part`，以及该部件直属 `paragraph_index`、`run_index`、段落 `expected_text` 和 `expected_run_text`。前者传 `format`，后者传新 `text`。仅支持下述单节、明确引用的现存纯文本默认页眉/页脚，必须作为独立批次提交。 |
| `insert_row`、`delete_row` | `table_index`、`row_index`、`expected_rows`、目标行文本数组 `expected_text`。插入另需 `position` 和 `cells` 或 `rows`（二选一）；可选 `header_rows` 声明零基表头行。批量行按数组顺序插入并克隆同一数据行模板。删除仍限未合并表格。 |
| `fill_table_by_key` | 按完整计算结果中的业务键定位正文顶层表格行，并把指定指标填入唯一匹配的表头列。要求完整表头路径、结果文件名与 SHA-256。 |
| `replace_image` | 包内 `part`、原图二进制的 `expected_sha256` 和新图相对 `path`。保留媒体类型和现有布局，`allow_shared=true` 才能替换被多处引用的图片。 |
| `add_comment` | 段落和 run 同 `format_run` 定位，加 `text`、`author`，可选 `initials`。 |
| `update_comment`、`delete_comment` | `comment_id`、`expected_text`，更新再传 `text`。限简单经典批注，涉及更新或删除时单独提交新增批注。 |

`format_run` 每步使用独立差异守卫：先核对源正文 XML 与组件加载结果，再以本步编辑前快照核对整个正文树；序列化后的正文还须等于已验收快照。只允许指定 run 的对应属性变化，以及必要的新建 `w:rPr` / 属性节点。解析后既存节点的顺序、文本、空白、命名空间绑定、未请求属性、其他 run、段落、表格、字段、锚点和分节均须保持；重复的目标属性或其他超范围变化使整个批次在发布前失败。混合批次逐步保护 `format_run`，其他操作仍按各自边界执行，不宣称它们获得同等差异守卫。

字体只改指定通道，移除该通道 theme 引用，保留其他字体通道。显式 RGB 同时清除 `themeColor`、`themeTint`、`themeShade`，保留其他属性；下划线只改 `val`，保留颜色等属性。字号须为 `1..400` 范围内的 0.5 磅步进值，普通字号 `w:sz` 与已存在的复杂文字字号 `w:szCs` 写入相同的半磅整数，不新增原本没有的 `szCs`；非 0.5 步进小数拒绝。守卫验证 XML 结构和属性，不承诺修改部件的 XML 字节、格式化缩进、声明或属性排列不变，也不代替完整 OOXML schema 或阅读器视觉验收。

表格 run 编辑只定位正文直属表格的物理行/单元格，不把合并后的视觉列当物理索引。目标单元格须仅含普通段落和文本 run，允许空段、空 run、制表符与普通换行；默认拒绝合并；始终拒绝嵌套表格、内容控件、字段、超链接、范围锚点和修订，以及目标行/表格的修订属性。不重建整格，不增删段落，不扩大旧 `replace_cell_text` 和行增删的单段单 run 限制。`format_cell_run` 复用独立属性差异守卫；`replace_cell_run_text` 独立核对新文字对应的文本/制表/换行节点序列，保留 run 属性、原 `rPr` 与其余整棵正文树。两者均核对源树加载与最终序列化读回；文字替换可以重建目标 run 的文字载荷及必要 `xml:space`，不承诺原文字节点拆分不变。不将表格定位用于其他部件。

## 按业务键填充表格

先用 `<skill-root>/scripts/tl_docx.py` 的 `read` 子命令配合 `--tables-only --table-index N` 检查正文顶层表格；`table_index`、物理行和单元格索引均从 0 开始，并与编辑器一致。`header_rows` 是按顺序列出的零基物理表头行；列路径按这些行的非空文字组成，例如 `['本期', '收入']`。`row_key_columns` 将结果中的键字段映射到唯一表头路径，也可用直接字符串表示单层表头。`fixed_key_values` 可为其余键字段提供固定值。

自动填报会拒绝标记为待复核或不允许交接的统计结果，包括业务键或必填字段缺失。旧结果也核对已有的业务质量和核对状态。请修正来源后重新计算，保留文件指纹校验。

`fill_table_by_key` 输入 `tabular_compute_result_v1` 完整结果：`status` 必须为 `ok`，`key_fields` 给出键字段顺序，`by_key` 用紧凑 JSON 数组键索引记录，每个记录在 `values` 中按指标提供 `raw` 和 `display`。表格键按 DOCX 原文字符串精确匹配，不转换数字、不去空格；固定值保留其 JSON 类型。表格键与结果键必须一一对应，拒绝重复键、缺失/多余键、重复或不存在的表头路径、缺少指标、复杂内容、数据区合并和合并续格。选定的指标值若显式为 `null`，写为空单元格；指标字段缺失仍拒绝。目标单元格写成一个普通段落和文本 run，保留原首段 `pPr` 和首 run `rPr`，其他段落和文字 run 会被目标单元格替换。独立差异守卫仅允许这些目标格的文字载荷改变。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" edit \"模板.docx\" \"已填报.docx\" --exact-name --ai-notice <<'JSON'\n{\"operations\":[{\"type\":\"fill_table_by_key\",\"table_index\":0,\"header_rows\":[0,1],\"row_key_columns\":{\"unit\":[\"编号\"]},\"fixed_key_values\":{\"year\":\"2026\"},\"columns\":[{\"header\":[\"本期\",\"收入\"],\"metric\":\"revenue\",\"use\":\"display\"}],\"result_file\":\"calculation.json\",\"expected_result_sha256\":\"<64位小写SHA-256>\"}]}\nJSON\n")
```

`result_file` 只能是任务目录 `./` 顶层的裸文件名。读取前核对普通单链接文件身份和 SHA-256；处理文件大小及 JSON 结构均有上限。编辑成功后仍由正常 `edit` 路径验证、写入 `--ai-notice`、发布、归档并清理。写入回执与归档按本文档前述流程核验。

## 插入模板行

单行继续使用现有 `cells`。一次插入多行时改用 `rows` 数组，必须与 `cells` 二选一；每行宽度和文字都在修改前核对，所有行克隆同一未合并数据模板，并按数组顺序插在锚点前或后。每个操作的 `expected_rows` 指该步开始时的当前行数。

普通未合并表格可省略 `header_rows`。要在存在合并表头的表格中插入，须提供连续的零基表头前缀，例如 `header_rows: [0,1]`；没有 Word 重复表头标记时必须显式提供，有标记时若同时提供须包含每个已标记行。合并单元格必须完全位于所选表头，不能延伸到数据行；插入模板仍须是未合并数据行。行删除保持原有未合并表格限制。


合并原点编辑必须显式加 `expected_merge`，例如 `{"grid_column":1,"colspan":2,"rowspan":2}`：`grid_column` 是零基视觉网格起列，`colspan`、`rowspan` 是预期完整矩形跨度；三项必须为整数，不接受布尔值，且实际至少一项跨度大于 1。原 `row_index`、`cell_index` 仍指物理 XML 行/格，不是视觉列；不自动把续格映射回原点。只支持有明确 `tblGrid`、每行完整覆盖同一网格的标准 `gridSpan` 横向原点、`vMerge restart` 竖向原点及两者组合；纵向链必须逐行同列同宽，所有续格必须为简单空段，不能有隐藏文字、字段或编号。缺少或错误的几何声明、续格目标、旧式 `hMerge`、缺格/行偏移、网格歧义、宽度不一致、孤立续格或相关修订均拒绝。先完整证明物理拓扑，再由独立差异守卫复核原点和跨度；合并属性、续格及其他非目标节点保持不变。不传 `expected_merge` 时保留此前合并格拒绝行为；旧整格替换和行增删仍不支持合并格。此能力不增删、重组或修复合并，不保证非规范来源文档或阅读器视觉结果。

页眉页脚 run 编辑仅限单节文档：正文末尾必须有唯一、无修订的 `sectPr`，目标必须是已有 header/footer 类型部件，并由本节唯一 `default` 引用明确指向，关系入边和实际引用都唯一。按真实 `part` 定位，不猜 `header1.xml`，不自动创建、解除链接或改变继承；拒绝多节、共享、继承、孤立部件、外部关系、重复/歧义引用以及 `first`/`even` 目标。所选整个部件须仅含普通文本段落/run；含 PAGE 等字段、图片、表格、超链接、范围锚点或修订均拒绝，不改字段指令或页码。支持多段、多 run 与逐步预期核对，可在同批次编辑多个明确页眉/页脚或同部件多次，但不能与正文、表格、图片、批注等操作混批。独立差异守卫保护目标之外的整棵部件树，并核对序列化读回；正文、节引用、关系、样式及所有其他部件的解压字节保持。以上是有限纯文本编辑，不是任意页眉页脚编辑或视觉版式保证。
受控编辑支持 DOCX，超出上述边界的复杂单元格、数字签名文档和未支持的对象拒绝修改。线程批注通过 `<skill-root>/references/comments.md` 中的独立入口处理。写回时校验目标部件并逐字节保护其他部件的解压内容。实际页数、行折叠和字体显示由阅读器决定。


从默认任务目录执行。输出参数只接收任务根目录下的裸文件名：`create` 和 `edit` 输出 `.docx`；`replace`、批注写入和 `repack` 保留输入的 `.docx` / `.dotx` 扩展名，不执行类型转换。stdin 是单个 UTF-8 JSON，对象键不得重复，上限 16 MiB。用能够保证原样传输的 JSON 序列化方式提交，不把文档文字拼成命令。示例使用带单引号的 here-document。
有宿主归档路由时，跨轮首次编辑保留原件，后续编辑使用本轮副本；仅用户要求独立文件时另给新名称。无宿主归档信息时，省略输出沿用修订版或批注版命名。主文件已发布而归档失败时，先用原回执摘要补归档，再续改。

创建检查 `status=verified` 与 `result.content_verification.status=verified`，编辑和批注写入检查 `status=edited`。创建的输入内容门禁独立核对文字顺序、表格合并、图片、字段和分节页眉页脚，不代表视觉排版、编号标签或字段重算通过。核对 `publication.published`、`cleanup.cleanup_complete`、`cleanup.manifest_removed` 和实际主文件引用。归档独立核对 `archive_status`，只有 `success` 且非空清单全部 copied/already_archived 才显示“🎉 文件归档成功，请到云空间查看。 ☁️✨”。保留 `archive_message`，按实际结果展示 `archive_user_notice`，不向用户显示内部归档位置或诊断。缺少当前宿主归档信息时保留主文件；需重试时仅处理归档。用户回复按 `<skill-root>/references/delivery.md` 列出纯文本文件名和实际归档状态。模型按回执核验实际主文件。


## 长文档编辑后的定向回读

- 编辑前只记录目标章节/段落、旧值、新值与不能改变的内容或样式。编辑后以回执确认已生成的实际副本为输入，正文文字优先用 `read --section` 或 `read --paragraph-range 12:14 --max-output-bytes 16384` 回读变更及相邻锚点；插入/删除后按成品实际位置重定位，不照搬原索引。编辑的 `paragraph_index` 从 0 开始，读取的段落范围从 1 开始。
- `--paragraph-range` 只覆盖正文直属段落，不验证表格、页眉页脚、图片或字体。表格改动用所在章节核对格值和位置；其他对象用操作对应的核验与回执；如果缺少能验证该对象或样式的证据，说明限制。纯内容回读不能证明视觉版式或未改区域保持一致。
- 检查编辑入口实际提供的差异守卫、发布状态和局部回读；需独立查包时另跑 `validate 修订版.docx`，结构合格不等于原样保留。需要审计未改范围时以该操作的差异证据或结构化核对为准，只返回变更结果、异常和定位，不重复回传全文。明确要求视觉验收时使用可用渲染能力另验。
