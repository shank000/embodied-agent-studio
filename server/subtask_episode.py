"""One Lab Worker and one native recorder per routed episode.

Child controllers retain their own inference log. A lease serializes commands on
the *same* worker. Returning a command is not evidence that motion completed.
"""
import asyncio
from copy import deepcopy
import json
import math
import random
import time

from pydantic import SecretStr

from .lab_store import digest
from .repair import secret_values, redact
from .runlog import RunLog, run_folder
from .task_verification import environment_stop

MOTION = {'arm_step','move_tcp','native_action','policy_chunk'}
PASSIVE = {'observe','pause','checkpoint','verify_task','stop','render_suspend','run_limits','select_robot'}


class BoundaryError(RuntimeError):
    """A lost ownership or cancellation acknowledgement ends the entire episode."""


def same_scene(state, identity):
    return state.get('ready') is True and tuple(state.get(k) for k in ('session_id','generation','model','scene_id','seed')) == identity


class SegmentLease:
    def __init__(self, episode, limit):
        self.episode = episode
        self.limit = limit
        self.lock = episode.worker.lock
        self.valid = True
        self.submitted = self.confirmed = 0
        self.pending = False
        self.command_time = None
        self.waiting = None
        self.guard = asyncio.Lock()
        self.deadline = None
        self.uncertain = False

    @property
    def snapshot(self): return self.episode.worker.snapshot

    @property
    def failure(self): return self.episode.worker.failure

    def read_receipt(self):
        state = self.episode.read()
        if not same_scene(state,self.episode.identity): raise BoundaryError('执行中仿真会话或场景代次改变。')
        task_status = state.get('task',{}).get('status')
        if self.pending and state.get('time',0) > self.command_time and task_status in ('complete','failed','error','cancelled','stopped'):
            self.pending = False
            if task_status == 'complete':
                self.confirmed += 1
        return state

    async def execute(self, command):
        action = command['action']
        async with self.guard:
            if action in ('record_start','record_stop'):
                # Child finalizers may call this after their lease expires. Only
                # the parent starts or stops the shared recorder.
                return {'episode_recording':self.episode.log.id}
            if not self.valid or self.episode.lease is not self:
                raise BoundaryError('执行段已释放，拒绝迟到的命令。')
            state = self.read_receipt()
            if action not in MOTION | PASSIVE: raise ValueError('当前执行段不允许此仿真命令。')
            if action in MOTION:
                if (self.episode.cancelled() or time.monotonic() >= self.deadline or
                        self.episode.remaining_sim(state) <= 0 or self.episode.remaining_actions() <= 0):
                    raise ValueError('执行预算已结束。')
                if command.get('generation') != self.episode.identity[1]:
                    raise BoundaryError('动作引用过期的场景观察。')
                if self.submitted >= self.limit or self.pending:
                    raise ValueError('等待上一动作确认或执行段交接。')
            if action=='run_limits':
                remaining=self.episode.remaining_sim(state)
                if remaining<=0: raise ValueError('共享仿真时长已用尽。')
                command={**command,'duration_s':min(command['duration_s'],remaining)}
            # If a caller is cancelled, keep the queue fence until this command's
            # receipt or the native stop barrier. No candidate retries an unknown action.
            if self.waiting is not None:
                raise BoundaryError('前一条命令尚待确认。')
            operation = self.waiting = asyncio.create_task(self.episode.worker.execute(command))
            if action in MOTION:
                self.submitted += 1
                self.episode.actions += 1
                self.command_time = state['time']
            try:
                response = await asyncio.shield(operation)
                if action in MOTION: self.pending = True
                return response
            except (TimeoutError,ConnectionError):
                if action in MOTION: self.uncertain = True
                raise
            finally:
                if operation.done(): self.waiting = None


class RoutedEpisode:
    def __init__(self, worker, version, credentials, spec, task, item, cancelled=lambda:False):
        self.worker, self.version, self.credentials = worker, version, credentials
        self.spec, self.instruction, self.item, self.cancelled = spec,task,item,cancelled
        self.task = self.lease = self.child = None
        self.actions = self.observation_id = 0
        self.reserved_usd = 0.
        self.rows = []
        self.state = {'active':False,'status':'idle','round':0}
        self.secrets = secret_values(credentials)

    def read(self):
        with self.worker.lock: return deepcopy(self.worker.snapshot)

    def snapshot(self): return dict(self.state)

    def remaining_sim(self,state):
        # max_steps is the high-level decision/command budget enforced by remaining_actions();
        # do not conflate it with 25 Hz physics substeps in state['steps'].
        return self.spec['max_sim_time_s'] - (state['time']-self.initial['time'])

    def remaining_actions(self): return self.spec['max_steps']-self.actions

    def can_afford(self, amount):
        cap=self.version['config']['subtask']['maxCost']
        if cap is None: return True
        return self.version.get('budgetMode')=='planning_estimate' and cap>0 and amount<=cap-self.reserved_usd+1e-12

    def reserve_estimate(self, amount):
        if not self.can_afford(amount): return False
        if self.version['config']['subtask']['maxCost'] is not None: self.reserved_usd+=amount
        return True

    async def start(self):
        self.initial = self.read()
        self.identity = tuple(self.initial.get(k) for k in ('session_id','generation','model','scene_id','seed'))
        if not all(v is not None for v in self.identity): raise ValueError('仿真缺少回合或场景标识。')
        settings=self.version['config']['subtask']
        if settings['maxCost'] is not None and self.version.get('budgetMode')!='planning_estimate':
            raise ValueError('当前计算费用无可验证的硬上界，已阻止金额封顶运行。')
        self.started = time.monotonic()
        wall_s = self.spec['max_wall_time_s']
        if settings['maxLatencyMs'] is not None: wall_s=min(wall_s,settings['maxLatencyMs']/1000)
        self.deadline=self.started+wall_s
        self.log = RunLog('subtask_router',{'method_id':self.spec['method_id'],'route_version':self.version['id'],
            'task':self.instruction,'robot':self.initial['model'],'backend':self.initial['backend'],
            'scene_id':self.initial['scene_id'],'seed':self.initial['seed'],'session_id':self.identity[0]},
            secrets=self.secrets,record_video=self.spec['record_video'],video_fps=1.)
        self.state.update(active=True,status='observing',run_id=self.log.id)
        self.task = asyncio.create_task(self.run())

    async def stop(self):
        if self.task and not self.task.done():
            self.task.cancel()
            try: await self.task
            except asyncio.CancelledError: pass

    async def observe(self):
        observation = await self.worker.execute({'action':'observe'})
        if not same_scene(self.read(),self.identity) or observation.get('generation') != self.identity[1]:
            raise BoundaryError('最新观察与本回合场景不匹配。')
        backend_meta = self.initial.get('backend',{})
        if backend_meta.get('action_mode')=='native' or (
                backend_meta.get('engine_id')=='robodojo' and ('robots' in observation or 'control_capabilities' in observation)):
            cameras={c.get('name') for c in observation.get('cameras',[]) if c.get('image_base64')}
            arms=observation.get('robots',[])
            if (observation.get('robot')!='arx_x5' or cameras!={'head','left_wrist','right_wrist'} or
                    len(arms)!=2 or any(len(a.get('actuators',[]))!=7 for a in arms) or
                    observation.get('control_capabilities',{}).get('arm_step')!='synchronized'):
                raise BoundaryError('实测相机、本体或同步关节契约与冻结版本不匹配。')
        self.observation_id += 1
        handle = self.log.save_observation(observation,self.observation_id)
        self.log.write('observation', {'round':self.observation_id,'observation':handle})
        # The selector only consumes camera pixels and declared public evidence.
        self.observation=observation
        return observation

    async def close_segment(self, lease, child):
        # Invalidate before awaiting shutdown. Cancellation cannot grant an old
        # controller a last action while its subprocess or tools are unwinding.
        lease.valid = False
        if lease.waiting is not None:
            try: await asyncio.wait_for(asyncio.shield(lease.waiting),65)
            except Exception as exc: raise BoundaryError('执行命令缺少确定回执，终止交接。') from exc
        if child is not None:
            await asyncio.wait_for(child.stop(),90)
        await self.worker.execute({'action':'stop'})
        state = lease.read_receipt()
        if state.get('paused') is not True or state.get('task',{}).get('status') in ('running','settling'):
            raise BoundaryError('仿真器尚未确认动作停止。')
        if lease.uncertain: raise BoundaryError('动作提交结果不确定，已确认停止并终止本回合。')
        # Record the fresh post-stop observation *before* a new owner is created.
        await self.observe()
        self.log.write('subtask_release',{'decision_id':self.state.get('decision_id'),'lease':len(self.rows),
                       'session_id':self.identity[0],'generation':self.identity[1],
                       'observation_id':self.observation_id,'paused':True,'confirmed_commands':lease.confirmed})
        self.child = self.lease = None
        return state

    def controller(self, key, lease, stage, remaining):
        from .agent import AgentController, AgentStart
        from .composition import CompositionController
        from .lab_methods import agent_config
        from .policy import PolicyController, PolicyConfig, PolicyStart
        binding=self.version['bindings'][key]
        r,creds=binding['recipe'],self.credentials.get(key,{})
        goal=self.instruction+'\nCurrent declared segment: '+stage['name']
        policy = (PolicyConfig(**{**r['policy'],'api_key':SecretStr(creds.get('policy_api_key',''))})
                  if r.get('policy') else None)
        if r['mode']=='agent':
            controller=AgentController(lease)
            controller.config=agent_config(r['agent'],creds)
            if policy:
                controller.policy_config_resolver=lambda kind:policy if kind==policy.kind else None
            goal+=f'\nThis control segment allows {lease.limit} motion command(s). Use the current observation and the native robot tools to act on the segment goal. The next executor handles subsequent segments.'
            start=AgentStart(task=goal,max_sim_time_s=remaining,max_environment_steps=self.remaining_actions(),record_video=False)
        elif r['mode']=='policy':
            controller=PolicyController(lease)
            controller.configure(policy)
            start=PolicyStart(kind=policy.kind,task=goal,max_sim_time_s=remaining,
                              one_chunk=lease.limit==1,record_video=False)
        elif r['mode']=='hybrid':
            mid=binding['method_id']
            composition={**r,'controller':{k:value for k,value in r.get('controller',{}).items()
                                           if k not in ('workflow','initial_state_evidence')}}
            controller=CompositionController(lease,method_resolver=lambda _:composition,runtime_credentials={mid:creds},
                                             agent_config_resolver=agent_config)
            start={'method_id':mid,'task':goal,'max_steps':self.remaining_actions(),
                   'max_sim_time_s':remaining,'max_wall_time_s':max(1,self.deadline-time.monotonic()),'record_video':False}
        else: raise ValueError('未知执行类型。')
        return controller,start

    async def attempt(self,key, candidate,stage,phase):
        lease=self.lease=SegmentLease(self,min(self.remaining_actions(),self.version['actionsPerSegment']))
        now=time.monotonic()
        lease.deadline=min(self.deadline, now+candidate['timeoutMs']/1000)
        row={'executor':key,'phase':phase,'stage_id':stage['id'],'method_id':self.version['bindings'][key]['method_id'],
             'decision_id':self.state.get('decision_id'),'generation':self.identity[1],
             'lease':len(self.rows)+1,'input_observation':self.observation_id,'session_id':self.identity[0]}
        before_native=(self.read().get('evaluation',{}).get('values') or {}).get('action_count')
        self.rows.append(row)
        status='blocked'
        child=None
        try:
            self.log.write('subtask_grant',row)
            remaining=self.remaining_sim(self.read())
            if remaining<1:
                status='budget'
                return status
            child,start=self.controller(key,lease,stage,remaining)
            self.child=child
            async with asyncio.timeout_at(asyncio.get_running_loop().time()+max(0,lease.deadline-time.monotonic())):
                await child.start(start)
                while True:
                    state=lease.read_receipt()
                    if self.cancelled(): raise asyncio.CancelledError
                    if environment_stop(state): status='terminal'; break
                    if lease.confirmed>=lease.limit: status='boundary'; break
                    if self.remaining_sim(state)<=0: status='budget'; break
                    child_state=child.snapshot()
                    if not child_state.get('active'):
                        if child_state.get('status') in ('error','interrupted'):
                            status='error'
                            row['reason']=redact(child_state.get('message') or '执行器异常结束。',self.secrets)[:500]
                        break
                    await asyncio.sleep(.05)
        except TimeoutError: status='timeout'
        except BoundaryError: raise
        except Exception as exc:
            status='error'
            row['reason']=redact(str(exc),self.secrets)[:500]
        finally:
            try:
                state=await self.close_segment(lease,child)
            except Exception as exc:
                row['status']='unconfirmed_stop'
                raise BoundaryError('未取得控制权释放回执。') from exc
            finally:
                if child:
                    summary=child.snapshot()
                    row.update(run_id=summary.get('run_id'),child_status=summary.get('status'))
                    if summary.get('status') in ('error','blocked'): row['reason']=redact(summary.get('message',''),self.secrets)[:500]
                row.update(submitted=lease.submitted,confirmed=lease.confirmed,
                           elapsed_s=time.monotonic()-now,output_observation=self.observation_id)
                native=(self.read().get('evaluation',{}).get('values') or {}).get('action_count')
                row['native_action_count']=native-before_native if isinstance(native,int) and isinstance(before_native,int) else None
                row.setdefault('status',status)
                self.log.write('subtask_attempt',row)
        return status

    async def run(self):
        v=self.version
        settings=v['config']['subtask']
        candidates={e['id']:e for e in settings['executors']}
        rng=random.Random(digest([v['samplingSeed'],self.item['seed'],self.item.get('repeat_index',1)]))
        recording=False
        try:
            await self.worker.execute({'action':'record_start','log':self.log})
            recording=True
            await self.observe()
            available=[s for s in settings['stages'] if s['enabled']]
            rounds=self.spec['max_steps'] if v.get('recognizer') else len(available)
            if v.get('decisionLimit') is not None:
                rounds=min(rounds,v['decisionLimit'])
            for i in range(1,rounds+1):
                if self.cancelled(): raise asyncio.CancelledError
                if environment_stop(self.read()): self.state.update(status='finished'); break
                if self.remaining_actions()<=0 or self.remaining_sim(self.read())<1 or time.monotonic()>=self.deadline:
                    self.state.update(status='limit',message='已到回合共享预算。'); break
                self.state.update(round=i,decision_id=f'{self.log.id}:segment:{i}')
                score,reason=1.,'预声明的执行段'
                if v.get('recognizer'):
                    from .subtask_recognition import recognize
                    model=next(m for m in v['config']['models'] if m['id']==v['config']['router']['modelId'])
                    if not self.reserve_estimate(model['estimatedCost']):
                        self.state.update(status='limit',message='剩余选路估算预算不足以调用阶段识别模型。')
                        break
                    decision=await recognize(self,self.observation,available)
                    stage=next(s for s in available if s['id']==decision.stage_id)
                    score,reason=decision.confidence,decision.reason
                else:
                    stage=available[i-1]
                self.state.update(round=i,status='routing',message=stage['name'])
                eligible=[k for k in stage['primaryIds'] if candidates[k]['enabled'] and score>=stage['confidenceThreshold']]
                sample_pool=None
                if v['strategy']=='seeded_random':
                    wall_left=max(0,self.deadline-time.monotonic())*1000
                    sample_pool=[k for k in eligible if self.can_afford(candidates[k]['estimatedCost'])
                                 and candidates[k]['estimatedLatencyMs']<=wall_left]
                    eligible=list(sample_pool)
                    rng.shuffle(eligible)
                if v['strategy']=='fixed': eligible=eligible[:1]
                fallback=[k for k in stage['fallbackIds'] if candidates[k]['enabled']]
                self.log.write('subtask_decision',{'round':i,'decision_id':self.state['decision_id'],'session_id':self.identity[0],
                    'stage_id':stage['id'],'stage_source':'vision_model' if v.get('recognizer') else 'declared_plan',
                    'confidence':score,'reason':reason,
                    'input_observation':self.observation_id,'eligible':eligible,'fallback':fallback,'strategy':v['strategy'],
                    'selection_probability':1/len(sample_pool) if sample_pool else None,
                    'remaining_wall_s':max(0,self.deadline-time.monotonic()),'remaining_actions':self.remaining_actions()})
                outcome='estimate_budget' if sample_pool==[] and any(
                    candidates[k]['enabled'] and not self.can_afford(candidates[k]['estimatedCost']) for k in stage['primaryIds']) else 'blocked'
                for phase,ids in [('primary',eligible),('fallback',fallback)]:
                    for key in ids:
                        if self.cancelled(): raise asyncio.CancelledError
                        if environment_stop(self.read()): outcome='terminal'; break
                        if self.remaining_actions()<=0 or time.monotonic()>=self.deadline or self.remaining_sim(self.read())<1:
                            outcome='budget'; break
                        allowed_ms=max(0,self.deadline-time.monotonic())*1000
                        if candidates[key]['estimatedLatencyMs']>allowed_ms:
                            self.log.write('subtask_skipped',{'decision_id':self.state['decision_id'],'stage_id':stage['id'],'executor':key,'phase':phase,
                                'reason':'预计执行耗时超过剩余墙钟','estimated_ms':candidates[key]['estimatedLatencyMs'],
                                'remaining_ms':allowed_ms})
                            continue
                        if not self.reserve_estimate(candidates[key]['estimatedCost']):
                            self.log.write('subtask_skipped',{'decision_id':self.state['decision_id'],'stage_id':stage['id'],'executor':key,'phase':phase,
                                'reason':'剩余选路估算预算不足','reserved_usd':self.reserved_usd,
                                'candidate_estimate_usd':candidates[key]['estimatedCost']})
                            outcome='estimate_budget'
                            continue
                        outcome=await self.attempt(key,candidates[key],stage,phase)
                        if phase=='primary' or outcome in ('terminal','boundary','budget'): break
                    if outcome in ('terminal','boundary','budget'): break
                if outcome!='boundary':
                    status={'terminal':'finished','budget':'limit','timeout':'limit','estimate_budget':'limit','error':'error'}.get(outcome,'blocked')
                    message={'timeout':'执行段墙钟已到，已停止执行器并取得仿真回执。','estimate_budget':'剩余选路估算预算不足。','budget':'回合共享预算已到。',
                             'terminal':'环境已给出终止信号。'}.get(outcome)
                    self.state.update(status=status,message=message or (self.rows[-1].get('reason') if self.rows else None) or '候选未能完成当前执行段。')
                    break
            else:
                if environment_stop(self.read()):
                    self.state.update(status='finished',message='环境已给出终止信号。')
                elif v.get('recognizer') or rounds<len(available):
                    self.state.update(status='limit',message='已到本回合选路决策上限。')
                else:
                    self.state.update(status='finished',message='已到声明阶段末尾，整任务结果由环境验收。')
        except asyncio.CancelledError:
            self.state.update(status='stopped',message='路由回合已取消。')
            raise
        except Exception as exc:
            self.state.update(status='error',message=redact(str(exc),self.secrets)[:650])
        finally:
            try:
                await self.worker.execute({'action':'stop'})
                if recording: await self.worker.execute({'action':'record_stop'})
            finally:
                state=self.read()
                self.state['active']=False
                final_eval=state.get('evaluation')
                sim_time_s=round(max(0.,float(state.get('time',0) or 0)-float(self.initial.get('time',0) or 0)),4)
                final_metrics={'evaluation':final_eval,'sim_time_s':sim_time_s}
                if isinstance(final_eval,dict) and isinstance(final_eval.get('success'),bool):
                    final_metrics['success']=final_eval['success']
                self.log.write('task_evaluation',{'phase':'final','evaluation':final_eval})
                self.log.finish({**self.state,'rows':self.rows,'evaluation':final_eval,'metrics':final_metrics,
                                 'route_budget':{'mode':v.get('budgetMode','verified_total'),'cap_usd':settings['maxCost'],
                                                 'reserved_estimate_usd':self.reserved_usd if settings['maxCost'] is not None else None},
                                 'episode_cost':{'coverage':'partial','unknown':['local_gpu','local_cpu'],
                                                 'total_usd':None},'command_count':self.actions})
