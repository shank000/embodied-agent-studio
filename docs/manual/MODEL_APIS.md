# 申请与配置模型 API

先确定服务商，再获取该服务的 **Key、Base URL 与模型 ID**。本页提供官方申请入口与平台字段示例。以下官方入口核对于 **2026-11-08**，模型权限、地域和计费以服务商账号中的实际信息为准。

## 官方入口

| 服务 | 获取 Key | 官方配置文档 | 平台协议 |
| --- | --- | --- | --- |
| 阿里云百炼 / Qwen | [北京地域 Key 管理](https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key)；其他地域从控制台切换 | [获取 Key](https://help.aliyun.com/zh/model-studio/get-api-key)、[兼容接口](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope) | Chat Completions / 兼容 / 路由服务 |
| OpenAI | [API Key 管理](https://platform.openai.com/api-keys) | [官方快速开始](https://developers.openai.com/api/docs/quickstart) | Responses API / OpenAI / 路由服务 |
| DeepSeek | [API Key 管理](https://platform.deepseek.com/api_keys) | [官方接入说明](https://api-docs.deepseek.com/) | Chat Completions / 兼容 / 路由服务 |
| Claude | [API Key 管理](https://platform.claude.com/settings/keys) | [获取 Key](https://platform.claude.com/docs/en/get-api-key)、[认证说明](https://platform.claude.com/docs/en/manage-claude/authentication) | Claude / Messages API |
| 自建模型或团队路由 API | 由服务维护者提供 | 按该服务的部署文档 | 与它实际支持的协议一致 |

这些链接会在新标签页打开官方站点。创建 Key 后，只填入 TierAct 的 **API Key** 字段；不要放入任务指令、技能正文、截图或公开讨论。

## 获取 Key 的通用步骤

1. 登录对应官方控制台，完成账号要求的验证。
2. 查看模型 API 是否已开通，账号是否有可用额度及目标模型权限。订阅、套餐、API 额度的适用范围以该服务说明为准。
3. 创建用于该工作区的 Key，保存到自己的密钥管理工具。
4. 从官方示例复制 **Base URL** 和 **模型 ID**。不要复制网页聊天地址。
5. 回 TierAct 配置并保存，按 [第一次闭环任务](#manual-start) 先运行一轮。运行会产生该服务的实际 API 用量。

模型名称、地址和 Key 是一组配置。更换服务商后，旧 Key 通常不能继续使用。

## Qwen / 阿里云百炼

先登录 [百炼控制台](https://bailian.console.aliyun.com/)，选择地域，在 Key 管理页创建或复制 Key。**地域、模型权限与接入地址必须匹配**。新版 Key 可能只完整显示一次，请在创建时保存。来源：[官方 Key 指南](https://help.aliyun.com/zh/model-studio/get-api-key)。

工作区配置如下：

| 字段 | 填写内容 |
| --- | --- |
| Harness | 工作台视觉闭环 |
| 运行模式 | 受限动作决策 |
| 模型协议 | Chat Completions / 兼容 / 路由服务 |
| 模型名称 | 当前服务返回的准确模型 ID |
| API Key | 同地域、同业务空间的模型 API Key |
| 服务地址 | 控制台提供的 OpenAI 兼容 Base URL |

官方推荐的业务空间域名示例：

```text
北京：
https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1

新加坡：
https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1
```

将 `{WorkspaceId}` 替换为自己的业务空间 ID。官方文档仍列出可用的旧北京地址 `https://dashscope.aliyuncs.com/compatible-mode/v1`。以当前控制台给出的地址为准，**不要在 TierAct 地址末尾追加 /chat/completions**。来源：[官方兼容接口与地域说明](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope)。

需要完整操作示例，请阅读 [使用 Qwen 模型](#manual-qwen)。指南分别说明托管 Flash API 与 Flash-Next 权重服务的配置。

## OpenAI

在 [API Key 管理页](https://platform.openai.com/api-keys) 创建项目 Key。TierAct 选择 **Responses API / OpenAI / 路由服务**，Base URL 填：

```text
https://api.openai.com/v1
```

模型名称填写账号实际可调用的模型 ID，例如官方快速开始当前使用的 `gpt-6-astra`。模型权限以账号和 [官方模型目录](https://developers.openai.com/api/docs/models) 为准。来源：[官方快速开始](https://developers.openai.com/api/docs/quickstart)。

**Codex 工作区登录是另一条连接路径。** 选择它需要这个工作区已经完成 Codex 授权，不能把个人浏览器的 ChatGPT 登录当作任意 API Key；游客也不会继承服务器维护者的登录。

## DeepSeek

从 [DeepSeek Key 管理](https://platform.deepseek.com/api_keys) 获取 Key，协议选择兼容接口，Base URL 填：

```text
https://api.deepseek.com
```

当前官方接入说明列出 `deepseek-flash` 等模型；实际映射版本与计价会更新，实验应同时保留请求 ID 和服务返回的模型信息。推理开关与推理强度按照该型号支持的选项设置。来源：[官方接入文档](https://api-docs.deepseek.com/)。

视觉闭环需确认所选具体型号与网关支持多图输入。只通过文字测试不能证明机器人视觉输入已接通。

## Claude

在 [Claude Key 管理](https://platform.claude.com/settings/keys) 获取 **工作区范围的 Key**，选择 **Claude / Messages API**，Base URL 填：

```text
https://api.anthropic.com
```

模型 ID 从 [官方模型说明](https://platform.claude.com/docs/en/about-claude/models/overview) 复制。此平台的基础配置只有 Key 字段，没有单独的 Anthropic 工作区头字段；需要额外 workspace header 的多工作区 Key 不应直接按同样步骤使用。来源：[官方认证说明](https://platform.claude.com/docs/en/manage-claude/authentication)。

Claude 模型 API 与 Claude Code Harness 分别配置。只有希望由 Claude Code 编排执行时，才切换该 Harness，并按页面兼容提示选择模型协议。

## 团队路由 API 与自建服务

请维护者提供：协议、Base URL、Key、模型别名、多图能力、结构化输出支持、usage 字段和错误格式。

- **Base URL 指模型服务地址**；自定义 HTTP Harness 地址是另一个接口，不能互换。
- 后端在服务器或容器中运行。`127.0.0.1` 指向后端所在环境，不是用户浏览器所在电脑。
- OpenAI 兼容只是请求格式兼容；模型的图片、推理参数、工具调用和用量字段仍需验证。
- 网关未返回逐请求路由信息时，TierAct 不会猜测内部调用过哪些模型。
- 先用单模型关闭 Router 验证，再测试路由。保持相同任务、Seed 与预算，才便于比较。

## Key 保存与恢复

游客工作区将配置与凭据保存在各自私有配置中，工作区休眠或进程重启后保留；维护服务的凭据可能仅存内存，以配置页提示为准。Key 不显示在实验日志或技能分享中。

不要用“留空保留”误以为已经换成新服务的 Key。更新服务后明确填写新 Key，再保存并检查一次调用；避免把完整 Key 复制进错误报告。
