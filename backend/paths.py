"""Resolve writable app and read-only resource roots for source and PyInstaller builds."""
from pathlib import Path
import sys


def app_root() -> Path:
    """Writable application folder that owns .state/private."""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def resource_root() -> Path:
    """Bundled read-only assets (frontend, config, scripts, harness)."""
    if getattr(sys, 'frozen', False):
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass and Path(meipass).exists():
            return Path(meipass)
    return app_root()
