# PPTX 显式只读 Office 元数据兼容

基线：`24fd87a`。用户提供了 14 份样本的失败分类（11 份打印设置、2 份 JPEG 缩略图含 1 份嵌入 XLSX、1 份自定义 XML 处理指令）；当前工作区未取得同一批原件或校验清单，不能把分类等同于原批验收结果。

## 变更与验收口径

- 仅标准库版 `pptx inspect --allow-office-compat` 允许以下例外，`inspect` 默认模式、`validate`、创建及 `tl-pptx` 不变。
- 规范路径、类型及关系角色匹配时，打印设置只计数、不解释；顶层或嵌入 XLSX 的包级 JPEG 缩略图允许忽略 1–1024 字节尾部，仍验证 JPEG 主体，普通幻灯片图片不适用。自定义 XML 惰性处理指令不执行、不返回，但所在 XML 仍以 UTF-8 和节点/深度预算解析，并拒绝 DTD、实体和样式表。关系、ZIP 完整性、总资源预算及主动内容拒绝不变。
- 三类例外触发后，`structural_validation=partial`、退出 3、仍输出可读正文；`diagnostics` 只按 `code`、`scope` 汇总 `count`，不返回路径或元数据内容。复测同批原件时分别记录「读到预期正文、分页完整」「部分读取原因」和「仍被拒绝」，不将退出 3 当完整结构认证。
- [Microsoft 的包级缩略图关系定义](https://learn.microsoft.com/en-us/dotnet/api/system.io.packaging.package.getrelationshipsbytype)；[python-pptx 所用内容类型](https://github.com/python-openxml/python-pptx/blob/master/src/pptx/opc/constants.py)。

## 实测范围

- macOS（Darwin）。系统 `python3` 3.9.6 低于技能要求；在 Homebrew Python 3.14.10 / Expat 2.7.4 使用 `-I -S -B` 做兼容验收。
- 以预置 python-pptx 1.0.2 的原生模板生成带两段已知文字的单页 PPTX，不改模板原有打印设置（该部件 SHA-256：`d7768f87e07d29634782e448ece1cddd05a52b9499254222b1190bc8f6dc579e`）。旧版兼容、候选严格读取及候选 validate 均在打印设置退出 2；候选源码和独立包显式兼容均退出 3，逐字核对正文、结束分页、汇总计数 1，原件哈希不变。
- 新增 5 个 CLI 回归，覆盖 25 个打印设置只返回 1 条计数、分页结果与无元数据样本一致、嵌套缩略图聚合与工作表仍校验、自定义 XML 非法情况拒绝、缩略图限定角色/长度及外链拒绝。
- 原 14 份、openEuler、Windows、真实 DeepAgents 回传及 PowerPoint/WPS 视觉未验证。此补丁未运行任何外部 Office 程序，不将内容读取称为视觉或完整格式验证。

## 回归结果

- PPTX 源码 171/171、PPTX 定向独立安装 2/2、通用打包检查 11/11；目标 Skill 严格结构检查与项目文档检查通过。
- 静态加载快照有 2 项失败，选择期望目录哈希有 1 项失败，均在原始 `24fd87a` 上复现。仅人工复核并更新本次 PPTX 入口的选择指纹，保留其它 Skill 原值与既有人工期望；未刷新全库历史快照，不将静态结果当作实际宿主用量或触发验收。
