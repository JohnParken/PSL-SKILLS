# 演示文稿任务路由

本页是固定上游工作流的 TL 安全入口适配，不是把上游全部命令或 Web UI 原样开放。当前可调用的命令只以 `<skill-root>/references/usage.md` 为准；服务和素材访问仍需授权。模板操作须通过独立发行完整性和质量校验；本版不提供旁白、字幕或视频处理。

## 新建：普通与 Quick

只有封面、简单表格和短要点的速览，按 `<skill-root>/SKILL.md#任务路由与最短闭环` 的 `quick` stdin 示例直接生成。运行器管理转换所需临时资源。

普通流程先根据已有材料确定受众、沟通目标、页序、证据、图表口径及版式，再编写完整 SVG 页面，**导出前可用 `text-measure` 估算文本换行与边界、用 `svg-check` 预检单页 SVG**，通过 convert/build 导出。运行环境完全离线，严禁尝试联网检索或发送资料；只基于用户提供的本地材料创作，缺少会影响结论的事实时直接标注缺口或向用户确认。SVG 必须承载全部可见设计，spec/模板不能补足导出时缺失的页面内容；需要图表或风格参考时可按需查阅 `<skill-root>/assets/visualizations/charts/charts_index.json` 与 `<skill-root>/assets/template-catalogs/`。

明确要求快速、直接 SVG→PPTX 或跳过策略时采用 Quick：减少规划文档和互动，直接完成有依据的页序、SVG、质量核对与导出；不能跳过事实、路径、资源、许可证和交付验证。页数少不是自动选择 Quick 的理由。上游 Confirm UI、模板库自动发现和服务器不是本包默认操作。

仅当任务根目录已提供离线模板/图标 ZIP 时，按 `<skill-root>/references/offline-assets.md` 查询并选择精确 ID，保留署名与权利限制；未提供素材包时直接手工编写 SVG 或使用用户本地图片。build 通过明确 resources 映射解析本次图片和图标；保留已有路径、原生形状与普通可编辑文字。需要显式文字轮廓时仅使用 usage 中受限 text-outline 路径，生成 SVG 后再 convert；不等价复杂 shaping。几何布尔只限明确支持的子集，不静默替换或自动安装通用后端。

## 图片页面重建

当图片是待还原的整页画面，采用 Quick 的图片重建分支。先确认页面边界、顺序、方向和画幅，仅在当前宿主模型具备直接看图能力且用户已提供本地图片时分层重建文字/形状/图表；不依赖无头浏览器截图或外部 OCR 服务，无法准确读取的内容明确标记，不捏造。原生重建不等于把整页图片贴满，只嵌入获准使用的图像内容。由于无无头浏览器与客户端渲染环境，不执行导出后的视觉截图比对（`visual_validation=not_run`），不得宣称视觉匹配。PDF 输入另受 PyMuPDF 许可与部署条件约束，不自动安装或转换。

## 美化已有 PPTX

若要求“保留措辞、页数、顺序，只改善版式”，遵循上游 Beautify 的 1:1 不变量：完整核对原文和数据，重新规划视觉，再新建 SVG/PPTX。明确 Quick 时才缩短策略环节。analyze 的内容输出仍须核对实际覆盖，不能仅凭摘要证明原文覆盖，必须读取实际 authoring/原稿内容并逐项校对。若目标是保留已有原生结构，只修改选定对象，走下方原生编辑而不是重生成。客户端渲染效果留待用户本地 PowerPoint/WPS 核对。

## 四类可复用模板

| 类型 | 保留的意图与边界 |
| --- | --- |
| Brand | 品牌身份、颜色、字体和获准的标识资源；不自动决定页序、内容或 Master/Layout |
| Style | 论证/证据习惯、视觉节奏、信息密度与表达规则；不固化来源的受众、页数、内容或画布 |
| Layout | 显式 Master/Layout/占位槽与几何契约，不把普通重复形状自动升级为布局 |
| Deck | 可复用页面角色/页组与组合范例；不是直接修改参考 PPTX 原件 |

按用途创建独立、可移植的模板工作区，保留来源事实与推断的区分、素材许可和依赖闭包。Brand/Style 单独使用保持 flat；Layout/Deck 拥有结构时才按完整显式元数据构建 structured。上游允许四类组合，每类最多一个明确工作区，Layout 对结构优先于 Deck；不能据此在未验证/未开放的 TL 入口强行执行。

template-import 提取参考材料，template-create/register/apply/preview 分别验证独立发行完整性与输入。可以整理需求与合法素材、说明缺口；不能调用内部 apply_template 绕过，不把支持目标写成已完成服务。

## 原生编辑与往返

已有 PPTX 的填充、选定文字/对象调整、原页重排/重复或只改备注/运动，采用 import→明确编辑清单→rebuild。使用源包生成的 authoring 名称及原生身份，未涉及内容保持原状，页序由 page_plan 声明。上游会按支持范围恢复未改页并补丁/重建已改对象，不承诺任意 Office 特性或整个 ZIP 的字节无损。对不支持对象、遗漏、退化和诊断必须保留，不能把空白或对象计数冒充完整读取。

## 动画与普通演讲者备注

build/rebuild 在支持的上游契约内处理普通文本备注、无声转场和动画配置。先验证 slide/group ID 与时间参数，再核对结构及客户端播放；动画 XML 存在不等于播放已验收。普通备注的生成、读取和往返保留，不改为音轨。

旁白合成、音频处理、字幕对齐和视频导出不再提供；不调用 TTS 服务、FFmpeg、PowerPoint 视频导出或下载模型。包含旧媒体配置的请求须明确报告不支持，不能当作无声普通演示继续处理。既有原稿内嵌内容的保留范围仍以实际往返回执为准，不承诺任意媒体无损。

## 操作边界与交付异常

## 范围与结果核验

- 保留固定上游原生生成、模板、往返、普通备注与无声动画能力，按职责拆分并以安全入口接入；旁白合成、字幕、视频处理已移除；不是以小型重写替代上游。当前 `build` 使用适配后的上游 builder；`convert` 是精简安全快捷入口。不会擅自把整页图片当原生可编辑内容。
- 新建 SVG：每批 1–50 页，单页 4 MiB；XML 每页 20,000 节点、深度 80，path/points 50,000 词法 token；use 展开前限制累计 20,000 节点和 32 MiB UTF-8 内容。内嵌 PNG/JPEG/SVG，栅格 1,600 万像素，嵌套深度 4。convert 拒绝外部资源和 data-icon；build 仅通过显式 resources 名单展开 PNG/JPEG/SVG 与项目图标，不扫描目录。全部入口拒绝 DTD/实体和脚本；普通 `convert/build` 不接受任意外置 native payload 或 source_package 路径。
- build 可显式提供 UTF-8 `.md` 主题规范（最多 1 MiB），保留上游字体/母版文字样式/颜色解析。本版不接受新音频、转场音效或旁白时间配置；不得将其静默丢弃后继续。
- PPTX/工作区 ZIP 经包成员、路径、关系和累计预算检查；`rebuild` 从已验证原始 PPTX 再建私有基线，不信任上传 backing/config 的文件访问权限。只应用明确声明的编辑和覆盖，不承诺任意对象、SVG/CSS、动画或整包无损。各入口预算与未支持范围见 usage。
- 不修改/覆盖用户源文件或安装目录。高级操作的独占私有目录在创建前登记、固定身份并于生产结束后清理；替换、异常链接或清理失败则保留并报告。不扫描历史文件。私有目录是一个受控整体，不支持同一用户并发注入文件；进程强杀不保证清理。私有任务工作区由公开 runner 管理；模型自建 SVG/JSON 若属临时输入，创建前用本包清理入口登记，完成后按原清单收尾，不能事后认领或扫描历史文件。
- 对写文件命令检查 `status=verified`、`publication.published=true`、实际主文件以及 `validation` 的结构结果。结构验收不代表视觉验收；紧凑回执省略固定的未运行视觉验收字段，缺失按未运行处理；`visual_validation=not_run` 不能改写为视觉通过。按用户任务核对页序、文字、数据、可编辑对象和版式，客户端不可用时明确未验证。
- `inspect` 只核对页码、内容范围、退出码及分页是否完成，不要求发布回执。默认与最大回传预算均为 32 KiB；单页自身过大时按原命令和游标自动返回无损片段，完成后恢复整页分页，显式 `--within-slide` 仍可对全部选中页分片。退出 3 保留已读内容并说明遗漏，不能当全文。点位、缺值与重组方式见 `<skill-root>/references/usage.md#inspect-只读提取与分页`。
- 业务、归档和清理独立核对。自动归档以已验证发布回执中的原始 SHA-256 绑定主文件；独占发布链接前比对源与完整候选，摘要不符以 `archive_digest_mismatch` 拒绝，发布后仍复核。完成归档尝试后清理 runner 私有工作区。清理失败时保留已验证的归档成功状态，另报 `cleanup.cleanup_complete=false`，不扫描删除未知文件。生成失败不称交付成功；主文件已生成而归档失败时保留主文件，只按 `<skill-root>/references/usage.md#预算回执与恢复` 的原始摘要重试归档，不重跑转换。
- 所有自动最终文件回执都在顶层提供 `final_deliverables`、`archive_attempted`、`archive_status`、`archive_verified`、`archive_message`、`archive_user_notice`、原始 `sha256` 与 `cleanup_complete`。`--verbose` 和归档/清理异常还保留原有 `archive`、`cleanup` 对象及逐项诊断。只有归档契约、数量、名称、摘要和每项状态均匹配时才报告完整成功；失败或部分结果依照 `archive_user_notice` 如实说明，不表示验证过云上传。失败、部分成功或归档结果未确认时，默认回执中的 `archive_diagnostics` 给出已知原因。按原因条目的文件名和中文 `message` 说明实际发生了什么，不能确认具体原因时明确说明。批次原因可覆盖整份清单。隐藏归档路径、任务标识值和原始异常日志。
- 用户回复中的文件名和归档状态按 `<skill-root>/references/usage.md#预算回执与恢复` 处理，不提供文件路径链接，也不以归档副本代替主文件。模型按回执核验实际主文件。已有自动收尾不重复登记、归档或清理。

## 临时输入清理

随包清理模块的来源见 `<skill-root>/references/cleanup-upstream.json`。

自行创建临时 SVG 或 JSON 时，先运行本包 `"<skill-root>/scripts/.venv/bin/python" -I -B "<skill-root>/scripts/lifecycle.py" check`，核对退出 0、`status=environment-ok` 和 `task_writable=true`。保持任务目录，通过同一脚本调用 `plan 清单.json --file 临时.svg --deliverable 演示.pptx`；按需重复 `--file`，用 `--protect` 保留用户原件。先确认清单和临时名尚不存在，退出 0 后才创建临时输入。

多页往返在创建前一次登记会用到的工作区 ZIP、每张编辑 SVG、页序 JSON 和重建 JSON；仅为本轮中间结果的分析 JSON 也一并登记。每个名字由一份清单管理。处理途中新增草稿时，可用另一份清单登记尚不存在的新名字，已有清单继续管理原先的文件。用 `import` 和 `analyze` 创建纯中间结果时，在命令末尾加 `--cleanup-manifest 清单.json`，核对 `archive_status=not_required`。单独交付 ZIP 或分析报告时使用默认归档入口。

业务进程退出且验收通过后，调用 `seal 清单.json --outcome success --verified --archive-status 实际归档状态`；业务失败则用 `seal 清单.json --outcome failed`。再调用 `clean 清单.json`，核对退出 0、`cleanup_complete=true` 和 `manifest_removed=true`。清理失败只按原清单恢复。此入口管理调用方登记的临时项，归档和 runner 私有工作区仍由业务入口处理。
