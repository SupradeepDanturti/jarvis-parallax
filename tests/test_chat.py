import json
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from personal_harness_client import Harness

from backend.agent.dashboard import Controls, credentials
from backend.main import create_app


ORIGIN = {'origin': 'https://testserver', 'x-harness-client': 'dashboard'}


def test_tablet_access_and_revocation(tmp_path, monkeypatch):
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path, start_assistant=True)
    unlocked = [True]
    monkeypatch.setattr(app.state.assistant, 'unlocked', lambda: unlocked[0])
    credentials(tmp_path).write_bytes(b'test')
    calls = []

    def send(request):
        calls.append(request)
        assert request.headers['authorization'] == 'Bearer ' + 'x'*32
        assert 'cookie' not in request.headers
        if request.url.path == '/':
            return httpx.Response(200, text='<meta name="harness-host" content="standalone"><script src="/assets/app.js">',
                                  headers={'content-type': 'text/html'})
        if request.url.path == '/api/chat-turns':
            assert len(json.loads(request.content)['dashboardKey']) == 64
            return httpx.Response(202, json={'id': 'req'})
        return httpx.Response(200, json={'ok': True})

    client = Harness('x'*32, transport=httpx.MockTransport(send))
    monkeypatch.setattr('backend.agent.chat.workspace', lambda directory: client)
    serve = Mock()
    monkeypatch.setattr(app.state.chat, 'serve', serve)
    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as owner:
        owner.post('/api/pair', json={'code': 'ABCD1234'}, headers=ORIGIN)
        with TestClient(app, base_url='https://testserver', client=('192.168.2.20', 4001)) as tablet:
            pending = tablet.post('/api/device/request', json={'name': 'QA tablet'}, headers=ORIGIN).json()
            assert tablet.get('/harness/').status_code == 401
            device = pending['device']['id']
            owner.post(f'/api/devices/{device}/approve', headers=ORIGIN)
            page = tablet.get('/harness/')
            assert 'content="dashboard"' in page.text and './assets/app.js' in page.text
            assert 'x'*32 not in page.text
            assert tablet.get('/harness/api/status').status_code == 403
            assert tablet.get('/harness/api/status', headers=ORIGIN).json()['ok']
            url = '/harness/api/chat-turns'
            assert tablet.post(url, headers={**ORIGIN, 'origin': 'https://evil.example'}, json={}).status_code == 403
            assert tablet.post(url, headers=ORIGIN, json={'message': 'Check CPU'}).status_code == 202
            authorized = serve.call_args.args[-1]
            assert authorized()
            assert tablet.post(url + '/req/dashboard', headers=ORIGIN, json={}).status_code == 403
            assert tablet.post('/harness/api/browser/manual/input', headers=ORIGIN, json={}).status_code != 200
            unlocked[0] = False
            assert tablet.get('/harness/').status_code == 409
            assert not authorized()
            unlocked[0] = True
            owner.post(f'/api/devices/{device}/revoke', headers=ORIGIN)
            assert not authorized()
            assert tablet.get('/harness/').status_code == 401
            assert len(calls) == 3


def test_http_denied(tmp_path):
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path)
    with TestClient(app, base_url='http://testserver', client=('127.0.0.1', 4000)) as client:
        client.post('/api/pair', json={'code': 'ABCD1234'}, headers={'origin': 'http://testserver'})
        assert client.get('/harness/').status_code == 426


def test_controls_have_per_turn_limits():
    enabled = [True]
    dispatch = Mock(return_value={'ok': True, 'apps': [{'id': 'steam'}], 'scenes': [{'id': 'sun'}]})
    control = Controls('Launch Steam and show Sun', dispatch, lambda: enabled[0])
    assert not control('launch_app', {'id': 'steam'})['ok']
    assert not control('show_ambient', {'scene': 'sun'})['ok']
    assert control('list_apps', {})['ok']
    assert control('list_ambient_scenes', {})['ok']
    assert not control('launch_app', {'id': 'other'})['ok']
    assert control('launch_app', {'id': 'steam'})['ok']
    assert control('launch_app', {'id': 'steam'})['ok']
    assert not control('media_control', {'action': 'next'})['ok']
    assert control('show_ambient', {'scene': 'sun'})['ok']
    assert not control('show_screen', {'screen': 'apps'})['ok']
    assert control('system_status', {})['ok']
    enabled[0] = False
    assert not control('system_status', {})['ok']
    assert dispatch.call_count == 5


@pytest.mark.parametrize('action', ['run_shell', 'open_website', 'write_memory', 'calendar_today'])
def test_no_unrequested_or_private_calls(action):
    dispatch = Mock()
    assert not Controls('Read CPU', dispatch, lambda: True)(action, {'url': 'https://example.com'})['ok']
    dispatch.assert_not_called()
