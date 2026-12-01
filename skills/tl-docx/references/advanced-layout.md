# 多级编号、表格与分节版式

在默认任务目录运行 `<skill-root>/scripts/tl_docx.py` 的 `create`，仅用于新建 `.docx`，不是现有文档的编辑协议。已有文件按 `<skill-root>/references/edit-copy.md` 判断是否支持，不以重建替代受控编辑。普通段落、字段与分节参数见 `<skill-root>/references/writing.md`。下列设置产生 Word 原生标记；实际编号显示、分页和字段值在阅读器中核对。

## 多级编号

顶层 `heading_numbering` 为 `none`、`chinese` 或 `decimal`，只作用于 1–4 级标题。标题文字无需手工再加编号。普通列表使用单独的编号实例。`list_id` 指定续号实例，`level` 从 0 到 8，首次必须从 0 开始，后续不能跳过父层级。一个实例内保持 `ordered` 一致。省略 `list_id` 时各块继续独立编号。只在 `ordered:true` 的显式 `list_id` 第一个 0 级块设置 `start`（整数 1 至 2147483647）。后续同 ID 续号，不再传 `start`；新 ID 可独立起号。非默认起号写入原生 `w:startOverride`，不写入段落文字。

`read` 的 `numbering.label` 支持重建 1–99 的 `chineseCounting`，包括 `heading_numbering:chinese` 中的一、（一）级标题和混用十进制的下级标题。超出该范围保留诊断，不推测实际标签。

```json
{"heading_numbering":"chinese","blocks":[{"type":"heading","level":1,"text":"工作计划"},{"type":"list","list_id":"事项","ordered":true,"items":["第一项"]},{"type":"paragraph","text":"补充说明"},{"type":"list","list_id":"事项","level":1,"ordered":true,"items":["子项"]}]}
```

## 复杂表格

- `header_rows` 指定连续前置表头行，`repeat_header` 控制跨页重复。`caption` 在表上方增加题注并设置与下段同页。
- 未显式给列宽时按内容估算：短编号收窄，尽量给整段金额、日期留足宽度，余量优先给长名称和备注；页面过窄可能仍换行，含图单元格默认等分。可显式传 `column_sizing: equal` 等分，或用 `widths_mm`／`col_widths_cm` 固定。`header_rows` 与旧 `header` 同传时须一致。合并覆盖格使用 `null`，可用 `merges` 或单元格对象 `row_span`、`col_span`，不要跨越表头与数据行。
- 项目交接类表格可按单表给较长的首列和末列表头留宽。下面 46+26+26+54=152 mm，适配 152.12 mm 版心并留 0.12 mm。按实际版心和内容调整，本表列宽不应用于其他表格。

```json
{
  "type": "table",
  "header_rows": 1,
  "widths_mm": [46, 26, 26, 54],
  "rows": [
    ["项目交接单编号", "责任部门", "交接状态", "备注及后续办理安排"],
    ["001", "综合组", "待签收", "请于本周五前送达材料并反馈接收情况，后续由经办部门统一汇总。"]
  ]
}
```

- 若需让表格后的下一个标题增加 8 pt 段前距，可在该标题块设置 `format: {"space_before_pt": 8}`；省略时保留主题默认间距。
- 公文主题的纵向窄版心中，至少七列、含长单元格、未固定列宽、未要求等分且没有图片或合并的表格，未显式指定字号的表头/表体可分别采用 10.5–12 pt 及较紧的默认行距。保留角色和单表的显式字号、行距，正文与其他表格样式不变；七列以上的按内容列宽估算为正负号数值（含百分比、pp、bp）额外预留空间，不改写值，不保证所有客户端都不换行。需固定公文字号时显式设置表内角色或单表字号。
- 顶层 `table_format` 以及单表 `format` 接受 `preset`（`grid`、`three_line`、`zebra`）、`column_sizing`（`equal`、`content`）、`repeat_header`、`allow_row_split`、`align`、`vertical_align`、填色、留白、边框等。单表覆盖顶层。边框 `borders` 支持 `top/left/bottom/right/insideH/insideV`，每边可设 `style`、`width_pt`、`color`。
- 单元格可使用 `{"text":"说明","image":{"path":"现成图片.png","width_mm":15,"height_mm":10,"alt":"示意图"}}`。图片在原单元格段落内，按任务相对路径读取，并核对尺寸。规则未合并表可逐格设置四边 `borders`，共享边冲突时报错。合并表可用表级边框。

```json
{"type":"table","caption":"指标对照","header_rows":2,"widths_mm":[50,60],"format":{"preset":"three_line","borders":{"top":{"width_pt":1.5}}},"rows":[[{"text":"汇总","col_span":2},null],["指标","数值"],["示例","1"]]}
```

单表 `body_format`、`header_format` 使用 `<skill-root>/references/typography.md` 的格式字段，分别覆盖全局 `styles.table_body`、`styles.table_header`。表头行范围由 `header_rows` 或 `header` 确定，合并格只处理一次；显式 `false` 取消粗体，行距跨层覆盖时替换原模式。

## 首页、奇偶页和分节页码

顶层 `odd_even_headers:true` 开启奇偶变体。首节和 `section_break` 可设 `different_first_page`，以及 `headers`、`footers` 对象的 `default`、`first`、`even`，值为文字、run 数组或显式空值 `null`。`first` 要求开启不同首页，`even` 要求文档已开启奇偶变体。`default` 可继续使用原 `header` 或 `footer` 字段。

`page_numbers:true` 使用原生 PAGE 字段。`first_page_numbers:true` 要求启用不同首页。`page_number_start` 或旧 `page_start` 用于显式重启，`page_number_format` 支持 `decimal`、`upperRoman`、`lowerRoman`、`upperLetter`、`lowerLetter`。新节可覆盖或清空页眉页脚，未重置页码起始值时继续编号。目录与页码需要阅读器更新字段。
