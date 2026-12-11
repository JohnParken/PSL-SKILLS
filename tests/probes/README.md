# 独立维护探针

- `restricted_package_smoke.py`：对指定的解压安装目录执行受限宿主冒烟；由 `.github/workflows/restricted-host-ci.yml` 调用。脚本接受安装目录参数，不根据自身位置定位仓库。

以下文件保留在 `tests/` 顶层：`benchmark_read_view_cost.py`、`benchmark_skill_loading.py`、`et_template_compatibility_probe.py`、`wps_abc_official_probe.py`、`wps_biff8_audit_real_samples.py`、`wps_biff8_builtin_real_source_discovery.py`、`wps_biff8_gov_et_discovery.py`、`wps_biff8_name_oracle.py`、`wps_biff8_rejection_inventory.py`、`wps_biff8_salvage_government_probe.py`、`wps_boc_ccb_icbc_probe.py`、`wps_government_attachment_probe.py`、`wps_public_sample_probe.py`、`wps_public_story_oracle.py`、`wps_read_quality_profile.py`、`wps_real_failure_deep_probe.py`、`wps_real_resource_profile.py` 和 `wps_source_oracle.py`。历史审计以原路径和当时文件哈希记录它们；部分还被现行测试、工作流或 Skill 文档引用。迁移脚本需要改写其路径基准或这些记录，因此保留原位。

`benchmark_large_workbooks.py` 被已归档的历史验收快照记录；为保留该快照的原始字节和可追溯路径，也保留原位。上述说明不表示历史哈希与当前脚本一定一致。
