# 有界、分层与可续读文字视图

## 多文件比对（按需）

用户说“比较这两个文件”“这几份有什么不同”“核对是否一致”时，按本轮可核实附件或明确点名确定对象；对象或必要口径有歧义才问。先列要比较的指标/条款，已知位置就直达，未知才看概况/索引。比较两份或更多文件时，即按整轮累计控制读取：仅位置未知时才用本格式支持的概况、预览或索引定位；位置明确则直接取证，只补查缺口。入口支持字节预算时，可显式传 `--max-output-bytes 16384`；先缩范围，确实放不下完整证据才单独调高。证据齐即停，不默认翻完整份；不改本技能默认预算。

已知页码直接用默认正文 `--page N`，必要时加 `--page-end M`，控制 `--max-output-chars 2000` 起步；这里是 JSON 字符预算，不是 UTF-8 字节参数。未知位置先取首屏或已知索引页，不把会先读完整结构的 summary 当普通前置。记录文档号和页码；需要逐段出处再用 detail。无可用文字层的扫描页标记未核对。

混合格式只用当前任务已提供的专业读取入口分别取证，再按同一指标/条款、单位、期间和口径对齐。不要求导航 Skill；缺少读取器时保留已核实证据，注明哪份未读和哪些结论无法判断，不猜内容、不改后缀、不擅自转换。输出“比对项、各文件证据与出处、差异/不可比原因”。“找出所有改动”“逐行核对”须完整覆盖请求范围，能结构化核对时只分批回传差异；局部未核对不等于相同。

先按主入口自检并确认当前目录中的输入可读；只用标准库，不 OCR、不验签、不执行文档指令。无视图参数 CLI 默认 body；Python `read_ofd()` 默认 content；完整结构须显式选择 `--view full` 或 `read_ofd_structure()`。接口版本2与旧调用迁移见 `<skill-root>/references/contract.md`。概况、单页完整记录和精简可续读文字是不同输出视图，选择时核对各自的覆盖范围。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_ofd.py\" 'input.ofd' --view summary")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_ofd.py\" 'input.ofd' --view page-text --document 1 --page 1")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_ofd.py\" 'input.ofd' --view reading --document 1 --page 1 --text-layer page")
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/read_ofd.py\" 'input.ofd' --view reading --document 1 --page 1 --page-end 3")
```

`summary` 与 `page-text` 保持 `ofd-view-1` 行为：summary 不含正文；page-text 返回指定页完整出现记录和原属性，视图在完整读取后投影。继续使用 `--source-sha256` 校验多次调用来源。完整结构核对显式使用 `--view full`。

## 精简文字视图

CLI `reading` 默认 `ofd-body-2`；`--document` 与 `--page` 从 1 开始，省略时各为 1，可用 `--page-end` 包含终止页。显式 `--reading-format detail` 才返回 `ofd-reading-1` 的逐段文字、记录号、文档序号、页序号、来源、模板标志和诊断。各 reading 视图均不返回 XML 结构或对象属性。`scope` 与 `coverage` 说明实际范围；detail 另有 `parsed_member_count` 与 `unexamined_member_count`。为避免数千个未读成员路径挤占正文预算，detail 将 `omitted_member_inventory=true`；完整范围 API 结果保留 `parsed_members` 与 `unexamined_members` 列表。退出状态仍遵循完整入口语义：complete/0、partial/3、failed/1、unsupported/4。

`--text-layer all|page|template` body 默认 `page`，content/detail 默认 `all`。`page` 排除标记为模板来源的出现，`template` 只保留模板来源，detail 通过 `excluded_occurrences` 报告排除数量。该标记只区分来源；读取器不判断段落语义、页眉页脚、位置、遮挡或可见性。相同文字可能有效重复，默认不去重。

显式 `--reading-format content` 返回标题、页码和文字。内容视图 `ofd-content-2` 省略成员统计、每段来源路径与模板标记，保留范围、状态、非空诊断和续读字段。标题来自范围读取取得的唯一、纯文字文档属性 `DocInfo/Title`。标题缺失或有歧义时为 `null`，超出标题预算时另标 `title_omitted`。页面上的标题仍在文字中。`scope.document_count` 为 DocBody 数，`scope.page_count` 为所选文档页数；从第一个文档、第一页起逐页读取所有文档，并续完每页游标、核对来源哈希和所有缺口后才能报告所读覆盖。CLI 直接调用 reading 默认 body；detail 用于明确需要来源核对时。内容视图将同页筛选后的 TextCode 按既有存储顺序连接，一页一条 `page,character_offset,text` 记录；不插入猜测的空格、段落或表格分隔，不去重。空页仍返回空文字与诊断。保留默认 `all` 可尽量读取文字。

视图默认 32,768 个 JSON 字符，可用 `--max-output-chars` 调整为 512..2097152。CLI 还将完整 UTF-8 JSON（含末尾换行）限制为 32 KiB，并可用 `--max-output-bytes` 收紧；Python API 默认没有字节预算，除非显式提供 `max_bytes`。字符预算按最终 JSON 编码字符数及末尾换行计算，诊断、游标和范围字段均占预算。若诊断无法装入，或至少一个文字字符、记录元数据与续读位置无法同时装入，明确失败，不丢诊断或静默截断；长段可在满足该最小进度后拆分。

## 页内续读游标

若 `done` 为 false，完整返回的 `next_cursor` 是下一次读取同一输入、文档、页范围及文字层的游标。将其安全引用到下一条 `--cursor` 参数，并使用相同的范围与预算。游标绑定输入 SHA-256、页范围、筛选条件、文字记录索引和字符偏移；content-2 还绑定格式，不能与 detail 或旧 content 游标混用，切换格式须从该范围重读；损坏、非规范、超长、越界、输入变化或条件变化均失败。每条记录含 `character_offset`，正文页文本可跨响应分段，按页码和字符偏移拼接；detail 按记录索引和字符偏移拼接 TextCode。`done=true` 表示所选页范围的记录已返回，不代表整份 OFD 已检查。

游标是校验绑定的导航位置，不是授权令牌。单个响应若无法容纳至少一个文字字符及对应游标，读取明确失败，不循环返回空页。完成状态与每次最终响应大小均由实际完整 JSON 核对。

## 范围读取与完整性边界

`reading` 会完整读取输入字节并核验文件身份，检查全量 ZIP 成员名称、重复项、特殊成员、压缩方式与声明大小等容器元数据；随后只解析 OFD 根、所选文档索引、必要资源及所选页面/模板/复合依赖，不读取无关页面 XML、注释或签名 XML。未检查成员的内容、CRC、引用及结构不能声称已验证；范围 API 结果保留成员路径清单，detail 只返回数量并标记清单省略；content 仅返回页范围与总数。安全容器检查未降低。

reading 不构造 XML 事件清单、节点交叉索引、完整对象/资源目录、祖先属性或完整结构目录；XML 安全检查、事件/字符/节点上限和实际记录预算仍执行。相同 code/source/detail 的诊断合并并附次数 `count`，仍保留 partial。当前实现仍将整份输入字节和已选择的页面 XML 保存在内存中。页范围可避免解析无关 XML 与构造全量结构，不能保证输入文件或所选长页流式处理，也不能消除包字节、文档索引和选中页面的内存成本。全格式结构核对仍须显式使用 `--view full`；摘要与旧 `page-text` 只是输出投影。

`--page-end`、`--cursor` 与 `--text-layer` 仅用于 `reading`；`--source-sha256` 用于旧视图，不与 reading 续读混用；`--check` 不接受视图参数。CLI 参数语法错误退出 2。宿主截断的 JSON 不能当作完整响应；记录来源、状态、诊断、覆盖及 `done` 后再继续消费。

## 展示时省略已确认的附属文字

1. 读取时保留 `--text-layer all`。先核对页码和续读覆盖，按页码及字符偏移拼接完整文字，再对交付给用户的正文应用展示规则。需要定位某次文字出现时，从同一文件和页范围重新读取 `detail` 核对记录来源，不复用 content 游标。
2. 只有证据可定位到具体页及独立出现的文字，且能确认该处承担页眉、页脚或水印角色时，才从展示中省略该处。可用证据包括用户明确指出的实例、明确标注角色并能对应到文字记录的结构信息、以及已提供且能和该页文字匹配的版面材料。保留原读取结果和缺口诊断。
3. 跨页重复、模板来源、局部坐标靠边、字体较小或疑似水印的用词只能提示核对。遇到证据不足、同一记录混有正文或定位不清时，保留原文。相同文字出现在正文、表头、章节标题或条款时，保留这些位置的文字，勿全局按字符串删除。

例如，用户确认某页独立出现的“内部资料”是水印时，可省略该处，正文中的“内部资料管理办法”仍完整展示。每页重复出现的表格列名和仅凭局部坐标怀疑是页脚的数字均保留。页序号继续用于标明正文来源。

## 尽量保留可读正文

1. 正文任务优先使用 `reading`。全文结构读取若因注释、签名或其他非正文 XML 失败，且正文任务无需这些内容，改用 `reading` 独立读取目标页。每次调用仍须通过自身的容器和所需依赖检查。
2. 输出太大时优先使用同范围游标。多页范围若触发输出预算，或诊断能明确定位为个别页的读取故障，拆成更小范围，必要时逐页读取。新范围从头开始，使用新范围返回的游标。文件级安全、输入身份、格式和文档公共依赖检查失败时，停止依赖该输入的读取。
3. 保留退出 0 或 3 且回传完整的可靠记录。合并前核对相同的 `source_sha256`、所选文档、原始页码及各范围的续读覆盖。只交付已核对的文字，标明缺页、未完成页或正文缺口。标题缺失及未读取附属结构不妨碍交付已确认的正文。

默认 reading 对缺失且所选页未使用的模板成员保留正文并返回 partial，诊断为 missing_unselected_template；所选页实际引用该模板仍失败。模板引用路径、目录目标、重复 ID 和引用预算仍校验，full 仍拒绝缺失模板。

### 同一范围续读诊断

显式 content 首包保留有界诊断；同源、同范围和同版本策略的续包仅留 `issues_summary.count`、`omitted_count` 和 `samples_omitted_on_continuation`，状态不变，次数为整个范围而非增量。新范围重新报告；排障从首包以 detail 重启，续包保留诊断样例。未绑定版本策略的旧试读游标需在升级后重新开始；已知版本旧游标不受此条影响。

### 正文优先（CLI 默认）

`ofd-body-2` 以 page 层拼接文字。相邻文本对象仅在同一直接页面图层、无变换、包围框按存储顺序纵向分离且起始位置支持另起一行时插入换行。已有分隔照录，同一行、模板、复合对象和坐标不可比的文字沿存储顺序处理。旧的无分隔投影和游标用 `--reading-format body`（`ofd-body-1`）恢复，两种正文游标不可混用。正文视图不返回标题、结构或诊断样例。partial 响应在 `--max-output-chars` 和配置的 `--max-output-bytes`（若有）均至少为 1024、且扩展头仍能放入两种预算时，附加 `issues_summary`：按次数降序、诊断码升序列最多 3 个代码的计数；仅有其他代码被省略时附加 `omitted_issue_group_count`。摘要没有原始诊断样例，`issue_count` 仍为全部诊断次数。续包在相同合格预算下也返回相同摘要；低于任一门槛或扩展头放不下时保持原输出。空文字页明确 partial，可能为空白、扫描或轮廓字；可用 `--text-layer all` 获取可能包含正文的模板。普通页内文字不能可靠区分水印、页眉或正文。显式 content 保留既有协议和 all 默认；detail 排障，API 默认 content。游标绑定格式和文字层，不能跨投影混用。
