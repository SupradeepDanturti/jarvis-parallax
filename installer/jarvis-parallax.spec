# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir specification for AetherDeck (Windows)."""
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

SPEC_DIR = Path(SPECPATH).resolve()
PROJECT_ROOT = SPEC_DIR.parent
ICON_CANDIDATE = PROJECT_ROOT / '.state' / 'private' / 'aetherdeck.ico'

datas = [
    (str(PROJECT_ROOT / 'frontend'), 'frontend'),
    (str(PROJECT_ROOT / 'config'), 'config'),
    (str(PROJECT_ROOT / 'backend' / 'agent' / 'jarvis_intro.txt'), 'backend/agent'),
    (str(PROJECT_ROOT / 'scripts' / 'setup-https.ps1'), 'scripts'),
    (str(PROJECT_ROOT / 'scripts' / 'run-server.py'), 'scripts'),
    (str(PROJECT_ROOT / 'scripts' / 'unified_launcher.py'), 'scripts'),
]

harness_env = os.environ.get('AETHERDECK_HARNESS_ROOT', '').strip()
if harness_env:
    harness_root = Path(harness_env).resolve()
    harness_src = harness_root / 'backend' / 'src'
    harness_dist = harness_root / 'frontend' / 'dist'
    if (harness_src / 'harness').is_dir() and harness_dist.is_dir():
        datas.append((str(harness_src), 'harness/backend/src'))
        datas.append((str(harness_dist), 'harness/frontend/dist'))

hiddenimports = sorted(
    set(
        [
            'uvicorn',
            'uvicorn.logging',
            'uvicorn.loops',
            'uvicorn.loops.auto',
            'uvicorn.loops.asyncio',
            'uvicorn.protocols',
            'uvicorn.protocols.http',
            'uvicorn.protocols.http.auto',
            'uvicorn.protocols.http.h11_impl',
            'uvicorn.protocols.http.httptools_impl',
            'uvicorn.protocols.websockets',
            'uvicorn.protocols.websockets.auto',
            'uvicorn.protocols.websockets.websockets_impl',
            'uvicorn.lifespan',
            'uvicorn.lifespan.on',
            'fastapi',
            'starlette',
            'pydantic',
            'backend',
            'backend.main',
            'backend.onboarding',
            'backend.tls',
            'backend.devices',
            'backend.connection_info',
            'cryptography',
            'cryptography.x509',
            'cryptography.hazmat.primitives.asymmetric.rsa',
            'cryptography.hazmat.primitives.asymmetric.ed25519',
            'psutil',
            'PIL',
            'PIL.Image',
            'PIL.ImageDraw',
            'PIL.IcoImagePlugin',
            'personal_harness_client',
            'scripts.unified_launcher',
            'tzdata',
        ]
        + collect_submodules('backend')
    )
)

a = Analysis(
    [str(PROJECT_ROOT / 'scripts' / 'tray_launcher.py')],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'pytest', 'unittest'],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='AetherDeck',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_CANDIDATE) if ICON_CANDIDATE.is_file() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='AetherDeck',
)
