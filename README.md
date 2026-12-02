<p align="center">
  <img src="public/brand/tieract.svg" width="72" height="72" alt="TierAct">
</p>
<h1 align="center">TierAct · 具身智能仿真平台</h1>
<p align="center">在浏览器里装配机器人智能体、执行仿真任务，并用可追溯的证据比较方法。</p>
<p align="center">
  <a href="docs/INSTALL.md">安装</a> ·
  <a href="docs/manual/FIRST_TASK.md">运行第一个任务</a> ·
  <a href="docs/REMOTE_SERVER.md">部署工作区</a> ·
  <a href="CONTRIBUTING.md">贡献</a>
</p>

TierAct 面向具身智能研究，将仿真控制、Robot Harness、模型路由、测评和仿真数据采集放在同一工作区。可以从单个机器人任务开始，也可以冻结多方法测评计划，在对齐的任务、初态、种子与预算下比较。

## 平台功能

| 板块 | 可以做什么 |
| --- | --- |
| 仿真工作台 | 选择机器人、场景和相机，查看实时观测，执行动作并用环境原生条件验收。 |
| 模型 API | 维护工作区的服务商与模型目录，测试连通性、查询能力，为工作台、路由和测评方法选择模型。 |
| 智能体工作流 | 通过装配画布组合观测、规划和执行模块，从 Robot Harness 库选模板或创建自定义工作流。 |
| 路由决策 | 在模型请求级配置候选模型与选路策略。子任务级路由独立保存策略及 Agent、VLA、Hybrid 候选绑定，正式对照前验证控制权交接。 |
| 训练与评测 | 冻结方法、任务、种子与预算，执行预检与环境验收，保留每个子任务的轨迹、模型用量和运行记录。 |
| 结果分析 | 核对批次可比性，用方法 × 任务矩阵比较结果，查看耗时、Token、逐轮工具回执和可用视角的录像。 |
| 仿真数据与训练 | 在具备隔离运行器的 Linux 工作区里采集 MuJoCo SO-101 开发样本，构建冻结数据集并验证 LeRobot 读取和 SmolVLA 单步训练。 |

工作台可接入 MuJoCo、LIBERO、ManiSkill、RoboDojo 等仿真环境。环境安装、机器人资产、Harness 兼容性与验收范围按各自指南核对。 [仿真后端](docs/simulators.md) · [Harness 选择](docs/manual/HARNESS_CHOICES.md) · [验证记录](docs/QA_HARNESS.md)

## 快速开始

准备 **Python 3.13、Node.js 22.19.0 或以上受支持版本、Git 和可用的 OpenGL 环境**。

```sh
git clone https://github.com/shank000/embodied-agent-studio.git
cd embodied-agent-studio
```

按安装指南创建项目 Python 环境并下载 MuJoCo 机器人资源。 [安装指南](docs/INSTALL.md)

```sh
npm ci
npm run build
npm start
```

浏览器打开 **http://127.0.0.1:8000**。可以先运行本地 MuJoCo 任务，再在「模型 API」配置自己的模型连接。 [第一个任务](docs/manual/FIRST_TASK.md) · [模型 API 指南](docs/manual/MODEL_APIS.md)

多用户研究环境可以部署独立工作区，将模型凭据、测评计划和运行记录按工作区保存。 [服务器部署](docs/REMOTE_SERVER.md)

## 研究与开发

- 冻结方法版本、制作测评计划和检查结果证据。 [训练与评测](docs/manual/TRAINING_EVALUATION.md) · [结果分析](docs/manual/RESULTS_HELP.md)
- 接入 Agent、VLA 和 WAM，设计策略复核与受控对照。 [组合策略](RSI_WORKBENCH.md) · [策略协议](POLICY_PROTOCOL.md) · [模型请求级 Router](docs/PROBABILITY_ROUTER.md)
- 安装可选运行时与资产。 [LIBERO](docs/libero.md) · [RoboDojo](docs/robodojo.md) · [BEHAVIOR / OmniGibson](docs/omnigibson.md) · [机器人模型来源](MODEL_SOURCES.md)
- 运行前端与后端回归，查看当前 GitHub Actions 反馈。 [贡献指南](CONTRIBUTING.md) · [平台回归](https://github.com/shank000/embodied-agent-studio/actions/workflows/platform-smoke.yml)

源码采用 [MIT 许可证](LICENSE)。机器人资产和模型权重遵循各自的上游许可。实验记录和 API 凭据由工作区独立管理。
