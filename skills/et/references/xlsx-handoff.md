# 将 ET 原件或统计结果交给 XLSX

## 先确定交接方式

配对 ET 能读取的旧版 `.xls`（如 BIFF8）与 `.et/.ett` 同走以下原件交接入口，包括 workflow inspect 的 `et_transfer:true` 和 et_sum_fill_v1。只传任务根目录裸文件名，仍须核验实际格式和来源覆盖。

`--from-compute` 按 raw 写入，超过 15 位有效数字时保真写文本，核对 exact_text_metrics。`formats.decimals` 只控制显示。需要数值型金额且允许舍入时，对指定列的 sum 设置 amount_policy 并核对舍入差额及最终精度。该策略不直接舍入 share 等派生比率。

- 纯 ET/ETT 多文件比对在本入口完成，见 `<skill-root>/references/bounded-reading.md#多文件比对按需`。预览或分析先自检，再对原件和指定矩形操作，无需遍历读取页。
- 需要写入 XLSX 时，按描述选择支持 ET 直接交接和正式归档的入口，公开名称可变。读取双方真实入口，核对配对安装，完成 ET 只读自检和 XLSX 写入自检。

## 编辑已有模板

- 单个 ET/ETT 按唯一编号回填或补齐表头模板，核对 `from_et_edit=1` 后用 XLSX 的 `run_xlsx_task.py --from-et-edit 来源.et`，映射按该入口填写。
- 多份 ET 按同一单位合计填入一张模板，优先用 XLSX 的 `et_sum_fill_v1`。
- 复杂多源汇总用 XLSX 的 workflow inspect 与计划。每个 ET 来源指定 `"et_transfer":true` 和原件路径，直接交接，无需临时 JSON。

## 新建报表

- 原样复制用 `--from-et`。筛选、简单分组求和、多键排序、排名、比率与合计公式、汇总明细同簿用 `--et-plan`。关联维表、区域排名和元转万元也可直接提交计划，按 XLSX 入口指向的 ET 交接示例操作。
- 同表多指标或逐行相乘后汇总用 ET compute 的 `aggregates`、`row_products`，不要放进 `--et-plan`。复杂分组读 `<skill-root>/references/compute-query.md`。
- 大分组原值报表用 `et_cli.py compute --output-pages 统计.jsonl`，普通有界结果用 `et_cli.py compute --output-temp 统计.json`。通过 XLSX 的 `--from-compute` 接收完整分页文件或完整 groups、keyed 结果，不能只交一页。
- 其他自定义报表可用核验后的完整数据和受控 `--create`，不要用静态值冒充公式。

## 独立传输与清理

仅独立传输原件提取结果时用 `et_cli.py run 来源.et --profile full --output-temp 来源.json`（上限 16 MiB）。将 result_file、sha256 和 cleanup_manifest 交给消费者。消费者未清理时，任务结束执行 `et_cli.py run --cleanup 清单名` 并核对 cleanup_complete。
