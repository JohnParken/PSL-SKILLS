# 原生创建、图表生成、受控编辑与公式计算契约

用户限定只有指定工作表时，每次写入均使用外层 `--ai-notice-cell 表名 单元格`，选已核实可见、无业务值及公式的空格或已有同句的位置。创建和编辑都不能额外加表。以下 `--ai-notice` 默认页示例仅适用于允许增加声明页的任务。

先遵守 `<skill-root>/SKILL.md#执行环境约束与首步自检`，写文件任务先执行 `xlsx_cli.py run check --write` 确认 `status=ready` 与 `task_write_check=passed`。仅处理原生 XLSX/XLSM；输出参数必须为任务根目录 `./` 下的裸文件名。

Skill 交付的每个最终 XLSX/XLSM 都须通过 `run_xlsx_task.py` 选择声明位置并发布，覆盖重算、模板填报和专项导出。指定 `--ai-notice-cell 工作表 单元格` 时写入可见工作表的预留格，标记单元格不得位于隐藏行列或合并区的非起始格，且必须为空或已有相同声明；公式和其他值会被拒绝。没有已有声明时默认另增可见的 `AI生成声明` 页，追加后不改变既有工作表顺序、业务坐标与打开页（新建工作簿默认打开首个业务工作表，已有模板保留原打开页）。显式可见性核验覆盖 OOXML 工作表状态、行列隐藏标记及零高度/宽度，不推断客户端自定义视图对可见性的影响。受控运行器只将选项传给最终目标保存；中间临时构建不带声明。固定文本 CSV/TSV、协议内存快照和直接专项脚本写出的最终文件不支持此标记。

## 发布前内容校验

新建公式前确认重算子集支持所需函数。`python_decimal_subset` 不支持 `LEN`，需要动态长度公式时应说明限制，不以静态长度替代。

- 已有工作簿默认保留原格式。发布前重新打开候选文件，核对原工作表顺序和可见性、行高列宽、合并、冻结、条件格式规则、主题、样式定义及每个原格的样式。行操作按来源行对应。只有声明的目标样式和数字格式允许改变。无法安全替换富文本或发现意外差异时返回 `format_mismatch`，不发布。核对 `format_preservation.verified`、sheets_checked、cells_checked、inherited_cells。该检查不模拟客户端渲染。
- 普通编辑只提供变更格。新增格优先用原行列默认样式。普通补丁向右新增紧邻一列且连续写入至少两行时，无默认样式的新增格可沿用左格字体、底色、边框和对齐，数字格式默认 General，按业务需要指定 number_format。不推断列宽或复制公式。模板填报以模板样式为准。
- 创建、编辑、续改按目标工作表逐表验收。表头通常为首个多列纯文本行，可有前置单格标题。单值、备注和无表头表格无法只凭内容判定业务用途。明细任务用 `--require-data` 并明确 `--header-rows N` 指定从第一行开始排除的行数，允许 0。可加 `--min-data-rows N`。只交付空模板或保留零命中结果需用户明确要求并加 `--allow-empty-data`，不能同时要求最少明细。
- 不提供的格保持原值。空数组、空补丁不代表更新。null、空字符串或纯空白覆盖已有数据需显式 `--allow-clear`，缺数时不能代替真实数据。若还要求最少行数，清空后仍必须满足。模板回填只统计映射目标格。
- `business_content_verified` 验证候选工作簿和写入约束。公式按表达式计数，重算状态独立核对。回执 `content_summary` 汇总目标表前后行数、非空业务格、目标格总数、非空写入、空值写入、新增、更新和清除数量。数字 0 和布尔 false 都是数据。旧版精简回执及部分计算回执可省略部分字段，详细检查用 `--verbose`。多表总行数不能替代逐表检查。

## 已有 XLSX 整行排序

- 使用 `run_xlsx_task.py --ai-notice --sort 原表.xlsx --output 已排序.xlsx`，stdin 示例 `{"sheet":"明细","range":"A1:E52","header_rows":2,"sort":[{"header":"等级","custom_order":["高","中","低"]},{"column":"C","descending":true,"blanks":"first"}]}`。只接收 XLSX，新名不得占用。继续修改本轮已发布工作稿时，使用 `--continue-edit 文件名 上次发布摘要`，将完整计划放入 `{"sort_rows":计划对象}`，单独提交，声明位置不变。不能同时提交单元格补丁、保留旧缓存或允许清空。
- 用 `--rows 原表.xlsx --output 副本.xlsx` 处理筛选、去重、删行及可选排序，续改用 `{"select_rows":计划对象}`。例 `{"sheet":"明细","range":"A1:D101","filters":[{"column":"B","op":"eq","value":"华东分行"}],"deduplicate":{"columns":["A"],"keep":"first"},"sort":[{"column":"D","descending":true}]}`。按原表物理行号删行可单用 `"delete_rows":[3,8]`。组合时依次按原行号删除、筛选、去重、稳定排序。核对原始明细数、删除数、筛除数、重复移除数和输出行数。缩减行数要求工作簿无公式或定义名称，目标表无自动筛选、合计、尾注或后续行，不输出空结果。拆分按条件逐份从原件生成，其他表及共享资源仍在，不能用于隔离敏感数据。
- 范围最多 20 万格，明细行必须连续且包含每行全部单元格，含格式空格。默认保留第一行，若首行是全宽合并标题，或首行仅一个文本且次行至少两个非空格并均为文本，默认保留两行。header_rows 从范围顶部计数，0 表示无表头。footer_rows 从范围底部计数。另自动排除末尾首个文本为“合计”“总计”“小计”“汇总”等的行。中间小计或整行空白时分块处理。非标准标题、合计、说明及无标签公式汇总需明确排除，先核对首尾数据。
- 1 至 16 个不重复排序键，按数组顺序指定优先级。header 精确匹配最后一行表头的唯一文本，重名改用 column 列字母。默认升序，布尔、数字、ISO 日期文本、普通文本分类型排序，普通文本按 Unicode 顺序，日期序列号按数值。descending=true 反转非空值顺序。blanks 为 first 或 last，默认 last。custom_order 接收 1 至 1024 个不重复非空标量，必须覆盖全部非空值。并列保持原始次序。
- 整行移动单元格、样式和行高，保持列宽及区域外坐标。普通公式在排序前后均须整簿重算成功，排序键可用计算结果。同一行的相对行号随行调整，绝对行号不动。范围外公式保留原引用坐标并重算。相对跨行引用、移动后明细公式值改变、共享或数组公式、无法重算时停止。
- 支持与表头及明细范围一致且未应用条件的普通自动筛选。遇到隐藏或分组明细、明细区合并、超链接、条件格式或数据验证，目标表保护、结构化表、绘图或已应用筛选，以及含图表或透视缓存的工作簿时停止。表内声明格须位于明细行外。
- 发布前按来源行核对值、公式、样式、行属性及其他表内容。核对回执 `content_summary` 中的工作表、范围、排序列 sort_columns、明细条数 output_data_rows 与行号改变的行数 moved_rows。已按要求排列时 moved_rows 可为 0。按主入口核验声明、归档和清理。

## 创建规格与原生可编辑图表

创建前累计全簿图表引用的坐标数，限 100000 点。每个系列分别计入数据与分类范围，稀疏范围的空位计入预算，写入缓存时只保存有值点及其相对索引。

优先调用 `<skill-root>/scripts/run_xlsx_task.py` 并加 `--create 输出.xlsx`，从 stdin 提交含 `sheets` 的工作簿 JSON，按主入口示例逐层换行。完整公式规格示例见 `<skill-root>/assets/calculation_example.json`。需要为底层命令追加 `--values-only` 等参数时，可使用带 `arguments` 和 `configs` 的任务封装；显式的旧式 `script`、`output` 字段仍受原校验。对 `stdlib_xlsx.py` 的创建、编辑和计算任务，`script` 与顶层 `output` 可省略，命令中的输出参数仍须是安全裸文件名。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" --ai-notice <<'JSON'\n{\"script\":\"stdlib_xlsx.py\",\"arguments\":[\"create\",\"@spec\",\"经营周报.xlsx\"],\"output\":\"经营周报.xlsx\",\"configs\":{\"spec\":{\"sheets\":[{\"name\":\"汇总\",\"cells\":{\"A1\":{\"value\":\"项目\"},\"B1\":{\"value\":\"金额\"},\"C1\":{\"value\":\"占比\"},\"A2\":{\"value\":\"零售\"},\"B2\":{\"value\":120.5,\"number_format\":\"#,##0.00\"},\"C2\":{\"formula\":\"=B2/B4\",\"number_format\":\"0.00%\"},\"A3\":{\"value\":\"对公\"},\"B3\":{\"value\":279.5,\"number_format\":\"#,##0.00\"},\"C3\":{\"formula\":\"=B3/B4\",\"number_format\":\"0.00%\"},\"A4\":{\"value\":\"合计\"},\"B4\":{\"formula\":\"=SUM(B2:B3)\",\"number_format\":\"#,##0.00\"},\"C4\":{\"formula\":\"=SUM(C2:C3)\",\"number_format\":\"0.00%\"}},\"charts\":[{\"type\":\"column\",\"title\":\"分条线金额\",\"anchor\":\"E2\",\"data\":\"汇总!B1:B3\",\"categories\":\"汇总!A2:A3\",\"titles_from_data\":true,\"y_title\":\"万元\"}]}]}}}\nJSON\n")
```

一般任务封装可把 `--ai-notice` 放在运行器参数上；stdin JSON 的创建快捷入口同样使用外层选项。为保持模板原工作表结构，改用 `--ai-notice-cell 汇总 Z1`。使用标准 CLI 时，须在 `create`、`edit`、`calculate` 命令末尾追加该选项，例如：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run create 规格.json 中间结果.xlsx --ai-notice")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run edit 模板.xlsx 修改.json 中间结果.xlsx --ai-notice")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run calculate 模板.xlsx 中间结果.xlsx --ai-notice")
```

最终 Skill 文件仍经受控运行器，以保证版本防冲突、归档和清理一致；固定文本 CSV/TSV 导出会在调用写入入口前拒绝与声明选项组合。

- **单元格与批量行语法**：每表可传 `"cells"` 逐格字典，也可直接传 `"rows"` 二维行数组（配合可选 `"start_cell"`，默认 `"A1"`；行内元素为标量时自动按 `"value"` 写入，也可内嵌 `{"formula": ..., "number_format": ...}` 对象）。以 `=` 开头的裸字符串会报错并指出单元格。用 `{"formula":"=..."}` 表示公式。用 `{"value":"=..."}` 时保留文字，创建与编辑回执的 `input_warnings` 提示检查公式字段。每个单元格必须且只能包含 `value` 或 `formula` 之一；可选 `style`（整数样式槽位）与 `number_format`（1..120 字符格式串，如 `"#,##0.00"`、`"0.00%"`、`"yyyy-mm-dd"`）。同时指定 `style` 与 `number_format` 时，克隆对应槽位的字体/填充/边框/对齐并仅替换数字格式 ID，互不冲突。
- **标题与表头**由已有单元格提供。需要指定标题行、表头行或无表头时，见 `<skill-root>/references/appearance-and-formats.md#默认布局的标题与表头`。
- **静态值导出 `--values-only`**：仅 `create` 支持追加 `"--values-only"`，先在内存重算全部公式再将计算值写入无公式静态工作簿；任一公式不受支持即拒绝生成（退出 1），不输出半成品。
- **原生可编辑图表 `sheets[].charts`**：仅 `create` 支持（每表最多 32 张）。支持字段：
  - `type`（必填）：`"bar"`（水平条形）、`"column"`（簇状柱形）、`"line"`（折线）、`"pie"`（饼图）、`"area"`（面积）、`"scatter"`（散点）；
  - `data`（必填）：单表或多列数值数据范围（如 `"B1:B3"` 或 `"汇总!B1:C3"`）；
  - 可选 `categories`（分类轴或 `scatter` X 轴范围，如 `"汇总!A2:A3"`，`scatter` 时必填）、`titles_from_data`（布尔，默认 `true`）、`anchor`（左上锚点单元格，默认 `"E2"`）、`title`、`x_title`、`y_title`。
  - 同行锚点较近的图表默认把图例放在底部；如果左图与下一锚点间预计至少能容纳 240 像素，则收窄左图并预留间隙。保留输入锚点、原有图高和原生图表数据。默认尺寸无法排开时，请分开锚点或改为上下排列；不自动移动已指定的锚点，不保证各客户端测出的宽度完全相同。
  - 生成器在公式子集计算完成后使用 `openpyxl` 挂载原生 DrawingML 图表，并将当前已计算数值与分类文本同步写入 `<c:numCache>`/`<c:strCache>`，使下游只读解析器与预览工具无需启动 Excel 即可读回图表系列数据。

## 编辑既有工作簿与共享公式边界

交付修改稿使用 `run_xlsx_task.py --edit 输入.xlsx --output 修订.xlsx` 并指定声明位置。同轮后续修改按主入口使用 `--continue-edit`。不要直接保存修改后的工作簿、自己拼接归档路径或通过其他库改写交付文件。原生编辑不支持的操作须说明限制。

编辑既有 `.xlsx`/`.xlsm` 使用 `edit` 子命令（XLSM 须保留 `.xlsm` 输出后缀）。首次编辑上传附件或跨轮交接件时保留原件，另选未占用的裸文件名。下例的 `@patch` 只列目标表和需要修改的单元格。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" --ai-notice <<'JSON'\n{\n  \"arguments\": [\"edit\", \"模板.xlsx\", \"@patch\", \"修订件.xlsx\"],\n  \"configs\": {\n    \"patch\": {\n      \"sheets\": [{\n        \"name\": \"汇总\",\n        \"cells\": {\"B2\": {\"value\": 150.25, \"number_format\": \"#,##0.00\"}}\n      }]\n    }\n  }\n}\nJSON\n")
```

- **最小侵入保护**：`edit` 仅允许修改已存在工作表中的指定单元格，不增删工作表、合并区域、批注、图片或宏部件；未修改的 ZIP 成员原样保留字节。省略 `style` 与 `number_format` 时保留目标格原有样式索引；传入 `number_format` 时基于该格原样式派生新数字格式槽位，不破坏原字体、填充与边框。
- **全簿公式重算与缓存告警**：修改普通输入格后，引擎自动重算全工作簿受支持公式并设置打开重算标记；既有图表、透视表和外链缓存不会自动刷新，返回 `retained_not_refreshed` 诊断提示。仅重算不改格可使用 `arguments: ["calculate", "./原表.xlsx", "重算结果.xlsx"]`。
- **保留公式与缓存的局部编辑**：仅更新标题、说明或普通单元格格式时，如需保留其余内容，在 `arguments` 的输出文件名后追加 `--preserve-caches`。该选项仅允许修改普通单元格，修改格式时同时传原值。它保护现有公式和共享、数组或特殊公式占用的范围。保存时沿用原工作簿计算设置、公式和缓存，结果为 `status="edited"`、退出 0、`calculation_status="not_run"`。`retained_unverified_formula_cache_count` 统计保留的已有保存值。缓存保留原有值，依赖改动单元格的公式可能需要后续重算。需要更新公式结果时用普通编辑或显式 `calculate`。
- **共享/数组公式保护与 `--allow-shared-formulas`**：默认拒绝直接编辑含共享、数组或特殊公式的工作表。用户确认只修改普通格时可显式开启此项，保护共享与数组公式主格和从属范围。未求值的特殊公式及因它们而未求值的依赖公式保留已有的保存值。回执用 `retained_unverified_formula_cache_count` 统计这批保存值，回读标为 `unverified`，求值时仍拒绝使用它们。若已写盘且仅有这类未求值问题，返回 `status="partial"`、退出 3 及 `retained_special_formulas_unverified=true`。其他不支持的公式仍清除旧缓存。向用户说明保留的保存值可能过时，需用桌面表格软件刷新。

## 内置公式引擎支持子集与精度

- **字面量与运算符**：十进制数值、双引号文本（`""` 转义引号）、`TRUE`/`FALSE`；括号、一元 `+/-`、算术 `+ - * /`、比较 `= <> < <= > >=`（文本比较大小写不敏感，禁止文本与数值或布尔跨类型比较，不支持 `&` 拼接、`^` 幂运算与 `%` 后缀）。
- **引用语法**：A1 单格与矩形区域（支持 `$` 绝对引用、大小写不敏感表名与单引号表名 `'Sales Data'!A1:B10`）；不支持命名区域求值、结构化表引用 `Table1[Col]`、整列引用 `A:A`、三维跨表引用 `Sheet1:Sheet3!A1` 与外部工作簿引用。
- **函数白名单**：`SUM`、`COUNT`、`COUNTA`、`AVERAGE`、`MIN`、`MAX`、`ABS`、`INT`、`ROUND(num, digits)`（`ROUND_HALF_UP` 四舍五入）、`CEILING(number, significance)`、`IF(cond, true_val, false_val)`（惰性分支求值）、`IFERROR(expr, fallback)`（仅捕获计算错误，循环与不支持错误仍透传）、`AND`/`OR`/`NOT`、`INDEX(range, row[, col])`、`MATCH(val, range1D[, 0])`（仅支持精确匹配 `0`）、`VLOOKUP(val, table, col_idx, FALSE)`（要求显式精确匹配 `FALSE`/`0`）、`SUMIF`、`SUMIFS`、`COUNTIF`、`COUNTIFS`（所有条件区域与求和区域尺寸必须严格一致，最多 127 组条件，支持 `*`/`?` 通配与 `~` 转义，数值条件与文本条件严格区分存储类型）、逗号分隔 `SUMPRODUCT(range1, range2, ...)`（不支持 `A1:A3*B1:B3` 数组乘法写法）。
- **向上取整**：支持 `CEILING(number, significance)`。负数在正步长时向零取整、负步长时远离零取整，正数配负步长报计算错误；数值或步长为零时返回零。取整使用有界的十进制商和余数，超过计算精度限制时报告缺口。已求值的数值缓存使用定点十进制写入，例如 `481900`。
- **十进制精度**：`SUM`/`SUMPRODUCT` 与均值分子在 1000 位有效数字内精确累加；标量算术与除法采用 `Decimal` 28 位有效数字、`ROUND_HALF_EVEN`。所有计算结果均标记 `excel_equivalence_verified=false`，不等同 Excel 二进制浮点计算。

## 退出码、受控运行器与结果核对

| 底层 CLI 退出码 | 业务 `status` | 含义与交付处理 |
|---|---|---|
| `0` | `calculated_subset` | 全部公式在支持子集内完成计算（含 0 公式静态表），可按业务核对后交付 |
| `0` | `edited` | `--preserve-caches` 已完成指定普通格编辑，工作簿公式未重算 |
| `2` | `incomplete` | 存在其他未支持公式且文件已写出，应说明“部分公式未在本地计算”，并核对保留的未验证缓存计数 |
| `3` | `partial` | 普通单元格编辑已写盘，只有保留的特殊公式及受其影响的公式未在本地重算 |
| `1` | `failed` | 公式错误、循环引用、输入损坏、超限或 `--values-only` 含不支持公式；未生成新输出，严禁称生成成功 |

新建工作表默认按一页宽打印（`fitToWidth=1`、`fitToHeight=0`），高度可分页；编辑既有文件不改变打印设置。

`run_xlsx_task.py` 的详细回执包含 `task_status`、`child_execution`、`delivery` 与 `cleanup`。已写入的 `incomplete` 或已保留特殊公式缓存的 `partial` 结果正常清理后仍分别退出 2 或 3，默认精简回执保留 `cleanup_complete` 和缓存诊断。主文件写出后如果清理未完成，核对 `task_status=cleanup_incomplete` 并保留主产物。独立新建遇工作区重名时停止。以回执实际 `output` 回读和交付。

同轮继续修改同一份交付工作簿时，默认用 `run_xlsx_task.py --continue-edit 文件名 上次发布摘要`。文件名取最后一次写入回执的 `output`，摘要取其原始 `sha256`，沿用声明选项并从 stdin 提交补丁。确认 `same_turn_edit_ready=true` 后才续改，归属或摘要不符时暂停。使用通用任务封装时，输入和输出同名，并在 `arguments` 中同时传 `--continue-current` 与 `--expected-input-sha256`。

首次编辑附件或上一轮交接件可用 `run_xlsx_task.py --edit 原件.xlsx --output 修订件.xlsx`，从标准输入提交补丁并选择声明位置。目标须为未占用的裸文件名，冲突时保留原件和已有交付。

原生 create/edit 请求（含旧 JSON 命令）必须显式选择外层声明参数。已有唯一可见声明时，普通模式沿用其位置；显式目标与已有位置不同、已有多份或无法确认可见时拒绝发布。
