"""Server-owned browser identities. No client supplied workspace selector."""
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager
import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
from threading import Lock
import time

from itsdangerous import BadSignature, URLSafeTimedSerializer
from .access_gateway import COOKIE, SESSION_SECONDS

GUEST_COOKIE = '__Host-tieract_guest'
DEVICE_COOKIE = '__Host-tieract_device'
RECOVERY_COOKIE = '__Host-tieract_recovery'
RECOVERY_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
RECOVERY_LENGTH = 10
RECOVERY_TTL = 300
MAX_RECOVERIES = 256
PRUNE_INTERVAL = 300.0


@dataclass(frozen=True)
class Identity:
    role: str
    workspace_id: str
    name: str


class IdentityStore:
    def __init__(self, path, settings, clock=time.time):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.settings = settings
        self.clock = clock
        self._prune_lock = Lock()
        self._last_prune = 0.0
        self.auth_version = 0
        key = hmac.new(settings.session_key.encode(), settings.password.encode(), hashlib.sha256).digest()
        self.signer = URLSafeTimedSerializer(key, salt='tieract-public-preview-v1')
        self.recovery_key = hmac.digest(key, b'tieract-workspace-recovery-v1', 'sha256')
        with self.db() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA busy_timeout=8000')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS visitors (
                    id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS guest_sessions (
                    token_hash TEXT PRIMARY KEY, visitor_id TEXT NOT NULL,
                    expires REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS guest_devices (
                    token_hash TEXT PRIMARY KEY, visitor_id TEXT NOT NULL,
                    expires REAL NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS guest_recoveries (
                    receiver_hash TEXT PRIMARY KEY, code_hash TEXT UNIQUE NOT NULL,
                    expires REAL NOT NULL, source_hash TEXT);
                CREATE INDEX IF NOT EXISTS idx_guest_sessions_expires ON guest_sessions(expires);
                CREATE INDEX IF NOT EXISTS idx_guest_recoveries_expires ON guest_recoveries(expires);
            ''')
        os.chmod(self.path, 0o600)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=8.0)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA busy_timeout=8000')
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _prune_in_tx(db, now):
        db.execute('DELETE FROM guest_sessions WHERE expires<=? OR revoked=1', (now,))
        db.execute('DELETE FROM guest_recoveries WHERE expires<=?', (now,))

    def _maybe_prune(self, db, now):
        mono = time.monotonic()
        with self._prune_lock:
            if mono - self._last_prune < PRUNE_INTERVAL:
                return
            self._last_prune = mono
        self._prune_in_tx(db, now)

    def prune_expired(self):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            now = self.clock()
            self._prune_in_tx(db, now)
        with self._prune_lock:
            self._last_prune = time.monotonic()

    def remaining(self):
        return max(0, int(self.settings.expires_at.timestamp() - self.clock()))

    def workspace_active(self,workspace_id):
        if not self.remaining():return False
        with self.db() as db:
            return db.execute('SELECT 1 FROM visitors WHERE id=? AND revoked=0 AND expires>?',
                              (workspace_id,self.clock())).fetchone() is not None

    def guest(self, token):
        if not self.remaining() or not isinstance(token, str) or not 32 <= len(token) <= 128:
            return None
        with self.db() as db:
            row = db.execute('''SELECT v.id,v.name,v.expires,v.revoked FROM visitors v
                JOIN guest_sessions s ON s.visitor_id=v.id WHERE s.token_hash=? AND s.revoked=0 AND s.expires>?''',
                             (hashlib.sha256(token.encode()).hexdigest(),self.clock())).fetchone()
        if not row or row['revoked'] or row['expires'] <= self.clock():
            return None
        return Identity('guest', row['id'], row['name'])

    def create_guest(self, *, max_visitors=None):
        if not self.remaining():
            raise PermissionError('本次访问已结束。')
        token = secrets.token_urlsafe(32)
        workspace_id = secrets.token_hex(16)
        name = '访客工作区'
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        deadline = self.settings.expires_at.timestamp()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            now = self.clock()
            if now >= deadline:
                raise PermissionError('本次访问已结束。')
            self._maybe_prune(db, now)
            if max_visitors is not None:
                count = db.execute('SELECT COUNT(*) FROM visitors WHERE revoked=0 AND expires>?', (now,)).fetchone()[0]
                if count >= max_visitors:
                    raise OverflowError('访客存储容量已满，已有工作区仍可恢复。')
            db.execute('INSERT INTO visitors(id,token_hash,name,created,expires) VALUES(?,?,?,?,?)',
                       (workspace_id, token_hash, name, now, deadline))
            db.execute('INSERT INTO guest_sessions(token_hash,visitor_id,expires) VALUES(?,?,?)',
                       (token_hash, workspace_id, deadline))
        return token, Identity('guest', workspace_id, name)

    def create_guest_with_device(self, *, max_visitors=None):
        if not self.remaining():
            raise PermissionError('本次访问已结束。')
        token = secrets.token_urlsafe(32)
        device_token = secrets.token_urlsafe(32)
        workspace_id = secrets.token_hex(16)
        name = '访客工作区'
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        device_hash = hashlib.sha256(device_token.encode()).hexdigest()
        deadline = self.settings.expires_at.timestamp()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            now = self.clock()
            if now >= deadline:
                raise PermissionError('本次访问已结束。')
            self._maybe_prune(db, now)
            if max_visitors is not None:
                count = db.execute('SELECT COUNT(*) FROM visitors WHERE revoked=0 AND expires>?', (now,)).fetchone()[0]
                if count >= max_visitors:
                    raise OverflowError('访客存储容量已满，已有工作区仍可恢复。')
            db.execute('INSERT INTO visitors(id,token_hash,name,created,expires) VALUES(?,?,?,?,?)',
                       (workspace_id, token_hash, name, now, deadline))
            db.execute('INSERT INTO guest_sessions(token_hash,visitor_id,expires) VALUES(?,?,?)',
                       (token_hash, workspace_id, deadline))
            db.execute('INSERT INTO guest_devices(token_hash,visitor_id,expires) VALUES(?,?,?)',
                       (device_hash, workspace_id, deadline))
        return token, device_token, Identity('guest', workspace_id, name)

    def create_device(self, identity):
        token=secrets.token_urlsafe(32)
        with self.db() as db:
            db.execute('INSERT INTO guest_devices(token_hash,visitor_id,expires) VALUES(?,?,?)',
                       (hashlib.sha256(token.encode()).hexdigest(),identity.workspace_id,self.settings.expires_at.timestamp()))
        return token

    def device(self, token):
        if not self.remaining() or not isinstance(token,str) or not 32<=len(token)<=128: return None
        with self.db() as db:
            row=db.execute('''SELECT v.id,v.name FROM visitors v JOIN guest_devices d ON d.visitor_id=v.id
                WHERE d.token_hash=? AND d.revoked=0 AND v.revoked=0 AND d.expires>? AND v.expires>?''',
                (hashlib.sha256(token.encode()).hexdigest(),self.clock(),self.clock())).fetchone()
        return Identity('guest',row['id'],row['name']) if row else None

    def resume(self, identity):
        token=secrets.token_urlsafe(32)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._maybe_prune(db, self.clock())
            db.execute('INSERT INTO guest_sessions(token_hash,visitor_id,expires) VALUES(?,?,?)',
                       (hashlib.sha256(token.encode()).hexdigest(),identity.workspace_id,self.settings.expires_at.timestamp()))
        return token

    def _recovery_hash(self, purpose, value):
        return hmac.digest(self.recovery_key, purpose + value.encode('ascii'), 'sha256').hex()

    def _receiver_hash(self, receiver):
        if isinstance(receiver, str) and len(receiver) == 43 and receiver.isascii():
            return self._recovery_hash(b'receiver:', receiver)
        return None

    def cancel_recovery(self, receiver):
        receiver_hash = self._receiver_hash(receiver)
        if receiver_hash is not None:
            with self.db() as db:
                db.execute('DELETE FROM guest_recoveries WHERE receiver_hash=?', (receiver_hash,))

    def start_recovery(self, previous_receiver):
        receiver = secrets.token_urlsafe(32)
        deadline = self.settings.expires_at.timestamp()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            now = self.clock()
            lifetime = min(RECOVERY_TTL, int(deadline - now))
            if lifetime <= 0:
                raise PermissionError('本次访问已结束。')
            db.execute('DELETE FROM guest_recoveries WHERE expires<=? OR receiver_hash=?',
                       (now, self._receiver_hash(previous_receiver)))
            if db.execute('SELECT COUNT(*) FROM guest_recoveries').fetchone()[0] >= MAX_RECOVERIES:
                raise OverflowError('恢复请求较多，请稍后重试。')
            for _ in range(3):
                code = ''.join(secrets.choice(RECOVERY_ALPHABET) for _ in range(RECOVERY_LENGTH))
                inserted = db.execute('''INSERT OR IGNORE INTO guest_recoveries(receiver_hash,code_hash,expires)
                    VALUES(?,?,?)''', (self._receiver_hash(receiver), self._recovery_hash(b'code:', code), now + lifetime))
                if inserted.rowcount:
                    return receiver, code, lifetime
            raise OverflowError('恢复请求较多，请稍后重试。')

    @staticmethod
    def _recovery_source(db, token_hash, now):
        return db.execute('''SELECT v.id, MIN(v.expires,s.expires) AS expires
            FROM guest_sessions s JOIN visitors v ON v.id=s.visitor_id
            WHERE s.token_hash=? AND s.revoked=0 AND v.revoked=0 AND s.expires>? AND v.expires>?''',
            (token_hash, now, now)).fetchone()

    def approve_recovery(self, code, source_token):
        if (len(code) != RECOVERY_LENGTH or any(c not in RECOVERY_ALPHABET for c in code)
                or not isinstance(source_token, str) or not 32 <= len(source_token) <= 128):
            return False
        code_hash = self._recovery_hash(b'code:', code)
        source_hash = hashlib.sha256(source_token.encode()).hexdigest()
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            now = self.clock()
            if now >= self.settings.expires_at.timestamp() or not self._recovery_source(db, source_hash, now):
                return False
            approved = db.execute('''UPDATE guest_recoveries SET source_hash=?
                WHERE code_hash=? AND expires>? AND source_hash IS NULL''', (source_hash, code_hash, now))
            return approved.rowcount == 1

    def finish_recovery(self, receiver):
        receiver_hash = self._receiver_hash(receiver)
        if receiver_hash is None:
            return 'expired', None, 0
        with self.db() as db:
            # Recheck the approving session and exchange the request for the
            # login in one transaction. A second redemption cannot mint a session.
            db.execute('BEGIN IMMEDIATE')
            now = self.clock()
            deadline = self.settings.expires_at.timestamp()
            recovery = db.execute('SELECT source_hash FROM guest_recoveries WHERE receiver_hash=? AND expires>?',
                                  (receiver_hash, now)).fetchone()
            if not recovery or now >= deadline:
                return 'expired', None, 0
            source_hash = recovery['source_hash']
            if source_hash is None:
                return 'pending', None, 0
            source = self._recovery_source(db, source_hash, now)
            db.execute('DELETE FROM guest_recoveries WHERE receiver_hash=?', (receiver_hash,))
            if not source:
                return 'expired', None, 0
            lifetime = int(min(source['expires'], deadline) - now)
            if lifetime <= 0:
                return 'expired', None, 0
            token = secrets.token_urlsafe(32)
            db.execute('INSERT INTO guest_sessions(token_hash,visitor_id,expires) VALUES(?,?,?)',
                       (hashlib.sha256(token.encode()).hexdigest(), source['id'], now + lifetime))
            return 'ready', token, lifetime

    def resolve(self, request):
        if not self.remaining():
            return None
        # Existing signed administrator sessions retain the same signing contract.
        try:
            token = self.signer.loads(request.cookies.get(COOKIE, ''), max_age=SESSION_SECONDS)
            if isinstance(token, dict) and token.get('user') == self.settings.username:
                return Identity('maintenance', 'legacy', '维护工作区')
        except BadSignature:
            pass
        header = request.headers.get('authorization', '')
        if header.startswith('Basic ') and len(header) <= 4096:
            try:
                user, password = base64.b64decode(header[6:], validate=True).decode().split(':', 1)
                if (hmac.compare_digest(user.encode(), self.settings.username.encode()) and
                        hmac.compare_digest(password.encode(), self.settings.password.encode())):
                    return Identity('maintenance', 'legacy', '维护工作区')
            except (ValueError, UnicodeDecodeError):
                pass
        return self.guest(request.cookies.get(GUEST_COOKIE))

    def rename(self, identity, name):
        if identity.role != 'guest':
            raise ValueError('现有共享工作区名称保持不变。')
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or any(ord(c) < 32 for c in name):
            raise ValueError('名称须为1–80个可见字符。')
        with self.db() as db:
            db.execute('UPDATE visitors SET name=? WHERE id=? AND revoked=0', (name.strip(), identity.workspace_id))
        return Identity('guest', identity.workspace_id, name.strip())

    def revoke(self, token):
        if isinstance(token, str) and len(token) <= 128:
            with self.db() as db:
                db.execute('UPDATE guest_sessions SET revoked=1 WHERE token_hash=?',
                           (hashlib.sha256(token.encode()).hexdigest(),))
            with self._prune_lock:
                self.auth_version += 1
