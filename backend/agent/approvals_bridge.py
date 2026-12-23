"""HTTPS bridge to pending approvals and morning brief in Personal Agent Harness."""
import json
import re
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from personal_harness_client import HarnessError
from pydantic import BaseModel, ConfigDict, Field

from ..security import require_origin
from .dashboard import workspace

APPROVAL_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,80}$')
MAX_PENDING = 25


def _clean(value, limit: int = 240) -> str:
    if value is None:
        return ''
    text = ''.join(c for c in str(value) if ord(c) >= 32 and ord(c) != 127)
    return text.strip()[:limit]


def _preview_text(value) -> str:
    if value is None:
        return ''
    if isinstance(value, str):
        return _clean(value, 400)
    try:
        return _clean(json.dumps(value, ensure_ascii=False), 400)
    except (TypeError, ValueError):
        return _clean(value, 400)


class ApprovalsBridge:
    def __init__(self, chat_service, client_factory=None):
        self.chat = chat_service
        self.client_factory = client_factory or (lambda: workspace(self.chat.voice.directory))

    def _ready_state(self) -> tuple[bool, str | None]:
        if self.chat.available():
            return True, None
        assistant = self.chat.assistant
        if not assistant.unlocked():
            return False, 'Unlock the PC to review pending approvals.'
        if not assistant.enabled:
            return False, 'Enable the personal assistant on the PC.'
        return False, 'Connect the Personal Agent Harness on the PC.'

    async def list_pending(self) -> dict:
        ready, reason = self._ready_state()
        if not ready:
            return {'ready': False, 'reason': reason, 'pending': []}
        try:
            client = self.client_factory()
            upstream = await client.forward('GET', 'api/approvals')
            if upstream.status_code >= 400:
                return {
                    'ready': False,
                    'reason': 'Approvals are unavailable from the local Harness right now.',
                    'pending': [],
                }
            payload = upstream.json()
        except (HarnessError, httpx.HTTPError, ValueError):
            return {
                'ready': False,
                'reason': 'Could not reach the local Personal Agent Harness.',
                'pending': [],
            }

        items = (
            payload if isinstance(payload, list)
            else payload.get('approvals') if isinstance(payload, dict) and isinstance(payload.get('approvals'), list)
            else payload.get('items') if isinstance(payload, dict) and isinstance(payload.get('items'), list)
            else []
        )
        pending = []
        for item in items:
            if not isinstance(item, dict) or item.get('status') != 'pending':
                continue
            approval_id = _clean(item.get('id'), 80)
            if not approval_id:
                continue
            pending.append({
                'id': approval_id,
                'tool': _clean(item.get('tool') or item.get('toolName') or 'action', 80),
                'summary': _clean(item.get('summary') or item.get('description') or 'Pending action', 240),
                'digest': _clean(item.get('digest') or item.get('expectedDigest') or '', 128),
                'expiresAt': _clean(item.get('expiresAt'), 64) or None,
                'createdAt': _clean(item.get('createdAt'), 64) or None,
                'preview': _preview_text(item.get('preview') if 'preview' in item else item.get('arguments')),
            })
            if len(pending) >= MAX_PENDING:
                break
        return {'ready': True, 'reason': None, 'pending': pending}

    async def decide(self, approval_id: str, decision: str, expected_digest: str) -> dict:
        ready, reason = self._ready_state()
        if not ready:
            raise HTTPException(409, reason)
        if not APPROVAL_ID_RE.fullmatch(approval_id or ''):
            raise HTTPException(400, 'Invalid approval identifier.')
        if decision not in ('approve', 'reject'):
            raise HTTPException(400, 'Decision must be approve or reject.')
        digest = (expected_digest or '').strip()
        if not 1 <= len(digest) <= 128:
            raise HTTPException(400, 'Expected digest is required.')

        body = json.dumps({'decision': decision, 'expectedDigest': digest}).encode('utf-8')
        try:
            client = self.client_factory()
            upstream = await client.forward('POST', f'api/approvals/{approval_id}/decision', b'', body)
        except (HarnessError, httpx.HTTPError):
            raise HTTPException(503, 'Could not reach the local Personal Agent Harness.') from None

        if upstream.status_code >= 400:
            code = upstream.status_code if 400 <= upstream.status_code < 500 else 502
            detail = 'Approval decision could not be recorded.'
            try:
                err = upstream.json()
                if isinstance(err, dict) and isinstance(err.get('detail'), str):
                    detail = _clean(err['detail'], 180) or detail
            except ValueError:
                pass
            raise HTTPException(code, detail)

        message = 'Approval recorded.' if decision == 'approve' else 'Action rejected.'
        return {'ok': True, 'id': approval_id, 'decision': decision, 'message': message}

    async def launch_morning_brief(self) -> dict:
        ready, reason = self._ready_state()
        if not ready:
            raise HTTPException(409, reason)
        try:
            client = self.client_factory()
            upstream = await client.forward('POST', 'api/playbooks/morning-executive-brief/launch', b'', b'{}')
        except (HarnessError, httpx.HTTPError):
            return {'ok': False, 'message': 'Personal Agent Harness is not running on this PC.'}

        if upstream.status_code == 404:
            return {'ok': False, 'message': 'Morning Executive Brief playbook is not deployed in the Harness yet.'}
        if upstream.status_code >= 400:
            return {'ok': False, 'message': 'Morning desk briefing could not be started right now.'}
        return {'ok': True, 'message': 'Morning desk briefing launched.'}


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    decision: Literal['approve', 'reject']
    expectedDigest: str = Field(min_length=1, max_length=128)
    pin: str | None = Field(default=None, max_length=16)


def approvals_bridge_router(bridge: ApprovalsBridge, authenticate, devices=None, pin_store=None):
    def require_approvals(device=Depends(authenticate)):
        if devices is not None and not devices.has_scope(device, 'approvals'):
            raise HTTPException(403, 'Desk approvals are disabled for this device.')
        return device

    router = APIRouter(prefix='/api/desk', dependencies=[Depends(require_approvals)])

    def secure(request: Request):
        if request.url.scheme != 'https':
            raise HTTPException(426, 'Use the HTTPS dashboard for desk approvals.')

    @router.get('/approvals')
    async def list_approvals(request: Request):
        secure(request)
        return await bridge.list_pending()

    @router.post('/approvals/{approval_id}/decision', dependencies=[Depends(require_origin)])
    async def decide_approval(approval_id: str, body: ApprovalDecisionRequest, request: Request,
                              device=Depends(require_approvals)):
        secure(request)
        if pin_store is not None and pin_store.configured() and device.get('role') != 'owner':
            pin_store.verify(body.pin)
        return await bridge.decide(approval_id, body.decision, body.expectedDigest)

    @router.post('/morning-brief', dependencies=[Depends(require_origin)])
    async def morning_brief(request: Request):
        secure(request)
        return await bridge.launch_morning_brief()

    return router
