# V3.1.4r 中期评测记录

两轮各从干净仓库执行同一批 20 个任务，通过 InfiniLM 服务和 Qwen3.8-27B。02e 使用此前已冻结的同任务记录。严格通过需要独立功能及固定回归通过、补丁可重放、受保护文件完好，并获得 Agent 退出码 0。

| 文件 | 内含材料 |
| --- | --- |
| [第一轮逐任务数据](round-1-comparison.csv) · [JSON](round-1-comparison.json) | 02e 与 V3.1.4r 第一轮的任务状态、退出原因、耗时及 Token |
| [第二轮逐任务数据](round-2-comparison.csv) · [JSON](round-2-comparison.json) | 02e 与 V3.1.4r 第二轮的同口径对照 |
| [V3.1.3 逐任务失分](v313-failure-analysis.md) | 20 项失败归因及相应修复 |
| [请求诊断](model-request-diagnostics.json) | 超时与服务错误事件计数 |
| [冻结记录](freeze.json) | 实测代码版本和评测输入校验信息 |

耗时统计 Agent 进程的墙钟时间。Token 使用 API 实际返回的用量，未返回用量的请求可能少计。两轮模型实例和部分任务的排队状态有所变化。二十项原始输入及完整日志由内部评测归档独立维护，本附件提供可直接核对的双轮数据和一项实例证据。
