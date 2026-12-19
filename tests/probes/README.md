# 独立维护探针

- `restricted_package_smoke.py`：对指定的解压安装目录执行受限宿主冒烟；由 `.github/workflows/restricted-host-ci.yml` 调用。脚本接受安装目录参数，不根据自身位置定位仓库。

WPS 和 ET 的 15 个 `wps_*.py` 维护脚本现位于此目录。原 `tests/<文件名>` 对应 `tests/probes/<文件名>`，历史报告保留当时的路径和指纹。手动选择及自动门禁见 [CI 说明](../../docs/maintenance/ci-workflows.md)。公开来源探针涉及联网，离线回归使用合成样本。

`tests/` 顶层保留读取与加载基准、大表基准以及 `et_template_compatibility_probe.py`。独立安装测试仍以 `test_skill_runtime_packages.py` 发现，按文字、表格和通用场景分组，共用一套只读安装夹具。
