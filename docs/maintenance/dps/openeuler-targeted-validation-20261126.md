# DPS 第二轮：原生来源复核与 openEuler 定向验收（2026-11-26）

## 原生样本仍受阻

- Mac 的系统及用户应用目录未发现 WPS；已运行的通用 OrbStack openEuler 实例中，PATH 未发现 wpp / wps / wps-office，RPM 也未列出 WPS/Kingsoft 包。未安装软件，未修改环境配置，未使用 dsh 实例。
- [WPS 开放平台演示 idMso](https://open.wps.cn/documents/app-integration-dev/wps365/client/wpsoffice/jsapi/idmso-list/wpp-idmso-reference)明确区分 FileSaveAsDps、FileSaveAsDpt 与 FileSaveAsPpt；文档不是可用于保存的本地客户端，也未提供演示样本。
- [成都职业技术学院站点的官方赛项 PDF](https://sicsve.cdp.edu.cn/webapp/accessory/ueditor/sicsve.cdp.edu.cn/upload/file/2024-05-29/1716962356758055691.pdf)第 14 页确实提及素材“报告.dps”和参赛输出“4-6.dps”；规程说明竞赛资料在赛前拷贝给选手。限定学校官方发布页检索未定位公开素材入口；未猜测附件地址。PDF 不是样本。
- WPS 原生另存基准 0 份，独立第三方原生样本 0 份。无 SHA-256、容器签名或 WPS 人工对照可记录。下一轮原生验证需要可合法使用且支持“另存为 DPS”的现有 WPS 客户端，或获准在本机分析的真实 WPS 保存文件。

## 目标平台定向验收

已运行的通用 OrbStack openEuler 25.09 / Linux aarch64，非 root UID 501，默认 Python 3.11.13、Expat 2.7.1。通过共享只读源码输入运行；临时测试文件由测试在实例内创建清理。本轮未改解析器、路由定义、共享基线或发布包。

| 检查 | 实际结果 |
| --- | --- |
| DPS 专项 | 44/44 通过。合成二进制增量编辑的当前页序、OOXML 关系页序及孤儿页排除、选页和检索、32 KiB 预算下超大页续读/重组、partial 及拒绝边界 |
| DPS 独立部署与来源 | 2/2 通过：临时打包、预置解释器槽、只读安装和任务目录、合成样本输入哈希不变、路径拒绝、来源一致性 |
| 通用打包安全 | 11/11 通过 |
| 示例命令 / 文件发现 | 4/4、3/3 通过。人工核对导航：DPS/DPT 与旧 PPT/POT 只读交给 dps，原生 PPTX 交给 tl-pptx，与现有 DPS 正反例一致 |
| 当前选路期望 | 6 项通过、1 项失败：目录哈希中 dps、tl-xlsx、table-workflow、bank-writing 漂移。未刷新共享基线；这些是人工期望，不是宿主选路实测 |
| 全仓独立包 | 收集 24 项，运行 0 项：该套件另外要求 Python ≥3.12.11，默认 Python 3.11.13 在初始化即拒绝。未替换解释器 |

从 Mac checkout 根运行（使用上述现有实例）：

```sh
orb -m openeuler python3 -I -S -B tools/run_skill_tests.py skills/dps/scripts/test
for p in 'test_dps*.py' test_runtime_packager.py test_execute_skill_examples.py test_user_file_discovery.py test_skill_selection_current.py test_skill_runtime_packages.py; do
  orb -m openeuler python3 -I -S -B tools/run_skill_tests.py tests -p "$p"
done
```

目标平台结果仅覆盖上述合成与结构验收。原生 DPS 的容器、文字、实际页序和续读，WPS 客户端、其他平台变体、DeepAgents 真实路由与回传仍未验收。当前 README 与技能导读无需改写。首轮 Mac 验证见[样本查找记录](native-sample-search-20261126.md)。
