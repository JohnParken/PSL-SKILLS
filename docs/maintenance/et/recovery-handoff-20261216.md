# ET 第二阶段读取与 XLSX 交接验收

本次验证使用 ET 与 tll-xlsx `20261216.2058.1824`。保留原件的 `partial` 和遗漏提示。判断统计是否可用时，核对实际使用的字段和来源。只有具备完整证据的请求可继续。

## 业务结果

| 场景 | 验证结果 |
| --- | --- |
| 公开 ET/ETT 样本与 ET `20261216.2020.3381` 对比 | Balance_Sheet.ett 717 格、Schedule.ett 343 格、Telephone_List.ett 3,976 格、newfile.et 0 格。逐表比较名称、格址、类型、保存值、缓存状态一致。原件 SHA-256 不变 |
| 15,000 行合成明细，经解压后的 ET 包执行 compute | 编号 001，每行金额 0.10，备注列每行缺缓存、说明列隔行缺缓存。22,500 处缺口记录成 7,501 段。按编号汇总为 1500.00，退出 0。改用说明列求和退出 3，标明 D3、D5 等位置。原件未变 |
| 75,000 次解析器缺口标记 | 交错连续列和稀疏列共 15,002 段，能区分 E29999 和 E30000。另测超过 65,536 段时整表保护 |
| 绘图故障 | 合成 BIFF8 分片内形状损坏，前后保存值仍可用。损坏根、可执行子记录、身份冲突和不明记录边界仍报告风险 |
| 图形业务说明 | 在分离的安装与任务目录中运行 ET 包，两平台均能查到 BIFF8“填报口径：按季统计”与 DrawingML“填报口径：单位万元”。前者带记录偏移和对象 ID，后者锚点 B3。单独分页、检索与长文本重组另有回归 |
| 独立 ZIP 配对 | 备注列缺公式缓存，金额 12 和 30 合计 42，回执证实仅使用 B 列，主件与归档副本字节相同。整本复制即使带元数据确认参数仍被阻止 |
| 直接交接、模板编辑与统计结果 | 核验筛选、维表关联、按键汇总、已有金额累加、计算文件摘要与范围。依赖缺口、证据冲突、隐藏数据和不匹配请求均有拒绝用例 |

## 运行条件与命令

从仓库根执行。开发机为 macOS arm64，默认 Python 3.9.6 低于检查器要求。使用项目 `.venv/bin/python` 3.12.12，lxml 6.0.4、openpyxl 3.0.7、pandas 2.3.3。测试命令使用 `-I -B tools/run_skill_tests.py <目录> -p '<模式>' --machine-result`。目标 openEuler 25.09 使用 Python 3.11.13 与相同 ET 源码。

| 平台与目录 | 模式 | 通过 | 跳过 | 失败 |
| --- | --- | ---: | ---: | ---: |
| macOS skills/et/scripts/test | test_*.py | 882 | 0 | 0 |
| macOS skills/tll-xlsx/scripts/test | test_*.py | 713 | 1 | 0 |
| macOS tests | test_et_xlsx_workflow_handoff.py | 14 | 0 | 0 |
| macOS tests | test_compute_document_handoff.py | 2 | 0 | 0 |
| macOS tests | test_runtime_packager.py | 15 | 0 | 0 |
| macOS tests | test_skill_runtime_packages.py | 30 | 0 | 0 |
| openEuler skills/et/scripts/test | test_*.py | 878 | 4 | 0 |

macOS 跳过 pandas 自带读取器对照，该读取器要求 openpyxl 至少 3.1。openEuler 缺少可选 lxml，跳过其专用用例，未安装 openpyxl、pandas，未在该平台验证 XLSX。未测试生产宿主、用户故障原件或全部 WPS 图形变体。原有 XML 安全、原件资源、选区与公式缓存限制继续生效。

## 源码和运行包

```sh
.venv/bin/python -I -S -B skills/skill-development-standards/scripts/check_skill.py skills/et skills/tll-xlsx --strict
.venv/bin/python -I -S -B tools/check_project_docs.py
.venv/bin/python -I -S -B tools/check_vendored_parity.py
git diff --check
.venv/bin/python -I -S -B tools/package_skills.py et tll-xlsx --output-dir dist/20261216-2058
```

以上检查通过。重新打包应选未占用目录。Pylint 4.0.4 检查本轮 32 个 Python 文件，按 Skill 配置导入路径，`--persistent=no --max-line-length=200 --disable=all --enable=E,F,C0103,C0301,C0321` 无诊断。完整诊断仍有样式、复杂度和未使用导入等提示。共享运行时代码核对 45 份，差异 0。

| 运行包 | 文件数 | SHA-256 |
| --- | ---: | --- |
| et-runtime-20261216.2058.1824.zip | 123 | `dce7abf3b5eba0b2ca35ae7c399d17448477c563266d14f1a0a014ca96927dd3` |
| tll-xlsx-runtime-20261216.2058.1824.zip | 121 | `8d1b6ad9178b6828c4eb3fa86f11cc672b749094fd0fc6c0725388a318975b0f` |
