"""Resolve writable app and read-only resource roots for source and PyInstaller builds."""
import os
from pathlib import Path
import sys


def app_root() -> Path:
    """Writable application folder that owns .state/private."""
    if getattr(sys, 'frozen', False):
        override = os.environ.get('AETHERDECK_DATA_DIR', '').strip()
        if override:
            return Path(override).resolve()
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / '.state').is_dir():
            return exe_dir
        local_app_data = os.environ.get('LOCALAPPDATA', '').strip()
        if local_app_data:
            return (Path(local_app_data) / 'AetherDeck').resolve()
        return exe_dir
    return Path(__file__).resolve().parents[1]


def resource_root() -> Path:
    """Bundled read-only assets (frontend, config, scripts, harness)."""
    if getattr(sys, 'frozen', False):
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass and Path(meipass).exists():
            return Path(meipass)
    return app_root()
