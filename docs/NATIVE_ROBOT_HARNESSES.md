# 原生机器人 Harness

TierAct 将 Harness（规划、工具调用及执行调度）与模型连接分别配置。此集成共用已有场景、相机、机器人控制器、环境评价器和实验账本；不启动第二套仿真来争用当前机器人。

## 选择与边界

| Harness | 实际接入的官方组件 | 模型连接 | 运行方式 |
| --- | --- | --- | --- |
| uni-robot-agent | `uni-robot-agent-runtime 0.2.0` 的 Toolkit、ParallelToolExecutor、官方 Direct 工具、RoboDojo prompt/skill/supplements；可启用官方 actor.v3 / HybridTools / ChunkReviewer，TierAct 提供机器人适配 | Codex 本机登录；Router 可混合 Responses 与 Chat Completions；Hybrid Reviewer 使用 Responses 兼容模型或 Router 网关 | 自主工具编排；Direct 动作返回 job ID；Hybrid `actor_act` 执行有界动作块。本地 actor 使用社区 π0.5 检查点，不宣称官方 benchmark 等价 |
| Strands Agents | `strands-agents 1.64.0` 的 Agent、模型适配、MCPClient、SequentialToolExecutor | Responses、Chat Completions、Messages；可使用相应协议的路由服务 | 自主工具编排；每个实际模型请求单独记录 |
| 现有 Codex / Claude Code / dsh | 保留原有 CLI / SDK 会话 | 依各 Harness 协议 | 受限动作决策或自主工具编排 |

uni 的规划器按连接协议选择：Codex 登录 / Responses 使用 Codex CLI，Messages 使用 Claude Code。机器人能力由官方 uni 运行时调度，主机文件、终端、个人插件仍不向任务开放。使用官方组件加 TierAct 适配，不等于复现 uni 论文全部实验条件：相机标定、双臂动作语义、无特权观察条件仍需按具体 benchmark 单独验收。本集成保留 TierAct 的环境完成核验反馈，不能标作论文中的无 verifier 反馈成绩。

Strands Agents 是 Strands Robots 使用的模型工具循环基础。这里接入的是 Agent SDK 与 TierAct 机器人 MCP，并未将整个 Strands Robots 仿真栈改名接入。

## 安装

使用 Python 3.11 或更高版本创建独立环境，避免改变 MuJoCo / Isaac 及主服务依赖。

```bash
python3 -m venv .venv-robot-harness
.venv-robot-harness/bin/python -m pip install -r requirements-robot-harness.txt
```

Windows 对应使用 `python -m venv .venv-robot-harness` 与 `.venv-robot-harness\Scripts\python.exe -m pip install -r requirements-robot-harness.txt`。可设置 `EMBODIWORKS_HARNESS_PYTHON` 指向其他受管理的解释器。uni 的 Codex / Claude 规划器还需安装对应 CLI；调用时模型密钥在服务内存及本次子进程 stdin 中传递。游客的配置与凭据写入各自隔离工作区的私有配置文件（权限 0600），休眠或工作区进程重启后保留；维护人员现有服务的凭据仍仅存内存，服务重启后需重新填写。密钥不写入实验日志或前端存储。

## 页面配置

1. 进入「控制与策略 → Agent 接管 → 模型与 Harness」。
2. 选择 **uni-robot-agent** 或 **Strands Agents**，运行模式选择 **自主工具编排**。
3. 单独选择模型协议，填写准确模型 ID、地址和密钥。uni 使用 Codex 登录时不用填写 API Key。
4. 需要概率 Router 时勾选启用，并为每个目标填写模型、权重、地址和密钥。uni 的 Codex 规划器可将 Responses API 的 GPT 与标准 Chat Completions 的 Qwen、Kimi、DeepSeek 混合；loopback 网关负责双向协议转换。Claude Messages 目标须单独成池。
5. 需要 VLA / WAM 时，选择「可调用的动作策略」，并在策略卡片配置服务。视觉 / 决策模型在工具列表填写用途、完整 POST 地址和密钥；未配置的工具不向 Harness 暴露。
6. 保存配置，输入任务并开始。计划、公开输出和 uni 动作队列显示在工具与计划中；物理动作、反馈和用量仍归档到当前实验。

这两种 Harness 不支持「仅执行一轮」。概率 Router 支持工作台受限动作决策，以及 uni-robot-agent 自主工具编排；其他 Harness 仍不把 CLI 内部请求当成独立抽样证据。

uni-robot-agent 配置中的 `Hybrid π0.5 / Actor v3` 可启用官方 `actor_act`。
留空外部地址时，平台启动本地 `robodojo_x5_joint` actor.v3 服务并调用已安装的
LeRobot π0.5 侧车；填写外部地址时连接独立 actor.v3 服务，并可用 checkpoint
SHA256 校验身份。Reviewer 默认启用；Codex 本机登录或只有 Messages 端点时需
关闭 Reviewer，或改配 Responses 兼容模型 / Router。

## 执行与记录

- 原生相机图片通过 MCP 保持图像类型传递，观察 ID 与当前状态绑定。
- uni 的观察及物理动作共用 episode 资源队列；已接受的动作不重放。等待超时不表示物理动作已取消，使用 job 查询结果。
- 停止任务先撤销 TierAct 工具权限，再结束本次专属子进程；迟到动作、旧观察和跨场景请求仍由控制器拒绝。
- Strands 禁用 SDK 和 Agent 隐藏重试，记录逐请求墙钟耗时、服务返回用量及公开输出。未返回的缓存或推理 token 明细保留未知。
- 未启用 Router 的 uni + CLI 只有会话汇总用量，不伪造逐请求推理时间。启用 Router 后，TierAct loopback 网关为每个规划器 HTTP 尝试记录请求类型、目标、服务返回用量、耗时与费用；CLI 会话汇总单独保留，不能与逐请求值相加。工具执行有独立时间段，队列事件保留在实验日志。
- 任务结果由环境评价器确定。模型最终文本声明不直接记作成功。

## 调研取舍

| 项目 | 适配判断 | 本轮处理 |
| --- | --- | --- |
| [uni-robot-agent](https://github.com/Open-RUA/uni-robot-agent) | 共享工具、背景执行、资源队列，与 TierAct 契约相符 | 原生运行组件集成 |
| [Strands Robots](https://github.com/strands-labs/robots) / [Strands Agents](https://github.com/strands-agents/sdk-python) | 工具式机器人控制；Agent SDK 可直接使用现有 MCP | 接入 Agent SDK，保留现有机器人控制 |
| [RoboUse](https://github.com/benchflow-ai/robouse) | 自带多环境 benchmark、任务宿主和机器人适配；MuJoCo 版本与当前平台不同 | 记录为独立 benchmark 适配候选，不替换当前引擎 |
| [RoboHarness](https://github.com/BinceQu/RoboHarness) | 视觉点击、关键点跟踪及几何工具；特定机器人/BEHAVIOR 运行栈 | 需补齐专用观察与动作契约后再接入 |
| [Thea](https://github.com/EIT-HAI/Thea) | 场景记忆及真实机器人工具链 | 需单独适配场景记忆和执行反馈 |
| [RAX](https://github.com/robot-agent-exploration/rax) | 探索学习与各仿真分支专用执行栈 | 不作为可直接替换的通用 Harness |
| [OpenRAL](https://github.com/OpenRAL/openral) | ROS 2 / C++ 执行与技能框架 | 更适合后续真实机器人桥接 |

源码核对版本：uni `07eeeb08a94ad335e33102c126bcaf287d445054`；Strands `434261a2b85f81efaa2d490365892ccecc0a74b5`。实际部署按上述发布包版本锁定，测试记录区分模型接口夹具与真实模型任务效果。

## 验证

`python -m unittest tests.test_robot_harness_runtime -v` 使用实际官方 SDK 子进程及 MCP 协议；模型 HTTP 响应为本地测试夹具，不产生商业 API 费用。检查三种 Strands 协议、图像传递、uni 后台动作与等待、鉴权、停止后不再运动及拒绝假成功。真实模型成功率需另行用固定任务、预算及种子评估。

2026-11-05 在 Spark 上完成 5 项真实 MuJoCo 回归，包括三种 Strands 模型协议、uni + Codex 规划器、后台动作与撤销权限。模型协议测试使用夹具；真实模型另通过页面运行 uni + Codex / gpt-6-astra，环境确认末端抬高 2 cm 成功，耗时 58.62 秒、4 次工具交互。Strands 页面夹具实验耗时 2.12 秒，验证 SDK、界面、记账和物理控制的连通性，不作为模型能力成绩。

Edge 实际点击验收覆盖配置保存、刷新保留、Harness / 模型协议切换、时间线模型与工具详情以及手动停止。停止后实验保留取消状态与未返回用量，没有执行迟到动作。原有概率 Router 的配置、保存、比例归一化、无效配置校验和历史时间线点击验收也已完成。

这组验收覆盖 MuJoCo 桌面任务和公共 Harness 接口。RoboDojo、OmniGibson 的复杂任务效果以及真实 VLA / 视觉模型服务组合，仍需配置相应服务后独立评估；不能由此推断全部场景成功率。
