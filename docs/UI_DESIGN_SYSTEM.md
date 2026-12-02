# TierAct 界面规范

界面服务于具身研究：原生视图、配置、控制和证据保持清楚的层级。沿用蓝白 T 标识，不增加宣传眉题、重复副标题或逐控件帮助入口。必要教程集中到使用手册，错误、单位、权限和未知费用就地保留。

## 色彩来源

使用 Radix Colors 3.0.0 的官方 sRGB light 与 alpha 表，固定提交 `dbdb85470547c7d34b9001f48fddb08ded335979`，MIT 许可。必要色表与许可位于 `src/vendor/radix-colors/`；没有引入组件框架。

- [官方 light.ts](https://github.com/radix-ui/colors/blob/dbdb85470547c7d34b9001f48fddb08ded335979/src/light.ts)
- [官方 whiteA.ts](https://github.com/radix-ui/colors/blob/dbdb85470547c7d34b9001f48fddb08ded335979/src/whiteA.ts)
- [官方色阶用途](https://www.radix-ui.com/colors/docs/palette-composition/understanding-the-scale)
- [官方配色组合](https://www.radix-ui.com/colors/docs/palette-composition/composing-a-palette)

| 用途 | 色阶 |
| --- | --- |
| 品牌、主操作 | Indigo 9 `#3e63dd`；悬停 10；文字 11 |
| 页面、安静底色 | Slate 1/2；面板允许官方白色 `#ffffff` |
| 控件普通、悬停、选中 | 3/4/5 |
| 静态分隔、控件边框、悬停边框 | 6/7/8 |
| 次要、主要文字 | 11/12；Slate 12 `#1c2024` |
| 成功、警告、错误 | Jade、Amber、Red |
| 工具、环境、会话时间线 | Teal、Cyan、Violet |

所有色值精确来自官方表；Alpha 不自行合成。键盘焦点采用 1px 高对比 Indigo 11 与 2px 轮廓间距。刻度轨道使用 Slate 2 背景、Slate 6 的 0.5px 刻度，每 25% 一个周期；数据的时间位置保持原计算。

`tools/generate-radix-tokens.mjs` 根据显式的 1–12 键生成 token，校验重复和缺失，避免正则截断两位后缀。主应用、首屏和登录共用完全一致的生成内容。发布前先生成到暂存登录目录，再按备份流程发布；不要将生成器直接当线上发布器。

## 排版与布局

- 文字仅 12、14、20px。正文 14，元数据 12，页面与对话框标题 20；组标题用 14 和字重区分。图标笔画、原生图像和渲染数据不按文本字号处理。
- 线条 0.5px。控件圆角 4px、分组 6px、面板 8px；两级相邻圆角按内边距收敛。状态圆点保留圆形。
- 常规面板无投影；对话框与浮层仅一层 Slate Alpha 阴影。无左侧装饰彩条、闪烁、位移或缩放交互动画。按钮、标签、输入框仅过渡背景、边框与文字颜色，时长 140ms；尊重 reduced-motion。
- 视角组可收缩并在组内滚动，长相机名省略显示、title 保留全名；状态与复位不收缩。窄视口视角组独占一行。
- 加载与断线原因置于正常文档流；FPS 不可用时不展示过期值。原始观察图像不加工。
- Harness 弹窗只滚动字段区，标题、关闭、错误与原应用按钮在滚动区外。窄屏单列，展开 Router 不覆盖底部操作。
- 结果列表展示标题、状态、任务摘要和耗时；详情字段分组，完整任务、ID、日志及导出保留。用户名称、模型 ID、日志里的中点不改写。

## 验收边界

DOM 与样式审计验证字段身份、事件归属、token、间距约束与生成逻辑；它们不等于浏览器像素或真实点击验收。桌面协调端承担公开入口的实际交互检查。服务器不为界面验证启动仿真或付费模型，也不重启服务。
