"""Owner-only HTTPS bridge for ChatGPT device-code sign-in & OpenCode keys via local Harness."""
from __future__ import annotations

import json
import re
from typing import Literal
import urllib.parse

import httpx
from fastapi import APIRouter, Depends, HTTPException
from personal_harness_client import HarnessError
from pydantic import BaseModel, ConfigDict, Field

from ..security import require_origin
from .dashboard import credentials, workspace

CHATGPT_DEVICE_URL = 'https://auth.openai.com/codex/device'
CHATGPT_OAUTH_HOST = 'auth.openai.com'
CHATGPT_OAUTH_PATH = '/oauth/authorize'
CHATGPT_OAUTH_REDIRECT_URI = 'http://localhost:1455/auth/callback'
MODEL_SLUG_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')
ALLOWED_CHATGPT_ACTIONS = ('connect', 'cancel', 'disconnect', 'refresh')
ALLOWED_CHATGPT_MODES = ('browser', 'device')
ALLOWED_OPENCODE_ACTIONS = ('connect', 'disconnect')


def _sanitize_chatgpt_url(raw_url) -> str | None:
    if not isinstance(raw_url, str):
        return None
    if raw_url == CHATGPT_DEVICE_URL:
        return CHATGPT_DEVICE_URL
    parsed = urllib.parse.urlsplit(raw_url)
    if (
        parsed.scheme != 'https'
        or parsed.netloc != CHATGPT_OAUTH_HOST
        or parsed.path != CHATGPT_OAUTH_PATH
        or parsed.fragment != ''
    ):
        return None
    qs = urllib.parse.parse_qs(parsed.query, strict_parsing=False)
    if (
        qs.get('response_type') != ['code']
        or qs.get('code_challenge_method') != ['S256']
        or qs.get('redirect_uri') != [CHATGPT_OAUTH_REDIRECT_URI]
    ):
        return None
    return raw_url


def _clean(value, limit: int = 240) -> str:
    if value is None:
        return ''
    text = ''.join(ch for ch in str(value) if ord(ch) >= 32 and ord(ch) != 127)
    return text.strip()[:limit]


def _safe_int(value, default: int = 0) -> int:
    try:
        parsed = int(value)
        return parsed if parsed >= 0 else default
    except (TypeError, ValueError):
        return default


def _unlinked_status() -> dict:
    return {
        'harnessLinked': False,
        'harnessReachable': False,
        'available': False,
        'chatgpt': {'connected': False, 'pending': False},
        'opencode': {'connected': False, 'count': 0},
        'error': None,
    }


def _unreachable_status(error: str = 'Local Personal Agent Harness is unreachable right now.') -> dict:
    return {
        'harnessLinked': True,
        'harnessReachable': False,
        'available': False,
        'chatgpt': {'connected': False, 'pending': False},
        'opencode': {'connected': False, 'count': 0},
        'error': _clean(error, 200) or 'Local Personal Agent Harness is unreachable right now.',
    }


def _sanitize_status(payload: dict) -> dict:
    cg = payload.get('chatgpt') if isinstance(payload.get('chatgpt'), dict) else {}
    oc = payload.get('opencode') if isinstance(payload.get('opencode'), dict) else {}

    raw_url = cg.get('url')
    safe_url = _sanitize_chatgpt_url(raw_url)
    raw_mode = cg.get('mode')
    safe_mode = (
        raw_mode
        if raw_mode in ALLOWED_CHATGPT_MODES
        else ('device' if cg.get('code') else ('browser' if safe_url and safe_url != CHATGPT_DEVICE_URL else ''))
    )

    chatgpt_out = {
        'connected': bool(cg.get('connected') is True),
        'pending': bool(cg.get('pending') is True),
        'mode': safe_mode,
        'code': _clean(cg.get('code'), 64) if cg.get('code') else '',
        'url': safe_url,
        'model': _clean(cg.get('model'), 128) if cg.get('model') else '',
        'count': _safe_int(cg.get('count'), 0),
        'error': _clean(cg.get('error'), 240) if cg.get('error') else None,
    }
    opencode_out = {
        'connected': bool(oc.get('connected') is True),
        'count': _safe_int(oc.get('count'), 0),
    }
    return {
        'harnessLinked': True,
        'harnessReachable': True,
        'available': bool(payload.get('available') is True),
        'chatgpt': chatgpt_out,
        'opencode': opencode_out,
        'error': _clean(payload.get('error'), 240) if payload.get('error') else None,
    }


def _extract_error(upstream: httpx.Response, fallback: str, secret: str | None = None) -> str:
    detail = fallback
    try:
        err = upstream.json()
        if isinstance(err, dict):
            raw = err.get('detail') or err.get('error')
            if isinstance(raw, str):
                cleaned = _clean(raw, 200)
                if cleaned:
                    detail = cleaned
    except ValueError:
        pass
    if secret and secret in detail:
        return fallback
    return detail


class ChatGptSignInBridge:
    """Forwards model-account flows to the linked local Harness without exposing HARNESS_TOKEN."""

    def __init__(self, chat_service, client_factory=None):
        self.chat = chat_service
        self.client_factory = client_factory or (lambda: workspace(self.chat.voice.directory))

    def _is_linked(self) -> bool:
        directory = getattr(self.chat.voice, 'directory', None)
        return bool(directory and credentials(directory).is_file())

    async def status(self) -> dict:
        if not self._is_linked():
            return _unlinked_status()
        try:
            client = self.client_factory()
            upstream = await client.forward('GET', 'api/model-accounts')
        except (HarnessError, httpx.HTTPError, OSError):
            return _unreachable_status()
        if upstream.status_code >= 400:
            return _unreachable_status(_extract_error(upstream, 'Model account status is unavailable right now.'))
        try:
            payload = upstream.json()
        except ValueError:
            return _unreachable_status('Received an invalid response from the local workspace.')
        if not isinstance(payload, dict):
            return _unreachable_status('Received an invalid response from the local workspace.')
        return _sanitize_status(payload)

    async def update_chatgpt(self, action: str, model: str | None = None, mode: str | None = None) -> dict:
        if action not in ALLOWED_CHATGPT_ACTIONS:
            raise HTTPException(400, 'Unsupported ChatGPT account action.')
        payload: dict[str, str] = {'action': action}
        if model is not None:
            cleaned_model = model.strip()
            if not MODEL_SLUG_RE.fullmatch(cleaned_model):
                raise HTTPException(400, 'Invalid model identifier.')
            if action == 'connect':
                payload['model'] = cleaned_model
        if mode is not None and action == 'connect':
            if mode not in ALLOWED_CHATGPT_MODES:
                raise HTTPException(400, 'Unsupported ChatGPT sign-in mode.')
            payload['mode'] = mode
        if not self._is_linked():
            raise HTTPException(409, 'Connect the local Personal Agent Harness on this PC first.')
        body = json.dumps(payload).encode('utf-8')
        try:
            client = self.client_factory()
            upstream = await client.forward('POST', 'api/model-accounts/chatgpt', b'', body)
        except (HarnessError, httpx.HTTPError, OSError):
            raise HTTPException(503, 'Could not reach the local Personal Agent Harness.') from None
        if upstream.status_code >= 400:
            code = upstream.status_code if 400 <= upstream.status_code < 500 else 502
            raise HTTPException(code, _extract_error(upstream, 'Could not update ChatGPT connection.'))
        try:
            data = upstream.json()
        except ValueError:
            raise HTTPException(502, 'Unexpected response from the local workspace.') from None
        if not isinstance(data, dict):
            raise HTTPException(502, 'Unexpected response from the local workspace.')
        return _sanitize_status(data)

    async def update_opencode(self, action: str, key: str | None = None) -> dict:
        if action not in ALLOWED_OPENCODE_ACTIONS:
            raise HTTPException(400, 'Unsupported OpenCode account action.')
        payload: dict[str, str] = {'action': action}
        cleaned_key: str | None = None
        if action == 'connect':
            if not isinstance(key, str):
                raise HTTPException(400, 'Enter an OpenCode Console API key.')
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in key):
                raise HTTPException(400, 'Enter a valid OpenCode Console API key.')
            cleaned_key = key.strip()
            if not 1 <= len(cleaned_key) <= 2048:
                raise HTTPException(400, 'Enter a valid OpenCode Console API key.')
            payload['key'] = cleaned_key
        if not self._is_linked():
            raise HTTPException(409, 'Connect the local Personal Agent Harness on this PC first.')
        body = json.dumps(payload).encode('utf-8')
        try:
            client = self.client_factory()
            upstream = await client.forward('POST', 'api/model-accounts/opencode', b'', body)
        except (HarnessError, httpx.HTTPError, OSError):
            raise HTTPException(503, 'Could not reach the local Personal Agent Harness.') from None
        if upstream.status_code >= 400:
            code = upstream.status_code if 400 <= upstream.status_code < 500 else 502
            raise HTTPException(
                code,
                _extract_error(upstream, 'Could not update OpenCode connection.', secret=cleaned_key),
            )
        try:
            data = upstream.json()
        except ValueError:
            raise HTTPException(502, 'Unexpected response from the local workspace.') from None
        if not isinstance(data, dict):
            raise HTTPException(502, 'Unexpected response from the local workspace.')
        return _sanitize_status(data)


class ChatGptActionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['connect', 'cancel', 'disconnect', 'refresh']
    model: str | None = Field(default=None, min_length=1, max_length=128, pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')
    mode: Literal['browser', 'device'] | None = None


class OpenCodeActionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['connect', 'disconnect']
    key: str | None = Field(default=None, max_length=2048)


def chatgpt_signin_router(bridge: ChatGptSignInBridge, owner) -> APIRouter:
    router = APIRouter(prefix='/api/setup', tags=['setup-accounts'])

    @router.get('/chatgpt', dependencies=[Depends(owner)])
    async def get_chatgpt_status():
        return await bridge.status()

    @router.post('/chatgpt', dependencies=[Depends(owner), Depends(require_origin)])
    async def post_chatgpt_action(body: ChatGptActionRequest):
        return await bridge.update_chatgpt(body.action, body.model, body.mode)

    @router.post('/opencode', dependencies=[Depends(owner), Depends(require_origin)])
    async def post_opencode_action(body: OpenCodeActionRequest):
        return await bridge.update_opencode(body.action, body.key)

    return router
