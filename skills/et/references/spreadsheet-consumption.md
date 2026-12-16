# 电子表格结果选择与消费

**根据 ET 数据新建 XLSX**　按描述选择支持 ET 直接交接和正式归档的 XLSX 入口，公开名称可变。　读取双方真实入口并核对配对安装。完成 ET 只读自检和 XLSX 的 `xlsx_cli.py run check --write`。直接用 XLSX 交付入口的 `--from-et 原件.et 清单.xlsx` 复制，筛选、指定列、求和或多文件使用 `--et-plan 原件.et`。新建只接收 ET/ETT 原件。提供方缺失或不兼容时停止，禁止回退到提取 JSON 或手工转写。

## 先选择所需结果

先完成主入口共同自检和任务路径确认；离线运行，不安装、转换、重算或执行宏/外链。退出0/3分别要求status为ok/partial且JSON完整；退出1/2停止分析，不把失败当空表。partial保留全部可用数据与issues/reading_assessment，不能当作完整格式兼容或最新缓存，但也不自动等同于停止：`cell_value_coverage=complete_within_declared_sheets` 且 `omissions_affect_cell_values=false` 时，普通读取、筛选排序和统计可继续，只需说明格式/元数据缺口；只有值遗漏、未读声明表或缺缓存才限制完整数据结论。

- 只看结构、逐格查看或主正文分页：有界输出（`<skill-root>/references/bounded-reading.md`）；`wps_read_view_v1`是投影，不能交给只接受原schema的XLSX分析器，也不能把所有页拼成伪造的原完整schema。
- 单个 ET/ETT 按唯一编号回填 XLSX 或补齐表头模板时，核对双方配对安装、自检及 XLSX 交付入口的能力 `from_et_edit=1`，用其 `run_xlsx_task.py --from-et-edit 来源.et` 直接交接，映射按 XLSX 交付入口填写，无需临时 JSON。
- 程序分析或向 XLSX 交付入口 多源模板填报交接 ET/ETT：使用 `et_cli.py run <文件.et> --profile full --output <临时裸文件名.json>`（不加 `--delivery`，不用分页视图 `et_content_page_v1`）取得完整只读提取 JSON（`biff5_readonly_v1`、`biff8_readonly_v1` 或 `ooxml_spreadsheet_readonly_v1`），任务结束后按临时文件规则清理。内置只读分析使用 `<skill-root>/scripts/et_table_analysis.py` 的 `analyze(result, query)`，查询和输出见 `<skill-root>/references/table-analysis.md`。本入口不读取 XLSX 原件，也不负责模板填报或文件写回；外部消费者须自行声明并校验所需 schema 与 partial 边界。
- 核对 API 异常、`reading_assessment` 覆盖细节或二进制来源时，阅读结果契约（`<skill-root>/references/reading-assessment.md`）。
- 未知schema、无效JSON、工具结果截断、status/退出码不符，均停止依赖分析。只有JSON完整并不证明全部单元格、缓存或元数据完整。

## 最小共同契约

JSON CLI：ok/0、partial/3；读取失败为失败JSON/1；参数错误usage写stderr/2且无结果JSON。自检是独立输出，不送入分析。read(path)捕获受控ParseError/OSError返回失败字典；read_bytes可能抛ParseError，不能假定总返回字典。详细API与文字模式仅在需要时读原结果契约。

数字字符串保留精度，文本编号不转数字；numeric_interpretation不是原value替代。公式值只是保存缓存，不重算、不证明最新。分析前选定工作表、区域及缓存政策；源缺口、原issues与reading_assessment随交接保留。结果文件仅是中间数据，按宿主安全写入和本轮所有权管理，不因落盘自动归档为最终交付物。

## 消费电子表格 JSON

默认容错读取从共同自检开始，不需要先了解 BIFF 记录或旧兼容参数。下例使用 Python 标准库的 subprocess 启动已声明依赖的读取解释器。先将 `<skill-root>` 替换为已确认的真实 Skill 目录，再在任务目录执行；`./input.et` 可换成允许读取的 `.ett`。它不创建文件，退出 0/3 均接收完整 JSON；退出 3 的数据和原诊断一起交给后续处理。退出 1/2、JSON 无效、状态/退出码不符或 schema 不符均停止，不能把文档或失败字典送入表格分析。

`sheets[].comments`（OOXML 传统批注或 BIFF8 Note）与 `sheets[].hyperlinks`（OOXML 内部链接或 BIFF8 HLink）是只读附加内容：批注含 `cell`/`author`/`text` 等，链接含 `target`/`location`/`tooltip`/`target_resolved=false`/`followed=false` 等；二者都不并入单元格值，不能把未解析目标当已验证链接，也不能据此推断单元格显示。

OOXML 文本值已按 `_xHHHH_` 规则解码；含转义时单元格 `text_encoding` 和共享字符串 `shared_string_encoding` 保留原始编码证据。超出保留文字预算的单元格带 `text_truncated=true`，`text_budget` 说明单位、上限和实际保留字符数，不能把截断文本当完整原值。BIFF8 结果的 `sheet_coverage`/`read_status` 明确声明未读出的工作表，此时 `cell_value_coverage` 不得为完整。公式缓存消费方必须接受 `unverified` 与 `unverified_empty_string`（空文本），同时仍区分 `missing`、错误缓存和未知编码。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B - \"<skill-root>\" input.et <<'PY'\nimport json\nfrom pathlib import Path\nimport subprocess\nimport sys\n\nskill_dir = Path(sys.argv[1]).resolve()\nprocess = subprocess.run(\n    [sys.executable, '-I', '-B',\n     str(skill_dir / 'scripts' / 'read_et.py'), sys.argv[2], '--profile', 'full'],\n    capture_output=True, text=True, encoding='utf-8', check=False,\n)\nif process.returncode not in (0, 3):\n    raise SystemExit(process.stderr or process.stdout or 'Reading failed')\nresult = json.loads(process.stdout)\nexpected_status = 'ok' if process.returncode == 0 else 'partial'\nif result.get('status') != expected_status:\n    raise SystemExit('Unexpected status/exit-code combination')\nif result.get('schema_version') not in (\n    'biff5_readonly_v1', 'biff8_readonly_v1', 'ooxml_spreadsheet_readonly_v1',\n):\n    raise SystemExit('Spreadsheet schema required')\n# Pass this same result to the chosen consumer; do not rebuild a reduced schema.\nprint(json.dumps(result, ensure_ascii=False, allow_nan=False))\nif process.returncode == 3:\n    print('Partial data retained; report the original issues and reading_assessment.',\n          file=sys.stderr)\nPY\n")
```

表格消费者按 `type` 解释 `value`：JSON 中的数字字符串保持保存值精度，不与文本长编号混为一类，不先转换成 float。`numeric_interpretation` 是有限数字格式/日期解释的附加字段，不替换 `value`。有 `formula` 的值属于保存缓存；`cache_status=missing` 不能当空值或零，`unverified` 等状态不能证明缓存最新。内置分析默认排除公式并明确计数；显式 cached 才使用已保存且非错误的缓存，错误/缺失缓存保留为不可用于计算的单元格并报告 partial，绝不补零或重算。其他消费者若要求拒绝缺失缓存，仍按其自身契约交接，不通过删诊断规避。

内置分析保留原读取对象，返回独立 `et_table_analysis_v1`。只读取派生统计不能替代完整工作簿；`row_page`/`group_page` 是有界预览，`profiles`/`totals` 覆盖过滤、去重后的全部匹配行。合并默认保持保存位置；只在明确选择 `merge_policy=fill_text` 时填充普通文本标签，记录来源，数字和公式标签不扩散。所有保存的隐藏/筛选行默认都在显式矩形内参与，不猜测有效可见性。

BIFF `cell_value_coverage=complete_within_declared_sheets` 只表示已声明工作表的受支持单元格/缓存范围；`missing_formula_caches` 指出缓存缺口，`omissions_affect_cell_values=true` 也可能涉及其他值遗漏。预览及分析保留源 `partial`，另报 `range_integrity`。仅需统计时可对原件用 `compute` 核对完整表头和实际使用列，按 `field_integrity` 及计算整体状态判断是否可交接。整本文件的传递仍执行原覆盖检查。它们不取代 `issues`，不证明私有流、有效格式或完整 ET 支持；OOXML 按其自身 schema/诊断解释，不假定具有全部 BIFF 字段。保留顶层 `reading_assessment` 和原始诊断，分析接入另见 表头与输出 (`<skill-root>/references/biff8-readonly.md#headers-and-output`)。

### 局部值缺口的交接

ET 与 XLSX 配对支持按原件核实范围。对 BIFF8/OOXML 原件，`--et-plan` 显式选列或汇总须核验完整首行表头、明细行范围、筛选、关联键、维表取值、分组和指标。按表头精确匹配。仅在未选列有值的行或无法排除漏行时拒绝。直接回填 `--from-et-edit` 核验键和映射列。通用模板计划核验声明矩形，`et_sum_fill_v1` 使用首行表头和明确物理列时可核验键与指标。核对 `et_transfer.verified_regions` 或计划回执 `verified_regions`，并说明原件仍有缺口。整本复制、隐式全列和旧版提供方仍需完整值覆盖。禁止用元数据确认选项绕过值缺失、隐藏内容、缓存或截断检查。
