"""Owner-only key storage and an on-demand, isolated laptop voice process."""
import importlib.util
import json
import multiprocessing
import os
import secrets
import sqlite3
from pathlib import Path
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .security import require_origin
from .tls import dpapi
from .agent.voice_actions import execute_tool, voice_tools, rest_entry_requested, rest_wake_requested, VOICE_SCREENS
from .voice_history import VoiceHistory
from .voice_alerts import HardwareAlerts
from .voice_stt import STT_MODES, local_stt_available, resolve_stt_provider
from .voice_wake import WAKE_MODEL, WAKE_PHRASE
from .ambient import load_ambient_scenes
from .agent.personal_tools import PERSONAL_NAMES, execute_personal, personal_tool_failure
from .agent.google import GoogleError
from .agent.artifacts import ARTIFACT_NAMES
from .agent.memory_files import MEMORY_FILE_NAMES, execute_memory_file

MODEL_FILES = ('jarvis-medium.onnx', 'jarvis-medium.onnx.json', WAKE_MODEL,
               'melspectrogram.onnx', 'embedding_model.onnx')
CORE_DEPENDENCIES = ('piper', 'openwakeword', 'sounddevice')
DEPENDENCIES = ('piper', 'openwakeword', 'sounddevice', 'openai')


class VoiceService:
    def __init__(self, directory, registry, telemetry):
        self.directory = Path(directory) if directory else None
        self.registry, self.telemetry = registry, telemetry
        self.lock = threading.RLock()
        self.process = self.pipe = self.stop_event = None
        self.generation = 0
        self.phase = 'off'
        self.message = 'Microphone off.'
        self.last_heard = self.last_reply = ''
        self.last_private = False
        self.last_started = 0
        self.input_id = None
        self.history = VoiceHistory(self.directory)
        self.followup_seconds = 15
        self.last_action = None
        self.last_actions = []
        self.output_id = None
        self.alerts_enabled = True
        self.stt_mode = 'auto'
        self.pending_reminder = None
        self.rest = None
        self.assistant = None
        self.chat = None
        self.artifacts = None
        self.pending_rest = None
        self.navigation = None
        self.alert_policy = HardwareAlerts(self.directory / 'alerts.json' if self.directory else None)
        if self.directory and (self.directory / 'input.json').exists():
            try:
                self.input_id = json.loads((self.directory / 'input.json').read_text(encoding='utf-8')).get('id')
            except (OSError, ValueError):
                pass
        if self.directory and (self.directory / 'settings.json').exists():
            try:
                settings = json.loads((self.directory / 'settings.json').read_text(encoding='utf-8'))
                seconds = settings.get('followupSeconds')
                if type(seconds) is int and seconds in {0, 15, 30}:
                    self.followup_seconds = seconds
                alerts = settings.get('alertsEnabled')
                if type(alerts) is bool:
                    self.alerts_enabled = alerts
                stt_mode = settings.get('sttMode')
                if isinstance(stt_mode, str) and stt_mode in STT_MODES:
                    self.stt_mode = stt_mode
            except (OSError, ValueError):
                pass

        if self.directory and (self.directory / 'output.json').exists():
            try:
                self.output_id = json.loads((self.directory / 'output.json').read_text(encoding='utf-8')).get('id')
            except (OSError, ValueError):
                pass

    @property
    def key_path(self):
        return self.directory / 'openai-key.dpapi'

    def status(self):
        with self.lock:
            installed = bool(self.directory and all((self.directory / 'models' / f).is_file() for f in MODEL_FILES))
            core_installed = all(importlib.util.find_spec(module) is not None for module in CORE_DEPENDENCIES)
            local_available = local_stt_available()
            openai_installed = importlib.util.find_spec('openai') is not None
            dependencies = core_installed and (local_available or openai_installed)
            configured = bool(self.directory and self.key_path.is_file())
            active_provider = resolve_stt_provider(self.stt_mode, configured, local_available)
            alive = bool(self.process and self.process.is_alive())
            return {'phase': self.phase, 'message': self.message, 'enabled': alive and self.phase != 'preview',
                    'busy': alive, 'keyConfigured': configured, 'modelsInstalled': installed,
                    'dependenciesInstalled': dependencies,
                    'ready': installed and dependencies and active_provider is not None,
                    'sttMode': self.stt_mode, 'localSttAvailable': local_available,
                    'activeSttProvider': active_provider,
                    'lastHeard': self.last_heard, 'lastReply': self.last_reply,
                    'wakePhrase': WAKE_PHRASE, 'inputId': self.input_id,
                    'followupSeconds': self.followup_seconds, 'history': self.history.recent(12),
                    'outputId': self.output_id, 'alertsEnabled': self.alerts_enabled,
                    'navigation': self._navigation_snapshot(), 'serverTime': time.time() * 1000}

    def _navigation_snapshot(self):
        from .voice_worker import desktop_unlocked
        if self.navigation and (self.navigation['expiresAt'] <= time.time() * 1000
            or not self.process or not self.process.is_alive() or self.stop_event is None
            or self.stop_event.is_set() or self.phase in {'off', 'preview', 'locked', 'error'}
            or not desktop_unlocked()):
            self.navigation = None
        return dict(self.navigation) if self.navigation else None

    def _show_screen(self, screen, scene=None, artifact=None):
        # Called under the parent lock after checking the live worker generation.
        # Read the flag without acquiring Rest's lock: alarm delivery calls voice.stop under that lock.
        if self.rest is not None and self.rest.rest:
            return {'ok': False, 'message': 'Wake the displays before changing screens, sir.'}
        label = VOICE_SCREENS[screen]
        if scene is not None:
            available = load_ambient_scenes()
            if screen != 'ambient' or scene not in available:
                raise ValueError('This Ambient scene is unavailable.')
            label += ' · ' + available[scene]['name']
        self.navigation = {'id': secrets.token_hex(12), 'screen': screen, 'expiresAt': time.time() * 1000 + 10000}
        if scene is not None:
            self.navigation['scene'] = scene
        if artifact is not None:
            if screen != 'artifacts' or self.artifacts is None:
                raise ValueError('Artifact preview unavailable.')
            self.artifacts.get(artifact)
            self.navigation['artifact'] = artifact
        return {'ok': True, 'message': f'{label} selected.',
                'delivery': 'Visible connected browsers only; disabled widgets open their settings.'}

    def set_followup(self, seconds):
        if type(seconds) is not int or seconds not in {0, 15, 30}:
            raise HTTPException(400, 'Choose off, 15 seconds, or 30 seconds.')
        with self.lock:
            self.stop()
            self.followup_seconds = seconds
            self._save_settings()

    def set_stt_mode(self, mode):
        if not isinstance(mode, str) or mode not in STT_MODES:
            raise HTTPException(400, 'Choose auto, local, or openai speech recognition.')
        with self.lock:
            self.stop()
            self.stt_mode = mode
            self._save_settings()

    def _save_settings(self):
        if self.directory:
            self.directory.mkdir(parents=True, exist_ok=True)
            (self.directory / 'settings.json').write_text(json.dumps({
                'followupSeconds': self.followup_seconds, 'alertsEnabled': self.alerts_enabled,
                'sttMode': self.stt_mode}), encoding='utf-8')

    def set_alerts(self, enabled):
        with self.lock:
            self.alerts_enabled = enabled
            self._save_settings()
            if self.pipe and self.process and self.process.is_alive():
                try:
                    self.pipe.send({'type': 'alerts', 'enabled': enabled})
                except (EOFError, OSError):
                    pass

    def set_output(self, identity):
        if identity is not None and identity not in {item['id'] for item in self.audio_inputs(output=True)}:
            raise HTTPException(400, 'Choose a speaker from this laptop.')
        with self.lock:
            self.stop()
            self.output_id = identity
            if self.directory:
                self.directory.mkdir(parents=True, exist_ok=True)
                (self.directory / 'output.json').write_text(json.dumps({'id': identity}), encoding='utf-8')

    def clear_history(self):
        with self.lock:
            self.stop()
            self.history.clear()
        if self.assistant:
            with self.assistant.lock:
                self.assistant.last_context = None

    def audio_inputs(self, output=False):
        from .voice_audio import enumerate_in_child
        context = multiprocessing.get_context('spawn')
        parent, child = context.Pipe(duplex=False)
        process = context.Process(target=enumerate_in_child, args=(child, output), daemon=True)
        try:
            process.start()
            child.close()
            return parent.recv() if parent.poll(5) else []
        except Exception:
            return []
        finally:
            parent.close()
            child.close()
            if process.pid:
                process.join(timeout=0.2)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=0.5)

    def set_input(self, identity):
        if identity is not None and identity not in {item['id'] for item in self.audio_inputs()}:
            raise HTTPException(400, 'Choose a microphone from this laptop.')
        with self.lock:
            self.stop()
            self.input_id = identity
            if self.directory:
                self.directory.mkdir(parents=True, exist_ok=True)
                (self.directory / 'input.json').write_text(json.dumps({'id': identity}), encoding='utf-8')

    def save_key(self, key):
        if not self.directory or os.name != 'nt':
            raise HTTPException(503, 'Private Windows key storage is unavailable.')
        key = key.strip()
        if not key.startswith('sk-') or not 20 <= len(key) <= 512 or any(c.isspace() for c in key):
            raise HTTPException(400, 'Enter a valid OpenAI API key.')
        with self.lock:
            self.stop()
            self.directory.mkdir(parents=True, exist_ok=True)
            temporary = self.key_path.with_suffix('.tmp')
            temporary.write_bytes(dpapi(key.encode('utf-8')))
            temporary.replace(self.key_path)

    def delete_key(self):
        with self.lock:
            self.stop()
            if self.directory:
                self.key_path.unlink(missing_ok=True)

    def start(self, preview=False):
        with self.lock:
            state = self.status()
            if state['busy']:
                raise HTTPException(409, 'Jarvis is already running. Turn it off first.')
            if not state['modelsInstalled'] or not state['dependenciesInstalled']:
                raise HTTPException(409, 'Install the local voice components first. See the Jarvis setup guide.')
            if not preview and state['activeSttProvider'] is None:
                if self.stt_mode == 'local':
                    raise HTTPException(409, 'Install faster-whisper for local offline speech recognition first.')
                raise HTTPException(409, 'Save an OpenAI key from the approved laptop browser first.')
            if time.monotonic() - self.last_started < 3:
                raise HTTPException(429, 'Wait a moment before starting Jarvis again.')
            try:
                needs_key = not preview and state['activeSttProvider'] == 'openai'
                key = dpapi(self.key_path.read_bytes(), decrypt=True).decode('utf-8') if needs_key else None
            except Exception:
                raise HTTPException(409, 'Windows could not unlock the saved key. Save it again on this laptop.') from None
            from .voice_worker import worker_main
            context = multiprocessing.get_context('spawn')
            parent, child = context.Pipe()
            stop = context.Event()
            process = context.Process(target=worker_main,
                args=(child, stop, str(self.directory / 'models'), key, [], preview, self.input_id,
                      self.followup_seconds, [], self.output_id, self.alerts_enabled),
                kwargs={'stt_mode': self.stt_mode},
                daemon=True, name='G16 Jarvis')
            self.alert_policy = HardwareAlerts(self.directory / 'alerts.json' if self.directory else None)
            self.generation += 1
            generation = self.generation
            self.phase = 'preview' if preview else 'starting'
            self.message = 'Preparing the local voice.' if preview else 'Starting Jarvis on your laptop.'
            self.last_heard = self.last_reply = ''
            self.last_action = None
            self.last_actions = []
            self.navigation = None
            try:
                process.start()
            except Exception:
                parent.close()
                child.close()
                self.phase, self.message = 'error', 'The voice worker could not start.'
                raise HTTPException(503, self.message) from None
            child.close()
            self.process, self.pipe, self.stop_event = process, parent, stop
            self.last_started = time.monotonic()
            threading.Thread(target=self._monitor, args=(generation, process, parent), daemon=True).start()

    def _check_alerts(self, generation, pipe):
        from .voice_worker import desktop_unlocked
        with self.lock:
            if generation != self.generation or not self.alerts_enabled or self.phase != 'listening':
                return
            if self.stop_event.is_set() or not desktop_unlocked():
                return
            text = self.alert_policy.evaluate(self.telemetry.latest)
            if text:
                pipe.send({'type': 'alert', 'text': text})
                self.phase, self.message = 'alert', 'Hardware threshold reached.'

    def remind(self, identity, phase):
        from .voice_worker import desktop_unlocked
        with self.lock:
            if (phase not in {'focus', 'short', 'long'} or not self.process or not self.process.is_alive()
                or self.phase in {'off', 'preview', 'locked', 'error'} or not desktop_unlocked()):
                return
            phrase = ('Your focus session is complete. Time for a break.' if phase == 'focus' else
                      'Your break is complete. Ready for another focus session?')
            self.pending_reminder = {'type': 'reminder', 'id': identity, 'text': phrase,
                                     'expires': time.time() + 60, 'generation': self.generation}

    def cancel_reminder(self):
        with self.lock:
            self.pending_reminder = None
            if self.pipe and self.process and self.process.is_alive():
                try:
                    self.pipe.send({'type': 'reminder-cancel'})
                except (EOFError, OSError):
                    pass

    def _check_reminders(self, generation, pipe):
        from .voice_worker import desktop_unlocked
        with self.lock:
            reminder = self.pending_reminder
            if reminder is None:
                return
            if (reminder['generation'] != generation or generation != self.generation
                or reminder['expires'] <= time.time() or self.stop_event.is_set() or not desktop_unlocked()):
                self.pending_reminder = None
                return
            if self.phase == 'listening':
                pipe.send({k: v for k, v in reminder.items() if k != 'generation'})
                self.pending_reminder = None
                self.phase, self.message = 'alert', 'Focus reminder.'

    def _rest_allowed(self, request, process):
        from .voice_worker import desktop_unlocked
        with self.lock:
            live = (request == self.pending_rest and request[0] == self.generation
                    and time.monotonic() < request[2] and process is self.process and process.is_alive()
                    and self.stop_event is not None and not self.stop_event.is_set() and desktop_unlocked())
            if not live and self.pending_rest == request:
                self.pending_rest = None
            return bool(live)

    def _enter_rest(self, request, process, pipe, heard, waking=False):
        allowed = lambda: self._rest_allowed(request, process)
        try:
            if not allowed():
                return
            if waking:
                self.rest.wake(allowed=allowed)
            else:
                device_id = 'voice:' + request[1]
                prepared = self.rest.prepare(device_id)
                if not allowed():
                    return
                self.rest.enter(device_id, prepared['nonce'], self.rest.snapshot()['revision'], allowed=allowed)
            with self.lock:
                if request != self.pending_rest or request[0] != self.generation:
                    return
                try:
                    reply = 'Displays awake, sir.' if waking else 'Rest mode entered, sir.'
                    self.last_heard, self.last_reply = heard[:500], reply
                    self.history.add(heard, reply,
                        {'name': 'wake_displays' if waking else 'enter_rest_mode', 'arguments': {}, 'ok': True,
                         'message': 'Desk monitors powered on.' if waking else 'Desk monitors powered off.'})
                except (sqlite3.Error, OSError, ValueError):
                    pass
                pipe.send({'type': 'rest-result', 'ok': True})
        except (HTTPException, OSError) as error:
            if allowed():
                try:
                    pipe.send({'type': 'rest-result', 'ok': False,
                               'message': str(error.detail)[:200] if isinstance(error, HTTPException) else
                                          'Check DDC/CI and the monitor connection, or try the dashboard.'})
                except (EOFError, OSError):
                    pass
        finally:
            with self.lock:
                if self.pending_rest == request:
                    self.pending_rest = None

    def _request_rest(self, generation, process, pipe, event):
        from .voice_worker import desktop_unlocked
        waking = event.get('type') == 'rest-wake'
        matches = rest_wake_requested if waking else rest_entry_requested
        with self.lock:
            if (set(event) != {'type', 'heard'} or event.get('type') not in {'rest-entry', 'rest-wake'} or not matches(event.get('heard'))
                or self.rest is None or self.pending_rest is not None or generation != self.generation
                or self.phase != 'thinking' or self.stop_event is None or self.stop_event.is_set()
                or process is not self.process or not process.is_alive() or not desktop_unlocked()):
                pipe.send({'type': 'rest-result', 'ok': False, 'message': 'Rest voice entry is unavailable.'})
                return
            request = (generation, secrets.token_hex(12), time.monotonic()+25)
            self.pending_rest = request
            self.last_heard = event['heard'][:500]
        threading.Thread(target=self._enter_rest, args=(request, process, pipe, event['heard'], waking),
                         daemon=True, name='voice-rest').start()

    def _monitor(self, generation, process, pipe):
        from .voice_worker import desktop_unlocked
        personal_heard, personal_generation, private_turn, private_kind = '', None, False, 'conversation'
        try:
            while process.is_alive() or pipe.poll():
                with self.lock:
                    pending_rest = self.pending_rest
                if pending_rest is not None:
                    self._rest_allowed(pending_rest, process)
                self._check_alerts(generation, pipe)
                self._check_reminders(generation, pipe)
                if not pipe.poll(0.2):
                    continue
                event = pipe.recv()
                app_inventory = None
                personal_result = None
                if event.get('type') == 'action' and event.get('name') in MEMORY_FILE_NAMES:
                    memory_deadline = time.monotonic() + 4
                    with self.lock:
                        try:
                            def memory_allowed():
                                return (generation == self.generation and self.phase == 'thinking' and self.pending_rest is None
                                        and process is self.process and not self.stop_event.is_set() and desktop_unlocked()
                                        and time.monotonic() < memory_deadline)
                            if self.assistant is None or personal_generation is None:
                                raise ValueError('Fresh conversation context required.')
                            personal_result = execute_memory_file(self.assistant, event['name'], event.get('arguments'),
                                                                  personal_heard, personal_generation, memory_allowed)
                            private_turn = True
                            if private_kind != 'personal':
                                private_kind = 'memory'
                        except (OSError, ValueError, TypeError, GoogleError):
                            personal_result = {'ok': False, 'message': 'Local memory is unavailable. Check Memory on the PC.'}
                if event.get('type') == 'action' and event.get('name') in PERSONAL_NAMES | {'assistant_context'}:
                    deadline = time.monotonic() + (4 if event['name'] == 'assistant_context' else 24)
                    def personal_allowed():
                        return (generation == self.generation and self.phase == 'thinking' and self.pending_rest is None
                                and process is self.process and process.is_alive() and not self.stop_event.is_set()
                                and desktop_unlocked() and time.monotonic() < deadline)
                    try:
                        if self.assistant is None or not personal_allowed():
                            raise GoogleError('Personal tools are unavailable.', 409)
                        if event['name'] == 'assistant_context':
                            arguments = event.get('arguments')
                            if not isinstance(arguments, dict) or set(arguments) != {'heard'} or not isinstance(arguments['heard'], str) or len(arguments['heard']) > 1000:
                                raise ValueError()
                            personal_heard = arguments['heard']
                            personal_result = {'ok': True, 'generation': self.assistant.generation,
                                               'harness': bool(self.chat and self.chat.available())}
                            personal_generation = personal_result['generation']
                            private_turn = personal_result['harness']
                            private_kind = 'personal' if private_turn else 'conversation'
                        elif personal_generation is not None:
                            private_turn, private_kind = True, 'personal'
                            personal_result = execute_personal(self.assistant, event['name'], event.get('arguments'),
                                                               personal_heard, personal_generation, personal_allowed)
                        else:
                            raise GoogleError('Start a fresh voice turn before using personal tools.', 409)
                        if not personal_allowed() or personal_generation != self.assistant.generation:
                            raise GoogleError('Personal access stopped.', 409)
                    except (GoogleError, OSError, ValueError, TypeError) as error:
                        personal_result = personal_tool_failure(event.get('name'), error)
                if event.get('type') == 'action' and event.get('name') == 'list_apps':
                    # Windows enumeration is read-only and may take seconds. Keep stop/lock/status responsive.
                    with self.lock:
                        if generation != self.generation:
                            return
                        discover = (self.phase == 'thinking' and self.pending_rest is None
                                    and not self.stop_event.is_set() and desktop_unlocked())
                    if discover:
                        try:
                            app_inventory = execute_tool('list_apps', event.get('arguments'), self.registry, self.telemetry)
                        except (ValueError, TypeError, HTTPException):
                            app_inventory = {'ok': False, 'message': 'Available apps could not be read. Try again shortly.'}
                with self.lock:
                    if generation != self.generation:
                        return
                    if event.get('type') in {'rest-entry', 'rest-wake'}:
                        self._request_rest(generation, process, pipe, event)
                    elif event.get('type') == 'rest-cancel':
                        self.pending_rest = None
                    elif event.get('type') == 'action':
                        result = {'ok': False, 'message': 'Voice control is unavailable.'}
                        if self.phase == 'thinking' and self.pending_rest is None and not self.stop_event.is_set() and desktop_unlocked():
                            try:
                                if event.get('name') in PERSONAL_NAMES | MEMORY_FILE_NAMES | {'assistant_context'}:
                                    result = personal_result or result
                                elif event.get('name') == 'list_apps':
                                    result = app_inventory or result
                                else:
                                    result = execute_tool(event.get('name'), event.get('arguments'), self.registry,
                                                          self.telemetry, navigate=self._show_screen, artifacts=self.artifacts)
                            except (OSError, ValueError, TypeError, HTTPException):
                                result = {'ok': False, 'message': 'This action could not be carried out.'}
                        pipe.send({'type': 'result', 'id': event.get('id'), 'result': result})
                        if event.get('name') == 'assistant_context':
                            continue
                        self.last_action = {'name': event.get('name'), 'arguments': {} if event.get('name') in PERSONAL_NAMES | ARTIFACT_NAMES | MEMORY_FILE_NAMES else event.get('arguments'),
                                            'ok': bool(result.get('ok')), 'message': result.get('message', '')[:200]}
                        if result.get('artifact'):
                            self.last_action['artifact'] = result['artifact']
                        self.last_actions.append(self.last_action)
                        if len(self.last_actions) > 1:
                            self.last_action = {'name': 'parallel_tools', 'arguments': {},
                                'ok': all(action['ok'] for action in self.last_actions),
                                'message': ' · '.join(action['message'] for action in self.last_actions)[:200],
                                'actions': list(self.last_actions)}
                    elif event.get('type') == 'status':
                        self.phase = event['phase']
                        self.message = event['message'][:200]
                        if self.phase in {'off', 'preview', 'locked', 'error'}:
                            self.navigation = None
                    elif event.get('type') == 'exchange':
                        self.last_private = private_turn
                        self.last_heard = str(event.get('heard', ''))[:500]
                        self.last_reply = str(event.get('reply', ''))[:500]
                        self.history.add(event.get('heard', ''), self.last_reply, self.last_action, event.get('sources'),
                                         kind='alert' if event.get('kind') == 'alert' else private_kind)
                        self.last_action = None
                        self.last_actions = []
                    elif event.get('type') == 'turn':
                        personal_heard, personal_generation, private_turn, private_kind = '', None, False, 'conversation'
                        self.last_action = None
                        self.last_actions = []
        except (EOFError, OSError, ValueError):
            pass
        finally:
            with self.lock:
                if generation == self.generation:
                    if self.phase not in {'off', 'error'}:
                        self.phase, self.message = 'error', 'Voice worker stopped. You can restart it.'
                    self.process = self.pipe = self.stop_event = None
                    self.navigation = None
            pipe.close()
            process.join(timeout=0.5)

    def stop(self):
        if self.chat:
            self.chat.stop()
        with self.lock:
            self.generation += 1  # Reject all late actions and replies from the old worker.
            self.pending_reminder = None
            self.pending_rest = None
            self.navigation = None
            process, stop, pipe = self.process, self.stop_event, self.pipe
            self.process = self.pipe = self.stop_event = None
            self.phase, self.message = 'off', 'Microphone off.'
            self.last_heard = self.last_reply = ''
            self.last_action = None
            self.last_actions = []
            if stop:
                stop.set()
        if process:
            process.join(timeout=0.4)
            if process.is_alive():
                process.terminate()
                process.join(timeout=1)
            if pipe:
                pipe.close()


class KeyRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    key: SecretStr


class EnableRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: bool


class InputRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str | None


class FollowupRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    seconds: int = Field(strict=True)


class SttModeRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: str = Field(min_length=4, max_length=12)


def voice_router(service, authenticate, owner):
    router = APIRouter(prefix='/api/voice')

    def personal_owner(request):
        try:
            owner(request, authenticate(request))
            return request.url.scheme == 'https'
        except HTTPException:
            return False

    def visible_status(request):
        private = personal_owner(request)
        with service.lock:
            result = service.status()
            if not private:
                result['history'] = service.history.recent(12, personal=False)
                if service.last_private:
                    result['lastHeard'] = result['lastReply'] = ''
            return result

    @router.get('/status', dependencies=[Depends(authenticate)])
    def status(request: Request):
        return visible_status(request)

    @router.get('/history', dependencies=[Depends(authenticate)])
    def history(request: Request, before: int | None = Query(default=None, ge=1)):
        return service.history.recent(before=before, personal=personal_owner(request))

    @router.delete('/history', dependencies=[Depends(owner), Depends(require_origin)])
    def clear_history():
        service.clear_history()
        return {'ok': True}

    @router.put('/followup', dependencies=[Depends(authenticate), Depends(require_origin)])
    def followup(body: FollowupRequest, request: Request):
        service.set_followup(body.seconds)
        return visible_status(request)

    @router.put('/stt-mode', dependencies=[Depends(owner), Depends(require_origin)])
    def stt_mode(body: SttModeRequest, request: Request):
        service.set_stt_mode(body.mode)
        return visible_status(request)

    @router.get('/inputs', dependencies=[Depends(authenticate)])
    def inputs():
        return service.audio_inputs()

    @router.get('/outputs', dependencies=[Depends(authenticate)])
    def outputs():
        return service.audio_inputs(output=True)

    @router.put('/output', dependencies=[Depends(authenticate), Depends(require_origin)])
    def output_device(body: InputRequest, request: Request):
        service.set_output(body.id)
        return visible_status(request)

    @router.put('/alerts', dependencies=[Depends(authenticate), Depends(require_origin)])
    def alerts(body: EnableRequest, request: Request):
        service.set_alerts(body.enabled)
        return visible_status(request)

    @router.put('/input', dependencies=[Depends(authenticate), Depends(require_origin)])
    def input_device(body: InputRequest, request: Request):
        service.set_input(body.id)
        return visible_status(request)

    @router.put('/key', dependencies=[Depends(owner), Depends(require_origin)])
    def save_key(body: KeyRequest):
        service.save_key(body.key.get_secret_value())
        return {'ok': True, 'keyConfigured': True}

    @router.delete('/key', dependencies=[Depends(owner), Depends(require_origin)])
    def delete_key():
        service.delete_key()
        return {'ok': True, 'keyConfigured': False}

    @router.post('/enabled', dependencies=[Depends(authenticate), Depends(require_origin)])
    def enabled(body: EnableRequest, request: Request):
        if body.enabled:
            service.start()
        else:
            service.stop()
        return visible_status(request)

    @router.post('/preview', dependencies=[Depends(authenticate), Depends(require_origin)])
    def preview(request: Request):
        service.start(preview=True)
        return visible_status(request)

    return router
