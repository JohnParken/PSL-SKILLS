# 原生 WPS DPS 样本查找与本机回归（2026-11-26）

**真实 WPS 保存的 DPS/DPT：0 份。** 未下载候选演示文件，没有可记录的样本 SHA-256 或格式签名。原生容器类型、内容、保存页序、续读以及与 WPS 或人工参考的对照均未验收。[另一次旧版 PowerPoint 样本验证](real-samples-20261126.md)中的 22 份 .ppt 不计入。

- 本机：按文件名检查当前 checkout（含项目夹具）、Downloads 和本机 git 项目目录，未定位 .dps/.dpt。未读取、上传本地私有文档。
- 公开检索：WPS 官方、政府/学校公开材料未发现可核验的直链。[WPS2Office](https://github.com/AndersonBY/wps2office) 的 testdata 仅有 smoke.wps；其集成测试说明使用改后缀的旧版 Office 容器，不作为 WPS 原生证据。
- [ONLYOFFICE/core](https://github.com/ONLYOFFICE/core) 和 [Digital Preservation](https://github.com/digipres/digipres.github.io) 的公开文件树均未截断，未列出 .dps/.dpt。[Apache Tika Microsoft 测试目录](https://github.com/apache/tika/tree/main/tika-parsers/tika-parsers-standard/tika-parsers-standard-modules/tika-parser-microsoft-module/src/test/resources/test-documents) 顶层 355 个条目亦无；其全仓树请求超时。[LibreOffice/core](https://github.com/LibreOffice/core) 的整树达到大小上限，定向目录请求超时，不判定为无样本。

## macOS arm64 回归

默认 python3 3.9.6 / Expat 2.2.8 低于要求：专项 XML 内容 9 项通过，5 个模块导入失败；来源检查通过，部署测试跳过。未调整默认解释器。使用仓库已有项目环境 Python 3.12.12 / Expat 2.6.3 补充验证，允许测试使用系统临时目录；未安装依赖或发布运行包。

```sh
python3 -I -S -B tools/run_skill_tests.py skills/dps/scripts/test
python3 -I -S -B tools/run_skill_tests.py tests -p 'test_dps*.py'
.venv/bin/python -I -S -B tools/run_skill_tests.py skills/dps/scripts/test
.venv/bin/python -I -S -B tools/run_skill_tests.py tests -p 'test_dps*.py'
.venv/bin/python -I -S -B tools/run_skill_tests.py tests -p test_runtime_packager.py
.venv/bin/python -I -S -B tools/run_skill_tests.py tests -p test_skill_runtime_packages.py
.venv/bin/python -I -S -B skills/skill-development-standards/scripts/check_skill.py skills/dps --strict
python3 -I -S -B tools/check_project_docs.py
git diff --check
```

项目环境中专项 44 项、DPS 独立部署与来源检查 2 项、通用打包安全 11 项通过。独立部署用合成容器，覆盖实际部署解释器槽、只读安装及任务目录、输入哈希不变。全仓独立包套件收集 24 项但初始化因 tl-xlsx 的 references/appearance-and-formats.md 未分类中止，实际运行 0 项。DPS 严格结构检查及 git diff --check 通过；全仓文档检查因既有 table-workflow、tl-xlsx 版本漂移失败。未验收 openEuler、真实原生 DPS/DPT、WPS 客户端或 DeepAgents 实际回传。没有样本证据支持修改解析器；README 和当前技能导读无需因本次验证改写。
