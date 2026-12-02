export const uniLiberoHarness='uni_robot_agent_libero';
export const harnessNames={workbench:'工作台视觉闭环',codex_cli:'Codex CLI',claude_code:'Claude Code',kimi_code:'Kimi Code',qwen_code:'Qwen Code',dsh:'DeepSeek Harness / dsh',uni_robot_agent:'uni-robot-agent',uni_robot_agent_libero:'uni-robot-agent / LIBERO',strands:'Strands Agents / 机器人工具',http:'自定义 HTTP harness'};
export const harnessModeNames={action:'受限动作决策',autonomous:'自主工具编排'};
export function harnessModeError(harness,mode){
  if(['kimi_code','qwen_code',uniLiberoHarness].includes(harness))return mode==='autonomous'?'':harnessNames[harness]+' 需要自主工具编排模式。';
  if(['uni_robot_agent','strands'].includes(harness)&&mode!=='autonomous')return '此 Harness 需要自主工具编排模式；受限动作决策可选择工作台或 CLI Harness。';
  return mode==='autonomous'&&!['codex_cli','claude_code','dsh','uni_robot_agent','strands'].includes(harness)?'自主工具编排支持 Codex CLI、Claude Code、dsh、uni-robot-agent 与 Strands Agents。请切换 Harness，或使用受限动作决策模式。':'';
}
export const providerNames={codex:'Codex 本机登录',openai:'Responses API',compatible:'Chat Completions API',anthropic:'Claude Messages API',custom:'由 harness 服务管理模型'};
export function agentContractText(backend={},mode='action'){
  const discrete=['text','discrete'].includes(backend.action_mode);
  if(mode==='autonomous')return discrete?'持续规划 → 环境观察 / 工具 → 原生命令 → 环境反馈与验收':'持续规划 → 观察 / 视觉 / VLA 工具 → 动作执行 → 环境反馈与验收';
  if(discrete)return '环境观察 → 模型选择原生命令 → 环境反馈与独立验收';
  if(backend.action_mode==='native')return '原生相机与整机状态 → 模型输出底盘、躯干和双臂控制 → 物理反馈与 BDDL 验收。动作维度和控制单位由当前机器人声明；交互研究与官方成绩分开记录。';
  if(backend.engine_id==='robocasa365')return '视觉 Agent 使用绝对末端位姿并保持底盘；厨房导航与完整移动操作请使用 12 维原生 VLA/WAM 策略或手动命令。';
  if(backend.engine_id==='robodojo')return 'RoboDojo 交互研究：原生三相机 → 当前控制臂动作 → 官方任务判据。此处交互实验不计作官方完整评测成绩。';
  return '图像 + 机械臂状态 → 绝对末端位姿 → 本地 IK → 新一轮观察';
}
export function harnessReasoningError(harness,effort,{provider,baseUrl,thinking}={}){
  if(['uni_robot_agent',uniLiberoHarness].includes(harness)&&provider==='anthropic')harness='claude_code';
  if(harness==='dsh'&&provider==='compatible'&&thinking==='disabled'){
    try{if(new URL(baseUrl).hostname==='api.deepseek.com')return '';}catch{}
  }
  const levels={claude_code:['low','medium','high','xhigh','max'],dsh:['off','minimal','low','medium','high','xhigh','max']}[harness];
  return levels&&effort&&!levels.includes(effort)?`${harnessNames[harness]} 当前可传入的推理强度为 ${levels.join(' / ')}，还需符合模型本身的支持范围；也可选择服务默认。`:'';
}
export function effectiveHarness(config={}){return config.harness||(config.provider==='codex'?'codex_cli':config.provider==='custom'?'http':'workbench');}
export function harnessCompatibility(harness,provider){
  if(harness==='workbench'&&!['openai','compatible','anthropic'].includes(provider))return '工作台视觉闭环需要 Responses、Chat Completions 或 Claude Messages 模型接口。';
  if(harness==='codex_cli'&&!['codex','openai'].includes(provider))return 'Codex CLI 支持本机 Codex 登录或 Responses API；不直接支持 Chat Completions 和 Claude Messages。';
  if(harness==='claude_code'&&provider!=='anthropic')return 'Claude Code 当前使用 Messages API 或对应路由服务；bare 模式不复用订阅登录，请单独填写模型 API Key。';
  if(['kimi_code','qwen_code'].includes(harness)&&provider!=='compatible')return harnessNames[harness]+' 需要支持图像与工具调用的 Chat Completions 服务。';
  if(harness==='dsh'&&!['openai','compatible','anthropic'].includes(provider))return 'dsh 通过独立模型 API 调用；支持 Responses、Chat Completions 或 Messages，不能复用 Codex 登录。';
  if(['uni_robot_agent',uniLiberoHarness].includes(harness)&&!['codex','openai','compatible','anthropic'].includes(provider))return harnessNames[harness]+' 直连支持本机 Codex、Responses、Chat Completions 或 Claude Messages。';
  if(harness==='strands'&&!['openai','compatible','anthropic'].includes(provider))return 'Strands Agents 需要独立的 Responses、Chat Completions 或 Messages API，不能复用 Codex 登录。';
  if(harness==='http'&&provider==='codex')return '自定义 HTTP harness 不能直接复用本机 Codex 登录；请选择模型 API，或由 harness 服务管理模型。';
  return '';
}
