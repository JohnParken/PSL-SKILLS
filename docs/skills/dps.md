# dps · WPS 演示与旧版 PowerPoint 只读提取

Skill 版本 `20261206.0033.0320`。独立安装入口见 [SKILL.md](../../skills/dps/SKILL.md)，分发内容见[运行清单](../../packaging/runtime-manifests/dps.json)。

## 使用范围

对 `.dps/.dpt/.ppt/.pot` 先检查容器。二进制分支沿当前编辑链合并持久对象，从最新文档的普通幻灯片列表读取正文，按引用配对备注。OOXML 分支验证 OPC 类型及关系，按演示文稿声明的页序读取 Transitional PresentationML。两条路径都可返回中文、形状文字、可辨识的表格与有保存数据的图表。对象缺口随页返回。原生 `.pptx` 由 `tl-pptx` 承接。

| 请求 | 输出 |
| --- | --- |
| 默认读取 | `dps_content_page_v1`。按页返回标题、内容块、表格、图表缓存、备注和问题 |
| `--summary` | 页数、标题预览、内容块和表图数量、备注及问题 |
| `--search TEXT` | 所选页中每个匹配字段的首处上下文，保留读不完整的页 |
| `--slides 2-4 --notes omit` | 仅投影指定页并跳过备注内容 |
| `--cursor TOKEN` | 使用相同源和选项续读，超大页可按 Unicode 码点偏移拼回 |

## 运行与验证

部署方预置 Python ≥3.10、Expat ≥2.6.0、zlib 及目录相对、防跟随链接的文件操作。只读自检与实际读取均使用 `-I -S -B`。输入上限 32 MiB，默认 JSON 每次至多 32768 字节。代码只读文件，运行无需 WPS、LibreOffice、网络或相邻 Skill。退出 0 为支持范围内完成，3 为部分结果，1 为拒绝或执行失败，2 为参数错误。

命令行统一使用 `dps_cli.py`。误执行库模块 `read_dps.py` 会返回退出码 2，并在 stderr 指向正确入口。

合成增量保存、压缩边界、真实样本、目标环境与独立安装的核对结果见[历次验收记录](../maintenance/dps/validation.md)。可复验入口为 `tools/run_skill_tests.py skills/dps/scripts/test` 和 `tests/test_skill_runtime_packages.py`。公共基础读取代码按[来源记录](../../skills/dps/references/runtime-sources.json)和[一致性回归](../../tests/test_dps_runtime_sources.py)维护。

### 本轮 CLI 回执

CLI 仅读输入允许裸文件名或单个 `./` 前缀，不跟随链接。视觉缺口按码汇总，保留位置样例、数量与省略数。
