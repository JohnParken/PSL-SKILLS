# tl-pdf：读取一份或多份 PDF

Skill 版本 `20261202.1313.1661`。部署命令和最短读取流程见 [正式入口](../../skills/tl-pdf/SKILL.md)，字段、续读和范围见 [读取契约](../../skills/tl-pdf/references/reading-contract.md)。

修订 3 修复表格外曲线坐标判断导致的整页投影失败，文本和可识别表格继续返回，并保留必要的图形读取缺口。修订 2 引入的表格字形去重继续生效。旧游标需按原范围重新读取。

命令行默认返回二维行数组。主入口的模型读取示例选用 `--view compact`，宽表片段可用可逆列掩码减少空占位。表下留白充分、靠页底居中的孤立数字可作为候选印刷页码放到 `footer_number`，引用继续使用物理页。紧凑与标准视图各自续读。

## 读取路径

1. 通过目录相对安全打开读取普通文件，拒绝符号链接、硬链接及越界路径。输入以同一份有界字节快照参与解析和指纹计算。
2. 工作进程离线解析目标文件。概况通过 `pages` 返回页数。内容按物理页投影文本和可识别表格，返回文件名、页码、内容和具体缺口，每份可读文件首个选中页的首块另带 `total_pages`。可读文件的页范围超出文档时，该项以 `page_range_outside_document` 和数值 `total_pages` 返回实际页数；输入超过预算、解析失败、加密或图形扫描缺口保留原有状态。
3. 默认每次输出最多 32 KiB 紧凑 UTF-8 JSON，可调整到 4–32 KiB。长页可拆文本片段和表格行。游标绑定当前文件内容、输入顺序、范围、视图和投影版本。目录和通用解析诊断留在运行时。

参考 Anthropic 的文本及表格任务分流，借鉴 Codex 对文本抽取与视觉复核的区分，以及 MiniMax 的短入口与按任务加载。实现保留 PSL-SKILLS 现有的只读命令、结构与内容边界及独立分发模式。来源见 [Anthropic PDF](https://github.com/anthropics/skills/tree/main/skills/pdf)、[Codex PDF](https://github.com/openai/skills/tree/main/skills/.curated/pdf)、[MiniMax PDF](https://github.com/MiniMax-AI/skills/tree/main/skills/minimax-pdf)。

## 依赖与部署

使用 `pdfplumber==0.11.9`。固定其使用的 `pypdfium2==5.7.0` 以匹配部署组件。过滤纯不可见字形使用 `pdfminer.six==20251230`，与 pdfplumber 声明的版本相同。传递依赖包括 Pillow、cryptography 及其依赖，目标平台须有兼容的 PDFium 运行库。PyPDF2、PyMuPDF 和 ReportLab 未进入读取路径。

独立 ZIP 通过 [显式清单](../../packaging/runtime-manifests/tl-pdf.json) 构建。部署方预装 Python ≥3.10、上述组件和传递依赖到 Skill 内 `scripts/.venv`，并提供 POSIX 路径安全能力。测试、依赖安装和宿主集成均在运行包外。

本地可选回归使用锁定环境：

```console
uv run --locked --group tl-pdf --python 3.12 python -I -B tools/run_skill_tests.py skills/tl-pdf/scripts/test
```

两平台、独立包和公开样本的结果见 [首版验收](../maintenance/tl-pdf/validation.md)。

历史对照在 macOS arm64、Python 3.14.10 上以 16 KiB 预算读取 30 份本地公开样本的首批。标准视图与修改前首批逐字节一致。紧凑视图在保持 629 个表格行的同时，将显式空值从 1,108 个减少到 350 个，返回 40 个候选印刷页码。合计 stdout 从 313,067 字节减至 312,978 字节。

北京理工大学决算、农业银行季度报告和央行在香港发行人民币央票公告的首批显式空值分别从 212 到 34、176 到 24、143 到 0。三份文件均续读到末页。将紧凑表格解码并放回候选页码后，两视图对应的表格、正文及读取缺口一致。计数以 JSON 单元格为单位，本轮未测宿主模型 token 或实际阅读准确率。
