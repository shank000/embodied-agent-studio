# uni-robot-agent 方法核查与多方法测评

核查日期：2026-11-16。对象：服务器上的共享代码和当前用户工作区实际部署代码，分别检查，不能用共享目录的新代码推断运行中的版本。

## 结论

当前属于**接入官方核心组件的 TierAct 适配实现**，不能称为“除了测评预算之外，整个过程严格等同论文”。预算、墙钟时限、步数、重复次数和 seed 选择均不计作本报告的方法缺口。

参考：[论文](https://arxiv.org/html/2611.01560v1)、[官方仓库](https://github.com/Open-RUA/uni-robot-agent)。服务器官方源码固定在 `d5e8085cebc05e59aaf9e237e24c7a59b1a59708`，运行时包为 `uni-robot-agent-runtime 0.2.0`。官方代码的当前能力不自动等于论文中某一实验的固定配置。

## 已确认的核心机制

| 机制 | 当前代码证据与边界 |
| --- | --- |
| 自主工具编排 | `robot_harness_worker.py:uni` 装配官方工具和提示，而非每步固定生成一个平台动作。 |
| 统一工具与环境协议 | `uni_environment_protocol.py` 使用官方 protocol 4、EnvironmentService/Client、Episode、SceneTools、GripperTools、EpisodeTools、SkillTools。 |
| 任务提示与技能 | 使用当前环境的 task_id，装配官方 RoboDojo 任务要求和技能命名空间。 |
| 后台执行与队列 | `UniBridge.attach` 使用官方 ParallelToolExecutor 及 provider policies；提供等待、结果查询和队列操作。评测方法之间串行，不改变单个智能体内部的后台工具机制。 |
| 观测一致性 | 图像、机器人状态和 observation_id 绑定；RoboDojo 标定与该次 RGB 对应。没有向模型提供仿真深度。 |
| 闭环动作反馈 | 官方 GripperTools 使用实测状态监控动作；TierAct 负责原生物理执行和双臂同一步进。IK、驱动层仍是 TierAct 适配，不能仅凭工具名相同认定底层实现相同。 |
| 结果判定 | 任务结果来自环境评估；模型自述不替代实际验收。公开反馈有 verdict 过滤，停止规则仍有下述部署差异。 |

上述是代码核查与已有组件测试证据，不是新一轮论文成功率复现实验。

## 仍不能称为严格复现的原因

1. **上下文管理未覆盖所有接入路径。** `autonomy_native.py:run_native_session` 仅在 compatible 直连或 Router 路径使用 ProviderGateway；`uni_visual_history.py` 实现旧工具图像批量淘汰，保留文字。Codex 登录、原生 OpenAI、直连 Anthropic 路径依赖对应 CLI。它没有完整复用官方 SlidingWindowPolicy 的全部策略，尤其 provider-owned history 和超限后的完整交互块处理不能宣称一致。
2. **Direct 与 Hybrid 必须按冻结配方区分。** 实际读取“纯qwen3.8”方法，发现 `autonomy_actor_enabled=true`、`autonomy_actor_model=robodojo-pi05-community`。这允许调用社区 π0.5 actor，并不是纯大模型 Direct 设置；是否真的调用须查看当次轨迹。Router 是平台扩展，也不是论文单模型基线。没有改动这些已保存方法。
3. **实际部署仍有终止逻辑差异。** 共享目录的 `autonomy.py` 已增加 uni 模式 `evaluator_stop=False`，本次读取的工作区部署代码尚无该行。共享目录另有 CLI 适配器校验改动，工作区版本也未同步。此次发布仅更新计划矩阵功能，不将其他会话的未验收更改一并覆盖。
4. **环境适配和模型权重不完全相同。** 当前 RoboDojo 使用 Isaac Sim 6.2 research 环境；不能标为官方 5.1 基准等价。Hybrid 的社区检查点也不能标为官方检查点。这是环境和权重差异，与测评预算无关。
5. **其他 benchmark 不能直接继承 RoboDojo 的复现结论。** 当前适配器仍声明 RoboDojo 技能与 X5 grasp-site 坐标约定，标定请求也仅为 RoboDojo 接入。MuJoCo/Panda 等环境需要独立验证机器人控制帧、动作语义与提示配置，选择相同 Harness 本身不足以证明方法等价。

希望对齐论文 Direct 核心设置时，应新建一个明确关闭 actor、关闭 Router 的方法版本；继续使用无仿真深度的真实 RGB、机器人状态与相机标定。随后统一所有模型接入路径的上下文策略、环境结束规则和对应机器人的几何适配，再做逐请求/逐动作的契约验证。不要只更改方法名称或宣称严格复现。

## 本次多方法与多 seed 改进

- 新计划显式使用 `execution_order=method_first`，按用户队列依次执行：方法 → 任务 → seed。每种方法使用同一批任务和种子。
- 支持 1–20 个不同的非负 32 位整数 seed；输入支持逗号、中文逗号、空格与换行，按数值去重校验。可从首个 seed 快速生成 3 或 5 个连续值。
- 方法可通过卡片多选并用上下移按钮排序；界面预览方法数 × 任务数 × seed 数、总执行次数。保存后保留实际顺序及 seed 值。
- 每计划最多 16 个方法、10,000 次执行。官方协议对 seed 的额外限制继续保留。
- 旧计划没有执行顺序字段时保持原来的任务 → seed → 方法顺序；断点续测保留冻结的尝试序列及已完成结果。

验证：92 项后端检查、57 项前端检查通过；额外 5 项在独立进程中针对工作区实际调度器导入进行验证；桌面与 390px 窄屏视觉/交互检查通过。测试使用隔离记录和假执行器，不产生付费模型调用，不以此冒充真实任务成功率。
