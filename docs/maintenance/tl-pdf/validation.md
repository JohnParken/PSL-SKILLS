# TL-PDF 首版验收

源码版本 `20261130.1848.1705`。本次回归在 macOS arm64 的隔离 Python 3.12.12 环境，以及 OrbStack 中的 openEuler 25.09 aarch64、普通用户、系统 Python 3.11.13 创建的独立环境运行。两边实测的解析组件为 pdfplumber 0.11.9、pdfminer.six 20251230 和 pypdfium2 5.7.0。macOS 默认 Python 3.9.6 的入口自检按预期退出 2 并报告 `unsupported_execution_environment`。未改系统解释器。

## 合成用例与独立部署

从仓库根运行下列命令，`<python>` 使用各自实际安装了固定依赖的解释器：

```console
<python> -I -B tools/run_skill_tests.py skills/tl-pdf/scripts/test
<python> -I -S -B tools/run_skill_tests.py tests -p test_runtime_packager.py
<python> -I -B tools/run_skill_tests.py tests -p test_skill_runtime_packages.py
<python> -I -S -B tools/run_skill_tests.py tests -p test_skill_selection_current.py
<python> -I -S -B tools/run_skill_tests.py tests -p test_execute_skill_examples.py
<python> -I -S -B skills/skill-development-standards/scripts/check_skill.py skills/tl-pdf skills/document-navigation --strict
<python> -I -S -B tools/check_project_docs.py
git diff --check
```

两平台源码回归各 21 项通过。用手工构造的 PDF 核对裁剪范围、文本绘制模式、多栏、中文相邻词拼接、有线表格和页内次序。多文件错误隔离、实际字节预算、多字节字符拼接、表格行无重漏、游标失效、扫描标记及链接与 FIFO 拒绝均有回归。macOS 通用打包 11 项、独立运行包 25 项、人工路由 8 项和生产命令示例 5 项通过。另以本地 PyMuPDF 生成两份含 AES-256 用户或所有者保护的合成文件，均被读取器拒绝且只返回固定诊断。PyMuPDF 仅在本项生成夹具时使用。

Pylint 4.1.5 在 macOS 隔离环境检查新增脚本、测试和受影响的仓库入口，`--max-line-length=200` 全量检查退出 28，保留 C、R、W 诊断。`--errors-only` 复核退出 0，无 Error 或 Fatal。

在 openEuler 上临时构建 ZIP 并核对 CRC、成员与源码字节。独立解压后以部署槽 `scripts/.venv/bin/python`、空 PATH、只读安装和只读任务目录运行 `--check` 及中文样本第 1 页读取，均退出 0，stderr 为空，原文件内容和任务目录清单未变。ZIP 含 8 个成员，无源码测试和缓存。

## 公开 PDF 核对

| 原件 | SHA-256 | 核对项 |
| --- | --- | --- |
| [2024 年国家统计局政府信息公开工作年度报告](https://www.stats.gov.cn/xxgk/gknb/tjj_gknb/202501/P020250126347265724981.pdf) | `c8af2ea411db04a8d51cff05eae46342fd6ec1264384c758cdb20f0a9f7374d5` | 共 6 页。第 1 页中文标题与第 3 页行政规范性文件的 5、6、24 和原件一致。第 3–6 页有结构化表格及额外图形缺口，行列位置仍是几何推断。 |
| [pdfplumber 公开的背景检查样本](https://raw.githubusercontent.com/jsvine/pdfplumber/v0.11.9/examples/pdfs/background-checks.pdf) | `4f0ae6e017b0e97de211da8fd97316e55bd927af5740d6ce95e1b7b1539f9407` | 作为第二份输入，覆盖其第 1 页，三段连续返回同一表格的 17 行。 |

openEuler 上从独立任务目录依次运行 `tl_pdf.py --max-output-bytes 4096 stats-report.pdf background-checks.pdf`，按结果带 `--cursor` 续读。5 次回复共覆盖两个文件的 7 个物理页，最大一批 4,037 字节。实际语义核对范围为上述标题和行值锚点、页和表格续读覆盖。

## 未验证范围

真实 DeepAgents 工具回传、模型选路、累计 token 和扫描 OCR 未实测。复杂版式与图层的视觉忠实度仍须核对原页。仓库既有加载基准套件有 3 项失败，涉及 ET 静态快照及旧 XLSX 入口断言。

## 投影修订 2 的追加验收

源码版本 `20261130.2047.2924`。macOS arm64、Python 3.14.10、pdfplumber 0.11.9、pdfminer.six 20251230 和 pypdfium2 5.7.0。源码回归 23 项通过，包括合成 PDF 的中英数混排、表线处的跨界词、表外同名内容、归属冲突回退和旧游标拒绝。独立只读运行包的 PDF 用例通过。

原件为工行 2026 年半年度报告摘要，SHA-256 为 `e225367e138ac00dc4991fe704edb9e2e754bc982ea301aa7e0dbe7ae4135d71`。对照本地原页渲染图与 `tl_pdf.py --pages 2 bank_icbc_2026_h1_summary.pdf` 的输出，核对两张表、证券类别和简称、联系地址及表外的 2.2 和 2.3 标题。原有的五处表内重复片段均已从正文消失。命令退出 3，仍报告该页的 `graphics_unread`。

本轮 openEuler 25.09 aarch64 的可用解释器缺少 pdfplumber，修订 2 的 PDF 运行未在该环境复验。真实模型和宿主回传未复验。
