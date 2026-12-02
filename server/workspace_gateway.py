"""Authenticated workspace ingress. Identity never comes from a browser ID/header.

Run this new service on loopback; the original maintainer backend stays alive.
Guests are routed exclusively to the root launcher's isolated containers.
"""
import asyncio
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .access_gateway import AccessSettings, COOKIE, create_app as legacy_login, is_lan_origin, trusted_client_peer
from .state_timing import StateRequestTimingMiddleware, backend_timing_headers
from .loading import LoadingState
from .community import attach_community
from .lab_reference_discovery import ReferenceDiscovery
from .maintenance import Monitor, Presence
from .workspace_auth import GUEST_COOKIE, DEVICE_COOKIE, RECOVERY_COOKIE, IdentityStore
from .workspace_runtime import WorkspaceManager, RuntimeUnavailable

ROOT = Path(__file__).resolve().parents[1]
HOP = {'connection','keep-alive','proxy-authenticate','proxy-authorization','te','trailer','transfer-encoding','upgrade','host','content-length','accept-encoding'}
FORGED = {'x-workspace-id','x-tieract-workspace','x-tieract-role','x-role','x-backend-url','x-user-id'}
IMMUTABLE_STATIC_PREFIXES = ('/assets/', '/models/')
REVALIDATED_STATIC_PREFIXES = ('/login/assets/', '/portal/assets/')
HASHED_ASSET_NAME = re.compile(r'-[0-9a-f]{8,}\.[A-Za-z0-9]+$')
STREAM_SESSION_CHECK_INTERVAL_S = 1.5
RECOVERY_START = '/login/workspace-recovery/start'
RECOVERY_FINISH = '/login/workspace-recovery/finish'
RECOVERY_APPROVE = '/api/workspace/recovery/approve'


def create_app(settings=None, *, directory=None, manager=None, transport=None, monitor=None):
    settings = settings or AccessSettings.from_file()
    directory = Path(directory or os.environ.get('TIERACT_GATEWAY_DATA', ROOT/'.runtime/workspace-gateway'))
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    identities = IdentityStore(directory/'identities.sqlite', settings)
    manager = manager or WorkspaceManager(eligible=identities.workspace_active)
    presence = Presence()
    monitor = monitor or Monitor(ROOT, settings.origin)
    reference_discovery = ReferenceDiscovery()
    client = httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(700,connect=5), transport=transport)
    auth_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=legacy_login(settings)), base_url='http://login')
    failures = OrderedDict()
    operations = {}  # Contains scene-selection payloads only, never model credentials.
    load_requests = {}  # Bounded idempotency history; an older ID must not run again.
    login_root = Path(os.environ.get('TIERACT_LOGIN_ROOT', ROOT/'web/login'))
    portal_root = Path(os.environ.get('TIERACT_PORTAL_ROOT', ROOT/'web/portal'))

    @asynccontextmanager
    async def lifespan(app):
        monitor.start(); manager.run(); await reference_discovery.start()
        yield
        # Do not stop existing workspace containers when the ingress is maintained.
        await reference_discovery.close()
        await monitor.close(); await manager.close()
        await client.aclose(); await auth_client.aclose()

    app = FastAPI(lifespan=lifespan, openapi_url=None, docs_url=None, redoc_url=None)
    app.add_middleware(StateRequestTimingMiddleware, stage='gateway')
    app.state.identities, app.state.manager, app.state.presence = identities, manager, presence
    app.state.operations = operations

    lan_origin = is_lan_origin(settings.origin)

    def error(detail, code=400, **fields):
        return JSONResponse({'detail':detail, **fields}, code)

    def session_alive(request,identity):
        current=identities.resolve(request)
        return bool(current and current.role==identity.role and current.workspace_id==identity.workspace_id)

    async def session_alive_async(request, identity):
        if not identities.remaining():
            return False
        return await asyncio.to_thread(session_alive, request, identity)

    def client_peer(request):
        return trusted_client_peer(request, lan_origin=lan_origin)

    def bucket(request, suffix='auth', *, address_override=None):
        address = (address_override or client_peer(request), suffix)
        values = failures.setdefault(address, deque()); failures.move_to_end(address)
        while values and time.monotonic()-values[0] >= 60: values.popleft()
        if len(failures)>2048: failures.popitem(last=False)
        return values

    def recovery_guard(request, operation, limit, identity=None):
        if request.headers.get('origin') != settings.origin:
            return error('恢复请求来源无效，请从平台页面重新打开。',403)
        if request.state.identity and request.state.identity.role=='maintenance':
            return error('跨浏览器恢复仅适用于访客工作区。',403)
        if not identities.remaining():
            return error('本次访问已结束。',410)
        peer = client_peer(request)
        attempts=[bucket(request,'recovery-'+operation,address_override=peer)]
        if identity:
            attempts.append(bucket(request,'recovery-workspace',address_override=identity.workspace_id))
        if any(len(values)>=limit for values in attempts):
            return error('恢复请求较多，请等待一分钟后重试。',429)
        for values in attempts: values.append(time.monotonic())
        return None

    @app.middleware('http')
    async def boundary(request, call_next):
        if FORGED.intersection(request.headers) or {'workspace_id','backend_url','tieract_role'}.intersection(request.query_params):
            return error('工作区仅由安全会话确定，不能指定工作区或身份。', 400)
        if request.headers.get('authorization','').startswith('Basic '):
            attempts = bucket(request)
            if len(attempts)>=10: return error('尝试次数较多，请等待一分钟后重试。',429)
            identity = await asyncio.to_thread(identities.resolve, request)
            if not identity or identity.role != 'maintenance': attempts.append(time.monotonic())
        else: identity = await asyncio.to_thread(identities.resolve, request)
        request.state.identity = identity
        public = request.url.path in ('/TierAct','/TierAct/','/login','/login/state','/login/guest','/login/session','/login/logout',RECOVERY_START,RECOVERY_FINISH) or request.url.path.startswith('/login/assets/')
        if not public and identity is None:
            if request.method in ('GET','HEAD') and not request.url.path.startswith(('/api/','/openapi.json')):
                return RedirectResponse('/login',303)
            return error('请先登录工作区。',401)
        if request.method not in ('GET','HEAD','OPTIONS'):
            # Browsers always supply Origin. Preserve authenticated Basic CLI clients.
            origin=request.headers.get('origin')
            if origin != settings.origin and not (origin is None and identity and identity.role=='maintenance' and request.headers.get('authorization','').startswith('Basic ')):
                return error('请求来源无效，请从统一入口重新打开。',403)
        if identity and identity.role=='guest' and not public:
            manager.touch(identity.workspace_id)
        response = await call_next(request)
        if request.method in ('GET','HEAD') and response.status_code in (200,304):
            req_path = request.url.path
            if req_path.startswith(IMMUTABLE_STATIC_PREFIXES) or (
                    req_path.startswith(REVALIDATED_STATIC_PREFIXES) and HASHED_ASSET_NAME.search(req_path)):
                response.headers['Cache-Control']='public, max-age=31536000, immutable'
            elif req_path.startswith(REVALIDATED_STATIC_PREFIXES):
                response.headers['Cache-Control']='public, max-age=0, must-revalidate'
            else:
                response.headers['Cache-Control']='no-store'
        else:
            response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; media-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        return response

    async def body(request, limit=16*1024*1024):
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>limit: raise ValueError('请求内容过长。')
        return bytes(raw)

    async def recovery_body(request, keys=()):
        if request.headers.get('content-type','').split(';',1)[0].strip().lower()!='application/json':
            raise ValueError('恢复请求须使用有效的 JSON。')
        data=json.loads(await body(request,512))
        if not isinstance(data,dict) or set(data)!=set(keys):
            raise ValueError('恢复请求格式无效。')
        return data

    @app.get('/TierAct')
    @app.get('/TierAct/')
    async def brand(): return RedirectResponse('/login',303)

    @app.get('/login')
    async def login(): return FileResponse(login_root/'index.html')

    @app.get('/login/state')
    async def login_state(request:Request):
        identity=request.state.identity
        restorable=await asyncio.to_thread(identities.device,request.cookies.get(DEVICE_COOKIE))
        return {'signed_in':bool(identity), 'role':identity.role if identity else None,
                'name':identity.name if identity else None, 'expires_at':settings.expires_at.isoformat(),
                'restorable':bool(restorable),
                'available':bool(identities.remaining())}

    @app.post('/login/session')
    async def login_session(request:Request):
        attempts=bucket(request)
        if len(attempts)>=10: return error('尝试次数较多，请等待一分钟后重试。',429)
        try: raw=await body(request,4096)
        except ValueError as exc: return error(str(exc),413)
        forwarded={key:value for key,value in request.headers.items() if key in ('origin','content-type')}
        forwarded['x-tieract-peer']=client_peer(request)
        response=await auth_client.post('/login/session',content=raw,headers=forwarded)
        if response.status_code==401: attempts.append(time.monotonic())
        elif response.is_success: attempts.clear()
        return Response(response.content,response.status_code,headers={key:value for key,value in response.headers.items() if key in ('content-type','set-cookie','retry-after')})

    @app.post('/login/guest')
    async def guest_login(request:Request):
        if not identities.remaining(): return error('本次访问已结束。',410)
        attempts=bucket(request,'guest')
        if len(attempts)>=6: return error('登录请求较多，请稍后重试。',429)
        attempts.append(time.monotonic())
        existing=await asyncio.to_thread(identities.guest,request.cookies.get(GUEST_COOKIE))
        device=await asyncio.to_thread(identities.device,request.cookies.get(DEVICE_COOKIE))
        if existing:
            response=JSONResponse({'ok':True,'restored':True})
        elif device:
            token=await asyncio.to_thread(identities.resume,device)
            response=JSONResponse({'ok':True,'restored':True})
            response.set_cookie(GUEST_COOKIE,token,max_age=identities.remaining(),secure=True,httponly=True,samesite='lax',path='/')
        else:
            try:
                token, device_token, existing=await asyncio.to_thread(identities.create_guest_with_device,max_visitors=24)
            except OverflowError as exc:
                return error(str(exc),503)
            except PermissionError as exc:
                return error(str(exc),410)
            response=JSONResponse({'ok':True,'restored':False})
            response.set_cookie(GUEST_COOKIE,token,max_age=identities.remaining(),secure=True,httponly=True,samesite='lax',path='/')
            response.set_cookie(DEVICE_COOKIE,device_token,max_age=identities.remaining(),secure=True,httponly=True,samesite='lax',path='/')
        # An intentional guest entry must not silently stay in the maintainer role.
        response.delete_cookie(COOKIE,secure=True,httponly=True,samesite='lax',path='/')
        return response

    @app.post('/login/logout')
    async def logout(request:Request):
        await asyncio.to_thread(identities.revoke,request.cookies.get(GUEST_COOKIE))
        await asyncio.to_thread(identities.cancel_recovery,request.cookies.get(RECOVERY_COOKIE))
        response=JSONResponse({'ok':True})
        for cookie in (COOKIE,GUEST_COOKIE): response.delete_cookie(cookie,secure=True,httponly=True,samesite='lax',path='/')
        response.delete_cookie(RECOVERY_COOKIE,secure=True,httponly=True,samesite='strict',path='/')
        return response

    @app.post(RECOVERY_START)
    async def recovery_start(request:Request):
        blocked=recovery_guard(request,'start',6)
        if blocked is not None: return blocked
        try:
            await recovery_body(request)
            receiver, code, expires_in=await asyncio.to_thread(identities.start_recovery,request.cookies.get(RECOVERY_COOKIE))
        except (ValueError,UnicodeError):
            return error('恢复请求格式无效。')
        except (OverflowError,PermissionError) as exc:
            return error(str(exc),429 if isinstance(exc,OverflowError) else 410)
        response=JSONResponse({'code':code,'expires_in':expires_in})
        response.set_cookie(RECOVERY_COOKIE,receiver,max_age=expires_in,secure=True,httponly=True,samesite='strict',path='/')
        return response

    @app.post(RECOVERY_APPROVE)
    async def recovery_approve(request:Request):
        identity=request.state.identity
        blocked=recovery_guard(request,'approve',10,identity)
        if blocked is not None: return blocked
        try:
            value=(await recovery_body(request,('code',)))['code']
            if not isinstance(value,str) or not value.isascii():
                raise ValueError
            code=''.join(c for c in value.upper() if c not in ' -')
        except (ValueError,UnicodeError):
            return error('恢复码格式无效。')
        if not await asyncio.to_thread(identities.approve_recovery,code,request.cookies.get(GUEST_COOKIE)):
            return error('恢复码无效或已过期，请在接收浏览器重新获取。',410)
        return {'status':'approved'}

    @app.post(RECOVERY_FINISH)
    async def recovery_finish(request:Request):
        blocked=recovery_guard(request,'finish',20)
        if blocked is not None: return blocked
        try: await recovery_body(request)
        except (ValueError,UnicodeError): return error('恢复请求格式无效。')
        status, token, lifetime=await asyncio.to_thread(identities.finish_recovery,request.cookies.get(RECOVERY_COOKIE))
        if status=='pending': return {'status':'pending'}
        if status=='expired':
            response=error('恢复请求无效或已过期，请重新获取恢复码。',410)
        else:
            response=JSONResponse({'status':'ready','redirect':'/'})
            # Keep the existing device token so its own workspace remains recoverable.
            response.set_cookie(GUEST_COOKIE,token,max_age=lifetime,secure=True,httponly=True,samesite='lax',path='/')
        response.delete_cookie(RECOVERY_COOKIE,secure=True,httponly=True,samesite='strict',path='/')
        return response

    @app.get('/account')
    async def account(): return FileResponse(portal_root/'account.html')

    @app.get('/maintenance')
    async def maintenance_page(request:Request):
        if request.state.identity.role!='maintenance': return error('此页面仅限维护人员。',403)
        return FileResponse(portal_root/'maintenance.html')

    @app.get('/api/session')
    async def session(request:Request):
        identity=request.state.identity
        if identity.role == 'guest':
            if hasattr(manager, 'reconnect'):
                await manager.reconnect(identity.workspace_id)
            if not await session_alive_async(request,identity):
                return error('登录已失效，请重新进入工作区。',401,executed=False)
        return {'role':identity.role,'name':identity.name,'expires_at':settings.expires_at.isoformat(),
                'workspace':manager.public_state(identity.workspace_id) if identity.role=='guest' else {'status':'legacy'},
                'idle_timeout_s':manager.idle_s,'credentials':'workspace_private' if identity.role=='guest' else 'existing_maintainer'}

    @app.post('/api/session/name')
    async def rename(request:Request):
        try:
            data=json.loads(await body(request,4096))
            if not isinstance(data,dict) or set(data)!={'name'}: raise ValueError('仅接受工作区名称。')
            identity=await asyncio.to_thread(identities.rename,request.state.identity,data['name'])
            return {'name':identity.name}
        except (ValueError,TypeError) as exc: return error(str(exc))

    @app.post('/api/session/retry')
    async def retry(request:Request):
        identity=request.state.identity
        if identity.role!='guest': return error('维护工作区由原服务管理。',409)
        entry=manager.retry(identity.workspace_id)
        if entry['status']=='stopping':
            return error('工作区正在休眠，本次请求未执行；请等待完成后重新操作。',503,
                         workspace=manager.public_state(identity.workspace_id),executed=False)
        return manager.public_state(identity.workspace_id)

    @app.get('/api/lab/references')
    async def lab_references():
        try:
            from .lab_reference_discovery import read_public_references
            return JSONResponse(read_public_references(ROOT/'server/lab_references.json'))
        except (OSError,UnicodeError,ValueError):
            return error('公开参考数据暂不可用。',503)

    @app.post('/api/presence')
    async def heartbeat(request:Request):
        try:
            data=json.loads(await body(request,4096))
            if not isinstance(data,dict) or set(data)-{'tab','page'}: raise ValueError('活跃状态格式无效。')
            presence.touch(request.state.identity,data.get('tab'),data.get('page'))
            return {'ok':True,'window_s':presence.WINDOW}
        except (ValueError,TypeError) as exc: return error(str(exc))

    @app.get('/api/maintenance')
    async def maintenance(request:Request):
        if request.state.identity.role!='maintenance': return error('此接口仅限维护人员。',403)
        return {**monitor.snapshot(), 'presence':presence.snapshot(), 'isolation':manager.snapshot(),
                'loads':[{'workspace':wid,'operation':row['tracker'].snapshot()} for wid,row in operations.items()]}

    @app.post('/api/agent/test-connection')
    async def test_agent_connection(request:Request):
        attempts=bucket(request,'connection-test-'+request.state.identity.workspace_id)
        if len(attempts)>=12: return error('验证请求较多，请等待一分钟后重试。',429)
        attempts.append(time.monotonic())
        # The workspace owns model credentials and its network namespace. Route
        # this non-mutating probe just like capability discovery; never make a
        # guest-selected model request from the shared gateway host.
        return await proxy('api/agent/test-connection',request)

    attach_community(app,directory,portal_root)

    app.mount('/login/assets',StaticFiles(directory=login_root),name='login-assets')
    app.mount('/portal/assets',StaticFiles(directory=portal_root,check_dir=False),name='portal-assets')

    def upstream_headers(request):
        return {key:value for key,value in request.headers.items()
                if key not in HOP|FORGED|{'authorization','cookie','forwarded','x-forwarded-for','x-forwarded-host','x-forwarded-proto','cf-connecting-ip','x-tieract-peer'}}

    def control_headers(method, url, headers):
        if method in ('GET','HEAD','OPTIONS') or headers.get('origin') != settings.origin:
            return headers
        # The ingress boundary already verified the browser origin. Forward
        # the request as same-origin to its selected, private loopback backend.
        loopback_origin = WorkspaceManager.url({'backend_url':url})
        return {**headers,'origin':loopback_origin}

    async def perform_load(wid, url, path, raw, headers, tracker, owned_guest):
        presence.connections[wid]+=1
        try:
            if owned_guest: url=await manager.endpoint(wid)
            before_url=url
            try:
                before=await client.get(url+'/api/state',timeout=5)
                before.raise_for_status(); tracker._before=before.json()
            except (httpx.HTTPError,ValueError): tracker._before=None
            if owned_guest:
                url=await manager.endpoint(wid)
                if url!=before_url: tracker._before=None
            tracker.stage('backend')  # Request handed to the backend; no invented SDK substage.
            tracker._submitted_url=url
            response=await client.post(url+path, content=raw, headers=control_headers('POST',url,headers))
            if response.status_code in (408,502,504,520,522,524):
                # A server/proxy deadline can expire while the shielded native
                # operation is still running. Reconcile its state, never retry.
                tracker._transport_error='HTTP '+str(response.status_code)
                return response
            try: result=response.json()
            except ValueError: result={}
            tracker.finish(None if response.is_success else result.get('detail') or f'后端返回HTTP {response.status_code}')
            return response
        except RuntimeUnavailable as exc:
            tracker.finish(str(exc))
            return httpx.Response(503,json={'detail':str(exc),'executed':False})
        except httpx.HTTPError as exc:
            # A transport loss is not proof the simulation failed. Keep operation pending.
            tracker._transport_error=type(exc).__name__
            return httpx.Response(504,json={'detail':'后端响应中断，正在核对加载状态；请勿重复提交。'})
        finally: presence.connections[wid]-=1

    @app.api_route('/{path:path}',methods=['GET','HEAD','POST','PUT','PATCH','DELETE','OPTIONS'])
    async def proxy(path:str,request:Request):
        identity=request.state.identity
        if identity is None: return error('请先登录工作区。',401)
        is_api=path.startswith('api/') or path=='openapi.json'
        wid=identity.workspace_id
        owned_guest=is_api and identity.role!='maintenance'
        if not is_api:
            if request.method not in ('GET','HEAD'): return error('不支持此请求。',405)
            # Frontend also proxies /api to the legacy instance. Strictly limit
            # this branch so encoded/traversal paths cannot turn it into a bypass.
            if (any(part in ('.','..') for part in path.split('/')) or '%' in path or '\\' in path or
                not (path in ('','index.html','studio-boot.js','studio-boot.css','favicon.ico','sw.js') or path.startswith(('assets/','brand/','ui/','models/')))):
                return error('资源不存在。',404)
            url='http://127.0.0.1:8080'
        elif identity.role=='maintenance': url='http://127.0.0.1:8000'
        else:
            entry=manager.start(wid)
            if not entry['url'] and request.method in ('GET', 'HEAD'):
                if hasattr(manager, 'reconnect'):
                    await manager.reconnect(wid)
                if not await session_alive_async(request,identity):
                    return error('登录已失效，请重新进入工作区。',401,executed=False)
            if (not entry['url'] and request.method=='GET' and path!='api/state'
                    and entry.get('task') and entry['status'] in ('queued','starting')):
                # Initial metadata fetches may race the new private backend.
                # Await this same boot briefly; do not submit or retry mutations.
                try: await asyncio.wait_for(asyncio.shield(entry['task']),20)
                except asyncio.TimeoutError: pass
                if not await session_alive_async(request,identity):
                    return error('登录已失效，请重新进入工作区。',401,executed=False)
            if not entry['url']:
                value=manager.public_state(wid)
                if path=='api/state':
                    return {'ready':False,'paused':True,'backend':{'engine_id':'mujoco'},
                            'backend_switching':entry['status'] in ('starting','stopping'),
                            'workspace':value,'load_operation':None if entry['status']=='stopping' else value['load_operation'],
                            'error':entry['error'] or ('等待空闲工作区资源。' if entry['status']=='queued' else None)}
                if entry['status']=='stopping':
                    return error('工作区正在休眠，本次请求未执行；请等待完成后重新操作。',503,workspace=value,executed=False)
                return error(entry['error'] or ('等待空闲工作区资源，本次请求未执行。' if entry['status']=='queued'
                                               else '工作区正在启动，请等待状态更新。'),503,workspace=value,executed=False)
            url=entry['url']
        raw_path=request.scope.get('raw_path',request.url.path.encode()).decode('ascii')
        # Re-encode via httpx only after ASGI path matching; never accept an absolute upstream.
        full_path=raw_path+('?' + request.url.query if request.url.query else '')
        headers=upstream_headers(request)
        try: raw=await body(request,128*1024 if path=='api/agent/test-connection' else 16*1024*1024)
        except ValueError as exc: return error(str(exc),413)
        try: payload=json.loads(raw) if raw and path in ('api/simulators/select','api/command') else {}
        except ValueError: payload={}
        load=request.method=='POST' and (path=='api/simulators/select' or path=='api/command' and isinstance(payload,dict) and payload.get('action') in ('load','scene','reset'))
        if load:
            if not isinstance(payload,dict): return error('加载参数必须为对象。')
            request_id=request.headers.get('idempotency-key')
            if request_id is not None and not re.fullmatch('[A-Za-z0-9_-]{8,80}',request_id): return error('加载请求编号无效。')
            fingerprint=hashlib.sha256(raw_path.encode()+raw).hexdigest()
            previous=operations.get(wid)
            history=load_requests.setdefault(wid,OrderedDict())
            prior=history.get(request_id) if request_id else None
            if prior:
                if prior['fingerprint']!=fingerprint: return error('同一加载编号对应不同参数。',409)
                task=prior['task']
            else:
                if previous and previous['tracker'].snapshot()['status']=='running': return error('已有加载正在处理，请等待当前结果。',409)
                tracker=LoadingState(); request_id=tracker.begin(payload.get('action','backend_select'),payload,request_id)
                headers['idempotency-key']=request_id
                task=asyncio.create_task(perform_load(wid,url,full_path,raw,headers,tracker,owned_guest))
                operations[wid]={'id':request_id,'fingerprint':fingerprint,'task':task,'tracker':tracker}
                history[request_id]=operations[wid]
                while len(history)>128: history.popitem(last=False)
            response=await asyncio.shield(task)
            if not await session_alive_async(request,identity):return error('登录已失效，请重新进入工作区。',401)
            return Response(response.content,response.status_code,media_type=response.headers.get('content-type'))
        presence.connections[wid]+=1
        response=None
        try:
            if owned_guest: url=await manager.endpoint(wid)
            state_client_inm = request.headers.get('if-none-match') if (path=='api/state' and request.method=='GET') else None
            send_headers = {k:v for k,v in headers.items() if k.lower()!='if-none-match'} if state_client_inm is not None else headers
            try:
                forwarded=control_headers(request.method,url,send_headers)
                response=await client.send(client.build_request(request.method,url+full_path,content=raw,headers=forwarded),stream=True)
            except (httpx.ConnectError,httpx.ConnectTimeout):
                # Only a read-only state GET can recover once. No action, load,
                # cancel, or other mutation is ever automatically resubmitted.
                if not (owned_guest and request.method=='GET' and path=='api/state'): raise
                url=await manager.endpoint(wid)
                response=await client.send(client.build_request(request.method,url+full_path,content=raw,headers=send_headers),stream=True)
            if path=='api/state' and request.method=='GET' and response.is_success:
                resp_headers=response.headers
                content=await response.aread(); await response.aclose(); response=None
                state=json.loads(content)
                row=operations.get(wid)
                operation=row['tracker'].snapshot() if row else None
                native=state.get('load_operation')
                if operation and native and native.get('id')==operation['id']:
                    # The POST response may have been lost after the backend accepted
                    # it. Its matching authoritative terminal state releases the lock;
                    # an unrelated/old ready frame never does.
                    if native.get('status')=='succeeded': row['tracker'].finish()
                    elif native.get('status') in ('failed','cancelled'): row['tracker'].finish(native.get('error') or '原生环境加载失败。')
                elif (operation and native and row['task'].done() and operation['status']=='running'
                        and native.get('started_at',0)>=operation['started_at']
                        and native.get('status') in ('succeeded','failed','cancelled')
                        and not state.get('backend_switching')):
                    # Crash-recovery restarts may mint a fresh backend operation ID;
                    # once the gateway POST task is done and a newer native load settled,
                    # reconcile so the workspace cannot remain permanently locked in 409.
                    if native.get('status')=='succeeded': row['tracker'].finish()
                    else: row['tracker'].finish(native.get('error') or '原生环境加载失败。')
                if operation and not state.get('resource_wait') and (not native or native.get('started_at',0)<operation['started_at']):
                    if (row['task'].done() and operation['status']=='running'
                            and getattr(row['tracker'],'_submitted_url',url)!=url
                            and not (native and native.get('id')==operation['id'])):
                        row['tracker'].finish('工作区连接已更新，未能确认上次加载结果。请重新选择环境。')
                    elif row['task'].done() and operation['status']=='running' and not state.get('backend_switching'):
                        # A disconnected response only reconciles using the authoritative operation,
                        # or an explicit backend failure. Never infer success from an old ready frame.
                        if state.get('error') and not state.get('ready'): row['tracker'].finish(state['error'])
                        else:
                            before=getattr(row['tracker'],'_before',None) or {}
                            changed=(bool(before.get('session_id')) and before.get('session_id')!=state.get('session_id') or
                                     isinstance(before.get('generation'),int) and state.get('generation',0)>before['generation'])
                            desired_engine=operation['target'].get('engine_id') or before.get('backend',{}).get('engine_id')
                            # Session/generation changes do not prove this request ran:
                            # a replacement can reuse both the port and selected engine.
                            if changed:
                                row['tracker'].finish('工作区状态已更新，未能确认上次加载结果。请重新选择环境。')
                            elif not state.get('backend_switching') and desired_engine:
                                try:
                                    if owned_guest and await manager.endpoint(wid)!=url:
                                        raise RuntimeUnavailable('工作区连接已更新，等待新的状态确认。')
                                    catalog=await client.get(url+'/api/simulators',timeout=5)
                                    evidence=next((r.get('runtime_validation') or {} for r in catalog.json().get('backends',[]) if r.get('id')==desired_engine),{})
                                    checked=datetime.fromisoformat(evidence.get('checked_at','').replace('Z','+00:00')).timestamp()
                                    if evidence.get('outcome')=='failed' and checked>=operation['started_at']-1:
                                        row['tracker'].finish(evidence.get('error') or '原生环境加载失败。')
                                except (RuntimeUnavailable,httpx.HTTPError,ValueError,TypeError): pass
                    state['load_operation']=row['tracker'].snapshot()
                    state['backend_switching']=bool(state.get('backend_switching') or not row['task'].done())
                presence.connections[wid]-=1
                encoded=json.dumps(state,ensure_ascii=False,separators=(',',':')).encode('utf-8')
                etag='W/"'+hashlib.sha256(encoded).hexdigest()[:24]+'"'
                state_headers={**backend_timing_headers(resp_headers, request.headers.get('x-tieract-request-id')), 'ETag': etag}
                if state_client_inm and any(tag.strip() in (etag, etag.removeprefix('W/'), '*') for tag in state_client_inm.split(',')):
                    return Response(status_code=304, headers=state_headers)
                return Response(content=encoded, media_type='application/json', headers=state_headers)
            preserve_cl = 'content-encoding' not in response.headers and 'transfer-encoding' not in response.headers
            drop_headers = (HOP - {'content-length'} if preserve_cl else HOP) | {'set-cookie', 'cache-control'}
            output_headers={key:value for key,value in response.headers.items() if key not in drop_headers}
            if output_headers.get('location','').startswith(url+'/'):
                output_headers['location']=output_headers['location'][len(url):]
            async def stream():
                last_check = time.monotonic()
                last_auth_version = identities.auth_version
                try:
                    if not await session_alive_async(request,identity):
                        return
                    if response.is_stream_consumed:
                        yield response.content
                        return
                    # Preview limits belong to the backend alone. Forward its
                    # raw multipart bytes (including unknown boundaries) without
                    # parsing, dropping frames or adding a second pacing layer.
                    # Pull-based iteration preserves bounded-memory backpressure.
                    async for chunk in response.aiter_raw():
                        if not identities.remaining(): break
                        now_mono = time.monotonic()
                        if (identities.auth_version != last_auth_version
                                or now_mono - last_check >= STREAM_SESSION_CHECK_INTERVAL_S):
                            if not await session_alive_async(request,identity): break
                            last_check = now_mono
                            last_auth_version = identities.auth_version
                        yield chunk
                finally:
                    presence.connections[wid]-=1
                    await response.aclose()
            return StreamingResponse(stream(),status_code=response.status_code,headers=output_headers)
        except asyncio.CancelledError:
            presence.connections[wid]-=1
            if response is not None: await response.aclose()
            raise
        except RuntimeUnavailable as exc:
            presence.connections[wid]-=1
            if response is not None: await response.aclose()
            return error(str(exc),503,executed=False)
        except (httpx.HTTPError,ValueError) as exc:
            presence.connections[wid]-=1
            if response is not None: await response.aclose()
            return error('工作区连接失败：'+type(exc).__name__,502)

    return app
