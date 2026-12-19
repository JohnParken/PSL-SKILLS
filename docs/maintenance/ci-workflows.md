# CI 门禁与手动探针

主门禁有六个任务。五个 Python 3.12 测试任务固定使用 Ubuntu 24.04 x64 与 Python 3.12.12。升级镜像或解释器前，先在 [GitHub Actions Python 构建清单](https://raw.githubusercontent.com/actions/python-versions/main/versions-manifest.json) 确认目标版本、系统和架构的组合可用，再一起验证五个任务。

`restricted-host-ci.yml` 在 push 和 pull request 上运行结构与文档检查、变更 Python 的 Pylint、标准库与 TL 依赖双层并行回归（`stdlib-regression`、`tl-regression`）、全部 12 个运行包的构建与独立安装验收，以及受限宿主回归。
`structure-and-lint` 直接复用 `tools/precheck.py --lint-only --required-only` 对变更（或全量）Python 启用 E/F/C0103/C0301/C0321，与本地 `tools/precheck.py` 共用同一套模块搜索路径与必过规则。读取预算测试分别使用 ET 与 WPS 两套导入路径，读取成本基准使用 WPS 路径。每组保留独立命令及退出码，汇总时按路径、行、列、消息编号和消息正文去重。同一位置的不同诊断分别保留。Python 源码每行最多 200 个字符，每行一条语句；跳过隐藏目录、`__pycache__` 和符号链接目录。
`structure-and-lint` 在文档检查后、安装依赖前执行 `tools/check_vendored_parity.py --check`，本地预检也将此检查纳入汇总和 JSON 报告；本地可通过 `pyproject.toml` 中的 `lint` 依赖组安装 `pylint==4.0.4`。
`stdlib-regression` 使用 `--jobs 4 --layer stdlib` 并行运行标准库套件，`tl-regression` 安装各 Skill 声明依赖后使用 `--jobs 4 --layer tl` 运行 `et`、`tl-docx`、`tl-pdf`、`tl-pptx`、`tll-xlsx` 及跨技能交接回归。
选择 `--layer tl` 或全量运行时指定 `--include-tl`，上述五个测试目录均须存在。每个缺失目录都会单独记为 `failed`，即使交接测试全部通过，汇总仍会失败并退出非零。
包验收使用 `tools/package_skills.py --write-release-json` 生成 `release.json`，再由 `verify_release.py` 校验刚构建的 ZIP 并调用 `test_skill_runtime_packages.py`，合成夹具来自仓库测试源码。安装第三方依赖的 job 均启用 `setup-python` pip 缓存。
第六个任务 `openeuler-smoke` 在 Ubuntu 24.04 构建 ET、DPS 运行包。先按工作流中的 OCI 索引摘要拉取 openEuler 25.09 的 Linux AMD64 镜像，最多三次，失败后依次等待 10、20 秒。更新镜像时用 `docker buildx imagetools inspect openeuler/openeuler:25.09` 核对索引和目标平台，再单独更新摘要并复验。

验收阶段禁止拉取和联网。仅开放临时解包目录与合成样本的读取和目录遍历权限，两个目录均只读挂载。容器文件系统只读，使用 UID/GID 65534，移除全部 Linux capabilities 并禁止提权。用系统 Python 核对身份、双方自检与 ET 合计。此项不覆盖第三方依赖或真实宿主。

各 job 独立运行并设置超时，同分支新运行会取消旧运行。实际覆盖、跳过和 `not_run` 以运行日志为准。

`stdlib-regression` 获取完整 Git 历史，供读取快照回归访问固定提交。比较基线由 `tools/ci_diff_base.py` 选择。普通 push 比较推送前后的提交，PR 合并检出使用其第一父提交，新分支优先使用与默认分支的共同祖先。首次发布默认分支或新建无共同祖先的分支时，以空树为基线。旧 push 提交缺失时先尝试补取，再使用可用的默认分支共同祖先核对空白，并对全部已跟踪 Python 做 lint。没有可核验的空白基线时仍运行全量 lint，门禁报告空白检查未完成并失败。

四个监听 PR 的专项工作流均固定 Ubuntu 24.04。`wps-public-sample.yml` 和 `wps-readonly-ci.yml` 单项超时 20 分钟，`wps-biff8-audit.yml` 和 `wps-biff8-real-source.yml` 分别为 15、8 分钟。`wps-readonly-ci.yml` 保留基于路径过滤的 PR 回归和手动触发。`wps-biff8-audit.yml` 在相关 PR 上运行 Python 3.11/3.13 的 ET 源码和打包器回归。全仓独立包验收由 `restricted-host-ci.yml` 执行。`wps-biff8-real-source.yml` 和 `wps-public-sample.yml` 按路径在 PR 上分别核对固定 ET/ETT 的保存值、公式缓存和固定 WPS 文档的主文独立解码。手动探针统一从 [wps-manual-probes.yml](../../.github/workflows/wps-manual-probes.yml) 的 Run workflow 选择 `probe`，每次仅运行所选任务。默认的 `read-quality-profile` 使用合成数据。原调用方将 `wps-<选项>.yml` 改为 `gh workflow run wps-manual-probes.yml -f probe=<选项>`。任务使用 Ubuntu 24.04，保留各自超时和来源限制。所有手动探针均关闭 checkout 凭据持久化。三个 `biff8-` 探针先自检 ET，其余六个先自检 WPS。主门禁不调用手动外部样本探针。

| probe | 维护脚本 |
| --- | --- |
| `abc-official-probe` | [wps_abc_official_probe.py](../../tests/probes/wps_abc_official_probe.py) |
| `biff8-builtin-real` | [wps_biff8_builtin_real_source_discovery.py](../../tests/probes/wps_biff8_builtin_real_source_discovery.py) |
| `biff8-gov-et` | [wps_biff8_gov_et_discovery.py](../../tests/probes/wps_biff8_gov_et_discovery.py) |
| `biff8-government-et` | [wps_biff8_salvage_government_probe.py](../../tests/probes/wps_biff8_salvage_government_probe.py) |
| `boc-ccb-icbc` | [wps_boc_ccb_icbc_probe.py](../../tests/probes/wps_boc_ccb_icbc_probe.py) |
| `government-probe` | [wps_government_attachment_probe.py](../../tests/probes/wps_government_attachment_probe.py) |
| `read-quality-profile` | [wps_read_quality_profile.py](../../tests/probes/wps_read_quality_profile.py) |
| `real-failure-diagnostics` | [wps_real_failure_deep_probe.py](../../tests/probes/wps_real_failure_deep_probe.py) |
| `real-resource-profile` | [wps_real_resource_profile.py](../../tests/probes/wps_real_resource_profile.py) |
