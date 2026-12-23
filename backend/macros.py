"""Validated macro deck builder with allowlisted step types and no shell execution."""
import json
from pathlib import Path
import re
import secrets
import threading
import time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .ambient import load_ambient_scenes
from .controllers import media_action
from .security import require_origin

MAX_MACROS = 20
MAX_STEPS = 8
MEDIA_TARGETS = ('play-pause', 'next', 'previous', 'mute', 'volume-up', 'volume-down')
APP_ID_RE = re.compile(r'^[a-z0-9_-]{1,80}$')
AMBIENT_ID_RE = re.compile(r'^[a-z][a-z0-9-]{0,39}$')
MACRO_ID_RE = re.compile(r'^[a-z0-9_-]{1,40}$')


def _has_control_chars(value: str) -> bool:
    return any(ord(c) < 32 or ord(c) == 127 for c in value)


class MacroStep(BaseModel):
    model_config = ConfigDict(extra='forbid')
    type: Literal['launch_app', 'media', 'ambient', 'obs_scene', 'delay']
    target: str | None = Field(default=None, max_length=80)
    ms: int | None = Field(default=None, ge=100, le=5000, strict=True)

    @model_validator(mode='after')
    def check_step_fields(self):
        if self.type == 'delay':
            if self.ms is None or self.target is not None:
                raise ValueError('Delay steps require ms (100..5000) and no target.')
            return self
        if self.ms is not None or not isinstance(self.target, str) or not self.target.strip():
            raise ValueError(f'Step {self.type!r} requires a target and no ms.')
        cleaned = self.target.strip()
        if self.type == 'launch_app' and not APP_ID_RE.fullmatch(cleaned):
            raise ValueError('launch_app target must be a registered app ID.')
        if self.type == 'media' and cleaned not in MEDIA_TARGETS:
            raise ValueError(f'media target must be one of: {", ".join(MEDIA_TARGETS)}.')
        if self.type == 'ambient' and not AMBIENT_ID_RE.fullmatch(cleaned):
            raise ValueError('ambient target must be a registered ambient scene ID.')
        if self.type == 'obs_scene' and (not 1 <= len(cleaned) <= 80 or _has_control_chars(cleaned)):
            raise ValueError('obs_scene target must be 1 to 80 printable characters.')
        self.target = cleaned
        return self


class MacroCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: str | None = Field(default=None, pattern=r'^[a-z0-9_-]{1,40}$')
    name: str = Field(min_length=1, max_length=60)
    steps: list[MacroStep] = Field(min_length=1, max_length=MAX_STEPS)

    @model_validator(mode='after')
    def check_name(self):
        cleaned = self.name.strip()
        if not cleaned or _has_control_chars(cleaned):
            raise ValueError('Macro name must be 1 to 60 printable characters.')
        self.name = cleaned
        return self


class MacroStore:
    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.lock = threading.RLock()
        self.macros: list[dict] = []
        self._load()

    def _load(self):
        if not self.path or not self.path.is_file():
            return
        try:
            if self.path.stat().st_size > 131072:
                return
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(raw, list):
                return
            loaded = []
            for entry in raw[:MAX_MACROS]:
                validated = MacroCreate.model_validate(entry)
                macro_id = validated.id or secrets.token_hex(6)
                loaded.append({
                    'id': macro_id,
                    'name': validated.name,
                    'steps': [step.model_dump(exclude_none=True) for step in validated.steps],
                })
            self.macros = loaded
        except (OSError, ValueError, TypeError):
            self.macros = []

    def _save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.macros, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(self.path)

    def list(self) -> list[dict]:
        with self.lock:
            return [json.loads(json.dumps(item)) for item in self.macros]

    def get(self, macro_id: str) -> dict:
        with self.lock:
            found = next((item for item in self.macros if item['id'] == macro_id), None)
            if found is None:
                raise HTTPException(404, 'Macro not found.')
            return json.loads(json.dumps(found))

    def save(self, data: dict) -> dict:
        validated = MacroCreate.model_validate(data)
        with self.lock:
            macro_id = validated.id or ('macro-' + secrets.token_hex(5))
            record = {
                'id': macro_id,
                'name': validated.name,
                'steps': [step.model_dump(exclude_none=True) for step in validated.steps],
            }
            existing_index = next((idx for idx, item in enumerate(self.macros) if item['id'] == macro_id), None)
            if existing_index is not None:
                self.macros[existing_index] = record
            else:
                if len(self.macros) >= MAX_MACROS:
                    raise HTTPException(409, f'You can keep up to {MAX_MACROS} macros. Delete one first.')
                self.macros.append(record)
            self._save()
            return json.loads(json.dumps(record))

    def delete(self, macro_id: str) -> dict:
        if not MACRO_ID_RE.fullmatch(macro_id or ''):
            raise HTTPException(404, 'Macro not found.')
        with self.lock:
            remaining = [item for item in self.macros if item['id'] != macro_id]
            if len(remaining) == len(self.macros):
                raise HTTPException(404, 'Macro not found.')
            self.macros = remaining
            self._save()
            return {'ok': True, 'id': macro_id}

    def run_macro(
        self,
        macro_id: str,
        *,
        app_launcher,
        media_runner,
        obs_controller,
        sleep_fn=time.sleep,
        ambient_validator=None,
    ) -> dict:
        macro = self.get(macro_id)
        receipts = []
        for step in macro['steps']:
            step_type = step['type']
            target = step.get('target') if step_type != 'delay' else f"{step['ms']}ms"
            try:
                if step_type == 'launch_app':
                    res = app_launcher(step['target'])
                    msg = str(res.get('message', f"Launched {step['target']}.")) if isinstance(res, dict) else f"Launched {step['target']}."
                    ok = True if not isinstance(res, dict) else bool(res.get('ok', True))
                elif step_type == 'media':
                    res = media_runner(step['target'])
                    msg = str(res.get('message', f"Media {step['target']} sent.")) if isinstance(res, dict) else f"Media {step['target']} sent."
                    ok = True if not isinstance(res, dict) else bool(res.get('ok', True))
                elif step_type == 'ambient':
                    validator = ambient_validator or (lambda scene_id: scene_id in load_ambient_scenes())
                    if not validator(step['target']):
                        raise ValueError(f"Ambient scene '{step['target']}' is not registered.")
                    ok = True
                    msg = f"Ambient scene '{step['target']}' selected."
                elif step_type == 'obs_scene':
                    res = obs_controller.switch_scene(step['target'])
                    msg = str(res.get('message', f"Switched OBS scene to {step['target']}.")) if isinstance(res, dict) else f"Switched OBS scene to {step['target']}."
                    ok = True if not isinstance(res, dict) else bool(res.get('ok', True))
                elif step_type == 'delay':
                    sleep_fn(step['ms'] / 1000.0)
                    ok = True
                    msg = f"Waited {step['ms']} ms."
                else:
                    raise ValueError(f'Unsupported step type: {step_type}')
            except HTTPException as exc:
                ok = False
                msg = str(exc.detail)[:180]
            except (RuntimeError, ValueError, OSError) as exc:
                ok = False
                msg = (str(exc) or 'Step failed.')[:180]
            receipts.append({'type': step_type, 'target': target, 'ok': ok, 'message': msg})
        return {
            'ok': all(item['ok'] for item in receipts),
            'macroId': macro['id'],
            'name': macro['name'],
            'steps': receipts,
        }


def macro_router(macros: MacroStore, registry, obs, authenticate, owner, devices=None, pin_store=None):
    router = APIRouter(prefix='/api/macros')

    def require_macros(device=Depends(authenticate)):
        if devices is not None and not devices.has_scope(device, 'macros'):
            raise HTTPException(403, 'Macros are disabled for this device.')
        return device

    @router.get('', dependencies=[Depends(require_macros)])
    def list_macros():
        return {'macros': macros.list()}

    @router.post('', dependencies=[Depends(owner), Depends(require_origin)])
    def save_macro(body: MacroCreate):
        registered_apps = {app['id'] for app in registry.apps}
        ambient_scenes = load_ambient_scenes()
        for step in body.steps:
            if step.type == 'launch_app' and step.target not in registered_apps:
                raise HTTPException(422, f"App '{step.target}' is not registered.")
            if step.type == 'ambient' and step.target not in ambient_scenes:
                raise HTTPException(422, f"Ambient scene '{step.target}' is not registered.")
        saved = macros.save(body.model_dump(exclude_none=True))
        return {'ok': True, 'macro': saved}

    @router.delete('/{macro_id}', dependencies=[Depends(owner), Depends(require_origin)])
    def delete_macro(macro_id: str):
        return macros.delete(macro_id)

    @router.post('/{macro_id}/run', dependencies=[Depends(require_macros), Depends(require_origin)])
    def run_macro(macro_id: str):
        return macros.run_macro(
            macro_id,
            app_launcher=registry.launch,
            media_runner=media_action,
            obs_controller=obs,
            ambient_validator=lambda scene_id: scene_id in load_ambient_scenes(),
        )

    return router
