# 项目结构与精简运行包

本页以已确认的仓库根目录为基准，是项目维护说明，不随 Skill 安装。单个 Skill 内部组织仍遵守 [开发规范](../skills/skill-development-standards/SKILL.md)，没有放宽安全、依赖、输出路径、归档或失败清理契约。

## 项目分层

- `skills/<name>/`：唯一业务源码、运行参考、模板和许可；测试依规范保留 `scripts/test/`。
- `docs/maintenance/<name>/`：历史样本证据、维护审计与测试报告。运行说明保留必要的当前能力/限制，维护文件不变成必需运行依赖。
- `tests/fixtures/docx/`：跨 Skill 使用的七个既有 DOCX 样本，原字节不变。ET 来源清单和固定预期移至 `docs/maintenance/et/`，维护脚本及 CI 同步定位。
- `packaging/runtime-manifests/` 为每个 Skill 列出独立分发的文件。DPS 的清单包含两个容器分支和各自的依赖。新增文件先分类，再纳入运行包。
- `tools/`：统一构建、自检和回归工具。OFD 专用打包命令是兼容入口，复用同一构建实现。
- `dist/runtime/`：本地已生成的 ZIP 与发布清单；`dist/archive/`：保留历史 ZIP，不覆盖原字节。整个 `dist/` 不纳入 Git；包文件名中的版本须与当前 `SKILL.md` 分别核对，已有包不必然对应当前源码。
- `docs/validation/`：重组基线、历史包指纹和当前验收记录。旧证据保留原日期/版本结论，不伪装为本轮重跑。

## 保留与排除

`tl-` 前缀 Skill 可按需使用第三方组件；运行包保留依赖声明，部署环境按其版本和条件提供组件。`tll-xlsx` 固定依赖 `openpyxl==3.0.7` 和 `pandas==2.3.3`。包内自有代码自包含不等于第三方组件已随 ZIP 安装，不应把依赖声明当成已安装证明；独立验收须使用具备声明依赖的解释器。其他 Skill 的原有依赖边界不变。

运行包包含入口、声明依赖、当前启用的正式脚本、任务参考和必需静态资源。业务 Python 不压缩改写、不删兼容接口、不把运行时移到仓库共享目录。运行时不依赖仓库测试、维护资料或相邻 Skill 的私有模块。

纯指导的 `document-navigation` 仅分发 `SKILL.md`，不创建空脚本目录或依赖清单。导航可独立加载和报告缺口，实际文档操作需宿主另外提供所选格式 Skill；格式包不依赖导航。其维护场景和证据位于仓库 `docs/maintenance/document-navigation/`，不随包分发。

业务包排除源码 `scripts/test/`、缓存和已移出的历史材料。当前发布包含 12 个 Skill。归档和临时文件清理通过业务包内入口提供，`tools/artifact_lifecycle/` 仅用于维护随包副本。两个有意保留的例外：

- 银行写作全部21个文件都是业务参考，保留完整内容，不为数字缩小删功能。
- 开发规范的业务就是检查和维护 Skill，其流程要求自身回归，因此保留唯一自测文件，4文件整包发布，不篡改规范来消除引用。

OFD 运行包只含读取入口及所需模块和参考资料。生成器、生成参考、字体和示例保留在源码供维护，归档入口已移出 OFD。私人 `assets/user_fonts/` 不读取、不发布。PPTX内嵌形状定义、字体度量、引擎许可，XLSX模板与可运行示例，以及有文件交付的 Skill 所需生命周期副本和来源记录均随相应包分发。

## 构建

输出目录必须位于仓库的 `skills/` 源码树之外。即使只打包一个 Skill，也不能把 ZIP 或 `release.json` 写入其他 Skill、其子目录或指向这些位置的符号链接。统一打包工具会在创建目录前检查输出位置。

使用已确认满足环境要求的 Python，从仓库根执行：

```console
python3 -I -S -B tools/package_skills.py
python3 -I -S -B tools/package_skills.py --output-dir dist/runtime/release-review --write-release-json
python3 -I -S -B tools/package_skills.py tl-docx tll-xlsx --output-dir dist/runtime/review
python3 -I -S -B tools/package_skills.py document-navigation
python3 -I -S -B tools/package_skills.py tl-docx
python3 -I -S -B tools/package_skills.py tl-pdf
python3 -I -S -B tools/package_skills.py tll-xlsx
python3 -I -S -B tools/package_ofd.py dist/runtime/ofd-review.zip
```

输出名为 `<name>-runtime-<Skill version>.zip`，顶层为对应 Skill 名称。传入 `--write-release-json` 时会以相同的防覆盖、防符号链接方式在 `--output-dir` 写出 `release.json`，便于直接交给 `tools/verify_release.py` 验收。目标必须不存在，禁止覆盖旧包；默认统一工具会创建输出目录。兼容OFD命令的输出父目录需已存在。安装时完整解压对应顶层目录，不混入另一个版本或将维护测试复制进去。

构建拒绝未分类源码、缺失清单成员、路径越界、符号链接运行文件、重复成员和私有字体发布；缓存不进入包。输出固定ZIP元数据、排序和压缩级别，同环境同源码可重现；构建后核对CRC、成员清单及源码快照逐字节一致。ZIP压缩字节可能随Python/zlib版本变化，不把跨环境压缩哈希视为业务差异。

`tll-xlsx` 的完整源码位于 `skills/tll-xlsx/`，运行清单以平铺的显式文件列表发布该目录内获准分发的文件，并排除 `scripts/test/` 与缓存。该清单不使用 `shared_runtime`，运行包不依赖其他 Skill 的源码。兼容旧接口名称和协议标识保留在本包内。部署解释器单独预装固定依赖。

构建不执行业务验收，成功不代表所有功能或视觉效果已验证。默认全量构建先检查所有输入/已有输出，再逐包发布；发生磁盘错误时已成功发布的包保留，不谎称整批原子成功。

维护 TL-PPTX 发行文件时，先审阅实际变更及来源记录，再同步 `references/tl-release-integrity.json` 的成员哈希和 `scripts/tl_release_integrity.py` 的清单固定摘要。验证器自身条目按固定摘要归零的规则计算。重建后用独立安装测试验证原包可通过门禁，以及增删或修改发行文件会被拒绝。

## 公共运行时副本

[副本检查与同步工具](../tools/check_vendored_parity.py) 用 Python 标准库检查仓库中的整文件副本。各 Skill 随包分发自己的副本，由包内入口加载。归档与清理的维护源位于 `tools/artifact_lifecycle/scripts/`，六个核心文件见[来源清单](../tools/artifact_lifecycle/upstream.json)。

| 模块 | 源头及副本 |
| --- | --- |
| `archive_delivery.py`、`artifact_files.py`、`output_location.py`、`router_config.py` | ET、PPTX、TL-DOCX、TL-PPTX 平铺逐字节复制。TLL-XLSX 的 `scripts/_artifact_runtime/` 和 WPS 的 `scripts/_wps_artifact_runtime/` 使用下述子包变换。 |
| `controlled_cleanup.py`、`cleanup_task.py` | TL-PPTX 平铺逐字节复制。TLL-XLSX 和 WPS 的两个子包使用下述变换，ET 平铺的 `controlled_cleanup.py` 也使用同一变换。 |
| `lifecycle.py` | TL-PPTX 平铺逐字节复制，来源另见其 `references/cleanup-upstream.json`。 |
| `tabular_compute.py`、`tabular_compute_query.py`、`tabular_compute_result.py`、`tabular_formula.py`、`tabular_xml_isolation.py`、`tabular_business.py`、`tabular_units.py`、`tabular_period.py`、`tabular_context.py`、`tabular_drawing.py`、`tabular_guidance.py`、`tabular_sheet_rows.py`、`tabular_cell_values.py` 等共享统计与读取模块 | 以 TLL-XLSX 为源，ET 逐字节复制。 |
| `tabular_result_input.py` | 以 TLL-XLSX 为源，ET、TL-DOCX、WPS 逐字节复制。 |
| `pptx_ai_notice.py` | 以 PPTX 为源，TL-PPTX 逐字节复制。 |

子包变换在模块文档字符串后加入 `from __future__ import annotations`，把已知同包模块的 `from` 导入改为相对导入，并移除 `archive_delivery.py` 和 `cleanup_task.py` 的入口解析器 `description=__doc__` 参数。工具从源文件生成期望字节，对副本全文比对。TLL-XLSX 和 WPS 顶层的 `scripts/archive_delivery.py` 是各自的入口转接脚本。DPS 从 WPS 移植的部分代码由其[来源检查](../tests/test_dps_runtime_sources.py)覆盖。

```console
python3 -I -S -B tools/check_vendored_parity.py --check
python3 -I -S -B tools/check_vendored_parity.py --check --target skills/et/scripts/tabular_result_input.py
python3 -I -S -B tools/check_vendored_parity.py --sync --target skills/et/scripts/tabular_result_input.py
python3 -I -S -B tools/run_skill_tests.py tests -p 'test_*vendored*.py'
```

默认执行只读检查。`--target` 可重复，省略时覆盖全部已声明副本。退出码 `0` 表示一致或同步完成，`1` 表示只读检查发现缺失或漂移，`2` 表示未知目标、无效清单、受保护路径或读写错误。生产脚本目录出现同名的新副本时，先在工具中明确其归属再执行同步。检查输出列出缺失项或有界的统一差异。

实际同步前按开发规范确认改动范围和目标路径上的现有编辑。`--sync` 在支持目录锁、描述符相对操作和原子交换的 Linux 或 macOS 文件系统运行。它先锁定仓库并准备全部候选，再逐项发布。缺失目标采用不覆盖的创建方式，已有目标经原子交换校验实际被替换的文件。发现并发编辑时尝试恢复原路径，无法确认恢复时保留恢复文件并报告路径。发布阶段失败会列出已更新和待处理项，可用 `--check` 核对后重试。运行同步期间应暂停不参与目录锁且已打开文件的编辑进程。代码同步后的来源摘要、Skill 版本、运行清单及 TL-PPTX 发行完整性数据，按对应 Skill 的维护流程检查和更新。既有生命周期与独立分发测试继续核对这些来源记录和运行时边界。

## 验证与维护

自动门禁覆盖与手动探针触发清单见 [CI 门禁与手动探针](maintenance/ci-workflows.md)。

对含 `release.json` 的完整发布目录（可用 `tools/package_skills.py --output-dir <dir> --write-release-json` 生成），使用该批次的源码验证目录和 [发布验证器](../tools/verify_release.py)。发布目录可作为位置参数或通过 `--release-dir` 传入。验证器根据 `packaging/runtime-manifests/*.json` 文件名确定预期包集合，拒绝重名、缺项和额外包，再检查 ZIP 哈希、成员数量和路径，最后启动独立安装验收。合成夹具由源码侧的测试构造器提供，安装目录中的 Skill 文件来自发布 ZIP。历史批次应使用对应的清单、夹具源码和验收环境。

```console
python3 -I -S -B tools/run_all_tests.py --report-dir docs/validation/new-test-run
python3 -I -S -B tools/run_skill_tests.py tests -p test_runtime_packager.py
python3 -I -S -B tools/run_skill_tests.py tests -p test_verify_release.py
python3 -I -S -B tools/run_skill_tests.py tests -p test_skill_runtime_packages.py
python3 -I -S -B tools/check_project_docs.py
```

全量回归按 Skill 分进程，另跑仓库跨技能套件与PPTX适配器；报告目录必须是新目录。零发现、导入错误和测试失败不得算通过，跳过数单独记录。受影响源码测试仍可用 `tools/run_skill_tests.py skills/<name>/scripts/test` 运行。

TLL-XLSX 源码回归使用已预置 `openpyxl==3.0.7` 和 `pandas==2.3.3` 的项目 Python 3.12 环境。独立包验收可设置 `TLL_XLSX_TEST_PYTHON`，指向另行安装这两个精确版本的 Python 绝对路径。

仓库的 ET 跨表交接回归使用 TLL-XLSX 维护解释器，以 `-I -B` 执行 `tools/run_skill_tests.py tests -p test_et_xlsx_workflow_handoff.py`。

独立安装验收从 ZIP 解压到互不相邻的只读安装，非 root 实际尝试写入并确认拒绝。业务工作目录另建，标准库入口保留 `-I -S -B`，TL 依赖入口使用 `-I -B`，均清空 PATH。核对源码、ZIP、安装文件前后哈希。直接业务进程使用 Python 审计钩子拒绝仓库及未声明其他包读取。workflow 和 TL-PDF 的解析子进程不继承审计钩子，独立包验收仍核对实际入口和安装文件。

覆盖生成/读取/编辑、ET 保存值和 partial、OFD 与 TL-PDF 只读、PPTX 原生生成、生命周期归档清理、组合依赖缺失，以及包内严格路径闭包。以预装对应锁定组件的维护解释器用 `-I -B` 启动独立验收，依赖未安装的条目会报告跳过。真实原生 ET、Word/WPS/PPT 视觉、真实模型自动选技能、云空间同步和其他平台仍须分别验收。源码目录的既有缓存可能触发严格检查警告，所有运行包必须无缓存并通过严格检查。

## Python 模块拆分后的清单

[文件行数维护](python-file-limit.md) 为 OFD、DOCX、ET、XLSX、PPTX 的职责模块同步显式白名单，检查器随规范包分发。原 CLI/API 入口保留，必须完整安装运行清单，不再将单个入口脚本误当完整部署单元。既有 ZIP 与历史验收不改写；本轮独立安装测试临时构建新包并核对只读、空 PATH 及无源码依赖。

## 当前结果

本节保留分发整理时的历史基线、包大小和验收结果，不作为后续版本的重复验收。DOCX 字体编辑路由、格式差异保护及保留维护的当前范围见 [TL-DOCX 编辑契约](../skills/tl-docx/references/edit-copy.md)。

本轮验收基于 `e86522e` 加本轮工作树变更，证据生成时尚未提交；后续分批提交与推送状态以 Git 历史和远端 SHA 为准。详细大小与SHA256见 [10包发布记录](validation/runtime-release-20261109.json)，完整回归见 [2368项汇总](validation/restructure-tests-final-20261109/summary.json)，[源码完整性](validation/restructure-integrity.json) 记录255份正式Python未改与原包/样本保护。

- macOS 27.2 arm64，Python3.13.12/Expat2.6.3：全部2368测试通过，0失败、0跳过；包含DOCX421、ET480、OFD152、PPTX100、WPS447、XLSX401、生命周期17、开发规范31、仓库316和PPTX适配器3。
- 最终合集另在Debian13.6/Linux x86_64、非root uid1000、Python3.12.14/Expat2.8.3完成11项隔离验收（0跳过）及5项验收器边界测试，十个内部包和外层合集SHA一致；见 [Linux汇总](validation/runtime-linux-summary-20261109.json)。未把合成ET或预期partial宣称为完整原生格式支持。
- 对最终实际ZIP在Mac另跑SHA校验与11项隔离验收全部通过；十个发布包严格检查全部通过。源码ET/WPS只因原有缓存产生严格模式警告，保留记录，不称源码全量strict通过。
- 第一轮仓库回归发现静态加载快照已过期，旧快照保留在history后刷新，第二轮全部通过；这不是宿主token测量。夹具迁移遗漏也已修复，最终无跳过。
- 修改的Python AST检查通过，超过200字符的一处既有行保持AST等价换行；Pylint未安装，未宣称全量lint通过。
- 合计压缩8,560,938→7,840,957字节，减少8.4%；展开17,284,333→14,827,539字节，减少14.2%。OFD字体占总包主体，完整保留。

| Skill | 旧ZIP字节 | 新ZIP字节 | 缩小 |
| --- | ---: | ---: | ---: |
| artifact-lifecycle | 32,432 | 28,452 | 12.3% |
| bank-writing | 90,082 | 90,082 | 0% |
| docx | 459,195 | 295,752 | 35.6% |
| et | 434,611 | 238,851 | 45.0% |
| ofd | 6,084,411 | 6,042,483 | 0.7% |
| pptx | 528,963 | 494,379 | 6.5% |
| skill-development-standards | 24,903 | 24,903 | 0% |
| table-workflow | 53,304 | 50,817 | 4.7% |
| wps | 380,726 | 217,403 | 42.9% |
| xlsx | 472,311 | 357,835 | 24.2% |

以上比较对象为保留的20261108.0102.2369完整包。旧 [DOCX验收](docx-runtime-contract-validation.json) 保持其原版本，不替代全体新包验收。Windows、真实客户端视觉与宿主集成未验证；Linux结论仅限独立记录中实际运行的范围。

ET 和 TLL-XLSX 运行包各自显式分发其获准的计算模块和查询参考。独立包内的 ET 计算核心记录来源及文件摘要，TLL-XLSX 从自身源码清单发布完整运行模块。ET 的可选 lxml 由部署方另行供给。
