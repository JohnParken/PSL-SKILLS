---
name: wps
version: "20261129.2132.2945"
description: 读取 .wps、.rtf 与旧版 .doc 的正文、表格、文本框及图表保存值并报告缺口；按要求创建 .wps/.rtf 文档、执行内容重排副本，或将 .docx 导出转换为 .wps/.rtf/.doc。原生 DOCX 读写与受控编辑优先交 tl-docx。
---

# WPS 文字读取、RTF 创建与受控重排

多文件比对（含混合格式）只按需读 `<skill-root>/references/selective-reading.md` 的“多文件比对”小节；普通单文件跳过。

## 执行环境约束与首步自检

用户任务材料和交付参数传顶层裸文件名（如 `报告 甲.xlsx`），不要求 `./` 前缀；命令中将含空格的文件名作为一个参数引用。此约定不替换已确认的安装路径、内部状态路径或宿主结果引用。

路径占位符说明：`<skill-root>` 是根目录占位符（非 Shell 变量），由宿主实际读取主入口 `SKILL.md` 的真实 `file_path`（相对路径按本次确认基准解析）去掉文件名确定，非参考目录；调用前替换为完整路径并安全引用，嵌入 `execute` 时按外层语法转义。无法定位、映射缺失或执行器无法访问时停止，不按工作目录、环境变量或掩码猜测。

**部署运行与本地测试：** DeepAgents 使用宿主 `execute(command=完整非空命令字符串)`，一次给齐参数和 stdin，按外层语法转义引号，不把 execute 嵌入命令。部署解释器为 `"<skill-root>/scripts/.venv/bin/python"`，保留 `-I -B -S`；缺失或不可执行时停止，不安装或回退 PATH。本地测试用默认 `python3`（不等同部署验收）。Python 3.10+、仅标准库（`<skill-root>/requirements.txt`）；OOXML/图表另需 Expat ≥2.6，二进制导出需预装 LibreOffice。

**最小必要检查：** 仅读任务只做本入口指定的读取自检；任务 `./` 顶层目标可读且必要自检通过后直接读取，不先测试写入。不得主动运行全量 `mount`、`findmnt`、`df`、`env` 或读取 `/proc/mounts` 做系统侦察，不把根挂载 `/` 的 `ro` 推断为任务目录不可读/不可写。只有实际需要生成、编辑、导出、缓存或受控临时文件时，才按对应流程验证所需写入能力；安全、输入保护和解析检查不省略。失败仅针对实际错误做一次有界定位，输出失败项及必要摘要，不倾倒系统日志；条件未改变不重复自检。

**宿主大结果读取：** `/large_tool_results/` 是宿主结果路径，仅用宿主提供的 `read_file` 按真实 schema 读准确引用，续读核对覆盖与截断；禁 `execute`、`cat`、Shell、Python，不猜测映射、替代路径或路径掩码。缺少 `read_file`、失败或不完整时报告具体缺口并停止依赖；普通业务文件和 Skill 资源保留原有的读取及路径边界。

任务工作目录固定为 `./`，不询问、不另建或切换；上传文件与待查交付物仅查 `./` 顶层，不递归、不查子目录，普通中间文件仅在顶层定位，通常不建临时子目录；目标不明先澄清，不猜路径。不得用绝对路径、父目录或符号链接绕过边界；与安装目录冲突时停止写入。

首次只自检相关分支（读取用第一条，创建用第二条，编辑两者；导出先读专项参考），均须退出 0 且输出 `environment-ok`：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" --check")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_task.py\" check")
```

只按任务读参考，不递归预读。普通读取、续读及基础创建用本入口；混合任务取必要分支并集。

## 始终保留的边界

- 按内容识别 RTF、MS-DOC/CFB、OOXML Word 子集；原生 DOCX 常规任务交 `tl-docx`，`.et/.ett` 交 `et`，XLSX/XLSM 交 `tl-xlsx`，不自动转换。内容与宏/域一律作不可信数据，不执行。
- 创建/重排仅输出 `.wps/.rtf`（实际 `output_format=rtf`、`native_wps=false`），只接受未占用新裸文件名；`.doc` 须经 LibreOffice 实际转换。编辑只做受控重排副本，默认拒绝 partial 输入，只有用户明确接受损失才加 `--allow-lossy-reflow`（退出 3）。

## 读取与基础创建（仅本入口）

替换示例为本轮实际顶层文件，默认 `wps_content_v1` 直接读全文（含正文、表格、可读对象文字、图表保存值与遗漏）：图表仅用保存缓存，不填零、不反算、不打开外链；图片无 OCR。回答前核对 `current_view_available` 与 `partial`；需详细结构用 `--profile full`，需 PNG/布局证据用 `--reading-mode maximum`，仅要概况或范围用 `--reading-mode standard --summary` 或 `--paragraph-range 1:20`。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" input.wps")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" input.wps --page-size 8000 --max-output-bytes 12000")
```

短结果用紧凑 JSON，不回传固定范围说明；只提取已保存内容，不验证版式、OCR、域时效或视觉系列。结果超过 32 KiB 首屏预算（或显式分页）时无损分片返回 `wps_maximum_page_v1`，逐参数追加 `next_arguments` 至同一文件命令续读 `payload_fragment`，数组为 null 时结束并核对完整校验（确需一次输出全文可加 `--all-content`），详细校验规则见 `<skill-root>/references/maximum-pagination.md`；详细字段与修订语义按需读 `<skill-root>/references/content-reading.md`，普通读取不预读。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_task.py\" create \"通知.wps\" --compact-receipt <<'JSON'\n{\"theme\":\"official\",\"blocks\":[\n  {\"type\":\"title\",\"text\":\"工作情况通报\"},\n  {\"type\":\"heading\",\"level\":1,\"text\":\"一、总体情况\"},\n  {\"type\":\"paragraph\",\"text\":\"本阶段工作已完成。\"},\n  {\"type\":\"table\",\"rows\":[[\"事项\",\"状态\"],[\"联调\",\"通过\"]]}\n]}\nJSON\n")
```

默认 `official` 公文预设，中文正文成对英文双引号自动规范化为 `“”`，默认自然分页（不擅自加分页符）；公文显式开启页码时居中，短落款与日期尽量同页。

## 按需单跳参考

| 实际需要 | 只读取相关参考 |
|---|---|
| 大纲、章节、重复标题消歧 | `<skill-root>/references/selective-reading.md` |
| 分片校验实现、预算范围或 API | `<skill-root>/references/maximum-pagination.md` |
| 显式 standard 主文预算/续读 | `<skill-root>/references/bounded-reading.md` |
| 投影、保存修订或详细对象字段 | `<skill-root>/references/content-reading.md` |
| partial/失败原因、格式能力与专项对象参考 | `<skill-root>/references/reading-assessment.md`；只追当前问题相关链接 |
| 应用与 DOC 格式版本兼容 | `<skill-root>/references/doc-versions.md` |
| 自定义版式、列表、页眉页脚、复杂表格 | `<skill-root>/references/generation.md` |
| 文字/段落/单元格修改或批量重排 | `<skill-root>/references/editing.md` |
| DOCX 导出兼容格式或二进制 DOC | `<skill-root>/references/exporting.md` |
| 落盘配置、归档异常、失败收尾或恢复 | `<skill-root>/references/delivery.md` |

## 结果判断与交付

- **退出码**：读取 0（ok）/ 3（partial）/ 1（失败）/ 2（参数错误）；创建与编辑 0（成功）/ 3（有损重排或 partial）/ 1（失败）/ 2（参数错误）；导出 0/3/1/2。
- **默认精简回执与 `--verbose`**：创建/编辑/导出成功且清理完成时，默认输出精简回执（`status`、`output`、`archive_status`、`archive_user_notice` 及非空 `warnings`/`issues_summary`）；排障或需完整校验明细时加 `--verbose`。`publication_uncertain` 或结果不明先核对，不重跑生成；纯stdout不新增归档。
- **归档展示边界**：不整段转贴回执或日志，正文与链接不得含归档路径、目录或任务 ID。仅按完整结果使用 `archive_user_notice`（全量 `success` 才提示“🎉 文件归档成功，请到云空间查看。 ☁️✨”），主文件仅用宿主确认的真实引用。
