"""Frozen (PyInstaller) build regressions: in-EXE HTTPS bootstrap, Harness launch, and path roots."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend import paths, tls
from scripts import unified_launcher
from scripts.tray_launcher import TrayController, build_arg_parser
from scripts.unified_launcher import HarnessManager

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_frozen_bootstrap_runs_in_process_without_setup_script(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    runner = MagicMock()
    bootstrapper = MagicMock(return_value={'rotated': True, 'acl_ok': True, 'trusted': False})
    exe = str(tmp_path / 'AetherDeck.exe')
    controller = TrayController(
        root=tmp_path,
        runner=runner,
        https_bootstrapper=bootstrapper,
        bundle_harness=False,
        python_executable=exe,
    )
    result = controller.bootstrap_https()
    assert result['rotated'] is True
    bootstrapper.assert_called_once_with(tmp_path.resolve(), trust_store=True, logger=controller.logger)
    runner.assert_not_called()


def test_bootstrap_local_https_respects_skip_trust_and_trust_flag(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(tls, 'protect_private_directory', lambda p, logger=None: calls.append(('acl', p)) or True)
    monkeypatch.setattr(tls, 'ensure_tls', lambda p: calls.append(('tls', p)) or True)
    monkeypatch.setattr(tls, 'export_public_certificate', lambda p, logger=None: calls.append(('export', p)))
    monkeypatch.setattr(tls, 'trust_ca_certificate', lambda p, logger=None: calls.append(('trust', p)) or True)

    monkeypatch.delenv('AETHERDECK_SKIP_CA_TRUST', raising=False)
    res_no_trust = tls.bootstrap_local_https(tmp_path, trust_store=False)
    assert res_no_trust['trusted'] is False
    assert [name for name, _ in calls] == ['acl', 'tls', 'export']

    calls.clear()
    monkeypatch.setenv('AETHERDECK_SKIP_CA_TRUST', '1')
    res_env_skip = tls.bootstrap_local_https(tmp_path, trust_store=True)
    assert res_env_skip['trusted'] is False
    assert [name for name, _ in calls] == ['acl', 'tls', 'export']

    calls.clear()
    monkeypatch.delenv('AETHERDECK_SKIP_CA_TRUST', raising=False)
    res_trust = tls.bootstrap_local_https(tmp_path, trust_store=True)
    assert res_trust['trusted'] is True
    assert [name for name, _ in calls] == ['acl', 'tls', 'export', 'trust']


def test_bootstrap_failure_logs_and_reraises(tmp_path):
    logger = MagicMock()
    bootstrapper = MagicMock(side_effect=RuntimeError('cert failure'))
    controller = TrayController(root=tmp_path, https_bootstrapper=bootstrapper, bundle_harness=False, logger=logger)
    with pytest.raises(RuntimeError, match='cert failure'):
        controller.bootstrap_https()
    assert logger.exception.called


def test_parser_accepts_hidden_frozen_flags():
    args = build_arg_parser().parse_args(['--bootstrap-tls'])
    assert args.bootstrap_tls is True and args.serve_harness is False
    args = build_arg_parser().parse_args(['--serve-harness'])
    assert args.serve_harness is True


def test_harness_command_and_meipass_discovery(tmp_path, monkeypatch):
    monkeypatch.setattr(unified_launcher, 'DEFAULT_FALLBACK_HARNESS_ROOT', tmp_path / 'absent')
    app_dir = tmp_path / 'AetherDeck'
    internal = app_dir / '_internal'
    bundled_harness = internal / 'harness'
    (bundled_harness / 'backend' / 'src' / 'harness').mkdir(parents=True, exist_ok=True)
    (bundled_harness / 'frontend' / 'dist').mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(app_dir / 'AetherDeck.exe'))
    monkeypatch.setattr(sys, '_MEIPASS', str(internal), raising=False)

    mgr = HarnessManager(app_dir, app_dir / '.state' / 'private', python_exe=str(app_dir / 'AetherDeck.exe'))
    assert mgr.harness_root == bundled_harness.resolve()
    assert mgr.build_command() == [str(app_dir / 'AetherDeck.exe'), '--serve-harness']
    env = mgr.build_env({'HARNESS_TOKEN': 't', 'CREDENTIAL_KEY': 'k'})
    assert env['ASSISTANT_DATA_DIR'] == str((app_dir / '.state' / 'private' / 'harness-data' / '.assistant').resolve())

    monkeypatch.delattr(sys, 'frozen', raising=False)
    assert mgr.build_command() == [str(app_dir / 'AetherDeck.exe'), '-m', 'harness.api.server']


def test_spec_does_not_bundle_setup_ps1():
    spec_text = (REPO_ROOT / 'installer' / 'jarvis-parallax.spec').read_text(encoding='utf-8')
    assert 'setup-https.ps1' not in spec_text


def test_paths_source_mode(monkeypatch):
    monkeypatch.delattr(sys, 'frozen', raising=False)
    repo = Path(paths.__file__).resolve().parents[1]
    assert paths.app_root() == repo
    assert paths.resource_root() == repo


def test_paths_frozen_mode(tmp_path, monkeypatch):
    app_dir = tmp_path / 'AetherDeck'
    internal = app_dir / '_internal'
    internal.mkdir(parents=True)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(app_dir / 'AetherDeck.exe'))
    monkeypatch.setattr(sys, '_MEIPASS', str(internal), raising=False)
    assert paths.app_root() == app_dir.resolve()
    assert paths.resource_root() == internal
