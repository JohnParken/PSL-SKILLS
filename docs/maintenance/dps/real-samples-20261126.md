# dps 公开真实 PPT 样本验证（2026-11-26）

本记录只代表一次本机验证，不替代 openEuler 验收，也不覆盖原有 [合成验证记录](validation.md)。

## 来源与范围

样本取自 Apache POI 仓库 `test-data/slideshow`（Apache-2.0，`https://github.com/apache/poi/tree/trunk/test-data/slideshow`），共 22 个二进制 `.ppt`，仅下载到临时目录，未放入 Skill 源码或运行包。没有找到可公开直接下载的原生 `.dps/.dpt` 文件；本次不能说明真实金山保存的 `.dps` 已通过。

## 结果

| 阶段 | ok | partial | 拒绝 |
| --- | --- | --- | --- |
| 修复前 | 1 | 15 | 6（含 2 个加密、4 个误拒或误判） |
| 修复后 | 14 | 5 | 3（2 个加密文件正确拒绝，另 1 个 `backgrounds.ppt` 持久目录范围校验失败） |

- 修复 1：真实 PowerPoint 的页面背景形状（Dg 直属 SpContainer）、`0xF118` 重组项和 `0x0422` round-trip 母版标识被误报为内容缺口。
- 修复 2：CFB 写入器把 FAT 扇区标为 `0xFFFFFFFE`，或无 DIFAT 时起点为 `0xFFFFFFFF`，原先被拒绝；现按 partial 读取并给出诊断。加密样本因此能被识别为 `encrypted_unsupported`。
- 内容抽查：`SampleShow.ppt` 的标题、正文、备注，`54880_chinese.ppt` 的日文与代理对字符均与 POI 已知内容一致。
- 保留缺口：`backgrounds.ppt` 仍因持久目录范围校验被拒；图片、OLE 对象、无缓存图表按设计报告 partial。备注页中的 `*` 可能来自页码占位符，未处理。

## 回归

新增 `scripts/test/test_dps_real_quirks.py` 四项；`skills/dps/scripts/test` 共 44 项通过（Python 3.12.12，macOS，未运行 Pylint）。
