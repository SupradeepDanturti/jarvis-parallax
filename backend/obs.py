"""Localhost-only OBS Studio WebSocket v5 control with single-use action nonces."""
import asyncio
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .security import require_origin
from .tls import dpapi

LOOPBACK_HOSTS = {'127.0.0.1', 'localhost'}
OBS_ACTIONS = ('start-stream', 'stop-stream', 'start-record', 'stop-record')
OBS_ACTION_REQUESTS = {
    'start-stream': ('StartStream', 'Stream started.'),
    'stop-stream': ('StopStream', 'Stream stopped.'),
    'start-record': ('StartRecord', 'Recording started.'),
    'stop-record': ('StopRecord', 'Recording stopped.'),
}
CONFIRM_TTL = 30.0
MAX_NONCES = 16


def obs_auth_secret(password: str, salt: str, challenge: str) -> str:
    """Compute the OBS WebSocket v5 SHA-256 authentication string."""
    secret = base64.b64encode(hashlib.sha256((password + salt).encode('utf-8')).digest()).decode('ascii')
    return base64.b64encode(hashlib.sha256((secret + challenge).encode('utf-8')).digest()).decode('ascii')


def validate_obs_host(host: str) -> str:
    cleaned = (host or '').strip().lower()
    if cleaned not in LOOPBACK_HOSTS:
        raise ValueError('OBS host must be 127.0.0.1 or localhost.')
    return cleaned


def validate_obs_port(port: int) -> int:
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError('OBS port must be between 1024 and 65535.')
    return port


def _clean_scene_name(name: str) -> str:
    if not isinstance(name, str):
        raise ValueError('Scene name must be text.')
    cleaned = name.strip()
    if not 1 <= len(cleaned) <= 80 or any(ord(c) < 32 or ord(c) == 127 for c in cleaned):
        raise ValueError('Scene name must be 1 to 80 printable characters.')
    return cleaned


async def _ws_exchange(host: str, port: int, password: str, request_type: str, request_data: dict | None = None) -> dict:
    import websockets

    uri = f'ws://{host}:{port}'
    async with websockets.connect(uri, open_timeout=2.5, close_timeout=1.0, max_size=512 * 1024) as ws:
        hello = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.5))
        if hello.get('op') != 0:
            raise RuntimeError('Unexpected OBS greeting.')
        identify_data: dict = {'rpcVersion': 1, 'eventSubscriptions': 0}
        auth_info = (hello.get('d') or {}).get('authentication')
        if auth_info:
            if not password:
                raise RuntimeError('OBS requires a WebSocket password.')
            identify_data['authentication'] = obs_auth_secret(
                password,
                str(auth_info.get('salt', '')),
                str(auth_info.get('challenge', '')),
            )
        await ws.send(json.dumps({'op': 1, 'd': identify_data}))
        identified = json.loads(await asyncio.wait_for(ws.recv(), timeout=2.5))
        if identified.get('op') != 2:
            raise RuntimeError('OBS authentication failed.')
        req_id = secrets.token_hex(8)
        payload: dict = {'requestType': request_type, 'requestId': req_id}
        if request_data:
            payload['requestData'] = request_data
        await ws.send(json.dumps({'op': 6, 'd': payload}))
        while True:
            message = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
            if message.get('op') == 7 and (message.get('d') or {}).get('requestId') == req_id:
                data = message['d']
                status = data.get('requestStatus') or {}
                if not status.get('result'):
                    comment = str(status.get('comment') or 'OBS rejected the request.')[:160]
                    raise RuntimeError(comment)
                return data.get('responseData') or {}


def default_obs_transport(request_type: str, params: dict, config: dict) -> dict:
    if importlib.util.find_spec('websockets') is None:
        raise RuntimeError('Install the websockets package to control OBS Studio.')
    return asyncio.run(
        _ws_exchange(
            config['host'],
            config['port'],
            config.get('password', ''),
            request_type,
            params or None,
        )
    )


class ObsController:
    def __init__(self, state_path=None, transport=None, wall=time.time, monotonic=time.monotonic):
        self.state_path = Path(state_path) if state_path else None
        self.transport = transport or default_obs_transport
        self.wall = wall
        self.monotonic = monotonic
        self.lock = threading.RLock()
        self.host = '127.0.0.1'
        self.port = 4455
        self._password = ''
        self._configured = False
        self._nonces: dict[str, dict] = {}
        self._load()

    def _load(self):
        if not self.state_path or not self.state_path.is_file():
            return
        try:
            if self.state_path.stat().st_size > 16384:
                return
            data = json.loads(self.state_path.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                return
            self.host = validate_obs_host(data.get('host', '127.0.0.1'))
            self.port = validate_obs_port(data.get('port', 4455))
            self._configured = True
            encrypted = data.get('passwordDpapi')
            if isinstance(encrypted, str) and encrypted and os.name == 'nt':
                self._password = dpapi(base64.b64decode(encrypted), decrypt=True).decode('utf-8')
        except (OSError, ValueError, TypeError):
            pass

    def _save(self):
        if not self.state_path:
            return
        payload: dict = {'host': self.host, 'port': self.port}
        if self._password and os.name == 'nt':
            try:
                payload['passwordDpapi'] = base64.b64encode(dpapi(self._password.encode('utf-8'))).decode('ascii')
            except OSError:
                pass
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(payload), encoding='utf-8')
        temporary.replace(self.state_path)

    def _config_snapshot(self) -> dict:
        return {'host': self.host, 'port': self.port, 'password': self._password}

    def set_config(self, host: str, port: int, password: str | None = None) -> dict:
        valid_host = validate_obs_host(host)
        valid_port = validate_obs_port(port)
        with self.lock:
            self.host = valid_host
            self.port = valid_port
            if password is not None:
                cleaned = password.strip()
                if len(cleaned) > 256:
                    raise HTTPException(400, 'OBS password is too long.')
                self._password = cleaned
            self._configured = True
            self._nonces.clear()
            self._save()
        return self.status()

    def _call(self, request_type: str, params: dict | None = None) -> dict:
        with self.lock:
            cfg = self._config_snapshot()
        return self.transport(request_type, params or {}, cfg)

    def status(self) -> dict:
        with self.lock:
            base = {
                'configured': self._configured,
                'host': self.host,
                'port': self.port,
                'connected': False,
                'streaming': False,
                'recording': False,
                'currentScene': None,
                'scenes': [],
                'error': None,
            }
        try:
            scene_data = self._call('GetSceneList') or {}
            stream_data = self._call('GetStreamStatus') or {}
            record_data = self._call('GetRecordStatus') or {}
            scenes_raw = scene_data.get('scenes') or []
            scenes = []
            for item in scenes_raw[:64]:
                if isinstance(item, dict) and isinstance(item.get('sceneName'), str):
                    scenes.append(item['sceneName'][:80])
                elif isinstance(item, str):
                    scenes.append(item[:80])
            current_scene = scene_data.get('currentProgramSceneName')
            if not isinstance(current_scene, str):
                current_scene = None
            base.update({
                'connected': True,
                'streaming': bool(stream_data.get('outputActive')),
                'recording': bool(record_data.get('outputActive')),
                'currentScene': current_scene[:80] if current_scene else None,
                'scenes': scenes,
                'error': None,
            })
        except Exception as exc:
            message = str(exc) or 'OBS Studio is not connected.'
            if self._password and self._password in message:
                message = 'OBS connection failed.'
            base['error'] = message[:180]
        return base

    def switch_scene(self, scene_name: str) -> dict:
        try:
            cleaned = _clean_scene_name(scene_name)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        try:
            self._call('SetCurrentProgramScene', {'sceneName': cleaned})
        except Exception as exc:
            message = str(exc) or 'Could not switch OBS scene.'
            if self._password and self._password in message:
                message = 'Could not switch OBS scene.'
            raise HTTPException(503, message[:180]) from None
        return {'ok': True, 'currentScene': cleaned, 'message': f'Switched OBS scene to {cleaned}.'}

    def _prune_nonces(self, now: float):
        expired = [token for token, entry in self._nonces.items() if entry['expiresMono'] <= now]
        for token in expired:
            self._nonces.pop(token, None)

    def issue_confirm(self, action: str) -> dict:
        if action not in OBS_ACTIONS:
            raise HTTPException(400, 'Unsupported OBS action.')
        with self.lock:
            now = self.monotonic()
            self._prune_nonces(now)
            if len(self._nonces) >= MAX_NONCES:
                raise HTTPException(429, 'Too many pending confirmations. Wait a moment.')
            nonce = secrets.token_hex(12)
            self._nonces[nonce] = {'action': action, 'expiresMono': now + CONFIRM_TTL}
            return {'action': action, 'nonce': nonce, 'expiresAt': (self.wall() + CONFIRM_TTL) * 1000}

    def perform_action(self, action: str, nonce: str) -> dict:
        if action not in OBS_ACTIONS:
            raise HTTPException(400, 'Unsupported OBS action.')
        with self.lock:
            now = self.monotonic()
            self._prune_nonces(now)
            entry = self._nonces.pop(nonce, None)
        if not entry or entry['action'] != action or entry['expiresMono'] <= now:
            raise HTTPException(409, 'Confirmation expired or invalid. Please confirm again.')
        request_type, done_message = OBS_ACTION_REQUESTS[action]
        try:
            self._call(request_type)
        except Exception as exc:
            message = str(exc) or 'OBS action failed.'
            if self._password and self._password in message:
                message = 'OBS action failed.'
            raise HTTPException(503, message[:180]) from None
        return {'ok': True, 'action': action, 'message': done_message}


class ObsConfigRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    host: str = Field(default='127.0.0.1', min_length=1, max_length=32)
    port: int = Field(default=4455, ge=1024, le=65535, strict=True)
    password: SecretStr | None = None


class ObsSceneRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    sceneName: str = Field(min_length=1, max_length=80)


class ObsConfirmRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['start-stream', 'stop-stream', 'start-record', 'stop-record']


class ObsActionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['start-stream', 'stop-stream', 'start-record', 'stop-record']
    nonce: str = Field(pattern=r'^[0-9a-f]{24}$')
    pin: str | None = Field(default=None, max_length=16)


def obs_router(obs: ObsController, authenticate, owner, devices=None, pin_store=None):
    router = APIRouter(prefix='/api/obs')

    def require_obs(device=Depends(authenticate)):
        if devices is not None and not devices.has_scope(device, 'obs'):
            raise HTTPException(403, 'OBS control is disabled for this device.')
        return device

    @router.get('/status', dependencies=[Depends(require_obs)])
    def status():
        return obs.status()

    @router.put('/config', dependencies=[Depends(owner), Depends(require_origin)])
    def update_config(body: ObsConfigRequest):
        try:
            password = body.password.get_secret_value() if body.password is not None else None
            return obs.set_config(body.host, body.port, password)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @router.post('/scene', dependencies=[Depends(require_obs), Depends(require_origin)])
    def set_scene(body: ObsSceneRequest):
        return obs.switch_scene(body.sceneName)

    @router.post('/confirm', dependencies=[Depends(require_obs), Depends(require_origin)])
    def confirm(body: ObsConfirmRequest):
        return obs.issue_confirm(body.action)

    @router.post('/action', dependencies=[Depends(require_origin)])
    def action(body: ObsActionRequest, device=Depends(require_obs)):
        if pin_store is not None and pin_store.configured() and device.get('role') != 'owner':
            pin_store.verify(body.pin)
        return obs.perform_action(body.action, body.nonce)

    return router
