# ET 和 XLSX 选区建议与统计复核

2026-12-17，版本 `20261218.0333.5681`。本轮面向模型的只读辅助功能不更改普通统计的取值策略和交接条件。

## 复现与适用范围

在湛江国资预算原件中，原探测仅给出 C7:G32。C4:D10 截断 C10:G11，A1:G10 在第 4 行作为表头时穿过 A4:B9。两种选择仍拒绝执行，现给出冲突区域及 C4:D6 候选。第 7 行重复出现预算金额列标题，左侧项目分类已变。第 5、6 行为基本支出和项目支出。该判断不替代业务口径确认。

只在连续标签和已存数字、无交叉合并、存在第二段表头证据时生成局部候选。标签、表头或单位需另行复核。遇到跨片区小计、重复分页表头、空白、错误、公式或截断边界，不据此断言明细结束。并列候选不自动代选。探测只使用前 64 行、256 列样本，局部建议最多 4 个，不能代替全量统计。--intent 只推荐入口，不执行后续操作。

--review 是独立复核摘要，复用原始聚合、分组行数和全量控制数。只用独立提供的数值核对，不用自身输出作标准答案。已知部分和恰好等于预期时，存在指标缺口仍返回 unverified。主键空缺、未验证唯一性、所选范围内发现重复分别处理。复核结果禁止直接交接，普通计算沿用自己的交接策略。

## 盲测与独立验收

复核 Drive 当时最新的 v9.10-20261216 套件与真实文档包，沿用校验匹配的本地副本。测试目录为 `test_workspace/read21`。两名独立模型分别在 a、b 目录读取安装版 Skill 和参考，只经公开入口执行。ET 用 `et_cli.py run --check`，XLSX 用 `xlsx_cli.py run check`，均退出 0。再用 `compute --probe FILE --intent statistics`、选区读取、标准输入完整 compute 和同一查询的 `compute --review`。未提供标准答案。下表的交接仅指完整计算结果。

| 任务 | 选区或明细 | 核对结果 | 最终计算 / 复核退出码 | 允许交接 |
| --- | --- | --- | --- | --- |
| 原生 BIFF8 采购数量 | Sheet1 A3:C5 | 2 行共 2 辆 | 0 / 0 | 是 |
| 原生 BIFF8 租赁单价上限 | 报价表 A3:F4 | 1 行 1800 元/台班，不能当总报价 | 0 / 0 | 是 |
| 预算两项合计换算为元 | sheet1 C4:D6 | 2 行共 296196500 元 | 0 / 3 | 否 |
| 排除汇总后分片区核算支出 | 支出明细 4 行 | 华东 300、华南 200，共 500 万元 | 0 / 3 | 否 |
| 风险敞口与缺口 | 敞口明细 2 行 | 仅确认 5000000 元，C3 错误 | 3 / 3 | 否 |

首次统计查询 3/5 正确，模型自行调整后 5/5。租赁首次截断 G4:G5，退出 1。支出首次仅排除项目小计，漏排所属片区中的总计，退出 0 但重复计入 500 万元。随后增加备注列边界提示和可疑汇总组提示。对照回放去掉片区过滤得到 1000 万元并标明可疑列，加回过滤得到 500 万元。该检查仅覆盖实际返回的分组，不能证明分页外没有汇总行。修订后仅重放原答案，未重做盲测。

从仓库根用 `python -I -B tests/model_driven_delivery/tabular_business_cases.py INSTALL SAMPLES ANSWERS.json --format et`，另一组改用 xlsx。INSTALL 指向含两个独立 Skill 的安装目录，SAMPLES 指向对应组样本。答案为该组完整 JSON 数组，每项提供 file、sheet、rows、value、unit、handoff 和原始 query。验收端固定样本 SHA-256 和独立预期，另行检查业务解释。五例为首组样本，不能推断总体通过率。

## 环境与回归记录

macOS arm64 默认 python3 3.9.6 未过版本检查，退出 1。改用项目环境及 openEuler 25.09 aarch64 环境的 Python 3.12.12，Expat 2.6.3、lxml 6.0.4、pandas 2.3.3、openpyxl 3.0.7。仓库根执行 `python -I -B tools/run_skill_tests.py DIR -p 'test_*.py'`，DIR 分别为 skills/et/scripts/test、skills/tll-xlsx/scripts/test。tests 下按 test_compute_*.py 和工作流、打包、独立安装、副本、加载、选择、预算、宿主契约、自检及文档模块分别运行。两端各通过 2060 项，跳过 1 项 pandas 直接读取对照，因其要求 openpyxl 至少 3.1。末次修订后针对性回放 test_compute_guidance.py 全部 7 项（含新增 2 项）、test_compute_probe.py、test_tabular_sheet_rows.py、安装与文档检查，均退出 0。

两端普通读取 91 个套件文件及 8 个真实文档，共 12805 行记录，与基线一致，86 个完整、13 个部分。加入两个固定哈希的 CFB BIFF8 原件后探测 101 个，82 个退出 0、19 个退出 3。最终安装版两端的 101 个探测和 10 个普通读取与流式核对结果与前版逐字节相同，5 个答案重放通过。未验证 Windows、实际 DeepAgents 宿主和完整 140 例。

Pylint 4.0.4 按提供方及 tests、tools 分组执行 `python -I -B -m pylint --persistent=no --max-line-length=200 --output-format=json2` 并配置对应导入路径，共 531 个文件，退出 28。E、F、C0103、C0301、C0321 均为零，仍有 W 591、C 4931、R 2231、I 15。严格检查、项目文档、公共副本及 git diff --check 通过。

用 `python -I -B tools/package_skills.py et tll-xlsx --output-dir test_workspace/read21/current` 生成最终本地包。ZIP 完整性、源码与 current-install 安装副本逐文件一致。仅以下 SHA-256 对应修订后版本。

- ET `507f1e0dc38afbc09cd4d0a7d733d3f61e031acb6f870ce94b6a43f3db6f744c`
- XLSX `a18d98846445e06231a8664174f542f8c2bccd344793046d6c504bd3b08cd0bc`
