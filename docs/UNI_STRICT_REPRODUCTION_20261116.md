# uni-robot-agent 前三项复现修正

本次范围：模型上下文、Direct/Hybrid 冻结配方、原生会话终止和 CLI 提示契约。未改动每项实验的种子、时限、工具次数、仿真步数预算；不扩展到环境或其他 benchmark 等价性。

## 1. 全路径上下文边界

uni 自主模式的 Codex 登录、OpenAI Responses、Chat Completions、Anthropic Messages 和 Router 均经过同一个逐请求网关。工作台动作模式及其他 Harness 保持原入口。

直接采用 Open-RUA/uni-robot-agent 的 `SlidingWindowPolicy` v4，固定提交 `d5e8085cebc05e59aaf9e237e24c7a59b1a59708`。`server/uni_context_vendor` 保留 MIT 许可和逐文件校验清单，仅替换 Python 导入命名空间。策略包括独立的旧工具图像批量淘汰、完整交互块裁剪、近期块/观察保留、首尾用户输入和系统信息保护、受保护内容超限拒绝、压缩请求保留文字历史。

所有窗口选项通过 `AgentConfig.uni_context` 保留在新方法版本和运行设置中；输入上限/目标可在界面中设置。默认值为平台的可配置窗口参数，并非声称来自论文的实验预算。token 计数使用官方的保守估算，不是账单 tokenizer。

`previous_response_id` 隐式历史在发送前拒绝，遵循官方策略的限制，绝不绕过裁剪或假装恢复服务器持有的历史。Codex 禁用 WebSocket 增量续接和请求压缩，真实 CLI 测试确认多轮 HTTP 请求包含显式历史。官方 CLI 仍保留自己的本地历史和原生压缩行为，这与官方网关的选择边界相同。

官方 Claude Code 当前仅支持 `identity`。平台对 Messages 使用独立的 `messages_projection_v1`：以原工具 ID 映射完整调用块，选取后恢复原生字段，保留签名思考块、错误标记和用户图像。这是有测试覆盖的协议适配扩展，不称为官方原生 Messages SlidingWindow。上下文日志记录策略版本、选项、保留/移除项和适配类型。

Codex 登录仍由官方 CLI 读取和刷新凭据。网关不读 `auth.json`；独立临时请求头验证本次会话，登录凭据仅转发到固定官方目标，不跟随重定向，不使用用户配置的任意 URL。三种真实 CLI 路径的验收使用本地模拟模型服务，无付费模型请求。

## 2. 配方区分

方法卡片及详情根据冻结配置计算标签，不根据用户命名猜测。`autonomy_actor_enabled=false` 为 Direct，启用为 Hybrid；Router、额外动作策略、附加工具单独标记扩展。启用 actor 只表示可用，不表示某次轨迹实际调用过。

配置面板显式选择 Direct / Hybrid。选择 Direct 时关闭 actor 并清除附加动作策略。已有方法不就地修改；从原“纯qwen3.8”派生“纯qwen3.8 · Direct”，保留模型服务、推理参数、实验预算以及相同端点的凭据绑定，原计划和历史配方继续可追溯。

## 3. 终止与提示契约

uni 模式在 `AgentController.start` 就固定 `evaluator_stop=False`，先于运行记录和首个 `run_limits` 命令。`run_autonomous` 保留相同防护。评价器的非原生成功/失败判定不提前终止仍在运行的 Agent；原生 terminated/truncated、用户停止和实验预算限制继续有效。最终成功仍以环境证据验收。

CLI 适配器在启动前检查 `tool_names`、`system_prompt` 契约，按 Router 的实际协议选择检查对象。Codex 与官方适配器一样，通过 `model_instructions_file` 提供机器人系统提示，用户轮次只包含任务；不再把系统提示混入用户文本。旧适配器缺少参数时直接报错，不静默丢弃提示。

所有 uni 路径采用网关逐请求用量；CLI 汇总不重复计入请求统计或费用。真正部署的私有源码单独合并、测试和校验，不以共享目录测试代替部署核验。

## 验证记录

- 154 项相关后端检查通过（172 项集合中 18 项需额外原生环境的测试按原设置跳过）。
- 76 项相关前端检查通过。
- 私有代码合并树：51 项通过，21 项按原设置跳过；其中真实 Codex 登录、OpenAI、Claude CLI 均完成 5 次模型请求和 4 次工具调用，使用本地模拟上游，无付费模型请求。
- 策略源码校验、图像批次、超限完整块、工具配对、Messages 签名字段、隐式历史拒绝、压缩请求、角色传递、终止条件和原配置不变均有针对性覆盖。
- 另发现旧 `tests.test_autonomy` 的 6 项既有失败：空 Harness 默认配置与测试假设不一致；共享基线未修改时同样复现，本次相关检查集不将它们算作通过。

上述证明的是所列实现契约与集成行为，不等同于重新完成论文全量实验。
