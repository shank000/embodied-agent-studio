# 本地 VLA 权重与动作适配

平台的本地策略侧车使用 `.venv-policy` 中的 LeRobot 0.6.1。权重目录由
`server/vla_models.py` 统一登记，下载脚本、策略侧车和工作台配置读取同一份目录，
避免“权重存在但界面找不到路径”或“基础权重被误当成任务策略”的情况。

## 目录

默认根目录：

```text
/opt/tieract-models/
  lerobot/                 LeRobot 检查点
  tokenizers/              PaliGemma、SmolVLM2、BART、Qwen2.5-VL 等 tokenizer
```

工作区会把该目录镜像到自己的数据卷；侧车按以下顺序解析：

1. `TIERACT_MODEL_ROOT`
2. `/opt/tieract-models`
3. `EMBODI_DATA_ROOT/models`

## 动作适配口径

| Profile | 当前机器人 | 输入/输出 | 状态 |
| --- | --- | --- | --- |
| `x5_joint14` | 双 ARX X5 | 左 7 + 右 7，绝对关节弧度，夹爪 0–1 | 可运行 |
| `so101_joint6_deg` | SO-101 | 6D 角度动作，侧车转为 MuJoCo 弧度 | 可运行 |
| `so101_norm6` | SO-101 | SmolVLA 现有 [-100,100] 关节标定 | 可运行 |
| `libero_delta7` | LIBERO Panda | 7D delta end-effector | 需 OSC/IK 适配，不能伪装成关节块 |
| `generic_base` | 通用 | 32D 基础动作 | 仅权重，需本体映射或微调 |
| `generic26/32/55/xvla20` | 其他本体 | 检查点原生动作 | 仅登记，未声明即插即用 |

侧车在动作维数、机器人或相机不匹配时明确拒绝，不截断关节向量，也不把
LIBERO/基础权重标记为 RoboDojo 或 X5 策略。

已验证的两条真实链路：

- 双 X5：社区 RoboDojo π0.5 加载成功，单次 `/predict` 约 0.9–1.2 秒。
- SO-101：RoboColosseum π0.5 加载约 130 秒，单次 `/predict` 约 0.74 秒；
  侧车把模型角度动作转换为 MuJoCo 弧度，3 帧动作块已通过真实工作台执行。

π0.5 加载峰值常驻内存约 11 GiB。本地侧车应运行在有相应内存预算的后端；
4 GiB 的隔离访客工作区不适合直接把 9 GiB 权重全部加载到进程内。

## π 系列

| ID | 来源 | 路径 | 说明 |
| --- | --- | --- | --- |
| `robodojo-pi05-community` | `Myungkyu/pi05_robodojo_vanilla_b128_60k` | `/opt/tieract-models/lerobot/pi05_robodojo_step45000/checkpoints/step-45000` | 14D 双 X5 社区基线；非官方私有 checkpoint |
| `so101-stack-bowls-pi05` | `RoboColosseum/so101-stack-bowls-pi0.5` | `/opt/tieract-models/lerobot/so101_stack_bowls_pi05/checkpoints/040000/pretrained_model` | SO-101 任务微调，角度到弧度 |
| `pi05-base` | `lerobot/pi05_base` | `/opt/tieract-models/lerobot/pi05_base` | 32D 通用基础 |
| `pi05-libero-base` | `lerobot/pi05_libero_base` | `/opt/tieract-models/lerobot/pi05_libero_base` | LIBERO 8→7D |
| `pi05-libero` | `lerobot/pi05-libero` | `/opt/tieract-models/lerobot/pi05-libero` | LIBERO 微调 |
| `pi05-droid` | `lerobot/pi05_droid` | `/opt/tieract-models/lerobot/pi05_droid` | DROID 32D |
| `pi05-robocasa` | `lerobot/pi05_robocasa` | `/opt/tieract-models/lerobot/pi05_robocasa` | RoboCasa 12D 原生命令 |
| `pi0-base` | `lerobot/pi0_base` | `/opt/tieract-models/lerobot/pi0_base` | 32D 通用基础 |
| `pi0-libero-base` | `lerobot/pi0_libero_base` | `/opt/tieract-models/lerobot/pi0_libero_base` | LIBERO 8→7D |
| `pi0fast-base` | `lerobot/pi0fast-base` | `/opt/tieract-models/lerobot/pi0fast_base` | 32D 通用基础 |
| `pi0fast-libero` | `lerobot/pi0fast-libero` | `/opt/tieract-models/lerobot/pi0fast_libero` | LIBERO 7D |

## 其他 VLA

| ID | 来源 | 路径 | 说明 |
| --- | --- | --- | --- |
| `smolvla-base` | `lerobot/smolvla_base` | `/opt/tieract-models/lerobot/smolvla_base` | SO-101 6D，可运行 |
| `smolvla-libero` | `lerobot/smolvla_libero` | `/opt/tieract-models/lerobot/smolvla_libero` | LIBERO 7D |
| `so101-stack-bowls-molmoact2` | `RoboColosseum/so101-stack-bowls-molmoact2` | `/opt/tieract-models/lerobot/so101_stack_bowls_molmoact2/checkpoints/040000/pretrained_model` | SO-101 6D 实验性 |
| `so101-stack-bowls-groot` | `RoboColosseum/so101-stack-bowls-gr00t-n1.7` | `/opt/tieract-models/lerobot/so101_stack_bowls_groot_n17/checkpoints/040000/pretrained_model` | 依赖 GR00T 资产 |
| `wall-oss-05` | `lerobot/wall-oss-0.5` | `/opt/tieract-models/lerobot/wall_oss_05` | 26D，需匹配本体 |
| `xvla-base` | `lerobot/xvla-base` | `/opt/tieract-models/lerobot/xvla_base` | 20D 多本体基础 |
| `xvla-libero` | `lerobot/xvla-libero` | `/opt/tieract-models/lerobot/xvla_libero` | LIBERO 20D |
| `molmoact2-libero` | `lerobot/MolmoAct2-LIBERO-LeRobot` | `/opt/tieract-models/lerobot/molmoact2_libero` | LIBERO 7D |
| `vla-jepa-libero` | `lerobot/VLA-JEPA-LIBERO` | `/opt/tieract-models/lerobot/vla_jepa_libero` | LIBERO 7D |
| `eo1-base` | `lerobot/eo1-base` | `/opt/tieract-models/lerobot/eo1_base` | 32D；检查点配置含尚未迁移的 `use_language_recipe`/processor 字段 |
| `lingbot-vla-v2-base` | `lerobot/lingbot_vla_v2_base` | `/opt/tieract-models/lerobot/lingbot_vla_v2_base` | 55D 槽位动作 |

## WALL-OSS / LingBot 插件侧车

`wall_oss_05` 和 `lingbot_vla_v2` 由独立的 LeRobot 0.7.0 环境加载，避免升级
现有 π0.5/SmolVLA 所使用的 0.6.1 环境：

```text
.venv-policy        LeRobot 0.6.1，π0.5 / SmolVLA，端口 8010
.venv-policy-v07    LeRobot 0.7.0，WALL-OSS / LingBot，端口 8011
```

安装 0.7.0 环境：

```bash
python -m venv .venv-policy-v07
.venv-policy-v07/bin/pip install -r requirements-policy-v07.txt
```

WALL-OSS 的本地 processor 和 tokenizer 使用检查点内资源；LingBot 除检查点自带的
`tokenizer/` 与 `chat_template_tokenizer/` 外，还需要
`/opt/tieract-models/tokenizers/qwen3-vl-4b-instruct` 提供 Qwen3-VL 的
`config.json`、tokenizer 和 image processor。侧车会在加载时自动重定向这些路径。

这两个 26D/55D 基础检查点仍需要对应本体的槽位映射或微调；当前 TierAct 的
X5/SO-101 机器人不会被错误地当作 26D/55D 本体。

## 下载与检查

```bash
.venv-policy/bin/python tools/download_vla_weights.py --list
.venv-policy/bin/python tools/download_vla_weights.py --group core
.venv-policy/bin/python tools/download_vla_weights.py --group pi
.venv-policy/bin/python tools/download_vla_weights.py --group vla
.venv-policy/bin/python tools/download_vla_weights.py --all
.venv-policy/bin/python tools/download_vla_weights.py --check --json
.venv-policy/bin/python tools/validate_vla_weights.py --json --strict
.venv-policy/bin/python tools/validate_vla_weights.py --json --deep --models wall-oss-05
```

脚本只下载登记过的公开仓库，并按检查点写入 `.tieract-model.json`（仓库
revision、路径、profile、字节数）。已存在且 `config.json`/`model.safetensors`
完整的模型不会重复下载。

## 边界

- `RoboDojo-Benchmark/RoboDojo` 返回 HTTP 401，官方私有 actor/checkpoint 不能
  用社区权重替代；平台继续把社区 π0.5 标记为 community baseline。
- 平台已接入官方 `uni_robot_agent.actor.v3`、`HybridTools`、`ActorRunner` 与
  `ChunkReviewer`。RoboDojo 的 Hybrid binding 为 `robodojo_x5_joint`；本地
  actor 后端通过 `server/uni_actor_runtime.py` 调用 `.venv-policy` 中的
  LeRobot π0.5 侧车，外部 actor.v3 服务也可直接配置。
- 本地 actor 检查点身份由 checkpoint `SHA256SUMS` 生成；这证明的是本地权重
  身份，不是官方 checkpoint 认证。Reviewer 使用 Responses 兼容模型或 Router
  网关；没有独立 API 密钥时明确禁用。
- `lerobot/pi05_base`、`pi0_base`、`pi0fast-base` 是 32D 基础权重，不是
  RoboDojo/X5 微调模型。
- LIBERO 检查点的 7D delta EEF 需要 LIBERO OSC/IK 动作适配器；在完成前，
  平台只登记权重并明确拒绝直接执行。
- 官方 actor.v3 / Hybrid 执行层已经接入；仍缺 official `RoboDojo-Benchmark/
  RoboDojo` checkpoint 和官方 OpenPI/JAX 权重 SHA。当前 actor 的 runtime 明确为
  `lerobot_http`，不能声称是官方 actor checkpoint。

## 前端路径

工作台“配置策略模型”的模型输入框会从 `/api/policy/config` 返回的同一个
catalog 生成已安装路径候选。选择 `π0.5 / 本地 LeRobot` 后，可直接选择
X5 社区基线或 SO-101 任务检查点；未安装的模型仍可手动输入 repo id，由侧车
首次加载时下载。
