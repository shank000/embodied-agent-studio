# 用 Qwen 控制机械臂

从模型接入到物理验收，在 MuJoCo 中完成一次红色方块抬升任务。

<div class="guide-route" role="group" aria-label="Qwen 接入路径"><span class="guide-route-label">接入方式</span><button type="button" data-guide-route="cloud" aria-pressed="true">百炼 API</button><button type="button" data-guide-route="next" aria-pressed="false">Flash-Next 部署</button></div>

<div class="guide-wizard" data-route="cloud"></div>
<div class="guide-flow guide-flow-five" aria-label="操作步骤"><span><b>1</b>获取接口</span><span><b>2</b>配置连接</span><span><b>3</b>单轮验证</span><span><b>4</b>连续任务</span><span><b>5</b>检查结果</span></div>

## 获取接口

<div class="guide-hero-layout">
<section data-route-panel="cloud">
<p>使用百炼托管的 <strong>qwen3.8-flash</strong>，无需部署模型。</p>

<ol class="guide-instructions"><li><strong>登录百炼</strong><span>开通模型服务并确认额度，国内账号可从北京地域开始。</span></li><li><strong>创建并保存 API Key</strong><span>在所选业务空间创建 Key，妥善保存。</span><div class="guide-link-row"><a href="https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key">申请 API Key ↗</a><a href="https://help.aliyun.com/zh/model-studio/get-api-key">官方操作说明</a></div></li><li><strong>确认模型与地址</strong><span>在<a href="https://bailian.console.aliyun.com/cn-beijing/model/market/detail/qwen3.8-flash">模型页面</a>确认权限，复制官方示例的 Base URL。</span></li></ol>
</section>
<section data-route-panel="next" hidden>
<p>本路径使用 <strong>Qwen/Qwen3.8-Flash-Next</strong> 权重的推理服务。申请百炼 Key 不会自动获得这个部署。</p>
<div class="guide-link-row"><a href="https://huggingface.co/Qwen/Qwen3.8-Flash-Next">官方模型与部署说明 ↗</a><a href="#manual-apis">团队接口接入说明</a></div>
<ol class="guide-instructions"><li><strong>准备推理服务</strong><span>请维护者按官方说明部署，或使用明确提供该权重的兼容服务。</span></li><li><strong>取得连接信息</strong><span>需要 Base URL、模型 ID 与鉴权 Key；服务地址须能从 TierAct 后端访问。</span></li><li><strong>确认视觉能力</strong><span>服务须支持多图输入与 JSON 输出，才能完成本指南的三相机视觉闭环。</span></li></ol>
</section>
<figure class="guide-task-preview"><div class="guide-scene-image"><img src="/assets/guide-mujoco-task-d47fb94a88c0.png" alt="MuJoCo 真实任务场景，Franka Panda 面前有红、黄、蓝三块方块" width="662" height="442"><span class="guide-scene-target" aria-hidden="true">目标红块</span></div><figcaption><strong>抓起红色方块</strong><dl class="guide-success-goal"><div><dt>红块中心离桌面</dt><dd>&gt; 80 <span>mm</span></dd></div><div><dt>连续保持仿真时间</dt><dd>≥ 0.3 <span>s</span></dd></div></dl><span>MuJoCo / Franka Panda / Seed 42</span></figcaption></figure>
</div>
<div class="guide-check"><b>继续条件</b><span data-route-panel="cloud">准备好 Key、Base URL 和支持图像输入的模型 ID，再继续。</span><span data-route-panel="next" hidden>取得维护者提供的可用部署及连接信息，再继续。</span></div>

## 配置连接

<div class="guide-setup-opening"><span class="guide-location">工作台 → Agent → 模型</span><button type="button" class="guide-action" data-guide-action="model-config">打开配置</button></div>
<div class="guide-config-layout">
<figure class="guide-config-reference">
<figcaption>百炼配置示例（未保存，Key 空白）<a href="/assets/guide-qwen-config-detail-808860b4f2b0.jpg" target="_blank" rel="noopener">完整配置原图</a><span data-route-panel="next" hidden>截图仅供字段位置参考，填写部署方提供的值。</span></figcaption>
<div class="guide-harness-crop"><img src="/assets/guide-qwen-config-detail-808860b4f2b0.jpg" alt="真实弹窗顶部：Agent Harness 为工作台视觉闭环、运行模式为受限动作决策、连续任务最多轮数为 10；未保存示例" width="680" height="506"></div>
<div class="guide-model-crop"><img class="guide-config-image" src="/assets/guide-model-fields-6b2b587c2f16.jpg" alt="真实未保存的百炼模型连接字段：qwen3.8-flash 与北京通用 API 地址，Key 留空，未提交配置" width="670" height="390"></div>
</figure>
<section class="guide-config-notes">
<ol class="guide-config-checklist">
<li><strong>设置运行方式</strong><dl class="guide-setting-list"><div><dt>Harness</dt><dd>工作台视觉闭环</dd></div><div><dt>运行模式</dt><dd>受限动作决策</dd></div><div><dt>轮数上限</dt><dd>10 轮</dd></div></dl></li>
<li><strong>填写模型接口</strong><dl class="guide-setting-list"><div><dt>协议</dt><dd>Chat Completions / 兼容 / 路由服务</dd></div><div><dt>连接值</dt><dd>按下方填写模型、API 地址与 Key。</dd></div></dl></li>
<li><strong>应用后重新核对</strong><dl class="guide-setting-list"><div><dt>推理强度</dt><dd>服务默认</dd></div><div><dt>Router</dt><dd>保持关闭</dd></div></dl><span>点击实际弹窗的「应用 Harness 与模型」，再重开核对以上设置及连接值。</span></li>
</ol>
</section>
</div>
<dl class="guide-connection-values">
<div><dt>模型</dt><dd><span class="guide-copy-actions" data-route-panel="cloud"><code>qwen3.8-flash</code><button type="button" data-copy-text="qwen3.8-flash" aria-label="复制模型名称">复制</button></span><span data-route-panel="next" hidden>部署方提供的模型 ID</span></dd></div>
<div><dt>API 地址</dt><dd><span class="guide-copy-actions" data-route-panel="cloud"><code>https://dashscope.aliyuncs.com/compatible-mode/v1</code><button type="button" data-copy-text="https://dashscope.aliyuncs.com/compatible-mode/v1" aria-label="复制 API 地址">复制</button></span><span data-route-panel="next" hidden>部署方提供的 Base URL</span></dd></div>
<div class="guide-key-value"><dt>API Key</dt><dd><span data-route-panel="cloud">所选业务空间的 API Key</span><span data-route-panel="next" hidden>部署方提供的鉴权 Key</span><span class="guide-key-note">勿写入任务指令或共享截图。</span></dd></div>
</dl>
<span class="guide-copy-status" role="status"></span>
<p class="guide-note guide-config-footnote"><span data-route-panel="cloud">图中北京通用地址仍可用，实际优先复制控制台同地域业务空间 Base URL，模型与 Key 须匹配。</span><span data-route-panel="next" hidden>使用部署方的模型 ID、Base URL 和鉴权 Key，不使用图中百炼值。</span></p>
<div class="guide-check"><b>继续条件</b><span>重开后设置与填写值一致。保存成功只代表配置被接受，下一步通过真实调用验证接口。</span></div>

## 单轮验证

<div class="guide-setup-opening"><span class="guide-location">Agent 控制台</span><button type="button" class="guide-action" data-guide-action="workbench">前往工作台</button><a class="guide-help-link" href="#manual-troubleshooting">错误排查</a></div>
<div class="guide-execution-layout">
<figure class="guide-control-reference guide-single-reference"><figcaption>单轮操作位置（空闲实拍，未调用模型）<a href="/assets/guide-agent-controls-9940e06f0d38.jpg" target="_blank" rel="noopener">原图</a></figcaption><div class="guide-single-image"><img src="/assets/guide-agent-controls-9940e06f0d38.jpg" alt="真实空闲控制台：任务指令、开始 Agent 与右侧 Agent 单轮；编号 3 对应右侧操作步骤，未调用模型" width="370" height="340"><span class="guide-single-target" aria-hidden="true"><b>3</b></span></div></figure>
<section class="guide-execution-notes"><h3>先验证一轮闭环</h3><ol class="guide-instructions"><li><strong>加载可评价的任务</strong><span>MuJoCo / Franka Panda / 桌面抓取 / 抬起红色方块（lift_red），Seed 42。应用场景后，核对顶部摘要与三路相机。</span></li><li><strong>点击右上方「使用当前任务」</strong><span>将正式任务指令带入 Agent。</span></li><li><strong>点击「Agent 单轮」</strong><span>位于开始 Agent 右侧。等待本轮结束，再展开底部执行时间线。</span></li></ol></section>
</div>
<section class="guide-completion" aria-label="单轮完成后核对"><h3>本轮结束后核对</h3><dl class="guide-evidence-list"><div><dt>观察</dt><dd>本轮相机图像与机器人状态。</dd></div><div><dt>模型响应</dt><dd>实际返回的响应与动作。</dd></div><div><dt>执行反馈</dt><dd>物理交互结果或明确的执行错误。</dd></div></dl><p class="guide-note">单轮通常只完成接近或姿态调整，结束后停止不代表任务成功。鉴权、模型不存在、图片或 JSON 格式错误须先<a href="#manual-troubleshooting">排查</a>，再继续。</p></section>

## 连续任务

<div class="guide-setup-opening"><span class="guide-location">Agent 控制台</span><button type="button" class="guide-action" data-guide-action="workbench">前往工作台</button><a class="guide-help-link" href="#manual-troubleshooting">错误排查</a></div>
<div class="guide-execution-layout">
<figure class="guide-control-reference"><figcaption>预算与保护（空闲实拍，未调用模型）<a href="/assets/guide-budget-ten-52b2c6286e2f.jpg" target="_blank" rel="noopener">原图</a></figcaption><img src="/assets/guide-budget-ten-52b2c6286e2f.jpg" alt="真实空闲预算面板：开始 Agent、120 秒任务仿真预算、最多 10 轮与可展开的单动作执行保护；未调用模型" width="391" height="294"></figure>
<section class="guide-execution-notes"><h3>按预算连续执行</h3><ol class="guide-instructions"><li><strong>确认起点与预算</strong><span>需要相同初态时先重置仿真。展开按钮下方的「录制、预算与执行保护」，核对轮数、时间预算与视频录制。</span></li><li><strong>点击「开始 Agent」</strong><span>持续观察、决策、执行并读取反馈。首次验证建议保留 10 轮预算，按实际任务调整。</span></li><li><strong>需要中断时点击「停止 Agent」</strong><span>物理播放栏的暂停不是停止模型调用。</span></li></ol></section>
</div>
<section class="guide-completion" aria-label="连续任务证据"><h3>运行中看反馈，结束后看原因</h3><dl class="guide-evidence-list"><div><dt>运行过程</dt><dd>决策轮次与动作反馈持续更新。</dd></div><div><dt>结束原因</dt><dd>物理验收通过、预算或轮数耗尽、不可恢复错误，或手动停止。</dd></div><div><dt>实验记录</dt><dd>保留终态、停止原因和已录制视频。</dd></div></dl><p class="guide-note">开始前开启录制才能保存完整轨迹；真实 API 调用按服务商计费。</p></section>

## 检查结果

在 **结果分析** 打开本次实验，先核对 `lift_red` 的物理条件。

<div class="guide-result-layout"><div>
<section class="guide-result-criteria" aria-label="lift_red 成功条件">
<h3>红块任务通过条件</h3>
<p class="guide-criteria-label">判据示意，非实测结果</p>
<dl class="guide-success-goal"><div><dt>红块中心高于桌面</dt><dd>&gt; 80 <span>mm</span></dd></div><div><dt>连续保持仿真时间</dt><dd>≥ 0.3 <span>s</span></dd></div></dl>
<div class="guide-criteria-endpoint"><strong>两项同时满足</strong><span>高度条件须连续满足至少 0.3 秒仿真时间，由原生物理评价器确认。</span></div><p class="guide-note">模型声明完成不能替代物理验收。</p>
</section>

</div>
<section class="guide-result-reading" aria-label="检查本次实验">
<h3>依次检查三处记录</h3>
<ol class="guide-result-route">
<li><b>1</b><div><strong>物理验收</strong><p>查看实际高度、连续保持时间和评价器结论。未达到上述条件，任务仍未完成。</p></div></li>
<li><b>2</b><div><strong>执行时间线</strong><p>展开每一轮，核对相机观察、模型响应、动作反馈及停止原因。</p></div></li>
<li><b>3</b><div><strong>用量与回放</strong><p>核对输入与输出 Token、墙钟与逐次请求耗时、计价依据和估算范围；检查本次视频、日志与环境配置。失败记录也应保留。</p></div></li>
</ol>
</section>
</div>
<details class="guide-detail guide-idle-example"><summary>查看空闲物理快照</summary><section class="guide-physical-example"><div class="guide-outcome-heading"><b>尚未通过</b><span>空闲状态读数</span></div><figure class="guide-physics-reference"><figcaption>空闲物理快照，非 Qwen 运行</figcaption><img src="/assets/guide-physics-summary-028b66e2ce77.jpg" alt="未启动任务的物理读数：红块高于桌面 23.9 mm，要求大于 80 mm；连续保持 0 s，要求至少 0.3 s" width="650" height="150"></figure></section></details>
<details class="guide-detail guide-reading-help"><summary>耗时和费用如何计算</summary><dl class="guide-evidence-list"><div><dt>终态</dt><dd>运行结束不等于任务成功；以物理评价器为准。</dd></div><div><dt>费用</dt><dd>缺失的用量或价格不计为零，保留未知。</dd></div><div><dt>等待与耗时</dt><dd>请求时间包含网络与排队，不能称为模型纯推理耗时。</dd></div></dl></details>

<details class="guide-detail guide-failure-example"><summary>查看未通过示例</summary>
<figure class="guide-result-example">
<figcaption>红块任务停止验收示例（非 Qwen 实测）</figcaption>
<div class="guide-outcome-heading"><b>物理验收未通过</b><span>已停止（用户停止）</span></div>
<p class="guide-note">UI验收测试端点-非LLM：等待停止，未执行机械臂动作。这不是机器人成功证据。</p>
<table class="guide-sample-table"><thead><tr><th scope="col">物理条件</th><th scope="col">实际值</th><th scope="col">通过要求</th></tr></thead><tbody><tr><td>红块中心高于桌面</td><td>23.928 mm</td><td>&gt; 80 mm</td></tr><tr><td>条件连续满足</td><td>0 s</td><td>≥ 0.3 s</td></tr></tbody></table>
<dl class="guide-sample-metrics"><div><dt>测试请求</dt><dd>1 次</dd></div><div><dt>墙钟时间</dt><dd>79.32 s</dd></div><div><dt>累计等待</dt><dd>79.05 s</dd></div><div><dt>总 Token</dt><dd>未记录</dd></div><div><dt>输出 Token</dt><dd>未记录</dd></div><div><dt>费用</dt><dd>不可估算</dd></div></dl>
<p class="guide-note">本例记录的是测试请求等待，包含网络与排队，不是模型推理耗时。缺失的用量或价格不计为零。</p>
<div class="guide-interface-source"><img src="/assets/guide-red-result-edda809fbf4e.jpg" alt="红块任务停止验收原始截图：非 LLM 测试请求由用户停止，红块高度和持续时间均未达标，Token 未记录，非 Qwen 实测" width="1030" height="730"><a href="/assets/guide-red-result-edda809fbf4e.jpg" target="_blank" rel="noopener">打开原图</a><p class="guide-note">记录 <code>20261107T190727-7e38ceeb5b</code>，评价任务 <code>lift_red</code>。</p></div>
</figure>
</details>

<div class="guide-check"><b>继续研究</b><span><a href="#manual-router">配置概率 Router</a>，或用<a href="#manual-training">训练与批量评测</a>比较固定条件下的成功率与成本。</span></div>

<details class="guide-detail"><summary>官方资料与核对日期</summary><p>核对日期：2026-11-08。<a href="https://www.qwencloud.com/models/qwen3.8-flash">托管 Flash 模型能力</a>；<a href="https://huggingface.co/Qwen/Qwen3.8-Flash-Next">Flash-Next 模型与部署</a>；<a href="https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope">百炼兼容接口与地域</a>。账号权限和可调用型号以服务控制台为准。</p></details>
