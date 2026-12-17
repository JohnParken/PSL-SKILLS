# WPS 文档受控编辑指南

同文档原样复制使用 batch 的 `copy_cell`。例如 `{"operation":"copy_cell","source":{"table_index":0,"row":1,"col":2},"target":{"table_index":0,"row":1,"col":3},"expected_text":"待同步"}`。来源、目标也可直接传各自完整的 `edit_target`。目标原值必填，可放在外层或目标内，两处都有时均须匹配。来源可带原值核对。按编辑前原文快照复制文字，目标保留自身样式处理规则。仅限已确认网格的无合并 RTF 正文表格。禁止自复制、空白来源、重复目标及额外传入 `text`。要保留来源时勿将其列为另一项修改目标。

`update_cell` 也接受嵌套的 `target`，其中必须提供完整零基坐标和 `expected_text`，禁止混用外层坐标。未知字段或冲突定位会拒绝整批写入。

默认读取和完整的 `--tables-only` 视图可为明确网格、无合并的 RTF 正文表格返回 `edit_target`。仅提供不超过 128 字符的完整格，部分读取、截断预览或预算不足时可能省略。按业务键核对源和目标，写入新内容时取目标的 `edit_target` 并追加 `text`，作为 batch 的一项。保留从 0 开始的整数 `table_index`、`row`、`col` 及字符串 `expected_text`。原值不匹配时整批停止，重新读取。原值检查不能区分相同文本的行，也不替代文件摘要校验。缺少提示时按原定向读取流程核对编辑范围。

update_cell 的 text 及 append_blocks 新增表格的 rows 支持识别单层字符串包装。整格为 `{"text":"已完成"}` 或 `{'text': '已完成'}` 形式的字符串时只写入“已完成”。普通正文和带前后说明的示例不变。需要原样展示时将该值写成 `{"literal_text":"{'text': '已完成'}"}`。清空请直接传空字符串。

## 概述

新建或追加表格时，单元格可用字符串或仅含字符串 `text` 的对象。批量编辑 `update_cell.text` 同样支持这两种写法。数组、`null`、嵌套对象或额外字段会被拒绝。合并覆盖格仍须填 `""`。

`<skill-root>/scripts/run_wps_edit.py` 为可读取文档提供明确操作下的内容重排：支持文字替换、段落增删改、表格单元格更新和批量操作。它全文重建RTF，不是保留式或无损编辑，原格式、域、对象及分页不保留，原件受保护。

正式编辑自动核验声明，兼容 `--ai-notice`。声明在每页页脚以五号楷体_GB2312 居中显示。连续编辑本入口可核验的受控 RTF 页脚时，原有页脚文字及 PAGE 域随声明一起保留。其他不能完整读取的相关区域继续按 partial 处理。

## 常用操作与命令

### 1. 定点文字查找替换（Text Replacement）

对同一份 .wps/.rtf 逐次修改时，两处文件名都使用上一步成功回执的实际文件名（精简回执 `output`，详细回执 `publication_target`）。首次从用户指定的文件开始；跨轮交接的原件由入口保留。例如在全篇段落、标题与表格中执行精准文字替换：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_edit.py\" text \"原文档.wps\" \"原文档.wps\" --ai-notice --find \"旧项目组\" --replace \"新综合运营中心\"")
```

### 2. 段落结构修改与追加（Structure Modification）

- **替换指定段落**：对生成的 RTF 型 `.wps`，用 `read_wps.py 输入.wps --paragraph-range 1:20` 先核对 `paragraphs[].index` 和对应原文。编辑序号从 1 起，计入非空标题、称谓、署名和日期，跳过空段、表格单元格及页眉页脚。按确认的序号替换段落内容：
  ```python
  execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_edit.py\" structure \"原文档.wps\" \"原文档.wps\" --ai-notice --replace-paragraph 2 --text \"第二段修改后的全新正文内容。\"")
  ```
- **删除指定段落**：按 1-based 序号移除过时段落：
  ```python
  execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_edit.py\" structure \"原文档.wps\" \"原文档.wps\" --ai-notice --delete-paragraph 3")
  ```
- **末尾追加段落**：
  ```python
  execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_edit.py\" structure \"原文档.wps\" \"原文档.wps\" --ai-notice --text \"补充说明：本通知自发布之日起施行。\"")
  ```

### 3. 表格单元格修改（Table Cell Update）

按表格索引、行号与列号（均为 0-based）更新特定单元格数据：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_edit.py\" table \"原文档.wps\" \"原文档.wps\" --ai-notice --table-index 0 --row 1 --col 2 --text \"已完成\"")
```

### 4. 批量操作（Batch Editing）

通过 JSON 规范一次性执行多个复合修改操作。每项操作为对象，操作名可用 `operation`、`op` 或 `type`。逐格更新的 `row` 和 `col` 使用从 0 开始的坐标，接受整数字符串，省略时为 0。同一批次的显式单元格更新与按键填表按实际目标单元格判重。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_edit.py\" batch \"原文档.wps\" \"原文档.wps\" --ai-notice <<'JSON'\n{\n  \"operations\": [\n    {\"operation\": \"replace_text\", \"find\": \"旧计划\", \"replace\": \"新战略\"},\n    {\"operation\": \"update_cell\", \"table_index\": 0, \"row\": 1, \"col\": 1, \"text\": \"通过\"},\n    {\"operation\": \"append_blocks\", \"blocks\": [{\"type\": \"paragraph\", \"text\": \"附件：推进时间表\"}]}\n  ]\n}\nJSON\n")
```

### 5. 按业务键填充表格（Fill Table by Key）

自动填报会拒绝标记为待复核或不允许交接的统计结果，包括业务键或必填字段缺失。旧结果也核对已有的业务质量和核对状态。请修正来源后重新计算，保留文件指纹校验。批量配置可使用 `type=fill_table_by_key`，按唯一表头路径将计算结果映射到正文顶层表格。先用 `<skill-root>/scripts/read_wps.py` 的 `--tables-only` / `--table-index N` 确认从 0 开始的表格索引、`header_rows` 和精确表头路径。传入的 `header_rows` 必须包含文档显式标记的全部重复表头行。多行表头按从上到下的非空文本组成路径，纵向合并的锚点只计一次，合并范围不得跨入数据区。

**`read_wps.py --tables-only` 与 `run_wps_edit.py` 的 `table_index` 均从 0 开始。默认内容视图的 `"table"` 从 1 开始，禁止直接将该序号传给编辑命令。**

优先通过 stdin 一次提交完整配置，避免在任务目录生成额外的配置 JSON。将文件名、指标、表头与摘要替换为本次实际值。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_edit.py\" batch \"原文档.wps\" \"修订副本.wps\" --ai-notice <<'JSON'\n{\n  \"operations\": [{\n    \"type\": \"fill_table_by_key\",\n    \"table_index\": 0,\n    \"header_rows\": [0, 1],\n    \"row_key_columns\": {\"地区\": [\"地区\"], \"年度\": [\"年度\"]},\n    \"fixed_key_values\": {\"类别\": \"贷款余额\"},\n    \"columns\": [\n      {\"header\": [\"2025\", \"贷款余额\"], \"metric\": \"balance\", \"use\": \"display\"}\n    ],\n    \"result_file\": \"calculation.json\",\n    \"expected_result_sha256\": \"<计算结果文件的64位小写SHA-256>\"\n  }]\n}\nJSON\n")
```

配置过长且宿主无法完整直传时，才使用 `--spec`。本轮新建配置用受控 job 登记并在编辑进程退出后清理，见 `<skill-root>/references/delivery.md`。已有用户配置按输入文件保护。

`row_key_columns` 按结果 `key_fields` 指定由表格单元格提供的键。由 `row_key_columns` 覆盖全部 `key_fields` 时，可直接省略 `fixed_key_values`。其余键必须在 `fixed_key_values` 中指定，且两者合计覆盖结果键字段。固定条件以类型和值精确匹配；条件以外的结果记录不计入覆盖。每个非表头数据行和每条匹配结果必须一一对应。选中的 `columns[].metric` 必须存在；`use` 只能是 `raw` 或 `display`。已声明的空结果（JSON `null`）写为空单元格，缺失 metric 或 raw/display 字段会拒绝整次编辑。

按季度或类别分列回填宽表时，`pivot` 是二维矩阵。请在同一次 `compute` 查询中选 `output.layout="keyed"`，用指标级 `where` 为每个桶生成独立的 `by_key` 指标，再将各列的 `metric` 指向对应指标。

填写前会验证计算文件的 schema、完整状态和 SHA-256，再核对表头唯一性、键与结果的重复/缺失/多余、目标单元格、合并范围及可证实网格。模糊表头、重复或未匹配键、缺失目标、合并单元格、未知网格、MS-DOC 只读分组或结果校验失败都会在候选文件写入前停止。批量操作按配置顺序在内存中执行，可先修改键或表头、再据新值匹配。同一指标的原值与显示值可映射到不同目标列。原件及计算结果文件均受保护。

## 质量与安全性保障

1. **输入解析与解耦**：基于只读引擎完整读取目标文件，避免直接文本正则替换导致的二进制或转义符损坏。
2. **原子写入与回滚**：编辑产物使用 `.tmp_wps_edit_` 前缀临时写入，通过内容校验后发布。本轮同名续改须先核对当前主文件和旧归档，其他已有文件受保护。
3. **回读核验**：发布前完成 `read_bytes` 结构核对及内容账本比较，不保证客户端打开、原版式或视觉分页。

## 发布前内容账本

生成和重排使用 `<skill-root>/scripts/wps_content_validation.py`，在候选回读与发布之间对照规范化文档树的主文字、块顺序、物理单元格和已支持合并标记；不一致保留原目标并失败，不先发布再检查。`content_validation` 回执列出比较范围与未验证项。段落/单元格首尾空白按读取器规则规范化，相邻表格只比较连续物理行，空段落和相邻表格分界另列未验证，不因此无必要拒绝。

这不是原始输入规格到所有排版的完整认证：规范化阶段、样式、附加区域、域新鲜度、非文字换页和客户端布局不在此账本认证范围。partial及显式有损重排仍保留原缺口；账本验证的是已授权重排计划的可读内容，不证明原件未读内容已恢复。

输入继续按内容识别受支持的 RTF、MS-DOC 和 OOXML（包括 `.doc`）；输出只允许 `.wps/.rtf`，不能原格式写回 DOC。CLI 与 execute_edit_task API 均在写入前校验后缀，回执 `output_format=rtf`、`binary_doc=false`。OOXML 输入仅重排正文顺序可核验且结构规则的无合并、无嵌套表格。顺序或几何无法证明时，即使显式允许有损重排也会拒绝发布。partial 输入仍需显式有损授权。

## 部分输入与回执

首次编辑前完成主入口的读取与生成环境自检。默认拒绝partial输入或无法确认表格顺序的重排；用户明确接受损失后才给操作添加 `--allow-lossy-reflow`，输出仍为未占用的新文件。保留已读内容及原issues/diagnostics/omitted_regions/assessment；未知顺序采用正文段落后接表格，不宣称原位置已恢复。对可证实的 RTF 表格网格，重排保留物理列宽、单元格段落对齐、明确的底色、字符加粗/字号、已支持合并和显式表头行。源 RTF 无表头标记时不会为首行增添表头样式。构建器验证被保留的颜色索引在输出调色板中有效。无可靠网格时输出 `reflow_diagnostics`，不推断列宽或合并。副本正文含部分内容重排提示，回执partial=true、losses列损失、退出3；不绕过安全或资源检查。

显式授权有损重排时，先转换从源段落和单元格恢复的控制字符。`U+000B` 和 `U+000C` 转为软换行，`U+0007` 转为制表符，其余 RTF 写入不支持的 C0 控制字符以 `U+FFFC` 标示。该转换保留可见文字的分隔，原分页与未识别标记语义仍有损失。精简及详细回执均在 `source_text_controls_normalized` 中按码位统计本次转换，详细回执另在 `losses` 说明损失。新填入的文字仍执行原有控制字符校验。

创建和编辑默认使用精简回执，`--compact-receipt` 仍可使用。用 `--verbose` 查看完整回执。正常退出 0 时仍检查 partial、issues 和 spec_warnings，并分别核对发布、归档和清理。异常或需要落盘批量配置时读取 `<skill-root>/references/delivery.md`。
