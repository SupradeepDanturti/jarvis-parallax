"""Frozen (PyInstaller) build regressions: in-EXE HTTPS bootstrap, Harness launch, and path roots."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from backend import paths, tls
from backend.main import create_app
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
    args = build_arg_parser().parse_args(['--serve-harness', '--harness-port', '19789'])
    assert args.serve_harness is True and args.harness_port == 19789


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


def test_spec_is_single_file_onefile():
    spec_text = (REPO_ROOT / 'installer' / 'jarvis-parallax.spec').read_text(encoding='utf-8')
    assert 'COLLECT(' not in spec_text
    assert 'exclude_binaries=True' not in spec_text


def test_paths_source_mode(monkeypatch):
    monkeypatch.delattr(sys, 'frozen', raising=False)
    repo = Path(paths.__file__).resolve().parents[1]
    assert paths.app_root() == repo
    assert paths.resource_root() == repo


def test_paths_frozen_mode(tmp_path, monkeypatch):
    app_dir = tmp_path / 'AetherDeckBin'
    app_dir.mkdir(parents=True)
    internal = tmp_path / '_MEI12345'
    internal.mkdir(parents=True)
    local_app_data = tmp_path / 'LocalAppData'
    custom_data = tmp_path / 'CustomData'

    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(app_dir / 'AetherDeck.exe'))
    monkeypatch.setattr(sys, '_MEIPASS', str(internal), raising=False)
    monkeypatch.delenv('AETHERDECK_DATA_DIR', raising=False)
    monkeypatch.setenv('LOCALAPPDATA', str(local_app_data))

    assert paths.app_root() == (local_app_data / 'AetherDeck').resolve()
    assert paths.resource_root() == internal

    (app_dir / '.state').mkdir()
    assert paths.app_root() == app_dir.resolve()

    monkeypatch.setenv('AETHERDECK_DATA_DIR', str(custom_data))
    assert paths.app_root() == custom_data.resolve()


def test_local_launch_grant_single_use_and_security(tmp_path):
    grant_file = tmp_path / 'launch-grant.json'
    app = create_app(pairing_code='ABCD1234', voice_dir=tmp_path / 'voice', launch_grant_path=grant_file)
    origin = {'origin': 'https://testserver'}

    grant_file.write_text(json.dumps({'expires': time.time() + 120}), encoding='utf-8')
    with TestClient(app, base_url='https://testserver', client=('127.0.0.1', 4000)) as local_client:
        auth = local_client.get('/api/auth')
        assert auth.status_code == 200
        assert auth.json()['canAutoPair'] is True

        # Missing or wrong Origin must fail with 403 and NOT consume the grant
        assert local_client.post('/api/pair/local-launch').status_code == 403
        assert local_client.post('/api/pair/local-launch', headers={'origin': 'https://evil.example'}).status_code == 403
        assert grant_file.is_file()

        # Remote IP must fail with 403 and see canAutoPair: False
        with TestClient(app, base_url='https://testserver', client=('192.168.1.99', 4001)) as remote_client:
            assert remote_client.get('/api/auth').json()['canAutoPair'] is False
            assert remote_client.post('/api/pair/local-launch', headers=origin).status_code == 403
        assert grant_file.is_file()

        # Valid local same-origin auto-pair succeeds, grants owner cookie, and deletes grant
        paired = local_client.post('/api/pair/local-launch', headers=origin)
        assert paired.status_code == 200
        assert paired.json()['device']['status'] == 'approved'
        assert paired.json()['device']['role'] == 'owner'
        assert not grant_file.exists()
        assert local_client.get('/api/setup/chatgpt').status_code == 200

        # Single-use: second call fails with 401
        assert local_client.post('/api/pair/local-launch', headers=origin).status_code == 401

        # Expired grant fails cleanly
        grant_file.write_text(json.dumps({'expires': time.time() - 5}), encoding='utf-8')
        assert local_client.get('/api/auth').json()['canAutoPair'] is False
        assert local_client.post('/api/pair/local-launch', headers=origin).status_code == 401
        assert not grant_file.exists()


def test_tray_open_dashboard_arms_launch_grant_when_unpaired(tmp_path):
    opened = []
    controller = TrayController(root=tmp_path, port=18761, bundle_harness=False, browser_opener=opened.append)
    url = controller.open_dashboard('chatgpt')
    assert url == 'https://localhost:18761/#chatgpt'
    grant_path = tmp_path / '.state' / 'private' / 'launch-grant.json'
    assert grant_path.is_file()
    data = json.loads(grant_path.read_text(encoding='utf-8'))
    assert data['expires'] > time.time()


def test_dashboard_workspace_respects_harness_port_env(tmp_path, monkeypatch):
    from backend.agent import dashboard

    dashboard.credentials(tmp_path).write_bytes(b'placeholder')
    monkeypatch.setattr(dashboard, 'dpapi', lambda b, decrypt=False: b'tok-' + b'a' * 24)
    monkeypatch.setenv('AETHERDECK_HARNESS_PORT', '19789')
    client = dashboard.workspace(tmp_path)
    assert client._options['base_url'] == 'http://127.0.0.1:19789'


def test_open_app_window_launches_chromeless_app_with_spki_pins(tmp_path):
    from scripts.tray_launcher import open_app_window

    tls_dir = tmp_path / 'tls'
    tls.ensure_tls(tls_dir, addresses=[])

    # Trusted CA: omit --ignore-certificate-errors-spki-list for a clean banner-free window
    popen_trusted = MagicMock()
    fallback = MagicMock()
    open_app_window(
        'https://localhost:18761/#chatgpt',
        profile_dir=tmp_path / 'profile',
        tls_dir=tls_dir,
        popen=popen_trusted,
        fallback=fallback,
        runtime_detector=lambda: 'C:/Edge/msedge.exe',
        ca_trusted_checker=lambda _cer: True,
    )
    fallback.assert_not_called()
    trusted_cmd = popen_trusted.call_args.args[0]
    assert popen_trusted.call_args.kwargs['shell'] is False
    assert trusted_cmd[0] == 'C:/Edge/msedge.exe'
    assert '--app=https://localhost:18761/#chatgpt' in trusted_cmd
    assert f'--user-data-dir={tmp_path / "profile"}' in trusted_cmd
    assert '--window-size=1280,820' in trusted_cmd
    assert not any(arg.startswith('--ignore-certificate-errors-spki-list=') for arg in trusted_cmd)

    # Untrusted CA: fall back to SHA-256 SPKI pins so the app still opens without SSL warnings
    popen_untrusted = MagicMock()
    open_app_window(
        'https://localhost:18761/#chatgpt',
        profile_dir=tmp_path / 'profile',
        tls_dir=tls_dir,
        popen=popen_untrusted,
        fallback=fallback,
        runtime_detector=lambda: 'C:/Edge/msedge.exe',
        ca_trusted_checker=lambda _cer: False,
    )
    untrusted_cmd = popen_untrusted.call_args.args[0]
    pin_args = [arg for arg in untrusted_cmd if arg.startswith('--ignore-certificate-errors-spki-list=')]
    assert len(pin_args) == 1
    pins = pin_args[0].split('=', 1)[1].split(',')
    assert len(pins) == 2 and all(len(p) == 44 for p in pins)


def test_open_app_window_falls_back_when_no_runtime(tmp_path):
    from scripts.tray_launcher import open_app_window

    popen = MagicMock()
    fallback = MagicMock()
    result = open_app_window(
        'https://localhost:18761/#chatgpt',
        profile_dir=tmp_path / 'profile',
        popen=popen,
        fallback=fallback,
        runtime_detector=lambda: None,
    )
    assert result is None
    popen.assert_not_called()
    fallback.assert_called_once_with('https://localhost:18761/#chatgpt')
