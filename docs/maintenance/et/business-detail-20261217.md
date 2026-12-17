# ET 和 XLSX 有效明细与统计口径验证

版本 `20261218.0409.4132`，接续[上一轮 30 例](summary-review-20261217.md)。验收工具和答案仅在仓库测试侧使用。

## 如何判断笔数

- `matched_rows` 表示查询匹配行数。数值指标的 `valid_rows` 表示有可用操作数的行数。二者都不能单独证明业务笔数。无条件整行 count 与无条件 sum、mean、min 或 max 同查时，如果有效行数不同，普通计算保留原值，报告 `row_count_differs_from_metric` 并暂停自动交接。条件指标允许有不同分母。
- `compute --review` 对筛选后、分组汇总前的入选记录只分类一次，最多给出 8 条异常样例。未声明必备字段时，用无条件操作数或可观察行提供线索，`valid_business_rows` 为 null。指定必备字段后，零可用，空白不满足要求。必备字段有缺口、筛选或分组无法确定时，笔数保持未知。分类不改变原始计算，也不证明未选区域没有遗漏。
- 独立验收笔数需同时声明 `quality.required_fields` 和 `verification.detail_rows`。若入选记录仍有非候选行或相关缺口，比较为 unverified。应复查异常及筛选条件，不能用排除错误行的方式凑数。复核页本身不可用于自动交接。
- 原采购、租赁查询各匹配 5 行。采购仅 2 行有数量，租赁仅 1 行有单价。两种执行方式均阻止按 5 笔交接。原始租赁单价上限的单位为元/台班，无法由此推算结算总额。

## 样本与独立对照

本轮核对 [Google Drive v9.10 套件](https://drive.google.com/file/d/1BfP1zZpE198iKf-n4x7poMEZMjpeExUk/view) 和[真实业务文档集](https://drive.google.com/file/d/19-Ogsu7XHIu7h2eS1zs1FT6c32vqv-eX/view)，复用上轮相同版本的本地 ZIP。SHA-256 分别为 `11dd7b425b390ea1ff5139cf3d11bb2f9fef5b88c24fcd17143d8f73bd6c2362` 和 `2f29d2038be992a14f3af95119838de3c9a25b843441258a380937c854f43396`。校验套件 257 项及提取文件字节。另从本地归集的[公开政务原件记录](edge-real-samples-20261112.json)按 SHA-256 核对 7 份新增 ET，检查 CFB Workbook 流 BOF 的记录号、版本、子流类型分别为 0x0809、0x0600、0x0005。该证据确认 BIFF8 格式，不能据此识别制作软件。

60 个不同文件保留上轮 30 题，新增 21 份套件样本、工行招聘和建行机构两份 XLSX、7 份政务 ET。ET 共 9 份真实 BIFF8、3 份合成 BIFF8 和 18 份 OOXML。XLSX 共 30 份。新增 OOXML 用独立 openpyxl 保存值和 Decimal 按业务条件核算，二进制按测试侧记录解码及固定坐标核算。模型不可读答案，评测按原件哈希、表、指标、范围证据、笔数、结果及交接状态复放。

| 新增原生表 | 独立证据 | 核对口径 |
| --- | --- | --- |
| 宁夏乡村振兴资金分配 | D16:D19 | 盐池、隆德、泾源、彭阳 4 县，合计 32538 万元，按保存缓存复核 |
| 宁夏乡村振兴绩效目标 | D9:D24 | 16 条三级指标 |
| 张掖普通高中招生计划 | D7:D19 | 13 所学校，总计划 10987 人 |
| 安溪县医院、安溪县中医院价格 | J5:J8、I5:I7 | 分别 4 项和 3 项，最高列示价格 2350 和 1080，计价单位须逐项查看 |
| 深圳服务需求、服务报价 | E3:E6、E13:E15 | 年清洗总量分别按“个”和“床”筛选，4 项 3321 个、3 项 66 床。空报价无法计算金额 |

两端对上述 7 份原件分别用普通读取、普通统计、流式统计和复核页验证。宁夏资金表流式查询另显式声明纵向合并文本列。完整普通页均报告 partial，选定指标的值与行数一致。普通读取答案保留禁止交接，不推断整个工作簿完整。91 份套件、8 份文档集、7 份原生 ET 共返回 12935 行，86 份退出 0，20 份退出 3。两平台内容一致，旧 99 份逐项与上一轮一致。另核对 108 份探测输出和 10 项既有业务语义对照。上述集合互有重叠，不累加为独立样本。

## 复现步骤

从仓库根目录执行，工作目录为 `/Users/yangxuezhen/git/PSL-SKILLS`。本地默认 python3 3.9.6 未满足最低版本。macOS arm64 和 openEuler 25.09 aarch64 分别使用 Python 3.12.12、openpyxl 3.0.7、pandas 2.3.3、lxml 6.0.4。以下 P 在 Linux 替换成虚拟机已验收的项目解释器。D 为本次隔离目录，解包后各安装根与样本分开。无需把业务原件加入版本库。

```sh
D=test_workspace/read23
P=.venv/bin/python
for fmt in et xlsx; do
  "$P" -I -B tests/model_driven_delivery/tabular_detail_round.py "$D/final-install" "$D/$fmt" "$D/$fmt-run/answers.json" --format "$fmt"
done
for skill in et tll-xlsx; do
  "$P" -I -S -B skills/skill-development-standards/scripts/check_skill.py "skills/$skill" --strict
  "$P" -I -B tools/run_skill_tests.py "skills/$skill/scripts/test" -p 'test_*.py'
done
"$P" -I -B tools/run_skill_tests.py tests -p 'test_compute_*.py'
for group in et_xlsx_workflow_handoff runtime_packager vendored_parity skill_loading_benchmark skill_selection_current model_read_budgets host_result_reading_contract minimal_runtime_checks skill_runtime_packages project_docs; do
  "$P" -I -B tools/run_skill_tests.py tests -p "test_$group.py"
done
"$P" -I -S -B tools/check_project_docs.py
git diff --check
```

ET 安装包 152 项，SHA-256 为 `cb719fe68a3ddd98b44c5981199935ab7b4bc331f0078fb60e5465d5a236fda6`。XLSX 安装包 151 项，SHA-256 为 `2ed50a09bb5a058659da5c8397f50af8416dd39a12574f361072533b6f1eeb13`。压缩包、独立安装和源码逐文件核对。未发布或覆盖历史包。

Pylint 4.0.4 按 ET、tll-xlsx、tests、tools 分别扫描 216、204、91、22 个 Python 文件。四组均退出 28，E、F、C0103、C0301、C0321 均为零。其余 W 591、C 4950、R 2274、I 15，包含导入、命名以外的样式、复杂度及可选扩展分析提示。未降低门槛以消除退出码。

## 两端回归与盲测记录

两平台各运行 2072 项，2071 通过、1 跳过、0 失败。跨入口统计 84 项、ET 960 项、XLSX 884 项（含 1 跳过）、跨入口交接 17 项、其余 9 组 127 项。跳过的是 pandas 自带读取器对照，它要求 openpyxl 至少 3.1。两端用同一批模型答案离线复放，不能当成两轮独立盲测。

两个独立模型会话各处理 30 份，仅通过已安装 Skill 的公开入口读取样本。按文件计分，不按指标、工具调用或分页次数计分。初查定义为首次完整统计请求，或普通读取题的首次完整分页链与其证据。探测、预览及后续修正分别记录。ET 首查 21/23 道统计题通过，另 7 道普通读取题证据齐全，XLSX 首查 29/30。合计 57/60（95%）。这是文件级首次查询命中率，不能推断 60 次独立会话的首次交付成功率。

- 采购初查将“综合报价（元）”作为自定义汇总标签，被明确拒绝。经预览后改按明细范围。专项债台账初查把“专项债支出”当作类别，得到空集合，复查原文字段后改为“专项债”。这两项由模型自行修正。空集合可在执行层合法返回，交接标志无法验证用户意图，仍需核对筛选词及独立预期行数。
- 两份医院题首次按条数和价格拆成了两项输出，归并同一文件时核对条数与 rows 一致，原始坐标和价格未变。ET 最终每文件一项，两端均为 30/30。
- XLSX 支出初查的公式策略与金额转换不兼容。模型首次修正得到 500 万元，华东 300 万元、华南 200 万元，仍缺各片区分组行数。严格验收保留 29/30。另有 V9-LAB-ED 仅取主表“待办”两条非空金额，共 50 万元，已明确不合并“已办”。风险表 C3 的错误保留，5000000 元只代表已知金额。
- 经主代理明确要求按片区分组后，只更新支出题。按同一个支出金额 sum 分组，华东、华南各 2 笔，分别 300、200 万元，共 4 笔 500 万元。完整计算退出 0，复核退出 3，业务语义需复核，禁止自动交接。两端最终均 60/60。按业务证据计，模型自行修正后为 59/60，分组补测有提示，不能计入首次通过。医院答案另有一次合并输出格式的提示，合并前后业务证据一致。
