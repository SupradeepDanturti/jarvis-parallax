"""Remember explicitly approved browsers using hashed, revocable credentials."""
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from fastapi import HTTPException

DEVICE_TTL = 180 * 86400
PENDING_TTL = 600
COOKIE = 'g16_device'
ALL_SCOPES = ('telemetry', 'media', 'apps', 'macros', 'obs', 'chat', 'approvals')
PIN_RE = re.compile(r'^[0-9]{4,8}$')
PIN_ITERATIONS = 200_000
PIN_MAX_FAILURES = 5
PIN_WINDOW_SECONDS = 60.0


def _default_scopes() -> dict[str, bool]:
    return {scope: True for scope in ALL_SCOPES}


def _normalize_scopes(raw) -> dict[str, bool]:
    defaults = _default_scopes()
    if not raw:
        return defaults
    parsed = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return defaults
    if not isinstance(parsed, dict):
        return defaults
    for scope in ALL_SCOPES:
        value = parsed.get(scope)
        if isinstance(value, bool):
            defaults[scope] = value
    return defaults


class DeviceStore:
    def __init__(self, database=':memory:'):
        if str(database) != ':memory:':
            Path(database).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(database), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.execute('''CREATE TABLE IF NOT EXISTS devices (
                id TEXT PRIMARY KEY, credential_hash TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL, address TEXT NOT NULL, role TEXT NOT NULL,
                status TEXT NOT NULL, created REAL NOT NULL,
                expires REAL NOT NULL, last_seen REAL NOT NULL,
                scopes TEXT)''')
            columns = {row['name'] for row in self.db.execute('PRAGMA table_info(devices)')}
            if 'scopes' not in columns:
                self.db.execute('ALTER TABLE devices ADD COLUMN scopes TEXT')

    @staticmethod
    def digest(token):
        return hashlib.sha256(token.encode()).hexdigest()

    @staticmethod
    def public(row):
        if row is None:
            return None
        device = {key: row[key] for key in row.keys() if key != 'credential_hash'}
        device['fingerprint'] = device['id'][:8].upper()
        device['scopes'] = _normalize_scopes(device.get('scopes'))
        if device['expires'] <= time.time() and device['status'] != 'revoked':
            device['status'] = 'expired'
        return device

    @staticmethod
    def has_scope(device, scope: str) -> bool:
        if not device:
            return False
        if device.get('role') == 'owner':
            return True
        if scope not in ALL_SCOPES:
            return False
        scopes = device.get('scopes')
        if not isinstance(scopes, dict):
            return True
        return bool(scopes.get(scope, True))

    def create(self, name, address, owner=False):
        now = time.time()
        with self.lock, self.db:
            self.db.execute("DELETE FROM devices WHERE status='pending' AND expires < ?", (now,))
            count = self.db.execute("SELECT count(*) FROM devices WHERE status='pending'").fetchone()[0]
            if count >= 64 and not owner:
                raise HTTPException(429, 'Too many pending device requests.')
            token = secrets.token_urlsafe(32)
            device_id = secrets.token_hex(16)
            self.db.execute(
                '''INSERT INTO devices
                   (id, credential_hash, name, address, role, status, created, expires, last_seen, scopes)
                   VALUES (?,?,?,?,?,?,?,?,?,?)''',
                (device_id, self.digest(token), name, address,
                 'owner' if owner else 'device', 'approved' if owner else 'pending',
                 now, now + (DEVICE_TTL if owner else PENDING_TTL), now,
                 json.dumps(_default_scopes())))
        return token, self.lookup(token)

    def lookup(self, token):
        if not token or len(token) > 128:
            return None
        with self.lock:
            row = self.db.execute('SELECT * FROM devices WHERE credential_hash=?',
                                  (self.digest(token),)).fetchone()
            return self.public(row)

    def valid(self, token):
        device = self.lookup(token)
        return device if device and device['status'] == 'approved' else None

    def list(self):
        with self.lock:
            return [self.public(row) for row in self.db.execute('SELECT * FROM devices ORDER BY created DESC')]

    def approve(self, device_id):
        with self.lock, self.db:
            cursor = self.db.execute("UPDATE devices SET status='approved',expires=? WHERE id=? AND status='pending' AND expires>?",
                                     (time.time() + DEVICE_TTL, device_id, time.time()))
            if not cursor.rowcount:
                raise HTTPException(409, 'This request expired or is no longer pending.')

    def set_scopes(self, device_id, scopes: dict):
        if not isinstance(scopes, dict) or not set(scopes.keys()).issubset(ALL_SCOPES):
            raise HTTPException(422, 'Scopes must use supported capability names.')
        if not all(type(value) is bool for value in scopes.values()):
            raise HTTPException(422, 'Scope values must be booleans.')
        with self.lock, self.db:
            row = self.db.execute('SELECT scopes FROM devices WHERE id=?', (device_id,)).fetchone()
            if row is None:
                raise HTTPException(404, 'Device not found.')
            merged = _normalize_scopes(row['scopes'])
            merged.update(scopes)
            self.db.execute('UPDATE devices SET scopes=? WHERE id=?', (json.dumps(merged), device_id))
            updated = self.db.execute('SELECT * FROM devices WHERE id=?', (device_id,)).fetchone()
            return self.public(updated)

    def revoke(self, device_id):
        with self.lock, self.db:
            cursor = self.db.execute("UPDATE devices SET status='revoked' WHERE id=?", (device_id,))
            if not cursor.rowcount:
                raise HTTPException(404, 'Device not found.')

    def touch(self, token):
        with self.lock, self.db:
            self.db.execute('UPDATE devices SET last_seen=? WHERE credential_hash=? AND last_seen<?',
                            (time.time(), self.digest(token), time.time() - 60))


has_scope = DeviceStore.has_scope


class PinStore:
    """Optional owner Step-Up PIN stored as PBKDF2-HMAC-SHA256 with random salt."""

    def __init__(self, path=None, monotonic=time.monotonic):
        self.path = Path(path) if path else None
        self.monotonic = monotonic
        self.lock = threading.RLock()
        self._salt: bytes | None = None
        self._hash: bytes | None = None
        self._iterations: int = PIN_ITERATIONS
        self._failures: list[float] = []
        self._load()

    def _load(self):
        if not self.path or not self.path.is_file():
            return
        try:
            if self.path.stat().st_size > 4096:
                return
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                return
            salt = bytes.fromhex(str(data['salt']))
            digest = bytes.fromhex(str(data['hash']))
            iterations = int(data.get('iterations', PIN_ITERATIONS))
            if len(salt) < 16 or len(digest) != 32 or iterations < 100_000:
                return
            self._salt = salt
            self._hash = digest
            self._iterations = iterations
        except (OSError, KeyError, ValueError, TypeError):
            self._salt = None
            self._hash = None

    def _save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            'iterations': self._iterations,
            'salt': self._salt.hex(),
            'hash': self._hash.hex(),
        }
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(payload), encoding='utf-8')
        temporary.replace(self.path)

    def _prune_failures(self, now: float):
        cutoff = now - PIN_WINDOW_SECONDS
        self._failures = [ts for ts in self._failures if ts > cutoff]

    def configured(self) -> bool:
        with self.lock:
            return self._hash is not None and self._salt is not None

    def set_pin(self, pin: str) -> dict:
        if not isinstance(pin, str) or not PIN_RE.fullmatch(pin):
            raise HTTPException(422, 'PIN must be 4 to 8 digits.')
        salt = secrets.token_bytes(16)
        digest = hashlib.pbkdf2_hmac('sha256', pin.encode('utf-8'), salt, PIN_ITERATIONS)
        with self.lock:
            self._salt = salt
            self._hash = digest
            self._iterations = PIN_ITERATIONS
            self._failures.clear()
            self._save()
        return {'configured': True}

    def clear_pin(self) -> dict:
        with self.lock:
            self._salt = None
            self._hash = None
            self._iterations = PIN_ITERATIONS
            self._failures.clear()
            if self.path:
                try:
                    self.path.unlink(missing_ok=True)
                except OSError:
                    pass
        return {'configured': False}

    def verify(self, pin: str | None) -> None:
        with self.lock:
            if self._hash is None or self._salt is None:
                return
            now = self.monotonic()
            self._prune_failures(now)
            if len(self._failures) >= PIN_MAX_FAILURES:
                raise HTTPException(429, 'Too many failed PIN attempts. Wait a minute and try again.')
            if not isinstance(pin, str) or not PIN_RE.fullmatch(pin):
                self._failures.append(now)
                raise HTTPException(403, 'Valid owner Step-Up PIN required.')
            candidate = hashlib.pbkdf2_hmac('sha256', pin.encode('utf-8'), self._salt, self._iterations)
            if not hmac.compare_digest(candidate, self._hash):
                self._failures.append(now)
                raise HTTPException(403, 'Valid owner Step-Up PIN required.')
            self._failures.clear()
