# 维表关联与业务质量规则

仅当任务需要维表补列、业务勾稽或特殊值政策时加载本页。基础命令、ET 完整 JSON 交接与计划结构见 `<skill-root>/references/plan-contract.md`。以下是加入基础计划的 JSON 片段，全部数据留在默认任务目录 `./`。

## 目录

- 维表补列
- 勾稽规则
- 空值、缺期和零分母
- 状态、溯源与验收

## 维表补列

先以关联键查维表属性，再按归属键汇总事实金额，避免把维表同一金额重复累计：

```json
{"lookups":[{
  "id":"accounts_with_org","left":"accounts","right":"customers",
  "left_keys":["C"],"right_keys":["A"],"relationship":"many_to_one",
  "columns":[{"column":"B","as":"所属机构"}],
  "keys":["lookup:所属机构"],"repeated_keys":"aggregate",
  "max_rows":10000,"basis":"账户明细按客户唯一编码补所属机构"
}]}
```

- 最多 16 个 `lookup`，按顺序执行；`left` 可为原始 source 或更早的 lookup，`right` 仅可为原始维表 source。只支持 `one_to_one`、`many_to_one`；右键恒唯一，每侧 1..8 个键，类型单一且左右一致。
- 未匹配事实行、空键、类型不一致或超出 `max_rows`（1..10000，补列后 ≤200000 格）一律拒绝。`as` 为 1..100 字符别名，追加列 ID 为 `lookup:别名`，只作分组属性，不能作为 `measure` 汇总。
- 关联自动核对事实行数、原始类型/值及每个原列数值项数与精确和（`fact_conservation`），并保留左右物理行号。

## 勾稽规则

```json
{"checks":[
 {"id":"balance","kind":"equal","left":"closing_calculated","right":"closing_ledger",
  "scope":"each_target","absolute_tolerance":"0.01","relative_tolerance":"0",
  "basis":"同机构、同期间期初加发生额等于期末","on_failure":"reject","missing":"reject"},
 {"id":"rate_bounds","kind":"range","left":"share_percent","minimum":"0","maximum":"100",
  "scope":"each_target","basis":"占比应在0至100百分数之间"}
]}
```

- 最多 64 个唯一 `id`，合计最多 20000 个观察值。在最终单元格舍入之前执行。`scope` 为 `each_target`、`target_total` 或 `source_total`（仅聚合指标）。
- `equal` 要求两指标单位和期间一致；`range` 仅支持绝对容差。`on_failure` 与 `missing` 默认 `reject`，显式 `partial` 才保留失败/未评估项继续（退出 3）。

## 空值、缺期和零分母

- 聚合 `missing=reject` 默认拒绝空金额；`omit` 忽略空值（整组全空仍拒绝）；`blank` 令含空值组留空。`missing_target=blank` 保留未匹配目标为空。
- 通用 `derived` 可加 `missing=blank` 传播上游空值；零分母留空使用专用 `ratio` 操作（`zero_denominator`/`missing` 分别默认 `reject`，可设 `blank`）：

```json
{"derived":[{"id":"growth","operation":"ratio","numerator":"change","denominator":"prior",
 "scale":"100","unit":"%","period":"2026-10/09","basis":"增量除以上期乘100",
 "zero_denominator":"blank","missing":"reject"}]}
```

- 来源可加 `period_check`（`column` 不能同时在 `source.keys` 中，`expected` 为 1..120 个 `YYYY-MM` 文本，`missing` 为 `reject` 或 `partial`），按实体核对是否缺期。

## 状态、溯源与验收

- 需要将任何空指标写入目标时，模板不得包含公式（防止依赖空值的公式按零重算）。
- 接受的缺期、空值、零分母及失败勾稽均使结果返回 `partial`（退出 3）；结构/关联/覆盖错误退出 1。`audit.json` 保留完整 `source_regions`、`lookups` 守恒、`metrics` 物理行成员与 `checks` 逐项结果。
