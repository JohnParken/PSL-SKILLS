# 创建与受控编辑

从默认任务目录执行。输出参数只接收任务根目录下的新裸文件名：`create` 和 `edit` 输出 `.docx`；`replace`、批注写入和 `repack` 保留输入的 `.docx` / `.dotx` 扩展名，不执行类型转换。配置是单个 UTF-8 JSON，对象键不得重复，上限 16 MiB。用能够保证原样传输的 JSON 序列化方式提交，不把文档文字拼成命令。示例使用带单引号的 here-document。

## 命名与同名处理

优先采用用户指定的名称。省略时，创建按元数据标题或首个标题块提取文件名，编辑沿用输入主题并追加 `_修订版`，批注写入追加 `_批注版`。标题为空时使用通用名称。有明确主题但文档未包含标题时，按任务主题直接传裸文件名。执行器仅定点检查主路径及本轮归档同名，依次尝试 `_第2版`、`_第3版`，已含版本后缀则递增。输入别名拒绝。用户明确要求保持精确文件名时传 `--exact-name`，任何主目录同名均停止发布，归档冲突按归档失败报告。用户回复按 `<skill-root>/references/delivery.md` 将回执中的实际 `output` 裸文件名作为纯文本列出，并如实说明归档状态。模型按回执核验实际主文件。

## 新建

完整执行命令见 `<skill-root>/references/create-basic.md`。短稿直接给 `create` 的 stdin 提交 JSON；长稿按 `<skill-root>/references/create-long.md` 用 `draft` 分次提交相同配置。仅需标题、正文和规则表格时不用预读本参考。以下 `blocks`、Profile 和页面设置属于 `create`；已有文档只走下方 `edit` 的明确 `operations`，不可把创建格式当编辑格式，也不可用重建替代未支持的保真编辑。

详细 Profile、角色样式和毫米页面参数见 `<skill-root>/references/typography.md`。顶层必需 `blocks`；可选 `theme`（`official`、`business`、`academic`）、`page`（`orientation`、`margins_cm`）、`metadata`、`header`、`footer`。页边距键为 `top`、`bottom`、`left`、`right`，单位 cm。公文正文默认仿宋和 Times New Roman 16 pt、固定行距 28 pt、首行 2 字、两端对齐。正文自然分页，明确需要时才加分页块或分节块。

| 块类型 | 参数 |
| --- | --- |
| `title`、`subtitle`、`paragraph`、`heading` | 二选一传 `text` 或 `runs`，标题另传 1–9 的 `level`。可选 `page_break_before`、`keep_with_next`、`keep_together`、`widow_control`、`tab_stops`。正文与标题可加唯一 ASCII `bookmark`。 |
| `list` | `items` 为字符串数组，`ordered` 为布尔值；具名有序列表的首个零级块可用 `start`，同一 `list_id` 跨块续号。 |
| `table` | `rows` 为规则二维数组，`header` 设置表头样式，`repeat_header` 控制首行跨页重复。可选 `col_widths_cm` 和 `merges`，每项提供零基 `row`、`col` 及 `rowspan`、`colspan`，合并覆盖的非起点单元格留空。 |
| `image` | `path` 为任务内相对路径，可选 `width_cm` 和替代文字 `alt`。 |
| `page_break` | 在指定位置显式分页。 |
| `section_break` | 可选 `orientation`（`portrait` 或 `landscape`）、`start_type`、`page_start`、`margins_cm`、`header`、`footer`。 |
| `reference` | `bookmark` 指向本次已定义书签；`kind` 为 `text` 或 `page`，可选 `prefix`、`suffix`，生成 REF/PAGEREF 字段，不计算页码。 |
| `toc` | 可选 `levels` 和 `title`，插入原生目录字段，实际页码和目录由阅读器更新。 |

`runs` 可含 `{"text":"重点","bold":true}`，可选 `italic`、`underline`、`font`、`font_east_asia`、`font_latin`、`size_pt`、六位 RGB `color`。`{"tab":true}` 配合 `tab_stops`（`position_cm`、`alignment`、`leader`）。`{"field":"PAGE","display":"1"}` 支持 `PAGE`、`NUMPAGES`、`REF 书签名`、`PAGEREF 书签名`，`display` 是可选保存文字。`header`、`footer` 使用字符串或同格式 `runs` 数组。`metadata` 支持 `title`、`subject`、`author`、`keywords`、`comments`、`category`、`identifier`、`language`、`last_modified_by`。

### 跨节纸型与边距

可沿用 DOCX 的嵌套写法，例如 `{"type":"section_break","break_type":"next_page","page":{"orientation":"landscape","margin_mm":20,"margin_left_mm":25}}`，适合在纵向公文中插入横向附件或宽表。首节使用顶层 `page`，后续分节只修改明确设置的字段，未设置则沿用上一节的页面配置。嵌套 `page` 只接收页面几何参数：`orientation`、`width_mm`、`height_mm`、`margin_mm`、四侧 `margin_{top,bottom,left,right}_mm` 或 `margins_cm`。页眉页脚、页码起始和格式仍放在分节块外层。旧版平铺写法和 `start_type` 继续可用；混用时同一属性必须一致，不允许互相覆盖。跨节改变纸型或方向时建议使用 `next_page`，无需追加手动分页。Word/WPS 的实际分页和横向附件呈现需在客户端验收。

### 发文机关署名与成文日期

用 `{"type":"official_signature","issuer":"某某机构","date":"2026年11月19日"}` 在当前位置插入两段可编辑正文，分别为署名和成文日期。两段右对齐、取消首行缩进，署名与日期设置同页意图，不强插分页，也不绑定后续附件。两个值都必须为非空单行，最多 256 字符；日期按原文写入，不推算、不自动生成。交付回执中的块数按展开后的两段计算。不插印章、不做精确公文版记或实测落款定位；有此要求时须另做版式验收。

## 修改副本

见 `<skill-root>/references/edit-copy.md`。

## 批量填充模板

见 `<skill-root>/references/fill-template.md`。

## 回执

创建、编辑在内存中验证后，先登记独占暂存名再发布。发布后核对目标身份与摘要，记录归档结果并清理暂存和清单。退出 0 表示主业务成功，1 表示操作或发布失败，3 表示主文件已发布且发布或归档阶段的暂存清理未完成。长稿草稿在归档尝试结束后清理，失败时用 `cleanup.draft_removed=false` 单独报告，保留原退出码。归档沿用公共生命周期实现，参见来源清单 `<skill-root>/references/lifecycle-upstream.json`。使用 `archive 已发布.docx --sha256 回执中的SHA256` 重试归档。归档失败时保留已验收主文件。

## 原清单恢复

若宿主删除 `.spec.json` 等调用方创建的配置时返回 `deletion is not supported`，先核对原 `create` 回执和实际主文件，并单独报告配置清理未完成。已验收并发布的主文件继续交付。`resume` 按原 `task_manifest` 恢复运行入口登记的暂存项，宿主的配置中转文件由其原存储后端处理。不要将报错中的宿主路径直接交给 Shell 删除，也不要为清理重跑生成。

调用方需要在强制中断后能直接定位清单时，可预先提供唯一的 `--task-id`（32 位小写十六进制）。该任务的原清单名为 `.tl-docx-<标识>.cleanup.json`。常规调用可省略此参数，由运行时分配，收尾未完成时以 `task_manifest` 回传。正常清理后删除清单。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -B \"<skill-root>/scripts/tl_docx.py\" resume .tl-docx-0123456789abcdef0123456789abcdef.cleanup.json")
```

保持原任务目录。`resume` 只接受原任务的清单，核对目录、清单和暂存文件身份、发布证据、内容摘要及已提交的归档状态。主文件存在且证据吻合时只收尾，归档状态缺失时返回 `unknown`。未发布时只清理归属明确的暂存。文件或清单被替换、锁正占用、记录不完整或状态不明时返回 `recovery_pending`，保留证据，禁止扫描认领或重新生成。恢复成功返回 `status=recovered`，用 `task_status` 区分 `completed` 和 `failed_cleaned`。需要重试生成时，从原输入另开新任务。现有 docx Skill 的清单继续由其原入口处理。公共归档运行时若报告未知残留，需按其实际诊断核对。
