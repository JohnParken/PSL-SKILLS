# CI 门禁与手动探针

`restricted-host-ci.yml` 在 push 和 pull request 上运行结构与文档检查、变更 Python 的 Pylint、分层回归、全部 12 个运行包的构建与独立安装验收，以及受限宿主回归。
`structure-and-lint` 对变更的 Python 启用 E/F/C0103/C0301/C0321，与本地 `tools/precheck.py` 的必过规则一致。Python 源码每行最多 200 个字符，每行一条语句。
两者都将 Skill 的 `scripts` 下含 Python 文件的嵌套目录加入 Pylint 搜索路径。本地预检跳过隐藏目录、`__pycache__` 和符号链接目录。
`structure-and-lint` 在文档检查后、安装依赖前执行 `tools/check_vendored_parity.py --check`，本地预检也将此检查纳入汇总和 JSON 报告。
包验收通过 `verify_release.py` 校验刚构建的 ZIP 并调用 `test_skill_runtime_packages.py`，合成夹具来自仓库测试源码。
各 job 独立运行并设置超时，同分支新运行会取消旧运行。实际覆盖、跳过和 `not_run` 以运行日志为准。

`stdlib-regression` 获取完整 Git 历史，供读取快照回归访问固定提交。比较基线由 `tools/ci_diff_base.py` 选择。普通 push 比较推送前后的提交，PR 合并检出使用其第一父提交，新分支优先使用与默认分支的共同祖先。首次发布默认分支或新建无共同祖先的分支时，以空树为基线。旧 push 提交缺失时先尝试补取，再使用可用的默认分支共同祖先核对空白，并对全部已跟踪 Python 做 lint。没有可核验的空白基线时仍运行全量 lint，门禁报告空白检查未完成并失败。

`wps-readonly-ci.yml` 保留基于路径过滤的 PR 回归和手动触发。`wps-biff8-audit.yml` 在相关 PR 上运行 Python 3.11/3.13 的 ET 源码和打包器回归。全仓独立包验收由 `restricted-host-ci.yml` 执行。`wps-biff8-real-source.yml` 和 `wps-public-sample.yml` 按路径在 PR 上分别核对固定 ET/ETT 的保存值、公式缓存和固定 WPS 文档的主文独立解码。以下 9 个探针由 `workflow_dispatch` 手动触发：

- `wps-abc-official-probe.yml`
- `wps-biff8-builtin-real.yml`
- `wps-biff8-gov-et.yml`
- `wps-biff8-government-et.yml`
- `wps-boc-ccb-icbc.yml`
- `wps-government-probe.yml`
- `wps-read-quality-profile.yml`
- `wps-real-failure-diagnostics.yml`
- `wps-real-resource-profile.yml`

手动探针原有的公开来源访问和真实样本限制不变；主门禁不调用这些外部样本探针。手动执行前应核对对应 workflow 及脚本的来源和网络行为。
