# 多源计划契约与模板填报交付

在默认任务目录 `./` 执行。输入使用任务内相对路径。输出 XLSX 和按需交付的审计 JSON 均只传裸文件名，写入任务根目录。计划 JSON 经 stdin 提交，拒绝重复键、未知字段与非有限数值。

## 目录

- 入口命令与 ET 完整 JSON 交接
- 计划结构
- 来源与指标
- 目标与派生计算
- 跨来源去重与缺报汇总
- 交付验收与临时辅助文件

## 入口命令与 ET 完整 JSON 交接

直接使用 ET 原件的计划会自动核验元数据缺口。外层可省略 `--accept-metadata-partial`，显式传入仅作确认，不会改写来源的 `accept_partial`，也不能放行缺失或截断。

同单位、首行表头、单键多期合计使用主入口 et_sum_fill_v1 示例。每个来源指定 path、sheet、range、key、measure、column、period，key 和 measure 是来源列，column 是模板列。target 的 key 为模板键列，范围必须包含表头。可在各文件配置 sha256 锁定用户核实的输入；省略时按本次执行快照校验，跨命令不锁定。decimals 默认为 2。模板有键但某期完全没有该键时默认拒绝；明确要求无记录保留空白可在简化计划顶层指定 missing_target=keep_blank，仅跳过已为空的目标格。每期自动按重复编号合计，展开后复用下述计划检查、试算和交付。多键、不同单位、派生计算用完整计划。

- **只读发现与试算**：使用 `"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/xlsx_cli.py" run workflow <inspect|names|plan>`：
  - `inspect`：输入 `{"files":[{"path":"当期.xlsx"},{"path":"上期_et.json"},{"path":"模板.xlsx"}]}`，返回有界结构预览（UTF-8 stdout ≤32 KiB）与源 `sha256`；
  - `names`：输入 `{"path":"来源.xlsx","limit":32}`，按 `sha256` 与 `next_offset` 续读全部表名；
  - `plan`：在内存试算计划，校验键值、公式重算与非目标保护，不写盘。
- **正式填报交付**：使用 `"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/run_xlsx_task.py"`，必须外层指定 `--ai-notice-cell "工作表" "可见空格"`（固定模板结构时首选）或 `--ai-notice`：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" --ai-notice-cell \"报表\" F1 --apply-plan \"填报结果.xlsx\" <<'JSON'\n{ ... table_workflow_plan_v1 ... }\nJSON\n")
```

仅交付工作簿时省略 `--audit`。需要逐格审计留痕时在同一命令加 `--audit "填报核验.json"`，将两份文件一起交付。

- 配对安装时对每个 ET 来源显式加 `"et_transfer":true`，inspect、plan、apply 都使用同一原件及其摘要，禁止分页视图。模板必须是原生工作簿。独立模式仍支持完整只读 JSON（16 MiB）；未声明直接交接时不直接解析 ET。

### 多源工作流的 ET 文件交接示例

单个 ET 原件按唯一编号直接回填或补齐表头模板时，使用 `<skill-root>/references/et-and-tabular.md` 的 `--from-et-edit`，跳过以下中间文件步骤。

假设来源“数据”表 A 列编号、B 列金额，模板“台账”表 A 列编号、C 列待填，D1 已核实为空且可放声明。以下用脚本名简写，执行时按两方入口补齐各自的解释器、隔离参数和脚本路径。每步单独执行并检查回执。

1. 读取双方入口，完成双方自检。多源按编号合计用 repeated_keys=aggregate。每个 ET 来源保留自己的 path、sha256、et_transfer、范围、单位及期间。
2. 用 `xlsx_cli.py run workflow inspect`，stdin 提交 `{"files":[{"path":"来源.et","et_transfer":true},{"path":"模板.xlsx"}]}`。取这两个文件各自的摘要，核对真实表名、范围、单位及期间。需要补看模板时用 `xlsx_cli.py run read 模板.xlsx --sheet 台账 --range A1:D4`。
3. 用 `xlsx_cli.py run workflow plan`，stdin 直接提交下方对象，外层不加 plan 字段。替换摘要和业务参数，逐项核对试算结果。仅在编号唯一时用此示例，若要覆盖已有金额还须得到用户授权并将 overwrite 改成 replace_values。

```json
{
  "schema_version":"table_workflow_plan_v1",
  "sources":{"src":{"path":"来源.et","et_transfer":true,"sha256":"原件摘要","sheet":"数据","range":"A1:B4","header_rows":"1","keys":["A"],"unit":"元","period":"本期","repeated_keys":"reject"}},
  "metrics":[{"id":"amt","source":"src","operation":"sum","measure":"B","basis":"按编号取唯一金额"}],
  "target":{"path":"模板.xlsx","sha256":"模板摘要","sheet":"台账","range":"A1:D4","header_rows":"1","keys":["A"],"overwrite":"blank_only",
            "columns":[{"column":"C","metric":"amt","unit":"元","period":"本期","decimals":2}]}
}
```

4. 确认应填 3 行时，用 `run_xlsx_task.py --ai-notice-cell 台账 D1 --min-data-rows 3 --apply-plan 结果.xlsx`，stdin 原样重复已通过的计划。核对 3 个目标值、归档与清理状态。
5. 直接读取原件不产生来源 JSON，无需手动清理。归档失败保留主件，只恢复归档。

## 计划结构

`inspect` 得到实际 SHA-256 后填入每个 `path` 对应 `sha256`。目标的每一行都必须有完整唯一键，空白尾行、小计和重复表头必须缩小范围或明确 `exclude_rows`。

```json
{
  "schema_version": "table_workflow_plan_v1",
  "sources": {
    "current": {
      "path": "当期.xlsx", "sha256": "替换为inspect返回值", "sheet": "数据", "range": "A1:C100",
      "header_rows": "1", "keys": [{"path":["机构"]}], "unit": "元", "period": "2026-10",
      "repeated_keys": "aggregate", "filters": [{"column":"C","op":"eq","value":"2026-10"}]
    },
    "prior": {
      "path": "上期_et.json", "sha256": "替换为inspect返回值", "sheet": "数据", "range": "A1:B100",
      "header_rows": "1", "keys": ["A"], "unit": "元", "period": "2026-09", "repeated_keys": "aggregate"
    }
  },
  "metrics": [
    {"id":"current","source":"current","operation":"sum","measure":{"path":["金额"]},"basis":"十月机构明细合计"},
    {"id":"prior","source":"prior","operation":"sum","measure":"B","basis":"九月机构明细合计"}
  ],
  "derived": [
    {"id":"change","formula":"A1-B1","bindings":{"A1":"current","B1":"prior"},
     "unit":"元","period":"2026-10/09","basis":"十月余额减九月余额"}
  ],
  "target": {
    "path":"目标.xlsx","sha256":"替换为inspect返回值","sheet":"报表","range":"A1:C3",
    "header_rows":"1","keys":[{"path":["机构"]}],
    "columns":[
      {"column":{"path":["余额"]},"metric":"current","unit":"元","period":"2026-10","decimals":2},
      {"column":{"path":["增量"]},"metric":"change","unit":"元","period":"2026-10/09","decimals":2}
    ]
  }
}
```

## 来源与指标

- `sources` 为 1..16 个具名区域；每个必填 `path`、`sha256`、`sheet`、`range`、`header_rows`、`keys`、`unit`、`period`、`repeated_keys`。最多 16 个源文件，模板另计；同文件多个区域共享不可变快照；`calculate` 区域独立重算，不污染 `cached` 区域。
- `header_rows` 用物理行号字符串 `1` 或 `2:3`；完整合并表头须落在范围内。`keys` 为 1..8 个相同顺序的列选择器：列字母、`col:B` 或 `{"path":["金额","余额"]}`。
- `repeated_keys` 为 `reject` 或 `aggregate`。可选 `exclude_rows` 为表头后的物理行号数组。`filters` 以 AND 组合，支持 `eq`/`ne`、`gt`/`ge`/`lt`/`le` 和 `startswith`。排序值用 JSON 数值或合法 `YYYY-MM-DD`，分别匹配数值格或严格日期文本及日期格。例如用 `ge "2026-11-01"` 和 `le "2026-11-30"` 包含月初月末。前缀值须为非空字符串，按原始大小写和空格匹配文本，如 `startswith "2026-11"`。
- `formulas` 可选 `reject`（默认）、`cached`、`calculate`（仅原生 XLSX/XLSM；ET JSON 不支持 `calculate`）。`unit`/`period` 必填但仅为声明。
- 来源完整且计数吻合、未截断、仅有已确认的元数据缺口时自动接受，显式 accept_partial=false 仍拒绝。旧结果或其他声明值完整的 partial 需业务确认后显式 accept_partial=true。未知风险不得认定完整。缺表、截断和遗漏记录不允许绕过。
- 顶层 `lookups`/`checks`、来源 `period_check` 及特殊值策略见 `<skill-root>/references/quality-and-lookups.md`。
- `metrics` 为 1..64 个指标，必填 `id`、`source`、`operation`（`sum`/`count`/`min`/`max`/`mean`）、`basis`。`missing` 默认 `reject`，可选 `omit` / `blank`；`missing_target` 默认 `reject`，可选 `blank`。可选 `scale` 为正十进制倍率（改变倍率须填 `unit`）。

## 目标与派生计算

- `target` 必填 `path`、`sha256`、`sheet`、`range`、`header_rows`、`keys`、`columns`；仅 `.xlsx`。可选 `exclude_rows`、`overwrite`（`blank_only` 默认或 `replace_values`）。模板与来源不能是同一文件（含别名/硬链接）。
- `columns` 为 1..64 项，必填 `column`、`metric`、`unit`、`period`、`decimals`（0..12，写入时 `ROUND_HALF_UP`）。可选 `number_format`（1..256 字符）仅变更该列已写入格的数字格式，保留原字体/填充/边框，在 `openpyxl==3.0.7` 下经过原生样式验证。空位置继承无冲突的行列默认样式。
- `derived` 为 0..64 项，必填 `id`、`formula`、`bindings`（1..16 个大写第 1 行地址到早前指标名）、`unit`、`period`、`basis`；可选 `missing=blank`。模板公式在内存填值后全簿重算，任一不支持/错误/循环或未刷新图表/透视/外链缓存均拒绝输出。

## 跨来源去重与缺报汇总

- 跨来源去重时在顶层声明 `unions` 数组，最多 16 组。每项必填 `id`、`sources`、`deduplicate_by`、`group_by`、`basis`。每组可引用 2..16 个原始或中间来源，列路径、单位、期间与日期系统须一致，单组 ≤10,000 行 / 200,000 格。去重键相同且内容冲突时报错并指出两处位置。

```json
{"unions":[{"id":"projects","sources":["first","second"],
  "deduplicate_by":["A","B"],"group_by":["D"],"basis":"按项目和期间去重，再按机构汇总"}]}
```

- `unions` 与 `lookups` 按引用依赖执行。先去重再关联时，把 lookup 的 `left` 设为 `projects`，把指标 `source` 设为 lookup 的 ID。先关联再合并时，在 union 的 `sources` 引用列结构一致的 lookup ID。原始来源和中间表的 ID 须全局唯一，lookup 的 `right` 只接收原始维表，未知引用与循环依赖会拒绝。审计保留 union 的逐行来源、lookup 的左右行映射以及指标的分组成员。关联字段示例见 `<skill-root>/references/quality-and-lookups.md#维表补列`。
- 缺报汇总可在同一来源上声明 `facts` 与 `nonblank`（加 `ne null` 过滤），金额 `missing: omit`，再用 `derived` 计算 `all_rows - valid_rows`。`operation="count"` 统计行数，必须省略 `measure`，缺报配方也省略 `unit`，默认使用 `rows`。存在真实缺报时试算与填报均为 `partial`（退出 3）。

## 交付验收与临时辅助文件

发布时仅统计目标映射格，`write_count` 包含空值，另核对 `content_summary.nonempty_writes` 和 `populated_target_rows`。全部空值默认停止，覆盖旧值为空还需明确授权 `--allow-clear`。零匹配不能据此改用空模板绕过缺口。

- `run_xlsx_task.py --apply-plan OUTPUT.xlsx` 必须搭配 `--ai-notice-cell` 或 `--ai-notice`。`--ai-notice-cell` 指向的单元格不能是模板表头、键、公式格、隐藏格或本次指标写入格。
- 来源通过接受策略且值覆盖完整、诊断未截断并仅包含可识别的非单元格元数据缺口时，保留 `status=partial` 与来源告警；内容、归档和清理均核验成功后，`accepted_metadata_only`、`business_complete` 与 `delivery_complete` 为 true，退出 0。其他缺口仍按原 partial 和退出码处理，归档或清理失败不得视为完整交付。
- 省略 `--audit` 时照常校验、重算和回读工作簿。`audit_written=false`，`final_deliverables` 仅列 XLSX。传入 `--audit AUDIT.json` 时，审计文件写盘并回读后返回 `audit_written=true`，两份文件均列入交付清单。
- 一次性按回执 `final_deliverables` 归档并写入当前 `questionId` 台账。全部核验且 `same_turn_edit_ready=true` 时，可用原回执摘要和 `--continue-edit "填报结果.xlsx" "<sha256>"` 同轮续改。
- 独立交接用 `et_cli.py run 来源.et --profile full --output-temp 来源.json`，inspect、plan 中使用 JSON 路径和摘要，不加 et_transfer。最后一次消费时给 --apply-plan 加 `--cleanup-manifest 清单名`（每份分别指定）。若中止或未清理，使用原 ET 入口 `run --cleanup 清单名` 并核对结果。不得认领普通 --output 或附件。

原件范围核验仅用于 `et_transfer=true` 的受信任配对调用。声明区域中未核实的值仍阻断通用计划。简式汇总限定首行表头及明确物理键列、指标列时，可排除无关列缺口。显式 `accept_partial=false` 维持拒绝。回执区分区域核验和纯元数据提示。
