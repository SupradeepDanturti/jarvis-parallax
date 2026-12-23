import base64
import hashlib
import json
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.main import create_app
from backend.macros import MacroCreate, MacroStore
from backend.obs import MAX_NONCES, ObsController, obs_auth_secret

ORIGIN = {'origin': 'https://testserver'}


def test_obs_auth_secret_matches_v5_spec():
    password, salt, challenge = 'supersecret', 'somesalt', 'somechallenge'
    inner = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode()
    expected = base64.b64encode(hashlib.sha256((inner + challenge).encode()).digest()).decode()
    assert obs_auth_secret(password, salt, challenge) == expected


def test_obs_controller_guards_persistence_and_single_use_nonces(tmp_path):
    calls = []

    def transport(req_type, params, cfg):
        calls.append((req_type, params))
        if req_type == 'GetSceneList':
            return {'currentProgramSceneName': 'Main', 'scenes': [{'sceneName': 'Main'}, {'sceneName': 'BRB'}]}
        if req_type == 'GetStreamStatus':
            return {'outputActive': False}
        if req_type == 'GetRecordStatus':
            return {'outputActive': True}
        return {}

    clock = [100.0]
    state_file = tmp_path / 'obs.json'
    obs = ObsController(state_path=state_file, transport=transport, wall=lambda: 1700000000.0, monotonic=lambda: clock[0])

    with pytest.raises(ValueError):
        obs.set_config('192.168.1.10', 4455, 'pw')
    with pytest.raises(ValueError):
        obs.set_config('127.0.0.1', 80, 'pw')

    status = obs.set_config('localhost', 4455, 'my-obs-secret-pw')
    assert status['connected'] is True
    assert status['currentScene'] == 'Main'
    assert status['scenes'] == ['Main', 'BRB']
    assert status['recording'] is True
    assert 'my-obs-secret-pw' not in json.dumps(status)
    saved_text = state_file.read_text(encoding='utf-8')
    assert 'my-obs-secret-pw' not in saved_text

    # Single-use confirmation nonce
    confirm = obs.issue_confirm('start-stream')
    res = obs.perform_action('start-stream', confirm['nonce'])
    assert res['ok'] is True
    with pytest.raises(HTTPException) as exc:
        obs.perform_action('start-stream', confirm['nonce'])
    assert exc.value.status_code == 409

    # Wrong action consumes / rejects
    confirm2 = obs.issue_confirm('stop-record')
    with pytest.raises(HTTPException) as exc:
        obs.perform_action('start-stream', confirm2['nonce'])
    assert exc.value.status_code == 409

    # Expired nonce rejected
    confirm3 = obs.issue_confirm('start-record')
    clock[0] += 31.0
    with pytest.raises(HTTPException) as exc:
        obs.perform_action('start-record', confirm3['nonce'])
    assert exc.value.status_code == 409

    # Cap pending nonces
    for _ in range(MAX_NONCES):
        obs.issue_confirm('start-stream')
    with pytest.raises(HTTPException) as exc:
        obs.issue_confirm('start-stream')
    assert exc.value.status_code == 429


def test_obs_disconnected_status_never_crashes_or_leaks_password():
    def failing(req_type, params, cfg):
        raise RuntimeError(f'failed with {cfg["password"]}')

    obs = ObsController(transport=failing)
    obs.set_config('127.0.0.1', 4455, 'topsecret123')
    st = obs.status()
    assert st['connected'] is False
    assert 'topsecret123' not in (st['error'] or '')


def test_macro_schema_rejects_shell_and_invalid_steps():
    with pytest.raises(ValidationError):
        MacroCreate.model_validate({'name': 'Bad', 'steps': [{'type': 'shell', 'target': 'whoami'}]})
    with pytest.raises(ValidationError):
        MacroCreate.model_validate({'name': 'Bad', 'steps': [{'type': 'launch_app', 'target': 'C:/evil.exe'}]})
    with pytest.raises(ValidationError):
        MacroCreate.model_validate({'name': 'Bad', 'steps': [{'type': 'media', 'target': 'shutdown'}]})
    with pytest.raises(ValidationError):
        MacroCreate.model_validate({'name': 'Bad', 'steps': [{'type': 'delay', 'ms': 50}]})
    with pytest.raises(ValidationError):
        MacroCreate.model_validate({'name': 'Bad', 'steps': [{'type': 'delay', 'ms': 500, 'target': 'x'}]})
    with pytest.raises(ValidationError):
        MacroCreate.model_validate({'name': 'Bad', 'steps': [{'type': 'media', 'target': 'mute', 'extra': 1}]})
    with pytest.raises(ValidationError):
        MacroCreate.model_validate({'name': 'TooMany', 'steps': [{'type': 'media', 'target': 'mute'}] * 9})


def test_macro_store_persistence_limits_and_run_receipts(tmp_path):
    store = MacroStore(tmp_path / 'macros.json')
    saved = store.save({
        'name': 'Go live',
        'steps': [
            {'type': 'launch_app', 'target': 'files'},
            {'type': 'delay', 'ms': 250},
            {'type': 'media', 'target': 'mute'},
            {'type': 'obs_scene', 'target': 'Live'},
        ],
    })
    restored = MacroStore(tmp_path / 'macros.json')
    assert restored.list() == [saved]

    sleeps = []
    obs = Mock()
    obs.switch_scene.return_value = {'ok': True, 'message': 'Switched to Live.'}
    receipt = restored.run_macro(
        saved['id'],
        app_launcher=lambda app_id: {'ok': True, 'message': f'Opened {app_id}'},
        media_runner=lambda target: {'ok': True, 'message': f'Sent {target}'},
        obs_controller=obs,
        sleep_fn=lambda s: sleeps.append(s),
    )
    assert receipt['ok'] is True
    assert sleeps == [0.25]
    assert len(receipt['steps']) == 4
    obs.switch_scene.assert_called_once_with('Live')

    # Max 20 macros cap
    for i in range(19):
        store.save({'name': f'Macro {i}', 'steps': [{'type': 'media', 'target': 'mute'}]})
    with pytest.raises(HTTPException) as exc:
        store.save({'name': 'Overflow', 'steps': [{'type': 'media', 'target': 'mute'}]})
    assert exc.value.status_code == 409


def test_obs_and_macro_api_auth_origin_and_isolated_defaults():
    app = create_app(pairing_code='ABCD1234')
    assert app.state.obs.state_path is None
    assert app.state.macros.path is None
    app.state.obs.transport = lambda req_type, params, cfg: (
        {'currentProgramSceneName': 'Main', 'scenes': [{'sceneName': 'Main'}]}
        if req_type == 'GetSceneList' else {'outputActive': False}
    )

    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as owner:
        assert owner.get('/api/obs/status').status_code == 401
        assert owner.get('/api/macros').status_code == 401
        owner.post('/api/pair', json={'code': 'ABCD1234'}, headers=ORIGIN)

        # Owner-only mutations and origin checks
        assert owner.put('/api/obs/config', json={'host': '127.0.0.1', 'port': 4455}, headers={'origin': 'https://evil.example'}).status_code == 403
        assert owner.put('/api/obs/config', json={'host': '192.168.1.9', 'port': 4455}, headers=ORIGIN).status_code == 422
        assert owner.put('/api/obs/config', json={'host': '127.0.0.1', 'port': 4455}, headers=ORIGIN).status_code == 200

        # Reject unregistered app IDs
        assert owner.post('/api/macros', json={'name': 'Bad app', 'steps': [{'type': 'launch_app', 'target': 'not-real'}]}, headers=ORIGIN).status_code == 422
        created = owner.post('/api/macros', json={
            'name': 'Desk mute',
            'steps': [{'type': 'media', 'target': 'mute'}, {'type': 'obs_scene', 'target': 'Main'}],
        }, headers=ORIGIN)
        assert created.status_code == 200
        macro_id = created.json()['macro']['id']

        with TestClient(app, base_url='https://testserver', client=('192.168.2.99', 4001)) as tablet:
            req = tablet.post('/api/device/request', json={'name': 'Deck tablet'}, headers=ORIGIN).json()
            owner.post(f"/api/devices/{req['device']['id']}/approve", headers=ORIGIN)
            assert tablet.get('/api/obs/status').status_code == 200
            assert tablet.get('/api/macros').status_code == 200
            assert tablet.put('/api/obs/config', json={'host': '127.0.0.1', 'port': 4455}, headers=ORIGIN).status_code == 403
            assert tablet.post('/api/macros', json={'name': 'Hack', 'steps': [{'type': 'media', 'target': 'mute'}]}, headers=ORIGIN).status_code == 403
            assert tablet.delete(f'/api/macros/{macro_id}', headers=ORIGIN).status_code == 403
            assert tablet.post('/api/obs/scene', json={'sceneName': 'Main'}, headers=ORIGIN).status_code == 200
            nonce = tablet.post('/api/obs/confirm', json={'action': 'start-record'}, headers=ORIGIN).json()['nonce']
            assert tablet.post('/api/obs/action', json={'action': 'start-record', 'nonce': nonce}, headers=ORIGIN).status_code == 200
            assert tablet.post('/api/obs/action', json={'action': 'start-record', 'nonce': nonce}, headers=ORIGIN).status_code == 409

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr('backend.macros.media_action', lambda action: {'ok': True, 'message': f'Ran {action}'})
            run = owner.post(f'/api/macros/{macro_id}/run', headers=ORIGIN)
            assert run.status_code == 200
            assert run.json()['ok'] is True

        assert owner.delete(f'/api/macros/{macro_id}', headers=ORIGIN).status_code == 200
