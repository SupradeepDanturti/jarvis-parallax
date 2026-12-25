import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import threading
import time
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .controllers import AppRegistry, media_action
from .devices import COOKIE, DEVICE_TTL, PENDING_TTL, DeviceStore, PinStore
from .onboarding import PairingWindow
from .display import DisplayReports
from .focus import FocusTimer
from .activity import ActivityMonitor
from .alarm_audio import AlarmAudio
from .alarms import RestAlarms
from .display_power import DisplayPower
from .games import GameLibrary
from .licensing import LicenseStore, license_router
from .media import MediaMonitor
from .macros import MacroStore, macro_router
from .obs import ObsController, obs_router
from .security import Pairing, require_origin, same_origin
from .setup_wizard import setup_router
from .telemetry import Telemetry
from .voice import VoiceService, voice_router
from .widgets import WidgetFeeds
from .ambient import ambient_script
from .agent.service import AssistantService
from .agent.routes import assistant_router
from .agent.chat import ChatService, chat_router
from .agent.artifacts import ArtifactStore, artifacts_router
from .agent.approvals_bridge import ApprovalsBridge, approvals_bridge_router
from .agent.chatgpt_signin import ChatGptSignInBridge, chatgpt_signin_router
from .paths import app_root, resource_root

ROOT = app_root()
RESOURCE_ROOT = resource_root()


class PairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=8, max_length=8, pattern=r"^[A-Za-z0-9]{8}$")
    name: str = Field(default='My browser', min_length=1, max_length=60)


class DeviceRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=60)


class DeviceScopesRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    scopes: dict[str, bool]


class PinRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    pin: str = Field(min_length=4, max_length=8, pattern=r'^[0-9]{4,8}$')


class PairingWindowRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    minutes: int = Field(default=10, strict=True)


class LaunchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=80, pattern=r"^[a-z0-9_-]+$")


class DisplayRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    width: int = Field(ge=1, le=16384, strict=True)
    height: int = Field(ge=1, le=16384, strict=True)
    visibleWidth: int = Field(ge=1, le=16384, strict=True)
    visibleHeight: int = Field(ge=1, le=16384, strict=True)
    scale: float = Field(gt=0, le=16)
    mode: Literal['Fullscreen', 'Normal browser']
    orientation: Literal['Landscape', 'Portrait']


class MediaSessionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    sessionId: str = Field(pattern=r'^[0-9a-f]{24}$')
    trackRevision: str = Field(pattern=r'^[0-9a-f]{24}$')
    action: Literal['play-pause', 'previous', 'next']


class SeekRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    sessionId: str = Field(pattern=r'^[0-9a-f]{24}$')
    trackRevision: str = Field(pattern=r'^[0-9a-f]{24}$')
    position: float = Field(ge=0, le=2592000)


class FocusCommand(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['start', 'pause', 'resume', 'reset', 'skip']
    revision: int = Field(ge=0, le=2**53-1, strict=True)


class FocusSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    revision: int = Field(ge=0, le=2**53-1)
    focus: int = Field(ge=1, le=180)
    short: int = Field(ge=1, le=180)
    long: int = Field(ge=1, le=180)
    announcements: bool


class ThermalSettings(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    enabled: bool
    cpuTemperature: str | None = Field(default=None, pattern=r'^[0-9a-f]{8}-[0-9a-f]{8}-[0-9a-f]{8}$')
    cpuThrottle: str | None = Field(default=None, pattern=r'^[0-9a-f]{8}-[0-9a-f]{8}-[0-9a-f]{8}$')
    gpuThrottle: str | None = Field(default=None, pattern=r'^[0-9a-f]{8}-[0-9a-f]{8}-[0-9a-f]{8}$')
    fans: list[str] = Field(default_factory=list, max_length=16)
    drives: list[str] = Field(default_factory=list, max_length=16)


class AlarmRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    revision: int = Field(ge=0, le=2**53-1)
    dueAt: float = Field(gt=0, lt=32503680000)
    label: str = Field(min_length=1, max_length=80, pattern=r'^[^\x00-\x1f\x7f]+$')
    speech: bool


class AlarmCommand(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    revision: int = Field(ge=0, le=2**53-1)
    action: Literal['snooze', 'dismiss', 'cancel']


class RestRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    revision: int = Field(ge=0, le=2**53-1)
    nonce: str = Field(pattern=r'^[0-9a-f]{24}$')


class WidgetLocation(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    latitude: float = Field(ge=-90, le=90, strict=True)
    longitude: float = Field(ge=-180, le=180, strict=True)


class WidgetSearch(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    query: str = Field(min_length=2, max_length=80, pattern=r'^[^\x00-\x1f\x7f]+$')


def create_app(pairing_code=None, device_db=None, voice_dir=None, focus_path=None, alarm_path=None, apps_path=None,
               obs_path=None, macros_path=None, pin_path=None, license_path=None, launch_grant_path=None,
               start_jarvis=False, start_assistant=False):
    state_dir = ROOT / '.state/private'
    grant_path = Path(launch_grant_path) if launch_grant_path is not None else (None if pairing_code else state_dir / 'launch-grant.json')
    grant_lock = threading.Lock()
    code = pairing_code or secrets.token_hex(4).upper()
    pairing = Pairing(code)
    devices = DeviceStore(device_db or (':memory:' if pairing_code else state_dir / 'devices.sqlite3'))
    pin_store = PinStore(pin_path if pin_path is not None else (None if pairing_code else state_dir / 'pin.json'))
    pairing_window = PairingWindow()
    telemetry = Telemetry(None if pairing_code else state_dir / 'thermal.json')
    registry = AppRegistry(apps_path or (None if pairing_code else state_dir / 'apps.json'))
    games = GameLibrary()
    display_reports = DisplayReports()
    media_monitor = MediaMonitor()
    voice = VoiceService(voice_dir or (state_dir / 'voice' if not pairing_code else None), registry, telemetry)
    assistant = AssistantService(voice.history, voice.directory)
    voice.assistant = assistant
    artifacts = ArtifactStore(voice.history)
    voice.artifacts = artifacts
    chat = ChatService(voice, assistant)
    voice.chat = chat
    assistant.stop_voice = voice.stop
    focus = FocusTimer(focus_path or (None if pairing_code else state_dir / 'focus.json'), notify=voice.remind)
    activity = ActivityMonitor(games)
    widgets = WidgetFeeds()
    alarm_audio = AlarmAudio(voice.directory, output=lambda: voice.output_id)
    rest = RestAlarms(DisplayPower(), alarm_audio, alarm_path or (None if pairing_code else state_dir / 'alarms.json'), before_ring=voice.stop)
    voice.rest = rest
    obs = ObsController(obs_path if obs_path is not None else (None if pairing_code else state_dir / 'obs.json'))
    macros = MacroStore(macros_path if macros_path is not None else (None if pairing_code else state_dir / 'macros.json'))
    approvals_bridge = ApprovalsBridge(chat)
    chatgpt_signin = ChatGptSignInBridge(chat)
    licensing = LicenseStore(license_path if license_path is not None else (None if pairing_code else state_dir / 'license.json'))

    @asynccontextmanager
    async def lifespan(app):
        if not pairing_code:
            state_dir.mkdir(parents=True, exist_ok=True)
            (state_dir / "pairing-code.txt").write_text(code, encoding="utf-8")
        task = asyncio.create_task(telemetry.run())
        media_task = asyncio.create_task(media_monitor.run())
        focus_task = asyncio.create_task(focus.run())
        activity_task = asyncio.create_task(activity.run())
        rest_task = asyncio.create_task(rest.run())
        if start_assistant:
            assistant.enable(True)
        if start_jarvis:
            try:
                await asyncio.to_thread(voice.start)
            except HTTPException as error:
                # Expected setup failures must not prevent the dashboard from starting.
                voice.phase, voice.message = 'off', str(error.detail)
        print(f"\nG16 Command Center | Laptop setup code: {code}\nApproved browsers are remembered for 180 days, including across restarts.\n", flush=True)
        yield
        chat.stop()
        await asyncio.to_thread(voice.stop)
        assistant.close()
        await widgets.close()
        rest_task.cancel()
        with suppress(asyncio.CancelledError):
            await rest_task
        task.cancel()
        media_task.cancel()
        focus_task.cancel()
        activity_task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        with suppress(asyncio.CancelledError):
            await media_task
        with suppress(asyncio.CancelledError):
            await focus_task
        with suppress(asyncio.CancelledError):
            await activity_task

    app = FastAPI(title="G16 Command Center", lifespan=lifespan, docs_url=None, redoc_url=None)

    @app.exception_handler(RequestValidationError)
    async def private_validation(request, error):
        if request.url.path.startswith(('/api/assistant/', '/api/chat/')):
            # FastAPI's default validation detail includes the submitted input.
            return JSONResponse({'detail': 'Check the assistant entry and try again.'}, status_code=422)
        if request.url.path.startswith('/api/security/pin'):
            return JSONResponse({'detail': 'PIN must be 4 to 8 digits.'}, status_code=422)
        if request.url.path.startswith('/api/setup/opencode'):
            return JSONResponse({'detail': 'Check the OpenCode API key entry and try again.'}, status_code=422)
        return await request_validation_exception_handler(request, error)
    app.state.pairing = pairing
    app.state.telemetry = telemetry
    app.state.registry = registry
    app.state.games = games
    app.state.devices = devices
    app.state.pin_store = pin_store
    app.state.pairing_window = pairing_window
    app.state.display_reports = display_reports
    app.state.media = media_monitor
    app.state.voice = voice
    app.state.assistant = assistant
    app.state.chat = chat
    app.state.artifacts = artifacts
    app.state.focus = focus
    app.state.activity = activity
    app.state.rest = rest
    app.state.widgets = widgets
    app.state.obs = obs
    app.state.macros = macros
    app.state.approvals_bridge = approvals_bridge
    app.state.chatgpt_signin = chatgpt_signin
    app.state.licensing = licensing

    def local(request):
        return request.client is not None and request.client.host in {'127.0.0.1', '::1'}

    def cookie(response, request, token, seconds=DEVICE_TTL):
        response.set_cookie(COOKIE, token, httponly=True, samesite='strict',
                            secure=request.url.scheme == 'https', max_age=seconds)

    def transport(request):
        if not local(request) and request.url.scheme != 'https':
            raise HTTPException(426, 'Use the HTTPS dashboard to connect devices.')

    def authenticate(request: Request):
        transport(request)
        device = devices.valid(request.cookies.get(COOKIE))
        if not device:
            raise HTTPException(401, 'This browser needs approval from your laptop.')
        devices.touch(request.cookies.get(COOKIE))
        return device

    def owner(request: Request, device=Depends(authenticate)):
        if not local(request) or device['role'] != 'owner':
            raise HTTPException(403, 'Manage devices from the approved laptop browser at localhost.')
        return device

    app.include_router(voice_router(voice, authenticate, owner))
    app.include_router(assistant_router(assistant, owner, authenticate))
    app.include_router(chat_router(chat, authenticate, owner, devices))
    app.include_router(artifacts_router(artifacts, voice, assistant, authenticate, owner))
    app.include_router(obs_router(obs, authenticate, owner, devices=devices, pin_store=pin_store))
    app.include_router(macro_router(macros, registry, obs, authenticate, owner, devices=devices, pin_store=pin_store))
    app.include_router(approvals_bridge_router(approvals_bridge, authenticate, devices=devices, pin_store=pin_store))
    app.include_router(chatgpt_signin_router(chatgpt_signin, owner))
    app.include_router(license_router(licensing, authenticate, owner))
    app.include_router(setup_router(state_dir, devices, voice, assistant, licensing, owner))

    @app.post('/api/widgets/locations')
    async def widget_locations(body: WidgetSearch, request: Request, device=Depends(authenticate)):
        require_origin(request)
        return await widgets.get('locations', query=body.query.strip())

    @app.post('/api/widgets/weather')
    async def widget_weather(body: WidgetLocation, request: Request, device=Depends(authenticate)):
        require_origin(request)
        return await widgets.get('weather', body.latitude, body.longitude)

    @app.post('/api/widgets/air-quality')
    async def widget_air_quality(body: WidgetLocation, request: Request, device=Depends(authenticate)):
        require_origin(request)
        return await widgets.get('air-quality', body.latitude, body.longitude)

    @app.get('/api/widgets/f1')
    async def widget_f1(device=Depends(authenticate)):
        return await widgets.get('f1')

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if "Content-Security-Policy" not in response.headers:
            response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": "0.2.0"}

    def _has_valid_launch_grant() -> bool:
        if grant_path is None or not grant_path.is_file():
            return False
        try:
            data = json.loads(grant_path.read_text(encoding='utf-8'))
            return isinstance(data, dict) and isinstance(data.get('expires'), (int, float)) and data['expires'] > time.time()
        except (OSError, ValueError):
            return False

    def _consume_launch_grant() -> bool:
        with grant_lock:
            if grant_path is None or not grant_path.is_file():
                return False
            valid = False
            try:
                data = json.loads(grant_path.read_text(encoding='utf-8'))
                valid = isinstance(data, dict) and isinstance(data.get('expires'), (int, float)) and data['expires'] > time.time()
            except (OSError, ValueError):
                valid = False
            grant_path.unlink(missing_ok=True)
            return valid

    @app.get('/api/auth')
    def auth_status(request: Request):
        transport(request)
        device = devices.lookup(request.cookies.get(COOKIE))
        return {
            'local': local(request),
            'device': device,
            'owner': bool(local(request) and device and device['status'] == 'approved' and device['role'] == 'owner'),
            'canAutoPair': bool(local(request) and _has_valid_launch_grant()),
        }

    @app.post("/api/pair", dependencies=[Depends(require_origin)])
    def pair(body: PairRequest, request: Request, response: Response):
        transport(request)
        address = request.client.host if request.client else 'unknown'
        pairing.verify(body.code, address)
        token, device = devices.create(body.name.strip() or 'My browser', address, owner=local(request))
        cookie(response, request, token, DEVICE_TTL if local(request) else PENDING_TTL)
        response.delete_cookie('g16_session')
        return {'ok': True, 'device': device}

    @app.post("/api/pair/local-launch", dependencies=[Depends(require_origin)])
    def pair_local_launch(request: Request, response: Response):
        transport(request)
        if not local(request):
            raise HTTPException(403, 'Local launch pairing is only available on this PC.')
        if not _consume_launch_grant():
            raise HTTPException(401, 'Launch pairing expired. Enter your setup code or relaunch AetherDeck.')
        address = request.client.host if request.client else 'unknown'
        token, device = devices.create('Windows PC browser', address, owner=True)
        cookie(response, request, token, DEVICE_TTL)
        response.delete_cookie('g16_session')
        return {'ok': True, 'device': device}

    @app.post('/api/device/request', dependencies=[Depends(require_origin)])
    def request_device(body: DeviceRequest, request: Request, response: Response):
        transport(request)
        existing = devices.lookup(request.cookies.get(COOKIE))
        if existing and existing['status'] in {'pending', 'approved'}:
            return {'device': existing}
        address = request.client.host if request.client else 'unknown'
        pairing.limit(address)
        token, device = devices.create(body.name.strip() or 'My browser', address)
        cookie(response, request, token, PENDING_TTL)
        return {'device': device}

    @app.post('/api/device/activate', dependencies=[Depends(authenticate), Depends(require_origin)])
    def activate(request: Request, response: Response):
        import time
        token = request.cookies.get(COOKIE)
        device = devices.valid(token)
        cookie(response, request, token, max(1, int(device['expires'] - time.time())))
        return {'ok': True, 'device': device}

    @app.get('/api/devices', dependencies=[Depends(owner)])
    def device_list():
        return [{**device, 'display': display_reports.get(device['id']) if device['status'] == 'approved' else None}
                for device in devices.list()]

    @app.post('/api/device/display', dependencies=[Depends(require_origin)])
    def report_display(body: DisplayRequest, device=Depends(authenticate)):
        display_reports.record(device['id'], body.model_dump())
        return {'ok': True}

    @app.post('/api/devices/{device_id}/approve', dependencies=[Depends(owner), Depends(require_origin)])
    def approve(device_id: str):
        devices.approve(device_id)
        return {'ok': True}

    @app.post('/api/devices/{device_id}/revoke', dependencies=[Depends(owner), Depends(require_origin)])
    def revoke(device_id: str):
        devices.revoke(device_id)
        display_reports.remove(device_id)
        return {'ok': True}

    @app.put('/api/devices/{device_id}/scopes', dependencies=[Depends(owner), Depends(require_origin)])
    def update_device_scopes(device_id: str, body: DeviceScopesRequest):
        device = devices.set_scopes(device_id, body.scopes)
        return {'ok': True, 'device': device}

    @app.get('/api/security/pin', dependencies=[Depends(authenticate)])
    def pin_status():
        return {'configured': pin_store.configured()}

    @app.put('/api/security/pin', dependencies=[Depends(owner), Depends(require_origin)])
    def set_pin(body: PinRequest):
        pin_store.set_pin(body.pin)
        return {'ok': True, 'configured': True}

    @app.delete('/api/security/pin', dependencies=[Depends(owner), Depends(require_origin)])
    def clear_pin():
        pin_store.clear_pin()
        return {'ok': True, 'configured': False}

    @app.get('/api/onboarding/window', dependencies=[Depends(owner)])
    def get_pairing_window():
        return pairing_window.status()

    @app.post('/api/onboarding/window', dependencies=[Depends(owner), Depends(require_origin)])
    def open_pairing_window(body: PairingWindowRequest | None = None):
        minutes = body.minutes if body is not None else 10
        return pairing_window.open(minutes)

    @app.delete('/api/onboarding/window', dependencies=[Depends(owner), Depends(require_origin)])
    def close_pairing_window():
        return pairing_window.close()

    @app.post("/api/logout", dependencies=[Depends(authenticate), Depends(require_origin)])
    def logout(request: Request, response: Response):
        device = devices.lookup(request.cookies.get(COOKIE))
        devices.revoke(device['id'])
        display_reports.remove(device['id'])
        response.delete_cookie(COOKIE)
        return {"ok": True}

    @app.get("/api/system", dependencies=[Depends(authenticate)])
    def system():
        if telemetry.latest is None:
            raise HTTPException(503, "Waiting for a hardware sample.")
        return telemetry.latest

    @app.get("/api/history", dependencies=[Depends(authenticate)])
    def history(seconds: int = Query(default=60, ge=30, le=3600)):
        cutoff = datetime.now(timezone.utc).timestamp() - seconds
        samples = [sample for sample in telemetry.history
                   if datetime.fromisoformat(sample["timestamp"]).timestamp() >= cutoff]
        # Bound response size while keeping the newest point.
        step = max(1, (len(samples) + 239) // 240)
        points = samples[::step]
        if samples and (not points or points[-1] is not samples[-1]):
            points.append(samples[-1])
        return {"seconds": seconds, "samples": points}

    @app.get("/api/apps", dependencies=[Depends(authenticate)])
    def apps():
        return registry.catalog()

    @app.get('/api/apps/{app_id}/artwork', dependencies=[Depends(authenticate)])
    def app_artwork(app_id: str):
        return Response(registry.artwork(app_id), media_type='image/png')

    @app.get('/api/apps/detected', dependencies=[Depends(owner)])
    def detected_apps():
        return registry.discover()

    @app.post('/api/apps/shortcuts', dependencies=[Depends(owner), Depends(require_origin)])
    def add_app(body: LaunchRequest):
        return registry.add(body.id)

    @app.delete('/api/apps/shortcuts/{app_id}', dependencies=[Depends(owner), Depends(require_origin)])
    def remove_app(app_id: str):
        return registry.remove(app_id)

    @app.post("/api/apps/launch", dependencies=[Depends(authenticate), Depends(require_origin)])
    def launch(body: LaunchRequest):
        return registry.launch(body.id)

    @app.post('/api/media/session-action', dependencies=[Depends(authenticate), Depends(require_origin)])
    async def session_action(body: MediaSessionRequest):
        return await media_monitor.command(body.sessionId, body.trackRevision, body.action)

    @app.post('/api/media/seek', dependencies=[Depends(authenticate), Depends(require_origin)])
    async def seek(body: SeekRequest):
        return await media_monitor.command(body.sessionId, body.trackRevision, 'seek', body.position)

    @app.get('/api/media/artwork/{revision}', dependencies=[Depends(authenticate)])
    async def media_artwork(revision: str):
        media_monitor.sample()
        if revision != media_monitor.revision or not media_monitor.artwork:
            raise HTTPException(404, 'Artwork unavailable.')
        data, mime = media_monitor.artwork
        return Response(data, media_type=mime)

    @app.post("/api/media/{action}", dependencies=[Depends(authenticate), Depends(require_origin)])
    def media(action: str):
        return media_action(action)

    @app.get('/api/media/state', dependencies=[Depends(authenticate)])
    async def media_state():
        return media_monitor.sample()

    @app.get('/api/focus', dependencies=[Depends(authenticate)])
    def focus_state():
        return focus.snapshot()

    @app.post('/api/focus/command', dependencies=[Depends(authenticate), Depends(require_origin)])
    def focus_command(body: FocusCommand):
        result = focus.command(body.action, body.revision)
        if body.action in {'start', 'resume', 'reset', 'skip'}:
            voice.cancel_reminder()
        return result

    @app.put('/api/focus/settings', dependencies=[Depends(authenticate), Depends(require_origin)])
    def focus_settings(body: FocusSettings):
        result = focus.command('settings', body.revision, body.model_dump(exclude={'revision'}))
        voice.cancel_reminder()
        return result

    @app.get('/api/alarms', dependencies=[Depends(authenticate)])
    def alarm_state():
        return rest.snapshot()

    @app.put('/api/alarms', dependencies=[Depends(authenticate), Depends(require_origin)])
    def set_alarm(body: AlarmRequest):
        try:
            return rest.arm(body.revision, body.dueAt, body.label, body.speech)
        except ValueError:
            raise HTTPException(422, 'Choose a short alarm message without control characters.') from None

    @app.post('/api/alarms/command', dependencies=[Depends(authenticate), Depends(require_origin)])
    def alarm_command(body: AlarmCommand):
        return rest.command(body.revision, body.action)

    @app.post('/api/alarms/preview', dependencies=[Depends(authenticate), Depends(require_origin)])
    def preview_alarm():
        return rest.preview()

    @app.post('/api/rest/prepare', dependencies=[Depends(require_origin)])
    def prepare_rest(device=Depends(authenticate)):
        return rest.prepare(device['id'])

    @app.post('/api/rest/enter', dependencies=[Depends(require_origin)])
    def enter_rest(body: RestRequest, device=Depends(authenticate)):
        result = rest.enter(device['id'], body.nonce, body.revision)
        return result

    @app.post('/api/rest/wake', dependencies=[Depends(authenticate), Depends(require_origin)])
    def wake_displays():
        return rest.wake()

    @app.get('/api/thermals', dependencies=[Depends(authenticate)])
    def thermal_state():
        return telemetry.thermals.snapshot()

    @app.get('/api/thermals/inventory', dependencies=[Depends(owner)])
    def thermal_inventory():
        telemetry.thermals.sample()
        return telemetry.thermals.discovery()

    @app.put('/api/thermals/settings', dependencies=[Depends(owner), Depends(require_origin)])
    def thermal_settings(body: ThermalSettings):
        try:
            result = telemetry.thermals.configure(body.model_dump())
        except ValueError:
            raise HTTPException(422, 'Choose valid sensor identities.') from None
        return result

    @app.get('/api/games', dependencies=[Depends(authenticate)])
    def game_catalog():
        return app.state.games.catalog()

    @app.post('/api/games/refresh', dependencies=[Depends(authenticate), Depends(require_origin)])
    def refresh_games():
        return app.state.games.catalog(force=True)

    @app.post('/api/games/launch', dependencies=[Depends(authenticate), Depends(require_origin)])
    def launch_game(body: LaunchRequest):
        return app.state.games.launch(body.id)

    @app.get('/api/games/{game_id}/artwork', dependencies=[Depends(authenticate)])
    def game_artwork(game_id: str):
        return FileResponse(app.state.games.artwork(game_id))

    @app.websocket("/ws")
    async def websocket(ws: WebSocket):
        if not devices.valid(ws.cookies.get(COOKIE)) or not same_origin(ws.headers.get("origin"), ws.headers.get("host")) or (ws.client.host not in {'127.0.0.1', '::1'} and ws.url.scheme != 'wss'):
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            while devices.valid(ws.cookies.get(COOKIE)):
                await ws.send_json({"type": "telemetry", "data": telemetry.latest, "errors": telemetry.errors,
                                    "media": media_monitor.latest, "focus": focus.snapshot(), "activity": activity.latest,
                                    "rest": await asyncio.to_thread(rest.snapshot),
                                    "serverTime": datetime.now(timezone.utc).timestamp() * 1000})
                await asyncio.sleep(1)
            await ws.close(code=1008)
        except (WebSocketDisconnect, RuntimeError, OSError):
            pass

    @app.get("/")
    def index():
        return FileResponse(RESOURCE_ROOT / "frontend/index.html")

    @app.get('/static/ambient-scenes.js')
    def ambient_scene_asset():
        # Public local artwork metadata, like the existing static assets; no control or private data.
        return Response(ambient_script(), media_type='application/javascript', headers={'Cache-Control': 'no-cache'})

    app.mount("/static", StaticFiles(directory=RESOURCE_ROOT / "frontend"), name="static")
    return app


app = create_app(start_jarvis=os.environ.get('G16_START_JARVIS', '1') == '1',
                 start_assistant=os.environ.get('G16_START_ASSISTANT', '1') == '1')
