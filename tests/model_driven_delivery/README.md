# 单次请求的多文件生成与归档验收

该套件供仓库维护者按需运行。每行用一个独立的真实 `gpt-6-luna` 回合完成整条请求。Codex App Server 必须确认 `reasoningEffort=low` 和 `serviceTier=priority`（Fast）。模型实际读独立运行包的 `SKILL.md`，按需读参考，调用公开 CLI 自检、创建和读取，最后根据逐份回执答复。

| 用例 | 请求 | 期望生成 | 期望本次归档 |
| --- | --- | ---: | ---: |
| `single` | 单份 DOCX 对照 | 1 | 1 |
| `pair` | 两份有不同标题和正文的 DOCX，文件名含空格 | 2 | 2 |
| `five_docx` | 同一次请求生成五份独立 DOCX | 5 | 5 |
| `mixed` | DOCX、WPS、XLSX 和含原生表格的 PPTX | 4 | 4 |
| `conflict` | 按顺序生成三份 WPS，第二份归档位置已有异内容 | 3 | 2，保留历史副本及新主文件，第三份继续归档 |

用仓库已准备的项目虚拟环境从仓库根运行。需要 Expat 2.6 或以上、四个目标 Skill 声明的依赖、支持动态工具的 Codex CLI，以及可调用 Luna Fast 的已登录 Codex 账户。模型服务会收到合成请求、所读 Skill 说明和运行回执。运行目录在本机临时目录内，每个用例分配一个独立的任务目录和模拟宿主归档标识。

```sh
.venv/bin/python -I -B tests/model_driven_delivery/run.py
.venv/bin/python -I -B tests/model_driven_delivery/run.py --case pair --case conflict
.venv/bin/python -I -B tests/model_driven_delivery/run.py --verify <已保留的运行目录>
```

每次新运行通过仓库打包器重新构建并独立安装所需 Skill。日志保留真实服务配置、单轮请求、工具调用、CLI 原回执及验收结果。`--verify` 可离线复核保留的运行。成功场景逐份检查主件和独立归档副本、业务回执与原发布 SHA-256、业务内容和临时残留。注入冲突的场景另外核对原归档字节、未归档主文件的正文、后续正常归档，以及最终回复对失败项的说明。WPS 样本使用 Skill 生成的 RTF 兼容格式，正文采用简单 ASCII 测试字符串。

真实模型调用和本地 CLI 归档命令均执行实际操作。归档路由由测试宿主提供，云空间映射、线上 DeepAgents 文件交接和目标 openEuler 环境需要独立验收。保留日志可能包含本机临时路径与模拟标识，供维护排障。
