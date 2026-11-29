# 复杂工作簿概况目录

TL-XLSX CLI 的 `read --summary` 只返回工作表目录、已知尺寸和计数。命名区域表达式及诊断详情不再进入概况。目录单页硬上限 4 KiB，表多时按 `next_arguments` 继续，名字不截断或重排，末页 null。普通正文分页的默认预算不变。批量查询属于独立协议。

以 [DOJ BJS 原件](https://bjs.ojp.gov/document/BudgetDetailWorksheet.xlsx)（SHA-256 `1cb5e243b90679954b7526b6edc0bcf1d7bf1c786fef8dabe72baa37c23d0268`）对比 38e1776：旧版退出 1，无表名；新版退出 3（保持原有 partial），1,725 B 返回全部 12 张表、614 个命名区域和 269 个诊断的总数。无数据值或详细记录。这是输出治理，不表示底层读表只解析目录。
