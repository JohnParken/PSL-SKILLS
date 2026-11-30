# 创建与编辑公式输入及默认列间距验收

源码版本 `20261130.2103.3618`。在 macOS arm64 的项目 Python 3.12.12 和 Expat 2.6.3 上执行创建与编辑，组件为 openpyxl 3.1.5、pandas 2.3.3。使用 LibreOfficeDev 26.8.0.0.alpha0 的 Calc 导出 PDF，并用 Poppler 和 PDF 字形坐标复核实际页面。

源样本 `test_workspace/real_render_check_20261130/icbc_dividend_and_pboc_tools.xlsx` 的 SHA-256 为 `c1d3751b6f0718767a6f9296a0170ef111cbf31a3f03f9a2b60878ecab962226`。从本地源样本保留两张表的值和单位，通过 `run_xlsx_task.py` 分别提交字面值规格及显式公式规格。原实现运行成功，C4、C7 和第二张表的 B5 保存为字符串类型且无输入告警。修订版以同一规格运行时，精简回执的 `input_warnings` 给出三处位置、总数及改用 `formula` 的提示。

显式公式样本保留三个公式及数值缓存 1105.93、8000、62496。修订后的金额列在 Calc 中显示 1,105.93 和 8,000.00。本样本对人数列显式指定整数千分位，显示 62,496。使用相同源数据与渲染设置，对比修订前已用显式公式的样本，五处数字至右侧说明的字形间隙由约 2.0 pt 增至约 9.5 pt。两张工作表各占一页，表格内容完整可读。

macOS 上 TL-XLSX 源码回归 476 项、table-workflow 能力接口回归 80 项、独立运行包写入和回读用例及通用打包检查 11 项通过。严格 Skill 检查在无历史缓存的源码副本通过。Pylint 未报告 Error 或 Fatal，保留 Convention、Refactor 和 Warning 诊断。

目标 openEuler 25.09 aarch64 的系统解释器未提供 openpyxl 和 pandas，本轮未在该环境执行 TL-XLSX。未验证 Excel 或金山 WPS 表格客户端、DeepAgents 回传及云归档。
