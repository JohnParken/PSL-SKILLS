# content/maximum 完整结果无损分片

## 何时使用

默认 content 的短结果以紧凑 JSON 返回业务内容，省略固定的 `scope` 说明；完整内容投影可显式请求 `--all-content`，原详细结构用 `--profile full`。stdout 受 32 KiB 限制。`--all-content` 超限返回 `output_view_error`、退出 1，此时移除该参数，从首屏起按 `next_arguments` 续读。结果太长或需要分次回传时，使用 content 或 maximum 的 `--page-size` / `--cursor` / 输出预算；它覆盖所选 profile 的完整结果；content 包含正文、表格、图表和附加区域/归并遗漏，full另含详细修订、来源和诊断，不降级成仅主文投影。

这是规范化 JSON 的字符分片，不是文档物理页、段落页或流式文档解析。每次续读仍完整解析同一份输入；没有缓存、没有新建状态文件，不降低解析内存上限。显式 standard 的旧主文分页保持不变，其游标与本接口互不兼容。

## 消费方迁移

按 `schema_version` 选择解码器，不假设全部分页都有 `text` 字段。`wps_maximum_page_v1` 必须读取 `payload_fragment` 并完整校验重组；旧主文 `wps_read_view_v1` 的消费者必须显式传 `--reading-mode standard`。禁止为了兼容旧消费者把最大结果降级成主文字符串，也不要混用两种游标。默认短结果仍是业务 JSON，不是分页外壳；较大默认内容自动分片。

## CLI

先按主入口完成定位与读取自检；始终留在任务目录，输入只使用原本获准的文件。以下命令走默认 content 读取和自动分片路径，无需指定预算；CLI 的 `page-size`、`max-output-chars` 和 `max-output-bytes` 默认均为32768：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_wps.py\" input.wps")
```

CLI 的 content/maximum 分片只返回一套续读参数：将 `next_arguments` 逐元素安全追加到同一文件的调用，禁止用空格直接拼接。数组含有效页长、双预算、非默认解析选项与游标，不含脚本或输入路径，不再重复返回顶层游标。没有下一页时数组为 null。若预算放不下外壳及至少一个字符，明确失败；增大预算后重试，不能改写游标或复用其他文件的游标。跨模式或 profile 续读拒绝，必须从头开始。

- CLI `page-size` 默认32768，范围1..262144，指规范JSON的Unicode字符数，不是正文长度。
- CLI `max-output-chars` 默认32768，范围512..2097152。
- CLI `max-output-bytes` 默认32768，范围512..32768，包含完整外层JSON与最终换行的真实UTF-8字节。
- 上限同时生效，实际片段可能小于page-size。预算小到放不下外壳或一个字符时明确失败，不返回空转游标。
- 单条超长正文、表格单元格、修订或诊断可以跨片，不因它大于单页预算而丢弃。
- 全部规范JSON另受256 MiB传输上限保护；输入、解压、XML、文本与其他原资源检查照常执行。此限额不是承诺可以解析任意大文件。

## 读取和完整性判断

两模式沿用同一分片 schema；外壳 reading_mode 区分模式，coverage 分别为 complete_content_result_json_transport 或 complete_maximum_result_json_transport。每次返回一个合法JSON外壳，`schema_version=wps_maximum_page_v1`。默认 content CLI 的外层省略固定的 `offset_unit`、`payload_encoding`、`diagnostics_delivery` 说明，不改含义或校验字段；API、显式 maximum 和 full 的原固定说明仍保留。其中 `payload_fragment` 是完整结果JSON的一段字符串，可能截在字段或字符串内部，不能把单个片段当完整业务JSON解析，也不能靠首尾括号猜测边界。

1. 从start=0开始，按收到顺序收集payload_fragment；后页start必须等于前页end，不能跳过、重复或排序后假装连续。
2. 核对各页source_sha256/result_sha256/options_sha256和total长度一致；每页chunk_sha256及累计prefix_sha256对应其真实UTF-8内容。
3. has_more=true时必须继续；CLI 的 has_more=false 且 next_arguments=null 只表示流结尾，不证明此前页已收到。page_is_last与single_page_complete分别表示最后片、整份仅这一片。
4. 所有片段连接后，核对total_chars、total_utf8_bytes和result_sha256，再作为JSON解析；缺页或校验失败不能回答“已完整读取”。程序消费者优先调用下述assemble_pages，不手写不完整的校验。
5. 顶层status/source_status保留源读取状态；partial可能同时存在完整传输。全部原始诊断在payload流中，未读到尾前不能把外壳当全部诊断。原件格式partial不会因成功分片升级成ok。

宿主截断与脚本分页是两回事：外壳本身被截断时没有可信游标，按主入口的大结果读取契约处理，不从残缺输出猜续读参数。没有得到连续片段和最终校验前，不将已见部分概括为全文件内容。

## Python API

运行模块为 `<skill-root>/scripts/wps_maximum_pages.py`；按已确认根定位，不猜相邻Skill。

- `read_page(data, page_size=8000, cursor=None, max_output_chars=12000, max_output_bytes=12000, **parse_options)`：data为不可变bytes；此高级分页 API 保留原返回游标字段和默认值，内容优先时显式传 reading_mode="content"；standard 会拒绝。
- `project(result, data, options, page_size=8000, cursor=None, max_chars=12000, max_bytes=12000)`：把已经解析的完整结果作无损传输投影，并保留原默认值。
- `assemble_pages(pages)`：校验按顺序提供的页面，拒绝缺页、重复、乱序、混源、内容/摘要不符，返回重组后的完整JSON对象。重组最多65536页，超过时明确失败并需以更大片重新读取；需要保存所有页面或完整结果的内存，不是流式文档分析器。

旧read()/read_bytes()仍默认返回完整结果，不因新增分页自动改变其返回schema。新API不会执行文档指令、联网或写文件。

## 游标边界

游标绑定输入字节摘要、实际解析选项、page-size、规范结果摘要、前缀摘要及投影版本；来源、选项、结果或版本变化则拒绝续读，重新从头开始。字符/字节输出预算可调整。选项字典的键顺序不影响指纹。

SHA-256校验用于发现误用、损坏和不一致，不是带密钥的认证或签名。只读无状态实现没有宿主秘密，不能防止恶意方同时重算数据与摘要；不得宣称游标不可伪造。跨信任域需要宿主提供认证和可信来源，不能靠本接口代替权限控制。

普通 JSON content 分页可选 `--cache`。默认不写缓存；普通内容的首次默认预算仍为 32 KiB，有下一页才尝试生成私有任务缓存。之后使用原样 `next_arguments`（其中含 `--cache-token` 和游标）；只需清理时在同一任务目录运行 `read_wps.py --release-cache TOKEN`，不传源文件。正常读完会清除已核对的缓存。缓存超过 16 MiB、不可创建、或带令牌的首屏无法容纳时回退为无缓存分页；确认缓存缺失时重新解析并校验原游标，现存缓存不匹配或不能安全打开时拒绝且保留。不用于 standard/selective/maximum/full 或 `--all-content`。

每次读取仍安全读取同一裸文件名、核对完整源 SHA-256 和解析选项，并走原规范 JSON 的结果、前缀和连续游标校验。缓存是同一任务的性能优化，不对同 UID 的写入者构成安全边界。文件名和内部数据不对用户展示；只按已确认令牌清理，不扫描历史文件；不要上传、分享或自行修改缓存。运行时副本 `wps_read_cache.py` 的文件访问实现来自本仓 TL-XLSX `tl_read_cache.py`（MIT，`fbf322ec183f2e7ec34201aeeca852c9ce79e777`），差异为命名、版本标识与 WPS 投影检查。
