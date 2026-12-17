# ET 与 XLSX 筛选和明细统计验收

接续[上一轮 60 例](business-detail-20261217.md)。初始盲测包为 20261218.0430.2519，ET 修复 Sort 后独立构建 20261218.0436.4138。XLSX 保持 20261218.0430.2519。两者均未增加依赖。

## 业务规则

- 全局 where 在原始组合筛选前独立计算前 8 个叶条件。每项保留路径、列名、操作、命中数和未知数。不可将各项命中数相加。超过上限标记 truncated，完整谓词仍正常执行。限定类别、分类、类型、状态、片区结尾的字段，在文本等值条件零命中时最多显示三个互为子串的原值，不更改查询。未实现通用同义词推断。字段有缺口时需要复核。
- `empty_input` 表示没有可检查的输入，`no_match` 表示无命中，`no_joint_match` 表示各已检查条件单独都命中但组合没有结果，`unknown` 表示筛选或分组存在未知行。部分等值分支未命中为 `unmatched_branch`。没有入选行、已检查的空等值分支或某个条件指标排除了全部匹配行时暂停交接。真实零值仍按有效操作数处理。即使查询执行成功也须核实分类词、时间和范围。
- 明细复核识别综合报价、签章、制表人和经办人等说明，满足必备字段的正常记录仍保留。空选区不能确认有效业务笔数。此检查不会改写原表或擅自补齐缺失金额。
- 重放上轮资金台账。将“专项债支出”用作类别时，6 行中命中 0 行，金额 null，提示“专项债”，禁止交接。显式改用原类别后命中 5 行，合计 4150000，保留源表数值单位。普通与流式两种模式均在两端验证。

## 样本选择与证据

重新核对 [Drive 测试套件 v9.10](https://drive.google.com/file/d/1BfP1zZpE198iKf-n4x7poMEZMjpeExUk/view) 和[真实文档集](https://drive.google.com/file/d/19-Ogsu7XHIu7h2eS1zs1FT6c32vqv-eX/view)，版本与上一轮一致。复用上轮 ZIP，对照原件校验 257 条套件摘要及 91+8 份工作簿。另从政府网站下载公开 .et 附件，按哈希去重并核查 Workbook 流。100 个不同哈希包含原有 60 份、20 份新增原生政务 ET 及 20 份新增套件 XLSX。ET 50 份分为真实二进制 29、合成二进制 3、OOXML 18。文件格式不用于推断制作软件。原件不进入运行包。

新增二进制用独立测试解析器读取 BOF、单元格及保存值。按实际列与指定范围用 Decimal 取和或最大值。XLSX 按主表保存值、原始条件与非空目标列独立计算。两份不存在的类别保留 null，另有一份匹配真实零值。题目明确给定筛选值，故不能用成绩证明模型能自动理解任意自然语言筛选。同一模型会话按格式批处理，不是 100 个独立会话。首次计算、复核、修正记录和最终复放分开计量。

| 新增原生 ET 来源 | 目标范围 | 指标 | 保存值核对结果 |
| --- | --- | --- | ---: |
| [赤峰.et](https://czj.chifeng.gov.cn/zzllms_21983/zzllmstzgg/202611/t20261127_2855071.html) | B8 至 B13 | 合计 | 4147 |
| [江门甲.et](https://www.jiangmen.gov.cn/bmpd/jmsczj/zwgk/zdlyxxgk/czzxxx/content/post_3027017.html) | N12 至 N18 | 合计 | 796200 |
| [江门乙.et](https://www.jiangmen.gov.cn/bmpd/jmsczj/zwgk/zdlyxxgk/czzxxx/content/post_3031569.html) | N10 至 N16 | 合计 | 247000 |
| [江门丙.et](https://www.jiangmen.gov.cn/bmpd/jmsczj/zwgk/zdlyxxgk/czzxxx/content/post_3135896.html) | N9 至 N11 | 合计 | 370000 |
| [采购清单.et](https://www.qzlj.gov.cn/zwgk/xwzx/tzgg/202612/t20261211_3351278.htm) | C3 至 C7 | 最大值 | 10 |
| [危房改造.et](https://jsj.zs.gov.cn/gkmlpt/content/2/2550/post_2550838.html) | C4 至 C11 | 合计 | 12.15 |
| [沁源.et](https://www.qinyuan.gov.cn/qyxxgk/zfxxgk/bmxxgk/xzfgzbm/nywyh/zwgksx5/gsgg_72862/202606/t20260629_3180674.html) | E3 至 E6 | 合计 | 120 |
| [二批补助.et](https://jsj.zs.gov.cn/ztzj/gab/gsgg/content/post_2634298.html) | C4 至 C5 | 合计 | 1.98 |
| [环卫.et](https://www.lg.gov.cn/gab/tzgg/content/post_12477059.html) | E3 至 E7 | 最大值 | 180839.87 |
| [消杀.et](https://www.lg.gov.cn/gab/tzgg/content/post_12477059.html) | E3 至 E7 | 最大值 | 47448.12 |
| [投保.et](https://lyj.dg.gov.cn/gkmlpt/content/4/4530/post_4530270.html) | C6 至 C7 | 合计 | 7689.5 |
| [办件.et](https://www.zhanjiang.gov.cn/zjsfw/bmdh/xzfwzx/zwgk/bmwj/content/post_2004263.html) | C4 至 C8 | 合计 | 27973 |
| [晋江中医院.et](https://qzybj.quanzhou.gov.cn/zwgk/zfxxgk/fdzdgknr/qtyzdgkzfxx/202606/t20260611_3299759.htm) | H5 至 H5 | 最大值 | 980 |
| [安海医院.et](https://qzybj.quanzhou.gov.cn/zwgk/zfxxgk/fdzdgknr/qtyzdgkzfxx/202606/t20260611_3299759.htm) | H5 至 H5 | 最大值 | 240 |
| [南安中医院.et](https://qzybj.quanzhou.gov.cn/zwgk/zfxxgk/fdzdgknr/qtyzdgkzfxx/202607/t20260722_3311393.htm) | H5 至 H5 | 最大值 | 190 |
| [海都医院.et](https://qzybj.quanzhou.gov.cn/zwgk/zfxxgk/fdzdgknr/qtyzdgkzfxx/202607/t20260722_3311393.htm) | I5 至 I7 | 最大值 | 640 |
| [洪濑.et](https://qzybj.quanzhou.gov.cn/zwgk/zfxxgk/fdzdgknr/qtyzdgkzfxx/202607/t20260722_3311393.htm) | H5 至 H5 | 最大值 | 180 |
| [金淘.et](https://qzybj.quanzhou.gov.cn/zwgk/zfxxgk/fdzdgknr/qtyzdgkzfxx/202607/t20260722_3311393.htm) | H5 至 H5 | 最大值 | 120 |
| [晋江医院.et](https://qzybj.quanzhou.gov.cn/zwgk/zfxxgk/fdzdgknr/qtyzdgkzfxx/202606/t20260626_3304145.htm) | I5 至 I9 | 最大值 | 1370 |
| [正骨医院.et](https://qzybj.quanzhou.gov.cn/zwgk/zfxxgk/fdzdgknr/qtyzdgkzfxx/202608/t20260826_3322440.htm) | H5 至 H6 | 最大值 | 5000 |

来源链接指向发布页。附件直链、哈希、任务范围和答案见[新增 40 例标准答案](../../../tests/model_driven_delivery/tabular_filter_cases.json)。多份表存在小计或重复表头，坐标只代表题目指定部分。两个平台的普通读取对 126 份文件共返回 13207 行，86 份退出 0、40 份退出 3。保留普通页的 partial，不能由目标金额相符推断整个工作簿完整。

### 办件表专项

首次在工作表 Sheet2 偏移 16383 遇到 0x0090，普通计算给出部分结果，流式拒绝。根据微软 [BIFF 记录号表](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/43684742-8fcd-4fcd-92df-157d8d7241f9) 和 [Sort 结构](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/6f9f7e03-0840-4af2-b5af-d0a8ae37e7f9)，仅在保留位、三个键的长度、编码及末尾边界均验证通过时作为元数据保留，不执行排序。损坏帧仍按未知记录隔离。修复后两端普通与流式统计均返回前五个部门 27973 件。20 份新增原件的两种统计结果均与独立金额或数量相符，复核标志单独保留。

## 复现约定

根目录为本仓库。盲测时每个会话只拿到[公开题单](../../../tests/model_driven_delivery/tabular_filter_prompts.json)中对应格式的一半、隔离样本和独立安装包。每个 compute 题按操作、指标、列、筛选对和业务说明解读，使用完整 compute 和同查询复核。run 题按公开入口逐页读至结束，记录全部参与目标格，最高值题也保留全部候选坐标。禁止向盲测会话提供标准答案或复用旧答案。每题只计一次。各次调用单独保留参数、原始输入输出和退出码。

以下为本轮本地复放入口。D 是本轮隔离工作区，业务原件与答案日志不随安装包分发。P 在 openEuler 上替换为预置项目 Python。对照上一轮同名 60 题沿用全部原断言。首次和最终结果还需核对 calls.jsonl 中的原始请求及证据。下列评分器本身仅核对指定答案批次。

```sh
D=test_workspace/read24
P=.venv/bin/python
for fmt in et xlsx; do
  "$P" -I -B tests/model_driven_delivery/tabular_filter_round.py "$D/post/final-install" "$D/$fmt" "$D/$fmt-run/answers.json" --format "$fmt"
done
"$P" -I -S -B skills/skill-development-standards/scripts/check_skill.py skills/et skills/tll-xlsx --strict
"$P" -I -S -B tools/check_vendored_parity.py --check
"$P" -I -S -B tools/check_project_docs.py
git diff --check
```

其余 13 组命令沿用[上轮回归步骤](business-detail-20261217.md)，D 改为 test_workspace/read24。默认 python3 3.9.6 不满足 3.10 要求。macOS arm64、openEuler 25.09 aarch64 使用各自 Python 3.12.12、openpyxl 3.0.7、pandas 2.3.3 和 lxml 6.0.4。实际 DeepAgents 宿主未验证。

独立包与安装、源码逐文件一致，ET 152 项，SHA-256 为 `56a06ac3751caa973613b6f1b4b94dd2ef676023b12afbc195ac38fba862ce6b`。XLSX 151 项，SHA-256 为 `d71e8f385ae625c9b84caa567e3982ad4e9d77ab4e1be558a953afbe8d99c3f0`。没有上传和覆盖旧包。

Pylint 4.0.4 按 ET、XLSX、tests、tools 分别扫描 216、204、92、22 个文件，每组退出 28。E、F、C0103、C0301、C0321 均为零。其余 W 593、C 4957、R 2290、I 15，涵盖同模块受保护方法调用、复杂度、样式和可选扩展提示。未禁用规则。

## 回归与盲测结果

13 组按最终覆盖去重，每平台共 2076 项，2075 项通过、1 项跳过、0 失败。跨入口统计 87 项、ET 961 项、XLSX 884 项（含 1 项跳过），其余 144 项。pandas 自带读取器对照要求 openpyxl 至少 3.1，项目固定 3.0.7。当前源码及交付包通过严格检查、项目文档、独立安装及 72 份公共运行时代码一致性检查。

- 以文件为单位，首次完整统计查询 72/73，首次普通读取业务答案 24/27。ET 47/50，XLSX 49/50，合计 96/100。探测、分页、单位另记。XLSX 首次探测曾误用 run compute，退出 2 后使用正确入口。风险表第一次金额转换缺 target_unit，退出 1，模型自行修正后仍正确保留 C3 缺口。两端复用同一批模型答案，不能重复计分。
- ET 首批数值答案 47/50。深圳需求表漏算 1 条，3285 应为 3321。环卫和消杀均误取另一工作表同地址的 27.84，正确最高面积分别为 180839.87 和 47448.12 平方米。读取日志中 27 份原生文件的 121 个目标格证据齐全。坐标必须由工作表和格址共同确定。三题均经提示复核。
- 模型提交的首版答案中，XLSX 有 15 项对未标注金额擅自指定“元”，两份深圳表把“个”和“床”都写成“次”。加上这部分单位检查，首版提交有 19 个不同文件需要修正（含同时漏行的深圳需求表）。首版已包含模型自行修正后的风险表。按首次完整查询及首版单位共同计，20 个不同文件需复核。单位检查是阅卷中追加的专项，覆盖固定样本中的金额单位和两份年清洗总量，不是全格式单位准确率。
- 修正单位时曾将支出题的换算单位误作未注明，原有验收器拒绝。最终只修改上述 15 项 XLSX 的单位。支出按万元核对，华东 2 笔 300 万元、华南 2 笔 200 万元。风险表 5000000 元仅是已知值。源文件内容、计算成功和自动交接分别判断。
- 最终两平台各通过 ET 50/50 和 XLSX 50/50。对照首版提交，ET 修正 4 份，XLSX 仅修正 15 份单位。首次完整查询与普通读取按数值和范围合计 96/100，加入本轮专项单位核对后为 80/100。首版提交已经修正风险表，按追加单位要求为 81/100。最终 100/100 包含有提示的纠正，不代表首次无提示可交接。100 份源文件复核哈希均未改变。
