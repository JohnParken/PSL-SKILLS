# OFD 版本证据与默认试读边界

不根据样本数量推断市场普及率。以下为不同类型的证据，不是标准认证。

| 类型 | 核对结果 | 能证明什么 |
|---|---|---|
| 官方现行标准 | [GB/T 33190-2016](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=3AF6682D939116B6F5EED53D01A9DB5D) | 现行版式文档国家标准编号；年份不是根版本 |
| 官方修订计划 | [20262656-T-244](https://std.samr.gov.cn/gb/search/gbDetailed?id=529C162AC641CB8FE06397BE0A0A4AB4) 正在起草，计划全部替代现行标准 | 不是已发布替代标准，不能据此分配根版本 |
| 生成器源码 | [OFDRW OFD.java](https://github.com/ofdrw/ofdrw/blob/master/ofdrw-core/src/main/java/org/ofdrw/core/basicStructure/ofd/OFD.java) 构造函数写入根 Version 1.2、DocType OFD；支持设置其他值 | 源码默认值，不是所有 OFDRW 产物的版本；[Maven 发行版本](https://github.com/ofdrw/ofdrw) 与根版本独立 |
| 相关标准与配置 | [GB/T 42133-2022《信息技术 OFD档案应用指南》](https://std.samr.gov.cn/gb/search/gbDetailed?id=F159DFC2A90A47EFE05397BE0A0AF334) 现行；[OFDRW](https://github.com/ofdrw/ofdrw) 以其为 OFD-A 档案模块依据，另引用 GM/T 0099-2020 作为密码应用规范 | 编号不是文件根版本，OFD-A 在根 DocType 中表达；不凭其声明认定存档合规或验签 |
| 文档内部修订 | `DocBody/Versions/Version` 引用 DocVersion 历史快照，和根属性 Version 独立 | 不使用历史快照版本作包门禁，不把库发行版本当根声明 |
| 真实公开样本 | [固定提交清单](real-samples.json) 中 7 份 OFDRW 上游测试原件，本次重取并核对大小、SHA-256 和根 XML：命名空间均为 `http://www.ofdspec.org/2016` | 见下表；不是私人/政府原件，不代表所有厂商或正式合规 |
| 合成 | 规范 ASCII 根声明 1.3、1.4、1.5、1.7、1.40、1.999；与相同命名空间和已实现的结构组合，正文 `甲乙`，默认 partial/3，显式严格 unsupported/4 | 只证明试读策略与共同结构；没有这些根声明的真实普及或版本一致性证据 |
| 未知／拒绝 | 2.0、1.1000、1.04（仅默认）、全角数字、后缀空格、多段或空声明 | 默认 unsupported/4；显式 compatible 保留旧的有限前导零兼容，仍不接受未知 major 或超长声明 |

## 公开样本真实 CLI 复验

仅访问清单中的 OFDRW 固定提交公开测试文件；不访问受限文件或下载路径。默认读取第一文档第一页。原始 URL、预期及 SHA-256 逐个见 [样本清单](real-samples.json)。

| 样本 | 根 Version / DocType | 退出与结果 | 首页面文字字符 |
|---|---|---|---:|
| reader/helloworld | 1.0 / OFD | 0 complete | 22 |
| reader/helloworld_with_pageblock | 1.0 / OFD | 0 complete | 22 |
| layout/Page5 | 1.0 / OFD | 3 partial | 0 |
| layout/areaholder_fields | 1.2 / OFD | 3 partial | 4 |
| archive/test-ofda | 1.2 / OFD-A | 3 partial | 11 |
| converter/helloworld | 1.0 / OFD | 0 complete | 22 |
| layout/keyword2 | 1.1 / OFD | 3 partial | 541 |

reader 两个样本另与清单中来自上游断言的正文核对一致。其他行仅确认根属性、实际状态与文字覆盖，不声称全文正确。

## 操作与安全

普通阅读直接传裸文件名；对规范 ASCII 1.x 的未知小版本（1–3 位、无前导零）返回共同子集标记与 partial。需要强制已知根版本时，使用 `--version-policy known`；只有明确接受旧前导零等有限声明时才指定 `compatible`。结构/API full 默认仍严格；这不扩大生成器版本。版本声明不能放行错误命名空间、禁止的 ZIP/XML、越界路径、加密或未知结构；签章仅按既有边界报告，不验证。默认续读继续保留范围状态、计数与省略标记，长页重建、预算及试读策略游标沿用 [1.4 续读测量](reading-1.4-continuation-20261128.md)。未验正式 1.3+ 原件、有代表性的厂商分布、目标 openEuler、渲染、验签或规范认证。

macOS 项目解释器 Python 3.12.12 / Expat 2.6.3：OFD 全套 205 项通过；包括试读版本的错误根命名空间、加密 ZIP、DTD、目录穿越拒绝，以及续读完整重建和预算。Pylint E/F、严格 Skill 检查、文档检查、git diff --check 通过。
