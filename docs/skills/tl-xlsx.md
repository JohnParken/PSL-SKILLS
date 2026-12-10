# tl-xlsx：openpyxl + pandas 电子表格读写、紧凑分页与分析

本 Skill 使用 openpyxl 和 pandas 读写、检查和分析工作簿。当前 Skill 版本为 `20261210.1240.0692`。项目源码入口为 [SKILL.md](../../skills/tl-xlsx/SKILL.md)。

`run_xlsx_task.py compute` 在类型保真读取后执行条件聚合、日期分桶、透视、维表关联和组后派生；按键 JSON 可用于文档填表。混合类型谓词保留文字编号和十进制数的区别，日期序列按工作簿纪元校验。类型转换失败时报告有界物理格址，显式授权的清洗按来源计数。参见 [查询契约](../../skills/tl-xlsx/references/compute-query.md)。

主入口提供有界概况和两张工作表的创建示例。概况预览行数随 `read --summary` 传入。新建校验报告错误工作表的索引、字段和允许字段。 [常用入口](../../skills/tl-xlsx/SKILL.md)

生成交付工作簿时使用 `--ai-notice`，把统一声明写到可见的说明工作表。只建指定工作表或使用固定模板时，声明落在原表的可见空格。此时用 `--ai-notice-cell` 指定已预留的工作表与单元格。发布前回读声明，既有业务格坐标和公式沿用原约定。

同行且相邻较近的原生图表优先使用底部图例；估计放得下时收窄左图，不移动输入锚点、不改变图高。合计边框在单行标题之后的简单连续表头也可自动补齐。

默认布局采用黑色宋体 11 磅、白底正文、黑色细实线全网格和 A4 横向一页宽打印，识别出的表头使用淡蓝底。文字分组表头、标题和表后说明在结构清晰时可自动排版，九九乘法表的算式文字按数据处理。定位明确时，可逐表指定现有标题行、表头行或无表头。显式单元格样式与数字格式优先。详见 [外观说明](../../skills/tl-xlsx/references/appearance-and-formats.md)。

创建或编辑时，显式 `value` 中以 `=` 开头的文本保留为文本。回执 `input_warnings` 提供数量、位置示例及改用 `formula` 的提示。新建默认外观给数值旁的文字留白，自动折行的行高增加 2 磅，对明确金额表头下的数字和公式结果使用两位小数的千分位样式。见 [创建规格](../../skills/tl-xlsx/references/write-and-edit.md) 与 [外观说明](../../skills/tl-xlsx/references/appearance-and-formats.md)。

可直接读取工作簿、分组汇总或新建汇总表。需要程序调用时使用 [公开 CLI](../../skills/tl-xlsx/references/cli-contract.md)。

新建、独立导出、模板填报及指定新名的编辑只使用所填的裸文件名。工作区同名时停止并保留已有文件。只有归属和摘要核验通过的同轮同名编辑或计算才原地更新主文件并同步归档。普通同名编辑遇到上一轮交接件或上传原件时，先保留原件并派生本轮修订名。仅归档有异内容同名件时，保留主文件和旧归档，按 `archive_conflict` 报告。

**同轮续改同一份成果。** 同一条用户消息内继续编辑同一份交付工作簿时，沿用当前 `questionId`，默认更新 `./` 顶层的最新工作稿及其同名归档。首笔创建或编辑发布后，逐文件取最后一次写入回执的实际 `output` 和原始发布 `sha256`。回执显示 `same_turn_edit_ready=true` 时，用 `run_xlsx_task.py --continue-edit "实际文件名" "上次发布摘要"`，沿用声明选项，从 stdin 提交补丁。适合一起交付的修改合并到同一次写入。同轮另存仅用于独立成果或用户明确要求的副本，使用未占用的裸文件名。

`same_turn_edit_ready=true` 确认本轮台账归属，具体操作仍须符合 XLSX 编辑范围。字段缺失、为 `false`、摘要不符或续改失败时，暂停续改并核对最新回执及工作稿。跨轮首次编辑以 `./` 顶层交接件为输入，保留原件并生成本轮修订副本。

最新工作稿已发布但归档失败时，明确告知归档未完成，并按原回执的 `output` 与 `sha256` 单独补归档；重试使用当前消息的 `questionId`，不回填旧轮。`cleanup_complete=false` 时只处理本轮明确归属的残留，不重做生成。

## 依赖与运行环境

- **直接 Python 依赖**（参考 Anthropic 官方 `xlsx` skill 依赖选型）：`openpyxl==3.1.5`、`pandas==2.3.3`，声明于 [requirements.txt](../../skills/tl-xlsx/requirements.txt) 与 `SKILL.md` 标头；传递依赖（`et-xmlfile`、`numpy`、`python-dateutil`、`pytz`、`tzdata`）由部署环境或 `uv lock` 解析。
- **版本弹性自检**：运行时自检（`xlsx_cli.py run check`）验证 Python ≥3.10、Expat ≥2.6.0、最低兼容版本 `openpyxl>=3.1.0`、内存读写冒烟及公式子集计算，并回报 pandas 安装版本。仅 `pandas-profile` 加载并校验 `pandas>=2.0.0`，便于后续在 `requirements.txt` / `pyproject.toml` 中平滑调整组件版本；写任务可追加 `--write` 验证任务根目录独占写入、读回与清理。
- **生产命令**：统一使用部署方预置的 `"<skill-root>/scripts/.venv/bin/python" -I -B`（不加 `-S`，保持第三方 site-packages 可见）；缺失、不可执行或依赖不足时停止，不回退全局 Python、不自动安装。

## 架构与核心能力

普通新建文件用 `run_xlsx_task.py --create 输出.xlsx`，直接从 stdin 提交工作簿规格。写入、归档和清理沿用同一受控运行器。单格编辑也可直接按主入口的 `@patch` 例子提交。受控任务封装中的 `stdlib_xlsx.py` 可省略，输出名可从 `arguments` 取得。旧封装及显式底层选项继续适用。JSON 语法有误时返回一基行、列和 `reason_code=invalid_json`。定向回读用 `--sheet` 和 `--range`，整簿结构诊断 `--profile full` 单独调用。

用户回复以纯文本列出已核验的实际裸文件名，并按实际状态提示归档。生成路径、归档路径、任务 ID、原始回执和日志留给模型核验或恢复。

快捷创建的 `appearance` 可与 `sheets` 同级提交。`default` 预设支持 `header_rows` 和可选的 `title_row`，指定行角色的工作表按提交的行号排版并跳过自动合并。`readable` 预设提供冻结窗格、分组底色及表头合并。所有定向 `read --range` 都须搭配 `--sheet`。 [有界回读](../../skills/tl-xlsx/references/bounded-reading.md)

工作表名不符时，`unknown_worksheet` 回报有界的真实标签及可确定的建议。快捷创建的 `column_widths` 可按工作表调整指定列宽，同时沿用默认排版。只读 `check-layout` 可以核验合并范围、黑色细网格、说明折行、纸型和页向，回执绑定实际工作簿 SHA-256。 缺少有效宿主问答标识时，精简回执以结构化原因说明归档失败，详细回执仍提供原始通用告警。 [列宽与版式核验](../../skills/tl-xlsx/references/appearance-and-formats.md)

编号等需要保留前导零的值用文本写入，例如 `{"value":"001"}`。显示格式用与 `value` 或 `formula` 同级的 `number_format` 字符串。显式 `style` 只接受已有样式的整数索引。新建时，Skill 根据指标含义为未指定显示格式的金额和百分比公式显式填入 `#,##0.00` 和 `0.0%`，并回读核对。直接提交创建 JSON 的调用方通过单元格、样式或列配置指定格式。 [创建与写入示例](../../skills/tl-xlsx/SKILL.md#常用创建与编辑)

普通和流式回读均保留累计时长以及数组公式的文本和已保存的缓存状态。例如 `[h]:mm:ss` 的数值 `1.5` 回报 `dur="36:00:00"`。旧流式续读从首屏重新开始。 [有界读取契约](../../skills/tl-xlsx/references/bounded-reading.md)

数据验证的 `allow_blank` 来自已校验的工作表 XML。图表保存的 `#N/A` 等错误点保留原文和状态，受支持的绘图兼容分支可提取形状文字。两版使用同一读取逻辑。 [有界读取契约](../../skills/tl-xlsx/references/bounded-reading.md)

局部修改普通格可用 `edit --preserve-caches` 保留原有公式与缓存，回执中 `calculation_status=not_run` 表明跳过重算。通常的变更值重算流程继续由 `edit` 提供。已写入并完成收尾的 `incomplete`（退出 2）与缓存受保护的 `partial`（退出 3）均有精简回执，含发布摘要、归档核验和已确认的 `cleanup_complete`。`--verbose` 返回逐格诊断和清理明细。分步发布后传原发布摘要调用 `delivery`，补归档使用 `archive_delivery.py --sha256`。 [交付契约](../../skills/tl-xlsx/references/delivery-lifecycle.md)

公式子集支持数值型 `CEILING(number, significance)`，已求值的数值缓存使用定点十进制。`edit --allow-shared-formulas` 保留未求值的特殊公式和受其影响的依赖公式的已有保存值，并报告保留数量。回读标为 `unverified`，实际结果仍需在桌面表格软件中重算。 [计算与编辑契约](../../skills/tl-xlsx/references/write-and-edit.md)

`tl-xlsx` 完整复刻了原有 `xlsx` 的创建、指定单元格编辑（保留未改 ZIP 部件、样式与 XLSM 宏）、`Decimal` 公式子集计算、CSV/TSV 交换、ET 完整提取 JSON 消费、各类专项分析、`run_xlsx_task.py` 自动归档与清理 runner 以及 v2 能力协议（`xlsx_cli.py`，`skill=tl-xlsx`），移除了旧版已禁用的 legacy 脚本，并将 42 份旧参考合并重构为 7 份去重中文单跳参考文档；核心增强包括：

1. **ET 风格紧凑行分页读取（`tl_xlsx_content_page_v1`，普通修订 9，流式修订 8）**
   - 由 [tl_ooxml_charts.py](../../skills/tl-xlsx/scripts/tl_ooxml_charts.py)、[tl_content.py](../../skills/tl-xlsx/scripts/tl_content.py) 与 [tl_content_page.py](../../skills/tl-xlsx/scripts/tl_content_page.py) 实现；
   - 进入 `openpyxl` / `pandas` 前，所有 ZIP 包边界与每个 XML/rels 成员均通过 Expat ≥2.6.0 禁 DTD/实体校验。加载前核对全簿合并面积（上限 200000 个坐标），建图前按系列累计引用范围（上限 100000 点）。可见性过滤覆盖隐藏行列中的批注和链接；
   - 默认 `read` 返回每页最多 100 条记录、32768 字符与 32768 UTF-8 字节双预算的内容页，采用**紧凑无损行分组 `kind: "row"`**（同物理行聚合、宽行按 64 格切片、纯文本保留前导零直接存字符串、纯布尔直接存 `bool`、省略非公式格冗余 `cache_status`；续读页自动省略静态元数据与 0 值计数键；加 `--cell-items` 可切回逐格 `kind: "cell"`，流式路径按实际单元格或片段推进游标）；
   - 普通与流式回读的 `pct` 支持固定小数位、`#` 可选小数位和正数、负数、零值格式分段。`0.##%` 对 `0.78` 返回 `78%`，对 `0.781` 返回 `78.1%`。底层保存值仍由 `v` 提供；
   - 在 `worksheet`、`chart_fragment`（引用链可见 OOXML 图表无损分片）、`merge`、`comment`、`hyperlink`、`blank_range` 之外，新增提取**绘图形状/文本框（`textbox`）**、**Excel 结构化表（`table` / ListObject）**与**命名区域/常量（`defined_name`）**；
   - 普通和流式内容页只用 `next_arguments` 续读，逐参数追加至同一入口与源文件，末页为 null；显式 `--legacy-view` 保留独立旧协议并对整次 stdout 执行同一字节上限。普通 XLSX/XLSM 可选任务内 `--cache`，末页或 `release-cache` 清理，不改源文件或默认页预算。已有未过滤的普通读缓存时，末页之前可把 `next_arguments` 中的 `--cache-token=…` 单独交给 `preview` 跨表跳读。
   - 支持 `--sheet`、`--range`、`--visible-only`（显式报告 `omitted_hidden`）、`--summary`（表名、行列规模及已知计数，目录每页 ≤ 4 KiB）、`--all-content`、`--profile full` 及 `--legacy-view`；支持 `.xlsx`、`.xlsm`、`.csv`、`.tsv`。
2. **二维布局预览、pandas 画像与静态公式审计（`preview` / `pandas-profile` / `audit-formulas`）**
   - [tl_xlsx_preview_audit.py](../../skills/tl-xlsx/scripts/tl_xlsx_preview_audit.py) 提供二维有界预览 `preview`（`tl_xlsx_table_preview_v1`，`--max-rows` 1..50，最多 64 列，附交叠合并、结构表与公式格摘要）与只读静态公式审计 `audit-formulas`（`tl_xlsx_formula_audit_v1`，回报缺缓存总数、最多 100 个坐标和省略数，另报公式错误与告警）；
   - [tl_pandas_tabular.py](../../skills/tl-xlsx/scripts/tl_pandas_tabular.py) 提供安全校验后的 `pandas-profile`（`tl_xlsx_pandas_profile_v1`）结构与数据质量画像。
3. **`openpyxl` 增强写入与内聚模板填报（`workflow`）**
   - [tl_openpyxl_write.py](../../skills/tl-xlsx/scripts/tl_openpyxl_write.py) 为 `create`/`edit` 新增单元格直设 `number_format`（保留原有字体/填充/边框并派生数字格式槽位），为 `create` 新增原生可编辑 `sheets[].charts`（`bar`/`column`/`line`/`pie`/`area`/`scatter` 并同步回填 `numCache`/`strCache`），并为 `edit` 提供受控 `--allow-shared-formulas` 选项（允许编辑含未触碰共享/数组公式的工作表上的普通单元格，同时拒绝覆写共享/数组公式格）；
   - 内置 `xlsx_workflow.py`（经 [xlsx_cli.py](../../skills/tl-xlsx/scripts/xlsx_cli.py) `run workflow` 与 [run_xlsx_task.py](../../skills/tl-xlsx/scripts/run_xlsx_task.py) `--apply-plan` 调用），在进程内完成多源去重聚合、维表补列、勾稽与既有 XLSX 模板受控回填，并可消费 `et` 导出的完整只读 JSON。
   - `--apply-plan OUTPUT.xlsx` 仅交付工作簿，另需逐格审计文件时加 `--audit AUDIT.json`。两种模式均校验计划、重算公式并按实际交付清单归档。

## 构建、分发与回归

- 显式运行包白名单：[packaging/runtime-manifests/tl-xlsx.json](../../packaging/runtime-manifests/tl-xlsx.json)（排除 `scripts/test/` 与缓存，保留随包 `_artifact_runtime` 及 [lifecycle-upstream.json](../../skills/tl-xlsx/references/lifecycle-upstream.json) 来源追踪）。
- 打包命令：`python3 -I -S -B tools/package_skills.py tl-xlsx`
- 本地回归：`uv run --locked --group tl-xlsx --python 3.12 python -I -B tools/run_skill_tests.py skills/tl-xlsx/scripts/test`
- 公式输入告警及默认列间距的实际页面验收见 [Calc 渲染复验](../maintenance/tl-xlsx/write-visual-20261130.md)。

同一次读取需要表目录和首表左上角摘要时，用 `read --summary --preview-rows 5`；这不改变目录预算，也不代替完整范围读取。
已经知道证据所在的工作表和区域时，直接用 `read --sheet 表名 --range A1:H20`，减少此次回传的单元格和其他工作表内容。

同轮继续修改同一份交付工作簿时，默认用 `run_xlsx_task.py --continue-edit 文件名 上次发布摘要`。文件名取最后一次写入回执的 `output`，摘要取其原始 `sha256`，沿用声明选项并从 stdin 提交补丁。确认 `same_turn_edit_ready=true` 后才续改，归属或摘要不符时暂停。

首次编辑附件或上一轮交接件可用 `run_xlsx_task.py --edit 原件.xlsx --output 修订件.xlsx`，从标准输入提交补丁并选择声明位置。目标须为未占用的裸文件名，冲突时保留原件和已有交付。

受控运行器的 XLSX/XLSM 新建、编辑、同名续改、重算、导入、填报和专项导出均须选择外层声明参数。标准 CLI 的原生写命令也检查声明参数。普通模式复用唯一可见的完整声明，显式改位置或原有多处声明时保留原文件并停止。
