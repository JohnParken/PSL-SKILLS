# ET 与 XLSX 跨列汇总复核和模型盲测

维护版本 `20261218.0353.4704`。本次接续[首轮选区与复核记录](selection-review-20261217.md)，保留原来的 5 例和历史基线。两个独立安装包不依赖本页、仓库验收器或样本。

## 风险和边界

- `compute --review` 在全局筛选及分组键可用性判断之后、汇总与 Top N 之前检查入选行的文字字段。普通与流式统计复用同一检查。按行计数，多列命中只算一行。最多展示 8 个行号，每行最多 4 个字段名。分组字段另列，覆盖所有已构成的组，不含无法确定归属的记录。检查只覆盖查询进入计算的数据，不能推断选区外或缺失字段的内容。
- 支出样本中，按项目编号排除小计后漏掉的第 8 行在所属片区、项目名称两处命中。误计时为 1000 万元，排除后为 500 万元。两种计算模式在取消分组后仍报告相同位置。疑似标签只提示核对，不擅自删除、修正金额或改变普通计算的交接契约。使用者遇到复核警告应暂停交接。全选区的原始表头风险和筛选后的命中数分别保留。
- `verification.equations` 核对指定的加总关系，最多 8 式。每式要求一个总数和 2 至 15 个不同分项，全部使用 sum 指标。独立控制数及等式均使用展示缩放前的控制值。缺口保留 unverified。调用方负责确认各指标的口径、单位和分项互斥性，等式平衡本身无法证明业务正确。
- 连续的末尾备注、说明、附注或备注说明列存在跨界纵向合并时，可以提示排除多列的候选。截断仍然退出 1，不重试或暗中缩小业务区域。真实租赁样本 G4:G5 截断时建议 A3:F4。预算样本两种错误范围的建议均为 C4:D6。

## 样本与复现

[Drive 套件](https://drive.google.com/file/d/1BfP1zZpE198iKf-n4x7poMEZMjpeExUk/view) 为 v9.10-20261216，ZIP SHA-256 为 `11dd7b425b390ea1ff5139cf3d11bb2f9fef5b88c24fcd17143d8f73bd6c2362`。核对 257 项清单。[真实文档包](https://drive.google.com/file/d/19-Ogsu7XHIu7h2eS1zs1FT6c32vqv-eX/view) SHA-256 为 `2f29d2038be992a14f3af95119838de3c9a25b843441258a380937c854f43396`。本地 91 和 8 个文件逐项与压缩包相符。99 个文件的 12805 行普通读取与历史基线逐字节相同，86 个完整，13 个部分。另加[两份政府原件](biff8-gov-real-et-validation.md)的探测共 101 个，82 个退出 0，19 个退出 3。两端探测和 10 项业务核对与上版结果一致。

盲测目录按格式拆分，每组 15 份，和上述读取回归存在重叠。首组五份及答案固定在 [原验收器](../../../tests/model_driven_delivery/tabular_business_cases.py)。新增 22 份套件文件用 openpyxl 独立读取保存值，按指定筛选和 Decimal 汇总，不调用生产统计实现来生成预期。新增 3 份由 BIFF8 记录及 CFB 容器构造，覆盖编号前导零和末行总计。采购、租赁为政府原件。五份二进制均验证 Workbook 的 BOF 为 0x0809、版本 0x0600、类型 0x0005。合成文件与真实样本分列，不把格式覆盖量当成真实文件数。

[扩展答案](../../../tests/model_driven_delivery/tabular_extended_cases.json)各项依次为工作表、金额或数量字段、行数、十进制预期值、原件 SHA-256、筛选字段和条件。历史文件排除总计，其余非空条件按相等筛选，单位沿用原列。可在仓库根用以下命令重建三个二进制夹具，目标目录须不存在。

```sh
.venv/bin/python -I -B -c "import sys,pathlib; sys.path.insert(0,'tests/model_driven_delivery'); import tabular_round; tabular_round.historical_samples(pathlib.Path('test_workspace/new_binary_samples'))"
```

模型仅获任务、安装版入口与样本。答卷保留首个完整计算请求 first_query、first_rc、最终 query、rc、review_rc、file、sheet、rows、value、unit 和 handoff。逐组回放，下例从仓库根执行。验收器区分原样查询与调整过的查询，是否首次正确另查首轮原始输出。新增样本的 handoff 核对模型是否如实传递脚本状态，未为每个文件独立证明交接安全。

```sh
D=test_workspace/read22
for fmt in et xlsx; do
  .venv/bin/python -I -B tests/model_driven_delivery/tabular_round.py "$D/current-install" "$D/$fmt" "$D/$fmt-run/answers.json" --format "$fmt"
done
```

## 首次查询与修订

模型使用上面的盲测版本。首个完整 compute 请求逐一对照已保存的查询、来源哈希、结果行数、数值和筛选条件。ET 有 13 例直接满足要求，两份真实报价原件首次均选到第 8 行，各匹配 5 行。采购数量和租赁上限的有效数值分别只有 2 行和 1 行。采购最初虽返回允许交接，也不能把 5 行当成采购明细数。不能仅凭退出 0 或交接标志推断选区正确。

XLSX 有 7 例直接满足要求。5 例对全部类别分组，目标组的行数和金额正确，但查询总体行数包含其他类别。支出表首个查询保留 3 行汇总，复核指出第 4、7、8 行。预算与风险选区正确，均因 types 误放顶层而退出 1。首查直接满足范围和金额共 20/30，按可从分组中单独提取目标值的宽口径为 25/30，两者均未达到 95%。这批测试为两次独立上下文中各处理 15 份文件，未测自动选择 Skill。模型首轮完成后提示核实查询范围及答卷格式，没有提供正确行数、金额或答案。后续结果不回填首次成绩。

根据盲测中的错误，最终版 `20261218.0359.2221` 在入口说明指定类别如何筛选，提示 types 所属来源，并让错误请求明确返回 sources.f.types 示例，仍以退出 1 拒绝。与盲测版相比，生产代码只有 tabular_compute_query.py 对应的两份副本改变，另更新两个入口和 ET 来源追踪。最终版采用原请求回放，不将其计作又一轮新上下文盲测。

## 最终版复现命令与环境

仓库根的默认 python3 为 3.9.6，版本检查退出 1。另用 macOS arm64 项目环境和 openEuler 25.09 aarch64 的 Python 3.12.12，Expat 2.6.3、lxml 6.0.4、pandas 2.3.3、openpyxl 3.0.7。以下 python 均指受测环境的绝对解释器。运行包安装在 test_workspace/read22 下，盲测为 current-install，最终版为 final-install。ET 和 XLSX 安装入口分开，自检分别运行 et_cli.py run --check 和 xlsx_cli.py run check。计算分别用 et_cli.py compute 和 run_xlsx_task.py compute，保留 -I -B。下列命令从仓库根运行。

```sh
python -I -B tools/run_skill_tests.py skills/et/scripts/test -p 'test_*.py'
python -I -B tools/run_skill_tests.py skills/tll-xlsx/scripts/test -p 'test_*.py'
python -I -B tools/run_skill_tests.py tests -p 'test_compute_*.py'
for group in et_xlsx_workflow_handoff runtime_packager vendored_parity skill_loading_benchmark skill_selection_current model_read_budgets host_result_reading_contract minimal_runtime_checks skill_runtime_packages project_docs; do
  python -I -B tools/run_skill_tests.py tests -p "test_$group.py"
done
python -I -S -B skills/skill-development-standards/scripts/check_skill.py skills/et skills/tll-xlsx --strict
python -I -S -B tools/check_vendored_parity.py --check
python -I -S -B tools/check_project_docs.py
git diff --check
python -I -S -B tools/package_skills.py et tll-xlsx --output-dir test_workspace/read22/final
```

打包复现请使用新的空目录。两个最终 ZIP 逐项核对 CRC、源码、独立安装字节和成员范围。ET 152 项，XLSX 151 项。

- ET SHA-256 `1188ca7fc0be00aa01d21caad1dd986326a61d0719cbc1a440e9ca277937cfd8`
- XLSX SHA-256 `0c0260eec412b01106c766dfca1013e844582f9a90c34e06124b76b95174ef61`

Pylint 4.0.4 以 python -I -B -m pylint --persistent=no --max-line-length=200 --output-format=json2 按技能、tests、tools 分别配置导入路径，覆盖 216、204、90、22 个文件。四组均退出 28，E、F、C0103、C0301、C0321 均为零。W 591、C 4943、R 2255、I 15。核对本次所改模块的诊断，保留其他既有警告和重构建议。未验证 Windows、真实 DeepAgents 宿主或全部 140 个规划样本。

## 验收记录

两端各通过 ET 960 项、XLSX 883 项、跨入口计算 81 项、工作流 17 项、打包与副本 27 项、加载与选择 37 项、预算与宿主及自检 16 项、独立安装 32 项、文档 15 项，共 2068 项。每端另跳过一项 pandas 直接读取对照，因其要求 openpyxl 至少 3.1。按阶段累计，单 Skill 全量在末次错误提示修改前启动。openEuler 首次跨入口测试期间同步了共享查询文件，两个提供方在同一用例读到写入中的代码，均报第 482 行缩进错误。停止源码修改后两端均确认模块长度 24972 字节、SHA-256 为 `77d92b2f739f924554484b2b321f82482a997da978da0829912ce102da95e9bc`，语法解析成功。随后整组 81 项在 macOS 120.635 秒、openEuler 136.403 秒全部通过。不重复计入前轮通过项。

两个最终包的探测和 10 项业务核对与盲测版结果逐字节一致。用独立参考查询验证两端各 30/30，其中新增 25 例各跑普通和流式统计并核对完整组值。此为参考实现验收，不计模型成绩。模型首个请求取自单独保留的原始执行日志。ET 初次组装的答卷误把响应当成请求，原始记录可恢复，另要求按契约提交请求。两份报价原件的有效明细行数需另核实，XLSX 预算分组结果需补单组汇总重放。此类纠正均计入后续验收。

## 最终模型答卷回放

主代理按原任务要求提示核实有效明细与说明行、单组总数及原始请求格式，未披露答案。两端各使用最终安装包、相同 30 份答卷重放完整查询和复核，ET 15/15、XLSX 15/15。核对首查字段与原始日志一致。以下成绩包含纠正，不属于一次完成或新的独立盲测。

| 格式 | 完整统计和复核均退出 0 | 完整统计退出 0 且复核退出 3 | 二者均退出 3 |
| --- | ---: | ---: | ---: |
| ET | 14 | 1 | 0 |
| XLSX | 12 | 2 | 1 |

采购、租赁最终要求业务名称与指标非空，分别 2 行 2 辆和 1 行 1800 元/台班。信贷明细的公式缓存时效未核实，预算和支出涉及业务单位复核，风险敞口 C3 有错误。四例完整计算都不允许自动交接。其余 26 例传递原统计的交接状态。复核摘要全部禁止直接交接。测试没有执行实际填报或发布。模型在各自隔离目录中循环调用公开 CLI，按文件保存首次和最终请求及退出码。手工参考脚本及原始日志在本地测试目录，不随独立包分发。
