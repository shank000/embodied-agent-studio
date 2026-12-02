# Harness 与模型配置验收

[使用指南](USAGE.md#harness-与模型分别配置) · [安装指南](INSTALL.md)

## 2026-11-02 自主工具编排验收

使用方式见 [自主机器人 Harness](AUTONOMOUS_HARNESS.md)。保留默认动作决策模式；新增 Codex CLI、Claude Code 与 dsh 的原生持续会话。新增 MCP 依赖为官方 Python SDK `2.3.0`。

| 验收范围 | 实际结果 |
| --- | --- |
| 三套官方 CLI → 本地模型协议服务 → 机器人 MCP | 连续工具调用、新相机反馈、错误、停止与鉴权隔离通过；dsh 覆盖 Responses / Chat / Messages。 |
| 三套官方 CLI → 官方 MCP → MuJoCo / Panda | 真实相机、视觉 HTTP 工具、连续两次 IK / 物理动作与反馈通过。 |
| Codex → 配置的 HTTP VLA → MuJoCo | 一个两帧 actuator_targets 动作块执行，实际关节变化及反馈回传通过。 |
| 真实运动中停止 | 已提交动作停止，迟到工具不能继续执行；失败记录保留。 |
| 完成声明与环境事实 | 测试模型宣称完成，但未抬起红块，任务保持 unverified；没有放宽环境判据。 |
| 生命周期与工具单元验收 | 25 项通过，覆盖过期观察、未知/错误参数计数、交互和策略预算、会话超时、环境断线、终态竞争、取消、秘密脱敏、未知计时与配置兼容。 |
| 浏览器配置操作 | Codex 自主模式保存重开；Claude 工具配置、留空密钥保留；dsh/动作模式/自主模式切换；删除工具保存均通过。 |
| 浏览器连续执行 | 本地 Messages fixture + Claude Code，5 次工具交互、两次实际动作，墙钟约 4.43 秒、仿真约 1.76 秒，最终 unverified。 |
| UI 与构建 | 131 项 UI 回归通过；生产构建通过。 |

浏览器实验记录：`20261102T104656-47dcda4220`。测试服务与主程序共用本机时曾出现内存压力引发的渲染分配失败；通过已提供的“重新加载环境”恢复后完成上述执行检查。临时 8023/8024 服务验收后关闭，正式服务使用 8004。

全部模型响应由本机协议 fixture 提供，未调用付费模型。真实 CLI、机器人 MCP、MuJoCo 渲染及动作执行不是 mock；这些结果验证接口和生命周期，不证明真实模型的复合任务成功率，也未重复验收远程 Isaac/OmniGibson 等原生栈。

复现命令（使用项目虚拟环境；官方 CLI 需先 `npm ci`）：

```powershell
.venv/Scripts/python.exe -m unittest tests.test_autonomy tests.test_autonomy_tools -v
$env:EMBODIWORKS_AUTONOMY_CLI_TESTS='1'
$env:EMBODIWORKS_AUTONOMY_NATIVE_TESTS='1'
$env:RUN_DSH_RUNTIME_TESTS='1'
.venv/Scripts/python.exe -m unittest tests.test_autonomy_cli tests.test_autonomy_native tests.test_autonomy_dsh -v
npm run test:ui
npm run build
```

Linux 原生渲染验收已纳入现有 OSMesa CI 作业；本次本机验收不等于该 CI 已在 GitHub 运行。

## 2026-11-02 实际界面验收基线

验收环境为 Windows、MuJoCo 3.13.0、Franka Panda、桌面场景、布局种子 42。操作从浏览器界面完成，包括配置、保存、关闭后重开、切换、启动、停止和失败恢复。本节覆盖工作台视觉闭环、Codex CLI 与自定义 HTTP harness。

真实模型通过本机 Codex 登录调用 `gpt-6-astra`。其他 API 组合连接本机协议测试服务，使用合成动作和用量；测试服务通过真实 SDK 或 CLI 接收三路相机与状态，再由工作台执行 IK 和 MuJoCo 物理动作。协议测试不代表官方模型能力、账号授权或真实费用验证。

### 12 次界面试验

| 场景 | 次数 | 实际结果 |
| --- | ---: | --- |
| Codex 本机登录，1 秒抬高手臂 | 1 | 调用与动作执行完成；未满足持续保持判据，保留为未通过环境验收。 |
| 工作台 + Responses、Chat Completions、Claude Messages | 3 | 三种协议均保存、切换并执行动作；各请求包含预期模型名、三路图片和正确鉴权。 |
| Codex CLI + 独立 Responses 地址 | 1 | CLI 使用配置的模型地址完成结构化输出，再执行仿真动作。 |
| HTTP harness，由服务管理模型 | 1 | 独立 harness 地址与鉴权生效，模型标识传递正确。 |
| HTTP harness + 独立模型 API | 2 | 默认不发送模型密钥；显式授权后才转交。更换 harness 地址会取消授权。 |
| 无效 JSON 动作 | 1 | 保存原始解析错误，任务没有执行无效动作；界面说明自动诊断处于关闭状态。 |
| 故障暂停后更换 harness 与模型，再重试 | 1 | 保留原实验和第 1 轮，使用新配置恢复执行；失败、诊断及重试均保留，混合 harness 单独统计。诊断同样使用本机故障注入服务。 |
| 延迟响应期间停止 | 1 | 运行中配置锁定；停止后丢弃迟到输出，仿真时间与末端位置没有继续变化。 |
| Codex 本机登录，3 秒抬高手臂 | 1 | 完成末端沿世界 Z 轴抬高 2 cm，环境评价器确认成功；墙钟 24.32 秒，模型调用 20.90 秒。 |

这些检查没有改变环境的误差容限或持续保持要求。单轮结束、正常进程退出和任务成功是不同结果；测试没有把合成协议请求计作模型 benchmark 成绩。

### 已修复的公开行为

- 故障恢复时保存脱敏配置变更；运行状态使用实际模型与 harness，历史调用保持原样。分析根据主执行调用识别混合 harness，不将故障诊断模型当作主 harness。
- 无轮次时显示“共 0 轮”，不再显示“1–0”。
- 已结束调用显示“当前无进行中的推理请求”；从未调用时仍显示“暂无推理请求”。

该基线通过 116 项前端回归、42 项配置／鉴权／恢复／分析回归，以及另外执行的 18 项 Agent 回归；这些检查组可能覆盖相同模块，不应相加成独立案例总数。生产构建和差异检查通过。

## Claude Code 与 dsh 验收

新增接入使用官方 Claude Code **2.1.316** 和 DeepSeek Harness **0.2.1-rc.5**，Node.js 至少 **22.19.0**。测试分为两层：普通回归使用受控子进程检查取消、错误和日志边界；原生协议测试启动真正的官方 CLI，模型地址固定为本机 HTTP 服务，响应、图片和用量均为合成测试数据。

| 验收路径 | 检查内容 |
| --- | --- |
| Claude Code → 本机 Messages SSE | 模型 ID、独立 API Key、三张图片、effort 和输出上限传递正确；仅开放 CLI 的 `StructuredOutput` 机制，返回动作通过工作台 Schema。 |
| Claude Code → 不存在的模型 | 保留官方 CLI 返回的模型／访问错误；流式请求失败后 CLI 自身可转为非流式重试，但不改变模型。 |
| dsh → 本机 Responses、Chat Completions、Messages | 三种官方模型适配器均接收图片、模型、鉴权与推理配置；未向模型开放本机工具，各成功轮次只发出一次模型请求。 |
| dsh → 服务失败 | 保留真实错误；关闭隐式 SDK 重试，失败不会自动换模型或接口。 |
| 两个适配器的受控子进程回归 | 配置隔离、密钥不进入命令行／输出、无效 JSON 拒绝、超时／取消终止子进程、不支持组合提前拒绝、公开文本和实际返回用量归档。 |

Claude Code 的汇总用量与 `total_cost_usd`、`modelUsage` 保存为 CLI 报告值。CLI 可能内部调用多次，汇总输入不足以确定每个请求的长上下文价格档位，因此这些字段不构成逐请求官方单价精确复算或真实账单验证。

### 本轮 4 次实际界面试验

在 Windows / MuJoCo / Panda 中，通过页面选择 harness 和模型协议，保存后重新打开核对，再执行“末端抬高 2 cm”的单轮动作。四条路径均完成官方 CLI 调用、三图输入、鉴权、MuJoCo 动作及实验归档；模型端均是本机协议服务，没有收费模型调用。

| Harness 与协议 | 保存、重开及切换 | 单轮记录 | 环境验收 |
| --- | --- | --- | --- |
| Claude Code + Messages | 通过 | 完成，墙钟 2.00 秒 | 未通过，保持 0.070 秒 |
| dsh + Messages | 通过 | 完成，墙钟 3.08 秒 | 未通过，保持 0.068 秒 |
| dsh + Responses | 通过 | 完成，墙钟 2.48 秒 | 未通过，保持 0.098 秒 |
| dsh + Chat Completions | 通过 | 完成，墙钟 2.54 秒 | 未通过，保持 0.108 秒 |

测试动作时长为 1 秒；末端进入位置容差后，持续保持不足环境要求的 0.3 秒，所以四条记录均保留 `round_complete` 与 `success=false`。这验证了完整接入链路和独立判据，没有把协议通过或单轮结束记成模型任务成功率。

### 本轮发布回归结果

| 检查 | 结果 |
| --- | --- |
| Windows 全量 Python 回归 | 79 个模块，发现 672 项；598 项通过、74 项按原有条件跳过，0 失败、0 错误。 |
| 官方 CLI 本机协议测试 | Claude Code 2 项、dsh 三协议合并检查 1 项通过，已计入上述 Python 总数。 |
| 前端状态回归 | 123 / 123 通过，包含 HTTP harness 未完成草稿不阻碍切换并保存 CLI 配置。 |
| 跨平台启动器回归 | 5 / 5 通过。 |
| 生产构建与依赖审计 | 构建通过，`npm audit` 报告 0 项漏洞。 |

Python 验收按模块串行启动独立解释器，使用原测试断言和跳过条件，耗时约 7 分 46 秒。OmniGibson 就绪状态夹具已独立控制操作系统条件，新增 macOS 不支持路径检查，修订后的 11 项模块已单独复验并替换原计数，没有重复相加。74 项跳过主要涉及可选仿真 SDK、许可资产和上游原生实验环境；它们不计为通过。

### 真实 CLI 协议检查

完成 `npm ci` 后，Windows PowerShell：

```powershell
$env:EMBODIWORKS_CLAUDE_NATIVE_TESTS = '1'
$env:RUN_DSH_RUNTIME_TESTS = '1'
node tools/python.mjs -m unittest tests.test_claude_code_native tests.test_dsh_harness.DshOfficialRuntimeTests -v
Remove-Item Env:EMBODIWORKS_CLAUDE_NATIVE_TESTS, Env:RUN_DSH_RUNTIME_TESTS
```

Linux / macOS：

```sh
EMBODIWORKS_CLAUDE_NATIVE_TESTS=1 RUN_DSH_RUNTIME_TESTS=1 node tools/python.mjs -m unittest tests.test_claude_code_native tests.test_dsh_harness.DshOfficialRuntimeTests -v
```

这组测试不需要 API Key、订阅登录或 GPU，也不访问收费模型；测试服务仅监听 `127.0.0.1`。跨平台 CI 单独启用这些检查，真实供应商账号、视觉任务语义和机器人任务成功率仍以各自实验记录为准。

## 可复用检查方法

```sh
npm run test:ui
npm run test:launcher
npm run build
node tools/python.mjs -m unittest tests.test_agent_harness tests.test_harness_accounting tests.test_harness_analysis tests.test_claude_code_harness tests.test_dsh_harness tests.test_recovery tests.test_recovery_provider_operations tests.test_analysis_simulators -v
```

每个新增 harness 至少检查：合法模型协议、保存后重开、不支持组合的错误、两份密钥的目标与脱敏、实际执行身份、取消与超时、失败恢复、公开输出与用量记录。CLI 测试应区分真实 CLI + 本机协议服务、受控子进程夹具与真实模型账号，分别报告证据。

## 验证范围

本页不声明所有模型、任务或仿真后端已完整通过。远程供应商 API 的真实账号调用、完整任务成功率、长期连续运行、RoboDojo／BEHAVIOR 等独立原生 SDK 验收需要各自的运行环境、凭据与实验记录。具体环境状态见[多后端指南](simulators.md)和[环境完整性记录](ENVIRONMENT_INTEGRITY.md)。

原始测试记录保留在操作者本机，发布版本只包含这份验收摘要和回归代码；不发布认证文件、模型密钥、原始推理转录或个人目录。
