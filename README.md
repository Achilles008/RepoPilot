# RepoPilot

**2026 秋季启元人工智能大赛 · 智能体赛道 · 赛题一**  
**仓库级自主功能开发智能体 | 中期技术附件 · V3.1.4r**

给定已有仓库与自然语言任务，RepoPilot 通过 InfiniLM 调用 Qwen3.8-27B，自主检索代码、制定计划、写入补丁并迭代验证。Agent 把代码改动留在原工作目录，同时输出测试证据、补丁和执行日志，供独立评测器复核。

[技术方案](#技术方案与代码) · [独立评测](#中期实测) · [案例证据](#真实仓库案例) · [快速运行](#快速运行)

## 系统架构

```mermaid
flowchart LR
    A["仓库 + 任务文档"] --> B["多视图检索"]
    B --> C["需求拆解与开发计划"]
    C --> D["结构化改码"]
    D --> E["回归测试与行为验证"]
    E -->|失败反馈| B
    E -->|证据齐备| F["工作树、补丁、日志"]
    F --> G["独立评测器"]
    M["InfiniLM / Qwen3.8-27B"] -.-> C
    M -.-> D
    M -.-> E
```

模型提出计划、编辑和验证动作。控制器执行受限工具、记录代码状态、运行测试并作出退出判定。独立评测器把补丁应用到干净副本，使用预先固定的命令分别验证目标功能与兼容性。

## 技术方案与代码

| 中期报告对应章节 | 方案如何落地 | 从这里读代码 |
| --- | --- | --- |
| 系统架构与运行接口 | 三个统一脚本完成环境准备、模型服务启动、Agent 运行。模型路径、设备、端口和服务地址走配置。 | [install.sh](install.sh) · [start_model.sh](start_model.sh) · [run_agent.sh](run_agent.sh) · [运行配置](configs/infinilm.example.json) |
| 任务感知的多视图代码检索 | 综合关键词、语法符号、依赖、测试关联与错误反馈。按模型上下文预算返回片段，有失败时提高错误相关文件的排序。 | [build_index / rank_files](retrieval.py#L278) |
| 需求分解与结构化补丁 | 保存结构化需求和验收条件。编辑工具检查唯一锚点，支持批量写入和删除，并可针对 Python 函数按 AST 定位修复。 | [Runtime](agent.py#L399) · [结构化编辑](agent.py#L1478) |
| 兼容性影响与有界搜索 | 沿反向导入和符号引用追踪受影响文件与测试，保留完整的固定回归比较。候选以同一回归套件为准，优先保留有行为证据的有效改动。 | [analyze_impact](retrieval.py#L463) · [候选排序](agent.py#L177) |
| 自适应推理预算 | 按阶段、剩余时间、Token 和实际生成耗时设置请求预算。超时后缩短重试生成，保留工作树及验证进度。 | [AdaptiveBudget](agent.py#L1011) · [模型客户端](agent.py#L1228) |
| 测试闭环与验收证据 | 固定基线命令，改码后重跑回归。新增行为用原版失败、补丁版通过的检查来验证，证据与文件内容状态绑定。对可识别的新增 C 测试夹具转义错误进行修复并复跑。 | [回归证据](agent.py#L1172) · [行为验证](verification.py#L199) · [夹具修复](release_reliability.py#L68) |
| 独立评分与资源统计 | 在干净副本执行功能与回归，检查补丁可重放、受保护文件和 Agent 退出码，单独记录耗时与 API 上报 Token。 | [独立评测器](evaluation/runner.py#L112) · [批量对照](evaluation/phase12_campaign.py) |

隐藏测试准备以任务规格和现有 API 为依据，覆盖空输入、边界、异常及兼容性约束。生成的行为检查也要经真实执行确认。多视图索引主要使用静态信息，动态调用可能漏检。

## 中期实测

通过 **InfiniLM + Qwen3.8-27B** 对同一批 20 个真实仓库任务独立运行两轮，02e 栏使用同一流程此前采集的冻结结果。

| 版本 | 严格成功 | 功能验收 | 固定回归 | 耗时中位数 | Token 中位数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 02e 冻结基线 | 6/20 | 13/20 | 17/20 | 365.0 秒 | 118,159 |
| V3.1.3 | 5/20 | 13/20 | 16/20 | 331.8 秒 | 112,458 |
| **V3.1.4r 第一轮** | **11/20** | **17/20** | **20/20** | 434.2 秒 | **89,158** |
| **V3.1.4r 第二轮** | **11/20** | **16/20** | **18/20** | 379.7 秒 | **89,158** |

两轮严格成功率均为 **55%**，比 02e 高 **25 个百分点**。单任务 Token 中位数下降约 **24.5%**，耗时中位数分别增加约 **19%** 和 **4%**。两轮仍分别有 6 项和 4 项通过功能与回归却未正常退出，后续需要继续改进收尾取证。该结果适用于这批内部任务和固定测试范围。 [逐任务数据与统计口径](docs/v314r-release/README.md)

## 真实仓库案例

**Cachetools · 为缓存新增只读 `remaining_size` 属性。** Agent 在 `src/cachetools/__init__.py` 写入实际补丁，沿用原有的容量和当前占用两个公开属性计算剩余空间。独立验收覆盖属性读写约束、容量更新和既有淘汰行为。原版目标检查失败，补丁重放后目标检查通过，固定回归 **216 项通过**，Agent 返回 **0**。 [任务](docs/demo-cachetools/task.md) · [实际补丁](docs/demo-cachetools/final.patch) · [执行与验收证据](docs/demo-cachetools/README.md)

## 快速运行

### 1. 准备环境并启动 InfiniLM

Agent 需要 Linux、Python 3.10+ 和可工作的 Bubblewrap。以下命令使用配套运行环境快照，权重目录和设备编号由实际部署环境提供。源码包随附构建脚本、依赖版本和权重校验清单，模型权重与运行环境快照单独准备。 [部署说明](docs/DELIVERY.md) · [模型文件清单](docs/weights-sha256.json) · [原生构建脚本](scripts/build_native.sh)

```bash
export INFINILM_ARCHIVE=/path/to/infinilm-runtime.tar.zst
export INFINILM_ARCHIVE_SHA256="$(awk 'NR==1 {print $1}' docs/SHA256SUMS)"
export INFINILM_RUNTIME=/path/to/restored-runtime
./install.sh

CUDA_VISIBLE_DEVICES=0 MODEL_PATH=/path/to/Qwen3.8-27B MODEL_PORT=8000 ./start_model.sh
```

### 2. 从另一个终端执行赛题规定的命令

如果模型与 Agent 分开部署，将 `REPOPILOT_BASE_URL` 指向 Agent 能访问的 InfiniLM 服务。用 `GET /v1/models` 确认模型 ID。

```bash
export REPOPILOT_BASE_URL=http://127.0.0.1:8000/v1
export REPOPILOT_MODEL=Qwen3.8-27B
./run_agent.sh \
  --repo-path /workspace/repo \
  --task-file /workspace/task.md \
  --output-dir /workspace/output
```

| 交付项 | 查看位置 |
| --- | --- |
| 实际新增、修改和删除 | `--repo-path` 指定的工作目录 |
| 模型、工具与异常记录 | `agent.log` |
| 需求状态与测试证据 | `requirements.json` · `test_results.json` |
| 可审阅补丁与执行结论 | `final.patch` · `summary.json` |
| 进程退出状态 | `0` 本地验收完成 · `1` 未完成或预算到限 · `2` 配置或运行异常 |

### 3. 自测与演示

```bash
python3 -m unittest discover -s tests -v
```

源码包还附有可在独立副本运行的示例任务，演示同时修改库接口、命令行及测试。 [示例仓库](examples/starter/) · [示例任务](examples/verified-task.md) · [独立验收用法](evaluation/README.md)

## 版本说明

这份中期附件以 V3.1.4r 冻结版为基准整理，保留 Agent、推理接入、回归和评测源码，增加方案与代码索引、双轮数据及一项实测案例。随附的双轮成绩对应冻结源码。 [冻结记录](docs/v314r-release/freeze.json)
