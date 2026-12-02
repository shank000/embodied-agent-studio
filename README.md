<p align="center">
  <img src="public/brand/tieract.svg" width="72" height="72" alt="TierAct">
</p>
<h1 align="center">TierAct · 具身智能仿真平台</h1>
<p align="center">从机器人观测与控制，到智能体工作流和可复现评测。</p>
<p align="center">
  <a href="docs/INSTALL.md">安装</a> ·
  <a href="docs/manual/FIRST_TASK.md">运行第一个任务</a> ·
  <a href="docs/REMOTE_SERVER.md">部署工作区</a> ·
  <a href="CONTRIBUTING.md">贡献</a>
</p>

TierAct 把具身智能实验放进一个浏览器工作区。先在仿真中观察机器人如何行动，再保存模型、策略与任务配置，用对齐的初态、种子和预算比较方法。

![TierAct 仿真工作台中 Franka Panda 与桌面抓取场景](docs/images/tieract-workbench.webp)

*仿真工作台 · Franka Panda 的 MuJoCo 场景，配有前方、侧方与腕部三路相机。*

## 从仿真到实验

- **配置模型与路由。** 在「模型 API」维护服务商与模型，测试连接，为工作台和测评方法选用同一份配置。模型请求级路由选择候选模型。子任务级路由可以在执行边界衔接 Agent、VLA 与 Hybrid。
- **用同一组条件比较方法。** 冻结方法、任务、种子与预算，预检后启动测评。先核对批次可比性，再查看方法 × 任务结果、耗时和 Token 用量。
- **沿着证据回看。** 从子任务的环境验收结果追溯到模型调用、工具回执和可用视角的录像。已配置隔离运行器的 Linux 工作区也可采集 MuJoCo SO-101 样本、冻结数据集，并验证 LeRobot 读取与 SmolVLA 单步训练。

## 装配 Robot Harness

从内置模板开始，在画布上连接观测、规划、动作适配、仿真执行与反馈。逐个查看模块的输入、输出和参数，再按目标环境与运行器检查工作流。

![TierAct 智能体工作流中闭环末端定位模板的模块及配置](docs/images/tieract-harness.webp)

*智能体工作流 · 在装配画布查看「闭环末端定位」模板和末端位移规划参数。*

工作台可接入 MuJoCo、LIBERO、ManiSkill、RoboDojo 等仿真环境。环境安装、机器人资产、Harness 兼容性与验收范围按各自指南核对。 [仿真后端](docs/simulators.md) · [Harness 选择](docs/manual/HARNESS_CHOICES.md) · [验证记录](docs/QA_HARNESS.md)

## 快速开始

准备 **Python 3.13、Node.js 22.19.0 或以上受支持版本、Git 和可用的 OpenGL 环境**。

```sh
git clone https://github.com/shank000/embodied-agent-studio.git
cd embodied-agent-studio
```

先创建项目 Python 环境，安装依赖并下载 MuJoCo 机器人资源。 [安装指南](docs/INSTALL.md)

```sh
npm ci
npm run build
npm start
```

在浏览器打开 **http://127.0.0.1:8000**，加载一个 MuJoCo 任务。需要接入模型时，在「模型 API」测试并保存连接。 [第一个任务](docs/manual/FIRST_TASK.md) · [模型 API 指南](docs/manual/MODEL_APIS.md)

多人实验可以部署独立工作区，分别管理模型凭据、测评计划和运行记录。 [服务器部署](docs/REMOTE_SERVER.md)

## 研究与开发

- 冻结方法版本、制作测评计划和检查结果证据。 [训练与评测](docs/manual/TRAINING_EVALUATION.md) · [结果分析](docs/manual/RESULTS_HELP.md)
- 接入 Agent、VLA 和 WAM，设计策略复核与受控对照。 [组合策略](RSI_WORKBENCH.md) · [策略协议](POLICY_PROTOCOL.md) · [模型请求级 Router](docs/PROBABILITY_ROUTER.md)
- 安装可选运行时与资产。 [LIBERO](docs/libero.md) · [RoboDojo](docs/robodojo.md) · [BEHAVIOR / OmniGibson](docs/omnigibson.md) · [机器人模型来源](MODEL_SOURCES.md)
- 运行前端与后端回归，查看当前 GitHub Actions 反馈。 [贡献指南](CONTRIBUTING.md) · [平台回归](https://github.com/shank000/embodied-agent-studio/actions/workflows/platform-smoke.yml)

源码采用 [MIT 许可证](LICENSE)。机器人资产和模型权重遵循各自的上游许可。实验记录和 API 凭据由工作区独立管理。
