"""A constrained stage classifier; it can name a declared stage but cannot submit actions."""
import asyncio
import json
import time
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from .costing import calculate_call_cost
from .pricing import quote_for_call
from .telemetry import usage_tokens, utc_now


class Classification(BaseModel):
    model_config=ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    stage_id: str = Field(min_length=1,max_length=96)
    confidence: float = Field(ge=0,le=1)
    reason: str = Field(max_length=240)


async def recognize(episode, observation, stages):
    from openai import AsyncOpenAI
    from .workspace_network import workspace_proxy_enabled
    import httpx
    model=episode.version['recognizer']
    settings=episode.version['config']['router']
    quote=await quote_for_call({'provider':model['provider'],'model':model['model'],'base_url':model['endpoint']})
    call={'call_id':uuid4().hex,'round':episode.observation_id,'phase':'subtask_recognition',
          'model':model['model'],'provider':model['provider'],'harness':'workbench','billing_scope':'self',
          'status':'running','started_at':utc_now(),'pricing':quote,'trace_id':episode.log.id,
          'decision_id':episode.state['decision_id']}
    start=time.monotonic()
    episode.log.begin_inference(call,start)
    try:
        context={'task':episode.instruction,'stages':[{k:s[k] for k in ('id','name','match')} for s in stages],
                 'last_segments':[{k:r.get(k) for k in ('stage_id','executor','confirmed','status')} for r in episode.rows[-5:]],
                 'remaining_commands':episode.remaining_actions(),'remaining_wall_s':max(0,episode.deadline-start)}
        content=[{'type':'text','text':json.dumps(context,ensure_ascii=False)}]
        for camera in observation.get('cameras',[]):
            content.append({'type':'text','text':camera['name']})
            content.append({'type':'image_url','image_url':{'url':'data:image/jpeg;base64,'+camera['image_base64']}})
        timeout=min(settings['timeoutMs']/1000,episode.deadline-start)
        if timeout<=0: raise TimeoutError('阶段识别墙钟预算已耗尽。')
        async with asyncio.timeout(timeout), httpx.AsyncClient(trust_env=workspace_proxy_enabled(),timeout=timeout) as http:
            async with AsyncOpenAI(base_url=model['endpoint'],api_key=episode.credentials['@recognizer'],
                                   http_client=http,timeout=timeout,max_retries=0) as client:
                response=await client.chat.completions.create(model=model['model'],messages=[
                    {'role':'system','content':settings['prompt']+'\nSelect a listed stage_id using only the supplied observations. Return JSON with stage_id, confidence (0..1), and a brief public reason.'},
                    {'role':'user','content':content}],temperature=settings['temperature'],max_tokens=settings['maxTokens'],
                    response_format={'type':'json_object'})
        call['usage']=response.usage.model_dump() if response.usage else None
        call.update(usage_tokens(call['usage']))
        result=Classification.model_validate_json(response.choices[0].message.content or '')
        if result.stage_id not in {s['id'] for s in stages}: raise ValueError('识别模型返回了未声明的阶段。')
        call['status']='complete'
        return result
    except asyncio.CancelledError:
        call.update(status='cancelled',error_type='cancelled')
        raise
    except TimeoutError:
        call.update(status='timeout',error_type='timeout')
        raise
    except Exception as exc:
        call.update(status='error',error_type=type(exc).__name__)
        raise
    finally:
        if call['status']=='running': call['status']='error'
        call.update(ended_at=utc_now(),inference_s=time.monotonic()-start)
        call['cost']=calculate_call_cost(call,quote)
        episode.log.end_inference(call)
