# 银行业务与经营管理专项分析套件

先遵守 `<skill-root>/SKILL.md#执行环境约束与首步自检`。本套件面向银行存贷款、客户结构、日均余额、机构层级汇总与经营管理宽表分析，全部基于精确 `Decimal` 计算，严禁脱离显式配置臆测续存率、开销户意图、客户归属或考核政策。所有脚本对应的完整可运行配置与合成样本均位于 `<skill-root>/assets/` 目录（如下表所列 `fictional_*` 文件），编写复杂 `--query` 前可直接读取对应示例核对字段。

仅需 JSON 结果时直接运行对应脚本读取 stdout。Skill 交付最终 XLSX 报告时，白名单内的专项脚本统一通过 `<skill-root>/scripts/run_xlsx_task.py` 并加外层 `--ai-notice` 执行，以完成声明、版本防冲突、归档与临时配置清理。`xlsx_daily.py` 和 `xlsx_maturity.py` 不在该运行器白名单；需要带声明的报告时先读取其 JSON 结果，再将实际结果对象作为 `configs.result` 交给白名单 `xlsx_result_export.py`（`arguments: ["@result", "报告.xlsx"]`）。二者直接使用 `--xlsx` 的输出仅适用于不要求声明的调用方，不作为 Skill 最终文件交付路径。

## 专项脚本与资产样本速查表

| 业务场景 | 脚本入口 | 必选/常用参数 | 标准配置与样本参考（`<skill-root>/assets/`） |
|---|---|---|---|
| 存款到期分布与未来滚动窗口 | `xlsx_maturity.py` | `input --query @q [--xlsx 报告.xlsx]` | `<skill-root>/assets/fictional_maturity_config.json`、`<skill-root>/assets/fictional_maturity_facts.json` |
| 两期存款快照变动分解 | `xlsx_deposits.py` | `left right --query @q [--daily d.json] [--xlsx 报告.xlsx]` | `<skill-root>/assets/fictional_deposit_config.json`、`<skill-root>/assets/fictional_deposit_left.json`、`<skill-root>/assets/fictional_deposit_right.json` |
| 存款分类占比与 Top N 集中度 | `xlsx_deposit_structure.py` | `input --query @q [--xlsx 报告.xlsx]` | `<skill-root>/assets/fictional_deposit_structure_config.json` |
| 日历日均余额与期间流量累计 | `xlsx_daily.py` | `{average,accumulate} input --sheet S --query @q [--xlsx 报告.xlsx]` | `<skill-root>/assets/fictional_daily_average_config.json`、`<skill-root>/assets/fictional_daily_average_facts.json`、`<skill-root>/assets/fictional_daily_flow_config.json`、`<skill-root>/assets/fictional_daily_flow_facts.json` |
| 两期客户结构与交叉持有 | `xlsx_customers.py` | `left right --query @q [--xlsx 报告.xlsx]` | `<skill-root>/assets/fictional_customer_config.json`、`<skill-root>/assets/fictional_customer_left.json`、`<skill-root>/assets/fictional_customer_right.json` |
| 经营管理多期宽表与机构层级上卷 | `xlsx_management.py` | `input --sheet S --query @q [--xlsx 报告.xlsx]` | `<skill-root>/assets/fictional_management_config.json`、`<skill-root>/assets/fictional_management_facts.json`、`<skill-root>/assets/fictional_hierarchy_config.json`、`<skill-root>/assets/fictional_hierarchy_facts.json` |
| 月度计划达成偏离与同业/同级对标 | `xlsx_management_policy.py` | `management.json --query @q [--xlsx 报告.xlsx]` | `<skill-root>/assets/fictional_management_policy_config.json` |
| 经营管理核心指标看板 | `xlsx_dashboard.py` | `management.json --query @q [--xlsx 报告.xlsx]` | `<skill-root>/assets/fictional_dashboard_config.json` |
| 两份经营宽表逐键逐指标对账 | `xlsx_reconcile.py` | `left.json right.json --query @q [--xlsx 报告.xlsx]` | `<skill-root>/assets/fictional_reconciliation_config.json` |

## 存款到期、存量变动与结构集中度

1. **存款到期分布（`xlsx_maturity.py`）**：
   - 顶层配置键：`sheet`、`columns`（映射账号/借据号、机构、余额、到期日、状态列）、`observation_date`（基准观察日 `YYYY-MM-DD`）、`scope`、`institutions`、`status_mapping`、`buckets`（互斥期限分桶定义）、`cumulative_windows`（如未来 7/30/90 天可重叠累计到期窗口）、`share_denominator`。
   - 边界：仅按基准日与合同到期日客观划分已到期与未来各档到期余额，不预测转存/流失率。
2. **两期存款快照变动（`xlsx_deposits.py`）**：
   - 顶层配置键：`grain`（账户级或客户级）、`left`、`right`（左右表的 `sheet`/`range`/`columns`）、`left_date`、`right_date`、`scope`。可选传入 `--daily` 关联 `xlsx_daily.py` 生成的日均结果 JSON。
   - 边界：将净变动精确分解为“双期存续变动 + 仅右期出现 + 仅左期出现”，如实标注“观测快照出现/消失”，不擅自定性为真实新开户或销户。
3. **存款分类结构与集中度（`xlsx_deposit_structure.py`）**：
   - 顶层配置键：`snapshot`、`date`、`scope`、`concentration_grain`（账户或客户粒度）、`top_n`、`classifications`（活期/定期、对公/零售等显式分类维度）。输出各维度占比及前 N 大集中度，不导出敏感明细清单。

## 日均余额、流量累计与客户结构

1. **日均余额与流量累计（`xlsx_daily.py`）**：
   - 子命令 `average`（含首尾闭区间日历天日均余额）与 `accumulate`（期间发生额累计）。
   - 顶层配置键：`entity_keys`、`columns`、`metrics`、`date_format`、`start`、`end`、`definition_version`、`coverage`（`complete` 要求区间内每个日历日均有记录，缺日即阻断报错，绝不静默用前一日余额补齐；`observed` 仅按实际观测日统计并显式标注覆盖缺口）。
2. **客户结构与产品交叉覆盖（`xlsx_customers.py`）**：
   - 顶层配置键：`left`、`right`、`periods`、`scope`、`institutions`、`ownership`、`categories`（资产/存款分层阈值）、`product_mapping`、`coverage_denominator`、`fact_grain`。
   - 隐私与安全边界：输出仅含聚合户数、分层结构变动与多产品交叉持有计数，严禁在结果 JSON 或 XLSX 中输出客户号/证件号明细列表。

## 机构层级上卷与经营管理宽表

`xlsx_management.py` 从标准化经营事实表构建多期对比宽表（含时点、期间累计、当期变动、同比/环比、完成率与派生比率指标），并内置可选 `<skill-root>/scripts/xlsx_hierarchy.py` 静态机构树上卷：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/run_xlsx_task.py\" --ai-notice <<'JSON'\n{\"script\":\"xlsx_management.py\",\"arguments\":[\"facts.xlsx\",\"--sheet\",\"Facts\",\"--query\",\"@query\",\"--xlsx\",\"经营宽表.xlsx\"],\"output\":\"经营宽表.xlsx\",\"configs\":{\"query\":{\"dimensions\":[\"inst_id\"],\"dimension_labels\":{\"inst_id\":\"机构\"},\"row_dimensions\":[\"inst_id\"],\"fact_grain\":[\"inst_id\",\"period\"],\"metric_column\":\"metric\",\"value_column\":\"val\",\"unit_column\":\"unit\",\"basis_column\":\"basis\",\"record_scope\":{},\"definition_version\":\"v1\",\"period_format\":\"YYYY-MM\",\"metrics\":{},\"missing\":\"reject\",\"precision\":2,\"targets\":[\"2025-03\"]}}}\nJSON\n")
```

- **核心约束**：先核对 `<skill-root>/assets/fictional_management_config.json`（含机构层级上卷时核对 `<skill-root>/assets/fictional_hierarchy_config.json` 的 `hierarchy` 字段：`mapping_version`、`valid_from`、`valid_to`、`levels`、`report_levels`、`nodes`）。叶子机构事实向每个祖先节点只上卷一次，拒绝环路、越有效期期间或重复上报节点；不同单位或不同时间基准（时点余额 vs 期间流量）禁止直接加总。

## 计划偏离对标、经营看板与宽表对账

以下三个下游脚本直接消费 `xlsx_management.py` 输出的经营宽表 JSON，保持口径同源：
1. **月度计划偏离与同级对标（`xlsx_management_policy.py`）**：按 `metric_id`、`periods`、`institutions`、`plan_definition`、`plans` 与 `rank_method` 计算计划完成率、序时进度偏离及可比同级机构排名（具体结构见 `<skill-root>/assets/fictional_management_policy_config.json`）。
2. **经营管理看板（`xlsx_dashboard.py`）**：按 `overview_period`、`metrics`、`ranks`、`trend_metrics` 与显式预警阈值 `thresholds` 生成单页静态核心指标摘要与趋势表（见 `<skill-root>/assets/fictional_dashboard_config.json`）。
3. **经营宽表双源对账（`xlsx_reconcile.py`）**：按 `left_period`、`right_period`、`keys`、`metrics`、`group_by`、`scope`、`tolerance` 与 `precision` 对两份经营宽表 JSON 逐复合键、逐指标核对差异（见 `<skill-root>/assets/fictional_reconciliation_config.json`）。
