import hashlib
import json
import sqlite3
import time

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from personal_harness_client import Harness

from backend.agent.dashboard import credentials
from backend.devices import ALL_SCOPES, DeviceStore, PinStore
from backend.main import create_app
from backend.onboarding import CLOSED_MESSAGE, PairingWindow, create_onboarding
from backend.tls import ensure_tls

ORIGIN = {'origin': 'https://testserver'}


def _pair_owner_and_tablet(app, owner_client, tablet_client, name='Redmi'):
    owner_client.post('/api/pair', json={'code': 'ABCD1234', 'name': 'Laptop'}, headers=ORIGIN)
    req = tablet_client.post('/api/device/request', json={'name': name}, headers=ORIGIN).json()
    device_id = req['device']['id']
    assert owner_client.post(f'/api/devices/{device_id}/approve', headers=ORIGIN).status_code == 200
    assert tablet_client.post('/api/device/activate', headers=ORIGIN).status_code == 200
    return device_id


def test_legacy_db_migration_preserves_approved_device_with_all_scopes_true(tmp_path):
    db_path = tmp_path / 'legacy.sqlite3'
    token = 'legacy-device-token-value-123456'
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    now = time.time()
    conn = sqlite3.connect(str(db_path))
    with conn:
        conn.execute('''CREATE TABLE devices (
            id TEXT PRIMARY KEY, credential_hash TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL, address TEXT NOT NULL, role TEXT NOT NULL,
            status TEXT NOT NULL, created REAL NOT NULL,
            expires REAL NOT NULL, last_seen REAL NOT NULL)''')
        conn.execute(
            'INSERT INTO devices VALUES (?,?,?,?,?,?,?,?,?)',
            ('abcdef0123456789abcdef0123456789', token_hash, 'Old Tablet', '192.168.1.50',
             'device', 'approved', now, now + 86400, now),
        )
    conn.close()

    store = DeviceStore(db_path)
    device = store.valid(token)
    assert device is not None
    assert device['name'] == 'Old Tablet'
    assert device['scopes'] == {scope: True for scope in ALL_SCOPES}
    for scope in ALL_SCOPES:
        assert store.has_scope(device, scope) is True
    assert store.has_scope(device, 'nonexistent') is False

    # Owner always has every scope even if stored dict says False
    owner_device = {'role': 'owner', 'scopes': {scope: False for scope in ALL_SCOPES}}
    for scope in ALL_SCOPES:
        assert store.has_scope(owner_device, scope) is True

    # New devices work after ALTER TABLE migration
    new_token, new_device = store.create('Fresh Tablet', '192.168.1.51')
    assert new_device['scopes'] == {scope: True for scope in ALL_SCOPES}
    assert store.lookup(new_token)['id'] == new_device['id']

    # Validation on set_scopes
    with pytest.raises(HTTPException) as exc:
        store.set_scopes(device['id'], {'bogus': False})
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        store.set_scopes(device['id'], {'obs': 1})
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        store.set_scopes('missing-device-id', {'obs': False})
    assert exc.value.status_code == 404


def test_pin_store_pbkdf2_no_plaintext_and_rate_limit(tmp_path):
    clock = [100.0]
    pin_file = tmp_path / 'pin.json'
    store = PinStore(pin_file, monotonic=lambda: clock[0])
    assert store.configured() is False
    # Unconfigured PIN allows calls through
    store.verify(None)

    with pytest.raises(HTTPException) as exc:
        store.set_pin('12')
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        store.set_pin('abcd')
    assert exc.value.status_code == 422

    store.set_pin('482913')
    assert store.configured() is True
    raw = pin_file.read_text(encoding='utf-8')
    assert '482913' not in raw
    saved = json.loads(raw)
    assert saved['iterations'] == 200_000
    assert len(bytes.fromhex(saved['salt'])) == 16
    assert len(bytes.fromhex(saved['hash'])) == 32

    # Reloaded store validates persisted PBKDF2 hash
    reloaded = PinStore(pin_file, monotonic=lambda: clock[0])
    assert reloaded.configured() is True
    reloaded.verify('482913')

    # Missing/wrong PIN -> 403 for 5 attempts, then 429 until window slides past 60s
    for idx in range(5):
        with pytest.raises(HTTPException) as exc:
            reloaded.verify(None if idx == 0 else '000000')
        assert exc.value.status_code == 403
        clock[0] += 1.0

    with pytest.raises(HTTPException) as exc:
        reloaded.verify('482913')
    assert exc.value.status_code == 429

    # After 60 seconds slide past earliest failures, valid PIN works again
    clock[0] += 61.0
    reloaded.verify('482913')

    reloaded.clear_pin()
    assert reloaded.configured() is False
    assert not pin_file.exists()


def test_revoking_scopes_blocks_tablet_but_keeps_owner_allowed(tmp_path, monkeypatch):
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path, start_assistant=True)
    app.state.obs.transport = lambda req_type, params, cfg: (
        {'currentProgramSceneName': 'Main', 'scenes': [{'sceneName': 'Main'}]}
        if req_type == 'GetSceneList' else {'outputActive': False}
    )
    monkeypatch.setattr(app.state.assistant, 'unlocked', lambda: True)
    credentials(tmp_path).write_bytes(b'placeholder')

    def handler(request: httpx.Request):
        if request.url.path == '/api/approvals' and request.method == 'GET':
            return httpx.Response(200, json={'approvals': []})
        if request.url.path == '/api/playbooks/morning-executive-brief/launch':
            return httpx.Response(202, json={'runId': 'run-1'})
        return httpx.Response(200, json={'ok': True})

    app.state.approvals_bridge.client_factory = lambda: Harness('t' * 32, transport=httpx.MockTransport(handler))

    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as owner, \
         TestClient(app, base_url='https://testserver', client=('192.168.2.50', 4001)) as tablet:
        tablet_id = _pair_owner_and_tablet(app, owner, tablet)

        created = owner.post(
            '/api/macros',
            json={'name': 'Scene flip', 'steps': [{'type': 'obs_scene', 'target': 'Main'}]},
            headers=ORIGIN,
        )
        assert created.status_code == 200
        macro_id = created.json()['macro']['id']

        # Revoke macros, obs, and approvals
        res = owner.put(
            f'/api/devices/{tablet_id}/scopes',
            json={'scopes': {'macros': False, 'obs': False, 'approvals': False}},
            headers=ORIGIN,
        )
        assert res.status_code == 200
        assert res.json()['device']['scopes']['macros'] is False
        assert res.json()['device']['scopes']['obs'] is False
        assert res.json()['device']['scopes']['approvals'] is False
        assert res.json()['device']['scopes']['telemetry'] is True

        # Tablet gets 403 across revoked scopes
        assert tablet.get('/api/macros').status_code == 403
        assert tablet.post(f'/api/macros/{macro_id}/run', headers=ORIGIN).status_code == 403
        assert tablet.get('/api/obs/status').status_code == 403
        assert tablet.post('/api/obs/scene', json={'sceneName': 'Main'}, headers=ORIGIN).status_code == 403
        assert tablet.post('/api/obs/confirm', json={'action': 'start-record'}, headers=ORIGIN).status_code == 403
        assert tablet.get('/api/desk/approvals').status_code == 403
        assert tablet.post(
            '/api/desk/approvals/apr-1/decision',
            json={'decision': 'approve', 'expectedDigest': 'sha256:abc'},
            headers=ORIGIN,
        ).status_code == 403
        assert tablet.post('/api/desk/morning-brief', headers=ORIGIN).status_code == 403

        # Unrevoked scope stays working for tablet
        assert tablet.get('/api/apps').status_code == 200

        # Owner remains fully allowed
        assert owner.get('/api/macros').status_code == 200
        assert owner.post(f'/api/macros/{macro_id}/run', headers=ORIGIN).status_code == 200
        assert owner.get('/api/obs/status').status_code == 200
        assert owner.get('/api/desk/approvals').status_code == 200
        assert owner.post('/api/desk/morning-brief', headers=ORIGIN).status_code == 200


def test_step_up_pin_enforced_for_tablet_and_bypassed_for_owner(tmp_path, monkeypatch):
    pin_file = tmp_path / 'pin.json'
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path, pin_path=pin_file, start_assistant=True)
    app.state.obs.transport = lambda req_type, params, cfg: (
        {'currentProgramSceneName': 'Main', 'scenes': [{'sceneName': 'Main'}]}
        if req_type == 'GetSceneList' else {'outputActive': False}
    )
    monkeypatch.setattr(app.state.assistant, 'unlocked', lambda: True)
    credentials(tmp_path).write_bytes(b'placeholder')

    def handler(request: httpx.Request):
        if request.url.path == '/api/approvals/apr-1/decision' and request.method == 'POST':
            return httpx.Response(200, json={'ok': True})
        return httpx.Response(200, json={'approvals': []})

    app.state.approvals_bridge.client_factory = lambda: Harness('t' * 32, transport=httpx.MockTransport(handler))

    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as owner, \
         TestClient(app, base_url='https://testserver', client=('192.168.2.55', 4001)) as tablet:
        _pair_owner_and_tablet(app, owner, tablet)

        # Invalid PIN input is not echoed back in 422 response
        bad = owner.put('/api/security/pin', json={'pin': 'secret!'}, headers=ORIGIN)
        assert bad.status_code == 422
        assert 'secret!' not in bad.text

        assert owner.put('/api/security/pin', json={'pin': '246810'}, headers=ORIGIN).status_code == 200
        assert tablet.get('/api/security/pin').json() == {'configured': True}
        assert '246810' not in pin_file.read_text(encoding='utf-8')

        # OBS destructive action: missing & wrong PIN fail with 403 without burning nonce
        nonce = tablet.post('/api/obs/confirm', json={'action': 'start-stream'}, headers=ORIGIN).json()['nonce']
        assert tablet.post('/api/obs/action', json={'action': 'start-stream', 'nonce': nonce}, headers=ORIGIN).status_code == 403
        assert tablet.post('/api/obs/action', json={'action': 'start-stream', 'nonce': nonce, 'pin': '111111'}, headers=ORIGIN).status_code == 403
        ok_obs = tablet.post('/api/obs/action', json={'action': 'start-stream', 'nonce': nonce, 'pin': '246810'}, headers=ORIGIN)
        assert ok_obs.status_code == 200 and ok_obs.json()['ok'] is True

        # Desk approval decision requires valid PIN for tablet
        assert tablet.post(
            '/api/desk/approvals/apr-1/decision',
            json={'decision': 'approve', 'expectedDigest': 'sha256:abc'},
            headers=ORIGIN,
        ).status_code == 403
        assert tablet.post(
            '/api/desk/approvals/apr-1/decision',
            json={'decision': 'approve', 'expectedDigest': 'sha256:abc', 'pin': '999999'},
            headers=ORIGIN,
        ).status_code == 403
        ok_apr = tablet.post(
            '/api/desk/approvals/apr-1/decision',
            json={'decision': 'approve', 'expectedDigest': 'sha256:abc', 'pin': '246810'},
            headers=ORIGIN,
        )
        assert ok_apr.status_code == 200 and ok_apr.json()['ok'] is True

        # Owner bypasses Step-Up PIN on both routes
        owner_nonce = owner.post('/api/obs/confirm', json={'action': 'stop-stream'}, headers=ORIGIN).json()['nonce']
        assert owner.post('/api/obs/action', json={'action': 'stop-stream', 'nonce': owner_nonce}, headers=ORIGIN).status_code == 200
        assert owner.post(
            '/api/desk/approvals/apr-1/decision',
            json={'decision': 'reject', 'expectedDigest': 'sha256:abc'},
            headers=ORIGIN,
        ).status_code == 200

        # Clearing PIN removes requirement
        assert owner.delete('/api/security/pin', headers=ORIGIN).status_code == 200
        assert tablet.get('/api/security/pin').json() == {'configured': False}


def test_pairing_window_blocks_until_opened_clamps_and_expires(tmp_path):
    ensure_tls(tmp_path, [('Wi-Fi', '192.168.2.12')])
    mono = [10.0]
    wall = [1700000000.0]
    window = PairingWindow(wall=lambda: wall[0], monotonic=lambda: mono[0])

    with TestClient(create_onboarding(tmp_path, 18761, window=window)) as client:
        # Initially closed
        r_index = client.get('/')
        r_cert = client.get('/G16-Dashboard-CA.cer')
        assert r_index.status_code == 403 and CLOSED_MESSAGE in r_index.text
        assert r_cert.status_code == 403 and CLOSED_MESSAGE in r_cert.text

        # Clamps > 15 to 15 minutes
        st = window.open(60)
        assert st['open'] is True and st['remainingSeconds'] == 900
        assert client.get('/').status_code == 200
        assert client.get('/G16-Dashboard-CA.cer').status_code == 200

        # Clamps < 1 to 1 minute
        st = window.open(0)
        assert st['open'] is True and st['remainingSeconds'] == 60

        # Expires automatically
        mono[0] += 61.0
        assert window.is_open() is False
        assert window.status() == {'open': False, 'expiresAt': None, 'remainingSeconds': 0}
        assert client.get('/').status_code == 403
        assert client.get('/G16-Dashboard-CA.cer').status_code == 403

        # Reopen then explicitly close
        window.open(10)
        assert client.get('/').status_code == 200
        assert window.close() == {'open': False, 'expiresAt': None, 'remainingSeconds': 0}
        assert client.get('/G16-Dashboard-CA.cer').status_code == 403


def test_owner_only_rbac_for_scopes_pin_and_onboarding_window():
    app = create_app(pairing_code='ABCD1234')
    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as owner, \
         TestClient(app, base_url='https://testserver', client=('192.168.2.60', 4001)) as tablet:
        tablet_id = _pair_owner_and_tablet(app, owner, tablet)

        # Tablet denied owner-only security endpoints
        assert tablet.put(f'/api/devices/{tablet_id}/scopes', json={'scopes': {'obs': False}}, headers=ORIGIN).status_code == 403
        assert tablet.put('/api/security/pin', json={'pin': '1234'}, headers=ORIGIN).status_code == 403
        assert tablet.delete('/api/security/pin', headers=ORIGIN).status_code == 403
        assert tablet.get('/api/onboarding/window').status_code == 403
        assert tablet.post('/api/onboarding/window', json={'minutes': 10}, headers=ORIGIN).status_code == 403
        assert tablet.delete('/api/onboarding/window', headers=ORIGIN).status_code == 403

        # Origin protection on owner mutations
        assert owner.put(f'/api/devices/{tablet_id}/scopes', json={'scopes': {'obs': False}}, headers={'origin': 'https://evil.example'}).status_code == 403
        assert owner.put('/api/security/pin', json={'pin': '1234'}, headers={'origin': 'https://evil.example'}).status_code == 403
        assert owner.delete('/api/security/pin', headers={'origin': 'https://evil.example'}).status_code == 403
        assert owner.post('/api/onboarding/window', json={'minutes': 10}, headers={'origin': 'https://evil.example'}).status_code == 403
        assert owner.delete('/api/onboarding/window', headers={'origin': 'https://evil.example'}).status_code == 403

        # Owner manages pairing window cleanly (including default empty POST and clamping)
        assert owner.get('/api/onboarding/window').json()['open'] is False
        opened = owner.post('/api/onboarding/window', headers=ORIGIN).json()
        assert opened['open'] is True and 590 <= opened['remainingSeconds'] <= 600
        clamped = owner.post('/api/onboarding/window', json={'minutes': 99}, headers=ORIGIN).json()
        assert clamped['open'] is True and 890 <= clamped['remainingSeconds'] <= 900
        assert owner.delete('/api/onboarding/window', headers=ORIGIN).json()['open'] is False
