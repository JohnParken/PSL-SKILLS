# PPTX 进阶创建与大表直通

使用 `<skill-root>/SKILL.md` 的 `<skill-root>`、自检与 `./` 安全边界。仅当需要**从已读文档映射生成 / Python 管道直通大表**或**基于已有配置文件预检**时读取本文；若需编写自定义 SVG、图片、合并格或 LaTeX 公式，再按需读 `<skill-root>/references/input-contract.md`（缺原生 JSON 载体示例时读 `<skill-root>/assets/example.json`）。

## 最终交付的 AI 提示

最终交付 PPTX 必须在 `create` 命令中使用 `--ai-notice`。它在每张幻灯片加入一个可选择的文字形状，精确显示“本内容由AI生成，仅供参考。”；默认放右下角，若与已有角落内容相撞则优先左下角，不移动现有内容。`--dry-run --ai-notice` 会在内存候选中执行相同插入与逐页结构、文字验证，并将验证计数写入回执，但不发布文件。

交付前核对 `ai_notice.status=passed`、`ai_notice.slide_count` 与 `slide_count` 一致，并用 `--readback` 核对磁盘文件摘要。结构和文字验证不等于 PowerPoint/WPS 客户端视觉验收；仍按实际需要检查客户端显示。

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

普通 stdin JSON 按主入口的 `create - "<新裸文件名.pptx>" --ai-notice --readback` 一次创建并回读；不要先运行 `--dry-run`。

`table` 布局优先为文件名等连续长词预留列宽和单元格边距，再把余宽分给可换行文字。普通短内容仍采用等宽列。右侧要点卡按文字所需高度排版。多个长词列竞争宽度或版心不足时，请在目标演示客户端核对换行。

## 已有配置文件创建与预检

已有可复用的 `.json` 配置文件时用文件名模式；常规 stdin 声明式建稿直接按主入口 `create - "<新裸文件名.pptx>" --ai-notice --readback`，避免重复生成与输出整份配置。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/pptx.py\" create presentation.json report.pptx --ai-notice --readback")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/pptx.py\" create presentation.json report.pptx --ai-notice --dry-run")
```

## 从已读文档生成（大表管道直通与映射核对）

根据已核验的文档内容建稿时，优先用内置 `layout` 声明式 JSON。若源文含残留 XML 1.0 控制符，可用顶层 `"sanitize_control_chars": true` 将其替换为空格并在回执报告数量。处理大表格或批量数值时，将已核验的抽取 JSON 通过标准库 Python 管道传给 `create - "<新裸文件名.pptx>" --ai-notice --readback`。以下示例适用于顶层 `rows` 为二维数组且首行为表头的输入：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B - <<'PY' | \"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/pptx.py\" create - \"deck.pptx\" --ai-notice --readback\nimport json\nwith open('source.json', encoding='utf-8') as f:\n    rows = json.load(f)['rows'][:12]\ndeck = {'schema': 'psl.pptx.v1', 'title': '数据汇报', 'theme': 'business_blue', 'sanitize_control_chars': True, 'slides': [{'layout': 'table', 'title': '明细汇总', 'columns': rows[0], 'rows': rows[1:], 'bullets': ['直接映射源数据，避免手工抄录误差']}]}\nprint(json.dumps(deck, ensure_ascii=False))\nPY")
```

映射源数据时逐项核对以下边界：
- **卡片排版**：`two_column`、`cards`、`timeline` 和 `metrics` 按换行后的内容计算卡片高度，并在页眉和页脚之间居中；`metrics` 逐行分配高度、单独给要点留位。若内容超过版面，按 `layout_warnings` 拆页或精简，不当作已完整展示。
- **图表版式**：`layout: "chart"` 的 `chart.series` 包含两个或更多系列时默认在底部显示原生图例（不覆盖绘图区）；可用 `chart.show_legend: false` 关闭，或用 `chart.legend_position: "top"` 移到顶部。适用图表可选 `chart.data_labels: {"show_value": true}` 显示数值；普通图表默认不显示；饼图默认显示分类图例及扇区外侧的百分比标签；默认文字跟随页面主题，显式不透明图表底色时改用高对比黑/白，显式文字颜色仍优先，可用 `chart.data_labels: false` 隐藏标签。
- **表格与图表**：自定义 SVG 原生表格使用 `ppt-master.semantic-table.v2`，合并覆盖格留空正文；图表仅支持 7 种经典类型且字段用 `type`（非 `chart_type`），均须带 `data-pptx-native-authority="json"` 且每个标记仅限**一个** JSON 载体。
- **公式与图片**：`inspect` 读出的 OMML 文本已扁平有损，不得作精确 LaTeX 回填；`inspect` 不导出原 PPTX 媒体字节，配图只用任务 `./` 内真实存在的 PNG/JPEG。
- **命名、定位与清理**：输出必须是尚不存在的 `.pptx` 裸文件名（不与源文档重名、不带 `./`）。多页校验失败会聚合报告 `Slide N:`（最多 10 条及码点/XML 行列定位）。若编排过程确需额外中间脚本或临时 JSON，创建前须登记任务根目录裸文件名、保护用户输入与主文件，进程退出后按原清单清理（归档目录及子目录禁建临时文件；无法控制外部工具临时文件时不宣称已清理）。

自动最终文件回执在短格式和 `--verbose` 详细格式中都包含统一顶层 `final_deliverables`、`archive_attempted`、`archive_status`、`archive_verified`、`archive_message`、`archive_user_notice`、原始 `sha256` 与 `cleanup_complete`；详细格式同时保留逐文件 `files`、警告和清理残留。只有完整非空清单、数量与文件名匹配，且每项归档状态、摘要均已核验，才报告 `archive_verified=true`。缺少有效当前 questionId 时，短回执报告 `archive_status=failed`、`archive_verified=false` 和 `reason_code=current_question_id_unavailable`。归档临时文件有残留时返回详细回执，`cleanup_complete=false`。`--dry-run` 只走内存检查。

失败、部分成功或归档结果未确认时，默认回执中的 `archive_diagnostics` 给出已知原因。按原因条目的文件名和中文 `message` 说明实际发生了什么，不能确认具体原因时明确说明。批次原因可覆盖整份清单。隐藏归档路径、任务标识值和原始异常日志。

`--readback` 会在归档前从磁盘复读已发布 `.pptx`，追加散列核对和逐页结构摘要，体积随幻灯片页数增长。需要交付前验收时使用该选项；回读失败时保留已发布主文件并停止归档。调用方已有独立回读、此次只消费发布与归档回执时可省略该选项。

## 自动归档与安全重试

归档副本核验完成后清理本轮归档暂存。暂存清理失败时保留 `archive_status=success` 和 `archive_verified=true`，并单独报告 `cleanup_complete=false`。

自动归档以本次已验证发布文件的原始 `sha256` 为期望摘要。归档入口在独占发布链接前复核源文件和完整写入的归档候选；任一摘要不符都以 `archive_digest_mismatch` 拒绝发布。链接发布后仍复核归档对象。归档失败保留主文件，不重建产物。

重试时使用实际主文件的裸文件名及原始发布回执中的 `sha256`：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/archive_delivery.py\" \"演示.pptx\" --sha256 \"<原始发布回执中的 SHA-256>\"")
```

归档 CLI 对每个最终文件都要求提供对应的 `--sha256` 原始发布摘要；多文件按输出顺序重复该参数。重试时使用实际主文件的裸文件名及原始发布回执中的 `sha256`，不能在重试时重新计算并替代原始发布身份。用户回复将实际最终文件裸文件名作为纯文本列出，不展示生成路径、归档路径，也不将文件路径用作链接目标。按实际状态报告归档，仅在 `archive_verified=true` 时使用已批准成功提示，已知失败原因用自然语言说明，清理未完成时另行报告。机器回执及其中路径、日志、摘要和任务标识仅供模型核验与恢复。
