# tl-pdf：读取一份或多份 PDF

Skill 版本 `20261203.1349.4953`。部署命令和最短读取流程见 [正式入口](../../skills/tl-pdf/SKILL.md)，字段、续读和范围见 [读取契约](../../skills/tl-pdf/references/reading-contract.md)。

投影修订 7 将内嵌书签切换到基础解析器。渲染在隔离工作进程中加载固定安装包随附的原生 PDFium 库，省去包装层的平台探测。修订 6 及更早的游标需按原范围重新读取。

命令行默认返回二维行数组。主入口的模型读取示例选用 `--view compact`，宽表片段可用可逆列掩码减少空占位。表下留白充分、靠页底居中的孤立数字可作为候选印刷页码放到 `footer_number`，引用继续使用物理页。紧凑与标准视图各自续读。

## 读取路径

1. 通过目录相对安全打开读取普通文件，拒绝符号链接、硬链接及越界路径。输入以同一份有界字节快照参与解析和指纹计算。
2. 长文用 `--outline` 查书签或前部印刷目录，`--find` 以多个关键词逐页定位。普通读取按物理页返回正文、表格、可见表单及批注。`--details` 补充有依据的表头层级、单位、脚注、续表候选和字段选项。
3. 每次默认最多 32 KiB 紧凑 UTF-8 JSON，可调到 4–32 KiB。游标绑定文件、顺序、范围、命令选项和投影修订，长页按文本、表格行或独立记录切分。
4. `--render --pages N` 输出一个 PNG 给能接收二进制图像的宿主。`--crop` 只处理指定的页面区域。扫描和缺字页用 `--ocr chi_sim+eng --pages 3-5` 离线分批补读，`--details` 可查看识别行的区域和置信线索。

原设计参考 Anthropic 的文本及表格任务分流与 Codex 的视觉复核。本次借鉴 MiniMax 的表单字段巡检，以及其 PDF 入口按正文、扫描和复杂图表选择读取方法的设计。[Anthropic PDF](https://github.com/anthropics/skills/tree/main/skills/pdf) · [Codex PDF](https://github.com/openai/skills/tree/main/skills/.curated/pdf) · [MiniMax 表单巡检](https://github.com/MiniMax-AI/skills/blob/main/skills/minimax-pdf/scripts/fill_inspect.py) · [MiniMax PDF 读取入口](https://github.com/MiniMax-AI/minimax-code/blob/main/packages/local-runtime/assets/skills/pdf/SKILL.md)

## 依赖与部署

使用 `pdfplumber==0.11.9` 和它固定依赖的 `pdfminer.six==20251230` 读取文字、表格、表单、批注和书签。渲染及 OCR 底图通过 CFFI 调用 `pypdfium2==5.7.0` 分发包随附的原生 PDFium 库，使用 Pillow 编码 PNG。CFFI 和 Pillow 已在 CPython 上的 PDF 解析依赖树中，现明确声明为渲染所需组件。`--check` 核对基础读取，`--check-render` 核对原生库，`--check-ocr LANG` 同时核对预装 Tesseract 和所需语言数据。

默认在隔离工作进程中读取。Linux 宿主在创建子进程时返回 `EPERM` 或 `EACCES`，且独立 CLI 已启用内存、硬超时和诊断输出保护时，基础自检和普通读取自动降级到 CLI 进程。正常分页继续使用同一游标，降级进程被硬超时终止时只能使用先前完整回传的批次。图像和 OCR 需要工作进程。 宿主明确禁止创建子进程时，Linux 独立 CLI 的基础自检和每次读取均加 `--no-worker`，保留内存限额、硬超时和输出隔离。

独立 ZIP 通过 [显式清单](../../packaging/runtime-manifests/tl-pdf.json) 构建。部署方预装 Python ≥3.10、上述组件和传递依赖到 Skill 内 `scripts/.venv`，并提供 POSIX 路径安全能力。测试、依赖安装和宿主集成均在运行包外。

只部署文字和表格读取时，在任务目录从预置解释器运行 `tl_pdf.py --check`，确认退出 0 且 stdout 为 `environment-ok`。这个入口只验证基础解析。在 Linux 上，独立 CLI 启用内存和硬超时保护后直接检查，保护不可用时使用隔离工作进程。基础自检可在缺少 `pypdfium2` 时通过。启用单页渲染时使用 `--check-render`，它包含基础检查和原生库加载。部署自检使用 CLI，以免直接导入 `pypdfium2` 触发平台探测。

本地可选回归使用锁定环境：

```console
uv run --locked --group tl-pdf --python 3.12 python -I -B tools/run_skill_tests.py skills/tl-pdf/scripts/test
```

各版本的环境和公开样本结果见 [运行验收](../maintenance/tl-pdf/validation.md)。

历史对照在 macOS arm64、Python 3.14.10 上以 16 KiB 预算读取 30 份本地公开样本的首批。标准视图与修改前首批逐字节一致。紧凑视图在保持 629 个表格行的同时，将显式空值从 1,108 个减少到 350 个，返回 40 个候选印刷页码。合计 stdout 从 313,067 字节减至 312,978 字节。

北京理工大学决算、农业银行季度报告和央行在香港发行人民币央票公告的首批显式空值分别从 212 到 34、176 到 24、143 到 0。三份文件均续读到末页。将紧凑表格解码并放回候选页码后，两视图对应的表格、正文及读取缺口一致。计数以 JSON 单元格为单位，本轮未测宿主模型 token 或实际阅读准确率。
