# LibreOffice 后端导出规范

## 导出原理与机制

可选后端调用系统已有的 LibreOffice `MS Word 97` 过滤器，要求输出真正的 MS-DOC/CFB 字节。不是金山原生 WPS 生成器，也不保证任意文档转换保真。任务输入输出位于默认任务工作目录 `./`；建议使用带候选校验的公开入口：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/export_wps.py\" convert \"input.docx\" --output \"output.doc\" --backend libreoffice --verify-read --ai-notice")
```

脚本使用 `--headless --convert-to "doc:MS Word 97"`，为每次调用创建独立输出目录及 UserInstallation 配置目录；取得 `.doc` 候选后通过现有有界 CFB/MS-DOC 读取器核验，再原子发布到 `.doc` 或兼容 `.wps`。仅换后缀、检查 CFB 魔数或发现旧目标文件均不能证明转换成功。

## 依赖与失败处理

1. 依次检查明确指定的可执行路径、SOFFICE_PATH／LIBREOFFICE_PATH、PATH 和已实现的常见安装位置。不得安装软件或联网补依赖。
2. 自检检查 Python 与后端可用性；发现可执行文件和版本信息不代表转换或客户端验收通过。
3. 保留转换进程的实际 stdout、stderr 与退出码；超时不伪造退出码。候选缺失、格式不符或结构失败时不发布，保留已有目标。临时目录仅由本次调用清理。
4. 只有显式指定 `--backend libreoffice` 才查找及启动 LibreOffice。启动被宿主拒绝时报告失败。如接受 RTF 内容，另用 `--backend rtf` 并指定 `.wps` 或 `.rtf` 文件名。

## 回执与验证边界

真实 MS-DOC 候选的 `output_format=ms_doc_subset`、`binary_doc=true` 只表示实际字节格式与支持的读取子集已核验。来源或候选返回 partial 时导出也返回 partial／退出3，保留 source_readback、readback 和遗漏诊断；不能用回读到的主文字证明未解析区域完整。

`--ai-notice` 在私有 DOCX 副本中覆盖各节有效页脚，包括启用的首页和偶数页变体。声明使用居中五号（10.5 pt）楷体_GB2312，已有页脚和页码保留。二进制输出逐节核验存储的页脚文字范围，并以 `ai_notice_scope=stored_footer_slots` 说明核验层级。无法确认所需页脚槽位时停止发布。读取器已支持的无扩展 FIB 兼容情形仍返回 partial。

`layout_verification=not_run` 与 `full_format_verified=false` 保持明确。实际字体、分页、复杂表格、图形、域和 WPS/Word 客户端打开及再保存均需另行验收。模拟转换器测试验证调用、候选隔离、失败保护与状态传播，不等于 LibreOffice 实际生成验收。
