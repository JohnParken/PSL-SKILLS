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

## 投影修订 4 的追加验收

源码版本 `20261202.2211.5680`。macOS arm64、Python 3.14.10 及固定的三个解析组件执行源码回归 52 项，全部通过。测试覆盖 PDFDocEncoding、UTF-16BE 和 PDF 2.0 UTF-8 批注，表单值继承、旋转及裁剪边界，表单和批注输出预算，表格横向合并，OCR 实际 PDFium 渲染、模拟识别器回传、超时及游标保护。通用打包 13 项全部通过。独立包验收 26 项中 22 项通过，4 项因缺独立的 openpyxl 3.0.7 环境跳过，其中 PDF 独立只读安装用例通过。严格结构检查在排除既有 `__pycache__` 的临时源码副本通过。项目文档、命令示例、人工路由快照和 `git diff --check` 通过。Pylint 4.0.4 的最终 E、F、C0103、C0301 和 C0321 定点检查通过，全量检查还报告常规风格和复杂度提示。

| 公开样本 | 物理页 | 核验结果 |
| --- | --- | --- |
| [中国建筑股份有限公司 2025 年年度报告](https://www.cscec.com/tzzgxnew/dqbg_new/202604/P020260417798519591498.pdf) | 363 | 对照实际渲染页，五个分离的单列栏合为一张表。两年收入、成本和收入分解合计与原页一致。退出 3，保留图像和图形缺口。 |
| [中国工商银行 2026 年半年度报告摘要](https://v.icbc.com.cn/userfiles/resources/icbcltd/download/2026/Announce20260828_5.pdf) | 2 | 两张原有表格、A 股代码及表外小节文字仍可定位。退出 3，保留图形缺口。 |
| [北京理工大学 2025 年度部门决算](https://xxgk.bit.edu.cn/docs/2026-08/56f27888bab544e09ceff67e893b3b8c.pdf) | 5 | 仍可读取收入支出决算总表，核对财政拨款收入 `291,115.98` 和教育支出 `506,557.53` 万元。退出 0。 |

同一 macOS 环境以 `--view compact --pages 1 --max-output-bytes 4096` 检查 30 份政府、银行和高校公开 PDF 的首个物理页，按游标读取至该页结束。17 份退出 0，12 份有图像或图形缺口并返回可用内容，1 份因加密返回 `encrypted_pdf`。全部回复符合 4 KiB UTF-8 字节预算。此组检查核对状态和分页，语义逐项核对范围为上表。

openEuler 25.09 aarch64、非 root 用户、Python 3.11.13 的临时独立环境执行相同的 52 项源码回归，全部通过。在该平台构建 ZIP，确认 10 个成员、CRC、两份新增运行模块及测试和缓存排除规则。在只读安装和只读任务目录，用部署解释器槽和空 PATH 执行 `--check`，退出 0。读取合成纯图像 PDF 时默认退出 3 并给出 `images_unread`。

同一独立安装包用 Tesseract 5.5.0 与 `tessdata_fast` 4.1.0 的简体中文、英文语言数据执行 `--ocr chi_sim+eng --pages 1`，退出 0。识别出了样本标题、`营业收入 123456`、金额 `52000` 和编号 `A107`，将 `52000` 所在行的中文标签错读为英文字母。改用仅中文时该行金额也有错读。故障试验指定一个有效语言和一个缺失语言，退出 3，仍保留可用的 OCR 文字及 `ocr_language_unavailable`。读取前后核对输入 SHA-256 及任务目录清单一致。真实 DeepAgents 选路、模型工具回传和不同质量的扫描文档准确率未实测。

## 投影修订 5 的追加验收

源码版本 `20261202.2303.3815`。macOS arm64、Python 3.14.10 与 openEuler 25.09 aarch64、Python 3.11.13 分别运行 PDF 源码回归，各 78 项通过。macOS 默认 Python 3.9.6 的入口自检返回 `unsupported_execution_environment`。通用打包 13 项通过，独立包套件 PDF 用例通过，旧版 XLSX 的 4 项因缺独立解释器环境跳过。清洁源码副本的严格结构检查、命令示例和 Pylint 的 E、F、C0103、C0301、C0321 定点检查通过。仓库全量文档与选路快照检查发现独立的 `general-writing` 版本和指纹漂移，本次核对确认 `tl-pdf` 的版本、链接和登记指纹一致。

用中国建筑 370 页年报复验长文路径。`--outline` 在未找到内嵌书签的情况下从物理第 3 页返回“第八节 财务报告”及印刷页 `132`。不提供目标页码，全文按“公司财务报表主要项目注释”和“营业收入和营业成本情况”两词搜索，命中物理第 `363` 页。以 4 KiB 预算续读 12 批，最大实际 stdout 3,374 字节。该页的 `--details` 返回印刷页 `225`、单位“人民币千元”、2025 与 2024 年各自的收入和成本列及四个合计金额。将 `--render` 的局部 PNG 交由本地图像查看工具，核对了年份、列名与合计行。原件来源和校验见修订 4 记录。

openEuler 构建并解压独立包，检查 13 个成员及 CRC，并在只读安装和只读任务目录验证部署解释器。空 PATH 下默认自检与局部 PNG 通过。对一份三页的纯图像合成 PDF，用 Tesseract 5.5.0 和中英文 `tessdata_fast` 4.1.0 实跑局部 OCR，游标分两批覆盖 1–3 页。验证行坐标位于裁切范围、每行带有置信线索、裁切外的文字未进入结果、三页金额去掉识别空格后与源图一致。三个标题和第一页编号有误读。原件 SHA-256 和任务目录清单一致。真实 DeepAgents 选路和二进制图像回传仍待宿主环境实测。

## 投影修订 6 的追加验收

源码版本 `20261203.0429.1018`。macOS arm64、Python 3.14.10 和固定的三个解析组件通过全部 88 项 PDF 源码回归。故障注入确认第 2 页卡住时，第 1 页原文随 `partial` 返回，第 2 页有超时诊断，原游标能续读第 3 页。正常文件中的 1,001 个内联图片对象触发 `image_limit`，同页正文仍可用。合成文件还验证了混合页数、批次超限后的文件隔离、无 PDFium 时的基础读取与无 OCR 时的就绪诊断。语言库枚举使用测试识别器。macOS 默认 Python 3.9.6 自检退出 2，符合最低运行要求。

用中国工商银行 2026 年半年度报告摘要的本地样本读取物理第 2 页，4 KiB 预算下返回 1,812 字节，核对 A 股代码 `601398`，原件 SHA-256 不变。通用打包检查 13 项和 PDF 独立包只读安装验收通过。严格结构检查在排除既有缓存的源码副本通过，Pylint 4.0.4 的 E、F 和 C0103 定点检查通过。仓库级项目文档和人工选路快照仍有既存 `general-writing` 版本和指纹漂移，`tl-pdf` 的版本和入口指纹已单独核对。

openEuler 25.09 aarch64 的 Python 3.11.13 通过 2 项标准库输入预算回归。完整 PDF 回归的隔离环境缺少固定版本解析包的离线缓存，未执行目标平台的完整回归。真实 DeepAgents 的工具选路、退出 3 时的 JSON 回传及二进制图片呈现仍待实测。

## 投影修订 7 的平台探测回归

源码版本 `20261203.1020.4689`。macOS arm64、Python 3.14.10 上，在父进程和工作进程拦截 Python 的 `os.uname()` 并阻断导入 PDFium 的 Python 包装层，正式 CLI 仍返回有效 PNG。无 Tesseract 的 OCR 自检返回 `ocr_unavailable`。模拟宿主拒绝启动工作进程时，基础自检、概况和普通读取均返回 `pdf_worker_unavailable`。进程隔离、超时和资源限额继续适用。

中国农业银行 2026 年第三季度报告的本地样本，其内嵌书签 `RANGE!A5` 映射到物理第 11 页。该页局部复核生成 951 × 841 像素的 RGB PNG，包含非空内容，原 PDF 的 SHA-256 保持一致。openEuler 25.09 aarch64、Python 3.11.13 通过两项输入预算回归。目标平台的完整解析和渲染验收受固定依赖的离线缓存限制。真实 DeepAgents 宿主和 Tesseract 语言包识别本轮未复验。

macOS PDF 源码回归 97 项、通用打包安全回归 13 项，以及清单和只读独立包两项验收均通过。严格结构检查在排除既有缓存的临时源码副本中通过，Pylint 4.0.4 的 E、F、C0103 定点检查通过。`uv lock --check --offline --no-cache` 验证了现有锁定版本和依赖声明。仓库级文档和入口指纹检查仍有 `dps`、`ofd`、`pptx`、`tl-pptx` 的既有基线差异，`tl-pdf` 当前文档和入口指纹已单独核对。
