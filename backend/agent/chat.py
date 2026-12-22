import json
import secrets
import threading
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from personal_harness_client import HarnessError

from ..devices import COOKIE
from ..security import require_origin
from .dashboard import Controls, credentials, workspace
from .voice_actions import execute_tool


class ChatService:
    def __init__(self, voice, assistant):
        self.voice, self.assistant = voice, assistant
        self.lock = threading.RLock()
        self.turn = None
        self.active = {}

    def available(self):
        return bool(self.assistant.enabled and self.assistant.unlocked() and self.voice.directory
                    and credentials(self.voice.directory).is_file())

    def stop(self):
        with self.lock:
            for turn in self.active.values():
                turn['stop'].set()
            self.turn = None

    def serve(self, client, identity, key, text, authorized):
        turn = dict(id=identity, text=text, stop=threading.Event(), authorized=authorized,
                    assistantGeneration=self.assistant.generation, voiceGeneration=self.voice.generation,
                    deadline=time.monotonic() + 300, navigation=None)
        def dispatch(name, arguments):
            try:
                with self.voice.lock:
                    if not self.allowed(turn):
                        return {'ok': False, 'message': 'Request cancelled.'}
                    return execute_tool(name, arguments, self.voice.registry, self.voice.telemetry,
                                        navigate=lambda screen, **options: self._navigate(turn, screen, **options))
            except (HTTPException, OSError, TypeError, ValueError):
                return {'ok': False, 'message': 'Dashboard action unavailable.'}

        def monitor():
            try:
                client.serve(identity, key, Controls(text, dispatch, lambda: self.allowed(turn)), lambda: self.allowed(turn))
            except HarnessError:
                pass
            finally:
                with self.lock:
                    self.active.pop(key, None)
        with self.lock:
            self.active[key] = turn
        threading.Thread(target=monitor, daemon=True).start()

    def allowed(self, turn):
        return (not turn['stop'].is_set() and time.monotonic() < turn['deadline']
                and self.assistant.enabled and self.assistant.unlocked()
                and self.assistant.generation == turn['assistantGeneration']
                and self.voice.generation == turn['voiceGeneration']
                and turn['authorized']())

    def _navigate(self, turn, screen, **options):
        if not self.allowed(turn) or self.voice.rest and self.voice.rest.rest:
            return {'ok': False, 'message': 'Navigation is unavailable.'}
        turn['navigation'] = {'id': secrets.token_hex(12), 'screen': screen, **options,
                              'expiresAt': time.time() * 1000 + 10000}
        with self.lock:
            self.turn = turn
        return {'ok': True, 'message': 'Screen requested.'}


def chat_router(service, authenticate, owner, devices):
    router = APIRouter(dependencies=[Depends(authenticate)])

    def secure(request):
        if request.url.scheme != 'https':
            raise HTTPException(426, 'Use the HTTPS dashboard for assistant chat.')

    @router.get('/api/chat/status')
    def status(request: Request):
        secure(request)
        with service.lock:
            turn = service.turn
            navigation = turn['navigation'] if turn and service.allowed(turn) else None
            return {'ready': service.available(), 'enabled': service.assistant.enabled,
                    'locked': not service.assistant.unlocked(), 'serverTime': time.time() * 1000,
                    'turn': {'navigation': navigation} if navigation else None}

    @router.api_route('/harness/{path:path}', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
    async def proxy(request: Request, path: str):
        secure(request)
        if not service.available():
            raise HTTPException(409, 'Unlock the PC and connect the workspace.')
        if path.startswith('api/') and request.headers.get('x-harness-client') != 'dashboard':
            raise HTTPException(403, 'Use the dashboard workspace.')
        if path.endswith('/dashboard') or path == 'api/chat':
            raise HTTPException(403, 'Reserved workspace route.')
        if request.method != 'GET':
            require_origin(request)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 65536:
                raise HTTPException(413, 'Request too large.')
            raw.extend(chunk)
        cookie = request.cookies.get(COOKIE)
        generation = service.assistant.generation
        def authorized():
            return bool(devices.valid(cookie) and generation == service.assistant.generation and service.available())
        submit = path == 'api/chat-turns' and request.method == 'POST'
        if submit:
            try:
                body = json.loads(raw)
                if not isinstance(body, dict) or not isinstance(body.get('message'), str):
                    raise ValueError()
            except ValueError:
                raise HTTPException(400, 'Invalid chat message.') from None
            key = secrets.token_hex(32)
            body['dashboardKey'] = key
            raw = json.dumps(body, ensure_ascii=False).encode()
        try:
            client = workspace(service.voice.directory)
            upstream = await client.forward(request.method, path, request.scope['query_string'], bytes(raw))
        except (HarnessError, httpx.HTTPError):
            raise HTTPException(503, 'Check the local workspace on the PC.') from None
        if not authorized():
            raise HTTPException(403, 'This session ended.')
        if submit and upstream.status_code == 202:
            service.serve(client, upstream.json()['id'], key, body['message'], authorized)
        data = upstream.content
        mime = upstream.headers.get('content-type', '').split(';')[0]
        if not path:
            marker = 'name="harness-host" content="standalone"'
            if marker not in upstream.text:
                raise HTTPException(503, 'Update the local harness to enable dashboard access.')
            data = upstream.text.replace(marker, 'name="harness-host" content="dashboard"').replace('"/assets/', '"./assets/')
        elif path.startswith('api/') and mime not in ('application/json', 'image/png', 'application/octet-stream'):
            raise HTTPException(502, 'Unexpected API response.')
        elif path.startswith('assets/') and mime not in ('text/css', 'text/javascript', 'application/javascript', 'font/woff2'):
            raise HTTPException(404, 'Unknown workspace asset.')
        if mime == 'application/octet-stream':
            return Response(data, media_type=mime, headers={'Cache-Control': 'no-store',
                            'Content-Disposition': 'attachment; filename="artifact.txt"'})
        return Response(data, status_code=upstream.status_code, media_type=mime,
                        headers={'Cache-Control': 'no-store', 'X-Frame-Options': 'SAMEORIGIN',
                                 'Content-Security-Policy': "frame-ancestors 'self'", 'X-Content-Type-Options': 'nosniff',
                                 'Referrer-Policy': 'no-referrer'})

    return router
