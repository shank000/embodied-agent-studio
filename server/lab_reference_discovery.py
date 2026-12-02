"""Audit public benchmark sources without mutating the checked-in reference table."""
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .data_paths import data_path


SCHEMA_VERSION='tieract-reference-discovery-v1'
DEFAULT_INTERVAL_HOURS=24
MAX_BYTES=8*1024*1024
ROOT=Path(__file__).resolve().parents[1]
SOURCES=(
    {'id':'robodojo-sim','benchmark':'RoboDojo','url':'https://robodojo-benchmark.com/leaderboard?bench=sim'},
    {'id':'behavior-2026','benchmark':'BEHAVIOR','url':'https://huggingface.co/spaces/behavior-1k/2026-challenge-leaderboard/raw/main/data/results.jsonl'},
    {'id':'libero-openpi','benchmark':'LIBERO','url':'https://raw.githubusercontent.com/Physical-Intelligence/openpi/main/examples/libero/README.md'},
)
_LOCK=Lock()


def cache_path():
    if configured := os.environ.get('TIERACT_REFERENCE_CACHE'):
        return Path(configured)
    return data_path('.runtime', 'lab-reference-discovery.json')


def _now():
    return datetime.now(timezone.utc).isoformat()


def _read_json(path):
    try:
        value=json.loads(Path(path).read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else None
    except (OSError,UnicodeError,ValueError):
        return None


def _write_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    payload=json.dumps(value,ensure_ascii=False,indent=2)+'\n'
    fd,temp_name=tempfile.mkstemp(dir=path.parent,prefix=f'.{path.name}.',suffix='.tmp')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as out:
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp_name,path)
    finally:
        if os.path.exists(temp_name):
            try:os.unlink(temp_name)
            except OSError:pass


def _timestamp(value):
    try:
        return datetime.fromisoformat(str(value).replace('Z','+00:00')).timestamp()
    except (TypeError,ValueError):
        return None


def _urllib_fetch(url,headers,timeout=10):
    request=Request(url,headers={'User-Agent':'TierAct-Reference-Discovery/1.0',**headers})
    try:
        with urlopen(request,timeout=timeout) as response:
            body=response.read(MAX_BYTES+1)
            return {'status':getattr(response,'status',200),'headers':dict(response.headers),'body':body}
    except HTTPError as exc:
        return {'status':exc.code,'headers':dict(exc.headers or {}),'body':exc.read(MAX_BYTES+1)}
    except URLError as exc:
        raise OSError(str(exc.reason)) from exc


def _source_cache(cache):
    return {item.get('id'):item for item in (cache or {}).get('sources',[]) if isinstance(item,dict) and item.get('id')}


def read_discovery(path=None):
    cache=_read_json(path or cache_path())
    if not cache:
        return {'schema_version':SCHEMA_VERSION,'status':'not_checked','interval_hours':DEFAULT_INTERVAL_HOURS,'sources':[]}
    return {**cache,'status':'ready'}


def read_public_references(references_path,cache=None):
    data=json.loads(Path(references_path).read_text(encoding='utf-8'))
    if not isinstance(data,dict):raise ValueError('公开参考数据必须是 JSON 对象。')
    data['discovery']=read_discovery(cache)
    return data


def discovery_due(path=None,interval_hours=DEFAULT_INTERVAL_HOURS,now=None):
    cache=_read_json(path or cache_path())
    if not cache:return True
    checked=_timestamp(cache.get('checked_at'))
    return checked is None or (now.timestamp() if now else datetime.now(timezone.utc).timestamp())-checked>=interval_hours*3600


def refresh_if_due(references_path,cache=None,force=False,interval_hours=DEFAULT_INTERVAL_HOURS,now=None,fetcher=None):
    path=Path(cache or cache_path())
    if not force and not discovery_due(path,interval_hours,now):return _read_json(path),False
    if not _LOCK.acquire(blocking=False):return _read_json(path),False
    try:
        # Reading the immutable snapshot first keeps a broken discovery cache
        # from ever standing in for the checked-in public references.
        json.loads(Path(references_path).read_text(encoding='utf-8'))
        prior=_read_json(path) or {}
        previous=_source_cache(prior)
        observed_at=(now or datetime.now(timezone.utc)).isoformat()
        rows=[]
        for source in SOURCES:
            old=previous.get(source['id']) or {}
            headers={}
            if old.get('etag'):headers['If-None-Match']=old['etag']
            if old.get('last_modified'):headers['If-Modified-Since']=old['last_modified']
            row={**source,'checked_at':observed_at,'http_status':None,'sha256':old.get('sha256'),
                 'previous_sha256':old.get('sha256'),'etag':old.get('etag'),'last_modified':old.get('last_modified'),
                 'first_seen_at':old.get('first_seen_at'),'last_changed_at':old.get('last_changed_at'),'error':None}
            try:
                result=(fetcher or _urllib_fetch)(source['url'],headers,10)
                status=int(result.get('status',0))
                response_headers={str(key).lower():value for key,value in (result.get('headers') or {}).items()}
                row['http_status']=status
                if status==304:
                    row['status']='unchanged'
                elif 200<=status<300:
                    body=result.get('body') or b''
                    if len(body)>MAX_BYTES:raise ValueError('来源响应超过 8 MiB 安全上限。')
                    digest=hashlib.sha256(body).hexdigest()
                    row['sha256']=digest;row['etag']=response_headers.get('etag');row['last_modified']=response_headers.get('last-modified')
                    if not row['first_seen_at']:row['first_seen_at']=observed_at
                    if not old.get('sha256'):
                        row['status']='baseline';row['last_changed_at']=observed_at
                    elif digest!=old.get('sha256'):
                        row['status']='changed';row['last_changed_at']=observed_at
                    else:
                        row['status']='unchanged'
                else:
                    row['status']='error';row['error']=f'来源返回 HTTP {status}'
            except (OSError,ValueError) as exc:
                row['status']='error';row['error']=str(exc)
            rows.append(row)
        changed=sum(item['status']=='changed' for item in rows)
        failed=sum(item['status']=='error' for item in rows)
        value={'schema_version':SCHEMA_VERSION,'checked_at':observed_at,'interval_hours':interval_hours,
               'summary':{'changed':changed,'failed':failed,'sources':len(rows)},'sources':rows}
        _write_json(path,value)
        return value,True
    finally:
        _LOCK.release()


class ReferenceDiscovery:
    """Daily source probe; failures remain visible in the cache, never in tables."""
    def __init__(self,references_path=None,cache=None,interval_hours=DEFAULT_INTERVAL_HOURS,initial_delay_s=15):
        self.references_path=Path(references_path or ROOT/'server/lab_references.json')
        self.cache=cache
        self.interval_hours=interval_hours
        self.initial_delay_s=initial_delay_s
        self.task=None

    async def start(self):
        if self.task and not self.task.done():return
        self.task=asyncio.create_task(self._run())

    async def _run(self):
        try:await asyncio.sleep(self.initial_delay_s)
        except asyncio.CancelledError:return
        while True:
            try:await asyncio.to_thread(refresh_if_due,self.references_path,self.cache,False,self.interval_hours)
            except (OSError,ValueError):pass
            await asyncio.sleep(self.interval_hours*3600)

    async def close(self):
        if self.task and not self.task.done():
            self.task.cancel()
            try:await self.task
            except asyncio.CancelledError:pass
        self.task=None
