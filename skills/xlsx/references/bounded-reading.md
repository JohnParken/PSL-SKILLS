# 有界读取视图

默认 `read` 的完整输出保持不变。只需了解结构时先用概况；逐格核对才按表、区域分页。新选项仅支持原生 XLSX/XLSM，CSV/TSV 保持原完整读取接口。不计算公式、不写文件、不归档；仍完整解析输入，不承诺降低底层内存或解析时间。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/stdlib_xlsx.py\" read input.xlsx --summary")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/stdlib_xlsx.py\" read input.xlsx --sheet \"Data\" --range A1:D1000 --page-size 100 --max-output-chars 12000")
```

输出为独立 `schema_version=xlsx_read_view_v1`，不是旧完整读取 schema。概况不含值，`coverage=overview_only_no_cell_values`；单元格模式返回 `items[].sheet/cell/data`，data 保留原 type/value、公式、格式索引及缓存字段。数字字符串不转 float、文本编号不转数字，缓存仍是未验证保存值。日期系统单独保留；不推断空白单元格或可见格式。

`--sheet` 按精确名称选择；`--range` 需配合 sheet，使用大写 A1 或 A1:D1000。按工作表原顺序、行号、列号返回已存单元格；稀疏空白不填充。`sheets[].stored_cells` 是该表总存储数，`total_items` 是本次选区数。无筛选的显式分页可跨所有表。

任何视图默认每页最多200个单元格、12000个Unicode字符（含JSON末尾换行）；`--page-size` 为1..10000，`--max-output-chars` 为512..2097152。字符不是token，不能推断宿主预算。`returned_items/start/total_items` 描述当前覆盖；`truncated=true` 是**视图尚未取完**，不是源解析失败。概况的truncated=false也不表示已返回所有值。

续读：保持文件、sheet、range、page-size不变，把返回的完整 `next_cursor` 作为一个正确引用的 `--cursor` 参数传回；可调整字符预算。游标绑定本轮解析的同一不可变字节快照SHA256与选择条件，不是访问授权或签名。输入字节或选项改变、非法游标均失败；从头重新读取，不能把新旧页拼接。只有next_cursor=null才取完所选存储单元格。并发修改读取期间检测失败也停止，不重试拼接。

可选单元格视图的单格或元信息过大时返回完整失败 JSON 和退出 1。可改用默认全文片段流或缩小选区。语法参数错误仍退出2。默认 CLI 的小结果和 Python API 完整读取保留原结构。大结果由 `xlsx_read_fragment_v1` 回传，新视图不能直接替代旧完整JSON作为其他分析器的输入；统计优先用现有profile/summarize和明确区域。

完整结果若确需落文件，使用宿主已确认的安全写入方式保存到尚不存在的任务结果文件；不得猜输出参数或覆盖已有文件。结果文件只是中间数据，不自动当作最终交付物归档，后续按本轮所有权与生命周期处理。宿主如何读取文件、截断结果或保留上下文仍需真实集成验证。

## 宿主大结果与业务分页分开处理

- 先判断是**预览外置**还是**源输出已截断**。若宿主给出完整结果引用，使用实际可用的 `read_file` 和它的真实 schema 读取；需要分页时按其返回的范围、总量或续读提示推进，不猜参数、行号基准或固定页长。`/large_tool_results/` 是宿主引用，不作为 Shell/Python 可见文件。引用不可读时报告缺口并停止依赖，不改用 Shell 绕过。
- 记录已读取的范围，避免缺段或重复计数；只取与当前问题相关的范围。需要完整 JSON 或完整证据时，必须补齐所需全部内容后才解析/验收。宿主状态头、行号或提示不属于业务 JSON；不能把任意分段直接解析、补括号或从首尾花括号猜出“完整 JSON”。若单行过长且宿主没有可用续读能力，报告限制，不原样重复读取同一截断行。
- 捕获上限已丢弃的输出，或明确标记不完整的外置文件，不能靠读到文件末尾恢复。只读任务可按下方已支持的选区/预算重新读取；先检查来源是否变化，不能把不同版本拼接。写操作不为补回执重新执行，应先核对原任务、已有文件与发布/清理状态。
- 业务视图的 `truncated`/`next_cursor` 与宿主截断是两层状态。只有当前页完整可解析时，才按本页真实游标续读；同时核对各页来源、选择条件及 `start/returned_items/total_items` 的连续覆盖。`next_cursor=null` 只表示该投影所选范围取完，不补回 `metadata_omitted`、源 partial 或未请求区域，不据此宣称全文/全工作簿完整。

## 任务分流与累计成本

概况用于确定所需表或内容，分页用于抽查或精确局部核对；页越小，工具调用、游标和共同诊断的累计回传可能越多。若必须取完全部内容，不据首屏较小就宣称整个任务节省token。每次CLI续读仍读取并解析完整输入，再生成输出视图；没有跨调用快照缓存，也没有降低解析资源或安全校验。

只需全表/区域质量或汇总时，直接使用分析接口及明确范围，不先把完整数据逐页交给模型。例如：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/xlsx_analysis.py\" profile input.xlsx --sheet \"Data\" --range A1:D1000")
```

分组/过滤及公式缓存政策按分析说明（`<skill-root>/references/data-analysis.md`）选择，不猜业务口径或为省输出省略失败/未计算信息。分析也可能完整读取输入；摘要不是逐格结果的替代。

## 游标投影版本

视图保留原schema和字段，并增加 `projection_revision=2`。新游标同时绑定此投影修订号、输入SHA256及选择/解析参数。缺少修订号的旧游标、不同修订号、非法游标或源/参数变化均明确拒绝续读；不能手改游标或混拼不同版本页，须从头重新读取。旧默认完整读取CLI/API不变，仅已开始的旧视图分页需要重启；以后改变投影顺序/解释时也应升级修订号。

CLI 同时核对 32 KiB 整包 UTF-8 上限，含转义、游标与末尾换行。可加 `--max-output-bytes` 收紧。单元格逐项编码累计后仍作最终完整JSON校验，诊断不裁剪；输出超预算保持原明确失败，不以空页或部分值假报成功。
