"""Authenticated skills and profiles. Shares are explicit, versioned snapshots."""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time
from urllib.parse import urlsplit
from fastapi import Request, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response

KINDS = {'prompt','controller','router','vla','tool','other'}
LICENSES = {'private','MIT','Apache-2.0','CC-BY-4.0','CC-BY-SA-4.0'}
FIELDS = {'title','summary','content','kind','model','environment','task','tags','license','source_url'}

def text(value, maximum, label, *, required=False):
    if not isinstance(value,str) or len(value)>maximum or any(ord(c)<32 and c not in '\n\t' for c in value):
        raise ValueError(f'{label}格式无效，最多{maximum}字。')
    try: value.encode('utf-8')
    except UnicodeEncodeError as exc: raise ValueError(f'{label}包含无效字符。') from exc
    value=value.strip()
    if required and not value: raise ValueError(f'请填写{label}。')
    return value

def skill_fields(data):
    if not isinstance(data,dict) or set(data)-FIELDS: raise ValueError('技能字段无效。')
    out={k:text(data.get(k,''),n,label,required=k in {'title','content'}) for k,n,label in [
        ('title',100,'技能名称'),('summary',240,'摘要'),('content',30000,'技能内容'),
        ('model',120,'适用模型'),('environment',120,'适用环境'),('task',160,'任务'),('source_url',500,'来源链接')]}
    out['kind']=data.get('kind','prompt');out['license']=data.get('license','private')
    if not isinstance(out['kind'],str) or not isinstance(out['license'],str) or out['kind'] not in KINDS or out['license'] not in LICENSES: raise ValueError('技能类型或许可无效。')
    tags=data.get('tags',[])
    if not isinstance(tags,list) or len(tags)>8: raise ValueError('最多添加8个标签。')
    out['tags']=list(dict.fromkeys(text(t,24,'标签',required=True) for t in tags))
    if out['source_url']:
        u=urlsplit(out['source_url'])
        if u.scheme!='https' or not u.netloc or u.username or u.password: raise ValueError('来源须为不含凭据的HTTPS链接。')
    return out

def owner(identity): return identity.role+':'+identity.workspace_id

def now(): return datetime.now(timezone.utc).isoformat()

class CommunityStore:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.db() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=NORMAL')
            db.executescript('''
            CREATE TABLE IF NOT EXISTS profiles(owner TEXT PRIMARY KEY, public_id TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL DEFAULT '', bio TEXT NOT NULL DEFAULT '', field TEXT NOT NULL DEFAULT '',
                organization TEXT NOT NULL DEFAULT '', visible INTEGER NOT NULL DEFAULT 0,
                color TEXT NOT NULL DEFAULT 'indigo', avatar BLOB, updated TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS skills(id TEXT PRIMARY KEY, owner TEXT NOT NULL, draft TEXT NOT NULL,
                revision INTEGER NOT NULL, published TEXT, published_revision INTEGER,
                archived INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, updated TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS skills_owner ON skills(owner);
            CREATE TABLE IF NOT EXISTS skill_releases(skill_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL, published_at TEXT NOT NULL, PRIMARY KEY(skill_id,revision));
            CREATE TABLE IF NOT EXISTS skill_comments(id TEXT PRIMARY KEY, skill_id TEXT NOT NULL, owner TEXT NOT NULL,
                content TEXT NOT NULL, revision INTEGER NOT NULL, created TEXT NOT NULL,
                created_ts REAL NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS comments_skill ON skill_comments(skill_id);
            ''')
        self.path.chmod(0o600)
    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=8);db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA busy_timeout=8000')
            with db: yield db
        finally: db.close()
    def _ensure(self,db,key):
        db.execute('INSERT OR IGNORE INTO profiles(owner,public_id,updated) VALUES(?,?,?)',(key,secrets.token_hex(12),now()))
        return db.execute(
            'SELECT owner,public_id,name,bio,field,organization,visible,color,updated,(avatar IS NOT NULL) AS has_avatar FROM profiles WHERE owner=?',
            (key,),
        ).fetchone()
    def _ensure_many(self,db,keys):
        if not keys:return {}
        stamp=now()
        db.executemany('INSERT OR IGNORE INTO profiles(owner,public_id,updated) VALUES(?,?,?)',
                       [(k,secrets.token_hex(12),stamp) for k in keys])
        placeholders=','.join('?' for _ in keys)
        rows=db.execute(
            'SELECT owner,public_id,name,bio,field,organization,visible,color,updated,(avatar IS NOT NULL) AS has_avatar '
            f'FROM profiles WHERE owner IN ({placeholders})',
            list(keys),
        ).fetchall()
        return {row['owner']:self._format_public_profile(row) for row in rows}
    @staticmethod
    def _format_public_profile(p):
        if not p['visible']:
            return {'public_id':p['public_id'],'name':'研究者 '+p['public_id'][:6],'visible':False,'avatar_url':None}
        return {'public_id':p['public_id'],'name':p['name'],'bio':p['bio'],'field':p['field'],
                'organization':p['organization'],'color':p['color'],'updated':p['updated'],'visible':True,
                'avatar_url':f"/api/community/avatars/{p['public_id']}?v={p['updated']}" if p['has_avatar'] else None}
    def _author_from_joined(self,row,fallback_profiles):
        if row['author_public_id'] is None:
            return fallback_profiles[row['owner']]
        if not row['author_visible']:
            return {'public_id':row['author_public_id'],'name':'研究者 '+row['author_public_id'][:6],'visible':False,'avatar_url':None}
        return {'public_id':row['author_public_id'],'name':row['author_name'],'bio':row['author_bio'],
                'field':row['author_field'],'organization':row['author_organization'],'color':row['author_color'],
                'updated':row['author_updated'],'visible':True,
                'avatar_url':f"/api/community/avatars/{row['author_public_id']}?v={row['author_updated']}" if row['author_has_avatar'] else None}
    def profile(self,key,*,public=False):
        with self.db() as db:
            p=self._ensure(db,key)
            if public:
                return self._format_public_profile(p)
            counts=db.execute('SELECT COUNT(*) total,SUM(published IS NOT NULL AND archived=0) shared FROM skills WHERE owner=?',(key,)).fetchone()
        return {**{k:p[k] for k in ['public_id','name','bio','field','organization','color','updated']},
                'visible':bool(p['visible']),'avatar_url':f"/api/community/avatars/{p['public_id']}?v={p['updated']}" if p['has_avatar'] else None,
                'skills':counts['total'],'published_skills':counts['shared'] or 0}
    def public_profile_by_id(self,public_id):
        with self.db() as db:
            p=db.execute(
                'SELECT public_id,name,bio,field,organization,visible,color,updated,(avatar IS NOT NULL) AS has_avatar '
                'FROM profiles WHERE public_id=?',
                (public_id,),
            ).fetchone()
        if p is None:raise HTTPException(404,'资料不存在。')
        return self._format_public_profile(p)
    def save_profile(self,key,data):
        allowed={'name','bio','field','organization','visible','color'}
        if not isinstance(data,dict) or set(data)!=allowed: raise ValueError('个人资料字段不完整。')
        p={k:text(data[k],n,label) for k,n,label in [('name',60,'名称'),('bio',600,'个人介绍'),('field',100,'研究领域'),('organization',120,'机构')]}
        if type(data['visible']) is not bool or not isinstance(data['color'],str) or data['color'] not in {'indigo','cyan','jade','amber','iris','slate'}: raise ValueError('资料显示选项无效。')
        with self.db() as db:
            self._ensure(db,key)
            db.execute('UPDATE profiles SET name=?,bio=?,field=?,organization=?,visible=?,color=?,updated=? WHERE owner=?',
                       (*p.values(),int(data['visible']),data['color'],now(),key))
        return self.profile(key)
    def avatar(self,key,raw):
        from PIL import Image, UnidentifiedImageError
        if len(raw)>2*1024*1024: raise ValueError('头像不超过2MB。')
        try:
            with Image.open(BytesIO(raw)) as image:
                if image.format not in {'PNG','JPEG','WEBP'} or image.width*image.height>16000000: raise ValueError('请选择不超过1600万像素的PNG、JPEG或WebP图片。')
                image.load(); image=image.convert('RGB');image.thumbnail((256,256))
                out=BytesIO();image.save(out,format='JPEG',quality=88)
        except (UnidentifiedImageError,OSError,Image.DecompressionBombError) as exc: raise ValueError('无法读取头像图片。') from exc
        with self.db() as db:
            self._ensure(db,key);db.execute('UPDATE profiles SET avatar=?,updated=? WHERE owner=?',(out.getvalue(),now(),key))
        return self.profile(key)
    def clear_avatar(self,key):
        with self.db() as db:
            db.execute('UPDATE profiles SET avatar=NULL,updated=? WHERE owner=?',(now(),key))
        return self.profile(key)
    def avatar_bytes(self,public_id,viewer_key):
        with self.db() as db:
            p=db.execute('SELECT owner,visible,avatar FROM profiles WHERE public_id=?',(public_id,)).fetchone()
        if p is None or not p['avatar'] or (not p['visible'] and p['owner']!=viewer_key):
            raise HTTPException(404,'头像不可见。')
        return bytes(p['avatar'])
    def _row(self,db,sid,key=None,own=False):
        r=db.execute('SELECT * FROM skills WHERE id=?',(sid,)).fetchone()
        if r is None or (own and r['owner']!=key) or (not own and r['owner']!=key and (r['archived'] or not r['published'])): raise HTTPException(404,'技能不存在或不可见。')
        return r
    def _present_row(self,r,key,*,detail=False,author,published_at,force_published=False,parsed_data=None):
        mine=r['owner']==key
        use_published=force_published or not mine
        data=parsed_data if parsed_data is not None else json.loads(r['published'] if use_published else r['draft'])
        out={**data,'id':r['id'],'mine':mine,'revision':r['published_revision'] if use_published else r['revision'],
             'published_revision':r['published_revision'],'published':bool(r['published']),'archived':bool(r['archived']),
             'unpublished_changes':bool(mine and r['published'] and r['revision']!=r['published_revision']),
             'created':r['created'],'updated':published_at if use_published else r['updated'],'author':author}
        if not detail: out.pop('content',None)
        return out
    def _present(self,r,key,*,detail=False):
        return self._present_row(r,key,detail=detail,author=self.profile(r['owner'],public=True),published_at=self._published_at(r))
    def _published_at(self,r):
        with self.db() as db:p=db.execute('SELECT published_at FROM skill_releases WHERE skill_id=? AND revision=?',(r['id'],r['published_revision'])).fetchone()
        return p['published_at'] if p else r['updated']
    def listing(self,key,view,q='',kind='',offset=0,limit=20):
        if view not in {'community','mine','trash'}:raise ValueError('技能列表范围无效。')
        clause='s.published IS NOT NULL AND s.archived=0' if view=='community' else 's.owner=? AND s.archived=?'
        args=[] if view=='community' else [key,int(view=='trash')]
        with self.db() as db:
            rows=db.execute(
                'SELECT s.*, sr.published_at AS release_published_at, '
                'p.public_id AS author_public_id, p.name AS author_name, p.bio AS author_bio, '
                'p.field AS author_field, p.organization AS author_organization, '
                'p.visible AS author_visible, p.color AS author_color, p.updated AS author_updated, '
                '(p.avatar IS NOT NULL) AS author_has_avatar '
                'FROM skills s '
                'LEFT JOIN skill_releases sr ON sr.skill_id=s.id AND sr.revision=s.published_revision '
                'LEFT JOIN profiles p ON p.owner=s.owner '
                'WHERE '+clause+' ORDER BY s.updated DESC',
                args,
            ).fetchall()
            missing={row['owner'] for row in rows if row['author_public_id'] is None}
            fallback_profiles=self._ensure_many(db,missing) if missing else {}
        # Public search never observes another user's draft or private fields.
        items=[]
        q_folded=q.casefold() if q else ''
        for row in rows:
            data=json.loads(row['published'] if view=='community' else row['draft'])
            if kind and data['kind']!=kind:continue
            if q_folded and q_folded not in ' '.join([data['title'],data['summary'],data['model'],data['environment'],*data['tags']]).casefold():continue
            author=self._author_from_joined(row,fallback_profiles)
            published_at=row['release_published_at'] or row['updated']
            item=self._present_row(row,key,detail=False,author=author,published_at=published_at,
                                   force_published=(view=='community'),parsed_data=data)
            items.append(item)
        if view=='community':items.sort(key=lambda x:x['updated'],reverse=True)
        return {'items':items[offset:offset+limit],'total':len(items),'offset':offset,'limit':limit}
    def get(self,key,sid):
        with self.db() as db:
            r=db.execute(
                'SELECT s.*, sr.published_at AS release_published_at, '
                'p.public_id AS author_public_id, p.name AS author_name, p.bio AS author_bio, '
                'p.field AS author_field, p.organization AS author_organization, '
                'p.visible AS author_visible, p.color AS author_color, p.updated AS author_updated, '
                '(p.avatar IS NOT NULL) AS author_has_avatar '
                'FROM skills s '
                'LEFT JOIN skill_releases sr ON sr.skill_id=s.id AND sr.revision=s.published_revision '
                'LEFT JOIN profiles p ON p.owner=s.owner '
                'WHERE s.id=?',
                (sid,),
            ).fetchone()
            if r is None or (r['owner']!=key and (r['archived'] or not r['published'])):
                raise HTTPException(404,'技能不存在或不可见。')
            comments=db.execute(
                'SELECT c.id, c.content, c.revision, c.created, c.owner, '
                'p.public_id AS author_public_id, p.name AS author_name, p.bio AS author_bio, '
                'p.field AS author_field, p.organization AS author_organization, '
                'p.visible AS author_visible, p.color AS author_color, p.updated AS author_updated, '
                '(p.avatar IS NOT NULL) AS author_has_avatar '
                'FROM skill_comments c '
                'LEFT JOIN profiles p ON p.owner=c.owner '
                'WHERE c.skill_id=? AND c.deleted=0 ORDER BY c.created LIMIT 200',
                (sid,),
            ).fetchall() if r['published'] and not r['archived'] else []
            missing=set()
            if r['author_public_id'] is None:missing.add(r['owner'])
            for c in comments:
                if c['author_public_id'] is None:missing.add(c['owner'])
            fallback_profiles=self._ensure_many(db,missing) if missing else {}
        item=self._present_row(r,key,detail=True,author=self._author_from_joined(r,fallback_profiles),
                               published_at=r['release_published_at'] or r['updated'])
        item['comments']=[{'id':c['id'],'content':c['content'],'revision':c['revision'],'created':c['created'],
                           'mine':c['owner']==key,'author':self._author_from_joined(c,fallback_profiles)} for c in comments]
        return item
    def save(self,key,data,sid=None,revision=None):
        data=skill_fields(data)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE');self._ensure(db,key)
            if sid:
                r=self._row(db,sid,key,own=True)
                if r['archived']:raise ValueError('请先恢复技能。')
                if type(revision) is not int or revision!=r['revision']:raise HTTPException(409,'技能已更新，请重新打开后编辑。')
                db.execute('UPDATE skills SET draft=?,revision=revision+1,updated=? WHERE id=?',(json.dumps(data,ensure_ascii=False),now(),sid))
            else:
                if db.execute('SELECT COUNT(*) FROM skills WHERE owner=?',(key,)).fetchone()[0]>=500:raise ValueError('技能数量已达到500条，请整理已有草稿。')
                sid=secrets.token_hex(12);t=now()
                db.execute('INSERT INTO skills(id,owner,draft,revision,created,updated) VALUES(?,?,?,1,?,?)',(sid,key,json.dumps(data,ensure_ascii=False),t,t))
        return self.get(key,sid)
    def change(self,key,sid,action,revision):
        if not isinstance(action,str):raise ValueError('技能操作无效。')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE');r=self._row(db,sid,key,own=True)
            if type(revision) is not int or revision!=r['revision']:raise HTTPException(409,'技能已更新，请刷新后操作。')
            if action=='publish':
                if r['archived']:raise ValueError('请先恢复技能。')
                if json.loads(r['draft'])['license']=='private':raise ValueError('发布前请选择共享许可。')
                db.execute('INSERT OR IGNORE INTO skill_releases(skill_id,revision,payload,published_at) VALUES(?,?,?,?)',(sid,r['revision'],r['draft'],now()))
                db.execute('UPDATE skills SET published=draft,published_revision=revision,updated=? WHERE id=?',(now(),sid))
            elif action=='unpublish':db.execute('UPDATE skills SET published=NULL,published_revision=NULL,updated=? WHERE id=?',(now(),sid))
            elif action=='archive':db.execute('UPDATE skills SET archived=1,updated=? WHERE id=?',(now(),sid))
            elif action=='restore':db.execute('UPDATE skills SET archived=0,published=NULL,published_revision=NULL,updated=? WHERE id=?',(now(),sid))
            else:raise ValueError('技能操作无效。')
        return self.get(key,sid)
    def comment(self,key,sid,content):
        content=text(content,2000,'讨论内容',required=True)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE');r=self._row(db,sid,key)
            if not r['published'] or r['archived']:raise ValueError('只能讨论已发布的技能。')
            if db.execute('SELECT COUNT(*) FROM skill_comments WHERE owner=? AND created_ts>?',(key,time.time()-60)).fetchone()[0]>=10:raise HTTPException(429,'讨论提交过于频繁，请稍后重试。')
            self._ensure(db,key)
            db.execute('INSERT INTO skill_comments(id,skill_id,owner,content,revision,created,created_ts) VALUES(?,?,?,?,?,?,?)',
                       (secrets.token_hex(12),sid,key,content,r['published_revision'],now(),time.time()))
        return self.get(key,sid)
    def remove_comment(self,key,sid,cid):
        with self.db() as db:
            self._row(db,sid,key)
            r=db.execute('SELECT owner FROM skill_comments WHERE id=? AND skill_id=? AND deleted=0',(cid,sid)).fetchone()
            if r is None or r['owner']!=key:raise HTTPException(404,'讨论不存在或不可编辑。')
            db.execute('UPDATE skill_comments SET deleted=1 WHERE id=?',(cid,))
        return self.get(key,sid)

def attach_community(app,directory,portal_root):
    store=CommunityStore(Path(directory)/'community.sqlite');app.state.community=store
    async def body(request,limit=100000):
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>limit:raise HTTPException(413,'提交内容过长。')
        try:
            data=json.loads(raw)
            if not isinstance(data,dict):raise ValueError()
            return data
        except (ValueError,UnicodeDecodeError):raise HTTPException(400,'请输入有效表单。')
    async def run(fn,*args,**kwargs):
        try:return await asyncio.to_thread(fn,*args,**kwargs)
        except ValueError as exc:raise HTTPException(400,str(exc)) from exc
    def key(request):return owner(request.state.identity)
    @app.get('/skills')
    async def page():return FileResponse(Path(portal_root)/'skills.html')
    @app.get('/api/profile')
    async def profile(request:Request):return await run(store.profile,key(request))
    @app.put('/api/profile')
    async def save_profile(request:Request):return await run(store.save_profile,key(request),await body(request,6000))
    @app.post('/api/profile/avatar')
    async def avatar(request:Request):
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>2*1024*1024:raise HTTPException(413,'头像不超过2MB。')
        return await run(store.avatar,key(request),bytes(raw))
    @app.delete('/api/profile/avatar')
    async def clear_avatar(request:Request):return await run(store.clear_avatar,key(request))
    @app.get('/api/community/avatars/{public_id}')
    async def avatar_read(public_id:str,request:Request):
        blob=await run(store.avatar_bytes,public_id,key(request))
        return Response(blob,media_type='image/jpeg')
    @app.get('/api/community/profiles/{public_id}')
    async def public_profile(public_id:str,request:Request):return await run(store.public_profile_by_id,public_id)
    @app.get('/api/skills')
    async def listing(request:Request,view:str='community',q:str='',kind:str='',offset:int=0,limit:int=20):
        if not 0<=offset<=10000 or not 1<=limit<=100 or len(q)>100 or (kind and kind not in KINDS):raise HTTPException(400,'筛选参数无效。')
        res=await run(store.listing,key(request),view,q,kind,offset,limit)
        identity=getattr(request.state,'identity',None)
        if isinstance(res,dict) and getattr(identity,'role',None):
            res={**res,'role':identity.role}
        return res
    @app.post('/api/skills')
    async def create(request:Request):return await run(store.save,key(request),await body(request))
    @app.get('/api/skills/{sid}')
    async def detail(sid:str,request:Request):return await run(store.get,key(request),sid)
    @app.put('/api/skills/{sid}')
    async def update(sid:str,request:Request):
        data=await body(request);revision=data.pop('revision',None)
        return await run(store.save,key(request),data,sid,revision)
    @app.post('/api/skills/{sid}/state')
    async def state(sid:str,request:Request):
        data=await body(request,2000)
        if set(data)!={'action','revision'}:raise HTTPException(400,'技能操作字段无效。')
        return await run(store.change,key(request),sid,data['action'],data['revision'])
    @app.get('/api/skills/{sid}/download')
    async def download(sid:str,request:Request):
        item=await run(store.get,key(request),sid);item.pop('comments',None)
        return JSONResponse({'schema_version':'tieract-skill-v1','skill':item},headers={'Content-Disposition':f'attachment; filename="tieract-skill-{item["id"]}.json"'})
    @app.post('/api/skills/{sid}/comments')
    async def comment(sid:str,request:Request):
        data=await body(request,10000)
        if set(data)!={'content'}:raise HTTPException(400,'讨论字段无效。')
        return await run(store.comment,key(request),sid,data['content'])
    @app.delete('/api/skills/{sid}/comments/{cid}')
    async def remove_comment(sid:str,cid:str,request:Request):
        return await run(store.remove_comment,key(request),sid,cid)
