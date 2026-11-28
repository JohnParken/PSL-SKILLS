# DPS 首版读取验收

2026-11-26，`dps` 发布版本为 `20261126.1805.4183`，上传导航版本为 `20261126.1731.2071`。维护用的外部文稿与转换器不属于运行依赖。可分发的包仅包含[运行清单](../../../packaging/runtime-manifests/dps.json)中的源码和说明。

## 真实文件与独立预期

原厂样本来自 WPS Office for Linux 12.1.2.28080 Debian 包。源包长 571917790 字节，SHA-256 为 `2fa999f60a71e21093ab49ef6d7f61d7668c844bfebf30907d2c290e460f9be0`。离线提取演示文件，逐件以原文件字节调用读取器。参照页和段落由独立的 LibreOffice Impress 26.8.0.3 在临时用户配置下另存 ODP 取得。逐页比较正常幻灯片中的非空段落，忽略空白字符，要求每段文字出现在读取器返回的同页标题、正文或单元格中。此项覆盖文本和归属，未核验像素布局、动画及 OCR。[原厂分发包镜像](https://repo.debiancn.org/pool/main/w/wps-office/wps-office_12.1.2.28080.AK.preread.sw_amd64.deb)

| 原文件或取得方式 | 字节 | SHA-256 | 独立预期及实际结果 |
| --- | ---: | --- | --- |
| WPS 原厂 green_for_general.dpt | 3890688 | `9253ae6edf90ea9651e6a0b5836e8422c3ace9236441bd3e4817a5e9472488fe` | 12 页，70/70 段按页匹配，部分图形未还原，退出 3 |
| WPS 原厂 party_culture_1.dpt | 7721472 | `4946b607c64eaea57f56960742fecefbe492356a06c4e5fd8f79511b75164014` | 12 页，88/88 段按页匹配，退出 3 |
| WPS 原厂 team_report.dpt | 3266560 | `567fbf71669b571c582ed259d9605477fb6b7dd8214c253e8ddef8c9ff5a65e0` | 12 页，133/133 段按页匹配，退出 3 |
| WPS 默认语言 newfile.dps | 53248 | `d2c28c9ceb7e5d045b2ea7258e26a80aede13535f6d971b1e031952963514dd3` | 当前普通页列表为空，0 页，退出 0 |
| WPS 中文 newfile.dps | 7168 | `8fd904c83896e347b1b8294a26ade1385ea1c7e5bdee5c4802bc8d4ab5d37ea3` | 1 张空白页，参照 ODP 无正文，未解出的占位内容保留诊断，退出 3 |
| WPS演示文稿.dps | 41472 | `a8b99aabdd135690740d9d3247d899a3026670ed101cdcb409b43893b58d760a` | 1 张空白页，部分绘图未还原，退出 3 |
| WPS 关联模板 wps.dps | 41984 | `c92abe5490be2e34af4ad3448fc188fec44797b96911efb6561247157d3a80a0` | 当前普通页列表为空，0 页，报告已知非标准 CFB 头，退出 3。Impress 打开后另存出 1 张空白页 |
| InBrowserApp field-notes.ppt | 659456 | `891c895e8f5a1bc6dbe50f015a7c6de5296f743e7f07398001daabb2fd92ce9f` | 3 页，14/14 段按页匹配，第 2 页表格单元格按原始生成脚本核对，退出 3 |
| 同一公开样本由 Impress 另存 field-notes.pot | 663552 | `394861b07463cd83540fc135e8cc65e28615bed934861ec702bdfdc4a7877c56` | 3 页，14/14 段按页匹配，退出 3 |
| Apache POI Password_Protected-hello.ppt | 10752 | `8d0dd9f53317a720687cf5234af0c021fab665194b09b9bb56a3f71b495bf45a` | 退出 1，`encrypted_unsupported`，无正文输出 |

可追溯到原作者的页标题及表格预期见公开样本仓库。WPS 原厂文件均仅观察到一次保存。实机读取覆盖了有内容的 DPT 和空白 DPS。含正文的原生 DPS、由 WPS 客户端增量删除过页的文件、真机 WPS 另存的 OOXML 型 DPS 以及带嵌入 BIFF8 图表的原生 DPS 仍缺独立实物验收。增量删除、OOXML 与图表另有可重复构造的测试。[PPT 实物与来源](https://github.com/InBrowserApp/InBrowserApp/tree/f0c264b2c696d0eae75001262b177f9b864db060/tools/ppt-viewer/fixtures) · [POI 加密样本](https://github.com/apache/poi/blob/trunk/test-data/slideshow/Password_Protected-hello.ppt)

## 原厂 12 页 DPT 的真实续读（2026-11-27）

从本机已有的同版 WPS Linux RPM 仅提取 `green_for_general.dpt`，未安装 RPM 或下载新包。提取文件 3,890,688 字节，SHA-256 与上表 Debian 包中的模板完全一致；以只读文件运行，测试前后哈希相同。macOS arm64、Python 3.12.12、DPS 源码基线 `240410d`。在样本的临时目录使用文件名传给 `dps_cli.py`，先用 `--max-output-bytes 1048576` 取得一次性正文，再用 `--max-output-bytes 1024`，保持文件和选页条件不变并传入每次返回的 `--cursor`，直到 `next_cursor` 为 null。

| 选页 | 实际页序 | 响应数／页内分片数 | 核对结果 |
| --- | --- | --- | --- |
| 全稿 | 1–12 | 29／26（涉及 9 页） | 拼接后的完整幻灯片 JSON 与一次性结果逐项完全一致；28 个游标重放逐字节一致 |
| `--slides 10,2,6,2` | 2、6、10 | 8／8 | 顺序正确并去重，拼接与一次性结果完全一致；7 个游标重放逐字节一致 |

所有响应连换行都不超过 1,024 字节，页内偏移连续且按 Unicode 码点计算，stderr 为空。由于已知图形缺口，全程为 `partial`、退出 3，这不表示图形已完整恢复。一次性正文输出为 13,638 字节；同一文件此前与 Impress 独立参照比对为 70/70 段归属正确。本次新增证据只覆盖 **多页原厂 DPT**，还不能替代多页原生 `.dps` 或 WPS 多次增量保存样本。

## 可复验的源码与部署测试

从仓库根运行下列命令。各次运行的 Python 与 Expat 见下方记录。独立安装测试将当前源码打包，解压到临时只读安装目录，预置约定位置的解释器，将待查文稿所在目录设为只读并清空 PATH。普通用户可以读取，原件哈希与任务文件列表保持一致。单包仅读 stdout，不需要归档交接。

```sh
python3 -I -S -B tools/run_skill_tests.py skills/dps/scripts/test
python3 -I -S -B tools/run_skill_tests.py tests -p test_dps_deployment.py
python3 -I -S -B tools/run_skill_tests.py tests -p test_dps_runtime_sources.py
python3 -I -S -B tools/run_skill_tests.py tests -p test_runtime_packager.py
python3 -I -B tools/run_skill_tests.py tests -p test_skill_runtime_packages.py
python3 -I -S -B skills/skill-development-standards/scripts/check_skill.py skills/dps skills/document-navigation --strict
python3 -I -S -B tools/check_project_docs.py
git diff --check
```

两次保存的二进制夹具保留旧页和旧标题的原始记录。预期值由夹具写入端指定，原始页序与最终页序不同。读取、检索及隔离 ZIP 测试均验证最终页序及已删文字不可见。其他测试分别覆盖文字编码、备注归属、表格证据、稀疏缓存、损坏指针、加密、输入边界、受限 JSON 页内拼接和游标错配。独立源指纹及共享基础算法使用[来源一致性回归](../../../tests/test_dps_runtime_sources.py)。结构与增量语义依据 [MS-PPT 文档流](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-ppt/1fc22d56-28f9-4818-bd45-67c2bf721ccf) · [MS-PPT 持久化对象](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-ppt/7bd57959-d49c-48a1-940a-bde37ec93c6f) · [MS-XLS 图表缓存](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-xls/e21d24e4-e71f-4fdc-8107-7f0d6a6efa6a)。

## 运行平台与结果

| 环境 | 实际执行结果 |
| --- | --- |
| openEuler 25.09 aarch64，OrbStack，普通用户 UID 501，系统 Python 3.11.13 / Expat 2.7.1 | 首步自检退出 0。40 项 DPS 源码回归、1 项独立部署、1 项来源一致性全部通过，零跳过。读取上表全部真实样本 |
| macOS 27.2.1 arm64，普通用户 UID 501，项目 Python 3.12.12 / Expat 2.6.3 | 上述 40 + 1 + 1 项全部通过，零跳过。真实样本的页数、同页段落匹配数与退出状态和 openEuler 一致 |
| 同一台 macOS 的默认 python3 3.9.6 / Expat 2.2.8 | 首步自检按预期退出 1，返回 `environment_error`。此解释器不满足运行要求，未用它执行依赖自检通过的业务验收 |
| Windows、WPS 桌面和真实 DeepAgents 宿主 | 未验收。CLI 的 stdout、stderr、退出码由实际子进程捕获；本次仅看到 Codex 工具返回的结果。DeepAgents 对非零退出码的 stdout 保留、宿主长结果续读、自动选路和 token 使用量未测量 |

最终交付的两个 ZIP 均在上述 macOS 与 openEuler 上重新打开，核对 SHA-256、CRC、精确成员和源码字节。将发布物解压到只读目录，在约定的 `scripts/.venv/bin/python` 预置本机合格解释器，分离只读任务目录并清空 PATH。DPS 的 `--check` 退出 0。实际交付包从 PPT 第 2 页提取完整 3×2 表格，从原厂 DPT 取得 12 页概况，两者均退出 3，stdout 分别为 527 和 11380 字节，stderr 为空，输入哈希与任务目录清单保持一致。

| 本地运行包 | 成员 | 字节 | SHA-256 |
| --- | ---: | ---: | --- |
| `dps-runtime-20261126.1805.4183.zip` | 19 | 48700 | `2c2d2316b12a04bd168b482223f830d1f20b466dfacd960d75c54d311a80ae74` |
| `document-navigation-runtime-20261126.1731.2071.zip` | 1 | 1649 | `e5f88c554837bafe92f94909537f39dbca34266fa6c515d555b21e7bfd85f155` |

## 仓库检查与其他在途修改

- 两个入口通过项目 `check_skill.py --strict`。描述分别为 127 和 112 个 Unicode 字符。人工核对 DPS/DPT/旧 PPT/POT 读取和原生 PPTX 制作的选路。两个入口的来源指纹和宿主长结果说明逐项通过。通用 skill-creator 的 `quick_validate.py` 退出 1，原因是通用允许字段不含本仓库必填的 `version`。项目要求的版本字段予以保留。
- 通用打包器 11 项、生产命令示例 4 项、最小自检 5 项、顶层附件定位 3 项、项目文档检查器自测 15 项均通过。已检查根 README、文档导读、导航说明、分发和输出说明，已同步相关内容。更新的 Mermaid 导航分支已人工核对，未运行 Mermaid 渲染器。`git diff --check` 及新增文件空白检查通过。
- 维护用 Pylint 4.0.4 在 Python 3.12.12 上复核全部 DPS Python 文件及此次涉及的仓库测试。使用 `--max-line-length=200`、实际运行和测试的模块搜索路径。完整检查退出 28，共 9 项 Warning、214 项 Convention、95 项 Refactor。DPS 专属文件中的 8 项 Warning 来自保持一致的 XML 安全代码访问预算计数和 Expat 回调签名，其余提示主要涉及文档字符串、导入位置和函数复杂度。Error 与 Fatal 为零，`--errors-only` 单独退出 0。DPS 文件最多 867 行，最长行 169 字符。
- 在包含其他在途改动的当前工作区，`test_skill_runtime_packages.py` 收集 24 项，因 `tl-xlsx/references/appearance-and-formats.md` 尚未列入其分发清单而在全套件准备阶段失败，执行 0 项。另从提交 `f261e8ceda2479a024f0002384fd2d3d465e5998` 导出干净源码，仅叠加此次 DPS、导航、DPS 清单和对应隔离测试。项目 Python 使用 `-I -B` 运行该基线的全部 23 项独立安装验收，通过 23 项，零跳过。DPS 子进程保留 `-I -S -B`。最初对整个混合套件使用 `-S` 时有 1 项 TL-DOCX 测试因其父进程需要导入 python-docx 失败。
- 当前工作区 `check_project_docs.py` 退出 1，六个差异均属于 `table-workflow` 和 `tl-xlsx` 的已有版本记录。入口选路回归 7 项中有 1 项因这两个 Skill 的既有指纹差异失败。宿主长结果说明回归最终仅报旧版 `pptx` 缺少约定段落。没有为这些检查更新其他 Skill 的版本、白名单或指纹。

## 公开 WPS 生成的原生 DPS：两份固定提交（2026-11-26）

两份均为公开项目测试样本，不是第三方真实业务文档；它们有 WPS 演示保存标记，且实际为包含 `Current User`、`PowerPoint Document` 和摘要属性流的 OLE/CFB 二进制演示，不是合成 ZIP 或改后缀的 PPTX。WPS 的 CFB 演示与 MS-PPT 共用此处读取分支，所以机器结果 `format: ms_ppt`，不代表来源是 Microsoft Office。下载时核对固定提交的 Git blob（`SHA-1("blob " + 字节数 + NUL + 原始字节)`）；按不可信数据处理，未打开 WPS、执行内容、上传或提交二进制。独占临时目录在验证结束时清理。

| 来源（固定提交的原始文件） | 长度／Git blob | SHA-256／签名／WPS 保存证据 |
| --- | --- | --- |
| [eiceblue / Spire.Presentation-for-Java：Sample_dps.dps](https://raw.githubusercontent.com/eiceblue/Spire.Presentation-for-Java/4360a64a106946538a1f4e245fa33862adfc3b1d/Examples/data/Sample_dps.dps) | 71,680 B；`a5224138f6da2bad511bdc3afd73144916c0b78b` | `67fde11d202fb10d419cc54b708568c9681cf984cc6e7ebcdd051dee9c5e5fc5`；`d0cf11e0a1b11ae1`；`WPP_MARK_KEY`、`WPP10` |
| [Sayi / poi-tl：test.dps](https://raw.githubusercontent.com/Sayi/poi-tl/81edcbd9227a619078c07052830a2cd6a4333bb7/poi-tl/src/test/resources/attachment/test.dps) | 164,864 B；`e19eaf49e7d93227907fd52e78f92d57b44886a7` | `15b5dc38f02b0818389049f2791c0ef4a2ee801c947639ba6b3d1aa56261d134`；`d0cf11e0a1b11ae1`；`WPP10_Linux` |

macOS arm64（项目 Python 3.12.12、Expat 2.6.3）与现有 OrbStack openEuler 25.09 aarch64（默认 Python 3.11.13、Expat 2.7.1）结果一致：

- **1 份 ok（退出 0）**：Spire 样本仅第 1 页，文本框 `This is a Test file.`；总览返回首段预览。
- **1 份 partial（退出 3）**：poi-tl 样本仅第 1 页，标题 `测试PPT`、正文 `测试嵌入对象`；原始头部第 8–23 字节 CLSID 为 `108d81649b4fcf1186ea00aa00b929e8`，保留 `cfb_nonstandard_presentation_clsid`。正文并不证明存在可提取的嵌入对象。
- 上述可读文字用原始字节中的编码文本交叉核对，此项不是 WPS 渲染对照。两份均验证自检、默认读取、总览、`--slides 1`、全文检索命中和未命中、`--slides 2` 越界（退出 2）、输入未变。默认预算及 1024 字节预算下游标均为空；1024 字节且省略备注时，输出含换行分别为 271/353 字节。没有可检验真实多页排序或分页续读的原生样本。
- **未验收**：真实多页顺序与游标、DPT、其他原生容器变体、WPS 视觉对照、真实备注/表格/图表和 DeepAgents 回传。无需根据本轮证据更改解析器、故障语义、README 或当前导读。

复跑：从上述原始链接用 `curl --proto '=https' --max-time 25 --max-filesize 1048576 -fsS` 下载到独占任务目录，分别命名为 `spire.dps`、`poi.dps`，校验表中哈希。从该目录使用绝对路径调用 CLI，仅传裸文件名。Mac 的 `PY` 为 checkout 中现有 `.venv/bin/python` 的绝对路径；openEuler 使用已确认的默认 `python3`。在 openEuler 中从同一个可访问的临时目录复跑后清理。

```sh
"$PY" -I -S -B "$CLI" --check
for f in spire.dps poi.dps; do
  "$PY" -I -S -B "$CLI" "$f"
  "$PY" -I -S -B "$CLI" "$f" --summary
  "$PY" -I -S -B "$CLI" "$f" --slides 1
  "$PY" -I -S -B "$CLI" "$f" --search DPS-ABSENT-9f7b2
  "$PY" -I -S -B "$CLI" "$f" --max-output-bytes 1024 --notes omit
  "$PY" -I -S -B "$CLI" "$f" --slides 2
done
"$PY" -I -S -B "$CLI" spire.dps --search 'This is a Test file.'
"$PY" -I -S -B "$CLI" poi.dps --search '测试嵌入对象'
```

此复跑片段需允许预期的退出 3/2 继续执行（不要启用 `set -e`）。此前 [Mac 寻样未果](native-sample-search-20261126.md)与 [openEuler 合成定向验收](openeuler-targeted-validation-20261126.md)为历史阶段记录。

### 同源 DPT 独立验收与多页原生缺口

[Spire.Presentation-for-Java 的 Sample_dpt.dpt（同一固定提交）](https://raw.githubusercontent.com/eiceblue/Spire.Presentation-for-Java/4360a64a106946538a1f4e245fa33862adfc3b1d/Examples/data/Sample_dpt.dpt)：71,680 B，Git blob `91bdf2170f976552adb76a932d70a8864a6685b7`，SHA-256 `14a9dad00f8db4191c5e0ddfa31041e6c491d05a5a05fd0c31624c3d108f2571`，签名 `d0cf11e0a1b11ae1`，有 `WPP_MARK_KEY` 和 `WPP10`；头部 CLSID 全零。与同源 DPS 文件等长但有 31,195 个字节位置不同；四条同名 CFB 流均不相同，其中 `PowerPoint Document` 流分别为 DPS 38,309 B、DPT 38,355 B。两者的可读页面与文本相同，不把它算成新的容器变体或独立生产来源。

本轮在上述 Mac 与 openEuler 环境独立调用 DPT：自检通过，默认读取、总览和选页均退出 0，包含第 1 页文本框 `This is a Test file.`（与原始编码字节核对）；越界选第 2 页按预期退出 2，1024 字节预算下没有游标，输入字节未变。临时文件已清理，未打开 WPS、执行内嵌内容或修改解析器。按上节下载和运行方法将模板命名为 `sample.dpt`，调用同一 CLI 的默认命令、`--summary`、`--slides 1`、`--slides 2`、`--max-output-bytes 1024 --notes omit` 即可复跑。

针对公开课件素材、多页 WPS 原生测试夹具与官方模板发布入口做了一轮定向检索：官方资料说明格式或客户端模板获取方式，未定位可核验公开直链；第三方题干提及多页 `.dps` 但不是原始附件，不作为样本。未发现符合要求的多页原生样本，未下载来路不明文件或修改现有样本来触发分页。

**待补验收：** 取得原始 WPS 保存的至少两页 DPS 后，记录固定来源、SHA-256、原生容器及保存证据；用独立页序参考核对默认读取及不按请求顺序列出的跨页选取。先用默认 32,768 字节预算读取，只有实际出现 `next_cursor` 才在不改变文件及查询参数的前提下逐次续读，并校验无丢页、重页、错序；如默认预算无需分页，可用合法的较小预算另测，并注明不是默认预算实测。当前可复跑的替代证据仅是上轮合成用例：`python3 -I -S -B tools/run_skill_tests.py skills/dps/scripts/test -p test_dps_read.py`（在上述合格 openEuler 环境执行），不等同多页原生验收。
