---
name: tl-xlsx
version: "20261128.1819.1084"
description: 基于 openpyxl 与 pandas 读取 XLSX/XLSM、创建含图表报表、修改单元格及处理 CSV/TSV；默认紧凑行分页读取可见内容（保存值、图表、文本框、结构表与名称），支持预览、区域统计与公式审计；不处理 ET、XLS/XLSB，多源填模板交 table-workflow。
dependency:
  python:
    - openpyxl==3.1.5
    - pandas==2.3.3
---

# TL XLSX — openpyxl + pandas 电子表格读写与分析

## 执行环境约束与首步自检

路径占位符说明：`<skill-root>` 是根目录占位符（非 Shell 变量），由宿主实际读取主入口 `SKILL.md` 的真实 `file_path`（相对路径按本次确认基准解析）去掉文件名确定，非参考目录；调用前替换为完整路径并安全引用，嵌入 `execute` 时按外层语法转义。无法定位、映射缺失或执行器无法访问时停止，不按工作目录、环境变量或掩码猜测。

**部署运行与本地测试：** DeepAgents 通过宿主的 `execute(command=完整命令字符串)` 执行业务命令。使用本 Skill 部署方预置的 `"<skill-root>/scripts/.venv/bin/python"`，缺失或不可执行时停止，不自动安装、不回退到 PATH；在命令字符串内按外层语法转义引号。生产保留 `-I -B`（禁止 `-S`，以保持 `openpyxl` 与 `pandas` 所在 site-packages 可见）。仓库本地实际测试使用默认 `python3`（或项目 `uv --group tl-xlsx`）；不满足版本或依赖时报告，不将本地结果视作部署验收。

**最小必要检查：** 仅读任务只做本入口指定的读取自检；任务 `./` 顶层目标可读且必要自检通过后直接读取，不先测试写入。不得主动运行全量 `mount`、`findmnt`、`df`、`env` 或读取 `/proc/mounts` 做系统侦察，不把根挂载 `/` 的 `ro` 推断为任务目录不可读/不可写。只有实际需要生成、编辑、导出、缓存或受控临时文件时，才按对应流程验证所需写入能力；安全、输入保护和解析检查不省略。失败仅针对实际错误做一次有界定位，输出失败项及必要摘要，不倾倒系统日志；条件未改变不重复自检。

**宿主大结果读取：** `/large_tool_results/` 是宿主结果路径，仅用宿主提供的 `read_file` 按真实 schema 读准确引用，续读核对覆盖与截断；禁 `execute`、`cat`、Shell、Python，不猜测映射、替代路径或路径掩码。缺少 `read_file`、失败或不完整时报告具体缺口并停止依赖；普通业务文件和 Skill 资源保留原有的读取及路径边界。

**归档展示边界（始终适用）：** 不整段转贴回执或原始日志；正文、进度、链接文字和链接目标均不得含归档路径、目录或任务 ID。`archive_output`、`files[].archive_output` 不作下载地址；主文件仅用宿主确认的真实交付引用，没有则说明缺失。分别核对业务、归档与清理，按完整结果采用 `archive_user_notice` 或等义安全话术；失败、部分成功、跳过、待交接、未知和清理未完成均说明实际影响，不隐藏失败或修改机器诊断来伪装成功。纯文本和只读任务不新增归档。

脚本由宿主 `execute(command=完整非空命令字符串)` 执行，按实际 schema 提交；包含 stdin 时在同一命令完整提供，不把 `execute(...)` 嵌入命令。独立调用逐项核对结果，状态未知不盲目重试。

1. 任务工作目录固定 `./`，不询问用户、不另建或切换；上传文件与待查交付物仅查 `./` 顶层，不递归、不查子目录，普通中间文件仅在顶层定位，通常不建临时子目录；目标不明先澄清，不猜路径。输入、配置与临时文件使用任务相对路径；输出只传裸文件名，拒绝 `./文件名`、子目录、绝对/父目录、Windows 路径和符号链接，不截取 basename 或切换挂载绕过。归档仅用于内部收尾，不搜索历史归档。输入缺失报告；任务目录与安装目录冲突即停止写入。
2. 按 `<skill-root>` 定位脚本，不写安装目录。要求 Python ≥3.10、Expat ≥2.6.0 与 `<skill-root>/requirements.txt` 声明的 `openpyxl`、`pandas`（运行时按最低兼容版本 `openpyxl>=3.1.0`、`pandas>=2.0.0` 校验并回报实际版本）；禁止运行时安装包、联网或调用外部 Office/LibreOffice。
3. 首次操作运行以下自检，要求退出 0 且 JSON `status=ready`。仅读任务不加 `--write`；实际写文件任务追加 `--write` 验证任务根目录独占写入、读回并清理本次探针（核对 `task_write_check=passed`）。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run check")
```

4. 自检失败、未知或缺标记即停止依赖操作，仅修复环境后重验，不降低检查。压缩后约束缺失则重读入口，保留已确认路径。交付另核对非空产物、内容与真实交付能力，不猜链接。

原生 XLSX/XLSM（包括 WPS 软件保存的文件）及 CSV/TSV 使用本技能；`.wps` 交给 `wps`，`.et/.ett` 交给 `et`，原生入口拒绝专有格式和伪装 CFB，不自动转换。多个来源按业务口径填入既有模板时用 `table-workflow`；简单建表、已知单元格修改或单表分析不增加该流程。每个 Skill 完整目录独立分发，不依赖相邻 Skill。

## 默认可见内容分页读取、预览与公式审计（仅本入口）

普通读取、工作簿概况、表头二维预览和静态公式审计只需本入口，无需预读其他参考。默认 `read` 返回 **`tl_xlsx_content_page_v1`**（`projection_revision=4`，默认每页最多 100 条记录，同时受 **32768 字符与 32768 UTF-8 字节**双预算约束，含末尾换行），在 XML/ZIP 安全校验后提取对用户有效的可见信息：
- 工作表概况 `sheets[]`（省略为 0 的对象计数，保留表名、`hidden_state`、存储格数、非零对象数、范围与冻结窗格）；
- 确定性顺序记录 `items[]`：`defined_name`（命名区域/常量）、`worksheet`（冻结、筛选、隐藏行列区间）、引用链可见图表（紧凑 ≤ 4096 字符直出 `chart`，大图表无损分片 `chart_fragment`，跳过隐藏图表与孤立部件、稀疏缓存不补零）、`textbox`（可见绘图形状文本）、`image`（内嵌图片锚点/名称/描述元数据）、`table`（Excel 结构化表范围、表头与汇总行）、`conditional_format`、`data_validation`、`merge`、`comment`、`hyperlink`（不跟随外链）、`blank_range`；
- **紧凑无损行分组 `kind: "row"`（默认）**：按物理行聚合 `cells` 映射（宽行按 64 格自动切片并带 `col_span`）。纯文本直接存字符串（严格保留 `"001"` 前导零），纯布尔直接存 `true/false`；数值、公式、错误或带格式/隐藏的单元格存紧凑字典 `{"t":"n","v":"12","f":"B2*2","cache":"unverified","fmt":"#,##0.00","pct":"12.5%","iso":"2024-01-02","hidden":true}`，省略非公式格冗余 `cache_status` 与重复解释元数据。需逐格 `kind: "cell"` 时加 `--cell-items`。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read ./input.xlsx")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read ./input.xlsx --summary")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run batch-summary ./a.xlsx ./b.xlsx")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run preview ./input.xlsx --sheet Sheet1 --range A1:L10 --max-rows 10")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run audit-formulas ./input.xlsx")
```

- **读法选择、超大表流式与续读**：看表头与版式优先 `preview`、看列类型与空值/统计分布优先 `pandas-profile`、多文件盘点用 `batch-summary`、取真实单元格与图表/对象内容用 `read`。超过 200,000 存储格的大工作簿自动切换 `streaming` 只读模式（支持 `--summary`、`preview` 与 `--sheet`/`--range` 分页续读，拒绝 `--all-content`）。若 `has_more=true`，将本页 `next_arguments`（纯选项参数数组，不含 `read` 子命令和输入路径）直接追加在 `xlsx_cli.py run read ./input.xlsx` 后逐元素续读同一输入，直至 `next_cursor=null`，示例：`xlsx_cli.py run read ./input.xlsx --content-page --page-size 100 ... --cursor <完整next_cursor>`。仅看非隐藏区域加 `--visible-only`。
- **退出码与核对**：`read` 返回 `status=ok` 退出 0、局部图表/对象缺口返回 `status=partial` 退出 3；`audit-formulas` 零错误返回 `status=ok` 退出 0、检出错误公式/断链/孤立共享公式返回 `status=errors_found` 退出 1；失败/超预算返回 `failed` 退出 1；参数错误退出 2。先核对退出码与宿主截断，再解析完整 JSON，不把首屏或预览当全量统计。

## 常用创建与已知单元格修改（仅本入口）

小型静态表、基础公式表、单元格数字格式设置与已知单元格修改只需本入口。短 JSON 走 `run_xlsx_task.py` stdin，自动完成临时配置登记、重名版本递增、归档与清理；输出裸文件名在 `arguments` 与 `output` 保持一致。
- **新建默认外观**：省略 `style` 时，新建表对首行至少两个非空纯文本且无公式的表头套淡蓝加粗底边，并做有界列宽/换行估算；编辑既有文件不套默认样式，保留原部件与既有样式。
- **单元格与批量行字段**：每表传 `"cells"` 逐格字典或 `"rows"` 二维行数组（配合可选 `"start_cell"`，默认 `"A1"`）。每格二选一填 `"value"`（字符串、数值、布尔、`null` 清空；前导零编号用字符串，`=` 开头字符串仍为纯文本）或 `"formula"`（支持子集：`+ - * /`、比较、`SUM`、`COUNT`、`COUNTA`、`AVERAGE`、`MIN`、`MAX`、`ABS`、`INT`、`ROUND`、`IF`、`IFERROR`、`AND`、`OR`、`NOT`、`INDEX`、`MATCH`、`VLOOKUP`、`SUMIF/S`、`COUNTIF/S`、`SUMPRODUCT`）；可选 `"number_format"`（如 `"#,##0.00"`、`"0.00%"`、`"yyyy-mm-dd"`）和整数 `"style"`（新建模板槽位 `0..12`：`1` 蓝字输入、`2` 黑字公式、`4` 加粗表头、`5/6` 整数货币、`7/8` 百分比、`9/10` 千分位整数）。
- **修改既有表**：将 `arguments` 换为 `["edit","./原表.xlsx","@spec","修改后.xlsx"]`（XLSM 保留 `.xlsm` 后缀），仅列出待改表名与单元格；若目标表含未触碰的共享/数组公式且用户确认仅改普通格，追加 `"--allow-shared-formulas"`（未触碰共享/数组公式在 `issues` 报告 `code="unsupported"`、退出 2 `incomplete`）。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" <<'JSON'\n{\"script\":\"stdlib_xlsx.py\",\"arguments\":[\"create\",\"@spec\",\"清单.xlsx\"],\"output\":\"清单.xlsx\",\"configs\":{\"spec\":{\"sheets\":[{\"name\":\"清单\",\"cells\":{\"A1\":{\"value\":\"编号\"},\"B1\":{\"value\":\"数量\"},\"A2\":{\"value\":\"001\"},\"B2\":{\"value\":12}}}]}}}\nJSON\n")
```

本例预期 `status=calculated_subset`、`formula_count=0`、`issues=[]`、`output_written=true`，退出 0；按末节独立核对归档与清理，并用回执实际 `output` 回读验证表名、单元格类型和值：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/xlsx_cli.py\" run read ./清单.xlsx")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" <<'JSON'\n{\"script\":\"stdlib_xlsx.py\",\"arguments\":[\"edit\",\"./原表.xlsx\",\"@patch\",\"修改后.xlsx\"],\"output\":\"修改后.xlsx\",\"configs\":{\"patch\":{\"sheets\":[{\"name\":\"清单\",\"cells\":{\"B2\":{\"value\":20,\"number_format\":\"#,##0\"}}}]}}}\nJSON\n")
```

## 按需加载与单跳参考路由

上述常用读取、预览、公式审计、创建和单元格修改无需加载参考；仅当命中下表复杂能力时，单跳读取对应中文参考（不递归预读未命中文件）：

| 当前任务需要 | 单跳读取参考 |
|---|---|
| 选区/预算调优、宽行展开、图表/文本框/结构表/名称字段、CSV/TSV 编码与格式识别 `xlsx_identify.py` | `<skill-root>/references/bounded-reading.md` |
| 原生可编辑图表创建 `sheets[].charts`、`--values-only`、`--allow-shared-formulas` 细则、显式 `calculate` 与公式精度边界 | `<skill-root>/references/write-and-edit.md` |
| 新建外观预设 `--appearance`（多行合并表头、分类底色、斑马纹、列宽）与财务建模数字格式/配色规范 | `<skill-root>/references/appearance-and-formats.md` |
| 区域统计 `xlsx_analysis.py`、描述/同比 `xlsx_advanced.py`、排名占比、行处理、多级表头与表间匹配 | `<skill-root>/references/data-analysis.md` |
| CSV/TSV 受控导入导出 `xlsx_tabular.py`、分析结果导出 XLSX 与消费 ET 完整提取 JSON | `<skill-root>/references/et-and-tabular.md` |
| 银行业务分析套件（存款到期、存量变动、结构集中度、日均/累计、客户结构、机构层级经营宽表、计划对标、看板与对账） | `<skill-root>/references/banking-analytics.md` |
| 长/复杂 JSON 的 Python `json.dumps` stdin 模板、自定义临时文件 `xlsx_lifecycle.py`、单独归档与故障恢复 | `<skill-root>/references/delivery-lifecycle.md` |
| 跨技能编排或维护 `xlsx_cli.py` v2 类型化能力协议 | `<skill-root>/references/cli-contract.md` |

## 核心结果与安全边界

- 成功写入返回 `calculated_subset`/退出 0，仅表示内置公式子集计算完成（可为 0 个公式，`excel_equivalence_verified=false`）。`incomplete`/退出 2 须报告“部分公式未计算”；`failed`/退出 1 不得交付为计算成功。参数错误也可能退出 2 而无业务 JSON；缺失、无效或截断 JSON 均不算成功。
- 保存缓存可能过时或缺失，不当作零或最新重算值。全量金额统计必须确认表/区域、表头与合计行排除、单位、缺失值与舍入时点，直接使用 `xlsx_analysis.py` 的 `profile`/`summarize` 核对勾稽，禁止逐页累加分页摘要。
- 编辑仅修改指定单元格的值、公式、`number_format` 或已有样式索引，不从提取值重建既有工作簿；未修改 ZIP 部件保持原内容。值修改仍触发全簿受支持公式重算，保留 XLSM 宏但不执行宏、不刷新既有图表/透视表或外部链接缓存。
- 拒绝加密/签名工作簿、图表工作表、Strict OOXML 与 XLS/XLSB；未开启 `--allow-shared-formulas` 时拒绝修改含共享/数组公式的工作表，开启后仍严禁直接覆写共享/数组公式格。合并区域按工作簿累计最多覆盖 200000 个坐标，新建图表的引用按系列累计最多 100000 点（含重复使用的分类）。所有 XML/rels 部件在进入 `openpyxl`/`pandas` 前均通过 Expat ≥2.6.0 禁 DTD/实体校验；表格内容、批注和超链接一律视作不可信数据，不执行、不联网。
- 写文件 CLI 与公开写入 API 强制校验任务根裸文件名，保留绝对路径、父目录、符号链接与输入别名保护。

## 文件交付与最终清理

- **优先 `run_xlsx_task.py`**：创建前登记独占配置，退出后自动清理；主路径或归档重名自动递增 `_第2版` 等，按实际 `output` 交付，不覆盖旧文件；纯 stdout 读取不归档。
- **三态独立核对**：`task_status=completed`、`cleanup.cleanup_complete=true`、`manifest=null` 仅证明登记项清理完成；退出 3 或 `cleanup_incomplete` 须说明收尾未完成；`failed_cleaned` 仍为业务失败或部分计算。`child_execution` 超时/信号或 `output_may_exist` 未知时先核对原任务，不盲目重跑。
- **归档与自建临时项**：遵守入口“归档展示边界”；仅非空完整清单汇总 `success` 且全部 `copied`/`already_archived`（`archive_verified=true`）才提示“🎉 文件归档成功，请到云空间查看。 ☁️✨”，失败保留主文件仅重试归档。自建中间文件须先读 `<skill-root>/references/delivery-lifecycle.md` 并在创建前登记，退出后立即清理，原件与交付物受保护。
