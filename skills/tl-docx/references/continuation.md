# 结构化续读与稳定错误

`has_more=true` 时，`next_arguments` 是唯一的续读入口：按原顺序传入全部元素，作为同一 `read` 命令的选项，再用 `--` 和原始任务相对源文件名结束参数（形如 `read [next_arguments 的各元素] -- 源文件`）。选项已包含原预算、视图、范围、游标，以及必要的当前缓存 token；不要再追加首批参数或改用 `--cache`。末页 `next_arguments=null`，不返回重复的 `next_cursor` 或续读对象。选项计入字节预算，不包含输出/归档参数，也不暴露缓存文件、归档或安装路径。

数组元素是参数数据，不是 Shell 命令。优先直接传参数数组；执行器只接收命令文本时，逐元素安全引用，不做未引用的空格拼接或展开。逐批核对 `start` 接上批 `end`、`total` 一致及源/选项未变化，直到 `has_more=false` 且 `next_arguments=null`；仍须保留覆盖与 partial 缺口。不得自行解码修改游标或跳过失败批次。若宿主截断 JSON，先恢复完整工具结果，不能从不完整字段猜下一页。

分片内容现在按规范化JSON键序编码，摘要针对实际拼合的完整UTF-8字节，列表与业务内容不变；这修复了初次解析与排序缓存重读之间分片边界不一致的缺陷。分片游标绑定续读封装版本和源文件名，旧分片游标会返回 `cursor_mismatch`，须丢弃旧片段并不带cursor从首批重新读；预算变化也须重启。普通非分片游标绑定保持，API仍为1。

失败新增 `error_code`、`retryable`、`next_action`，保留status及业务/发布/归档/清理事实，不解析英文错误来决定动作。partial不加错误分类。参数错误为完整JSON stdout及stderr提示、退出2；其他原退出码不变。常规异常诊断保留，超长异常封装限512字节并标记 `error_truncated`，非法UTF-8文字替换标记 `error_encoding_replaced`。文件系统异常不回显路径。

| error_code | 后续处理 |
| --- | --- |
| `invalid_arguments` | `check_help`，核对CLI参数。 |
| `dependency_unavailable`、`input_unavailable`、`access_denied` | 分别 `repair_environment`、`verify_task_input`、`verify_access`。不自动安装或更改权限。 |
| `invalid_package`、`invalid_input` | 分别核对输入文件、按具体诊断检查输入。 |
| `invalid_cursor`、`cursor_out_of_range` | `restart_read`。 |
| `cursor_mismatch` | `restore_original_read_options`；旧分片游标按上方迁移重读。 |
| `output_budget_exceeded` | 按 `next_action` 调整预算、重启分片或导出。概况 stdout 最多 32 KiB，单条标题过长可从首批分片，固定元数据超限可导出。分片预算变化必须从首批重启。 |
| `io_error` | 只在read的EAGAIN/EINTR/EBUSY时提示retry_read；其他情形先inspect_operation_state。 |
| `operation_failed` | 先inspect_operation_state，不推断重新生成安全。 |

`retryable=true` 只表示按提示修正条件后可重试，不允许自动重跑任何写入或忽略已发布文件。stdout短写/flush失败后不追加JSON污染已有片段，只向stderr发结构化 `output_delivery_failed` / `inspect_received_bytes_before_retry`；缓存清理异常用 `cache_cleanup_incomplete` / `retain_unverified_files`。两者均不可自动重试，未知文件保留。
