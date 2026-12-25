"""Unified native launcher & DPAPI auto-linker for Personal Agent Harness."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys

DEFAULT_HARNESS_PORT = 8788
DEFAULT_FALLBACK_HARNESS_ROOT = Path(r'D:\projects\personal-agent-harness')


def _is_valid_harness_root(path: Path | None) -> bool:
    return bool(path and (path / 'backend' / 'src' / 'harness').is_dir())


def _detect_browser_executable() -> str | None:
    if os.name != 'nt':
        return None
    roots = [
        os.environ.get('PROGRAMFILES'),
        os.environ.get('PROGRAMFILES(X86)'),
        os.environ.get('LOCALAPPDATA'),
    ]
    rel_paths = (
        Path('BraveSoftware') / 'Brave-Browser' / 'Application' / 'brave.exe',
        Path('Google') / 'Chrome' / 'Application' / 'chrome.exe',
        Path('Microsoft') / 'Edge' / 'Application' / 'msedge.exe',
    )
    for rel in rel_paths:
        for base in roots:
            if not base:
                continue
            candidate = Path(base) / rel
            if candidate.is_file():
                return str(candidate)
    return None


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding='utf-8-sig').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _write_env_file(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f'{key}={value}' for key, value in values.items()]
    content = '\n'.join(lines) + '\n'
    temp = path.with_suffix('.tmp')
    temp.write_text(content, encoding='utf-8')
    temp.replace(path)


def _protect_secret(data: bytes) -> bytes:
    from backend.tls import dpapi

    return dpapi(data)


class HarnessManager:
    """Discovers, configures, DPAPI-links, and supervises the local Personal Agent Harness."""

    def __init__(
        self,
        app_root: str | Path,
        state_dir: str | Path,
        *,
        harness_root: str | Path | None = None,
        port: int = DEFAULT_HARNESS_PORT,
        python_exe: str | Path | None = None,
        popen=subprocess.Popen,
        logger: logging.Logger | None = None,
    ):
        self.app_root = Path(app_root).resolve()
        self.state_dir = Path(state_dir).resolve()
        self.port = int(port)
        self.python_exe = str(python_exe) if python_exe else sys.executable
        self._popen = popen
        self.logger = logger or logging.getLogger('jarvis.tray.harness')
        self.harness_root = self._discover_harness_root(harness_root)
        self.process: subprocess.Popen | None = None

    def _discover_harness_root(self, explicit: str | Path | None) -> Path | None:
        candidates: list[Path] = []
        if explicit is not None:
            candidates.append(Path(explicit))
        try:
            from backend.paths import resource_root

            candidates.append(resource_root() / 'harness')
        except Exception:
            pass
        candidates.extend([
            self.app_root / 'harness',
            self.app_root.parent / 'personal-agent-harness',
            DEFAULT_FALLBACK_HARNESS_ROOT,
        ])
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if _is_valid_harness_root(resolved):
                return resolved
        return None

    @property
    def env_path(self) -> Path:
        return self.state_dir / 'harness.env'

    @property
    def credentials_path(self) -> Path:
        return self.state_dir / 'voice' / 'harness.dpapi'

    def is_available(self) -> bool:
        return _is_valid_harness_root(self.harness_root)

    def ensure_harness_env(self) -> dict[str, str]:
        """Create/update state_dir/harness.env without overwriting existing secrets."""
        values = _parse_env_file(self.env_path)
        changed = False
        if not values.get('HARNESS_TOKEN'):
            values['HARNESS_TOKEN'] = secrets.token_hex(32)
            changed = True
        if not values.get('CREDENTIAL_KEY'):
            values['CREDENTIAL_KEY'] = secrets.token_hex(32)
            changed = True
        if not values.get('LOCAL_PORT'):
            values['LOCAL_PORT'] = str(self.port)
            changed = True
        if values.get('HARNESS_NATIVE_ACCOUNTS') != '1':
            values['HARNESS_NATIVE_ACCOUNTS'] = '1'
            changed = True
        if changed or not self.env_path.is_file():
            _write_env_file(self.env_path, values)
        return values

    def ensure_dashboard_link(self) -> Path:
        """Write DPAPI-encrypted HARNESS_TOKEN to state_dir/voice/harness.dpapi."""
        values = self.ensure_harness_env()
        token = values['HARNESS_TOKEN']
        target = self.credentials_path
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix('.tmp')
        temp.write_bytes(_protect_secret(token.encode('utf-8')))
        temp.replace(target)
        return target

    def build_command(self) -> list[str]:
        if getattr(sys, 'frozen', False):
            return [self.python_exe, '--serve-harness']
        return [self.python_exe, '-m', 'harness.api.server']

    def build_env(self, env_values: dict[str, str]) -> dict[str, str]:
        assert self.harness_root is not None
        proc_env = dict(os.environ)
        proc_env.update(env_values)
        src_dir = str(self.harness_root / 'backend' / 'src')
        existing_py = proc_env.get('PYTHONPATH', '')
        proc_env['PYTHONPATH'] = f'{src_dir}{os.pathsep}{existing_py}' if existing_py else src_dir
        proc_env['HARNESS_ROOT'] = str(self.harness_root)
        proc_env['FRONTEND_DIST_DIR'] = str(self.harness_root / 'frontend' / 'dist')
        proc_env['ASSISTANT_DATA_DIR'] = str(self.state_dir / 'harness-data' / '.assistant')
        proc_env['LOCAL_PORT'] = str(self.port)
        proc_env['HARNESS_NATIVE_ACCOUNTS'] = '1'
        if not proc_env.get('BROWSER_EXECUTABLE_PATH'):
            detected_browser = _detect_browser_executable()
            if detected_browser:
                proc_env['BROWSER_EXECUTABLE_PATH'] = detected_browser
        return proc_env

    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self):
        """Ensure env + DPAPI link and start the native Harness server on 127.0.0.1:<port>."""
        if not self.is_available() or self.harness_root is None:
            return None
        if self.is_running():
            return self.process
        env_values = self.ensure_harness_env()
        self.ensure_dashboard_link()
        cmd = self.build_command()
        proc_env = self.build_env(env_values)
        kwargs: dict = {
            'cwd': str(self.harness_root),
            'env': proc_env,
            'shell': False,
        }
        if os.name == 'nt' and hasattr(subprocess, 'CREATE_NO_WINDOW'):
            kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
        self.logger.info('Starting native Harness on 127.0.0.1:%s from %s', self.port, self.harness_root)
        self.process = self._popen(cmd, **kwargs)
        return self.process

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the managed Harness process cleanly, escalating to kill if needed."""
        proc = self.process
        if proc is None:
            return
        try:
            if proc.poll() is None:
                self.logger.info('Stopping Harness process (pid=%s)', getattr(proc, 'pid', None))
                proc.terminate()
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    self.logger.warning('Harness did not exit in %.1fs; killing process', timeout)
                    proc.kill()
                    proc.wait(timeout=2.0)
        finally:
            self.process = None
