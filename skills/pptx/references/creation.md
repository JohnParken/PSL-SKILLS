# PPTX 进阶创建与大表直通

使用 `<skill-root>/SKILL.md` 的 `<skill-root>`、自检与 `./` 安全边界。仅当需要**从已读文档映射生成 / Python 管道直通大表**或**基于已有配置文件预检**时读取本文；若需编写自定义 SVG、图片、合并格或 LaTeX 公式，再按需读 `<skill-root>/references/input-contract.md`（缺原生 JSON 载体示例时读 `<skill-root>/assets/example.json`）。

## 内置版式速览

**内置 `layout` 速览（自动排版+英文按词折行+转义+主题表/图）：** 顶层可选 `"theme"`（`business_blue` 默认 / `slate_dark` / `executive_light` / `emerald_clean`）与 `"sanitize_control_chars": true`。各版式与 `svg`/`svg_path` 互斥，均可选 `subtitle`、`notes`（除 `cover`/`section` 外还可选 `summary`）：
- `cover`（`title, meta?`）、`section`（`title, section_number?`）、`bullets`（`title, bullets[]`）、`two_column`（`title, left/right:{heading?,bullets[]}`）
- `cards`（`title, cards[{heading,badge?,body?,bullets?}]`，2–4 项）、`timeline`（`title, steps[{step?,title,detail?}]`，2–6 项）
- `metrics`（`title, metrics[{label,value,delta?,note?}], bullets?`）、`table`（`title, columns?, rows[][], bullets?`）、`chart`（`title, chart:{type,categories?,series}, bullets?`；多系列默认显示底部图例，可选数值标签）、`image`（`title, image_path, caption?, fit?:meet|slice, bullets?`）

## 声明式版式字段

以下是本 `pptx` Skill 声明式 CLI 的输入格式。封面用 `layout: "cover"`，`title` 是封面文字；`layout: "title"` 不受支持。表格数据直接放在该页的 `columns` 和 `rows` 字段中，不接受顶层 `table` 或 `headers` 字段。

```json
{"schema":"psl.pptx.v1","slides":[{"layout":"cover","title":"季度汇报"},{"layout":"table","title":"项目进度","columns":["项目","状态"],"rows":[["示例项目","已完成"]]}]}
```

普通 stdin JSON 按主入口的 `create - "<新裸文件名.pptx>" --readback` 一次创建并回读；不要先运行 `--dry-run`。

`table` 布局优先为文件名等连续长词预留列宽和单元格边距，再把余宽分给可换行文字。普通短内容仍采用等宽列。右侧要点卡按文字所需高度排版。多个长词列竞争宽度或版心不足时，请在目标演示客户端核对换行。

## 已有配置文件创建与预检

已有可复用的 `.json` 配置文件时用文件名模式；常规 stdin 声明式建稿直接按主入口 `create - "<新裸文件名.pptx>" --readback`，避免重复生成与输出整份配置。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/pptx.py\" create presentation.json report.pptx --readback")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/pptx.py\" create presentation.json report.pptx --dry-run")
```

## 从已读文档生成（大表管道直通与映射核对）

读取 DOCX/WPS/XLSX/ET/OFD/PPTX 后再建稿时，优先用内置 `layout` 声明式 JSON（若源文含残留 XML 1.0 控制符，顶层可加 `"sanitize_control_chars": true` 自动替换为空格并在回执报告数量）。面对 `et`/`wps` 大表格或批量数值时，勿手工抄数，直接用标准库 Python 管道读取已确认的抽取 JSON 喂给 `create - "<新裸文件名.pptx>" --readback`：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B - <<'PY' | \"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/pptx.py\" create - \"deck.pptx\" --readback\nimport json\nwith open('source.json', encoding='utf-8') as f:\n    rows = json.load(f)['rows'][:12]\ndeck = {'schema': 'psl.pptx.v1', 'title': '数据汇报', 'theme': 'business_blue', 'sanitize_control_chars': True, 'slides': [{'layout': 'table', 'title': '明细汇总', 'columns': rows[0], 'rows': rows[1:], 'bullets': ['直接映射源数据，避免手工抄录误差']}]}\nprint(json.dumps(deck, ensure_ascii=False))\nPY")
```

映射源数据时逐项核对以下边界：
- **卡片排版**：`two_column`、`cards`、`timeline` 和 `metrics` 按换行后的内容计算卡片高度，并在页眉和页脚之间居中；`metrics` 逐行分配高度、单独给要点留位。若内容超过版面，按 `layout_warnings` 拆页或精简，不当作已完整展示。
- **图表版式**：`layout: "chart"` 的 `chart.series` 包含两个或更多系列时默认在底部显示原生图例（不覆盖绘图区）；可用 `chart.show_legend: false` 关闭，或用 `chart.legend_position: "top"` 移到顶部。适用图表可选 `chart.data_labels: {"show_value": true}` 显示数值；普通图表默认不显示；饼图默认显示分类图例及扇区外侧的百分比标签；默认文字跟随页面主题，显式不透明图表底色时改用高对比黑/白，显式文字颜色仍优先，可用 `chart.data_labels: false` 隐藏标签。
- **表格与图表**：自定义 SVG 原生表格使用 `ppt-master.semantic-table.v2`，合并覆盖格留空正文；图表仅支持 7 种经典类型且字段用 `type`（非 `chart_type`），均须带 `data-pptx-native-authority="json"` 且每个标记仅限**一个** JSON 载体。
- **公式与图片**：`inspect` 读出的 OMML 文本已扁平有损，不得作精确 LaTeX 回填；`inspect` 不导出原 PPTX 媒体字节，配图只用任务 `./` 内真实存在的 PNG/JPEG。
- **命名、定位与清理**：输出必须是尚不存在的 `.pptx` 裸文件名（不与源文档重名、不带 `./`）。多页校验失败会聚合报告 `Slide N:`（最多 10 条及码点/XML 行列定位）。若编排过程确需额外中间脚本或临时 JSON，创建前须登记任务根目录裸文件名、保护用户输入与主文件，进程退出后按原清单清理（归档目录及子目录禁建临时文件；无法控制外部工具临时文件时不宣称已清理）。

默认 `create` 短回执保留主文件名、幻灯片数、SHA-256、结构/视觉验证状态、`archive_status`、`archive_verified`、`cleanup_complete` 和用户提示，以及实际请求的回读或布局诊断。缺少有效当前 questionId 时，短回执报告 `archive_status=failed`、`archive_verified=false` 和 `reason_code=current_question_id_unavailable`。归档临时文件有残留时返回详细回执，`cleanup_complete=false`。`--verbose` 保留详细回执，`--dry-run` 只走内存检查。

`--readback` 会追加散列核对和逐页结构摘要，体积随幻灯片页数增长。需要交付前验收时使用该选项。调用方已有独立回读、此次只消费发布与归档回执时可省略该选项。

## 自动归档与安全重试

自动归档以本次已验证发布文件的原始 `sha256` 为期望摘要。归档入口在独占发布链接前复核源文件和完整写入的归档候选；任一摘要不符都以 `archive_digest_mismatch` 拒绝发布。链接发布后仍复核归档对象。归档失败保留主文件，不重建产物。

重试时使用实际主文件的裸文件名及原始发布回执中的 `sha256`：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/archive_delivery.py\" \"演示.pptx\" --sha256 \"<原始发布回执中的 SHA-256>\"")
```

独立单文件归档命令的 `--sha256` 为可选参数，省略它仍兼容原有调用；仅在安全重试时传入原始发布摘要。命令和用户回复只使用实际主文件，不暴露归档路径或任务 ID。
