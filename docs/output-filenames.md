# 交付输出：只传文件名

输出契约最初分四批发布至 [`9fcf9fc`](https://github.com/JohnParken/PSL-SKILLS/commit/9fcf9fca339dd0f6491f7e64e4777f9dc57e61a7)，原开发基线为 `6e317cf`。业务脚本在宿主确认的任务目录 `./` 写入主文件，模型只生成裸文件名。用户以 `./报告.docx` 指代任务根目录的报告时，输出参数填 `报告.docx`。各 CLI 原样校验参数。不得为适配旧参数切换到输入目录或 Skill 安装目录。

## 接口与迁移

- 接受：`报告.docx`、`报告.xlsx`、`工作 汇报.wps` 等符合目标格式的裸文件名。
- 拒绝：`./报告.xlsx`、`sub/报告.xlsx`、`/tmp/报告.xlsx`、`../报告.xlsx`、`sub/../报告.xlsx`、Windows 盘符/反斜杠/UNC 路径。非法参数失败，不用 basename 或 resolve 抹去路径信息。
- CLI、stdin JSON、声明 output 与实际命令参数分别校验原始字符串，先校验再转 Path。显式归档和归档重试传写入回执中的实际裸文件名，保留可能的版本后缀。Python 调用方已经构造的 `Path('./a.xlsx')` 会在进入 API 前丢失 `./`，接口不能恢复该拼写，此时其语义是裸文件名 `a.xlsx`，仍只能写任务根目录。
- 输入、图片、配置读取位置及 Skill 内部脚本定位保持原契约。内部归档 `output/{questionId}`、受控私有候选和明确解包检查/编辑工作区不是交付输出目录，不向用户展示其内部路径或临时文件。
- 多产物分别传不同裸文件名；主文件与审计文件不构成跨文件原子事务，按各自真实状态报告。公开交付清单只接受根目录主文件，不再接收归档子目录路径作为主文件。

## 全部 Skill 盘点

| Skill | 本轮处理 |
| --- | --- |
| docx | 新建、编辑、报告保存、批注、run 合并、pack/rezip、runner 与显式归档均校验裸文件名；解包和内部 XML 操作为工作区能力 |
| tl-docx | `create`、`edit`、`comments` 和 `replace` 使用任务根目录裸文件名，省略时自动取名，同名递增。`--exact-name` 可固定主文件名。`read` 和 `validate` 默认输出到 stdout，`-o` 发布指定新文件，`--delivery` 显式归档。 |
| xlsx | Workbook.save、CSV/TSV与分析导出、标准CLI、runner、publish/delivery及legacy报告出口统一校验；禁用legacy编辑工具未重新启用 |
| tl-xlsx | 正式创建编辑、报告导出和协议 `publish/delivery` 使用裸文件名；runner 的声明与实际输出参数一致 |
| wps | 创建、受控编辑、RTF/DOCX兼容与可选转换导出、builder.save、job均校验；省略导出名时取输入主名，固定写任务根目录 |
| pptx | create CLI/API校验原始输出字符串；读取、验证与组包内存输出不新增文件出口 |
| tl-pptx | 正式生成、分析导出、模板、往返工作区交付与显式归档使用裸文件名 |
| ofd | 只读，从 stdout 返回结果和续读信息，无需文件交付或归档 |
| table-workflow | `apply` 的 `--output`、`--audit` 各传裸文件名，随后交给已配置的 XLSX 提供方归档 |
| et | `--output` 使用裸文件名，明确交付时加 `--delivery`，单独归档同样使用裸文件名 |
| dps | 只从任务顶层读取演示文件并向 stdout 返回有界 JSON，交付形式为内容页与续读游标 |
| general-writing | 纯文本，无文件写入脚本；授权 DOCX / PPTX 交接只指定裸文件名 |
| skill-development-standards | 检查器stdout；统一业务输出规则说明，不改维护目标目录或检查器路径参数 |

## 跨 Skill 兼容

XLSX capabilities 改为 `interface_version=2`，声明 `delivery_filename_only=true`。table-workflow 要求该版本与标志，旧 XLSX v1 或缺失标志在业务执行前明确拒绝。ET只读能力仍是v1；类型化传输协议 `psl_capabilities_v1` 不变。升级时成套更新XLSX与workflow，旧带路径输出的调用改为已确认任务cwd内裸文件名；不保留允许目录的回退通道。

TL-XLSX v2 另声明 `delivery_expected_sha256=true`。分步交付时用发布回执的实际裸文件名和摘要调用 `delivery`。处理失败回执时保留原发布摘要和逐文件失败码，只重试已验收文件的归档。

## 同名与安全边界

本轮不将所有旧接口强改成相同覆盖策略。DOCX/XLSX标准runner保持递增命名；XLSX、PPTX、workflow和WPS正常CLI独占新建（OFD 写入服务当前暂停）。WPS builder.save改为独占验证后发布。DOCX部分旧低层/直接CLI仍原子替换非输入的普通同名文件，WPS部分旧直接API也保留已有替换语义；不能把“仅裸文件名”宣传成“所有API均自动版本化或拒绝任何同名”。优先使用标准runner并遵守每个入口的授权与覆盖契约。

符号链接、硬链接输入别名、原件及图片输入保护继续执行，内部安全文件操作未降级。路径校验不是隔离同权限恶意进程的操作系统沙箱；宿主仍须分配可信、独占的任务目录。

归档、业务和清理状态分别核对。完整归档成功继续提示“🎉 文件归档成功，请到云空间查看。 ☁️✨”；失败、部分、跳过和未知不冒报成功，不声称验证了云端上传或展示时效。

## 验证

本轮最终源码回归、独立严格检查、实际平台与未验证范围见 [本轮验证记录](output-filenames-validation.json)。历史日期化记录、旧发布ZIP及原有未知文件保留，不因本轮维护重写其历史结论。模型选路期望只人工复核所有权不变；加载快照是字符/字节与哈希，不是真实token或宿主行为测量。

验证 JSON 的 publication 字段保留采样时尚未提交/推送的状态，不是当前发布状态。提交前全量复跑及发布结果见 [仓库发布记录](../README.md#裸文件名输出分批发布2026-11-07)；后续仅补正文档示例，不改变该记录对应的业务源码。

### 2026-11-30 入口提示复验

该次复验覆盖当时 11 个直接交付或交接归档的 Skill。OFD 当时包括宿主保存的报告交接，现行 OFD 已恢复为只读 stdout。银行写作由 TL-DOCX 落盘。

- macOS 和 openEuler 25.09 aarch64 均使用 Python 3.12.12、Expat 2.6.3。11 个入口的文件名规则及 9 套随包归档实现的带 `./` 拒绝、裸名归档对照检查通过，默认构建仍为 14 包。
- macOS 独立运行包验收 24 项通过，TL-PPTX 独立包 14 项通过、1 项可选资源用例跳过。TL-DOCX 源目录的既有 Python 缓存触发严格检查警告，干净解包副本通过严格检查。
- openEuler 上 11 个源入口严格检查通过，独立包验收 22 项通过、2 项因缺少第三方依赖跳过。真实宿主的模型传参、回传与云空间同步未验收。
