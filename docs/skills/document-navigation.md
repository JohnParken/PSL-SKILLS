# document-navigation：上传文档先导航

Skill 版本：`20261202.0422.0610`。正式入口为 [SKILL.md](../../skills/document-navigation/SKILL.md)。[运行包清单](../../packaging/runtime-manifests/document-navigation.json) 只分发这份指引，没有解析器或调度程序。

## 附件定位与交付核对

1. 当用户上传多份混合格式办公附件、未指明文件名或格式，或需先盘点本轮附件再分发时优先选择导航，先在当前 `./` 执行 `ls -la`，以本轮附件映射和指定文件名核对目标。单一明确格式可直接调用对应技能。上传和待查交付物只查顶层，不从内部归档找替代品；歧义询问，缺失报告。无附件且无需查找已有文件的新建任务不列目录。业务入口仅保留顶层定位的兜底边界。
2. 按实际格式和任务加载专业 Skill，再读取或操作；不用 `read_file` 打开 DOCX、ET、PDF 等文档本体。存在对应 `tl-` 版本的格式统一选用 `tl-` 技能（DOCX/DOTX 选 `tl-docx`，PPTX 选 `tl-pptx`，XLSX/XLSM 与 CSV/TSV 选 `tl-xlsx`）。WPS 演示 DPS/DPT 与旧版 PPT/POT 的读取交给 `dps`。PDF 读取交给 [tl-pdf](tl-pdf.md)。缺少所需专业能力时报告缺口。
3. 只上传而没有说明目的时，确认附件后询问用户。不为导航创建任何文件。目录列表不是内容读取，静态路由测试也不是宿主触发测试。
4. 用户要求多份文件时，先列出每份目标和对应技能，逐件核对实际名称、文件和收尾。答复时按请求清单汇总一次归档结果，逐件说明已归档、已生成但未归档、未生成或待核验；仅全部请求件完成且归档已核验时提示全量成功。

## 部署边界

需让宿主发现该 Skill 并提供只读列目录能力。首次加载由宿主的附件路由或预加载配置控制。日常 PPTX 候选使用 `tl-pptx`，用户明确指定时再提供旧 `pptx`；旧 PPT/POT 只读使用 `dps`。各格式技能仍可独立使用。

旧版范围与验收仅供追溯：[初版](../maintenance/document-navigation/validation-20261112.md)、[原触发范围](../maintenance/document-navigation/intent-trigger-20261112.md)。
