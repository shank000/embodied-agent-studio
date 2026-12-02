import {LIBERO_AGENT} from './lab_libero_agent.js';
import {harnessNames,uniLiberoHarness} from './agent_harness.js';

const tcpBackends=new Set(['mujoco','mujoco4','genesis','maniskill','isaac','isaacsim','robocasa365']);
const discreteBackends=new Set(['alfworld','alfworld_thor','ai2thor']);
const missingRuntime=new Set(['unsupported','unavailable','not_ready','not_installed']);
const workbench='工作台视觉闭环';
const officialRunners={robodojo:'RoboDojo',omnigibson:'BEHAVIOR'};

function info(kind,title,detail,harness=null){
  return {kind,title,detail,harness};
}

export function recommendLabHarness({backend,robot,protocol='platform-catalog',catalog}={}){
  if(!backend||!robot)return null;
  const current=catalog?.backend===backend?catalog:null;
  const runtime=current?.runtime;
  const availability=current?.protocols?.[protocol];

  if(protocol==='official-protocol'){
    const runner=Object.hasOwn(officialRunners,backend)?officialRunners[backend]:null;
    if(!runner||availability?.available===false){
      return info('unavailable','官方协议当前不可用',availability?.reason||'当前环境未接入对应的官方策略 Runner。');
    }
    if(backend==='robodojo'&&runtime?.profile==='isaacsim62-research'){
      return info('unavailable','官方协议当前不可用','当前环境使用 Isaac Sim 6.2 研究配置，官方协议需要对应的 5.1 运行时。');
    }
    return info('official',`使用 ${runner} 官方策略适配器`,'官方协议由基准 Runner 执行，请为测评方法配置该协议要求的策略适配器。');
  }
  if(protocol===LIBERO_AGENT){
    if(backend!=='libero'||robot!=='panda')
      return info('unavailable','研究协议仅支持 LIBERO / Panda','请切换到 LIBERO 后选择 Panda。');
    if(availability?.planning_available===false)
      return info('unavailable','LIBERO-Agent 研究协议当前不可用',availability.reason||'研究运行时尚未就绪。');
    return info('recommended','Qwen Code','使用一份直连的 Qwen Code 方法，要求模型服务支持图像和工具调用。任务和初始状态由研究协议固定。','qwen_code');
  }
  if(protocol!=='platform-catalog')return null;

  if(availability?.available===false||runtime?.loadable===false||runtime?.dependencies_ready===false||missingRuntime.has(runtime?.status)){
    return info('unavailable','当前环境运行条件不足','请先查看目录中的不可运行原因。运行条件满足后可查看对应的 Harness 推荐。');
  }
  if(current?.models?.length&&!current.models.includes(robot)){
    return info('unavailable','当前机器人不在环境目录中','请选择该测评集支持的机器人后查看建议。');
  }

  if(backend==='robodojo'&&robot==='arx_x5'){
    return info('recommended','uni-robot-agent','适配 RoboDojo 双臂 X5 的三路相机、末端坐标和双臂工具。启用 Hybrid 时，需配置匹配的动作模型与检查点。','uni_robot_agent');
  }
  if(backend==='libero'&&robot==='panda'&&current?.features?.uni_robot_agent_libero===true){
    return info('recommended',harnessNames[uniLiberoHarness],'针对 Panda 单臂提供相机、本体观测和排队的末端动作，由 LIBERO 环境独立验收。','uni_robot_agent_libero');
  }
  if((backend==='libero'||backend==='libero_pro')&&robot==='panda'){
    return info('recommended',workbench,'使用「受限动作决策」，依据相机和本体观测调用 LIBERO 的 Panda 末端控制器，采用该环境自己的坐标约定。','workbench');
  }
  if(discreteBackends.has(backend)){
    return info('recommended',workbench,backend==='alfworld'
      ?'使用「受限动作决策」，读取文字观察和可执行命令，直接提交 ALFWorld 的原生命令。'
      :'使用「受限动作决策」，根据环境观察与可用指令，直接提交离散环境动作。','workbench');
  }
  if(backend==='omnigibson'&&robot==='r1pro'){
    return info('recommended',workbench,'使用「受限动作决策」，按 BEHAVIOR 观测声明的原生动作顺序和范围控制 R1Pro。','workbench');
  }
  if(tcpBackends.has(backend)&&(!Array.isArray(runtime?.capabilities)||runtime.capabilities.includes('move_tcp'))){
    return info('recommended',workbench,'使用「受限动作决策」，从相机和本体观测生成末端目标，由所选仿真环境的控制器执行。','workbench');
  }
  return info('unknown','暂无适配依据充分的推荐','可查看测评前检查中的动作接口、机器人和运行条件。');
}

