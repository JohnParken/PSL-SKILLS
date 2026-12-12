# 历史验证快照

以下文件从 `tests/` 顶层移动至此，文件内容与原始字节保持一致；它们记录历史基线，不能视为当前版本验收。

- [大表优化验收](large_workbook_optimization_validation_20261107.json)
- [分批发布验证](batched_publish_validation_20261107.json)
- [加载评测验收](skill_loading_validation_20261107.json)
- [读取迭代验收](skill_reading_iteration_validation_20261107.json)
- [加载计划旧快照](runtime_loading_profiles_before_review_451_20261110.json)
- [Skill 选择旧快照](skill_selection_current_cases_before_review_451_20261110.json)

当前回归依赖的快照、被历史证据固定引用的文件与有硬编码路径的探针保留在原位，避免改变测试或历史数据。探针位置与用途见 [`tests/probes/`](../../../tests/probes/)；各手动探针继续按现有工作流使用。

以下日期化报告仍在 `tests/` 顶层：`archive_collision_20261029_2203_2365.json`、`complex_json_templates_20261029_2126_3558.json`、`failure_cleanup_20261029_2101_4877.json`、`prelaunch_final_20261029_2109_3562.json`、`prelaunch_review_20261029_2132_0838.json`、`production_readiness_20261029_20432946.json`、`task_path_audit_20261029_2106_1859.json`、`terminal_cleanup_20261029_20534764.json`、`tool_stability_20261029_2116_5828.json`、`wps_default_suffix_validation_20261104.json`、`wps_docx_official_alignment_20261104.json` 和 `wps_export_contract_validation_20261104.json` 被历史审计按原路径和哈希记录；`archive_notice_validation_20261107.json` 被本目录内的分批发布验证按原路径和哈希记录。

`et_read_pilot_loading_20261118.json` 和 `runtime_loading_profiles_history_20261107.json` 由当前正式回归直接读取，按本轮范围保留原位。这些路径指历史记录或现有测试输入，不表示报告是当前验收结果。
