"""Windows System Tray launcher for AetherDeck (stdlib + Win32 ctypes)."""
from __future__ import annotations

import argparse
import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time
import webbrowser

try:
    from scripts.unified_launcher import DEFAULT_HARNESS_PORT, HarnessManager
except ImportError:
    from unified_launcher import DEFAULT_HARNESS_PORT, HarnessManager

DEFAULT_PORT = 18761
DEFAULT_SETUP_PORT = 18760
APP_NAME = 'AetherDeck'
ICON_FILENAME = 'aetherdeck.ico'

# Win32 constants for Shell_NotifyIconW & popup menus
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDI_APPLICATION = 32512
SW_HIDE = 0


def default_project_root() -> Path:
    """Resolve the writable application root for both source runs and frozen builds."""
    if getattr(sys, 'frozen', False):
        try:
            from backend.paths import app_root

            return app_root()
        except Exception:
            return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def default_resource_root(project_root: Path) -> Path:
    """Resolve bundled data root (supports PyInstaller _MEIPASS and source tree)."""
    meipass = getattr(sys, '_MEIPASS', None)
    if getattr(sys, 'frozen', False) and meipass:
        candidate = Path(meipass)
        if candidate.exists():
            return candidate
    return project_root


def resolve_python_executable(explicit: str | Path | None = None) -> str:
    """Prefer pythonw.exe on Windows for windowless background server launch."""
    if explicit:
        return str(explicit)
    if getattr(sys, 'frozen', False):
        return sys.executable
    current = Path(sys.executable)
    if os.name == 'nt' and current.name.lower() == 'python.exe':
        pythonw = current.with_name('pythonw.exe')
        if pythonw.exists():
            return str(pythonw)
    return str(current)


def _cert_spki_pins(tls_dir: Path | None) -> list[str]:
    """Compute base64 SHA-256 SPKI pins for the local CA and server PEM certificates."""
    if tls_dir is None:
        return []
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
    except Exception:
        return []

    pins: list[str] = []
    for name in ('ca.pem', 'server.pem'):
        pem_path = Path(tls_dir) / name
        if not pem_path.is_file():
            continue
        try:
            cert = x509.load_pem_x509_certificate(pem_path.read_bytes())
            spki = cert.public_key().public_bytes(
                serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            pin = base64.b64encode(hashlib.sha256(spki).digest()).decode('ascii')
            if pin not in pins:
                pins.append(pin)
        except (OSError, ValueError):
            continue
    return pins


def _detect_app_runtime() -> str | None:
    """Locate a Chromium-based desktop runtime (prefer Brave, then Chrome, then Edge)."""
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


def open_app_window(
    url: str,
    *,
    profile_dir: Path,
    tls_dir: Path | None = None,
    popen=subprocess.Popen,
    fallback=webbrowser.open,
    runtime_detector=None,
    ca_trusted_checker=None,
):
    """Open the local AetherDeck UI in a standalone chromeless app window."""
    runtime = (runtime_detector or _detect_app_runtime)()
    if not runtime:
        fallback(url)
        return None
    profile_dir = Path(profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        runtime,
        f'--app={url}',
        f'--user-data-dir={profile_dir}',
        '--window-size=1280,820',
        '--no-first-run',
        '--no-default-browser-check',
    ]
    if tls_dir is not None:
        checker = ca_trusted_checker
        if checker is None:
            try:
                from backend.tls import is_ca_trusted

                checker = is_ca_trusted
            except Exception:
                checker = lambda _path: False
        cer_path = Path(tls_dir) / 'G16 Dashboard CA.cer'
        if not checker(cer_path):
            pins = _cert_spki_pins(tls_dir)
            if pins:
                cmd.append(f'--ignore-certificate-errors-spki-list={",".join(pins)}')
    return popen(cmd, shell=False)


def generate_tray_icon(target_path: Path) -> Path | None:
    """Generate a crisp dark-obsidian + cyan/gold AetherDeck .ico using Pillow."""
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return None

    target_path.parent.mkdir(parents=True, exist_ok=True)
    size = 128
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Outer obsidian disc with subtle luminous rim
    draw.ellipse((4, 4, size - 4, size - 4), fill=(9, 13, 24, 255), outline=(56, 232, 255, 255), width=6)
    # Inner orbital ring (gold accent)
    draw.ellipse((24, 24, size - 24, size - 24), outline=(245, 185, 66, 235), width=5)
    # Core event-horizon aperture + cyan reactor dot
    draw.ellipse((44, 44, size - 44, size - 44), fill=(5, 8, 16, 255), outline=(56, 232, 255, 220), width=4)
    draw.ellipse((55, 55, size - 55, size - 55), fill=(56, 232, 255, 255))

    img.save(str(target_path), format='ICO', sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)])
    return target_path


class TrayController:
    """Headless controller managing HTTPS bootstrap, server lifecycle, URLs, and tray actions."""

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        port: int = DEFAULT_PORT,
        setup_port: int = DEFAULT_SETUP_PORT,
        no_jarvis: bool = False,
        no_assistant: bool = False,
        bundle_harness: bool = True,
        harness_root: str | Path | None = None,
        harness_port: int = DEFAULT_HARNESS_PORT,
        harness_manager: HarnessManager | None = None,
        python_executable: str | Path | None = None,
        popen=subprocess.Popen,
        runner=subprocess.run,
        https_bootstrapper=None,
        browser_opener=None,
        folder_opener=None,
        logger: logging.Logger | None = None,
    ):
        self.root = Path(root).resolve() if root is not None else default_project_root()
        self.resource_root = default_resource_root(self.root)
        self.port = int(port)
        self.setup_port = int(setup_port)
        self.no_jarvis = bool(no_jarvis)
        self.no_assistant = bool(no_assistant)
        self.bundle_harness = bool(bundle_harness)
        self.python_executable = resolve_python_executable(python_executable)
        self._popen = popen
        self._runner = runner
        self._https_bootstrapper = https_bootstrapper
        self._browser_opener = browser_opener if browser_opener is not None else self._open_app_window
        self._folder_opener = folder_opener
        self.logger = logger or logging.getLogger('jarvis.tray')
        self.process: subprocess.Popen | None = None
        if harness_manager is not None:
            self.harness: HarnessManager | None = harness_manager
        elif self.bundle_harness:
            bundled_candidate = self.resource_root / 'harness'
            effective_harness = harness_root
            if effective_harness is None and (bundled_candidate / 'backend' / 'src' / 'harness').is_dir():
                effective_harness = bundled_candidate
            self.harness = HarnessManager(
                self.root,
                self.private_dir,
                harness_root=effective_harness,
                port=harness_port,
                python_exe=self.python_executable,
                popen=popen,
                logger=self.logger,
            )
        else:
            self.harness = None

    @property
    def private_dir(self) -> Path:
        return self.root / '.state' / 'private'

    @property
    def tls_dir(self) -> Path:
        return self.private_dir / 'tls'

    @property
    def ca_pem_path(self) -> Path:
        return self.tls_dir / 'ca.pem'

    @property
    def devices_db_path(self) -> Path:
        return self.private_dir / 'devices.sqlite3'

    @property
    def setup_https_script(self) -> Path:
        candidate = self.root / 'scripts' / 'setup-https.ps1'
        if candidate.exists():
            return candidate
        return self.resource_root / 'scripts' / 'setup-https.ps1'

    @property
    def run_server_script(self) -> Path:
        candidate = self.root / 'scripts' / 'run-server.py'
        if candidate.exists():
            return candidate
        return self.resource_root / 'scripts' / 'run-server.py'

    def needs_https_setup(self) -> bool:
        """Return True when the local CA certificate has not been generated yet."""
        return not self.ca_pem_path.is_file()

    def has_approved_devices(self) -> bool:
        """Return True if at least one non-expired approved device exists in devices.sqlite3."""
        if not self.devices_db_path.is_file():
            return False
        conn = None
        try:
            conn = sqlite3.connect(str(self.devices_db_path))
            row = conn.execute(
                "SELECT 1 FROM devices WHERE status = 'approved' AND expires > ? LIMIT 1",
                (time.time(),),
            ).fetchone()
            return row is not None
        except sqlite3.Error:
            return False
        finally:
            if conn is not None:
                conn.close()

    def bootstrap_https(self):
        """Bootstrap local HTTPS, ACLs, and CA trust directly in-process (zero PowerShell)."""
        bootstrapper = self._https_bootstrapper
        if bootstrapper is None:
            if str(self.root) not in sys.path:
                sys.path.insert(0, str(self.root))
            from backend.tls import bootstrap_local_https

            bootstrapper = bootstrap_local_https
        self.logger.info('Bootstrapping local HTTPS in-process for %s', self.root)
        try:
            return bootstrapper(self.root, trust_store=True, logger=self.logger)
        except Exception:
            self.logger.exception('In-process HTTPS bootstrap failed')
            raise

    def server_command(self) -> list[str]:
        """Build the command list used to spawn the background server."""
        if getattr(sys, 'frozen', False):
            cmd = [self.python_executable, '--serve']
        else:
            cmd = [self.python_executable, str(self.run_server_script)]
        cmd.extend(['--port', str(self.port), '--setup-port', str(self.setup_port)])
        if self.no_jarvis:
            cmd.append('--no-jarvis')
        if self.no_assistant:
            cmd.append('--no-assistant')
        return cmd

    def is_server_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start_server(self):
        """Spawn the background dashboard server (and bundled Harness if available)."""
        if self.bundle_harness and self.harness is not None and self.harness.is_available():
            try:
                self.harness.start()
            except Exception as exc:
                self.logger.warning('Could not start local Personal Agent Harness: %s', exc)
        if self.is_server_running():
            return self.process
        cmd = self.server_command()
        self.root.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env['AETHERDECK_HARNESS_PORT'] = str(self.harness.port if self.harness is not None else DEFAULT_HARNESS_PORT)
        kwargs: dict = {
            'cwd': str(self.root),
            'env': env,
            'shell': False,
        }
        if os.name == 'nt' and hasattr(subprocess, 'CREATE_NO_WINDOW'):
            kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
        self.logger.info('Starting server: %s', cmd)
        self.process = self._popen(cmd, **kwargs)
        return self.process

    def stop_server(self, timeout: float = 5.0) -> None:
        """Stop the tracked server subprocess and managed Harness cleanly."""
        proc = self.process
        try:
            if proc is not None and proc.poll() is None:
                self.logger.info('Stopping server process (pid=%s)', getattr(proc, 'pid', None))
                proc.terminate()
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    self.logger.warning('Server did not exit in %.1fs; killing process', timeout)
                    proc.kill()
                    proc.wait(timeout=2.0)
        finally:
            self.process = None
            if self.harness is not None:
                try:
                    self.harness.stop(timeout=timeout)
                except Exception as exc:
                    self.logger.warning('Error stopping local Harness: %s', exc)

    def restart_server(self):
        """Restart the managed dashboard server subprocess."""
        self.stop_server()
        return self.start_server()

    def wait_for_server(self, timeout: float = 12.0, poll_interval: float = 0.25) -> bool:
        """Wait until the local dashboard port accepts TCP connections."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process is not None and self.process.poll() is not None:
                return False
            try:
                with socket.create_connection(('127.0.0.1', self.port), timeout=0.4):
                    return True
            except OSError:
                time.sleep(poll_interval)
        return False

    def dashboard_url(self, section: str = '') -> str:
        """Return the local HTTPS dashboard URL, optionally targeting a hash section."""
        cleaned = (section or '').strip().lstrip('#/')
        base = f'https://localhost:{self.port}'
        if not cleaned:
            return base
        return f'{base}/#{cleaned}'

    def initial_url(self) -> str:
        """Open #chatgpt when Harness is bundled/linked on first launch, otherwise #setup."""
        if not self.has_approved_devices():
            if self.bundle_harness and self.harness is not None and (
                self.harness.is_available() or self.harness.credentials_path.is_file()
            ):
                return self.dashboard_url('chatgpt')
            return self.dashboard_url('setup')
        return self.dashboard_url()

    def arm_local_launch_grant(self, ttl_seconds: float = 120.0) -> Path:
        """Create a short-lived, single-use localhost launch grant for zero-code PC pairing."""
        self.private_dir.mkdir(parents=True, exist_ok=True)
        target = self.private_dir / 'launch-grant.json'
        temp = target.with_suffix('.tmp')
        temp.write_text(json.dumps({'expires': time.time() + float(ttl_seconds)}), encoding='utf-8')
        temp.replace(target)
        return target

    def _open_app_window(self, url: str):
        return open_app_window(
            url,
            profile_dir=self.private_dir / 'app-window-profile',
            tls_dir=self.tls_dir,
            popen=self._popen,
            fallback=webbrowser.open,
        )

    def open_dashboard(self, section: str = '') -> str:
        """Open the dashboard in a standalone desktop app window and return the URL."""
        self.arm_local_launch_grant()
        url = self.dashboard_url(section)
        self._browser_opener(url)
        return url

    def open_logs_folder(self) -> Path:
        """Ensure .state/private exists and open it in Explorer (or injected opener)."""
        target = self.private_dir
        target.mkdir(parents=True, exist_ok=True)
        if self._folder_opener is not None:
            self._folder_opener(str(target))
        elif os.name == 'nt' and hasattr(os, 'startfile'):
            os.startfile(str(target))
        else:
            webbrowser.open(target.as_uri())
        return target

    def ensure_icon(self, path: Path | None = None) -> Path | None:
        """Ensure the tray .ico exists in .state/private and return its path."""
        target = path or (self.private_dir / ICON_FILENAME)
        if target.is_file() and target.stat().st_size > 0:
            return target
        return generate_tray_icon(target)

    def menu_items(self) -> list[dict]:
        """Return structured tray menu actions."""
        return [
            {
                'id': 1001,
                'key': 'open_home',
                'label': 'Open AetherDeck',
                'action': 'open_url',
                'section': '',
            },
            {
                'id': 1007,
                'key': 'chatgpt_signin',
                'label': 'Sign in with ChatGPT',
                'action': 'open_url',
                'section': 'chatgpt',
            },
            {
                'id': 1002,
                'key': 'pair_tablet',
                'label': 'Pair a Tablet / QR Setup',
                'action': 'open_url',
                'section': 'setup',
            },
            {
                'id': 1003,
                'key': 'device_access',
                'label': 'Device Access',
                'action': 'open_url',
                'section': 'devices',
            },
            {'id': 0, 'key': 'sep_1', 'label': '', 'action': 'separator'},
            {
                'id': 1004,
                'key': 'restart_server',
                'label': 'Restart Server',
                'action': 'restart_server',
            },
            {
                'id': 1005,
                'key': 'open_logs',
                'label': 'Open Logs Folder',
                'action': 'open_logs',
            },
            {'id': 0, 'key': 'sep_2', 'label': '', 'action': 'separator'},
            {
                'id': 1006,
                'key': 'quit',
                'label': 'Quit',
                'action': 'quit',
            },
        ]

    def execute_menu_action(self, item_id: int) -> str | None:
        """Execute a menu item by numeric Win32 command ID. Returns action name or None."""
        for item in self.menu_items():
            if item['id'] == item_id:
                action = item['action']
                if action == 'open_url':
                    self.open_dashboard(item.get('section', ''))
                elif action == 'restart_server':
                    self.restart_server()
                elif action == 'open_logs':
                    self.open_logs_folder()
                elif action == 'quit':
                    self.stop_server()
                return action
        return None


if os.name == 'nt':
    LRESULT = ctypes.c_ssize_t
    WPARAM = ctypes.c_size_t
    LPARAM = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ('cbSize', wintypes.UINT),
            ('style', wintypes.UINT),
            ('lpfnWndProc', WNDPROC),
            ('cbClsExtra', ctypes.c_int),
            ('cbWndExtra', ctypes.c_int),
            ('hInstance', wintypes.HINSTANCE),
            ('hIcon', wintypes.HICON),
            ('hCursor', wintypes.HANDLE),
            ('hbrBackground', wintypes.HBRUSH),
            ('lpszMenuName', wintypes.LPCWSTR),
            ('lpszClassName', wintypes.LPCWSTR),
            ('hIconSm', wintypes.HICON),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ('cbSize', wintypes.DWORD),
            ('hWnd', wintypes.HWND),
            ('uID', wintypes.UINT),
            ('uFlags', wintypes.UINT),
            ('uCallbackMessage', wintypes.UINT),
            ('hIcon', wintypes.HICON),
            ('szTip', wintypes.WCHAR * 128),
            ('dwState', wintypes.DWORD),
            ('dwStateMask', wintypes.DWORD),
            ('szInfo', wintypes.WCHAR * 256),
            ('uTimeoutOrVersion', wintypes.UINT),
            ('szInfoTitle', wintypes.WCHAR * 64),
            ('dwInfoFlags', wintypes.DWORD),
        ]

    class POINT(ctypes.Structure):
        _fields_ = [('x', wintypes.LONG), ('y', wintypes.LONG)]

    class MSG(ctypes.Structure):
        _fields_ = [
            ('hwnd', wintypes.HWND),
            ('message', wintypes.UINT),
            ('wParam', WPARAM),
            ('lParam', LPARAM),
            ('time', wintypes.DWORD),
            ('pt', POINT),
        ]


class WindowsTrayApp:
    """Zero-dependency Win32 system tray host powered by ctypes."""

    def __init__(self, controller: TrayController, tooltip: str = f'{APP_NAME} — Running'):
        if os.name != 'nt':
            raise RuntimeError('WindowsTrayApp is only supported on Windows.')
        self.controller = controller
        self.tooltip = tooltip[:127]
        self.user32 = ctypes.WinDLL('user32', use_last_error=True)
        self.shell32 = ctypes.WinDLL('shell32', use_last_error=True)
        self.kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        self._configure_win32_signatures()
        self._wndproc_ref = WNDPROC(self._wndproc)
        self.hwnd: int | None = None
        self.hicon: int | None = None
        self._icon_added = False
        self._class_name = f'AetherDeckTray_{os.getpid()}'

    def _configure_win32_signatures(self) -> None:
        self.kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        self.kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        self.user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        self.user32.RegisterClassExW.restype = wintypes.ATOM

        self.user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        self.user32.UnregisterClassW.restype = wintypes.BOOL

        self.user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        self.user32.CreateWindowExW.restype = wintypes.HWND

        self.user32.DestroyWindow.argtypes = [wintypes.HWND]
        self.user32.DestroyWindow.restype = wintypes.BOOL

        self.user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
        self.user32.DefWindowProcW.restype = LRESULT

        self.user32.LoadImageW.argtypes = [
            wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
            ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        self.user32.LoadImageW.restype = wintypes.HANDLE

        self.user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        self.user32.LoadIconW.restype = wintypes.HICON

        self.user32.DestroyIcon.argtypes = [wintypes.HICON]
        self.user32.DestroyIcon.restype = wintypes.BOOL

        self.user32.CreatePopupMenu.argtypes = []
        self.user32.CreatePopupMenu.restype = wintypes.HMENU

        self.user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, WPARAM, wintypes.LPCWSTR]
        self.user32.AppendMenuW.restype = wintypes.BOOL

        self.user32.TrackPopupMenu.argtypes = [
            wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, wintypes.HWND, wintypes.LPVOID,
        ]
        self.user32.TrackPopupMenu.restype = wintypes.BOOL

        self.user32.DestroyMenu.argtypes = [wintypes.HMENU]
        self.user32.DestroyMenu.restype = wintypes.BOOL

        self.user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        self.user32.GetCursorPos.restype = wintypes.BOOL

        self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.restype = wintypes.BOOL

        self.user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
        self.user32.PostMessageW.restype = wintypes.BOOL

        self.user32.PostQuitMessage.argtypes = [ctypes.c_int]
        self.user32.PostQuitMessage.restype = None

        self.user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        self.user32.GetMessageW.restype = wintypes.BOOL

        self.user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
        self.user32.TranslateMessage.restype = wintypes.BOOL

        self.user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
        self.user32.DispatchMessageW.restype = LRESULT

        self.shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        self.shell32.Shell_NotifyIconW.restype = wintypes.BOOL

    def _load_icon(self) -> int:
        icon_path = self.controller.ensure_icon()
        if icon_path and icon_path.is_file():
            handle = self.user32.LoadImageW(
                None,
                str(icon_path),
                IMAGE_ICON,
                0,
                0,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )
            if handle:
                return handle
        return self.user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wintypes.LPCWSTR))

    def _notify_data(self, flags: int = 0) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self.hicon or 0
        nid.szTip = self.tooltip
        return nid

    def _show_popup_menu(self) -> None:
        hmenu = self.user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            for item in self.controller.menu_items():
                if item['action'] == 'separator':
                    self.user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                else:
                    self.user32.AppendMenuW(hmenu, MF_STRING, item['id'], item['label'])
            pt = POINT()
            self.user32.GetCursorPos(ctypes.byref(pt))
            self.user32.SetForegroundWindow(self.hwnd)
            self.user32.TrackPopupMenu(
                hmenu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON,
                pt.x,
                pt.y,
                0,
                self.hwnd,
                None,
            )
            self.user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        finally:
            self.user32.DestroyMenu(hmenu)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAYICON:
            event = lparam & 0xFFFF
            if event == WM_LBUTTONDBLCLK:
                self.controller.open_dashboard('')
                return 0
            if event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                self._show_popup_menu()
                return 0
        elif msg == WM_COMMAND:
            cmd_id = wparam & 0xFFFF
            action = self.controller.execute_menu_action(cmd_id)
            if action == 'quit':
                self.user32.DestroyWindow(hwnd)
            return 0
        elif msg == WM_CLOSE:
            self.controller.stop_server()
            self.user32.DestroyWindow(hwnd)
            return 0
        elif msg == WM_DESTROY:
            self._remove_tray_icon()
            self.user32.PostQuitMessage(0)
            return 0
        return self.user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _remove_tray_icon(self) -> None:
        if self._icon_added and self.hwnd:
            nid = self._notify_data(0)
            self.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            self._icon_added = False

    def run(self) -> None:
        hinstance = self.kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinstance
        wc.lpszClassName = self._class_name

        if not self.user32.RegisterClassExW(ctypes.byref(wc)):
            raise ctypes.WinError(ctypes.get_last_error())

        try:
            self.hwnd = self.user32.CreateWindowExW(
                0, self._class_name, APP_NAME, 0,
                0, 0, 0, 0,
                None, None, hinstance, None,
            )
            if not self.hwnd:
                raise ctypes.WinError(ctypes.get_last_error())

            self.hicon = self._load_icon()
            nid = self._notify_data(NIF_MESSAGE | NIF_ICON | NIF_TIP)
            if not self.shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                raise ctypes.WinError(ctypes.get_last_error())
            self._icon_added = True

            msg = MSG()
            while self.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                self.user32.TranslateMessage(ctypes.byref(msg))
                self.user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self._remove_tray_icon()
            self.controller.stop_server()
            self.user32.UnregisterClassW(self._class_name, hinstance)


def configure_logging(private_dir: Path) -> logging.Logger:
    private_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger('jarvis.tray')
    if not logger.handlers:
        handler = RotatingFileHandler(
            private_dir / 'tray.log',
            maxBytes=1_000_000,
            backupCount=2,
            encoding='utf-8',
        )
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
    return logger


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='AetherDeck Windows System Tray launcher.')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--setup-port', type=int, default=DEFAULT_SETUP_PORT)
    parser.add_argument('--harness-port', type=int, default=DEFAULT_HARNESS_PORT, help=argparse.SUPPRESS)
    parser.add_argument('--no-jarvis', action='store_true', help='Start with microphone listening off.')
    parser.add_argument('--no-assistant', action='store_true', help='Start with personal account access off.')
    parser.add_argument('--no-browser', action='store_true', help='Do not open the dashboard browser window on launch.')
    parser.add_argument('--serve', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--bootstrap-tls', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--serve-harness', action='store_true', help=argparse.SUPPRESS)
    return parser


def _run_bootstrap_tls() -> None:
    """Headless in-EXE TLS, ACL, and public CA certificate bootstrap."""
    root = default_project_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from backend.tls import bootstrap_local_https

    bootstrap_local_https(root, trust_store=False)


def _run_embedded_harness() -> None:
    """Frozen-build replacement for `python -m harness.api.server`."""
    root = default_project_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    private_dir = root / '.state' / 'private'
    private_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(private_dir / 'harness.log', maxBytes=2_000_000, backupCount=2, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s %(message)s'))
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.addHandler(handler)
    stream = open(private_dir / 'harness.out.log', 'a', encoding='utf-8', buffering=1)
    sys.stdout = stream
    sys.stderr = stream
    harness_root = Path(os.environ.get('HARNESS_ROOT') or (default_resource_root(root) / 'harness'))
    if not all(os.environ.get(key) for key in ('HARNESS_TOKEN', 'CREDENTIAL_KEY', 'ASSISTANT_DATA_DIR')):
        try:
            port = int(os.environ.get('LOCAL_PORT') or DEFAULT_HARNESS_PORT)
        except ValueError:
            port = DEFAULT_HARNESS_PORT
        mgr = HarnessManager(root, private_dir, harness_root=harness_root, port=port, logger=logging.getLogger('jarvis.harness'))
        env_values = mgr.ensure_harness_env()
        mgr.ensure_dashboard_link()
        built_env = mgr.build_env(env_values)
        for key, value in built_env.items():
            if not os.environ.get(key):
                os.environ[key] = value
        if mgr.harness_root is not None:
            harness_root = mgr.harness_root
    src_dir = harness_root / 'backend' / 'src'
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))
    try:
        import harness.api.server as harness_server

        harness_server.main()
    except Exception:
        logging.getLogger('jarvis.harness').exception('Embedded Harness failed')
        raise


def _run_embedded_server(args: argparse.Namespace) -> None:
    """In frozen PyInstaller builds, dispatch --serve directly to run-server.py's main()."""
    root = default_project_root()
    sys.path.insert(0, str(root))
    scripts_dir = default_resource_root(root) / 'scripts'
    if scripts_dir.is_dir():
        sys.path.insert(0, str(scripts_dir))
    import importlib.util

    server_script = default_resource_root(root) / 'scripts' / 'run-server.py'
    spec = importlib.util.spec_from_file_location('jarvis_run_server', str(server_script))
    if spec is None or spec.loader is None:
        raise RuntimeError(f'Unable to load server entry point from {server_script}')
    mod = importlib.util.module_from_spec(spec)
    argv = ['run-server.py', '--port', str(args.port), '--setup-port', str(args.setup_port)]
    if args.no_jarvis:
        argv.append('--no-jarvis')
    if args.no_assistant:
        argv.append('--no-assistant')
    old_argv = sys.argv
    try:
        sys.argv = argv
        spec.loader.exec_module(mod)
        mod.main()
    finally:
        sys.argv = old_argv


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error('Port must be between 1024 and 65535.')
    if not 1024 <= args.setup_port <= 65535 or args.setup_port == args.port:
        parser.error('Setup port must be between 1024 and 65535 and different from --port.')
    if not 1024 <= args.harness_port <= 65535:
        parser.error('Harness port must be between 1024 and 65535.')

    if args.serve:
        _run_embedded_server(args)
        return 0
    if args.bootstrap_tls:
        _run_bootstrap_tls()
        return 0
    if args.serve_harness:
        _run_embedded_harness()
        return 0

    root = default_project_root()
    logger = configure_logging(root / '.state' / 'private')
    controller = TrayController(
        root=root,
        port=args.port,
        setup_port=args.setup_port,
        harness_port=args.harness_port,
        no_jarvis=args.no_jarvis,
        no_assistant=args.no_assistant,
        logger=logger,
    )

    if controller.needs_https_setup():
        controller.bootstrap_https()

    controller.start_server()
    controller.wait_for_server(timeout=12.0)

    if not args.no_browser:
        controller.arm_local_launch_grant()
        url = controller.initial_url()
        logger.info('Opening initial dashboard URL: %s', url)
        controller._browser_opener(url)

    tray = WindowsTrayApp(controller)
    tray.run()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
