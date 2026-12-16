# Worksheet extraction with opaque charts and note drawings

维护资源说明：文中 `docs/maintenance/et/` 与 `skills/et/scripts/test/` 均以宿主确认的仓库根目录为基准，仅供源码维护，不随运行包分发；运行任务不读取或执行。没有仓库时跳过维护资料，不按 Skill 安装目录拼接。

Follow the path and first-operation rules (`<skill-root>/SKILL.md#执行环境约束与首步自检`)
before using this reference; internal resources and task data have different path bases.

当前内容/证据区分：常用 CLI 默认 `et_content_page_v1` 有界内容页；显式 `--all-content` 返回完整 `et_content_v1` 内容投影。本参考涉及的原工作簿 schema、样式、绘图及二进制证据，使用 `--profile full` 获取；省略不表示不存在。Python API、独立审计入口与公开 read/metadata 协议仍默认完整提取，安全、缓存、partial 和覆盖规则不变。

## Contents

- Policy
- Chart retention
- Limits and evidence
- Note fragments

Run the skill self-check first. Confirm the task-relative input is readable.
This route reads only and needs no write probe unless saving stdout to a report.
Use Python 3.10+ with the declared dependencies and replace `<skill-root>` with the
directory of the actual SKILL.md read by the harness.

## Explicit policy

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/read_et.py\" Schedule.ett --profile full")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/wps_biff8.py\" Schedule.ett")
```

The tolerant reader always retains supported chart bytes as bounded opaque evidence;
there is no chart policy switch any more. `--chart-policy` and `--compatibility` are
accepted as deprecated no-ops and recorded as issues. `--chart-policy reject` no longer
discards charts, and strict/legacy modes no longer exist. Retention applies to BIFF8
reads, never to writing, conversion or recalculation, and no chart bytes are decoded,
rendered or executed. Nothing is retried with a different policy after a failure.

## What is retained and checked

The reader recognizes bounded OfficeArt frames, Obj records and embedded BIFF8 chart
substreams. Failed optional drawing/member/ID/Begin-End validation produces issues
and retains bounded opaque bytes; it does not discard already read worksheet values.
The outer BIFF record framing, encryption and container safety limits still apply.

`drawing_payload_isolated` covers a malformed inner shape only when a validated drawing group,
one retained drawing record, a complete outer container and the following value or EOF
boundary establish ownership. Fragment errors, ambiguous object chains and invalid outer
lengths retain their value risk. `drawing_metadata_preserved` records verified opaque metadata.
Neither action establishes visual fidelity or clears independent cell omissions.

`uninterpreted_metadata` retains accepted raw payloads with offsets and IDs within its
budget. `embedded_charts` describes framed chart spans, hashes and validation issues;
`charts_decoded=false` means no chart semantics, rendering or caches were evaluated.

Chart SERIESDATA may legally contain Number, BoolErr, Blank and Label after SIIndex
(MS-XLS 2.1.7.20.1). Those records stay inside the chart, never becoming worksheet
values. Worksheet-only records (including RK/MulRK/MulBlank), or value records outside
a recognized SERIESDATA sequence, are bounded recovery points even with unbalanced
Begin/End. A malformed chart EOF is consumed as the chart terminator so later worksheet
cells remain readable. Ambiguous/missing chart or worksheet boundaries mark
`omissions_affect_cell_values=true`; a missing EOF after chart series data may still
leave worksheet-looking values opaque because their ownership cannot be established.
This is recovery with explicit uncertainty, not a guarantee to reconstruct damaged files.

Macro/link records remain opaque and are never executed or followed. Standalone chart
sheets, arbitrary drawing semantics and full chart decoding remain outside the subset.
No office application, third-party package or network access is needed at runtime.

## Limits and evidence

At most 128 chart reports are kept. Each chart scan is bounded by 4096 records;
Begin/End validation is bounded at depth 32. Drawing validation uses 4096 records and
depth 16; malformed/oversized optional structures are opaque with issues. Raw payloads
share the BIFF metadata limits (8 MiB / 65536 entries), and omitted evidence is reported.
Input, stream, record and JSON hard limits remain unchanged. Unknown object semantics
remain unverified; retention does not certify their effect on cell values.

The original Schedule.ett now yields 343 worksheet cells, one merge and 12
unverified formula caches. Its 125 chart records (1530 bytes) are retained exactly;
the chart bytes and source worksheet record counts were independently cross-checked.
See real-file validation (`docs/maintenance/et/et-real-validation.md`) and sample hashes (`docs/maintenance/et/et-real-samples.json`).
`native_et_ett_parsed` and `wps_compatibility_verified` remain false.

## Fragmented note drawings (data only)

The default data/opaque route also retains one complete DgContainer split across
MsoDrawing records, with note objects interleaved. Each fragment must end exactly
at a real zero-length ClientData or ClientTextbox leaf in an SpContainer. A bounded
recursive Escher walk checks the joined parent/child lengths and every physical
split. Marker-looking bytes inside an opaque property cannot substitute for a leaf.
Only the immediately required Obj, TxO and Continue records may intervene; no scan
past cells or unknown records is attempted.

Each ClientData requires an exact 52-byte note Obj (FtCmo/FtNts/FtEnd), without macro
or link-formula subrecords. Each ClientTextbox requires a fixed 18-byte TxO without
a linked formula, exact declared Unicode text units and formatting-run byte count.
The group must then have one adjacent Note per unique object ID and cell location.
Author lengths are bounded; an omitted unused terminal byte, observed in the real
template, is recorded as `unused_terminal_byte_present=false` rather than invented.
Other author trailing bytes, missing links and out-of-grid coordinates fail the specialized note-chain check; the reader then retains bounded opaque records with issues.

All source payloads remain in `uninterpreted_metadata`. `note_drawings` reports the
joined drawing SHA-256, fragment/object/record counts and `semantics_validated=false`.
Unknown OfficeArt atoms or recursively framed containers in this verified chain are
listed in `unknown_officeart_records`. Their semantics remain unknown. Status stays
partial while stored cell coverage is preserved for these bounded extensions. The linked records,
marker positions, bounds and budgets must still pass their existing checks.
`note_drawing_retained_opaque` records that note drawings stay as bounded raw evidence;
decoded comment text and author are returned separately in `sheets[].comments` and are
never applied to cell values. Runs, shape properties and layout are still not interpreted
or rendered.
No formula, macro, link, property or external content is executed or followed.

Each group has at most 128 notes, 4096 Escher records and depth 16, sharing the
bounded raw metadata budget. General mixed chart/note drawings,
arbitrary fragment positions, continued drawing bytes and other object types are
retained as bounded opaque evidence with issues; they are never executed. The
tolerant policy applies to every public entry.

In Start-up Expenses, the first 194-byte fragment at offset 15324 declares a
1056-byte DgContainer. Its 16 fragments join exactly; eight note chains account for
56 BIFF records. The independent source comparison verifies all those payloads
plus two data-validation records and 162 saved values (24 numeric formula caches).
This does not certify comment contents, shape semantics or rendering.

Maintenance sources: MS-XLS MsoDrawing
(`https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/1b0b0ea3-5e1d-41ce-8e79-e27f1041331e`),
OfficeArtClientTextbox (`https://learn.microsoft.com/en-gb/openspecs/office_file_formats/ms-xls/c240a79a-7bd2-4879-a03c-9720855f7022`),
TxO (`https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/638c08e6-2942-4783-b71b-144ccf758fc7`),
Obj (`https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/dd34df60-8250-40a9-83a3-911476a31ea7`),
FtNts (`https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/b0991167-6b90-4e6f-910b-8c153a7e0f87`),
NoteSh (`https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/3a610bb3-9d35-435f-92ef-cdbc42974404`).

## 默认 OOXML 图表内容（2026-11-16）

`read_et.py` / `et_cli.py run` 默认 content 会读取工作表中实际引用的绘图/图表，输出标题、轴标题、系列名、分类和数值缓存；仅保存字符串和点索引，不执行公式、不取外部数据、不从表格重新推算。隐藏图表对象和孤立图表部件不输出；工作表隐藏状态保留，不能把结果当客户端可见性或布局认证。

缓存缺失、稀疏点或异常索引保留明确状态及诊断，不补零。数值缓存保持保存字符串和可用格式码；日期序列/百分比等须结合格式及工作簿 date_system 解释，不把保存数当已渲染标签。共同 XML/ZIP 安全限制不放宽，图表共享最多256个、100000点、100000个系列/标签/缓存等内容记录、2Mi文字预算，安全/资源超限拒绝，普通图表XML损坏可返回单元格及partial。

BIFF图表只保留“未提取语义”的缺口与数量，不冒充可读图表；完整原始二进制仍在 --profile full。独立图表表、chartEx、多级分类、图片内文字、不支持的绘图文字和图表版式未覆盖。默认图表是保存内容子集，不宣称完整图表格式支持。程序full协议不变；摘要/单元格分页不附图表，须普通内容读取获取。

### 图形中的业务说明

普通内容读取遍历工作表明确引用的 DrawingML 图形和组内图形，提取 `xdr:sp/txBody` 保存文字，保留段落、换行及制表符。组内对象使用所属容器的起始锚点。隐藏或公式链接的形状、动态域不作为普通说明读取。每本最多检查 4,096 个带文本体的图形，总计保留 1,048,576 字符，每框最多 32,767 字符。读取不完整时保留诊断。无图片 OCR、外链取数或公式执行。程序 full 路径不额外遍历 DrawingML。
