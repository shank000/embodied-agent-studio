# uni-robot-agent 复现差距矩阵

## 2026-11-16：核心机制补齐与上线验收

本轮不改变实验预算、步数、种子或已保存的方法配置。经用户明确同意停止当前测评后，已切换当前私有工作区与共享源码。保留并单独测试了另一会话同期修改的动作后观察复用逻辑，没有覆盖其改动。

| 改进 | 实现与边界 |
|---|---|
| RGB 相机标定 | 复用固定官方提交的独立渲染投影采集，取得同一图像网格的内参及光学坐标到世界坐标变换；校验分辨率、时间戳、旋转和坐标约定。不启用深度，不传物体真值坐标。已在 Isaac Sim 6.2 原生 `stack_bowls / seed 42` 验证三路 640×480 RGB、有效 K/T 矩阵及动作后再次采集。 |
| 双臂控制 | RoboDojo 在一个原生步进中提交双臂目标；两侧 IK 均成功后才进入物理执行，支持位姿与关节混合目标。旧后端明确保留顺序执行标识。传输结果未知时不自动重发；同一步进不等于可回滚的物理事务。 |
| 完成回执 | 修正父进程回执读取层级：从实际 `result.accepted` 读取环境验收，仅布尔值 `true` 计入通过。官方 EpisodeTools 对模型仍只返回提交确认。 |
| 观察—行动闭环 | uni 路径的执行失败直接返回事实反馈与新观察，由官方规划器继续决定，不额外插入平台的隐式诊断模型。结束状态不把评价器判定反馈给规划器；仍尊重原生环境结束。 |
| 视觉历史 | 在已有 provider gateway 路径按官方批次淘汰旧工具图像，保留近期图像、文字、工具回执和调用标识。重试与 Router 路由使用确定性相同结果。Codex 登录及绕过 gateway 的原生直连仍由 CLI 管理历史，不能据此宣称所有模型路径均已完整对齐。 |
| 任务语义 | 优先使用环境返回的任务 ID 加载官方技能补充，避免仅从用户指令匹配导致误选任务。 |

当前硬件运行 Isaac Sim 6.2 research 适配器，仍不标记为官方 5.1 基准等价实现。Hybrid actor、社区权重及各实验预算保持原配置。以下小节为改动前的核查快照，描述缺口时应以本节的验收范围为准。

验收证据位于服务器 `/srv/tieract/`：

- `backend-tests.log`：118 项后端测试完成，117 项通过，1 项原生开关测试跳过；原生检查另行实际运行。
- `isolated-tests.log`：官方隔离运行时协议与 Actor 15 项通过。`host-merge-tests.log`：并发源码合并后观察记录相关 29 项通过。
- `node-check.log`：计划界面及训练测评前端 63 项通过。`plan-ui-acceptance.json`：桌面及 390 px 窄屏无横向溢出，重命名、批量选择、确认删除完成。
- `live-acceptance.json`：在实际私有工作区创建并清理两份专用验收计划，验证名称持久化、冻结配置不变、批量删除及原有 25 份计划保留。
- 同一原生验收运行中，三路有效相机标定首次采集耗时 1.37 秒；双臂保持指令在一个原生步内执行，仿真时间推进 0.04 秒，随后相机标定仍有效。该检查证明原生接口可用，不等同于长程任务成功率验证，也未发起付费模型测评。

## 2026-11-16：按核心方法重新核查

本次按用户要求，只判断核心思想是否接入，不把实验时限、步数、任务预算或种子数量作为方法适配缺口。下面的旧版严格复现矩阵保留为历史记录，不作为本次验收标准。

**结论：核心框架已经实接入，但空间感知与长程上下文仍有缺口。** 核查对象包括共享源码和当前正在运行的私有工作区；两者部分文件版本不同，不能只看共享仓库推断在线行为。实际加载 `uni-robot-agent-runtime 0.2.0`。其 ParallelToolExecutor、GripperTools、SceneTools、HybridTools 的文件摘要均与官方提交 `d5e8085cebc05e59aaf9e237e24c7a59b1a59708` 一致。

| 核心机制 | 当前核查结果 | 服务器代码证据 |
|---|---|---|
| 模型自主选择工具、依据观察继续规划 | 已接入。选择 uni_robot_agent/autonomous 后启动官方工具 worker，模型通过 Codex 或 Claude Code 调用工具，不是工作台固定动作循环 | `server/autonomy.py`、`server/autonomy_native.py`、`server/robot_harness_worker.py` |
| 视觉与本体状态闭环 | 已接入 RGB 多视角、实测关节/末端状态、动作后更新观察。模型可依据动作误差和图像继续调整 | `server/uni_environment_protocol.py:read_state/capture`、官方 `GripperTools` |
| 异步执行与资源调度 | 已接入官方 ParallelToolExecutor、工具策略和后台 job 回执；契约测试验证 queue、wait 和停止后不再执行迟到动作。该结论不等于证明每次真实模型会话都有推理/动作重叠 | `server/robot_harness_worker.py:UniBridge.attach`、`tests/test_robot_harness_runtime.py` |
| 不可变观察、请求回执与防重复动作 | 已接入官方 EnvironmentService/EnvironmentClient。重复请求、快照、回执等合约通过测试 | `server/uni_environment_protocol.py`、`tests/test_uni_environment_protocol.py` |
| 官方技能和工具反馈 | 使用官方只读 SkillTools、运动工具与 EpisodeTools；finish 测试确认返回 submitted，不直接返回成功判定 | `server/uni_environment_protocol.py:start`、`tests/test_robot_harness_runtime.py` |

需要补齐或明确的机制：

1. **相机标定缺失。** 当前明确设置 `has_calibration=False`，capture 中没有相机内参或光学坐标到世界坐标的变换。论文仿真设置不使用模拟器深度，但保留标定；不使用深度本身不是缺口。应把同帧 RGB、相机内外参、机器人状态一起接入，不能伪造深度或物体真值坐标。证据：`server/uni_environment_protocol.py:231,570`。
2. **官方视觉历史策略未接入当前模型调用链。** worker 装配官方工具与提示词后，交给 TierAct 的 CLI/provider gateway；未发现对官方 `SlidingWindowPolicy`/`ObservationWindowPolicy` 的调用。CLI 自身可能压缩上下文，但不能据此认定已实现论文的旧图像淘汰、近期图像与动作文字保留机制。证据：`server/autonomy_native.py:_run_native_session`、`server/autonomy_cli.py:run_codex_session`、`server/provider_gateway.py`。
3. **双臂与夹爪控制仅部分对齐。** 官方运动工具已复用，但适配层把一次多臂请求分成依次下发的动作，夹爪使用 0–1 开度，未提供米制夹爪间距；不应将其描述为原子同步双臂执行。证据：`server/uni_environment_protocol.py:_step_operations/episode_prompt`。
4. **任务结束机制仍带平台扩展。** 官方 finish 对模型只返回提交确认，未暴露 verify_task；但父控制器仍默认 `evaluator_stop=True`，可由评价器提前结束。代码也保留终止状态文本，应进一步验证所有终止/错误路径是否会把评价结论带回模型。当前只能确认主要观察和 finish 路径做了隔离，不能宣称所有路径已完整满足“无任务判定反馈”。证据：`server/agent.py:AgentStart`、`server/autonomy_tools.py:_check_environment/_result`。

当前配置特别说明：最新“纯 qwen3.8”计划保存的配置实际为 `autonomy_actor_enabled=True`，本地模型为 `robodojo-pi05-community`，因此允许使用 Hybrid actor；这不等于已经证明每轮都调用了 actor。工作台的 Qwen 配置可使用阿里云 reviewer 适配器（仍须有效密钥）。当前运行的旧测评则保存为 Codex 登录的 GPT-6 Astra 配置，不能拿工作台的新配置推断旧作业；该路径的 reviewer 不能仅凭本机登录启用。Hybrid 是可选的组合方式，不能把它误写为纯模型 Direct 实验，也不是选择 uni-robot-agent 后必然启用的固定要求。

验证范围：计划修复相关前端 56 项、后端 46 项通过；官方环境/Actor 协议 11 项通过；运行时套件 8 项通过、9 项因可选环境或原生测试开关跳过。未为本次核查启动付费模型测评或抢占正在运行的物理仿真。运行时测试原先没有填写模型名，落入“未配置表单”分支，现补充 fixture-model，使协议/模式校验真正执行。

对照来源：[论文核心机制](https://arxiv.org/html/2611.01560v1)、[官方架构](https://github.com/Open-RUA/uni-robot-agent/blob/main/docs/architecture.md)、[官方 RGB-only 配置说明](https://github.com/Open-RUA/uni-robot-agent/blob/main/docs/getting-started.md#run-a-complete-local-episode)。

## 历史严格复现核对记录

更新日期：2026-11-13  
官方基线：`uni-robot-agent@0.2.0`，`/tmp/uni-robot-agent-official-20261112`，提交 `d5e8085`

## 结论

TierAct 的 `uni_robot_agent` harness 现已使用官方 0.2.0 的
`EnvironmentClient + protocol 4 + SceneTools + GripperTools + EpisodeTools +
ParallelToolExecutor + RoboDojo prompts + skill library + instruction_supplements`；
启用 Hybrid 时还使用官方 `ActorClient + actor.v3 + HybridTools + ChunkReviewer`。
物理环境仍由 TierAct 的 RoboDojo `isaacsim62-research` MCP 提供；服务端是
**protocol 4 research backend**，不是官方 5.1 native adapter。因此不能把当前结果
宣称为论文级等价复现。

## 已对齐

| 项目 | 状态 | 证据 |
|---|---|---|
| 运行时版本 | 已升级为 `uni-robot-agent-runtime==0.2.0` | `requirements-robot-harness.txt`、隔离环境 `pip metadata` |
| 官方工具集合 | 已对齐 Direct：`list_skills`、`read_skill`、`view_env_state`、`capture_scene`、`move`、`grasp`、`release`、`hold`、`finish` | `server/robot_harness_worker.py` |
| `finish` 语义 | 仅接受 `success + summary`，模型只收到 `submitted: true`，不回传 evaluator verdict | `server/robot_harness_worker.py`、运行时测试 |
| 初始 observation | worker 启动时先读取一次 `observe`，`view_env_state(step=0)` 可重放初始记录 | `server/robot_harness_worker.py` |
| 系统提示词 | 使用 0.2.0 的 `robodojo/system.md` 与 runtime prompts | `server/robot_harness_worker.py` |
| task supplements | 按任务 ID 加载 `instruction_supplements.json`，不加载 full rubric | `server/robot_harness_worker.py` |
| skills | 使用官方只读 skills root，namespace 为 `robodojo` | 官方 `SkillTools`，真实 smoke 已验证 `list_skills`/`read_skill` |
| 官方源码 | 已建立独立工作树 `vendor/robodojo-ee67`，提交 `ee67a146` | 子模块固定在官方 XPolicyLab / IsaacLab / CuRobo 提交 |
| environment protocol | `protocol_version=4`、`tool_schema_version=8`、`/info`、`/snapshots`、`/records`、`/requests/{id}`、`/outcome` | `server/uni_environment_protocol.py`，由官方 `EnvironmentService` / `build_router` 提供 |
| 官方客户端边界 | 官方 `EnvironmentClient.connect/step/capture/finish/reconcile` | harness 先连接 loopback protocol 4，再使用官方客户端；物理动作没有自动重放 |
| snapshot / receipt / sequence | 不可变 snapshot、request identity、单调 sequence、重复请求不重放、超时后查回执 | 合约测试覆盖 duplicate identity、receipt、snapshot immutability |
| 官方 Direct 工具实现 | `SceneTools` / `GripperTools` / `EpisodeTools`，不是重写 schema 或动作循环 | `server/robot_harness_worker.py` 直接注册官方 provider 返回的 `ToolDef` |
| pose / joint primitive | `PoseCommand` 与 `JointCommand`；stepwise motion 由官方工具规划 | Pose 映射到 TierAct `execute_action`，joint 映射到 `policy_chunk`；单次回执内多臂按确定性顺序执行 |
| 能力声明 | 仅暴露真实可用能力 | 没有 depth/calibration 时不暴露 `locate`；`PathCommand`、`NativeCommand`、joint preview 明确拒绝 |
| Actor v3 / Hybrid / Reviewer | 已接入官方 actor.v3 服务、`HybridTools`、`ActorRunner`、`ChunkReviewer` 和 `robodojo_x5_joint` 绑定；本地后端使用已安装的社区 π0.5 检查点 | 真实 `actor_act` 已完成一次 50×14 推理、执行 1 个动作并获得物理回执；见下方 2026-11-14 证据 |

## 未完全对齐（论文级必需）

| 差距 | 官方要求 | TierAct 现状 | 性质 |
|---|---|---|---|
| 官方 native adapter | official `Adapter`、双 X5 grasp-site、CuRobo IK、同帧相机几何 | protocol 4 的 backend 是 TierAct research adapter；不是 `integrations/robodojo/environment/adapter.py` | 不能标记 official evaluation |
| Isaac Sim 版本 | 官方 5.1 + IsaacLab/CuRobo pin | TierAct 交互后端为 6.2 research | 不可标记 benchmark equivalent |
| 相机标定 | 论文仿真 RGB-only 设置保留 `intrinsic_K` + `T_world_from_optical`，不要求 simulator depth | protocol 4 明确声明 `has_depth=false`、`has_calibration=false`；snapshot 中矩阵为 null | 缺口是标定；不能从 RGB 伪造矩阵或 `locate` |
| 抓取点 | 官方 `x5_grasp_site`，绝对 world pose | 已按官方固定 link6→grasp-site 偏移双向转换；真实 RoboDojo 到达误差 3.78 mm | 平移部分已对齐；官方 URDF 旋转为零，未自造几何 |
| 双侧协同与 metric gripper | 1..2 targets、metric pad gap、官方 motion profiles | 官方 `PoseCommand` 可含双臂，但 TierAct 在一个回执内按臂顺序下发，不是原子双臂控制；gripper 仅 0–1 开度 | 不能把顺序执行声称为同步协同 |
| `locate` | depth/SAM/calibrated RGB 能力动态生成 | 无 calibration/depth/perception service | 当前不暴露，不能伪造 |
| 官方 actor 权重 | 官方 `RoboDojo-Benchmark/RoboDojo` checkpoint / XPolicyLab pin | `RoboDojo-Benchmark/RoboDojo` 仍返回 HTTP 401；本地 actor.v3 后端使用 `Myungkyu/pi05_robodojo_vanilla_b128_60k` 社区检查点 | 协议、Hybrid runner 和 reviewer 已对齐，但权重来源仍不能标记为 official checkpoint |
| 论文任务/种子矩阵 | 42 canonical + 12 random；论文 3 seeds × 2 layouts，3 h | 官方 0.2 CLI 公开部署只接受 seed 0 + frozen layout | 公开 CLI 不能直接产出论文 252-episode 矩阵 |
| 双臂原子性 | 一个 `StepRequest` 对一个 native step | 多臂 PoseCommand 映射为多个 TierAct 命令，回执标记 `sequential_tieract_commands` | 失败时可报告 partial/unknown，不能伪装原子 |

## 主机阻塞

已实际启动官方 5.1 运行时（不是模拟或静态检查）：

- `isaacsim 5.1.0.0`、`torch 2.7.0+cu128`、IsaacLab `0.54.3+ura.1` 可被解析。
- 启动在 `librtx.scenedb.plugin` 原生初始化阶段发生 SIGSEGV（exit 139）。
- 已在关闭相机、关闭多 GPU、强制 NVIDIA Vulkan ICD、使用 base experience 的最小启动中复现。
- 因此当前 `NVIDIA GB10 / driver 595.91.07 / aarch64` 不能稳定运行官方 5.1 RTX 栈；
  这不是 TierAct worker 的 Python 异常，也不能通过修改兼容层绕过。

## 运行口径

### 2026-11-13 真实 RoboDojo protocol 4 证据

- 后端：TierAct RoboDojo `isaacsim62-research`，任务 `stack_bowls`，seed 42。
- 官方 `EnvironmentClient` 成功连接 `protocol_version=4`、`tool_schema_version=8`。
- `view_env_state` 返回双 X5 的官方 `x5_grasp_site`（由实测 link6 加官方固定
  `[0.149335, -0.000002, -0.000854] m` 得到）、6 关节与三路 RGB；相机明确为
  `has_depth=false`、`has_calibration=false`。
- 官方 `GripperTools.move` 通过 protocol 4 下发一个 4 cm pose 步进，回执为
  `pose_reached=true`、`steps_executed=1`、`executed_native_steps=1`，实测 grasp-site
  位置误差 3.78 mm，orientation error 2.66 mrad。
- `capture_scene` 返回三路新 snapshot；`intrinsic_K` 与 `T_world_from_optical` 为 null。
- `finish` 只向模型返回 `submitted=true`；环境 evaluator 的 verdict 不进入模型结果。
- 该证据证明 protocol 4、官方 grasp-site 语义与官方工具循环真实可用，不改变
  “非 official 5.1 / 无相机标定”的边界。

### 2026-11-14 真实 actor.v3 / Hybrid 证据

- 本地 actor.v3 服务使用官方 `ActorService` / `ActorClient`，profile 为
  `robodojo_x5_joint`，输出 `50 × 14` 绝对关节/夹爪动作。
- 本地后端读取已安装的社区检查点
  `/opt/tieract-models/lerobot/pi05_robodojo_step45000/checkpoints/step-45000`，
  以 SHA256SUMS 生成 checkpoint 身份；运行时为 `lerobot_http`，不是官方
  OpenPI/JAX checkpoint。
- 在 TierAct protocol 4 fixture 上完成一次真实 `actor_act`：1 个 chunk、
  1 个动作、1 个 `policy_chunk` 物理回执；结果中没有协议、动作维度或资源错误。
- `ChunkReviewer` 使用官方 Reviews 请求形状和 `submit_review` 工具契约；无
  Responses API 密钥时明确禁用，不会伪造 review。

### 2026-11-13 本地 π0.5 策略证据

- 使用公开社区检查点 `Myungkyu/pi05_robodojo_vanilla_b128_60k` 的
  `step-45000`，配置为 14D 双 X5、三路相机、50 帧、25 Hz。
- LeRobot 侧车实际加载检查点耗时 131.6 秒，所有权重 key 加载成功；一次
  `/predict` 返回 3 个 14D 动作帧，推理约 0.92–1.19 秒。
- 真实 RoboDojo 会话成功执行一个 5 帧双 X5 joint chunk，`action_count=5`，
  没有协议、动作维度或资源错误；任务本身未成功，因为只运行了一个短动作块。
- 该检查点不是官方 `RoboDojo-Benchmark/RoboDojo` 私有资产。actor.v3、
  Hybrid runner 与 reviewer 执行层已接入，但使用该检查点的结果仍不能标记为
  官方 checkpoint 或论文级复现。
- 2026-11-13 另用 `RoboColosseum/so101-stack-bowls-pi0.5` 在 SO-101 工作台
  通过真实 `/api/policy/start` 执行一个 3 帧动作块：加载约 130 秒，推理约
  0.74 秒；侧车把模型角度输出转换为 MuJoCo 弧度，未出现协议或动作维度错误。

### 2026-11-12 真实运行证据

- 工作区：`9f459ff147b595aedc31e1356604f2b9`；历史验证方法
  `method-aba1ec5a264ab7a929fb5f7b`（官方 0.2 工具契约 r4），当前最终方法
  `method-8b49c35a58fef3fecf0f0695`（final v3）。
- 后端：TierAct RoboDojo `isaacsim62-research`，不是 official 5.1。
- 任务：`stack_bowls / seed 42`。
- 已完成一次真实 Direct 工具循环：模型实际调用 `read_skill`、`view_env_state`、
  `capture_scene` 和 `move`；工具结果包含三路相机图像和官方 skill 内容。
- Router 的 Qwen Chat Completions 回译曾因自定义 `exec` 工具参数格式失败；已做
  raw-input 容错并补充回归测试，后续同任务运行不再出现该 502。
- 本次最终 `success=false` 是环境预算/动作可行性结果，不是 harness 崩溃；运行记录保留
  `evaluation_valid=true`，没有把它计作任务成功。

当前平台结果必须标注为 **TierAct protocol-4 research adapter**；只有完成以下条件后，
才可标记为 **official 0.2.0 direct**：

1. 官方 5.1 environment server 在目标主机稳定启动；
2. 使用 official `ee67a146`、assets、XPolicyLab/IsaacLab/CuRobo pin；
3. `--no-depth` 保留 calibration，且跑官方 Direct tool profile；
4. 使用 official `integrations/robodojo/environment/adapter.py` 和其 native grasp-site / camera geometry；
5. 论文 3 seeds × 2 layouts 由 official/上游 batch orchestration 提供，不把重复 seed 0 计为多个 seed。

Hybrid 执行层已经接入 official actor.v3，但若要把结果标记为官方 Pi0.5，
还必须取得 official `RoboDojo-Benchmark/RoboDojo` checkpoint 并启动匹配的
OpenPI/JAX actor；当前本地 `robodojo_x5_joint` actor 使用社区检查点，不能
把 TierAct 的通用 VLA HTTP 接口标记为 official π0.5。
