# tl-pdf：读取一份或多份 PDF

Skill 版本 `20261130.2047.2924`。部署命令和最短读取流程见 [正式入口](../../skills/tl-pdf/SKILL.md)，字段、续读和范围见 [读取契约](../../skills/tl-pdf/references/reading-contract.md)。

修订 2 从正文分词候选中移除已被成功输出的表格单元格收录的字形。归属冲突或表格超限时回退到可读正文，并报告缺口。旧游标需按原范围重新读取。

## 读取路径

1. 通过目录相对安全打开读取普通文件，拒绝符号链接、硬链接及越界路径。输入以同一份有界字节快照参与解析和指纹计算。
2. 工作进程离线解析目标文件。概况返回页数。内容按物理页投影文本和可识别表格，仅返回文件名、页码、内容和具体缺口。输入超过预算、解析失败、加密或图形扫描缺口有单独状态。
3. 默认每次输出最多 16 KiB 紧凑 UTF-8 JSON，可调整到 4–32 KiB。长页可拆文本片段和表格行。游标绑定当前文件内容、输入顺序、范围和投影版本。目录和通用解析诊断留在运行时。

参考 Anthropic 的文本及表格任务分流，借鉴 Codex 对文本抽取与视觉复核的区分，以及 MiniMax 的短入口与按任务加载。实现保留 PSL-SKILLS 现有的只读命令、结构与内容边界及独立分发模式。来源见 [Anthropic PDF](https://github.com/anthropics/skills/tree/main/skills/pdf)、[Codex PDF](https://github.com/openai/skills/tree/main/skills/.curated/pdf)、[MiniMax PDF](https://github.com/MiniMax-AI/skills/tree/main/skills/minimax-pdf)。

## 依赖与部署

使用 `pdfplumber==0.11.9`。固定其使用的 `pypdfium2==5.7.0` 以匹配部署组件。过滤纯不可见字形使用 `pdfminer.six==20251230`，与 pdfplumber 声明的版本相同。传递依赖包括 Pillow、cryptography 及其依赖，目标平台须有兼容的 PDFium 运行库。PyPDF2、PyMuPDF 和 ReportLab 未进入读取路径。

独立 ZIP 通过 [显式清单](../../packaging/runtime-manifests/tl-pdf.json) 构建。部署方预装 Python ≥3.10、上述组件和传递依赖到 Skill 内 `scripts/.venv`，并提供 POSIX 路径安全能力。测试、依赖安装和宿主集成均在运行包外。

本地可选回归使用锁定环境：

```console
uv run --locked --group tl-pdf --python 3.12 python -I -B tools/run_skill_tests.py skills/tl-pdf/scripts/test
```

两平台、独立包和公开样本的结果见 [首版验收](../maintenance/tl-pdf/validation.md)。
