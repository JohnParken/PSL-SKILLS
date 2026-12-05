# PDF 读取接口

`tl_pdf.py --capabilities` 查询接口兼容版本、视图和预算，`api_version=1`，内容投影 `projection_revision=7`。JSON stdout 默认 32 KiB，可显式选择 4–32 KiB。输入为 1–8 个互异的顶层 PDF 裸文件名，单份上限 48 MiB，整批合计 128 MiB，每份最多 2,000 个物理页。每次普通读取最多处理 8 页或文件失败项，关键词搜索最多 32 项，OCR 最多 2 项。解析进程最多 30 秒，Linux 地址空间上限 1 GiB 或宿主更低限制。

`--check` 验证基础解析，`--check-render` 额外验证 `pypdfium2==5.7.0` 随附的原生 PDFium 库，`--check-ocr LANG` 再核对本地 Tesseract 和所有所选语言数据。直接导入 `pypdfium2` 会经 `platform.system()` 触发 `os.uname()`。渲染自检和业务渲染均通过分发包的安装清单定位并加载原生库，部署检查使用 `--check-render`。三种自检均单独使用，成功退出 0 并返回 `environment-ok`，无法执行时退出 2 并在 stderr 报告固定原因。`--capabilities` 中的 `bounded_cli_fallback` 表示 CLI 支持下述降级，部署就绪状态由自检确认。

Linux 上用 `-I -B` 启动独立 CLI 时，`--check` 在启用内存和硬超时保护后直接执行。保护不可用时尝试隔离工作进程。概况、目录、关键词和正文表格读取默认使用隔离工作进程。创建工作进程返回 `EPERM` 或 `EACCES` 时，受保护的独立 CLI 可以就地完成这些基础读取，含 `--details` 和原有游标。CLI 进程内运行时确认有效地址空间上限为 1 GiB 或宿主更低限制，设置 30 秒内核硬超时，并隔离解析器标准输出及错误流。工作进程被拒且进程内保护不可用时返回 `pdf_worker_limits_unavailable`。渲染、OCR 及其自检始终需要工作进程。其他启动或工作进程通信失败仍返回 `pdf_worker_unavailable`。

宿主明确禁止创建子进程时，给 `--check` 和每次基础读取加 `--no-worker`。Linux 独立 CLI 使用 `-I -B` 启动后直接启用同样的保护，在当前进程中读取，保留文件安全检查、输出预算和续读游标。该模式不会尝试启动子进程。保护不可用时退出 2，stderr 首行为 `pdf_worker_limits_unavailable`，下一行为具体失败码。渲染、OCR 及其自检与 `--no-worker` 组合时返回 `pdf_worker_required`。`--capabilities` 通过 `no_worker` 标明此能力。

## 部署自检失败

基础 `--check`、正文和表格读取使用 `pdfplumber` 与 `pdfminer.six`。部署整套读取能力所列的 `pypdfium2` 分发包提供渲染用的原生库。缺少该分发包时，基础读取仍可用，`--check-render` 返回 `pypdfium2_missing`。

使用本次命令的退出码和 stderr 判断故障位置。执行器只回传通用失败文案时，保留可见的回传范围，具体失败项待核实。

| 固定诊断 | 检查位置 |
|---|---|
| `pdf_worker_unavailable` | CLI 未能启动工作进程或完成与工作进程的通信。 |
| `pdf_worker_limits_unavailable` | 当前进程的读取保护无法启用。带 `--no-worker` 时读取 stderr 下一行的具体失败码。 |
| `local_cli_unsupported` | 当前调用缺少受保护模式所需的 Linux 独立 CLI 与 `-I -B`。 |
| `memory_limit_unavailable`、`hard_timeout_unavailable`、`output_isolation_unavailable` | 无法建立对应的地址空间限额、内核硬超时或输出隔离。 |
| `unsupported_execution_environment` | Python 低于 3.10，或 POSIX 安全文件打开接口不可用。 |
| `pdfplumber_*`、`pdfminer_*` | 基础解析组件缺失、版本不符或导入失败。 |
| `pypdfium2_*` | 渲染相关操作核对 PDFium 分发包、版本及原生库时失败。 |

## 目录与关键词定位

`--outline` 用基础解析器读取 PDF 内嵌书签。书签以 `heading` 对象返回 `title`、`level`、`source: "bookmark"` 及可确认的 `target_page`。书签项属于文档，省略源 `page`。无可定位书签时在前 12 个物理页找印刷目录，返回 `source: "printed_toc"`、所在物理页和可识别的 `printed_page`。印刷编号是定位线索，物理页映射需用原页核对。

`--find TERM` 支持至多四个字面关键词，每词最多 64 个 UTF-8 字节，允许限定 `--pages`。按页匹配全部关键词，以 `match` 块返回命中片段和关键词。保持文件顺序和物理页顺序。空 `items` 仍可能带有游标，表示后续页尚未扫描。仅在游标结束并检查各批的失败或提取缺口后，才可表述已搜索整个请求范围。选页包含扫描或字符层异常时，结合缺口补读。`--find` 只用可读文字层，不做自动 OCR。

## 结果

| 字段 | 含义 |
|---|---|
| `status` | 当前返回的 `ok`、`partial` 或 `error`。分页时逐批保留之前的缺口。 |
| `items` | 按输入和物理页顺序。文档级失败为 `file` 与 `issue`，概况成功项为 `file` 与 `pages`，内容项为 `file`、`page`、`content`；每份文件的首个所选物理页首片段带 `total_pages`。必要时带 `issues`、`continued` 或 `text_continued`。紧凑视图页首片段可带 `footer_number`。 |
| `content` | 默认包含文字字符串、表格及页末独立的 `form`、`annotation` 记录。表格为 `table`（物理页内序号）、`row`（起始行）及 `rows` 或 `sparse_rows`，按文字对齐推断的表格另有 `source: "aligned_text"`。定位返回 `heading` 或 `match`，OCR 返回 `ocr` 或 `ocr_line`。 |
| `next_cursor` | `null` 表示选区已经遍历完毕。游标用于扫描下一片，可调整字节预算。文件内容、顺序、页范围、关键词、读取选项或投影版本变更后从头读。 |

概况一次返回全部文件的页数或文件级失败信息，不做内容读取。成功项以 `pages` 返回页数。页范围适用于每个输入，重复页合并后按物理页升序读取。正文、按页关键词搜索和 OCR 默认读取各文件实际存在的所选页，可用 `--strict` 启用严格校验。严格校验遇到越界时，该文件项返回 `issue="page_range_outside_document"` 及 `total_pages`。读取部分页时，首个页项带 `issues` 中的 `page_range_outside_document` 和 `missing_pages`，每个区间是包含首尾的 `[起始页, 结束页]`，例如 `[[3,3],[5,6]]` 表示第 3、5、6 页缺失。所选页全部越界的文件仍返回文件级失败，显式使用旧参数 `--allow-partial-pages` 时附 `missing_pages`。页范围处理方式绑定到游标。

输入须从 `%PDF-` 文件头开始。文件身份变化、加密、提取限制、文件头不符及资源越界各自保留原因。超出当前批次剩余字节预算的文件返回 `batch_size_limit`，在预算内的其他文件仍可读取。把遗漏文件另起小批，变更文件清单时从头发起。

隔离工作进程的分页读取触发硬超时时，只要已确定正在处理的文件或页并保存了恢复信息，即返回 `partial`（退出 3），保留已读项并附 `page_timeout` 或 `document_timeout`。`next_cursor` 指向该页或该文件之后的所选内容。需补读超时部分时，按该文件和已知页码重新发起小范围请求。范围发现和打开文件阶段的超时可能只能定位到文件。未能建立恢复信息以及非分页操作超时，返回 `pdf_read_timeout`（退出 2）。降级读取正常分页时仍返回 `next_cursor`。触发硬超时时，内核通过 `SIGALRM` 终止 CLI，本次读取无法恢复进程内的中间结果。保留此前已收到的完整批次并从其游标缩小读取范围。

纯文本块和表格都保持页内顺序。后续项带 `text_continued: true` 时，直接拼接同一页首尾内容的字符串或 `ocr` 值。续读表格按同文件、物理页和表号以 `row` 定位。表单及批注以完整记录分页。预算按整个紧凑 JSON 的 UTF-8 实际字节计算，含末尾换行，允许 4,096–32,768 字节。累计上下文和宿主模型 token 由实际调用决定。

省略 `--view` 使用 `standard`，表格始终返回 `rows`。指定 `--view compact` 后，每个表格片段按实际 JSON 字节选择 `rows` 或更短的 `sparse_rows`。一个表续读时两种表示均可能出现。`sparse_rows` 中每行首项是掩码，随后是该行的非空文本。掩码从左至右每字符对应一列，`v` 依次取一个非空字符串，`e` 解码为空字符串，`-` 解码为 `null`。例如 `["ve-v","名称","金额"]` 可恢复为 `["名称","",null,"金额"]`。掩码长度保留该行列宽。两个视图的游标各自续读。

紧凑视图将表格下方有足够留白、靠近页底且水平居中的最后一行孤立数字作为候选印刷页码，原样放在该页首片段的 `footer_number`。位置不确定的数字保留在正文，带前导零的值保持字符串。引用以物理 `page` 为准。`--summary` 仅统计物理页，单独使用。

正文分词前排除已归入有线表格的字形。无框表格和被分为单列栏的数字表按可验证的几何及列对齐推断，并标记 `aligned_text`。按表格的纵向区域保留正文与表格的顺序，在不与表格重叠的正文区域尝试双栏顺序。超过表格限制或归属冲突时保留可用原文及 `table_limit`。投影修订 6 及更早的游标需从原范围重新读取。

`form` 记录提供 `name`、`type` 和 `value`。类型包括 `text`、`checkbox`、`radio` 和 `choice`。值为 PDF 保存的字段值，可能是字符串、字符串数组或 `null`，表单外观可能与保存值不一致。`annotation` 提供 `type` 与 `text`，覆盖便签、自由文本、突出显示、下划线、删除线、波浪线及印章批注中保存的文字。批注内容不代表验章结果或识别到的印章图形。

## 表格、表单详情与视觉复核

按页指定 `--details`。表格首个片段可返回下列字段，表内数据行仍按 `row` 续读。

| 字段 | 证据 |
|---|---|
| `bbox` | 裁剪后可见页上归一化的左、上、右、下坐标。 |
| `header_rows` | 已包含在 `rows` 或 `sparse_rows` 里的开头表头行数。 |
| `column_headers` | 表格上方与列位置吻合的可见表头，按层级返回 `text`、`first_column`、`last_column`。列号均从 1 开始，表头原文仍保留。 |
| `unit`、`footnotes` | 清楚的页面或表格单位及相邻脚注。 |
| `continues_from` | 有相邻物理页、开头及结尾位置、列形和重复表头证据时，返回上一页及表号作为候选。两页应在同一选区，仍需核对内容关系。 |

表单详情可带 `label`、`bbox`、选择字段的 `kind` 和 `options`、复选或单选的 `states` 及 `appearance_state`。候选项的显示 `label` 与保存 `value` 分开，外观状态与字段保存值分别报告。批注可带 `bbox`。超出结构或预算时保留可用字段及 `table_detail_limit`、`form_detail_limit` 或其他已知缺口。

`--render --pages N` 一次仅接收一份文件和一个物理页，成功 stdout 为完整 `image/png`，上限见 `--capabilities` 的 `render_output_bytes`。失败时 stdout 为空，stderr 有固定诊断。此命令供能捕获二进制并呈现图片的宿主使用。`--crop L,T,R,B` 坐标归一化到该显示页，以左上角为原点，考虑页面旋转和裁剪。PNG 渲染的是页面正文层，表单与批注的保存内容由读取接口取得。宿主负责图像呈现及其自身暂存资源的生命周期。

## 本地 OCR

`--ocr LANG --pages N` 或 `--pages 1-3` 用预装 Tesseract 离线补读指定物理页。`LANG` 可用加号组合已安装语言库，例如 `chi_sim+eng`。支持同一范围应用于多份文件，每批最多处理两页或失败项，按游标继续。`--crop` 可只补读这一显示区域，页面 `region` 给出范围。`--details` 返回 `ocr_line`，含 `text`、页内 `bbox` 与行内最小的 Tesseract `min_word_confidence`。置信值用于提示核对，表格结构、数值和视觉关系以原页为准。

OCR 使用同一字节预算续读。跨页续读绑定请求范围，页内续读还校验同一页识别结果，变化时返回 `cursor_scope_changed`。`ocr_unavailable` 或 `ocr_language_unavailable` 表示程序或语言不可用。部分语言缺失时保留可用文字及缺口。`ocr_empty` 表示未识别到文字。资源、超时、渲染和识别故障分别通过 `ocr_limit`、`ocr_timeout`、`ocr_render_failed`、`ocr_failed` 反馈。布局数据损坏或超过限制时标记 `ocr_layout_unreadable` 或 `ocr_layout_limit`。默认读取及 `--check` 只需 Python 解析组件。

## 读取缺口

- `images_unread` 或 `graphics_unread` 表示有图像或图形缺口，扫描页也可能带文字层。图片对象过多或坐标不安全时补充 `image_limit`，仍返回可提取的正文和表格。`hidden_text_omitted` 表示纯不可见或仅参与裁剪的字形已省略，包括用这些渲染模式保存的 OCR 层。存储的图例和数值可作为查阅线索。复杂多栏、遮挡、图层和旋转仍需核对原页。
- `forms_unread`、`annotations_unread` 或 `annotation_limit` 表示表单或批注存在读取缺口。按页面可见范围读取，密码、文件选择、签名字段、附件、链接目标及主动内容在处理范围外。纯图形标记的形状和动态 XFA 表单仍需核对原页。
- `text_encoding` 表示文字层有无法确认的字符。不要用占位内容猜测原字。表格识别使用规则线和位置推断，跨页关联及合并关系需要查看原页确认。超大表格优先保留可读文字并标记 `table_limit`。
- `page_limit` 与 `page_unreadable` 表示相关页无法完整提取。内容空且没有已知缺口表示没有提取到支持的内容，不证明页面在视觉上为空。图形、遮挡、字体映射和复杂版式无法保证全面探测。
- 退出 2 时 stderr 提供固定诊断。任何内部错误、资源限制或超时都应按真实失败报告。可缩小选区重新发起，不能把没有回传的内容记为成功。当前读取为离线只读进程，宿主仍需按其执行权限隔离不可信输入。
