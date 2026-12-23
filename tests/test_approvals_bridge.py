import json

import httpx
from fastapi.testclient import TestClient
from personal_harness_client import Harness

from backend.agent.dashboard import credentials
from backend.main import create_app

ORIGIN = {'origin': 'https://testserver'}


def test_approvals_bridge_requires_https_and_auth(tmp_path):
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path)
    with TestClient(app, base_url='http://testserver', client=('127.0.0.1', 4000)) as client:
        assert client.get('/api/desk/approvals').status_code == 401
        client.post('/api/pair', json={'code': 'ABCD1234'}, headers={'origin': 'http://testserver'})
        assert client.get('/api/desk/approvals').status_code == 426
        assert client.post('/api/desk/morning-brief', headers={'origin': 'http://testserver'}).status_code == 426
        assert client.post(
            '/api/desk/approvals/abc/decision',
            json={'decision': 'approve', 'expectedDigest': 'deadbeef'},
            headers={'origin': 'http://testserver'},
        ).status_code == 426


def test_approvals_bridge_pending_sanitization_decision_and_brief(tmp_path, monkeypatch):
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path, start_assistant=True)
    unlocked = [False]
    monkeypatch.setattr(app.state.assistant, 'unlocked', lambda: unlocked[0])
    credentials(tmp_path).write_bytes(b'placeholder')

    token = 'secret-harness-token-' + 'z' * 24
    mode = ['ok']
    recorded = []

    def handler(request: httpx.Request):
        assert request.headers['authorization'] == 'Bearer ' + token
        recorded.append((request.method, request.url.path, request.content))
        if request.url.path == '/api/approvals' and request.method == 'GET':
            return httpx.Response(200, json={
                'approvals': [
                    {
                        'id': 'apr-1',
                        'status': 'pending',
                        'tool': 'send_email\x00',
                        'summary': 'Send summary email\nnow',
                        'digest': 'sha256:abc123',
                        'expiresAt': '2026-12-23T22:30:00Z',
                        'createdAt': '2026-12-23T22:00:00Z',
                        'preview': {'to': 'team@example.com', 'note': 'x' * 500},
                    },
                    {
                        'id': 'apr-2',
                        'status': 'approved',
                        'tool': 'ignored',
                        'summary': 'Already decided',
                        'digest': 'sha256:done',
                    },
                ]
            })
        if request.url.path == '/api/approvals/apr-1/decision' and request.method == 'POST':
            return httpx.Response(200, json={'ok': True})
        if request.url.path == '/api/playbooks/morning-executive-brief/launch' and request.method == 'POST':
            if mode[0] == '404':
                return httpx.Response(404, json={'detail': 'not found'})
            if mode[0] == 'down':
                raise httpx.ConnectError('refused')
            return httpx.Response(202, json={'runId': 'run-1'})
        return httpx.Response(404)

    fake_client = Harness(token, transport=httpx.MockTransport(handler))
    app.state.approvals_bridge.client_factory = lambda: fake_client

    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as client:
        client.post('/api/pair', json={'code': 'ABCD1234'}, headers=ORIGIN)

        # Locked PC -> not ready, zero leaks
        locked_resp = client.get('/api/desk/approvals')
        assert locked_resp.status_code == 200
        assert locked_resp.json()['ready'] is False
        assert locked_resp.json()['pending'] == []
        assert token not in locked_resp.text
        assert client.post('/api/desk/morning-brief', headers=ORIGIN).status_code == 409

        # Unlock PC -> list pending filtered & sanitized
        unlocked[0] = True
        listing = client.get('/api/desk/approvals')
        assert listing.status_code == 200
        body = listing.json()
        assert body['ready'] is True
        assert len(body['pending']) == 1
        item = body['pending'][0]
        assert item['id'] == 'apr-1'
        assert item['tool'] == 'send_email'
        assert '\n' not in item['summary']
        assert len(item['preview']) <= 400
        assert token not in listing.text

        # Cross-origin & schema validation
        assert client.post(
            '/api/desk/approvals/apr-1/decision',
            json={'decision': 'approve', 'expectedDigest': 'sha256:abc123'},
            headers={'origin': 'https://evil.example'},
        ).status_code == 403
        assert client.post(
            '/api/desk/approvals/apr-1/decision',
            json={'decision': 'maybe', 'expectedDigest': 'sha256:abc123'},
            headers=ORIGIN,
        ).status_code == 422
        assert client.post(
            '/api/desk/approvals/apr-1/decision',
            json={'decision': 'approve', 'expectedDigest': 'sha256:abc123', 'extra': True},
            headers=ORIGIN,
        ).status_code == 422

        # Valid decision forwards exact payload
        decision_resp = client.post(
            '/api/desk/approvals/apr-1/decision',
            json={'decision': 'approve', 'expectedDigest': 'sha256:abc123'},
            headers=ORIGIN,
        )
        assert decision_resp.status_code == 200
        assert decision_resp.json()['ok'] is True
        method, path, payload = recorded[-1]
        assert (method, path) == ('POST', '/api/approvals/apr-1/decision')
        assert json.loads(payload) == {'decision': 'approve', 'expectedDigest': 'sha256:abc123'}

        # Morning brief states
        brief_ok = client.post('/api/desk/morning-brief', headers=ORIGIN)
        assert brief_ok.status_code == 200 and brief_ok.json()['ok'] is True

        mode[0] = '404'
        brief_404 = client.post('/api/desk/morning-brief', headers=ORIGIN)
        assert brief_404.status_code == 200 and brief_404.json()['ok'] is False
        assert 'not deployed' in brief_404.json()['message']

        mode[0] = 'down'
        brief_down = client.post('/api/desk/morning-brief', headers=ORIGIN)
        assert brief_down.status_code == 200 and brief_down.json()['ok'] is False
        assert 'not running' in brief_down.json()['message']
