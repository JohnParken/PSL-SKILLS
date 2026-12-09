# 受控部件解包与重包

本能力用于明确要求的部件级维护，不作为日常改字或改字体的默认方式。使用默认任务目录的 `execute`，不切换目录、不向安装目录写入。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" unpack 原件.docx -o 部件包.json")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" repack 原件.docx 副本.docx --ai-notice < 部件包.json")
```

`unpack` 返回顶层 JSON 部件包，不展开目录树。UTF-8 XML 为可编辑文本，其他内容为 base64；保留 source_sha256、extension、每个部件的 member 和原 sha256。只修改明确目标的 content，不修改源摘要或原摘要，不增删部件。包总 JSON 限 16 MiB，超限使用定点读取/编辑，不输出半份包。无 `-o` 时 stdout 即完整包；`-o` 默认保存内部维护材料，不归档。只有该文件本身是最终交付物时才加 `--delivery`；回执与重试规则见 `<skill-root>/references/delivery.md`。

`repack` 从 stdin 读取完整包，核对源身份、完整成员集合、原摘要、XML 和关系；保留 DOCX/DOTX 扩展名。数字签名文档不允许改包，不访问外链。原件不变，未改部件的解压字节保持不变；改过的 ZIP 不承诺整体字节或元数据一致。无需内容修改的内部重包可保持原 ZIP 字节。正式交付时，`--ai-notice` 核对每个有效页脚的声明，必要时更新页脚及部件引用，使声明以五号楷体_GB2312 居中显示。

新文件先静态验证，再通过现有发布、自动归档和清理流程交付；默认回执核对 `status=edited` 和归档摘要，需要 publication、cleanup 等明细时在原命令加 `--verbose`。归档失败保留主文件，只重试归档。禁止覆盖原件。任意部件修改仍须理解 OOXML，静态检查不替代完整 schema、关系语义或阅读器视觉验收。
