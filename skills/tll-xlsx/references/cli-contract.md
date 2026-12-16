# TLL-XLSX CLI 能力协议契约（v2）

正式写入默认严格交付。业务成功但交付未完成退出 4，保留主文件，不重跑生成。错误、计算不完整和部分完成仍分别检查退出 1、2、3 和回执。核对 `delivery_complete`、`archive_verified` 和 `cleanup_complete`，批量还需逐项核对。按 `recovery_action` 处理，冲突保留双方并停止，宿主配置缺失等恢复后仅用原摘要补归档。禁止原样重复执行。仅旧版非 ET 运行器调用可显式指定 `--legacy-exit` 保留原退出码及精简字段。

能力字段 `sort_rows=1` 表示受控文件入口支持已有 XLSX 按列排序。`native_rows=1` 支持在原表副本中筛选、去重及删除指定行。`format_preservation=1` 表示正式编辑发布前检查原件格式，检查失败停止发布。命令和限制见 `<skill-root>/references/write-and-edit.md#已有-xlsx-整行排序`。该能力由运行器提供，不增加会话操作。

## 目录

- 入口与操作
- 仅元数据与批量类型值
- 公开工作簿快照
- 版本与兼容策略
- 报文编码
- 维护验证
- BIFF5/7 原提取结果兼容

## 入口与操作

可选 `--expected-data-rows N` 逐表核对表头以下的实际非空行数（含合计，映射填报仅计写入行）。续改清空原有完整业务行需要明确授权并同时传 --allow-clear 和 --allow-empty-data。正式编辑对原本为空的格子写空字符串时保持真正空白。失败保留前一版主文件与归档。


先按主入口完成环境自检。`business_content_guard=1` 表示正式 publish 支持可选 `content_policy` 对象，字段为 require_data、header_rows、min_data_rows、expected_data_rows、allow_empty_data、allow_clear，语义同运行器。能力查询使用 `xlsx_cli.py capabilities`，也兼容 `xlsx_cli.py run capabilities`，两个入口均接受相同的 `--interface-version`。标准业务命令与公开能力协议共用 `<skill-root>/scripts/xlsx_cli.py`，底层直接复用本技能的解析、分析与公式计算实现，不维护第二套逻辑。生产环境使用本技能预置解释器并保留 `-I -B`（不加 `-S`）：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" capabilities")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read 输入.xlsx")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run edit 模板.xlsx 修改.json 结果.xlsx --ai-notice")
```

`capabilities` 输出普通 JSON，包含 `protocol`、`interface_version`、`skill`（当前安装包名）、`operations`、`extraction_schemas` 与资源限制。成功退出 0，环境自检用 `run check`。`run` 转发参数至标准主 CLI（`stdlib_xlsx.py`）。创建、编辑、重算和模板填报写入原生工作簿须先通过声明参数检查。`call` 从 stdin 读取单行协议请求并输出单行响应，`ok=true` 退出 0、`ok=false` 退出 1。`serve` 在单进程内处理多轮请求；单次业务错误返回 `ok=false` 而不中断会话，EOF 退出 0、帧损坏退出 1。调用方不得并发乱序复用同一会话；`patch`/`calculate`/`publish` 抛错后对应句柄立即失效，禁止继续发布可能部分变更的对象。

标准 CLI 的原生工作簿写命令须指定 `--ai-notice` 或 `--ai-notice-cell 工作表 单元格`。Skill 最终文件使用 `run_xlsx_task.py` 的声明选项发布。确需无声明的中间工作簿时，可调用 `<skill-root>/scripts/stdlib_xlsx.py` 的底层命令。它们只作用于命令最终保存的 XLSX/XLSM，CSV/TSV、协议内存对象和中间构建不写入声明。固定声明位置、可见性、空格拒绝及重复处理规则见 `<skill-root>/references/write-and-edit.md`。

标准 CLI 的 `run workflow <inspect|names|plan|apply>` 直接复用进程内算法完成多源结构预览、名称续读与计划试算；单表 ET 直接填报核对 `from_et_edit=1`，使用 `run_xlsx_task.py --from-et-edit`，映射见 `<skill-root>/references/et-and-tabular.md`。扩展标记 et_report=1、from_compute=1、workflow_et_transfer=1 分别表示支持同簿多表和公式、计算分组交付、workflow 直接读 ET。复杂模板填报交付走 `run_xlsx_task.py --apply-plan`。

标准 CLI 的 `run check-layout 输入.xlsx --sheet 表名` 通过 stdin 接收版式期望，并返回只读结构核验结果。它使用标准命令的输入边界，不开启会话、不改变协议版本。详见 `<skill-root>/references/appearance-and-formats.md#定向版式核验`。

标准 CLI 的 `run create 规格.json 结果.xlsx --appearance 外观.json --ai-notice` 可接收 `default` 或 `readable` 预设。需要在默认布局中指定标题或表头行时，见 `<skill-root>/references/appearance-and-formats.md#默认布局的标题与表头`。

标准 CLI 的 `run edit 模板.xlsx 修改.json 结果.xlsx --preserve-caches --ai-notice` 只编辑普通格，保留公式和已有缓存。`status=edited`、`calculation_status=not_run` 表示已编辑且未重算。协议会话仍通过独立的 `patch`、`calculate` 和 `publish` 控制阶段。详见 `<skill-root>/references/write-and-edit.md#编辑既有工作簿与共享公式边界`。

标准 CLI 的创建、编辑与计算示例：`run create 规格.json 结果.xlsx --ai-notice`、`run edit 模板.xlsx 修改.json 结果.xlsx --ai-notice`、`run calculate 模板.xlsx 结果.xlsx --ai-notice`。需要保留原工作表结构时，将 `--ai-notice` 替换为 `--ai-notice-cell 工作表 单元格`。模型交付修改稿统一用受控运行器。程序协议新建或编辑后调用 `publish` 必须显式选择声明位置，发布后自动尝试归档。

`run read` 的整次 stdout 最多 32 KiB，包括 JSON 转义、诊断、游标和换行。`--max-output-bytes` 可收紧至 512 字节，超过 32768 的请求会被拒绝。普通内容与 `--legacy-view` 的 CLI 字符预算都默认 32768。普通内容按 `next_arguments` 续读，`--legacy-view` 沿用原选项和 `next_cursor`。程序协议帧使用本页另列的协议预算。读取与分片见 `<skill-root>/references/bounded-reading.md`。

| operation | parameters | result / 副作用 |
| --- | --- | --- |
| open | raw:bytes, source:str | 仅原生 XLSX/XLSM 快照；返回不透明 handle 及公开快照 |
| open_metadata | raw:bytes, source:str | 完整安全校验但不构造/传输 cells 与 merges 快照，返回 `workbook_metadata_v1` 与可用 handle |
| extract | raw:bytes | 仅完整原始 ET 类型化提取 JSON，保持 16 MiB/schema/覆盖门禁；拒绝分析结果与分页预览 |
| create | spec:dict | 复用创建规格；仅内存快照，不自动落盘或归档 |
| release | handle:int | 释放句柄；结束进程释放全部内存句柄 |
| region | handle,sheet,range,options? | 类型化区域 tuple `(columns, headers, rows, metadata)`；`formulas` 默认 `reject` |
| target_headers | handle,sheet,bounds,header_rows | 返回重建表头 schema；拒绝表头/键读取中的公式或错误 |
| resolve_column | selector,columns,schema | 解析明确列 ID，歧义即拒绝 |
| address_many | refs:list | 最多 10000 个地址（可为空），按序返回坐标 tuple 列表；任一无效地址整批失败 |
| address / column_name | ref / number | 单格地址坐标 tuple / 列字母名称 |
| typed_values | cells:list | 最多 10000 个 cell 字典（可为空），按序复用 `typed_value`，保留重复项、Decimal 与类型 |
| typed_value | cell | `(kind, value)`，严格区分文本、数值、空白、布尔与 ISO 日期文字 |
| validate_query | query,columns,schema | 校验筛选/汇总配置 tuple，保持原规则 |
| select_rows | rows,excluded:list,filters | 一次批量筛选并保留物理行号 |
| evaluate_many | formula,sheet,bindings:list | 最多 10000 组显式绑定批量求值；保序返回，失败不发布 |
| matches | row,filters | 显式已校验过滤条件的布尔匹配结果 |
| index_rows | side:{rows,indices},nulls | 构建键索引、物理行键及空键/重复键诊断 |
| summarize | table,query | 分组统计与勾稽诊断；仅消费 `region` 及受控选择结果 |
| lookup | left,right,config | `(补列表, report)`；仅支持 `one_to_one`/`many_to_one`、唯一维表、类型一致与事实守恒 |
| evaluate | formula,sheet,bindings:{地址:值} | 公式子集的 Decimal/原类型结果；引用必须来自显式绑定 |
| patch | handle,spec | 内存修改并返回新公开快照，不改动源文件 |
| calculate | handle | 返回 `calculation` 及更新后 `view`；须核对 `calculated_subset`、`issues` 与 `retained_not_refreshed` |
| verify | original,candidate,writes:{(sheet,ref):expected},number_formats? | 独立核验目标值、非目标格、样式、公式及未改 ZIP 成员。可选 `number_formats` 为已声明的目标格到 Excel 格式串的映射，仅放行匹配该格式的目标变更，保留其他样式。通过返回 `true`。 |
| publish | handle,output；默认另传 ai_notice 或 ai_notice_cell，可选 protected_inputs | 独占写出新副本并回读核验。默认新建、编辑均自动归档 |
| delivery | output,protected_inputs:list,expected_sha256:str | 对最终文件执行归档，返回 `delivery`。在归档复制前和发布暂存副本前按原始发布摘要核对字节 |

## 仅元数据与批量类型值

`open_metadata` 与 `open` 接收相同 `raw`/`source` 并执行完整 ZIP/XML 安全校验与会话预算（单文件 64 MiB、会话累计 256 MiB），但不序列化全量 `cells`/`merges`，返回 `schema_version="workbook_metadata_v1"`、`handle`、`sheet_names`、`native`、`source_status`、`source_issues`、`source_coverage` 与 `input_schema`。返回的句柄可直接供 `region`、`target_headers` 等能力消费，用毕须调用 `release`。`typed_values` 仅做批量类型转换，不重算公式、不替消费方豁免缓存检查。

## 公开工作簿快照

`handle` 仅为当前进程内的不透明整数（最多 64 个活跃句柄、最多 200,000 次请求）。公开快照仅暴露 `cells`（按表和地址映射 `value`/`type`/`formula`/`cache_status`）、`merges`、`native` 与源诊断。`verify` 只核对内存对象，不保存文件。

- 默认 v3 对新建工作簿（含 ET 数据生成的报表）、任何经过 `patch` 的原生工作簿，或经 `open` / `open_metadata` 打开后执行 `calculate` 的工作簿，`publish` 必须传 `"ai_notice":true` 或 `"ai_notice_cell":["清单","D1"]`，可用 `protected_inputs` 列出附加受保护输入。只能输出新副本，不能同名覆盖。失败的修改或计算不得发布。
- 编辑发布示例（解码后的参数）为 `{"handle":0,"output":"修订.xlsx","ai_notice_cell":["清单","D1"]}`。成功归档返回 `archive_status=success`、`archive_verified=true`、`delivery_required=false`。归档失败保留主文件、原摘要及 `archive_diagnostics`，`delivery_required=true`。协议 `ok=true` 只表示调用已返回结果。归档已核验时不重复调用 `delivery`。
- 仅为兼容旧调用方，显式启动 `serve --interface-version 2` 后，未编辑工作簿仅传 `handle` 和 `output` 的两阶段发布返回 `archive_status=not_attempted` 和 `delivery_required=true`。待归档或恢复后补归档时，用 `delivery` 将原发布回执的实际文件名和 `sha256` 通过 `output` 和 `expected_sha256` 传入，并传受保护原件列表 `protected_inputs`。摘要为 64 位小写十六进制，内容不符时按 `archive_digest_mismatch` 处理。归档使用调用时宿主提供的当前配置，可在新的 `call` 中执行。

## 版本与兼容策略

编辑调用方须先检查 `edit_publish_auto_delivery=true` 和 `edit_publish_requires_notice=true`。旧调用仅传 `handle` 和 `output` 发布修改稿会在写入前被拒绝，需在新会话按上文指定声明位置。旧提供方未声明这两项能力时，使用受控运行器。底层 `Workbook.save()` 拒绝修改后的对象，程序调用方改用 `publish_edit(..., ai_notice=True)` 或指定 `ai_notice_cell`，并核对返回的交付回执。

新建调用方检查 `publish_auto_delivery=true`、`publish_requires_notice=true`。默认发布不接受缺失声明或未知参数。归档核验通过后 `delivery_required=false`，归档和清理均通过才有 `delivery_complete=true`，业务状态另查。程序直接创建时推荐 `publish_delivery(..., ai_notice=True)`。新建对象的 `save` 使用显式声明时自动归档，仍返回摘要，须读取 `delivery_receipt`。存在宿主配置变量时拒绝无声明保存。无宿主且无声明的裸保存仅供离线构建测试输入。

能力接口默认版本为 `interface_version=3`，支持版本 2 和 3，声明 `delivery_filename_only=true`，传输协议标识为 `psl_capabilities_v1`（`<skill-root>/scripts/xlsx_cli_protocol.py` 与关联技能保持字节级一致）。`publish` 与 `delivery` 的 `output` 仅接收任务根目录裸文件名。调用方须先核对 `delivery_expected_sha256=true`，再传原发布回执的 `sha256`。新提供方通过 `delivery_requires_publication_sha256=true` 声明摘要必填，旧调用缺少摘要时会收到协议拒绝。

仅当 `capabilities.verify_number_formats=true` 时，调用方才可先用 `patch` 在明确授权的目标格设置 `number_format`，再用 `verify` 核对同一组选定格式。默认验证继续保护目标样式。

## 报文编码

每行一个完整 UTF-8 JSON 报文（单帧上限 128 MiB，嵌套上限 64 层，拒绝重复键、浮点字面量与 `NaN`/`Infinity`）。无损类型编码：字符串、整数、布尔、`null`、`list` 保持原 JSON 类型；`Decimal` 编码为 `{"$decimal":"0.10"}`；`bytes` 编码为严格 base64 `{"$bytes":"AP8="}`；`tuple` 编码为 `{"$tuple":[...]}`；`dict` 统一编码为 `{"$map":[[键,值],...]}`。例如 `address` 能力的实际单行请求报文为：

```json
{"$map":[["protocol","psl_capabilities_v1"],["id",1],["operation","address"],["parameters",{"$map":[["ref","A1"]]}]]}
```

成功响应逻辑结构为 `{"protocol":"psl_capabilities_v1","id":1,"ok":true,"result":...}`；失败响应为 `ok=false` 且附带结构化 `error`。stdout 仅含协议报文，诊断走 stderr。

## 维护验证

维护资源说明：文中 `skills/tll-xlsx/scripts/test/` 以宿主确认的仓库根目录为基准，仅供源码维护，不随运行包分发；常规任务不读取或执行。没有仓库时跳过维护资料，不按 Skill 安装目录拼接。

仓库维护时从确认的仓库根目录运行 `skills/tll-xlsx/scripts/test/` 下的单元测试套件，并在无相邻技能的只读复制目录中复验独立运行。

## BIFF5/7 原提取结果兼容

`extract` 除支持 `ooxml_spreadsheet_readonly_v1` 与 `biff8_readonly_v1` 外，显式支持 `biff5_readonly_v1`（在 `capabilities` 的 `extraction_schemas` 中声明），按 16384 行 × 256 列网格边界校验。源 `partial` 默认拒绝计算；仅当 `accept_partial` 满足既有白名单覆盖完整性且无值遗漏时才继续并保留 `partial` 审计。分页视图（`tl_xlsx_content_page_v1` / `et_content_page_v1`）不可作为 `extract` 输入。
