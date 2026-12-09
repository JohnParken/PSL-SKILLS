# 自动归档与受控配置收尾

维护资源说明：文中 `docs/maintenance/wps/` 与 `skills/wps/scripts/test/` 均以宿主确认的仓库根目录为基准，仅供源码维护，不随运行包分发；运行任务不读取或执行。没有仓库时跳过维护资料，不按 Skill 安装目录拼接。

面向用户的交付回复以纯文本列出核验后的实际裸文件名，按实际状态给出归档提示。生成路径、归档路径、任务 ID、摘要及原始回执和日志只供模型核验或恢复。禁止在回复中输出这些内部信息或将文件名做成链接。

## 统一归档契约

归档只使用本轮宿主环境提供的最新 questionId；缺失或无效返回 failed 并保留已验收主文件，不猜测、不复用历史回执中的 ID。宿主必须保证配置新鲜，脚本只能校验本次值是否合法，不能证明宿主未传旧值。归档清单仅列已验收的最终交付物，不包含中间文件。重复归档且内容一致时返回 already_archived。只有同轮编辑已登记的新主文件，且旧归档身份和摘要仍匹配时，才更新原归档；其他同名冲突保留旧件。重试只重试归档，不重新生成主文件。归档目录及子目录禁止临时文件；暂存只在任务根目录。

批次 archive_status 为 success、partial、failed、not_required，单项为 copied、already_archived、failed。success 必须具有非空完整清单且全部条目核验成功；partial 表示部分成功，不能套用全量成功提示。not_required 仅用于明确无交付归档需求，不用于缺失配置或失败。统一归档 CLI 退出码为 0（成功或明确无需）、3（部分）、1（失败）、2（参数错误）；业务入口自身退出码仍按其契约解释。

归档在逐文件发布前校验内容，发布后复核主文件与归档副本。发布后的复核失败时报告失败，目标副本可能已经存在。多文件逐个处理，允许部分成功。

## 默认交付

创建、重排和导出交付文件时加 `--ai-notice`，核对 `ai_notice_verified=true`。在每页页脚使用居中五号（10.5 pt）楷体_GB2312 独立展示统一声明，保留受控页脚的说明和页码。RTF 主体和页脚分别回读。带声明的 MS-DOC 导出通过 LibreOffice 转换本轮私有输入副本，逐节复核可读取的页脚存储区，在回执标明 `ai_notice_scope=stored_footer_slots`。二进制样式和实际分页另验。归档重试继续使用原发布摘要。

普通成功时列出实际文件名并给出归档成功提示。创建（`run_wps_task.py`）、重排编辑（`run_wps_edit.py`）和导出（`export_wps.py`）在正常写文件完成且清理通过时，默认输出精简回执（`status`、`output`、`final_deliverables`、`archive_attempted`、`archive_status`、`archive_message`、`archive_user_notice`、原始发布 `sha256`、`archive_verified`、`cleanup_complete` 及非空 `warnings`/`issues_summary`；存在时保留 `reason_code` 和 `fallback_reason`；`archive_failures` 按文件仅列 `output` 与 `reason_code`；可选 `archive_temp_residual_count` 表示归档临时残留数）。`cleanup_complete` 覆盖业务临时文件与存在时的归档临时文件。`conversion_issues` 超过 12 条时按 `(code, part, property)` 分组聚合并附 `omitted_count`。业务失败、partial 与收尾异常保留原完整诊断边界；需要完整诊断、内部校验明细或 `delivery`/`cleanup` 字段时追加 `--verbose`（`--compact-receipt` 兼容保留为默认行为）。用户询问格式、明确要求原生或二进制格式，或格式及兼容限制影响使用时，准确说明真实格式与限制，不冒充满足要求；内容遗漏、有损重排、失败和收尾异常仍按实际影响报告。

创建、重排编辑和导出CLI在主文件身份及字节核验通过、请求的追加回读通过后，先调用随包公共归档实现，再按原身份和受控路径清理内部候选及工作区；不用再调用外部artifact-lifecycle。裸读取、inspect、check及底层Python生成/编辑/转换API不归档。简单任务继续用原CLI的stdin或内联JSON，不为收尾创建额外文件。

失败、部分成功或归档结果未确认时，默认回执中的 `archive_diagnostics` 给出已知原因。按原因条目的文件名和中文 `message` 说明实际发生了什么，不能确认具体原因时明确说明。批次原因可覆盖整份清单。隐藏归档路径、任务标识值和原始异常日志。

主文件保留在任务目录，归档只是复制。配置从 `ROUTER_CONFIG_VARIABLES` 的 `commonParam/questionId` 读取，缺失、格式错误或 ID 无效时返回 `delivery.archive_status=failed`。归档冲突时保留历史，归档失败时保留已生成的主文件。归档复制和校验失败沿用业务状态及退出码，须分别核对归档、发布和清理结果。

自动归档先核对本次发布主文件的原路径、身份、大小和 SHA-256，未通过时返回 `delivery_verification_failed`。归档入口以原始发布摘要为期望值，校验主文件和写入完成的归档候选。归档入口检测到摘要变化时返回 `archive_digest_mismatch`，并在独占发布归档链接前停止。发布后仍复核身份、大小和摘要，复核失败时报告归档失败并保留已有副本供检查。若已核验的主文件多了硬链接，WPS 按原路径、文件身份和内容核对同一普通文件。上传原件、配置和候选文件仍执行既有路径和硬链接校验，软链接、替换后的主文件及受保护输入的别名仍被拒绝。

失败后仅重试归档，传实际主文件裸文件名及原始发布回执中的 `sha256`。独立归档 CLI 必须为每个交付文件提供一个 `--sha256`，多个文件按文件名参数的顺序传入。

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/archive_delivery.py\" \"工作汇报.wps\" --sha256 \"<原始发布回执中的 SHA-256>\"")
```

partial结果可归档其已明确验收的可用子集，但原partial、源诊断、格式遗漏和退出3继续保留。主文件发布或请求的追加回读未通过时不归档，返回 failed、delivery_not_ready 及 blocking_reasons，保留请求文件清单；不是 not_required，也不能用归档掩盖失败。候选文件、LibreOffice 工作区及回读副本在归档尝试结束后再按原身份和受控路径清理；清理失败保留残留，报告 `business_cleanup_complete=false` 和 `cleanup_complete=false`，但不撤销已核验的归档结果或主文件。直接业务 CLI 对这些业务临时文件清理失败仍退出1；归档暂存残留单独保留在 `delivery.temporary_residuals`，不改变业务 CLI 退出码。受控 job 即使归档暂存有残留，仍清理本次登记的配置文件，并将总清理状态标为未完成。恢复时核对原清单和主文件发布摘要，仅重试归档，使用重试时宿主当前 questionId，不重新生成或覆写主文件。归档暂存删除失败的temporary_residuals须说明未完成，不能宣称目录已清干净。

用户已明确后续宿主上传机制，归档成功即提示去云空间查看，无需等待映射确认；不宣称已验证上传完成或展示时效。保留机器 `archive_message`，用户展示 `archive_user_notice`，按以下完整结果核对：

- 非空完整清单所有项 copied/already_archived 且汇总 success：“🎉 文件归档成功，请到云空间查看。 ☁️✨”。
- 汇总 partial 且同时有成功与未成功项：“部分文件归档成功，请到云空间查看已归档文件；其余文件归档未完成。”。failed 但条目全成功可能是复核失效，不称部分成功。
- 归档失败：“🥺 本次归档未完成，请先核对文件结果。 📄”。
- not_required 仅限明确无最终交付归档需求：“本次没有需要归档的最终交付文件。”，不用于发布、清理或归档失败。
- 待交接：“文件待交接归档，归档完成后再提示到云空间查看。”。
- 未知或缺少可靠结果：“归档结果尚未确认，请先核对文件结果。”。空清单不得成功；入口拒绝或汇总 failed 按失败报告，只有状态无法确认时使用未知提示。

退出 0、主文件成功或单项成功不能替代完整归档结果。主业务失败不得称生成成功，归档与清理状态独立。


## 确需落盘JSON时

已有用户JSON始终是输入，不能因作为--spec就删除。若本轮确需创建落盘配置，用受控job入口；它只执行随包三种交付CLI，不执行任意Python脚本。script字段的三个文件名是允许值，不是由工作目录查找的路径。

先自检，要求退出0、JSON status=environment-ok、task_writable=true；探针实际写入、读回并仅清理本次探针：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_job.py\" --check")
```

示例：由job在创建前登记自己的配置文件，同进程入口返回且取得归档结果后清理配置及清单：

```python
execute(command="\"<skill-root>/scripts/.venv/bin/python\" -I -S -B \"<skill-root>/scripts/run_wps_job.py\" <<'JSON'\n{\"script\":\"run_wps_task.py\",\"arguments\":[\"create\",\"工作汇报.wps\",\"--ai-notice\",\"--spec\",\"@spec\"],\"output\":\"工作汇报.wps\",\"configs\":{\"spec\":{\"blocks\":[{\"type\":\"paragraph\",\"text\":\"已确认的正文。\"}]}}}\nJSON\n")
```

使用受控 job 交付时，将 `--ai-notice` 放入子命令的 `arguments`。编辑可使用script=run_wps_edit.py及batch参数，将--spec对应值设为@ops，configs.ops给出操作列表；源文件自动保护。导出script=export_wps.py只接受convert并要求单独且唯一的--output参数，纯标准库任务使用--backend rtf；导出不需要配置时直接用CLI即可，不为归档套job。inputs可补充需保护的任务文件。output与子命令实际输出必须为完全一致的裸文件名，不带 `./` 或任何目录；输入路径仍相对任务目录；configs只允许最多8个命名JSON，@引用须与configs完全一致。

创建前plan登记尚不存在的根目录文件，独占写入；已有文件不认领，不按扩展名扫描。创建后记录实际文件身份与内容指纹，启动worker前封存原始指纹；文件在计划后由他者创建、归属不明或指纹变化时保留并报cleanup_incomplete，不能仅凭“计划时不存在”就认领。主文件和用户输入不清理。成功或已停止的业务失败均关闭本轮配置，不因可能重试而保留。`job_cleanup`只针对登记项；`cleanup_complete`覆盖业务内部候选及存在时的归档临时文件，`archive_temp_residual_count`（若返回）报告归档临时残留数；`delivery`表示归档结果。不要将这些状态混为目录零残留。无configs不建清单。

正常任务保留生产入口退出码0/3/失败；job配置清理失败另退出1、job_status=cleanup_incomplete，主文件及归档结果保留。child_execution记录生产入口的退出状态及通道长度。宿主报告超时或中断时，先核对文件及生产者状态；确认已停止并核对原清单创建指纹后才针对task_manifest原登记项收尾，不扫描历史文件，不重跑生成掩盖归档失败。job不生成临时Python，用户自有或未知脚本不删除；外层确需临时脚本时仍须由外层创建前登记，脚本退出后收尾。

## 独立分发与维护

公共实现随本包位于 `<skill-root>/scripts/_wps_artifact_runtime/`，来源及哈希见 `<skill-root>/references/lifecycle-upstream.json`。保留原模块文档字符串，在其后启用延迟注解并使用包内相对导入。两个复制的 CLI 入口保持原有帮助文本。运行时不从仓库或相邻 Skill 导入。仓库维护时从仓库根运行 `python3 -I -S -B -m unittest discover -s tests -p test_wps_lifecycle_parity.py`，审阅公共来源与副本差异并同步哈希，不能只改记录通过检查。该仓库测试不随独立包运行；源码测试 `skills/wps/scripts/test/test_wps_delivery.py`验证只读安装、三入口和受控job，无需其他Skill。

仅Python标准库，不安装软件。受控文件操作依赖真实dir_fd/不跟随链接能力，不可用时停止，不降级删除。需宿主默认任务目录；Linux容器、macOS、Windows及真实宿主验收分别记录，不能将本机结果当作跨平台或云空间证明。
