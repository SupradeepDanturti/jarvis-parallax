"""Tests for owner-only ChatGPT device-code sign-in & OpenCode key bridge."""
from __future__ import annotations

import json
from pathlib import Path
import re

import httpx
from fastapi.testclient import TestClient
from personal_harness_client import Harness

from backend.agent.chatgpt_signin import CHATGPT_DEVICE_URL
from backend.agent.dashboard import credentials
from backend.main import create_app

ORIGIN = {'origin': 'https://testserver'}
REPO_ROOT = Path(__file__).resolve().parents[1]


def _pair_owner(client: TestClient, code: str = 'ABCD1234'):
    res = client.post('/api/pair', json={'code': code, 'name': 'PC Browser'}, headers=ORIGIN)
    assert res.status_code == 200


def test_chatgpt_status_unlinked_and_unreachable(tmp_path):
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path)
    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as client:
        _pair_owner(client)

        unlinked = client.get('/api/setup/chatgpt')
        assert unlinked.status_code == 200
        assert unlinked.json() == {
            'harnessLinked': False,
            'harnessReachable': False,
            'available': False,
            'chatgpt': {'connected': False, 'pending': False},
            'opencode': {'connected': False, 'count': 0},
            'error': None,
        }

        # Link credentials, but simulate unreachable Harness
        credentials(tmp_path).write_bytes(b'placeholder')
        token = 'secret-harness-token-' + 'a' * 24

        def down_handler(request: httpx.Request):
            raise httpx.ConnectError('connection refused')

        app.state.chatgpt_signin.client_factory = lambda: Harness(token, transport=httpx.MockTransport(down_handler))
        unreachable = client.get('/api/setup/chatgpt')
        assert unreachable.status_code == 200
        body = unreachable.json()
        assert body['harnessLinked'] is True
        assert body['harnessReachable'] is False
        assert body['available'] is False
        assert body['chatgpt'] == {'connected': False, 'pending': False}
        assert body['opencode'] == {'connected': False, 'count': 0}
        assert token not in unreachable.text

        # Simulate upstream 502 error
        def bad_handler(request: httpx.Request):
            return httpx.Response(502, json={'error': 'gateway down'})

        app.state.chatgpt_signin.client_factory = lambda: Harness(token, transport=httpx.MockTransport(bad_handler))
        bad = client.get('/api/setup/chatgpt')
        assert bad.status_code == 200
        assert bad.json()['harnessLinked'] is True
        assert bad.json()['harnessReachable'] is False
        assert token not in bad.text


def test_chatgpt_url_exact_match_sanitization_and_actions(tmp_path):
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path)
    credentials(tmp_path).write_bytes(b'placeholder')
    token = 'secret-harness-token-' + 'b' * 24
    recorded = []
    next_url = [CHATGPT_DEVICE_URL]

    def handler(request: httpx.Request):
        assert request.headers['authorization'] == 'Bearer ' + token
        recorded.append((request.method, request.url.path, request.content))
        if request.url.path == '/api/model-accounts' and request.method == 'GET':
            return httpx.Response(200, json={
                'available': True,
                'chatgpt': {
                    'connected': False,
                    'pending': True,
                    'code': 'ABCD-EFGH\x00',
                    'url': next_url[0],
                    'model': 'gpt-5',
                    'count': 3,
                    'error': 'note\nline',
                },
                'opencode': {'connected': True, 'count': 2},
                'extraSecret': token,
            })
        if request.url.path == '/api/model-accounts/chatgpt' and request.method == 'POST':
            payload = json.loads(request.content.decode('utf-8'))
            action = payload['action']
            if action == 'connect':
                return httpx.Response(200, json={
                    'available': True,
                    'chatgpt': {'connected': False, 'pending': True, 'code': 'WXYZ-1234', 'url': CHATGPT_DEVICE_URL},
                    'opencode': {'connected': False, 'count': 0},
                })
            if action == 'cancel':
                return httpx.Response(200, json={
                    'available': True,
                    'chatgpt': {'connected': False, 'pending': False},
                    'opencode': {'connected': False, 'count': 0},
                })
            if action == 'refresh':
                return httpx.Response(200, json={
                    'available': True,
                    'chatgpt': {'connected': True, 'pending': False, 'count': 5},
                    'opencode': {'connected': False, 'count': 0},
                })
            if action == 'disconnect':
                return httpx.Response(200, json={
                    'available': True,
                    'chatgpt': {'connected': False, 'pending': False},
                    'opencode': {'connected': False, 'count': 0},
                })
        return httpx.Response(404)

    app.state.chatgpt_signin.client_factory = lambda: Harness(token, transport=httpx.MockTransport(handler))

    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as client:
        _pair_owner(client)

        # Exact match allowed
        ok = client.get('/api/setup/chatgpt')
        assert ok.status_code == 200
        data = ok.json()
        assert data['harnessLinked'] is True
        assert data['harnessReachable'] is True
        assert data['available'] is True
        assert data['chatgpt']['url'] == CHATGPT_DEVICE_URL
        assert data['chatgpt']['code'] == 'ABCD-EFGH'
        assert '\n' not in data['chatgpt']['error']
        assert data['opencode'] == {'connected': True, 'count': 2}
        assert 'extraSecret' not in data
        assert token not in ok.text

        # Valid OpenAI PKCE authorize URL allowed and inferred as browser mode
        valid_pkce = (
            'https://auth.openai.com/oauth/authorize'
            '?response_type=code&client_id=app_123'
            '&redirect_uri=http%3A%2F%2Flocalhost%3A1455%2Fauth%2Fcallback'
            '&code_challenge=abc&code_challenge_method=S256&state=xyz'
        )
        next_url[0] = valid_pkce
        res = client.get('/api/setup/chatgpt')
        assert res.status_code == 200
        assert res.json()['chatgpt']['url'] == valid_pkce

        # Non-exact / malicious URLs stripped to None
        for malicious in (
            CHATGPT_DEVICE_URL + '?next=https://evil.example',
            CHATGPT_DEVICE_URL + '/',
            'https://auth.openai.com/other',
            'javascript:alert(1)',
            'http://auth.openai.com/codex/device',
            'https://auth.openai.com/oauth/authorize?response_type=code&redirect_uri=https%3A%2F%2Fevil.example&code_challenge_method=S256',
            'https://auth.openai.com/oauth/authorize?response_type=code&redirect_uri=http%3A%2F%2Flocalhost%3A1455%2Fauth%2Fcallback&code_challenge_method=plain',
            valid_pkce + '#frag',
        ):
            next_url[0] = malicious
            res = client.get('/api/setup/chatgpt')
            assert res.status_code == 200
            assert res.json()['chatgpt']['url'] is None

        # Valid connect (with optional model and mode), cancel, refresh, disconnect
        res = client.post('/api/setup/chatgpt', json={'action': 'connect', 'model': 'gpt-5.1-codex', 'mode': 'device'}, headers=ORIGIN)
        assert res.status_code == 200
        assert res.json()['chatgpt']['code'] == 'WXYZ-1234'
        assert res.json()['chatgpt']['mode'] == 'device'
        assert json.loads(recorded[-1][2]) == {'action': 'connect', 'model': 'gpt-5.1-codex', 'mode': 'device'}

        assert client.post('/api/setup/chatgpt', json={'action': 'cancel'}, headers=ORIGIN).status_code == 200
        assert client.post('/api/setup/chatgpt', json={'action': 'refresh'}, headers=ORIGIN).json()['chatgpt']['count'] == 5
        assert client.post('/api/setup/chatgpt', json={'action': 'disconnect'}, headers=ORIGIN).json()['chatgpt']['connected'] is False

        # Schema validation (extra fields, invalid action, bad model slug)
        assert client.post('/api/setup/chatgpt', json={'action': 'connect', 'extra': 1}, headers=ORIGIN).status_code == 422
        assert client.post('/api/setup/chatgpt', json={'action': 'shell'}, headers=ORIGIN).status_code == 422
        assert client.post('/api/setup/chatgpt', json={'action': 'connect', 'model': '../bad'}, headers=ORIGIN).status_code == 422


def test_opencode_connect_disconnect_and_422_redaction(tmp_path):
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path)
    credentials(tmp_path).write_bytes(b'placeholder')
    token = 'secret-harness-token-' + 'c' * 24
    secret_key = 'oc_live_super_secret_key_value_987654'
    seen_payloads = []

    def handler(request: httpx.Request):
        assert request.headers['authorization'] == 'Bearer ' + token
        if request.url.path == '/api/model-accounts/opencode' and request.method == 'POST':
            body = json.loads(request.content.decode('utf-8'))
            seen_payloads.append(body)
            if body['action'] == 'connect':
                return httpx.Response(200, json={
                    'available': True,
                    'chatgpt': {'connected': False, 'pending': False},
                    'opencode': {'connected': True, 'count': 4},
                })
            return httpx.Response(200, json={
                'available': True,
                'chatgpt': {'connected': False, 'pending': False},
                'opencode': {'connected': False, 'count': 0},
            })
        return httpx.Response(404)

    app.state.chatgpt_signin.client_factory = lambda: Harness(token, transport=httpx.MockTransport(handler))

    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as client:
        _pair_owner(client)

        # 422 redaction: bad payload containing secret key must NOT be echoed back
        bad_key = 'sk-must-not-be-echoed-' + 'x' * 2100
        bad_res = client.post('/api/setup/opencode', json={'action': 'connect', 'key': bad_key}, headers=ORIGIN)
        assert bad_res.status_code == 422
        assert bad_key not in bad_res.text
        assert 'must-not-be-echoed' not in bad_res.text

        # Extra field validation also redacted
        extra_res = client.post('/api/setup/opencode', json={'action': 'connect', 'key': secret_key, 'bogus': True}, headers=ORIGIN)
        assert extra_res.status_code == 422
        assert secret_key not in extra_res.text

        # Control character rejected without echoing
        ctrl_res = client.post('/api/setup/opencode', json={'action': 'connect', 'key': secret_key + '\n'}, headers=ORIGIN)
        assert ctrl_res.status_code == 400
        assert secret_key not in ctrl_res.text

        # Valid connect & disconnect
        ok = client.post('/api/setup/opencode', json={'action': 'connect', 'key': secret_key}, headers=ORIGIN)
        assert ok.status_code == 200
        assert ok.json()['opencode'] == {'connected': True, 'count': 4}
        assert secret_key not in ok.text
        assert token not in ok.text
        assert seen_payloads[0] == {'action': 'connect', 'key': secret_key}

        off = client.post('/api/setup/opencode', json={'action': 'disconnect'}, headers=ORIGIN)
        assert off.status_code == 200
        assert off.json()['opencode'] == {'connected': False, 'count': 0}
        assert seen_payloads[1] == {'action': 'disconnect'}


def test_chatgpt_endpoints_owner_only_and_origin_enforced(tmp_path):
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path)

    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as unauth:
        assert unauth.get('/api/setup/chatgpt').status_code == 401
        assert unauth.post('/api/setup/chatgpt', json={'action': 'connect'}, headers=ORIGIN).status_code == 401
        assert unauth.post('/api/setup/opencode', json={'action': 'disconnect'}, headers=ORIGIN).status_code == 401

    tablet_token, tablet_device = app.state.devices.create('Tablet', '192.168.1.44', owner=False)
    app.state.devices.approve(tablet_device['id'])

    with TestClient(app, base_url='https://testserver', client=('192.168.1.44', 4001)) as remote:
        remote.cookies.set('g16_device', tablet_token)
        assert remote.get('/api/setup/chatgpt').status_code == 403
        assert remote.post('/api/setup/chatgpt', json={'action': 'connect'}, headers=ORIGIN).status_code == 403
        assert remote.post('/api/setup/opencode', json={'action': 'disconnect'}, headers=ORIGIN).status_code == 403

    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as owner_client:
        _pair_owner(owner_client)
        assert owner_client.post('/api/setup/chatgpt', json={'action': 'connect'}, headers={'origin': 'https://evil.example'}).status_code == 403
        assert owner_client.post('/api/setup/opencode', json={'action': 'disconnect'}, headers={'origin': 'https://evil.example'}).status_code == 403


def test_chatgpt_frontend_strict_csp_compliance():
    for rel in ('frontend/chatgpt-signin.js', 'frontend/chatgpt-signin.css', 'frontend/setup-pro.js', 'frontend/index.html'):
        text = (REPO_ROOT / rel).read_text(encoding='utf-8')
        assert not re.search(r'\bstyle\s*=', text, re.IGNORECASE), f'Inline style= found in {rel}'
        assert not re.search(r'\bon(click|change|submit|input|load|error)\s*=', text, re.IGNORECASE), f'Inline handler found in {rel}'
        code_only = re.sub(r'/\*.*?\*/', '', text, flags=re.DOTALL)
        code_only = '\n'.join(line for line in code_only.splitlines() if not line.lstrip().startswith('//'))
        assert 'localStorage' not in code_only and 'sessionStorage' not in code_only, f'Browser storage found in {rel}'
        assert 'cdn.' not in text.lower() and 'googleapis.com' not in text.lower(), f'External CDN found in {rel}'
