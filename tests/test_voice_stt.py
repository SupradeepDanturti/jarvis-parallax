import io
import os
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock, patch
import wave

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.voice import MODEL_FILES, VoiceService
from backend.voice_stt import local_stt_available, resolve_stt_provider, transcribe_pcm_wav
from backend.voice_worker import worker_main

ORIGIN = {'origin': 'https://testserver'}


def make_wav_bytes():
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b'\x00\x00' * 1600)
    return buf.getvalue()


@pytest.mark.parametrize('mode,key_ok,local_ok,expected', [
    ('auto', False, False, None),
    ('auto', True, False, 'openai'),
    ('auto', False, True, 'local'),
    ('auto', True, True, 'local'),
    ('local', False, False, None),
    ('local', True, False, None),
    ('local', False, True, 'local'),
    ('local', True, True, 'local'),
    ('openai', False, False, None),
    ('openai', False, True, None),
    ('openai', True, False, 'openai'),
    ('openai', True, True, 'openai'),
    ('unknown', True, True, None),
])
def test_resolve_stt_provider_matrix(mode, key_ok, local_ok, expected):
    assert resolve_stt_provider(mode, key_ok, local_ok) == expected


def test_local_stt_available_uses_find_spec():
    with patch('importlib.util.find_spec', return_value=None):
        assert local_stt_available() is False
    with patch('importlib.util.find_spec', return_value=object()):
        assert local_stt_available() is True


def test_transcribe_pcm_wav_local_cleans_tempfile_and_joins_segments(monkeypatch):
    seen = {}

    class FakeModel:
        def __init__(self, model_source, device=None, compute_type=None):
            seen['model_source'] = model_source
            seen['device'] = device
            seen['compute_type'] = compute_type

        def transcribe(self, path, beam_size=None, vad_filter=None):
            seen['path'] = path
            seen['exists_during_call'] = os.path.exists(path)
            seen['beam_size'] = beam_size
            seen['vad_filter'] = vad_filter
            return [SimpleNamespace(text='  Open  '), SimpleNamespace(text='   '), SimpleNamespace(text='Steam. ')], {}

    monkeypatch.setitem(sys.modules, 'faster_whisper', SimpleNamespace(WhisperModel=FakeModel))
    result = transcribe_pcm_wav(make_wav_bytes(), 'local', model_size='base.en')
    assert result == 'Open Steam.'
    assert seen['exists_during_call'] is True
    assert not os.path.exists(seen['path'])
    assert seen['beam_size'] == 1
    assert seen['vad_filter'] is True
    assert seen['device'] == 'cpu'


def test_transcribe_pcm_wav_openai_and_errors():
    client = Mock()
    client.audio.transcriptions.create.return_value = SimpleNamespace(text='  Hello Jarvis  ')
    result = transcribe_pcm_wav(make_wav_bytes(), 'openai', client=client)
    assert result == 'Hello Jarvis'
    call = client.audio.transcriptions.create.call_args.kwargs
    assert call['model'] == 'gpt-transcribe'
    assert call['file'].name == 'command.wav'
    client.close.assert_not_called()

    with pytest.raises(RuntimeError, match='OpenAI API key'):
        transcribe_pcm_wav(make_wav_bytes(), 'openai')
    with pytest.raises(RuntimeError, match='Unsupported STT provider'):
        transcribe_pcm_wav(make_wav_bytes(), 'mystery')


def test_voice_stt_mode_route_auth_persistence_and_local_ready(tmp_path):
    models_dir = tmp_path / 'models'
    models_dir.mkdir(parents=True)
    for name in MODEL_FILES:
        (models_dir / name).write_bytes(b'model')

    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path)
    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as owner:
        assert owner.put('/api/voice/stt-mode', json={'mode': 'local'}, headers=ORIGIN).status_code == 401
        owner.post('/api/pair', json={'code': 'ABCD1234'}, headers=ORIGIN)
        assert owner.put('/api/voice/stt-mode', json={'mode': 'local'}, headers={'origin': 'https://evil.example'}).status_code == 403
        assert owner.put('/api/voice/stt-mode', json={'mode': 'invalid'}, headers=ORIGIN).status_code == 400
        assert owner.put('/api/voice/stt-mode', json={'mode': 'local', 'extra': 1}, headers=ORIGIN).status_code == 422

        with patch('backend.voice.local_stt_available', return_value=True), \
             patch('importlib.util.find_spec', return_value=object()):
            resp = owner.put('/api/voice/stt-mode', json={'mode': 'local'}, headers=ORIGIN)
            assert resp.status_code == 200
            status = resp.json()
            assert status['sttMode'] == 'local'
            assert status['localSttAvailable'] is True
            assert status['activeSttProvider'] == 'local'
            assert status['keyConfigured'] is False
            assert status['ready'] is True

        with TestClient(app, base_url='https://testserver', client=('192.168.2.50', 4001)) as tablet:
            req = tablet.post('/api/device/request', json={'name': 'Tab'}, headers=ORIGIN).json()
            owner.post(f"/api/devices/{req['device']['id']}/approve", headers=ORIGIN)
            assert tablet.put('/api/voice/stt-mode', json={'mode': 'openai'}, headers=ORIGIN).status_code == 403

    reloaded = create_app(pairing_code='ABCD1234', voice_dir=tmp_path).state.voice
    assert reloaded.stt_mode == 'local'


def test_worker_main_runs_local_stt_without_openai_key(monkeypatch, tmp_path):
    from array import array
    silence = b'\x00\x00' * 1280
    speech = array('h', [900] * 1280).tobytes()
    stop = threading.Event()

    stream = Mock()
    stream.read.side_effect = [(chunk, False) for chunk in [speech, speech] + [silence] * 11]
    manager = Mock()
    manager.__enter__ = Mock(return_value=stream)
    manager.__exit__ = Mock(return_value=False)
    microphone = Mock()
    microphone.RawInputStream.return_value = manager
    monkeypatch.setitem(sys.modules, 'sounddevice', microphone)

    engine = Mock()
    def synthesize(text, wav):
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(22050)
        wav.writeframes(silence)
    engine.load.return_value.synthesize_wav.side_effect = synthesize
    monkeypatch.setitem(sys.modules, 'piper', SimpleNamespace(PiperVoice=engine))

    wake = Mock()
    wake.predict.return_value = {'hey_jarvis': 0.95}
    fake_wake_mod = SimpleNamespace(Model=Mock(return_value=wake))
    monkeypatch.setitem(sys.modules, 'openwakeword', SimpleNamespace(model=fake_wake_mod))
    monkeypatch.setitem(sys.modules, 'openwakeword.model', fake_wake_mod)

    speaker = Mock()
    speaker.side_effect = lambda *args: stop.set()

    harness = Mock()
    harness.ask.return_value = 'All set, sir.'
    monkeypatch.setattr('backend.voice_worker.workspace', lambda directory: harness)
    monkeypatch.setattr('backend.voice_worker.local_stt_available', lambda: True)
    transcribe_mock = Mock(return_value='Hello offline')
    monkeypatch.setattr('backend.voice_worker.transcribe_pcm_wav', transcribe_mock)

    pipe = Mock()
    pending = []
    def send(event):
        if event['type'] == 'action':
            pending.append({'type': 'result', 'id': event['id'], 'result': {'ok': True, 'harness': True}})
    pipe.send.side_effect = send
    pipe.poll.side_effect = lambda *args: bool(pending)
    pipe.recv.side_effect = lambda: pending.pop(0)

    with patch('backend.voice_worker.desktop_unlocked', return_value=True), \
         patch('backend.voice_audio.resolve_input', return_value={'index': 1, 'name': 'Mic'}), \
         patch('backend.voice_audio.resolve_output', return_value={'index': 2, 'name': 'Speakers'}), \
         patch('backend.voice_audio.play_on_speaker', speaker):
        worker_main(pipe, stop, str(tmp_path), None, [], stt_mode='local', followup_seconds=0)

    transcribe_mock.assert_called_once()
    assert transcribe_mock.call_args.args[1] == 'local'
    harness.ask.assert_called_once()
    assert harness.ask.call_args.args[0] == 'Hello offline'
