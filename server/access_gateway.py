"""Optional public login gateway. It never imports or controls the simulation.

Run on loopback behind tools/public-gateway.Caddyfile using --factory.
The shared preview credential is deliberately separate from model credentials.
"""
from __future__ import annotations

import base64
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import secrets
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, URLSafeTimedSerializer

COOKIE = '__Host-tieract_session'
SESSION_SECONDS = 12 * 60 * 60
ASSETS = Path(__file__).resolve().parents[1] / 'web' / 'login'
LOOPBACK_PEERS = frozenset(('127.0.0.1', '::1', 'localhost'))
IMMUTABLE_STATIC_PREFIXES = ('/login/assets/',)


def is_lan_origin(origin: str) -> bool:
    host = (urlsplit(origin).hostname or '').lower()
    if not host or host == 'localhost':
        return True
    try:
        addr = ipaddress.ip_address(host)
        return addr.is_private or addr.is_loopback or addr.is_link_local
    except ValueError:
        return False


def trusted_client_peer(request: Request, *, lan_origin: bool = False) -> str:
    client_host = request.client.host if request.client else None
    if client_host in LOOPBACK_PEERS:
        lan_peer = (request.headers.get('x-tieract-peer') or '').strip()
        if lan_peer and len(lan_peer) <= 128 and lan_peer.isascii() and lan_peer.isprintable():
            return lan_peer
        if not lan_origin:
            cf_peer = (request.headers.get('cf-connecting-ip') or '').strip()
            if cf_peer and len(cf_peer) <= 128 and cf_peer.isascii() and cf_peer.isprintable():
                return cf_peer
    return client_host or 'local'


@dataclass(frozen=True)
class AccessSettings:
    username: str
    password: str
    origin: str
    expires_at: datetime
    session_key: str

    @classmethod
    def from_file(cls):
        path = Path(os.environ['EMBODI_PUBLIC_ACCESS_FILE']).resolve()
        data = json.loads(path.read_text(encoding='utf-8'))
        origin = data['url'].rstrip('/')
        parsed = urlsplit(origin)
        expiry = datetime.fromisoformat(data['expires_at'])
        if (parsed.scheme != 'https' or not parsed.netloc or parsed.path
                or parsed.query or parsed.fragment or parsed.username
                or not data['username'] or not data['password']
                or expiry.tzinfo is None):
            raise ValueError('Public access requires an HTTPS origin, credentials and a timezone-aware expiry.')
        key_path = path.with_name('tieract-session.key')
        try:
            fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, 'w', encoding='ascii') as handle:
                handle.write(secrets.token_hex(32))
        key = key_path.read_text(encoding='ascii').strip()
        if len(key) < 32:
            raise ValueError('The public session signing key is invalid.')
        return cls(data['username'], data['password'], origin, expiry, key)


def create_app(settings: AccessSettings | None = None) -> FastAPI:
    settings = settings or AccessSettings.from_file()
    # A credential change invalidates sessions as well as Basic Auth clients.
    key = hmac.new(settings.session_key.encode(), settings.password.encode(), hashlib.sha256).digest()
    signer = URLSafeTimedSerializer(key, salt='tieract-public-preview-v1')
    failures: OrderedDict[str, deque] = OrderedDict()
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    def remaining() -> int:
        return max(0, int((settings.expires_at - datetime.now(timezone.utc)).total_seconds()))

    def credentials_match(username, password) -> bool:
        if not isinstance(username, str) or not isinstance(password, str):
            return False
        user_ok = hmac.compare_digest(username.encode(), settings.username.encode())
        password_ok = hmac.compare_digest(password.encode(), settings.password.encode())
        return user_ok and password_ok

    def session_valid(request: Request) -> bool:
        try:
            token = signer.loads(request.cookies.get(COOKIE, ''), max_age=SESSION_SECONDS)
            return isinstance(token, dict) and token.get('user') == settings.username
        except BadSignature:
            return False

    lan_origin = is_lan_origin(settings.origin)

    def attempt_bucket(request: Request) -> deque:
        # Prefer the LAN Caddy peer header on loopback; only trust Cloudflare's
        # header in non-LAN tunnel mode when X-TierAct-Peer is absent.
        address = trusted_client_peer(request, lan_origin=lan_origin)
        now = time.monotonic()
        bucket = failures.setdefault(address, deque())
        failures.move_to_end(address)
        while bucket and now - bucket[0] >= 60:
            bucket.popleft()
        if len(failures) > 1024:
            failures.popitem(last=False)
        return bucket

    def error(detail, status):
        return JSONResponse({'detail': detail}, status_code=status)

    @app.middleware('http')
    async def security_headers(request, call_next):
        response = await call_next(request)
        if (request.method in ('GET', 'HEAD') and response.status_code in (200, 304)
                and request.url.path.startswith(IMMUTABLE_STATIC_PREFIXES)):
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        else:
            response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; media-src 'self'; "
            "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        return response

    @app.get('/login')
    async def login_page():
        return FileResponse(ASSETS / 'index.html')

    @app.post('/login/session')
    async def login(request: Request):
        if request.headers.get('origin') != settings.origin:
            return error('登录请求来源无效，请从分享链接重新打开。', 403)
        if not remaining():
            return error('本次测试访问已结束，请联系 TierAct 团队。', 410)
        bucket = attempt_bucket(request)
        if len(bucket) >= 10:
            return JSONResponse({'detail': '尝试次数较多，请等待一分钟后重试。'}, 429,
                                headers={'Retry-After': '60'})
        if request.headers.get('content-type', '').split(';')[0] != 'application/json':
            return error('请使用登录页面提交账号和密码。', 415)
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 4096:
                return error('登录内容过长。', 413)
        try:
            data = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            return error('登录内容无效，请重新输入。', 400)
        if not isinstance(data, dict) or not credentials_match(data.get('username'), data.get('password')):
            bucket.append(time.monotonic())
            return error('账号或密码不正确，请检查后重试。', 401)
        bucket.clear()
        response = JSONResponse({'ok': True})
        response.set_cookie(COOKIE, signer.dumps({'user': settings.username}),
                            max_age=min(SESSION_SECONDS, remaining()),
                            secure=True, httponly=True, samesite='lax', path='/')
        return response

    @app.post('/login/logout')
    async def logout(request: Request):
        if request.headers.get('origin') != settings.origin:
            return error('退出请求来源无效。', 403)
        response = JSONResponse({'ok': True})
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite='lax', path='/')
        return response

    @app.get('/access/verify')
    async def verify(request: Request):
        if remaining():
            if session_valid(request):
                return Response(status_code=204)
            # Preserve already-authenticated browsers and existing HTTP clients.
            header = request.headers.get('authorization', '')
            if header.startswith('Basic ') and len(header) <= 4096:
                bucket = attempt_bucket(request)
                if len(bucket) >= 10:
                    return error('尝试次数较多，请等待一分钟后重试。', 429)
                try:
                    user, password = base64.b64decode(header[6:], validate=True).decode().split(':', 1)
                except (ValueError, UnicodeDecodeError):
                    user, password = '', ''
                if credentials_match(user, password):
                    bucket.clear()
                    return Response(status_code=204)
                bucket.append(time.monotonic())
        path = request.headers.get('x-forwarded-uri', '/').split('?', 1)[0]
        method = request.headers.get('x-forwarded-method', 'GET')
        if method in ('GET', 'HEAD') and not path.startswith('/api/') and 'text/html' in request.headers.get('accept', ''):
            return RedirectResponse('/login', status_code=303)
        return error('请先登录 TierAct 工作台。', 401)

    app.mount('/login/assets', StaticFiles(directory=ASSETS), name='login-assets')
    return app
