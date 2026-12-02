# 动作决策概率 Router 与实验时间线

## 研究边界

本版落实讨论中的第一阶段：按实际模型请求独立选择一个目标模型。默认预设是 Qwen3.8-Flash-Next 权重 80、GPT-6 Astra 权重 20，也支持其他模型和非负权重。权重自动归一化，零权重目标不参与请求。

当前支持两条执行路径：

- **工作台视觉闭环 + 受限动作决策**：每一轮动作推理请求独立抽样，由工作台直接调用目标模型。
- **uni-robot-agent + 自主工具编排**：官方 uni Toolkit、ParallelToolExecutor、动作队列和运行提示继续负责工具执行；Codex CLI 或 Claude Code 负责规划器请求。TierAct 在一次会话内启动仅监听 `127.0.0.1` 的 Provider Gateway，逐个拦截规划器发出的 `/v1/responses` 或 `/v1/messages` 请求，抽样、改写模型参数并记录真实用量。GPT 目标透传 Responses；Qwen、Kimi、DeepSeek 等标准 Chat Completions 目标在网关内转换请求与响应，规划器仍只看到 Responses 协议。

uni 路径不启动第二套仿真，也不改变官方工具调度。它也不把 Codex / Claude CLI 的会话汇总当成逐请求结果：网关每次 HTTP 尝试单独记录，`messages/count_tokens` 与 `responses/compact` 等辅助请求计入费用但不计入主模型选择比例。

用户提供的 RSI-Router 讨论描述了子任务挖掘、模型分工演化、模型专属技能演化与 Pareto 筛选。本版是开展这些研究前的随机路由基线，没有子任务分类器、技能演化或权重训练。实验结果也不能按两个模型的独立成功率线性加权：一次动作会改变后续模型面对的物理状态。

[uni-robot-agent](https://openrua.ai/uni-robot-agent#results) 的 Agent–tool pipelining 图说明模型请求与工具执行的时间关系，图中数值为示意。本版时间线使用实际调用与阶段记录；没有为了获得更短图形而改变当前顺序控制逻辑，也不将它标为完整 uni-robot-agent 复现。

## 配置

1. 打开「控制台 → Agent」中的 Harness 或模型配置。
2. 工作台路径：Harness 选「工作台视觉闭环」，运行模式选「受限动作决策」。模型协议选任意直接 API 协议；启用 Router 后，实际连接使用各目标自己的协议和参数。
3. uni 路径：Harness 选「uni-robot-agent」，运行模式选「自主工具编排」。Codex 规划器可将 **Responses API** 的 GPT 目标与 **Chat Completions** 的 Qwen、Kimi、DeepSeek 目标混合；网关会把 Responses 请求转换为各目标的原生 Chat Completions 请求，再把结果还原为 Responses 流。Claude Messages 目标必须单独成池，不能与上述两类混用。
4. 在「概率 Router」勾选「启用 Router」，使用 Qwen 80 / Astra 20 预设或添加目标。每个目标独立填写协议、API 地址与模型 ID；地址应指向该服务的 OpenAI 兼容根地址（通常以 `/v1` 结尾）。
5. 模型名称和权重直接编辑。预设显示名不证明服务提供该 ID。工作台路径支持 Responses、Chat Completions、Claude Messages；uni 的 Codex 路径支持 Responses 与 Chat Completions 混合池。仅传观察、机器人状态、任务与公开历史。
6. 展开各目标的「高级参数」配置原生推理等级、输出预算、超时和可选单价。推理等级留空使用服务默认。连续轮数、工具交互次数、环境预算和停止操作仍沿用主配置。
7. 「抽样与计费」中的 Router 种子与场景布局种子独立。留空时每次实验生成一个并记录；相同种子、目标顺序、权重及请求序列可重复抽样选择，不能保证模型或物理轨迹完全相同。

游客的配置与凭据写入各自隔离工作区的私有配置文件（权限 0600），休眠或工作区进程重启后保留；维护人员现有服务的凭据仍仅存内存，服务重启后需重新填写。密钥不写入实验日志或前端存储。关闭对话框再打开可继续编辑。目标 ID、协议及地址未变化时，空密钥保留已有凭据；换地址或移除目标后不复用密钥。

CLI 与 HTTP harness 可能在内部进行多次请求或重试。工作台路径直接约束 SDK 重试；uni 路径在规划器外再包一层 loopback 网关，并明确关闭 Codex / Claude 的隐藏重试，使每次上游 HTTP 尝试都可独立抽样和记账。网关只允许本机连接、每次会话随机令牌、固定的原生模型端点和目标池内的模型，不开放 shell、文件或任意上游代理。Chat Completions 目标当前不承接 `/responses/compact` 上下文压缩端点；任务上下文应保持在目标模型的窗口内。其他 Harness 启用 Router 会被拒绝，而不是把内部请求当成可靠抽样证据。

### Chat Completions 目标的厂商差异

网关按模型 ID 优先、服务域名兜底的顺序识别厂商，因此同一兼容服务托管的 Qwen、Kimi、DeepSeek 不会互相套用参数。模型名称建议使用服务商公开 ID，并在保存后先用一个最小请求验证。

| 目标 | 输出上限字段 | 思考控制 | 图片与工具 |
| --- | --- | --- | --- |
| GPT Responses | `max_output_tokens` | Responses `reasoning.effort` | Responses 原生透传 |
| Qwen | `max_completion_tokens` | 用户填写等级时发送 `enable_thinking` 与 `reasoning_effort`；`none` 关闭思考，留空使用服务默认 | PNG 无损转 WebP；标准 function 工具 |
| Kimi K3 | `max_completion_tokens` | 始终思考，`reasoning_effort` 映射为 `low` / `high` / `max` | 搜索使用标准 function，不声明 K2 的 `$web_search` |
| Kimi K2.x | `max_completion_tokens` | 使用 `thinking.type`；`kimi-k2.6` 可用 `reasoning=none` 关闭，`kimi-k2.7-code` 始终开启 | `kimi-k2.6` 的 `$web_search` 声明时自动关闭思考；K2.7-code 使用标准 function |
| DeepSeek | `max_tokens` | `thinking.type` 控制开关；启用时可附 `reasoning_effort` | Base64 图片上传到 Files，按图片哈希与会话凭据复用，关闭时尽力删除 |

Chat 上游返回 HTTP 2xx 但响应体或 SSE 中出现 `response.failed`、`error`、缺少 assistant 消息时，网关按失败处理并返回可诊断错误，不会生成一个空的成功结果。Chat 上游的失败不会自动改投另一个模型；需要恢复时由上层显式重试并重新抽样。

## 抽样、恢复与记录

- 抽样单位是一次实际模型请求，不是物理步数。工作台通常每个动作轮次一次生成请求；uni 则由规划器按需发起，一次工具交互前后可能产生多次请求，显式失败恢复也会产生额外请求。
- 每次生成新的独立随机数，没有五轮配额、强制比例或暗中改投另一个模型。SDK 隐藏重试保持关闭。一个逻辑模型请求只抽样一次；连接建立失败时可在同一目标、同一路由上恢复，网络恢复不会重新抽样或更换模型。
- 网关仅在尚未收到响应头、能够确认连接未建立时重试连接，最多 3 次。已收到响应头、已开始读取响应体或遇到 `RemoteProtocolError` 时绝不自动重放，避免重复执行或重复计费；此时由上层显式重试并重新抽样。不重复提交已经执行的机器人动作。
- 故障诊断请求属于辅助调用，计入总费用，但不计入主模型选择比例。诊断修改输出预算等参数时，只影响明确失败的目标配置，概率保持不变。
- 请求记录保存策略版本、实际种子、抽样序号、随机数、目标 ID、完整概率表、请求模型、服务实际返回模型、调用 ID、请求类型、轮次、错误、用量和价格快照。uni 网关记录还会保存协议、端点、上游 HTTP 状态、投递状态与 trace / decision ID。停止与失败的请求也保留。
- 场景、任务、观察与公开历史由同一个 Harness 管理；切换模型不会重置环境。环境评价机制保持原样，不宣称满足论文无特权输入协议。

## 查看比例、用量、费用与时间

运行中的逐轮记录和「实验结果与分析」详情均提供：

- Router 汇总：各目标配置概率、实际请求数与占比、成功返回／失败／取消数、输入输出 Tokens、耗时及费用。
- 自主任务活动：uni Router 启动时显示本机网关协议与已启用目标；逐请求开销仍进入同一条模型时间线。
- 模型—工具时间线：模型请求、工具调用、环境交互与 Harness 会话分别成行；并发记录会拆成子行，保持真实时间位置。可按轮次放大、点击时间块查看详情。
- 时间使用实测墙钟与请求计时。模型耗时包含网络和服务排队，不能解读为模型内部纯推理时间；CLI 会话总耗时不混作单次模型推理。
- 历史记录只展示已有时间证据。没有采集的工具阶段不补造，取消／服务中断的未结束段明确标记。

优先复用已接入的官方动态价格缓存。自定义／第三方服务可在目标中明确填写 USD / 百万 Tokens 报价与来源，实验保存逐请求快照，界面标注用户报价。单价、实际用量或缓存明细不足时保留未知或部分估算；不拿总 Tokens 乘一个混合单价，也不将缺失用量补零。API 估算不包含单独登记的算力、人工等其他费用，这些仍由现有成本账本管理。

## 验证与后续实验

自动验收使用真实 MuJoCo 物理、三路原生相机及两个本机 HTTP 模型接口夹具，验证抽样、持续执行、失败重试、密钥隔离、费用计算和时间线。夹具返回的动作、Token 数和单价均明确为测试数据，不是 Qwen/Astra 的真实任务表现或真实花费。

接入两个可用模型后，先分别验证视觉输入与结构化动作，再做相同任务、场景种子、Harness、观察条件及预算下的纯 Qwen、纯 Astra、80/20 三组实验；每组使用多个任务和独立 Router 种子。报告任务成功率、实际调用比例、成本完整性、总墙钟、失败与恢复。冻结技能和任务判据后再比较路由效果。

运行检查：

```bash
python -m unittest tests.test_probability_router tests.test_provider_gateway tests.test_agent_harness tests.test_robot_harness_runtime tests.test_round_training_costs tests.test_recovery tests.test_telemetry tests.test_costing
npm run test:ui
npm run build
```
