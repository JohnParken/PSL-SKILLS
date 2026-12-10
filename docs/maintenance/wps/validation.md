# 验证方法、样本证据与未验证范围

维护路径说明：本页以宿主确认的 PSL-SKILLS 仓库根目录为基准；`skills/wps/` 是源码目录，`docs/maintenance/wps/` 是维护证据目录。先确认仓库位置；不能从独立运行包推断仓库。原记录的测试数量、平台、版本与结论保留历史含义，不代表当前重跑。测试仅在源码树执行，不随精简运行包分发。

测试脚本路径已按当前布局更新至 `skills/wps/scripts/test/`；下文历史测试数量、平台及结论仍为当时记录，不代表本次重跑。测试只用于维护，生产不得调用。

本次新增MS-DOC安全文字降级：默认data策略与显式严格回退、控制符前后正文、嵌套域/隐藏指令、对象/无锚点标记、CP位置、损坏/加密/预算拒绝均用隔离合成fixture验证。以下旧现场记录保留原日期和策略，不将历史拒绝当作当前默认行为；当前策略以 `skills/wps/references/format.md#fib与正文规则` 为准。本机获取汕头装订标准公开原件因TLS握手超时未成功，不宣称本次真实原件复验通过。

## 目录

- 读取质量基线与资源测量 (`docs/maintenance/wps/validation.md#读取质量基线与资源测量`)
- 真实大型 WPS 测量和无转换快速路径 (`docs/maintenance/wps/validation.md#真实大型-wps-测量和无转换快速路径`)
- 当前验证范围 (`docs/maintenance/wps/validation.md#当前验证范围`)
- 纯 Python 最大化读取 (`docs/maintenance/wps/validation.md#纯-python-最大化读取`)
- 最大模式二进制读取 (`docs/maintenance/wps/validation.md#最大模式二进制读取`)
- 私有样本对照与 PNG 读取 (`docs/maintenance/wps/validation.md#私有样本对照与-png-读取`)
- 二进制表格分组与合并 (`docs/maintenance/wps/validation.md#二进制表格分组与合并`)
- 公文预设核稿 (`docs/maintenance/wps/validation.md#公文预设核稿`)
- 二进制图表缓存 (`docs/maintenance/wps/validation.md#二进制图表缓存`)
- 绘图锚点与说明 (`docs/maintenance/wps/validation.md#绘图锚点与说明`)
- 真实失败样本的受限修复 (`docs/maintenance/wps/validation.md#真实失败样本的受限修复`)
- 分支增量：MS-DOC 段落来源范围 (`docs/maintenance/wps/validation.md#分支增量ms-doc-段落来源范围`)
- 分支增量：CHPX/PAPX 观测来源关联 (`docs/maintenance/wps/validation.md#分支增量chpxpapx-观测来源关联`)
- 农业银行官网公开 DOC/PDF 实测 (`docs/maintenance/wps/validation.md#农业银行官网公开-docpdf-实测`)
- 中行、建行、工行官网公开文档实测 (`docs/maintenance/wps/validation.md#中行建行工行官网公开文档实测`)
- 可复现的本地检查 (`docs/maintenance/wps/validation.md#可复现的本地检查`)
- 样本与未验证边界 (`docs/maintenance/wps/validation.md#样本与未验证边界`)
- 历史证据 (`docs/maintenance/wps/validation.md#历史证据`)

## 纯 Python 最大化读取

2026-11-13 新增显式 `--reading-mode maximum`：组合既有 MS-DOC 有界恢复与附加故事，新增 OOXML `w:txbxContent` 独立 story 和 RTF 已验证目标组隔离解析；默认 standard 行为不变，结构/资源/加密门禁不降级。macOS / bundled Python 3.12 的变更前 551 项与变更后 558 项 WPS 单元测试均通过。用户指定的 WPS Office `12.1.0.26899` 暂无真实样本，且明确不使用外部后端，因此当前只证明合成契约，不证明该版本生产、私有格式、布局或客户端显示兼容。实现、命令和详细未验证范围见 `docs/maintenance/wps/maximum-reading-20261113.md`。

## 最大模式二进制读取

当前版本在 `--reading-mode maximum` 中按存储坐标保留未受字段和未解释片段属性影响的一级表格行。可验证的行内合并和纵向合并角色保留在行记录中。直接段落属性按其存储结束符定位，普通段落也可读取。正文及页眉文本框的附表提供独立文字范围，并按唯一的存储形状编号关联已验证的锚点。默认读取契约继续覆盖原调用方式。

合成预期来自明确写入测试夹具的文字、CP、格式操作和形状编号。分别核对表格中有字段和无字段的行、字段跨边界、未解释片段属性、单元格及合并、段落属性、文本框分区与锚点、异常及有界输出。真实图形、图表数值、完整表格分组和版式仍需独立验收。详见 [合成集成回归](../../../skills/wps/scripts/test/test_wps_msdoc_maximum.py) 和 [文本框附表回归](../../../skills/wps/scripts/test/test_wps_binary_textboxes.py)。

依据微软公开 MS-DOC 的直接段落属性及表格属性、形状和文本框记录说明。 [直接段落属性](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/61b635c3-2c44-4155-bf17-fec281b30c71) · [表格属性](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/b39a6648-501c-4361-8366-4f042f579469) · [形状记录](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/26fcafc0-554b-46bc-aebf-c755276c77a4) · [文本框附表](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/9f17f89a-64d6-4546-a811-e62e1d238102) · [文本框记录](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/d0a81fe8-f9e8-4130-9233-84732e3d9420)

真实公开样本按固定版本取得，大小 125952 字节，SHA-256 为 `59ea15f76da2ae5a9cf9592a2c7623918c8e385dc9f587233a44ce166b2e5e8d`。standard 和 maximum 均返回 partial、24 段和 4 个观察行，每行 4 个单元格。正文和段落 JSON 哈希均符合历史独立解码基线。maximum 另外返回 4 个含居中操作的存储结束符，CP 为 183、188、193、198。该样本未覆盖新增文本框关联或合并恢复。中山和工行两份官网附件本轮因域名解析失败未取得。用户报告的原件未随任务提供。 [固定样本](https://github.com/listeng/wps2md/blob/c4ae028156e44ed8b57ef879dc7bd1d14750c0f1/tests/sample.wps) · [独立正文基线](wps-public-candidate-evidence.json)

- macOS 27.2.1 arm64、Python 3.14.10、Expat 2.7.4。WPS 自检和严格结构检查通过。源码回归 583 项全部通过，包含 25 项新增合成测试。运行包安全测试 11 项通过。独立只读 WPS 包的精确清单、创建读取编辑和 maximum 文本框读取 3 项通过。合成 CLI 核对退出 3、可解析的 JSON stdout 和输入字节完整。
- macOS Python 3.12.12。读取自检和 25 项新增回归全部通过。
- `git diff --check` 通过。仓库导读检查覆盖 56 页和 597 个本地链接。WPS 版本及链接通过，仓库级命令因其他 5 个 Skill 共 10 处版本不一致退出 1。全仓独立安装在较早的工作区状态通过 13 项，最终复跑遇到同时维护的 DOCX 新脚本尚未列入清单，测试在初始化中止。单独安装 WPS 验收通过。
- Pylint 未安装，未执行。Linux 目标容器、Windows、实际 WPS 客户端、用户原件和真实业务宿主回传均未验证。

## 二进制表格分组与合并

版本 `20261113.1824.3921` 在最大模式中建立一级表格索引，读取存储列边界、显式横向合并和可配对的纵向合并。独立的本机 HWPF 对照逐项核对表的 CP 范围、物理行列、合并标志、单元格两侧边界和合并范围。私有原件及回读数据仅用于本机运行，仓库只保留合成夹具。原件 CLI 返回 `partial` / 退出 3。读写边界和标准库依赖保持原约定。

合成回归覆盖相邻表格的样式、方向和段落框架分界，无法确认的书签及未读行分界，横向合并与拆分、带有非空延续或不一致边界的纵向合并。真实样本的横向合并缺少独立实证，横向行为由合成夹具验证。依据 [MS-DOC 表格概述](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/5b45f0e7-7760-4fdb-af88-0146de2feb4c)、[行列初始定义](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/de06ec41-a0ac-4046-9096-cdfaa0091ad9)和 [纵向合并标志](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/1af35534-516e-4b58-986e-f2084bd6d56f)。

macOS arm64 / Python 3.14.10 上通过 WPS 自检、严格结构检查、644 项源码回归和 11 项通用打包安全测试。只读包验收在 Python 3.12.14 上 16 项全通过，包括 WPS 表格分组与合并。最初使用 Python 3.14.10 时 15 项通过，`tl-docx` 因该解释器缺少依赖而跳过。Pylint 缺失，未执行。云端 Linux、WPS 客户端版式、嵌套表格及完整样式仍待验收。项目文档检查仍报告其他 Skill 的既有版本差异。

## 二进制图表缓存

版本 `20261113.1921.0201` 从浮动 OfficeArt 锚点和行内 PICF 的直接 SpContainer 定位三级 FOPT 的 metroBlob，沿兼容包里的内部 OPC 关系读取经典 Chart 部件。在最大模式的 `binary_charts` 输出存储的分类、数值、点索引、缺口及来源。缓存以原始字面值返回，工作簿连接只记录状态。 [OfficeArt 三级选项](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-odraw/a687e90c-1748-4f57-8758-be31cfb36185) · [Graphic Frame Doc](https://learn.microsoft.com/en-us/openspecs/office_standards/ms-oi29500/a76a4974-881b-4ca5-98fe-a758cda15e82) · [DrawingML 缓存](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.drawing.charts.numberingcache?view=openxml-3.0.1)

- 私有 MS-DOC 样本在本机通过入口验收。单独按 ZIP 中央目录和内容类型定位缓存，再从 XML 逐项对照标题、系列、分类和值，另按 PlcfSpa 与单字符 CHPX 分别核对两种锚点。确认原件字节未变、默认和最大模式正文一致、最大模式 JSON 可读且退出 3。私有文件及读出明细未落盘到仓库。没有用 PNG 推断原始值。
- 合成回归覆盖精确字面值、稀疏和缺失缓存、相互重叠的图片记录、错误部件与外部关系、XML 与资源门禁、默认行为和只读安装。真实样本用于饼图兼容记录，其他分类/值图表类型未做真实样本验证。 [缓存回归](../../../skills/wps/scripts/test/test_wps_binary_chart_cache.py) · [锚点至 CLI 回归](../../../skills/wps/scripts/test/test_wps_binary_charts.py)
- macOS 27.2.1 arm64、Python 3.14.10、Expat 2.7.4 下，WPS 源码 665 项、通用打包 11 项、入口自检、严格结构检查及 `git diff --check` 通过。独立包使用 Python 3.12.14 和 Expat 2.8.3，17 项均通过。WPS 导读与选路已人工同步，全仓导读检查仍报告其他 Skill 的既有版本差异，选路与加载快照全仓检查仍有其他 Skill 的已知差异。Pylint 未安装。Linux、Windows、WPS 客户端图形显示和业务宿主真实回传未验收。

## 私有样本对照与 PNG 读取

版本 `20261113.1704.0062` 在最大模式中恢复更多一级表格行，按直接或组合锚点关联文本框，并在 `binary_images` 返回存储 PNG 及引用。图片字节由 `--include-image-bytes` 显式请求。运行时仅用 Python 标准库。Apache POI HWPF 5.4.1 用于本地独立对照。规范依据见 [段落属性](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/484822ee-a9d9-4af4-8423-29fda67a6a58)、[文本框记录](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/d0a81fe8-f9e8-4130-9233-84732e3d9420)、[PICF 与绘图数据](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/dedb7505-8cc4-4053-aa2d-431b18d4bd97)及 [PNG BLIP](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-odraw/7af7d17e-6ae1-4c43-a3d6-691e6b3b4a45)。

- 用户提供的一份 MS-DOC 文档只在本机临时核对。最大模式的 14 段相邻表格行、197 个行范围和 855 个单元格范围及文字与 HWPF 的读取逐项一致，未确认表格标记从 1050 减为 0。独立核对 30 个绘图锚点、13 个组合、27 个文本框索引与形状编号及 8 份原始 PNG 字节。行内及浮动共 13 处图片引用。默认和最大模式仍为 partial。原件、图片、文本及明细对照输出未写入仓库，临时副本已清理。
- macOS arm64 / Python 3.14.10 / Expat 2.7.4 上，WPS 源码回归 619 项、打包安全测试 11 项、自检、严格结构检查和 `git diff --check` 均通过。独立安装验收 15 项中 14 项通过，含只读 WPS 包的 PNG 回读，1 项因该解释器缺 `tl-docx` 所需的 `python-docx` 跳过。本地原件 CLI 在 Python 3.12.14 下核对 stdout JSON、空 stderr 和退出 3。
- 描述和读取路由已人工复核。项目文档检查仍报告 ET、OFD、table-workflow 和 XLSX 的既有版本差异。人工选路和静态加载快照的全仓检查仍受其他入口变动影响，WPS 相关条目已同步。Pylint 未安装，未执行。云端 Linux、真实业务宿主回传、客户端版式、全表分组与纵向合并配对、PNG 像素渲染和图表原始数据仍待验收。

## 绘图锚点与说明

当前最大模式从已确认的正文和页眉页脚锚点读取同故事、同形状编号的唯一 OfficeArt 记录。类型及主 FOPT 中的名称、说明、艺术字携带存储偏移。重复编号、不可输出的锚点和未识别记录继续提供现有 partial 证据。合成回归另覆盖倒序绘图标记、字段指令隔离、非法 UTF-16LE 和资源边界。 [OfficeArtContent](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/8699a984-3718-44be-adae-08b05827f8b3) · [绘图故事标记](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/c6897532-dffa-4106-a616-003afdd1df76) · [FSP](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-odraw/8a7e7be3-0582-4461-9400-29d7eda8497d) · [FOPT](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-odraw/10dc2fe1-9e69-48dc-a1d1-2921dfb9c28e) · [艺术字存储文字](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-odraw/c2dfbfd1-9652-40c2-a8d2-1f292bae61b5)

- Apache POI 的 `FloatingPictures.doc`（335360 字节，SHA-256 `41cc0cd8f2d7390266f844f5bddbcd29d08ac5338abc33832d9c9a6ed5d0f85d`）走原件统一入口。两个模式均返回 partial 和相同的 177 段。最大模式匹配 4/4 个绘图锚点，均读到 picture frame 类型。锚点数与上游测试的四个 Escher 锚点一致。此样本没有返回说明文字。 [样本](https://github.com/apache/poi/blob/cba8f2740f45a6f5e906dc807f8d50c7da8b59a3/test-data/document/FloatingPictures.doc) · [上游图片测试](https://github.com/apache/poi/blob/cba8f2740f45a6f5e906dc807f8d50c7da8b59a3/poi-scratchpad/src/test/java/org/apache/poi/hwpf/usermodel/TestPictures.java)
- 同一来源的 `watermark.doc`（20480 字节，SHA-256 `e6e74961fc41a00744b0f945639b4194d72028bb05589b069f56a09befd970be`）保留原件拒绝状态。维护验证仅在内存副本中将一个存储目录项的未使用起始扇区从 ENDOFCHAIN 改为零，以定位未改动的 Table Stream。副本整文件仍因 FIB 布局不匹配被拒绝。单独调用 OfficeArt 解析器按页眉 PlcfSpa 编号 1025 取到原记录的艺术字 `DRAFT CONTRACT`，与上游断言一致。页眉标记 1 先于正文标记 0，解析按唯一标记匹配。此项为原始记录级验收。 [样本](https://github.com/apache/poi/blob/cba8f2740f45a6f5e906dc807f8d50c7da8b59a3/test-data/document/watermark.doc) · [上游水印测试](https://github.com/apache/poi/blob/cba8f2740f45a6f5e906dc807f8d50c7da8b59a3/poi-scratchpad/src/test/java/org/apache/poi/hwpf/usermodel/TestOfficeDrawings.java)

macOS arm64 / Python 3.14.10 上，599 项 WPS 回归、11 项打包安全测试、2 项只读 WPS 包核验、自检、严格结构检查和 `git diff --check` 均通过。Python 3.12.12 上，16 项新增回归通过。全仓独立包验收两次因运行期间 DOCX 源码变化在收尾核对失败。项目文档检查覆盖 56 页和 602 个本地链接，WPS 版本及链接核对通过，其他 4 个 Skill 的 8 处版本差异仍待同步。Pylint 未安装。用户原件、WPS Office 客户端、Linux 目标容器、Windows 和业务宿主回传尚未验证。

## 分支增量：MS-DOC 段落来源范围

本次分支针对二进制 MS-DOC 的原始段落 CP 范围增加**默认关闭**的可选来源信息：`--binary-paragraph-sources`。默认 JSON/退出码和原有文本处理不变；对经过字段过滤、占位符或标记替换的故事明确拒绝输出虚假精确来源。未新增 WPS 格式兼容模式，不修改 CFB/CLX 安全边界。

本轮已在 Linux/Python3.13 标准库环境，对独立 CP 范围算法运行 **5 项隔离单元测试，全部通过**。合成 CP 计算测试的结果不能代替完整解析器验收；可选字段模式无实际文本转换时保留来源，实际字段/占位替换时明确放弃精确对齐。仓库分支新增 11 项 MS-DOC/CFB 合成集成测试。**GitHub Actions Linux** 两个独立环境（Python 3.11、3.13）均完整执行 WPS **435 项测试且全部通过**，环境自检通过、`check_skill.py skills/wps --strict` 通过（运行 `41178515332`，基于提交 `859106446b74f34e3d3b50dc287a2b42dbcd198d`）。这不是目标业务容器的真实宿主集成验证，也不是原生 WPS 文件的语义验收。没有真实 WPS 原生全文及独立段落位置预期，本次不宣称实际生产兼容性提升已被验证。分支审查完成前保持候选状态。

## 政府官网真实 CFB 附件（内容级有限核对）

政府官站页面中的 `.wps` 下载链接已由维护 CI 依真实 HTTPS 地址检查：10 份候选中 7 份成功下载且均为 CFB/OLE；6 份进入受控 MS-DOC 解析（结果均为 `partial`）且与独立 MS-DOC FIB/CLX 解码器的**全文和段落数组**一致；1 份含未支持的字段/对象/C0 控制字符，按设计明确 `unsupported`。另 3 份深圳站附件发生 TLS `BAD_ECPOINT`，属于网络受阻而非格式不兼容。固定附件 SHA、官网链接、段落计数及详细受限结论见政府文件实测 (`docs/maintenance/wps/wps-government-validation.md`) 和机器证据 (`docs/maintenance/wps/wps-government-evidence.json`)。

此证据证明官方**公开发布与实存 CFB 内容**，不是 WPS Office 实际生成软件/版本认证；另一套解码器仍共用 CFB 容器基础设施，未获取由 WPS Office 独立导出的全文、人工作业表格或可视化验收。项目严格 `verify_wps_sample.py` 的原生生产来源验收仍**未完成**，不能称为完整 WPS 支持。实测来源为 GitHub Actions Linux / Python 3.13，维护流程 `41181030181`；运行时 Skill 不下载附件。

## 分支增量：CHPX/PAPX 观测来源关联

在已有 `--binary-paragraph-sources` 的精确存储 CP 坐标上，新增加法关联 `paragraph_evidence`：仅对 `--hidden-text annotate` 已解析的 CHPX run 区间给出 CP 交集；对 PAPX 直接支持的一级表格行结束标记，只给出结束符属于哪个段落的证据。若 CHPX 观察区间重叠/不合法，不声明精确链接；字符最终格式、可见性、修订和网格始终为 unknown。没有新增读取器、写入器或私有记录猜测。

**实际验证**：GitHub Actions Ubuntu Linux / Python 3.11 和 3.13 独立运行，WPS Skill 各 **443/443 项单元测试通过**、无失败或跳过，入口 `--check` 输出 `environment-ok`，严格 `check_skill.py skills/wps --strict` 输出 `OK skills/wps`。来源：workflow run `41178785301`，测试提交 `1e5fd08c70d30b33b1b3e415eebbdac75f51a4ab`（3.11 job `124471737217`，3.13 job `124471737020`）。这验证了仓库代码及合成测试，不是生产业务容器或 Word/WPS 真实原件全文语义验证。当前尚未取得可核实来源的原生 .wps 和独立段落/格式预期，未运行真实软件布局测试。保留 Draft PR，不合并主分支。

## 农业银行官网公开 DOC/PDF 实测

2026-10-31，维护 CI 针对中国农业银行官网正式公开下载附件，按实际内容而非文件后缀识别格式：共 8 份全部下载；3 份名为 `.doc` 的广东省分行文件实为 ZIP/OOXML，分别 `ok` 读出 16/9/12 个段落；广西两份 `.doc` 实为 CFB，其中桂林分行 76 个段落以 `partial` 返回并记录对象缺口，南宁分行因容器严格结构门禁拒绝；另三份总行附件为 PDF，不属于本 Skill 可用输入。所有 SHA、来源链接和原始错误见农业银行验证报告（`docs/maintenance/wps/wps-abc-official-validation.md`）及机器证据（`docs/maintenance/wps/wps-abc-official-evidence.json`）。这不是原生 `.wps` 的生产版本或全文视觉认证，不能绕过 CFB 检查提升“成功率”；测试通过说明分支路由与声明的有限读取范围。

## 中行、建行、工行官网公开文档实测

维护 CI 在三家银行官方公告中的 10 个办公附件直链上分别执行**受限真实下载与文件内容签名识别**：中行 2 份 .docx 均下载、识别 OOXML 且以 ok 提取 16/14 个段落；工行 2 份下载，其中 1 份 .docx 为 OOXML/partial（1 段，报价标题锚点缺失），1 份 .doc 为 CFB/MS-DOC/partial（1 段，另一个独立 FIB/CLX 算法的全文和段落数组一致）；建行两处官网的 6 份 .doc/.docx 均因 `UNSAFE_LEGACY_RENEGOTIATION_DISABLED` 下载失败，无文件字节可解析，**不计入解析成功或失败**。CI 运行 `41183896639`，精确 URL/SHA-256、锚点及受限结论见三行实测报告（`docs/maintenance/wps/wps-three-banks-official-validation.md`）和机器证据（`docs/maintenance/wps/wps-three-banks-official-evidence.json`）。不禁用 TLS 证书验证或降低协议安全条件，不从第三方副本替代原件。

四份已读取文件均非已验证的原生 .wps，包含 3 份 OOXML 和 1 份 CFB/MS-DOC；不能以 4/4 推论 WPS 专有格式兼容，也不能将算法一致当成 Office 应用人工逐段验证。生产读取器、安全边界及公共 `partial` 契约未因该维护测试修改。

## 真实失败样本的受限修复

本次基于中山市政府实际公开的“佐证材料.wps”（原件 SHA-256 `3ccedb9e26d89410796508531912169559c0a0258303a085075e69829762375c`），确认 WordDocument 偏移 2546、CP249 的 `U+0008` 对应主故事 `PlcfSpa` 形状锚点。实现只读且显式的 `object_policy=placeholder`：保守替换该绘图标记后，真实文件返回 **partial、36 个段落**，保留图形资源、sprmCFSpec 生效状态及表格结构未知；显式text_policy=strict且object_policy=reject仍返回unsupported；此处为历史策略结果。真实对照通过本次维护 CI 只读原件哈希确认，不代表 WPS Office 独立图形语义验收；详见 绘图对象锚点（`skills/wps/references/binary-shapes.md`）。

中国农业银行广西南宁分行 .doc 文件已明确具备两个异常证据：总长度对 512 字节扇区余 51 字节且尾部非零、扇区对齐前缀 FAT 仍宣称物理范围之外的分配。本轮补充 `cfb_unaligned_physical_length` 和 `cfb_fat_unbacked_allocation` 定位，真实原件**继续被安全拒绝**。禁止自动裁剪、补零或忽略 FAT 约束；只有获得可靠原件生产和独立打开/内容预期证据后才可研究兼容读取。

GitHub Actions Linux Python3.11/3.13 全量 WPS **451 项测试均通过**、入口自检及严格 Skill 检查通过（本次开发分支的中间运行 `41185919368`）；真实失败源专项验证运行 `41185919275`。新逻辑为只读且基于证据的增加，不扩展原生格式兼容承诺，不启动 WPS/LibreOffice 或联网执行用户任务。

## 读取质量基线与资源测量

本轮不增加文件格式和新的解析功能，仅修正 `wps_diagnostics.py` 的对象覆盖摘要：`drawn_shape_anchor_not_rendered` 被正确归入 `objects.not_decoded`，保留原 `issues`、`partial`、来源 CP/SPA 偏移及受控记录，禁止在摘要泄露任意原文。新增三项诊断回归（图片与绘图混合、附加故事、原始位置与隐私保护），完整 WPS 单测由 451 增至 **454 项**。GitHub Actions Linux Python 3.11/3.13 已各 **454/454** 通过、`--check` 和严格 Skill 结构检查通过（代码阶段运行 `41188139777`）。

对政府官网已经取得的 7 份 CFB/OLE `.wps`，维护脚本 `tests/wps_government_attachment_probe.py`（仓库根目录，不在 Skill 分发包中）固定每份 SHA-256、受限正文 `partial` 状态、段落数量与已有的 6 份独立正文算法比对；新增 `frozen_baseline_verified` / `unavailable` / `mismatches`，**下载失败明确为本次未验**，不拿旧结果充当当前通过。Linux CI `41188139800` 实测 **7/7 可用且基线一致、0 不一致**，并非 WPS Office 人工独立全文/排版认证；之前的 6 可读 + 1 拒绝只对应旧版取证。

针对已支持的 MS-DOC 主正文，另外仅通过**仓库维护级合成脚本** `tests/wps_read_quality_profile.py` 和 Linux CI `41188139921` 记录资源曲线：1024/4096/16384 段默认分别约 75/299/1195 ms、峰值 `tracemalloc` 0.13/0.51/2.02 MiB；16384 段启用可选 CP 来源时约 1558 ms、峰值 7.01 MiB。该结果只反映当前 runner 和 Python 分配跟踪，**不是 RSS、用户真实文件性能或 SLA**。来源定位额外内存显著，暂不据合成数据冒险修改现有 CP 范围或正文解码算法；保留功能、预算与错误策略不变。

## 真实大型 WPS 测量和无转换快速路径

2026-11-01，维护任务从国家市场监督管理总局官网公开通知中下载 3 份实际 CFB/OLE `.wps`（2,453,504 / 23,040 / 149,504 字节），与已固定 SHA 的农业银行 621,568 字节二进制 `.doc`、中山市政府 43,520 字节 `.wps` 一起执行 `read_bytes(..., object_policy='placeholder')` 和显式 CP 来源定位的真实性能与输出校验。所有官方 HTTPS 来源限制域名与 32 MiB 大小，并冻结原件 SHA-256。维护脚本为仓库根目录 `tests/wps_real_resource_profile.py`，对应工作流 `.github/workflows/wps-real-resource-profile.yml`；业务 WPS Skill 不联网或写入这些样本。

真实大样本为国家标准委 2026 年推荐性国家标准计划附件，原件 SHA-256 `d07786795608fb919849e6e67a25073ce88f1bd0b264915b83576192ef35d493`。文件总长 2,453,504 字节，现有 MS-DOC 子集返回 `partial`、11 段、约 221,605 字节 UTF-8 正文，保留 `binary_table_structure_incomplete` 和 `nonstandard_header_clsid`。没有对象/字段实际替换时，此前即使使用 placeholder，也会构造整段逐字符复制列表。本次仅在**没有可能需要转换的存储标记**时取消这份中间列表；有实际标记则走原转换路径，继续保留对象、字段、批注和安全拒绝契约。

未优化代码快照的真实 CI `41286055996` 上，大型文件默认读取的 Python `tracemalloc` 跟踪峰值为 10,998,875 字节（10.49 MiB）；快速路径后的 CI `41286288182` 为 7,563,524 字节（7.21 MiB），**约降低 31%**。显式 CP 来源后的峰值由 10,794,032 降至 7,067,678 字节。这两个数据来自不同 CI 工作流程的实际执行，不能认为是完整进程 RSS 或所有文件的普遍收益。其他四份真实文件均核对 `partial`、段落数、冻结的正文 SHA-256，并验证 CP 开关不改变正文及段落哈希；其中农业银行对象占位实际发生转换，原有 `unavailable_after_text_transform` 仍保持。

新增 4 项合成回归分别覆盖仅选择策略但没有转换标记、真实 U+0001 对象替换、存储字段缓存和未知控制字符严格拒绝。代码阶段 GitHub Actions Linux Python 3.11/3.13 完整运行各 **458 项**且严格 Skill 检查通过（run `41286288142`）。对 2.45 MB 文件的读取耗时，在 CI 负载下存在波动，**没有证明稳定加速**，不把单次时延差解释为 SLA 变化。2.45 MB 文件只有 11 段，也不能替代之前 16,384 段的合成 CP 压测；当前没有调整 CP 来源字典结构、输出字段、缓存保留或解析资源预算。

原生 WPS Office 制作者软件/版本、可视化完整文档和业务宿主端到端调用仍没有独立认证。当前只是实际公开文件在既有支持子集内的资源与内容契约回归。
## 当前验证范围

历史基线 `20261029.1850.4782` 新增全局 DXF（0x088D）的结构读取与原始属性保留；data 自动选择已有精确 Word 头兼容路径，data/legacy 接受已观察的 CFB minor 0x003B 并诊断。strict 仍要求 minor 003E 与零头 GUID。未知私有记录不跳过，格式属性不应用于保存值，不宣称完整 WPS 私有格式支持。共用文件有界读取、加密/歧义流及资源门禁，不在失败后扫描或轮换策略。

机器可读证据 (`docs/maintenance/wps/reading-enhancement-evidence.json`) 的 `current` 为该开发分支当前摘要，已更新为上述 GitHub Actions 成功运行证据；`history` 只说明对应旧版，不作为当前版本、测试数量或包状态。历史基线在 Darwin arm64、Python3.12.14/Expat2.8.3 下 WPS 424 项与仓库表格分析接入 2 项通过，无失败或跳过。新增测试包括原文/保存值/缓存保留、CLI 退出 3 与完整 JSON、原件不变、DXF 错误边界/作用域/属性预算及 JSON 可序列化。本轮不重跑真实样本、不生成发布包；未运行 DOCX/OFD 全量测试或模型触发评测。Linux 目标容器不可用（docker/podman 未安装），Windows 未执行；本机结果不替代目标验收。结构检查、合成回归和真实文件语义验收分别报告。

## 可复现的本地检查

先完成 入口自检 (`skills/wps/SKILL.md#执行环境约束与首步自检`)，替换 `skills/wps`，在宿主确认的任务目录运行：

```console
python -I -S -B "skills/wps/scripts/read_wps.py" --check
python -I -S -B -m unittest discover -s "skills/wps/scripts/test" -p "test_*.py"
```

自检要求退出 0 和 `environment-ok`，并单独确认 OOXML 所需 Expat 可用；测试要求退出 0，区分通过与跳过。运行 契约示例 (`skills/wps/references/reading-assessment.md#可运行的契约示例`) 要求退出 0 和 `contract-examples-ok`。独立包验证检查 ZIP CRC、包内路径、每个文件与源码的 SHA-256、隔离运行及执行前后安装文件不变。

仓库严格检查是维护工具，不是独立运行包的依赖。维护者从仓库根目录使用 Python 3.10+ 运行 `python -I -S -B skills/skill-development-standards/scripts/check_skill.py skills/wps --strict`；普通使用无需获取相邻技能或仓库检查器。


## 样本与未验证边界

- 真实`.wps`正文/二进制表格生产来源验收未完成；合成二进制一级行单元格证据不是完整网格、合并或布局还原。真实验收方法见文档验收 (`docs/maintenance/wps/wps-real-validation.md`)。
- 不验证页面视觉、完整原生WPS格式、私有流等价、宏/外链执行或显示顺序；原值、格式解释与缺口按结果契约 (`skills/wps/references/reading-assessment.md`)分别消费。
- 独立模型选择和本地前向任务不等于真实宿主自动发现/触发；专用命名linter未安装，语法/人工命名审阅及结构检查不能冒充其结果。

## 历史证据

旧版环境、计数、描述字符数和默认策略仅保留在证据history (`docs/maintenance/wps/reading-enhancement-evidence.json`)及仓库维护记录，避免与当前契约混用。历史记录中的依赖工具或验证方法不授权当前标准库流程调用外部软件。业务读取只按当前入口和实际结果处理，不必先阅读维护历史。

## 公开 .wps 候选样本（非生产来源认证）

候选公开文件的来源、固定 sha256、上游 5 个原始测试断言、另一套标准库 MS-DOC 正文解码与 24 段全文一致性已记录于 `docs/maintenance/wps/wps-public-candidate-evidence.json`。维护 CI 是独立 job，只在运行时按固定提交取样本，保持生产 WPS Skill 不联网、零第三方依赖。它提高了公开文件的**文本算法交叉验证**证据，但没有证明原始创建软件版本或 WPS 可视化语义，不能改写原有“真实原生 WPS 验收未完成”的结论。样本含对象标记时 CP 与最终转换文本无法可靠一一对齐，保留 `unavailable_after_text_transform` 和 `partial`，不伪造格式证据。

## 公文默认标题样式统一（2026-11-05）

版本 20261105.1536.1792。公文主标题小标宋 22pt 居中，正文一至四级标题左对齐、16pt，依次黑体、楷体、仿宋、仿宋。显式段落对齐仍优先。标准参照 GB/T 9704—2012 第 7.3.1、7.3.3 条，正文标题左对齐属项目约定。保留字体声明及自然分页策略。既有 DOCX 转 RTF 样式解析器经回归验证可保留继承居中与显式右对齐。

macOS、Python 3.12.14、-I -S -B。DOCX 全量 399 项、WPS 全量 435 项通过，随后补强断言的 DOCX 生成 16 项和 WPS 转换 9 项通过。DOCX 严格检查通过。WPS 严格检查发现本轮前已有的忽略缓存，不清理历史文件。未运行专用 Pylint、Linux/Windows 或 Word/WPS 实机视觉验收。description 人工复核仍符合能力范围，无新依赖。Main-agent work：实现、说明同步及验收。Subagent execution record：本轮未调用子代理。

## 交付物新增硬链接后的归档

WPS 版本 `20261130.1704.4138`。测试用 WPS 创建入口生成合成 RTF 文档，并在归档复制前或复制完成后实际调用 `os.link`。两个场景均验证归档成功、主文件保留和副本逐字节一致。硬链接输入、软链接替换、同内容不同 inode 的替换、以另一个硬链接名重复交付和受保护输入别名均被拒绝。副本摘要不一致时，回执报告归档失败。

- openEuler 25.09 aarch64，非 root，Python 3.11.13 / Expat 2.7.1。WPS 交付回归 29 项和任务路径回归 14 项通过，严格结构检查通过，无失败或跳过。
- macOS arm64，默认 Python 3.9.6 未达到最低版本。项目 Python 3.12.12 / Expat 2.6.3 的 WPS 全量 829 项、独立包 24 项、归档回执 3 项和 WPS 运行时一致性 1 项通过，无失败或跳过。严格结构检查、项目文档和 diff 空白检查通过。

从仓库根目录执行 `python3 -I -S -B tools/run_skill_tests.py skills/wps/scripts/test -p test_wps_delivery.py`；任务路径套件改用 `-p test_wps_task_paths.py`。macOS 项目环境使用 `.venv/bin/python`，独立包套件使用 `-I -B tools/run_skill_tests.py tests -p test_skill_runtime_packages.py`。

两端未安装 Pylint。未验证线上 DeepAgents、云空间呈现、Windows 或 WPS 客户端渲染。本轮复核了原有 description 所述能力范围。

## 公文长标题与段距复验

WPS 版本 `20261130.2103.3618`。原样本 `test_workspace/real_render_check_20261130/pboc_icbc_tsinghua_memo.wps` 的 SHA-256 为 `d888934da75fc072e26ade4478962353dc12db0f0dd0b528eb93f890492950f3`。macOS arm64 使用 LibreOfficeDev 26.8.0.0.alpha0 的 Writer 导出 PDF 并用 Poppler 逐页查看。两份样本使用相同字体回退。原件两个正文段的 RTF 对齐控制均为 `qj`，完整正文段非末行的右缘最大差约 0.37 pt，首行缩进约 32 pt。

Writer 复现了主标题“况的专报”短尾行。仅在该样本的长标题中按语义加换行，并对“二、归档与渲染核验说明”显式设置 8 pt 段前距。复渲页面保持两行标题居中、正文可读，上一段末行至标题的基线距离由 28 pt 增至 36 pt。原件与修订样本的正文一致。当前公文默认格式用现有对齐、引号和新增局部覆写用例核对。本轮未验证金山 WPS 或 Microsoft Word 的渲染。

macOS 项目解释器 Python 3.12.12 通过 WPS 全量 839 项及独立运行包写入和回读用例。openEuler 25.09 aarch64 的 Python 3.11.13 与 Expat 2.7.1 通过公文默认格式 13 项和跨 Skill 对照 2 项。

## 2026-12-10 二进制格式核稿

本轮新增 `--profile review` 与 `--profile review-details`。合成 CFBF 样本分别写入有效 `nFib=0x00c1` 和 `0x010c`，独立设置格式字节并核对解析结果。验收覆盖中文字体与别名、样式继承和循环、分节单位与页面方向、段落和字符属性、原生列表覆盖、表行列宽和边框、页眉下边框及图形提示、RTF/OOXML 降级、坏偏移与超限，以及续读载荷的完整重组。格式字段依据 [MS-DOC](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/) 的属性求值、SPRM 和结构定义。

macOS 使用仓库 Python 3.12.12 及 Expat 2.6.3。系统默认 Python 3.9.6 低于运行门槛。openEuler 25.09 aarch64 容器使用 Python 3.11.13 及 Expat 2.7.1，以非 root 身份在禁网临时副本运行测试，仓库源只读挂载。两端 WPS 测试使用 `-I -S -B`。独立运行包测试的驱动器使用 `-I -B`，跨 Skill 用例的 TLL-XLSX 解释器从本机缓存准备到临时目录，使用仓库锁定依赖。WPS 生产入口依旧使用 `-I -S -B`。

从仓库根目录运行的检查如下。

```sh
PATH="$PWD/.venv/bin:$PATH" python3 -I -S -B -m unittest discover -s skills/wps/scripts/test -p 'test_*.py'
python3 -I -S -B skills/skill-development-standards/scripts/check_skill.py skills/wps --strict
python3 -I -S -B tools/check_project_docs.py
.venv/bin/python -I -S -B tests/test_runtime_packager.py
TLL_XLSX_TEST_PYTHON="$tll_test_interpreter" .venv/bin/python -I -B tests/test_skill_runtime_packages.py
git diff --check
```

Pylint 4.1.5 使用 Python 3.12.16，命令覆盖新增与修改的所有 Python 文件。

```sh
.venv-uv/bin/python -m pylint --persistent=no \
  --init-hook 'import sys; sys.path[:0] = ["skills/wps/scripts", "skills/wps/scripts/test"]' \
  --max-line-length=200 skills/wps/scripts/wps_review*.py skills/wps/scripts/test/test_wps_review*.py \
  skills/wps/scripts/read_wps.py skills/wps/scripts/wps_binary_headers.py skills/wps/scripts/wps_binary_table_fkp.py \
  skills/wps/scripts/wps_msdoc_charprops.py skills/wps/scripts/wps_paragraph_sources.py
```

独立 ZIP 核稿冒烟将运行包解压到只读目录，在独立任务目录和空 `PATH` 中执行两种核稿模式，核对列表起始号及行列宽。定向详查重组 21 个分片，核对段落缩进、任务目录内容和输入字节。既有样本冒烟覆盖 10 份 CFBF/MS-DOC，9 份返回可重组的 `partial`，1 份旧 DOC 的 PAPX 属性组含截断 SPRM，按 `corrupt` 拒绝。样本冒烟核对输入字节和输出契约，字段准确性的独立预期来自合成夹具。WPS/Word 客户端显示、实际分页、修订生效视图及图形渲染仍待分别验证。

| 检查 | 最终结果 |
| --- | --- |
| macOS 与 openEuler WPS 源码回归 | 每个平台 913 项通过，含新增 18 项，0 失败、0 跳过 |
| WPS 严格结构检查 | macOS 与 openEuler 均通过 |
| 项目文档与差异检查 | `check_project_docs.py` 和 `git diff --check` 通过 |
| 打包安全与独立包安装 | 13 项打包安全检查及 27 项独立运行包检查通过，0 失败、0 跳过 |
| Pylint | E、F、C0103、C0301、C0321 均为 0，另有 121 项 Convention、87 项 Refactor 和 21 项 Warning |

## 2026-12-10 复核旧 DOC 的 PAPX 尾字节

`test_workspace/downloads/doc_legacy_authors.doc` 为 Apache POI 的 `MarkAuthorsTable.doc`。本地 76,800 字节样本的 Git blob `acafa3aa4d57fa495b8bb0c2ec0eebf91ec680ce` 与上游树索引一致。复核期间样本 SHA-256 保持为 `42491fab86a86a7f67f4673c2d777a4c1eb5d8817e75da49e303a8a719b07d8d`。 [上游样本](https://github.com/apache/poi/blob/trunk/test-data/document/MarkAuthorsTable.doc)

第 82 号 FKP 从 `WordDocument` 流偏移 `0xA400` 开始。第 5 条 BX 指向该流的 `0xA5AE`，计长字节为 `00 07`，14 字节负载范围为 `[0xA5B0, 0xA5BE)`。负载包含 2 字节样式号、3 条完整 PRL（`0xA413`、`0xA414`、`0x2407`）及尾部单个 `00`。旧核稿器在流偏移 `0xA5BD`（文件偏移 `0x123BD`）尝试读取两字节 SPRM，误将尾部字节判为截断。MS-DOC 要求属性数组由完整 PRL 组成，Apache POI 的 SPRM 迭代器在剩余不足两字节时停止。本次兼容仅适用于旧式内联 PAPX 的扩展计长负载中完整 PRL 之后的单个零，并记录 `papx_trailing_zero_padding`。 [MS-DOC PapxInFkp](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/580510b8-df7a-467e-a51c-0d71eb15c7cd) · [Apache POI SprmIterator](https://raw.githubusercontent.com/apache/poi/trunk/poi-scratchpad/src/main/java/org/apache/poi/hwpf/sprm/SprmIterator.java)

macOS 对原样本执行只读核稿与 `--paragraph-range 1:3` 详查，两者均返回 `partial`（退出 3），依次完整重组 7 和 4 个分片，诊断位置一致。概况统计 214 段。对样本的内存副本改写尾字节为非零、改写最后一条属性使操作数不完整，两者均被拒绝。合成回归另外核对已解码属性继续生效、严格模式拒绝、奇长记录和外置属性截断拒绝，以及 FKP 声明长度越界拒绝。

`python -I -S -B -m unittest discover -s skills/wps/scripts/test -p 'test_*.py' -q` 在 macOS Python 3.12.12 和禁网 openEuler 25.09 aarch64 Python 3.11.13 各通过 916 项，均无失败、无跳过。两端严格结构检查通过。项目文档检查与 `git diff --check` 通过。Pylint 4.1.5 对本轮三个解析文件和一个测试文件执行 E、F、C0103、C0301、C0321 专项检查，退出 0。

## 2026-12-10 核稿概况编号去重与分页

以提交 `1c096ae8` 的核稿实现为基线，在 macOS Python 3.12.12 对同一份 `doc_legacy_authors.doc` 复测。样本 SHA-256 与上一轮一致。当前实现经 CLI 实际输出并逐页重组，始终返回 `partial`（退出 3）。概况由 `wps_review_v1` 更新为 `wps_review_v2`。展开 `numbering.paragraphs` 中的配置引用后，与旧概况逐字段一致，仅 schema 版本标记有别。

| 核稿范围 | 规范 JSON 字节数 | CLI 调用次数 |
| --- | --- | --- |
| 全文概况（214 段） | 102,913 → 54,635 | 7 → 2 |
| 第 1 至第 3 段详查 | 61,314 → 61,314 | 4 → 3 |
| 第 1 至第 10 段详查 | 117,076 → 117,076 | 8 → 5 |

82 个原生编号段落引用 11 份配置，5 个纯文本前缀候选保留原值。编号字段从 61,432 降为 13,154 字节。概况两次 stdout 分别为 32,768 和 32,414 字节，详查各非末页均为 32,768 字节。显式请求 32,769 字节得到参数错误（退出 2）。此处测量的是本地进程 stdout，宿主回传及模型收取的字节数未单独测量。

macOS Python 3.12.12 和禁网 openEuler 25.09 aarch64 Python 3.11.13 在 `-I -S -B` 下各通过 918 项 WPS 回归，两端严格结构检查通过。项目文档检查、`git diff --check`、13 项打包安全检查及 Pylint E、F、C0103、C0301、C0321 专项均通过。

## 公文预设核稿

`--profile review --check-preset official` 在现有 `wps_review_v2` 上返回预设检查结果。合成 CFB 夹具独立写入公文纸张、边距、样式、字体、段落行距和表格边框。测试逐项核对核心规则，通过无副标题与有副标题的缺失、单个及多个空段用例，并覆盖实测字节分页、游标范围、偏离聚合及 RTF/OOXML 降级。

在 macOS arm64、Python 3.12.12、Expat 2.6.3 下，`python3 -I -S -B -m unittest discover -s skills/wps/scripts/test -p 'test_*.py' -q` 通过 937 项。严格 Skill 结构检查、项目文档检查和 `git diff --check` 均通过。`python3 -I -S -B -m unittest discover -s tests -p 'test_runtime_packager.py' -q` 通过 13 项。仓库带锁定组件的环境执行 `python3 -I -B tests/test_skill_runtime_packages.py`，通过 27 项，包含只读 WPS 包内的预设核稿调用。Pylint 4.0.4 对受影响文件的 E、F、C0103、C0301、C0321 专项检查退出 0。全量诊断仍有 Convention、Refactor 和 Warning。

禁网 openEuler 25.09 aarch64、Python 3.11.13 在容器内临时源码副本上以同一命令通过 937 项，并通过 `python3 -I -S -B skills/skill-development-standards/scripts/check_skill.py skills/wps --strict`。首次直接在只读挂载上执行时，12 个需要在仓库根创建临时夹具的既有用例因写入受限失败。完成复跑后宿主仓库仍为只读挂载。

从仓库根执行的 Pylint 门禁如下。全量诊断使用同一解释器、文件列表和导入路径，移除 `--disable`、`--enable`，增加 `--output-format=json --score=n`。

```sh
test_workspace/tl-lint-20261114/bin/python -I -B -m pylint --persistent=n --max-line-length=200 \
  --init-hook="import sys; sys.path[:0] = ['skills/wps/scripts', 'skills/wps/scripts/test', 'skills/et/scripts', 'skills/et/scripts/test', 'tests', '.venv/lib/python3.12/site-packages']" \
  --disable=all --enable=E,F,C0103,C0301,C0321 \
  skills/wps/scripts/{read_wps,wps_review,wps_review_cli,wps_review_preset,wps_review_preset_structure,wps_review_tables}.py \
  skills/wps/scripts/test/{test_wps_review,test_wps_review_preset,test_wps_review_preset_structure}.py \
  tests/test_skill_runtime_packages.py
```

本地 Apache POI 旧 DOC 样本共 214 段。预设核稿在连续三次调用中返回 32,768、32,768、27,433 字节，均退出 3。重组结果删除 `preset_check` 后与普通核稿结果相同，源文件摘要一致。合成合规夹具用于确认公文规则通过，真实旧 DOC 样本用于确认普通核稿兼容性及预设分页。尚未验证 WPS/Word 客户端显示、实际字体替代、Windows 或真实业务宿主回传。
