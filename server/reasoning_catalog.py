"""Documented effort controls for exact model, protocol and official service combinations."""
import re
from urllib.parse import urlsplit


QWEN = 'https://help.aliyun.com/zh/model-studio/'
DEEPSEEK = 'https://api-docs.deepseek.com/guides/thinking_mode/'
CLAUDE = 'https://platform.claude.com/docs/en/build-with-claude/effort'
OPENAI = 'https://developers.openai.com/api/docs/models'
GEMINI = 'https://aistudio.google.com/docs/openai'
GROK = 'https://docs.x.ai/developers/model-capabilities/text/reasoning'
MISTRAL = 'https://docs.mistral.ai/inference/conversations/reasoning'
_DASH_HOSTS = {'dashscope.aliyuncs.com', 'dashscope-intl.aliyuncs.com', 'dashscope-us.aliyuncs.com',
               'cn-hongkong.dashscope.aliyuncs.com'}
_DASH_DOMAIN = re.compile(r'[a-z0-9-]+\.(?:cn-beijing|ap-southeast-1|ap-northeast-1|eu-central-1|us-east-1|cn-hongkong)\.maas\.aliyuncs\.com')
_QWEN38 = {'qwen3.8-max', 'qwen3.8-max-0902', 'qwen3.8-flash', 'qwen3.8-2.4t-a95b', 'qwen3.8-27b'}
_CLAUDE5 = {'claude-fable-5-2','claude-mythos-5-2','claude-fable-5-1','claude-mythos-5-1',
            'claude-fable-5','claude-mythos-5','claude-opus-5-5','claude-opus-5','claude-opus-4-8',
            'claude-opus-4-7','claude-sonnet-5-5','claude-sonnet-5','claude-haiku-5-5'}
_CLAUDE4 = {'claude-opus-4-6', 'claude-sonnet-4-6', 'claude-mythos-preview'}


def official_service(provider, base):
    try:
        parsed = urlsplit(base)
        if (parsed.scheme != 'https' or parsed.port not in (None,443) or parsed.username or
                parsed.password or parsed.query or parsed.fragment): return None
    except (ValueError, TypeError): return None
    host, path = parsed.hostname or '', parsed.path.rstrip('/')
    if host=='api.openai.com' and path in ('','/v1') and provider in ('compatible','openai'): return 'openai'
    if host=='api.anthropic.com' and path in ('','/v1') and provider=='anthropic': return 'anthropic'
    if host=='api.deepseek.com' and ((provider in ('compatible','openai') and path in ('','/v1'))
                                   or (provider=='anthropic' and path in ('/anthropic','/anthropic/v1'))): return 'deepseek'
    if host in _DASH_HOSTS or _DASH_DOMAIN.fullmatch(host):
        if provider in ('compatible','openai') and path=='/compatible-mode/v1': return 'qwen'
        if provider=='anthropic' and path in ('/apps/anthropic','/apps/anthropic/v1'): return 'qwen'
    if host=='api.x.ai' and path=='/v1' and provider in ('compatible','openai'): return 'xai'
    if provider != 'compatible': return None
    return {('api.moonshot.cn','/v1'):'kimi', ('api.moonshot.ai','/v1'):'kimi-intl',
            ('open.bigmodel.cn','/api/paas/v4'):'zhipu', ('api.z.ai','/api/paas/v4'):'zhipu-intl',
            ('generativelanguage.googleapis.com','/v1beta/openai'):'gemini', ('api.mistral.ai','/v1'):'mistral',
            ('api.siliconflow.cn','/v1'):'siliconflow', ('openrouter.ai','/api/v1'):'openrouter'}.get((host,path))


def documented_capabilities(settings, resolved_model=None):
    provider, model = settings['provider'], resolved_model or settings['model']
    service = official_service(provider,settings['base_url'])
    toggle = ['enabled','disabled']

    def profile(url, levels=None, default=None, modes=()):
        return {'source':'official_docs','source_url':url,'verified':True,'reasoning_supported':True,
                'levels':levels.split() if levels else None,'default_level':default,'thinking_modes':list(modes)}

    if service=='openai' and model in ('gpt-6.2-astra','gpt-6.2-sol'):
        return profile(OPENAI,'low medium high xhigh max')
    if service=='gemini' and model in ('gemini-4-neon','gemini-4-hydrogen'):
        # The compatibility API explicitly maps minimal and low to the same native level.
        return {**profile(GEMINI,'minimal low medium high xhigh',modes=['enabled']),
                'level_aliases':{'minimal':'low'}}
    if service=='xai':
        if model=='grok-4.5': return profile(GROK,'low medium high','high',['enabled'])
        if model in ('grok-4.6','grok-4.7'): return profile(GROK,'low medium high xhigh','high',['enabled'])
    if service=='mistral':
        if model in ('mistral-large-4','mistral-large-4-0'): return profile(MISTRAL,'low medium high','high')
        if model in ('mistral-small-2603','mistral-medium-3-5'): return profile(MISTRAL,'none high')
        if model in ('zai-glm-5-3','zai-glm-5-3-flash'): return profile(MISTRAL,'low high max',modes=['enabled'])
    if service=='anthropic':
        if model in _CLAUDE5:
            default='medium' if model in ('claude-opus-5-5','claude-haiku-5-5') else 'high'
            return profile(CLAUDE,'low medium high xhigh max',default)
        if model in _CLAUDE4: return profile(CLAUDE,'low medium high max','high')
        if model=='claude-opus-4-5': return profile(CLAUDE,'low medium high','high')
    if service=='deepseek' and model in ('deepseek-flash','deepseek-v4-pro'):
        return profile(DEEPSEEK,'low high max','high',toggle)
    if service=='qwen':
        chat=QWEN+'qwen-api-via-openai-chat-completions'
        responses=QWEN+'qwen-api-via-openai-responses'
        if model=='qwen4-max': return profile(QWEN+'qwen4-max','low high xhigh','high',toggle)
        if model in _QWEN38 or model=='qwen3.8-omni-flash' and provider=='compatible':
            modes=['enabled'] if model=='qwen3.8-2.4t-a95b' else toggle
            if provider=='compatible': return profile(chat,'low medium xhigh','xhigh',modes)
            if provider=='openai': return profile(responses,'low medium xhigh','xhigh',modes)
        if provider in ('compatible','openai'):
            url=chat if provider=='compatible' else responses
            if model=='glm-5.3': return profile(url,'low high max','max',['enabled'])
            if model in ('deepseek-v4.1-flash','deepseek-v4-flash-0731','deepseek-v4-pro-0813'):
                return profile(url,'low high max','high',toggle)
            if model in ('glm-5.2','deepseek-v4-pro'): return profile(url,'high max','high',toggle)
    if service in ('kimi','kimi-intl') and model in ('kimi-k3.1-pro','kimi-k3'):
        host='platform.kimi.ai' if service=='kimi-intl' else 'platform.kimi.com'
        return profile('https://'+host+'/docs/guide/use-thinking-models','low high max','max',['enabled'])
    if service in ('zhipu','zhipu-intl'):
        cn=service=='zhipu'
        if model=='glm-5.3':
            url='https://docs.bigmodel.cn/cn/guide/models/text/glm-5.3' if cn else 'https://docs.z.ai/guides/llm/glm-5.3'
            return profile(url,'low high max','max',['enabled'])
        url='https://docs.bigmodel.cn/cn/guide/capabilities/thinking-mode' if cn else 'https://docs.z.ai/guides/capabilities/thinking-mode'
        if model in ('glm-5.2','glm-5.1','glm-5','glm-4.7'): return profile(url,modes=toggle)
        if model=='glm-5.3-flash': return profile(url,modes=['enabled'])
    if service=='siliconflow' and model in ('Pro/deepseek-ai/DeepSeek-V4','deepseek-ai/DeepSeek-V4-Flash','Pro/zai-org/GLM-5.2'):
        return profile('https://docs.siliconflow.cn/docs/api/chat-completions-post','high max','high')
    return None


def describe_control(report):
    if report.get('levels'): control='effort'
    elif report.get('reasoning_supported') is False: control='none'
    elif len(report.get('thinking_modes',()))>1: control='toggle'
    elif len(report.get('thinking_modes',()))==1: control='fixed'
    elif report.get('levels')==[] and report.get('reasoning_supported') is True: control='fixed'
    else: control='unspecified'
    return {**report,'reasoning_control':control}
