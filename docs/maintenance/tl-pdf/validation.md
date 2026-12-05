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

## Linux 拒绝创建工作进程时的基础读取

源码版本 `20261203.1241.2280`。在 OrbStack 的 openEuler 25.09 aarch64 中以普通用户验证独立 ZIP，部署解释器为 Python 3.12.12，使用锁定的 PDF 解析和渲染依赖。临时验证程序给 CLI 加载 seccomp 过滤器，并独立确认创建子进程收到 `EPERM`。

- 限制生效时，`--check` 返回 `environment-ok`，概况返回 11 页。正文、表格和第 9–11 页续读结果与正常工作进程逐字节一致，两批分别为 793 和 232 字节，均在 4 KiB 预算内。
- 读取中国工商银行 2026 年半年度报告摘要的物理第 2 页，正常和降级结果逐字节一致。输出为 1,791 字节，含 A 股代码 `601398`，以退出 3 保留 `graphics_unread`，文件 SHA-256 一致。符号链接输入仍被拒绝。
- seccomp 同时拒绝 `setitimer` 时，自检和正文读取均以退出 2 返回 `pdf_worker_limits_unavailable`。禁止创建工作进程时，渲染、OCR 及其自检以 `pdf_worker_unavailable` 停止。允许创建时，渲染输出为 27,548 字节的 PNG。此验证环境未预置 Tesseract，常规 OCR 自检返回 `ocr_unavailable`。
- seccomp 单独拒绝 `uname` 时，直接导入 `pypdfium2==5.7.0` 在 `pypdfium2_raw` 的 `platform.system()` 调用处触发 `EPERM`。同一限制下，独立安装包的渲染自检与 PNG 输出通过，OCR 自检能报告 Tesseract 缺失。内核同时拒绝 `uname` 和创建子进程时，安装包的基础自检、正文和表格读取通过，结果与仅禁止 `uname` 时逐字节一致。

源码回归在 openEuler 通过 110 项，跳过 1 项非 Linux 测试。使用 macOS arm64 的依赖环境 Python 3.14.10 通过 104 项，跳过 7 项仅 Linux 测试。openEuler 回归确认预置的更低地址空间限额继续生效、解析器原生输出被隔离、内核 `SIGALRM` 能终止卡住的降级进程。两平台的独立安装回归各通过 1 项。通用打包安全测试 13 项、严格结构检查、项目文档和人工选路指纹检查通过。macOS 默认 Python 3.9.6 的基础自检返回 `unsupported_execution_environment`。

当前真实 DeepAgents 宿主的部署路径、策略与结果回传尚未实测。临时依赖部署和 seccomp 过滤仅用于验收。

## 禁止 uname 且允许子进程的部署自检

源码版本 `20261203.1255.0361`。审查仓库随包入口、打包清单和独立安装验收，部署自检均经公开 CLI 调用。补齐部署和首次渲染所用的完整 `--check-render` 命令。

在 openEuler 25.09 aarch64 的 OrbStack 虚拟机上解包独立 ZIP，在包内 `scripts/.venv` 预置 Python 3.12.12 和锁定依赖，以普通用户在独立任务目录运行。seccomp 只限制 `uname`。对照确认 `os.uname()` 返回 `EPERM`、直接导入 `pypdfium2==5.7.0` 失败，同一限制下带 `start_new_session=True` 的子进程成功启动。另一轮将 `uname` 设为触发即 `SIGSYS`，确认测试路径无此调用。

- `--check` 和 `--check-render` 在两种规则下均退出 0，stdout 为 `environment-ok`。含正文和四行表格的合成 PDF 退出 0，逐项核对内容。
- 工商银行 2026 年半年度报告摘要物理第 2 页的中文正文、证券资料表和联系人表通过核对，A 股证券代码为 `601398`。两种限制与未加限制时的 1,799 字节 JSON 逐字节一致，退出 3 并保留 `graphics_unread`。原件 SHA-256 一致。
- `--render --pages 2` 退出 0，输出 1,191 × 1,684 像素的有效非空 PNG。两种限制与未加限制时的 306,931 字节 PNG 逐字节一致。目检标题、表格行列及中文正文和页脚可辨识。

openEuler 与 macOS 的 PDF 独立安装回归各通过 1 项。macOS 另通过平台探测拦截回归、严格结构检查、项目文档检查和人工选路指纹检查。本轮的临时独立安装用于 openEuler 验收。外部生产 DeepAgents 的部署钩子与工具回传未验证。

## 部署 ZIP 与临时 DeepAgents 宿主验收

从源码 `20261203.1255.0361` 构建 `dist/20261202-2202/tl-pdf-runtime-20261203.1255.0361.zip`。ZIP 含 15 个清单成员，大小 60,566 字节，SHA-256 为 `e41db6f0c4b83b663510d02157123be3edfec2ac42bb5b50cb504a1ba7737f54`。独立核对 CRC、清单和源码字节一致性。通用打包安全回归 13 项及 macOS PDF 独立安装回归 1 项通过。

在 openEuler 25.09 aarch64、Python 3.12.12 的临时环境解包该 ZIP，并使用本地源码 `7764f1f8d` 构建的 DeepAgents 0.7.25 执行。真实 `create_deep_agent` 图加载安装包的 Skill，通过 `LocalShellBackend` 运行固定工具调用序列。采用本地确定性驱动，验收范围为 Skill 加载、宿主工具执行和模型输入中的工具回传。运行工具前加装仅针对 `uname` 的继承式 seccomp 规则。对照调用确认 `os.uname()` 返回 `EPERM`，带 `start_new_session=True` 的子进程可启动。

- `execute` 运行部署版 `--check-render`，退出 0 并回传 `environment-ok`。普通合成 PDF 读取退出 0，正文和四行表格逐项核对。
- 工商银行 2026 年半年度报告摘要物理第 2 页读出标题、证券资料和联系资料两张表，并核对 A 股代码 `601398`。保留 `graphics_unread` 和退出 3。DeepAgents 在完整的 JSON 后附加退出状态，原 PDF 的 SHA-256 一致。
- 宿主的 `execute` 将 `--render --pages 2` 输出保存到临时任务目录，随后由 DeepAgents 的 `read_file` 把 `image/png` 内容块传到模型输入。内容块解码字节和渲染文件一致，PNG 为 1,191 × 1,684 像素、306,931 字节，已目检。

本轮 7 个宿主工具调用均通过相应断言。以上为临时实例的宿主验收，未使用外部模型或上线服务。

## Pylint 清理与纯读取自检

源码版本 `20261203.1331.0401`。基础 `--check` 和文字、表格读取不加载渲染模块。单页渲染与 OCR 仍按各自子命令加载可选能力。将启动、等待和超时恢复职责分开，保留隔离进程、硬超时、固定诊断及分页行为。裁剪校验明确核对坐标数量，可见文本布局缓存支持清理后重建。

- Pylint 4.1.5 与 Astroid 4.4.0 复查 20 个运行及测试文件。全量按 200 字符行长运行，诊断由 204 条减至 173 条，剩余 Warning 22、Convention 51、Refactor 100，退出 28。E/F、C0103、C0301 和 C0321 专项为 0，退出 0。解析器的脱敏兜底与必要的延迟导入按运行边界保留。
- macOS arm64 / Python 3.14.10 源码回归 105 项通过、7 项 Linux 专用测试跳过。openEuler 25.09 aarch64 / Python 3.12.12 源码回归 111 项通过、1 项非 Linux 测试跳过。两平台各通过 1 项 PDF 独立安装回归。
- openEuler 的验证解释器没有 `pypdfium2` 分发包及其 Python 模块。seccomp 禁止 `uname`，允许启动子进程。已交付 ZIP `20261203.1255.0361` 与本轮源码的 `--check` 均退出 0，回传 `environment-ok`。合成正文及表格验证通过。工商银行半年报摘要物理第 2 页两张表和代码 `601398` 核对通过，保留 `graphics_unread`。渲染自检以 `pypdfium2_missing` 退出 2。

宿主回传的通用失败文案无法定位实际失败环节。部署解释器、依赖和工作进程错误按原始 stderr 固定诊断区分。现有历史 ZIP 保留本次修改前的版本。

## 基础自检与工作进程启动解耦

源码版本 `20261203.1339.0816`。Linux 独立 CLI 在启用内存限额和硬超时后直接执行 `--check`。该入口验证基础解析所需的组件，无需启动子进程或加载渲染能力。进程内保护不可用时继续尝试隔离工作进程。

- 在 openEuler 25.09 aarch64 / Python 3.12.12 的独立安装中，验证环境缺少 `pypdfium2`，seccomp 禁止 `uname`，并设置一旦尝试创建子进程就触发 `SIGSYS`。对照命令触发 `SIGSYS`，部署版 `--check` 则退出 0、stdout 为 `environment-ok`。在相同规则下移除 `pdfplumber`，自检退出 2、stderr 为 `pdfplumber_missing`。
- 仅拒绝设置定时器时，自检通过隔离工作进程完成。同时拒绝设置定时器和创建工作进程时，返回 `pdf_worker_limits_unavailable`。工商银行半年报摘要物理第 2 页的普通工作进程读取与受限降级结果逐字节一致，涵盖正文、两张表及 `graphics_unread`。
- openEuler 源码回归 113 项通过、1 项非 Linux 测试跳过。macOS 源码回归 105 项通过、9 项 Linux 专用测试跳过。两平台的 PDF 独立安装回归各通过 1 项。Pylint 必查项、严格结构、项目文档、人工选路指纹及差异检查通过。

发布 ZIP 位于 `dist/20261202-2239/tl-pdf-runtime-20261203.1339.0816.zip`，含 15 个运行成员，CRC 与清单核验通过。发布 ZIP 与 openEuler 验证 ZIP 逐字节一致，SHA-256 为 `cd0caece9777bdcccb86c7b3efa2837fb2ee04931c6a906896f61489c7a0de80`。本轮验证范围为 openEuler 独立安装及 macOS 回归。

## 禁止创建子进程的基础读取

源码版本 `20261203.1349.4953`。Linux 独立 CLI 支持 `--no-worker`，基础自检和读取直接在当前 CLI 进程内执行。该入口验证地址空间上限、内核硬超时和输出隔离，沿用文件保护、输出预算和续读游标。

- 在 OrbStack 的 openEuler 25.09 aarch64 和 Python 3.12.12 上以普通用户验证独立 ZIP。安装环境无 `pypdfium2`。seccomp 拒绝 `uname`，并令任何子进程创建尝试触发 `SIGSYS`。对照程序触发 `SIGSYS`，`--no-worker --check` 退出 0 且返回 `environment-ok`。
- 在相同规则下读取中国工商银行 2026 年半年度报告摘要的物理第 2 页。正文、证券资料表和联系人表与隔离进程结果逐字节一致，核对 A 股证券代码 `601398`，退出 3 并保留 `graphics_unread`。原件 SHA-256 一致。
- 分别禁用设置内存限额、启动硬超时和复制输出描述符。`--no-worker` 均退出 2，stderr 首行为 `pdf_worker_limits_unavailable`，次行分别为 `memory_limit_unavailable`、`hard_timeout_unavailable`、`output_isolation_unavailable`。组合 `--check-render` 返回 `pdf_worker_required`。

openEuler 源码回归 120 项通过、1 项非 Linux 测试跳过。macOS arm64 / Python 3.14.10 源码回归 107 项通过、14 项 Linux 测试跳过。两平台各通过 1 项 PDF 独立安装回归。改动脚本与回归文件的 Pylint E、F、C0103、C0301 和 C0321 检查通过。

发布 ZIP 位于 `dist/20261202-2249/tl-pdf-runtime-20261203.1349.4953.zip`，含 15 个运行文件。发布 ZIP 与 openEuler 验证 ZIP 逐字节一致，CRC 和清单通过，SHA-256 为 `92c0a88d4114e1ec0183d7ce26abe4c8d3b0caccef59c05879d04811ab5eb4d5`。本轮未连接用户的实际宿主。
