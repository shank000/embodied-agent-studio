# 远程 GPU 工作台与前后端分离

可在 GPU 服务器运行仿真、策略和训练。浏览器通过局域网 HTTPS 或经过认证的远程入口访问。工作台支持共享实例和独立工作区两种部署。

## 团队部署：独立前端和内部后端

前端由 Caddy 提供构建文件，后端由 Uvicorn 提供 API；各仿真 SDK 继续在独立运行环境中执行。浏览器使用同一入口获取界面、画面、控制接口和实验文件，不需要修改每个页面的请求地址。

```mermaid
flowchart LR
    Browser[团队浏览器] -->|Tailscale HTTPS| Serve[Tailscale Serve]
    Serve --> Front[Caddy 前端与 API 代理 :8080]
    Front -->|界面文件| Dist[前端构建 dist]
    Front -->|/api/*| API[内部后端 :8000]
    API --> Sim[独立仿真进程与 GPU]
    API --> Data[模型、资产、实验与视频]
```

这一节描述共享实例。成员共用环境、配置和实验记录，任务锁阻止冲突实验同时执行。仅向受信任的研究成员开放共享入口。

前端配置位于 [`tools/frontend.Caddyfile`](../tools/frontend.Caddyfile)，启动入口为 [`tools/start-frontend.sh`](../tools/start-frontend.sh)。安装官方 Caddy 后，可通过 `CADDY_BIN` 指定可执行文件，默认使用项目 `.runtime/bin/caddy`。前端默认只监听 `127.0.0.1:8080`，独立用户服务名为 `embodied-agent-studio-frontend.service`。

反向代理需同时转发 `/api/*` 与 `/openapi.json`。HarnessPAI 使用后者读取当前后端实际支持的请求格式；遗漏该路径会导致页面显示“无法读取当前服务支持的功能”。两类请求都经过外层登录认证，不能把能力读取接口误当作前端静态文件。

| 配置 | 作用 | 默认值 |
| --- | --- | --- |
| `EMBODI_FRONTEND_ROOT` | 前端构建目录，必须包含 `index.html` | 项目 `dist` |
| `EMBODI_FRONTEND_PORT` | 前端内部端口，绑定 loopback | `8080` |
| `EMBODI_BACKEND_UPSTREAM` | 前端代理到的内部 API 地址 | `127.0.0.1:8000` |
| `EMBODI_SERVE_FRONTEND` | 后端是否兼容提供前端文件；分离部署设为 `0` | `1` |
| `EMBODI_ALLOWED_ORIGINS` | 额外允许控制请求的完整页面 Origin，逗号分隔 | 空，仅现有本地入口 |

为后端用户服务配置以下环境变量，将示例地址替换为实际 Tailscale HTTPS 地址。`Origin` 白名单是浏览器请求校验，不能代替用户认证或网络访问控制。

```ini
[Service]
Environment=EMBODI_SERVE_FRONTEND=0
Environment=EMBODI_ALLOWED_ORIGINS=https://server.your-tailnet.ts.net
```

在没有实验运行时重新加载服务配置并重启后端。前端可以独立重启、更新构建，不需要重启仿真后端。内网页面入口使用：

```sh
sudo tailscale serve --bg --https=443 http://127.0.0.1:8080
tailscale serve status
```

首次设置若要求启用 HTTPS，保留 Serve 所需的证书设置，并取消可选的 Funnel。Serve 遵循已有 Tailscale 访问规则；本部署不启用公网 Funnel。检查 `tailscale serve status --json` 中没有启用 `AllowFunnel`。HTTPS 证书设置会将设备 DNS 名记录到证书透明度日志，服务内容和网络访问权限仍由 Tailnet 控制。[Tailscale Serve 官方说明](https://tailscale.com/docs/features/tailscale-serve)。

验收应从另一台获准的设备打开 Serve 地址，检查实际图像、控制返回、相机、视频及下载，而不是只看首页返回 200。Caddy 保留原始 API 路径和 Origin，流式响应使用默认流转发，客户端退出后连接能正常结束。[Caddy 反向代理说明](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)。

如果电脑启用了系统代理，确保服务器的准确 Tailscale 域名和 IP 走直连。只给目标服务器添加代理例外即可，不需要关闭整个代理。

## 独立工作区

需要分开保管模型 API 凭据、计划与运行记录时，使用工作区网关和独立运行器。发布实例依赖 Linux、Docker、Caddy 和工作区控制服务。运行轻量仿真与训练的宿主依赖见对应 SDK 文档。

1. 构建前端。用 `tools/workspaces/prepare_release.py` 生成后端源码发布目录、校验清单和挂载配置模板。
2. 按部署主机核对 `config.template.json` 中的根目录、持久化储存、受信任的 HTTPS Origin、只读挂载和运行资源。将应用和出口代理替换为已审核的镜像摘要。
3. 局域网入口示例见 [LAN Caddy 配置](../tools/lan-gateway.Caddyfile)。按部署地址设置 `TIERACT_LAN_HOST`、`TIERACT_LAN_PORT` 和 `TIERACT_LAN_BIND`，为客户端配置信任有效的证书链。
4. 如需 RoboDojo 或 OmniGibson 运行配置，用发布工具的 `--robodojo-runtime` 和 `--omnigibson-runtime` 显式指定经审核的本机文件。LIBERO-Agent 的专用运行器应按 [配置示例](../tools/workspaces/libero-agent-runtime.example.json) 配置资产和运行器校验值。
5. 换版后用原工作区验证计划、记录、模型目录与仿真状态。工作区数据目录和容器卷应独立保留。

## 临时公网试用

使用 Cloudflare Quick Tunnel 可获得临时 `https://…trycloudflare.com` 地址，无需域名或 Cloudflare 账号。它没有可用性保证，隧道重建后地址可能变化；适合临时验证和演示。[官方说明](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)。

公网转发链路为 **Cloudflare HTTPS → 本机密码网关 `127.0.0.1:8081` → 既有前端 `8080` → 后端 `8000`**。原有 Tailscale Serve 保持私有，内部端口继续绑定 loopback。不要将 Quick Tunnel 直接指向没有认证的前端或后端。

网关模板为 [`tools/public-gateway.Caddyfile`](../tools/public-gateway.Caddyfile)，通过 Caddy `forward_auth` 调用独立的 TierAct 登录服务。`/TierAct` 打开品牌登录页；`/login` 和登录素材可以公开读取，工作台、API、相机、流和实验文件均需要认证。访问密码与模型 API Key 分开，认证头和登录 Cookie 不会转发给业务后端。[Caddy 认证代理说明](https://caddyserver.com/docs/caddyfile/directives/forward_auth)。

在主 Python 环境中额外安装 `requirements-gateway.txt`，将 `EMBODI_PUBLIC_ACCESS_FILE` 指向受限的 `.runtime/access/temporary-public.json`。该 JSON 包含 `username`、`password`、`url`（完整 HTTPS Origin）、`expires_at`（带时区的 ISO 时间）。文件权限为 `0600`；首次启动会在同目录创建会话签名密钥，不得提交 Git、加入实验日志或写进网址。独立登录服务启动命令：

```sh
.venv/bin/python -m uvicorn server.access_gateway:create_app --factory --host 127.0.0.1 --port 8082 --no-access-log
```

网关可选配置为 `EMBODI_PUBLIC_GATEWAY_PORT`（默认 `8081`）、`EMBODI_LOGIN_UPSTREAM`（默认 `127.0.0.1:8082`）和 `EMBODI_FRONTEND_UPSTREAM`（默认 `127.0.0.1:8080`）。取得临时地址后，将它的完整 Origin 加入后端 `EMBODI_ALLOWED_ORIGINS`；确认实验空闲后应用后端配置。仅修改登录页或访问密码时，更新登录服务即可，不需要重启仿真。

登录成功使用 Secure / HttpOnly / SameSite Cookie，有效期为 12 小时且不超过入口截止时间。服务拒绝跨站登录和退出请求，对同一客户端的一分钟内连续错误登录限流；支持现有 Basic Auth HTTP 客户端。修改访问账号或密码后重启登录服务，旧 Cookie 与旧凭据失效。`POST /login/logout` 清除当前浏览器的登录 Cookie。密码与会话信息不写入浏览器本地存储。

本次部署的独立服务是：

- `embodied-agent-studio-public-gateway.service`：密码认证网关。
- `embodied-agent-studio-login.service`：独立登录页与会话认证。
- `embodied-agent-studio-public-tunnel.service`：临时 HTTPS 隧道，不随系统启动，也不自动重建网址。
- `embodied-agent-studio-public-expiry.timer`：在约定的绝对截止时间停止隧道、密码网关和登录服务。调整截止时间不必重启隧道；可用 `systemctl --user list-timers embodied-agent-studio-public-expiry.timer` 查看当前计划。

打开临时网址，在 TierAct 页面输入访问账号密码，成功后进入现有具身工坊。页面支持密码显隐、键盘提交、失败提示与窄屏显示。首屏在当前面板布局准备好后一次性显示，避免旧版 HTML 闪现；资源加载失败会给出重试操作。持有共享凭据的成员可以控制同一实验台，账号名称不表示已经实现分级权限。

停止公网访问不会停止实验：

```sh
systemctl --user stop embodied-agent-studio-public-tunnel.service
systemctl --user stop embodied-agent-studio-public-gateway.service
```

再次开启隧道可能分配新地址，需同步 Origin 白名单和访问说明，不能沿用旧链接。暂停时 MJPEG 仍每秒发送最近一帧，以便缓冲型 HTTPS 代理刷出画面；此操作不推进物理时间，也不重新采集观察。

### 公网入口故障定位

先区分内部服务与公网链路：检查前端 `8080`、认证网关 `8081`、登录服务 `8082` 和后端 `8000`。内部正常但公网出现 Cloudflare 530 / 1016 时，查看 `embodied-agent-studio-public-tunnel.service` 的近期日志与连接状态；不要为了重建入口先重启仿真。

2026-11-05 的 Spark 故障来自代理路径：边缘域名被解析到 fake-IP，QUIC 超时，普通 TCP 被提前断开。现场改用 HTTP/2、实际网卡源地址及两个边缘域名的官方地址解析后恢复。该配置仅针对这台主机已验证的网络路径；不要把其网卡 IP 或边缘 IP 复制到其他部署。地址变化后应重新验证路由与解析，不能长期假设固定 IP 始终有效。

重建临时隧道后，核对实际新 Origin，同步私有登录配置及后端 `EMBODI_ALLOWED_ORIGINS`，保留约定截止时间。验收至少包含：未登录 API 与能力接口返回 401，错误凭据返回 401，跨站控制返回 403；正确登录后 `/api/state`、`/openapi.json`、画面与静态资源均可访问。最后在浏览器确认三路相机及 HarnessPAI 初始化。旧网址失效时应直接提供已验证的新入口。

大型场景冷加载可能超过公网代理的请求等待上限。若代理返回 524，不能据此认定原生加载失败：后台仍会完成提交或回滚。界面对切换环境、加载场景和重置的断连响应会只读核对 `/api/state`，确认新的会话或场景代次与请求目标匹配后同步界面，不会自动重复 POST；明确的后端拒绝直接保留原错误。暂时无法核对时显示“结果未确认”，应先刷新状态，避免重复初始化。Cloudflare 的时间限制见[官方说明](https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-5xx-errors/error-524/)。

更新独立前端时，先检查前端服务实际使用的 `EMBODI_FRONTEND_ROOT`；它可能指向部署快照而非仓库的 `dist`。先写入带内容哈希的资源，再替换入口 HTML，并保留旧资源供已打开的页面使用。用实际监听地址返回的 HTML 核对新资源名称。

## 连接与使用

两台设备先加入获授权的同一 Tailscale 网络，并验证服务器 SSH 主机指纹。服务器工作台监听 `127.0.0.1:8000`，不需要向公网开放工作台端口。

Windows 在项目根目录运行，替换 `user@server` 为实际 SSH 用户及 Tailscale 地址：

```powershell
./tools/connect-remote-workbench.ps1 -Server user@server
```

随后打开 **http://127.0.0.1:18000/**。如果服务器已经启用前后端分离，命令额外传入 `-RemotePort 8080`，连接独立前端。终端保持运行；`Ctrl+C` 只断开本机隧道，不停止服务器实验。SSH 自行读取已有密钥或提示输入密码，脚本不保存密码。首次连接须先通过普通 SSH 核对主机指纹；脚本不会自动接受陌生或变更的主机密钥。

可选参数为 `-LocalPort`、`-RemotePort`、`-SshPort` 和 `-IdentityFile`。默认本机端口 `18000`，避免与常用的本机 `8000` / `8004` 工作台冲突。若端口已被占用，SSH 会明确失败，不会停止已有服务。

Linux / macOS 使用等价命令：

```sh
ssh -N -T -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o StrictHostKeyChecking=yes -L 127.0.0.1:18000:127.0.0.1:8000 user@server
```

远程界面的“已安装”或依赖预检通过不等于原生仿真验证通过。实际验收需分别检查环境加载、相机图像、动作后的物理状态、任务评价和录像。ALFWorld 文字模式没有相机。实验使用的 SDK、任务套件与评价器版本必须保留在记录中；不能将迁移后的引擎结果直接标为旧版官方基准结果。

## 常驻服务

已有部署使用用户级 `embodied-agent-studio.service`，由项目 `deployment/run.sh` 启动，失败时自动重启。启用该服务，并为部署用户启用 linger，才能在 SSH 退出后继续运行、在系统启动时启动用户服务：

```sh
systemctl --user enable embodied-agent-studio.service
sudo loginctl enable-linger "$USER"
```

这些命令用于已经完成部署并核对过的服务，不会安装可选仿真 SDK。检查当前状态：

```sh
systemctl --user status embodied-agent-studio.service
loginctl show-user "$USER" -p Linger
journalctl --user -u embodied-agent-studio.service -n 100 --no-pager
```

运行实验期间不要重启工作台。更新前先保存本机和服务器双方的未提交修改及配置，基于共同版本合并；不要用整目录覆盖、`git reset --hard` 或同步删除覆盖另一端。运行时、模型、资产、密钥及历史实验分别留在原位置。

确认 Agent、策略、实验编排、程序验证和官方基准均空闲，当前手动动作也已结束，再应用构建和服务更新：

```sh
systemctl --user restart embodied-agent-studio.service
```

重启后验证 `/api/state`、环境目录、实际画面和一次动作反馈。仅存于进程内存的 API Key 需要重新填写。不能用仅返回 HTTP 200、依赖安装成功或跳过的测试代替仿真验收。

## 本机与服务器的边界

- 访问本机端口 `8004` 时，使用本机配置、模型登录和实验记录；访问隧道端口 `18000` 时，使用服务器配置、模型登录和实验记录。
- 本机 Codex / Claude Code 登录不会自动复制到服务器，API 密钥也不会随源码同步。
- 关闭浏览器或 SSH 隧道不会取消服务器实验。停止实验应使用界面的停止操作；停止服务器则使用 `systemctl --user stop embodied-agent-studio.service`。
- 同一服务器上串行验收重型仿真，先检查其他 GPU 任务；保持已有驱动、其他项目、tmux 会话和服务不变。
