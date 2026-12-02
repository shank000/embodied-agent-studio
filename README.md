<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="public/brand/embodiworks-logo-dark.svg">
    <img src="public/brand/embodiworks-logo.svg" alt="EmbodiWorks" width="390">
  </picture>
</p>
<p align="center"><strong>具身工坊 · 从观察到动作，从策略到实验。</strong></p>
<p align="center">An open simulation workbench for embodied agents, policies, and reproducible experiments.</p>
<p align="center">
  <a href="docs/INSTALL.md">安装运行</a> ·
  <a href="docs/USAGE.md">使用指南</a> ·
  <a href="RSI_WORKBENCH.md">组合策略与评测</a> ·
  <a href="CONTRIBUTING.md">参与贡献</a>
</p>

![EmbodiWorks 机械臂仿真工作台](docs/images/workbench.jpg)

**在同一个工作台里，连接模型、执行动作、比较策略。**
TierAct（原 EmbodiWorks）将机器人操作、家庭文字与视觉任务以及实验记录放进浏览器。模型提出环境支持的动作，控制链路负责执行，独立环境评价器确认任务结果。

## 可以做什么

| 能力 | 工作方式 |
| --- | --- |
| 多后端任务 | MuJoCo、Genesis、ManiSkill、LIBERO、ALFWorld 文字／三维视觉、AI2-THOR、RoboCasa365；Isaac 运行栈与各环境验收状态见[多后端指南](docs/simulators.md)。 |
| RoboDojo | 已接入交互仿真适配器（双 ARX X5、三路原生相机）及独立官方基准；原生验收待 Linux GPU / Isaac Sim 5.1 环境，见[接入与验收指南](docs/robodojo.md)。 |
| BEHAVIOR / OmniGibson | 已接入 R1Pro 整机控制、RGB/深度与 BDDL/Q 评价，以及官方评估器计划、运行和结果归档；原生 SDK 验收待独立 RTX 主机与许可资产，见[部署与验收](docs/omnigibson.md)。 |
| 机器人操作 | MuJoCo 支持 Panda、SO-101、RM65 + GaiaHand、双／三 Panda 和七类场景；其他后端提供各自官方机器人与任务。 |
| 模型 API | 在工作区维护模型和服务商目录，测试连接、查询能力，并从工作台和测评方法选择已配置的模型。模型密钥由用户在各自工作区绑定。 |
| 智能体工作流 | 在装配画布组合观测、规划与执行模块，从 Robot Harness 库创建模板。工作台闭环和各 CLI Harness 的可用性取决于所选环境、运行器和模型。[配置与验收](docs/QA_HARNESS.md) |
| 组合决策 | 主 Agent、决策器和动作策略分别配置；支持单决策、级联复核与加权投票。 |
| 路由决策 | 模型请求级 Router 按配置选择模型。子任务路由独立保存策略和候选绑定，按执行边界衔接 Agent、VLA 与 Hybrid。正式对照须通过同初态与控制权交接预检。 |
| 训练与评测 | 冻结方法和执行条件，预检后启动测评。按环境原生验收比较成功率、Token 和耗时，结果保留逐轮证据。 |
| 仿真采集与训练 | 在配置了隔离运行器的 Linux 工作区，针对 MuJoCo SO-101 采集并冻结开发数据，验证 LeRobot 读取和 SmolVLA 单步训练。其他训练器以各自的实际验收为准。[安装说明](docs/INSTALL.md#可选仿真采集与-smolvla-训练) |
| 程序策略演化 | [HarnessPAI](docs/HARNESSPAI.md) 官方调度、失败反馈、程序改写与分离种子验收；MuJoCo / Panda 本地适配，冻结模型权重，保存经验和视频。 |
| 结果可追溯 | 可选轨迹视频、完整逐轮输入输出与阶段耗时、恢复记录、费用归因，以及动作前后观察和原生奖励的训练数据导出。 |

## 快速开始

需要 **Python 3.13、Node.js 22.19.0+、Git 和可用的 OpenGL 环境**。首次使用请按[安装指南](docs/INSTALL.md)创建 Python 环境、安装依赖并下载机器人资源。

```sh
git clone https://github.com/shank000/embodied-agent-studio.git
cd embodied-agent-studio
# 完成安装指南中的 Python 环境与机器人资源准备后：
npm ci
npm run build
npm start
```

浏览器打开 **http://127.0.0.1:8000**。在启动终端按 **Ctrl+C** 关闭服务。开发前端另运行 `npm run dev`。

以下平台表记录 **MuJoCo 主后端** 的验证范围；各可选 SDK 的独立环境与验证边界见[多后端指南](docs/simulators.md)。

| 系统 | 当前验证范围 |
| --- | --- |
| Windows | 已验证工作台、真实模型、原生渲染与实验流程。 |
| Linux | 已验证 Ubuntu 无头 OSMesa 渲染与服务控制；WSL2 + WSLg 验证了真实模型和三路相机。 |
| macOS | 安装、构建、启动器与真实模型运动通过 CI；CGL 图形界面仍待 Mac 真机验收，策略暂用 CPU。 |

三种系统共用源码与 `npm start`。CI 检查三平台的安装、构建与模型运动，另在 Linux 验证原生离屏渲染；完整验证范围见[安装说明](docs/INSTALL.md)。

左侧“仿真环境”选择后端，再加载对应任务。ALFWorld 分为文字与三维视觉两个入口；要看对应官方家庭任务的 Unity 画面，选择“ALFWorld · 视觉”，按[家庭环境指南](docs/household-environments.md)准备独立 SDK 与资产。Windows 通过 WSL 运行家庭环境，Unity 使用独立 Xvfb 后台显示。任务和机器人不会跨引擎自动转换；[安装条件与实际验收范围](docs/simulators.md)分别说明。

## 看见实验过程

![策略组合与版本评测](docs/images/research.jpg)
*组合主 Agent、决策器与策略，保存方法版本，在冻结协议下比较。*

![实验结果与分析](docs/images/experiments.jpg)
*从一条记录回看视频、逐轮输出、调用耗时和用量。*

## 文档与参与

- [安装与平台说明](docs/INSTALL.md) · [完整使用指南](docs/USAGE.md)
- [远程 GPU、前后端分离和独立工作区](docs/REMOTE_SERVER.md)
- [Harness／模型配置与验收记录](docs/QA_HARNESS.md)：区分真实模型试验、官方 CLI 本机协议验证与待验收范围。
- [多后端指南](docs/simulators.md) · [家庭环境](docs/household-environments.md) · [LIBERO](docs/libero.md) · [ManiSkill](docs/maniskill.md) · [Isaac](docs/isaac.md)
- [RoboCasa365 厨房任务](docs/robocasa365.md) · [RoboDojo 基准评测](docs/robodojo.md) · [BEHAVIOR / OmniGibson](docs/omnigibson.md)
- [组合方法、评测与自定义 Agent](RSI_WORKBENCH.md) · [VLA / WAM 策略协议](POLICY_PROTOCOL.md)
- [逐轮记录、成本归因、训练数据与 IDE 接入方案](docs/EXPERIMENTS_AND_TRAINING.md)
- [机器人模型来源](MODEL_SOURCES.md) · [贡献指南](CONTRIBUTING.md)

欢迎提交新模型适配、场景、策略接口与可复现的问题报告。当前平台用于仿真研究；RSI 模块提供版本与评测机制，尚未自动生成子代或训练权重。GaiaHand 使用公开的 **15 关节版本**，并非 Gaia Hand 20。

源码采用 [MIT License](LICENSE)。机器人资产与模型权重遵循各自上游许可；凭据、个人实验记录和权重不随源码发布。
