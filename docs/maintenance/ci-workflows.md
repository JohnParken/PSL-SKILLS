# CI 门禁与手动探针

`restricted-host-ci.yml` 在 push 和 pull request 上运行结构与文档检查、变更 Python 的 Pylint E/F/C0103、分层回归、全部 12 个运行包的构建与独立安装验收，以及受限宿主回归。`structure-and-lint` 在文档检查后、安装依赖前执行 `tools/check_vendored_parity.py --check`；本地 `tools/precheck.py` 也将此检查纳入汇总和 JSON 报告。包验收通过 `verify_release.py` 校验刚构建 ZIP 并调用 `test_skill_runtime_packages.py`；合成夹具来自仓库测试源码。各 job 独立运行并设置超时，同分支新运行会取消旧运行。实际覆盖、跳过和 `not_run` 以运行日志为准，不能以本配置宣称 GitHub 或 openEuler 验收已通过。

`wps-readonly-ci.yml` 保留基于路径过滤的 PR 回归和手动触发。以下 12 个历史探针与审计流仅保留 `workflow_dispatch`，不再在 PR 自动触发：

- `wps-abc-official-probe.yml`
- `wps-biff8-audit.yml`
- `wps-biff8-builtin-real.yml`
- `wps-biff8-gov-et.yml`
- `wps-biff8-government-et.yml`
- `wps-biff8-real-source.yml`
- `wps-boc-ccb-icbc.yml`
- `wps-government-probe.yml`
- `wps-public-sample.yml`
- `wps-read-quality-profile.yml`
- `wps-real-failure-diagnostics.yml`
- `wps-real-resource-profile.yml`

手动探针原有的公开来源访问和真实样本限制不变；主门禁不调用这些外部样本探针。手动执行前应核对对应 workflow 及脚本的来源和网络行为。
