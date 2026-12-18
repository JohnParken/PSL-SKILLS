# 表格与仓库回归入口

以下命令从仓库根执行。测试使用独立临时目录，单个 Skill 的测试保留在各自的 `scripts/test/`。跨格式测试与发布检查留在这里，不分发给业务运行包。

| 要验证的行为 | 测试文件 |
| --- | --- |
| 入口加载计划、选路与自检回传 | [加载基准](skill_loading_benchmark.md)、[选路](test_skill_selection_current.py)、[自检](test_check_execution.py) |
| 查询说明、字段一致性、双入口示例 | [查询契约](test_compute_reference_contract.py) |
| 大表分组、日期、分页和差异导出 | [统计与流式核对](test_compute_phase4.py) |
| 多表核对、业务键、分笔核账 | [总分账](test_compute_phase10.py)、[键与快照](test_compute_phase11.py)、[分笔与分页](test_compute_phase12.py) |
| ET 与 XLSX 配合、统计结果回填 | [模板填报](test_et_xlsx_workflow_handoff.py)、[文档交接](test_compute_document_handoff.py) |
| 副本、分发与安装后的功能 | [副本一致性](test_vendored_parity.py)、[打包安全](test_runtime_packager.py)、[独立安装](test_skill_runtime_packages.py) |

在已具备 [项目依赖](../pyproject.toml) 的 Python 3.12.12 环境中运行表格联合回归。文档交接测试还需要 TL-DOCX 依赖。

```sh
python -I -B tools/run_skill_tests.py tests -p 'test_compute_*.py'
python -I -B tools/run_skill_tests.py tests -p test_et_xlsx_workflow_handoff.py
```

单看入口变更时先对照 [加载计划](benchmark_skill_loading.py) 和实际引用。当前快照记录工作区文件，日期化快照保留原基线。按 [CI 说明](../docs/maintenance/ci-workflows.md) 区分手动探针和自动回归。需要盘点本地占用时可用 `du -sh test_workspace`，目录大小和文件日期不能证明其中的样本或回执可删除。
