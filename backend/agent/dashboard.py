import json
import os
from pathlib import Path
import re

from personal_harness_client import Harness, HarnessError

from ..tls import dpapi


def credentials(directory):
    return Path(directory) / 'harness.dpapi'


def _harness_port() -> int:
    raw = os.environ.get('AETHERDECK_HARNESS_PORT', '').strip()
    if raw:
        try:
            parsed = int(raw)
            if 1024 <= parsed <= 65535:
                return parsed
        except ValueError:
            pass
    return 8788


def workspace(directory):
    try:
        return Harness(dpapi(credentials(directory).read_bytes(), decrypt=True).decode(), port=_harness_port())
    except (OSError, ValueError, UnicodeError):
        raise HarnessError('Connect the local workspace on the PC.') from None


class Controls:
    def __init__(self, text, dispatch, allowed):
        self.text, self.dispatch, self.allowed = text, dispatch, allowed
        self.results = {}
        self.slots = set()

    def __call__(self, name, args):
        if not self.allowed() or not isinstance(args, dict):
            return {'ok': False, 'message': 'Request cancelled.'}
        slots = {'launch_app': 'physical', 'media_control': 'physical', 'open_website': 'physical',
                 'play_intro': 'physical', 'show_screen': 'screen', 'show_ambient': 'screen',
                 'list_apps': 'apps', 'list_ambient_scenes': 'scenes', 'system_status': 'status'}
        if name not in slots:
            return {'ok': False, 'message': 'Unsupported dashboard control.'}
        key = name, json.dumps(args, sort_keys=True)
        if key in self.results:
            return self.results[key]
        if slots[name] in self.slots:
            return {'ok': False, 'message': 'Action limit reached.'}
        if name in ('launch_app', 'show_ambient'):
            source, items, field = (('list_apps', 'apps', 'id') if name == 'launch_app'
                                    else ('list_ambient_scenes', 'scenes', 'scene'))
            found = self.results.get((source, '{}'), {})
            if not found.get('ok') or args.get(field) not in [item['id'] for item in found.get(items, [])]:
                return {'ok': False, 'message': 'Discover the available IDs first.'}
        if name == 'open_website':
            urls = re.findall(r'https?://[^\s<>"]+', self.text)
            if not re.search(r'\b(open|visit|browse|launch)\b', self.text, re.I) or args.get('url') not in urls:
                return {'ok': False, 'message': 'Ask to open a specific web address.'}
        self.slots.add(slots[name])
        result = self.dispatch(name, args)
        self.results[key] = result
        return result


if __name__ == '__main__':
    import argparse
    import asyncio
    import httpx

    parser = argparse.ArgumentParser()
    parser.add_argument('env_file', type=Path)
    args = parser.parse_args()
    lines = args.env_file.read_text(encoding='utf-8-sig').splitlines()
    token = next((line.partition('=')[2].strip().strip(chr(34)).strip(chr(39))
                  for line in lines if line.startswith('HARNESS_TOKEN=')), '')
    try:
        asyncio.run(Harness(token).forward('GET', 'api/status')).raise_for_status()
    except (HarnessError, httpx.HTTPError):
        raise SystemExit('Check the local harness on port 8788 and the access token.') from None
    from backend.paths import app_root
    target = credentials(app_root() / '.state/private/voice')
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix('.tmp')
    temporary.write_bytes(dpapi(token.encode()))
    temporary.replace(target)
    print('Connected the local workspace for approved Jarvis devices.')
