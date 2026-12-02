export const LIBERO_AGENT='libero-agent';

export function liberoAgentProfile(catalog){
 const profile=catalog?.protocols?.[LIBERO_AGENT]?.profile;
 if(!profile||typeof profile.task_key!=='string'||!profile.task_key||typeof profile.suite!=='string'||!profile.suite)return null;
 if(!['upstream_task','task_index','seed','init_index','level'].every(key=>Number.isSafeInteger(profile[key])&&profile[key]>=0))return null;
 if(profile.seed>4294967295)return null;
 return profile;
}

export function liberoAgentMethod(method){
 return method?.mode==='agent'&&method.harness==='qwen_code'&&!method.router?.length;
}

export function liberoAgentProfileLabel(profile){
 return `${profile.suite} · 上游任务 #${profile.upstream_task} · 初始状态 ${profile.init_index} · 种子 ${profile.seed} · Level ${profile.level}`;
}

export function labProtocolLabel(protocol){
 if(protocol===LIBERO_AGENT)return 'LIBERO-Agent 研究协议';
 return protocol==='official-protocol'?'官方协议评测':'平台目录评测';
}
