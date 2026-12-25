# RepoPilot RC1 部署与验收

## 部署约束

模型服务部署在与所选运行环境快照兼容的 Linux 环境。Agent 运行需要 Python 3.10 以上和可运行的 Bubblewrap。模型运行环境和 Agent 可以放在同一台机器。当分开部署时，Agent 通过 SSH 转发访问绑定在回环地址的服务。

InfiniLM 代码固定为 `2c49ff037d5b8c4dc278847ea2cab9816d93eecd`。运行环境快照包含固定的 InfiniRT、InfiniOps、InfiniCCL、NCCL 和 Python 环境。模型权重单独提供，快照的 `metadata/weights-sha256.json` 记录官方仓库的 33 个文件及 SHA-256。比赛指定模型、节点和正式镜像格式以后续通知为准。

## 安装和启动

在 Agent 节点执行 `./install.sh`。Debian/Ubuntu 上如缺基础软件包且账户有软件包管理权限，脚本会自动安装。模型节点准备好与所选运行环境兼容的显卡驱动、CUDA、tar 和 zstd 后，可从配套快照恢复环境。

```bash
export INFINILM_ARCHIVE=/path/to/infinilm-runtime.tar.zst
export INFINILM_ARCHIVE_SHA256="$(cut -d ' ' -f1 /path/to/SHA256SUMS)"
export INFINILM_RUNTIME=/path/to/fresh/runtime
./install.sh --infinilm
CUDA_VISIBLE_DEVICES=0 MODEL_PATH=/path/to/Qwen3.8-27B MODEL_PORT=8000 ./start_model.sh
```

启动脚本默认使用单卡、16K 分页缓存、关闭前缀复用并启用 `qwen3_coder`。设备、张量并行数、绑定地址、端口、模型路径、缓存和解析器均由环境变量控制。下载和本地权重校验不需要 GPU。

模型文件使用 ModelScope 的 `Qwen/Qwen3.8-27B`，本次下载清单按 33 个文件的 SHA-256 固定内容。源码与快照分别交付，权重由 `MODEL_PATH` 引用。完整校验使用 `python3 scripts/verify_weights.py "$MODEL_PATH"`。

从 Agent 节点运行，配置文件的 `base_url` 必须指向 InfiniLM 的 `/v1`，`model` 必须与 `/v1/models` 返回的 ID 一致。默认读取 `configs/infinilm.example.json`，也支持 `REPOPILOT_CONFIG` 或 `--config`。

```bash
./run_agent.sh --repo-path /workspace/repo --task-file /workspace/task.md --output-dir /workspace/output
```

## 开发与验收

运行器读取任务、索引代码、执行模型计划、用仓库范围内的工具写入文件，并用 Bubblewrap 执行开发命令。首次可识别的测试基线被冻结。同命令回归、逐条件证据和当前代码哈希共同决定 Agent 的本地完成状态。Agent 在仓库保留结果，输出 `agent.log`、工具日志、命令输出、测试记录、候选快照、`final.patch` 和文件哈希清单。文本补丁忽略发生编码错误的二进制文件，实际文件仍留在仓库中，日志列出这些路径。进程退出码分别为 0 本地完成、1 未完成或预算耗尽、2 运行或配置错误。

独立评测器使用未修改的仓库副本执行外部基线、目标测试和回归。目标验收文件在 Agent 工作目录之外，逐任务记录耗时和 API 上报 Token。没有 usage 的失败请求不会计入 Token 字段，因此部分失败的 Token 可能偏低。

```bash
python3 benchmark/prepare.py --workspace /workspace/bench --config configs/infinilm.example.json
python3 evaluation/runner.py --manifest /workspace/bench/manifest.json --output-dir /workspace/bench-results
```

本评测提供三个公开仓库的固定标签和归档 SHA-256，以及分别设计的新增功能和独立验收。样本量和语言范围有限，回归命令表示预先选定的测试范围，结果只用于当前工程验收。

