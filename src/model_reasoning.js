// Service metadata describes a particular connection. A published profile supplies
// choices for the official endpoint without asserting that this account can infer.
const max4 = {
  levels: ['low', 'high', 'xhigh'], defaultLevel: 'high',
  url: 'https://help.aliyun.com/zh/model-studio/qwen4-max',
};
const qwen38 = {
  levels: ['low', 'medium', 'xhigh'], defaultLevel: 'xhigh',
  url: 'https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions',
};
const chatProfiles = new Map([
  ['qwen4-max', max4], ['qwen3.8-flash', qwen38], ['qwen3.8-max', qwen38],
  ['qwen3.8-max-0902', qwen38], ['qwen3.8-2.4t-a95b', qwen38], ['qwen3.8-27b', qwen38],
]);
const dashscopeHosts = new Set(['dashscope.aliyuncs.com', 'dashscope-intl.aliyuncs.com',
  'dashscope-us.aliyuncs.com', 'cn-hongkong.dashscope.aliyuncs.com']);
const workspaceHost = /^[a-z0-9-]+\.(cn-beijing|ap-southeast-1|cn-hongkong|us-east-1)\.maas\.aliyuncs\.com$/;

export function documentedReasoning(connection, report) {
  if (!report || !connection || report.levels != null || report.reasoning_supported === false ||
      ['toggle','fixed','none'].includes(report.reasoning_control) ||
      report.model !== connection?.model || report.provider !== connection.provider) return null;
  const profile = chatProfiles.get(connection.model);
  if (!profile || !['compatible', 'openai', 'anthropic'].includes(connection.provider) ||
      (connection.provider !== 'compatible' && profile !== max4)) return null;
  let url;
  try { url = new URL(connection.base_url); } catch { return null; }
  if (url.protocol !== 'https:' || url.port || url.username || url.password || url.search || url.hash ||
      !(dashscopeHosts.has(url.hostname) || workspaceHost.test(url.hostname))) return null;
  const path = url.pathname.replace(/\/+$/, '');
  if (connection.provider === 'anthropic' ? !['/apps/anthropic', '/apps/anthropic/v1'].includes(path)
      : path !== '/compatible-mode/v1') return null;
  return profile;
}

export function capabilityReadNote(report) {
  const message = report?.message || '';
  // This legacy positive HTTP response contains no reasoning fields. Keep
  // permission, network, credential and other concrete errors visible verbatim.
  if (message.startsWith('未获得明确的能力元数据')) return '模型服务未公布推理档位。';
  return message;
}

export function capabilitySettingText(report, profile) {
  const levels = report.levels ?? profile?.levels;
  const modes = Array.isArray(report.thinking_modes) ? report.thinking_modes : [];
  if (!levels?.length && report.reasoning_control === 'toggle') {
    const names = {enabled:'开启', disabled:'关闭', adaptive:'自适应', auto:'自动'};
    return modes.length ? '思考模式 ' + modes.map(mode=>names[mode] || mode).join(' / ') : '支持切换思考模式。';
  }
  if (!levels?.length && report.reasoning_control === 'fixed') return '模型使用固定的推理模式。';
  if (!levels?.length && report.reasoning_control === 'none') return '该型号没有可选的推理强度。';
  if (!levels) return '';
  if (!levels.length) return '服务明确声明没有可选的推理档位。';
  const defaultLevel = report.default_level ?? profile?.defaultLevel;
  return '推理强度 ' + levels.join(' / ') + (defaultLevel ? '（默认 ' + defaultLevel + '）' : '');
}

const docsHosts = new Set(['help.aliyun.com','www.alibabacloud.com','docs.qwencloud.com',
  'developers.openai.com','platform.openai.com','api-docs.deepseek.com','platform.claude.com',
  'docs.claude.com','docs.anthropic.com','platform.kimi.com','platform.kimi.ai','platform.moonshot.cn',
  'platform.moonshot.ai','docs.bigmodel.cn','docs.z.ai','docs.siliconflow.cn','docs.siliconflow.com','openrouter.ai',
  'aistudio.google.com','ai.google.dev','docs.x.ai','docs.mistral.ai']);

export function reasoningSourceLink(report, profile) {
  const href = profile?.url || report?.source_url;
  if (!href) return null;
  try {
    const url = new URL(href);
    if (url.protocol !== 'https:' || !docsHosts.has(url.hostname) || url.username || url.password || url.port) return null;
    if (url.search || url.hash && url.hash.length > 180) return null;
    return {url:url.href, label:profile ? '百炼官方文档 ↗' : '官方说明 ↗'};
  } catch { return null; }
}
