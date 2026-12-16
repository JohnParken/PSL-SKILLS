# 电子表格结果与失败契约

当前内容/证据区分：常用 CLI 默认 `et_content_page_v1` 有界内容页；显式 `--all-content` 返回完整 `et_content_v1` 内容投影。本参考涉及的原工作簿 schema、样式、绘图及二进制证据，使用 `--profile full` 获取；省略不表示不存在。Python API、独立审计入口与公开 read/metadata 协议仍默认完整提取，安全、缓存、partial 和覆盖规则不变。

## 目录

- 入口与失败行为
- 结果字段与范围评估
- 消费电子表格 JSON
- 可运行的契约示例

## 入口与失败行为

先完成 环境自检 (`<skill-root>/SKILL.md#执行环境约束与首步自检`)。下表针对统一入口 `<skill-root>/scripts/read_et.py`；低层流解析器与文件入口使用同一内容优先容错策略，旧 strict/legacy 参数仅为 no-op，见 默认容错读取策略 (`<skill-root>/references/biff8-readonly.md#default-tolerant-policy`)。

| 入口 | 正常返回 | 读取失败与异常 |
|---|---|---|
| Python `read_bytes(data, **options)` | 返回结果字典；成功、部分结果及已由格式分支转成字典的失败都会附加 `reading_assessment`。 | 不捕获统一预检或二进制解析抛出的 `ParseError`；未知容器即会抛出，异常有 `status`、`location`。不能假定所有失败都是字典，需捕获异常并检查已返回字典的 `status`。 |
| Python `read(path, **options)` | 读取普通文件后调用 `read_bytes`，返回结果字典。 | 捕获 `ParseError`、`OSError`，返回失败字典及 `reading_assessment`；不保证捕获编程错误或所有 Python 异常。 |
| CLI 默认 JSON | stdout 为一个完整 JSON；ok 退出 0、partial 退出 3。 | 读取失败输出失败 JSON，退出 1；包括分支不适用的策略。未知参数、无效枚举、缺输入等参数解析错误退出 2，stderr 为用法/错误文本，无结果 JSON。 |

读取失败的 `status` 包括 `unsupported`、`encrypted`、`corrupt`、`resource_limit`、`io_error`、`invalid_or_unsupported`。失败正文为 `text=null`、`partial=false`，不交付部分单元格或文字；`invalid_or_unsupported` 不应被调用方擅自归类为必然损坏。参数解析错误不是上述失败字典。

CLI 默认完整输出阶段还有两个例外：电子表格请求 text 时返回 unsupported；JSON 超过输出预算时返回 resource_limit。这两处重新生成的失败字典没有 `reading_assessment`。显式有界视图另用 `wps_read_view_v1`，输出投影失败可为 `output_view_error`/退出1且不带该摘要；其完整契约见有界输出（`<skill-root>/references/bounded-reading.md`）。CLI 参数错误、自检输出也不提供该字段；调用方必须先判断退出码、输出模式和字段是否存在。

## 结果字段与范围评估

电子表格的 `schema_version` 分别为 `biff8_readonly_v1`、`ooxml_spreadsheet_readonly_v1`，字段见 BIFF 输出 (`<skill-root>/references/biff8-readonly.md#headers-and-output`) 和 OOXML 保存值 (`<skill-root>/references/ooxml-spreadsheet.md`)。结果 `status` 为 ok/partial，不提供 strict/legacy 分支；旧参数只产生 `compatibility_option_ignored` 等 issue 并保持 partial。新增 `issues_truncated`、`cell_value_coverage`、`omissions_affect_cell_values` 及 `reading_assessment.cell_values` 区分元数据缺口与公式缓存缺失。BIFF8 另有 `sheet_coverage`/每表 `read_status` 表示声明表是否读出，以及 `output_text_budget` 区分值文字与展示文字预算；OOXML 另有 `text_budget`、单元格 `text_truncated`/`text_encoding` 和 `shared_string_encoding`，保留文字超限或保存文本解码时按这些状态判断覆盖与原始值。`partial` 且值覆盖完整、`omissions_affect_cell_values=false` 且无真实内容/图表缺口时，可继续普通读取与分析，无需向最终用户转贴内部元数据或 BIFF8 子集术语；仅在存在真实缺口、涉及公式缓存或用户询问诊断细节时明确说明。 已知结构化元数据（合并、公式组、条件格式/验证、HLink、Note 等）损坏只应产生 `partial` 与原始证据，不应单独把 `cell_value_coverage` 降为不确定；未知记录、值承载记录跳过、未读声明表或文字截断才影响值覆盖。

`reading_assessment.schema_version` 为 `wps_reading_assessment_v1`，它是附加摘要，不替换单元格或原始 `issues`、`diagnostics`：

- `outcome` 对应原始 `status`；`ok` 的 `completeness=within_declared_scope`，不代表完整格式、页面或生产软件认证。
- `partial` 的 completeness 为 partial；返回失败字典的为 `no_content_delivered`。
- `events` 汇总原有诊断的 code、来源字段和已记录位置；缺失偏移不推测。
- `full_format_verified` 始终 false。原始诊断仍是完整依据，摘要不是隐私或安全认证。

CFB 尾缀不再要求全零：完整扇区前缀通过分配链、目录及声明长度校验后，不足一扇区的尾缀（全零或非零）被忽略并保留 issue，`container_issues` 记录尾缀起点与字节数（`cfb_zero_trailing_padding_ignored` 或等价尾缀诊断）。FAT 宣告分配未具备物理存储扇区时为 `cfb_fat_unbacked_allocation`；流链循环/交叉引用、扇区指针越界或声明长度不符会停止该链并保留可验证前缀和覆盖风险；基础分配表无法安全建立时才返回失败并附原因。FAT 数量为 0 且 DIFAT 未列出可建立分配的扇区时原因码为 `cfb_zero_fat_count`；DIFAT 可核对并通过全部校验时返回 partial 并保留 `cfb_zero_fat_count_recovered`、文件头原值及推导数量。头 CLSID/minor/保留字节等差异记录 issue，不再作为拒绝原因。

## 消费电子表格 JSON

### 选区与整本文件分别核对

- 仅样式索引失效、经校验的绘图扩展等可保留 `partial` 与原始证据。按保存值计算可继续，涉及前导零显示、日期样式、批注或绘图语义需另核对。
- `recovery_summary.actions` 按动作计数，`examples` 最多给出 4 个样例。共享字符串恢复数按保留的条目计，公式缺缓存按遇到的记录计，同一格可能同时发生多种动作。不要把次数相加当成丢失格数。`remaining_value_risk` 表示源保存值仍有风险，`unlocated_risk` 表示风险无法定位到工作表。
- `compute` 的 `field_integrity` 核对完整表头和实际使用列。只有计算整体为 `ok` 才交接本次结果，仍须保留源状态和查询范围。
- BIFF8 / OOXML 出现值缺口时看 `value_integrity`。其中 `workbook_risk=true` 表示仍有无法限定范围的风险，`affected_sheets` 和 `examples` 各最多列 4 项，`located_sheet_count` 是实际定位到的工作表数。例子和诊断可能不全，不能用它们排除风险。
- 读取原件时指定 `--sheet "明细" --range A1:B100`，或用预览、分析、计算入口核对 `range_integrity`。它只说明矩形内保存值是否有已知遗漏，过滤隐藏行或关键词不会缩小判断范围。错误值、缓存时效、合并歧义及业务口径还需分别判断。默认内容页首屏保留缺口概况，续页沿用同一来源。概况预算紧张时优先保留原覆盖标记。
- 解析器独立记录位置，不从诊断样例反推。工作簿最多保存 65,536 段缺口，按表、原因和列分别合并相邻行，支持多列交错，超限后受影响工作表整体标为未核实。共享字符串表中无法完整解释的嵌套文本按实际引用位置判断，未被引用时只保留诊断。缺失坐标或工作表 XML 恢复可能影响整张表，未知 BIFF 记录、无法定位的文字损失等仍保留全局风险。分页不能修复源数据截断。

消费方代码应按 电子表格消费说明 (`<skill-root>/references/spreadsheet-consumption.md`) 标准交接，保留源 partial 与诊断。

## 可运行的契约示例

以下将 API 示例作为完整 stdin 执行；先替换已确认的 Skill 真实目录，并使用任务顶层的实际输入。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B - \"<skill-root>\" <<'PY'\nimport sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(sys.argv[1]) / 'scripts'))\nfrom read_et import read, read_bytes, check_environment\n\n# 环境自检\nassert check_environment() == 0\n\n# 读取示例\nresult = read('sample.et')\nif result['status'] in ('ok', 'partial'):\n    print(f\"提取成功，工作表数量: {len(result.get('sheets', []))}\")\n    if result['status'] == 'partial':\n        print(f\"已知缺口: {len(result.get('issues', []))}\")\nPY\n")
```

### 按业务范围解释恢复结果

先读 `recovery_summary.message`，核对动作计数和样例。统计优先使用各来源的 `calculation_message` 与 `field_integrity`。例如“备注列有缺值，本次合计只使用机构和金额，统计范围已核实”。所需金额缺失时指出表名和坐标，提醒检查原件中的保存结果，禁止把缺值补零。图形文字可能影响口径，独立核对。

`value_integrity.interval_count` 为已记录区间数，`whole_sheet_count` 为整表未核实的表数。`location_limit_reached=true` 时仍保护后续受影响的整张表。样例最多 4 项，真实选择判断读取解析器完整索引。位置预算增加不改变单元格、文件大小或选区上限。

单元格声明行与 XML 所在行冲突时，保留声明坐标的原值，标记两个候选位置。后续无法安全推断的隐式坐标保持未核实。compute 不把争议金额归入任一机构。传统 analyze 保留原始整体状态，另看 `metric_integrity` 核对筛选后各项统计。
