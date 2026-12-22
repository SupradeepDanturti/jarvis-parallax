import time
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.voice import VoiceService
from backend.agent.voice_actions import VOICE_SCREENS, execute_tool, voice_tools


@pytest.mark.parametrize('arguments', [[], {}, {'screen': []}, {'screen': 'https://example.com'},
    {'screen': '../../secret'}, {'screen': 'shutdown'}, {'screen': 'games', 'launch': True}])
def test_navigation_rejects_untrusted_destinations_and_extra_controls(arguments):
    navigate = Mock()
    with pytest.raises(ValueError):
        execute_tool('show_screen', arguments, Mock(), Mock(), navigate=navigate)
    navigate.assert_not_called()


def test_screen_schema_and_every_registered_destination():
    registry = Mock()
    registry.catalog.return_value = []
    tool = next(tool for tool in voice_tools(registry) if tool.get('name') == 'show_screen')
    assert tool['strict'] and tool['parameters']['additionalProperties'] is False
    assert set(tool['parameters']['properties']['screen']['enum']) == set(VOICE_SCREENS)
    navigate = Mock(return_value={'ok': True})
    for screen in VOICE_SCREENS:
        assert execute_tool('show_screen', {'screen': screen}, registry, Mock(), navigate=navigate)['ok']
        navigate.assert_called_with(screen)
    registry.launch.assert_not_called()


def running_service():
    service = VoiceService(None, Mock(), Mock())
    service.process = Mock()
    service.process.is_alive.return_value = True
    service.stop_event = threading.Event()
    service.phase = 'thinking'
    return service


@pytest.mark.parametrize('condition', ['expired', 'locked', 'stopped', 'dead', 'error', 'off'])
def test_pending_navigation_is_cancelled_and_does_not_return_after_unlock(condition):
    service = running_service()
    service._show_screen('games')
    if condition == 'expired':
        service.navigation['expiresAt'] = time.time() * 1000 - 1
    if condition == 'stopped':
        service.stop_event.set()
    if condition == 'dead':
        service.process.is_alive.return_value = False
    if condition in {'error', 'off'}:
        service.phase = condition
    with patch('backend.voice_worker.desktop_unlocked', return_value=condition != 'locked'):
        assert service.status()['navigation'] is None
    with patch('backend.voice_worker.desktop_unlocked', return_value=True):
        assert service.status()['navigation'] is None


def test_navigation_is_transient_copied_and_rest_does_not_wake_or_change_alarm():
    service = running_service()
    assert service._show_screen('weather')['ok']
    with patch('backend.voice_worker.desktop_unlocked', return_value=True):
        status = service.status()
    assert status['serverTime'] < status['navigation']['expiresAt'] <= status['serverTime'] + 10000
    status['navigation']['screen'] = 'forged'
    assert service.navigation['screen'] == 'weather'
    service.rest = SimpleNamespace(rest=True)
    assert service._show_screen('games')['ok'] is False
    assert service.navigation['screen'] == 'weather'
    service.process = None
    service.stop()
    assert service.navigation is None


@pytest.mark.parametrize('generation,unlocked,stopped', [(1, True, False), (2, True, False),
    (1, False, False), (1, True, True)])
def test_parent_gates_navigation_on_generation_lock_and_disable(generation, unlocked, stopped):
    service = running_service()
    service.generation = generation
    if stopped:
        service.stop_event.set()
    process, pipe = service.process, Mock()
    alive, emitted = [True], []
    process.is_alive.side_effect = lambda: alive[0]
    pipe.poll.side_effect = lambda *args: alive[0]
    pipe.recv.return_value = {'type': 'action', 'name': 'show_screen', 'arguments': {'screen': 'games'}}
    def sent(event):
        emitted.append((event, dict(service.navigation) if service.navigation else None))
        alive[0] = False
    pipe.send.side_effect = sent
    with patch('backend.voice_worker.desktop_unlocked', return_value=unlocked):
        service._monitor(1, process, pipe)
    if generation == 1 and unlocked and not stopped:
        assert emitted[0][0]['result']['ok'] is True
        assert emitted[0][1]['screen'] == 'games'
    elif generation == 1:
        assert emitted[0][0]['result']['ok'] is False
        assert emitted[0][1] is None
    else:
        assert emitted == []
    assert service.navigation is None


def test_navigation_status_requires_approved_browser_and_revocation(tmp_path):
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path)
    origin = {'origin': 'https://testserver'}
    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as owner:
        owner.post('/api/pair', json={'code': 'ABCD1234'}, headers=origin)
        with TestClient(app, base_url='https://testserver', client=('192.168.2.20', 4001)) as tablet:
            assert tablet.get('/api/voice/status').status_code == 401
            device = tablet.post('/api/device/request', json={'name': 'Navigation QA'}, headers=origin).json()['device']['id']
            owner.post(f'/api/devices/{device}/approve', headers=origin)
            # No new browser mutation endpoint: only the validated parent voice action can request navigation.
            assert tablet.post('/api/voice/navigation', json={'screen': 'games'}, headers=origin).status_code == 404
            assert tablet.get('/api/voice/status').json()['navigation'] is None
            owner.post(f'/api/devices/{device}/revoke', headers=origin)
            assert tablet.get('/api/voice/status').status_code == 401


def test_parent_saves_results_of_each_tool_in_a_parallel_turn():
    service = running_service()
    service.generation = 1
    service.telemetry.latest = {'cpu': {'usage': 12}, 'memory': {'percent': 34}, 'gpu': None}
    events = [
        {'type': 'turn'},
        {'type': 'action', 'name': 'show_screen', 'arguments': {'screen': 'games'}},
        {'type': 'action', 'name': 'system_status', 'arguments': {}},
        {'type': 'exchange', 'heard': 'Show games and read CPU', 'reply': 'Your screen was requested.'},
    ]
    process, pipe = service.process, Mock()
    process.is_alive.side_effect = lambda: bool(events)
    pipe.poll.side_effect = lambda *args: bool(events)
    pipe.recv.side_effect = lambda: events.pop(0)
    with patch('backend.voice_worker.desktop_unlocked', return_value=True):
        service._monitor(1, process, pipe)
    action = service.history.recent()[-1]['action']
    assert action['name'] == 'parallel_tools' and action['ok'] is True
    assert [item['name'] for item in action['actions']] == ['show_screen', 'system_status']
    assert service.last_actions == []
