"""Tests for HarnessManager unified native launcher & DPAPI auto-linker."""
from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

from scripts import unified_launcher
from scripts.unified_launcher import HarnessManager


def _create_fake_harness(root: Path) -> Path:
    (root / 'backend' / 'src' / 'harness').mkdir(parents=True, exist_ok=True)
    (root / 'frontend' / 'dist').mkdir(parents=True, exist_ok=True)
    (root / 'frontend' / 'dist' / 'index.html').write_text('<html></html>', encoding='utf-8')
    return root


def _fake_process(pid: int = 9999) -> MagicMock:
    proc = MagicMock()
    proc.pid = pid
    state = {'alive': True}
    proc.poll.side_effect = lambda: None if state['alive'] else 0
    proc.terminate.side_effect = lambda: state.update(alive=False)
    proc.kill.side_effect = lambda: state.update(alive=False)
    proc.wait.return_value = 0
    return proc


def test_discovery_explicit_bundled_sibling_and_absent(tmp_path, monkeypatch):
    missing_fallback = tmp_path / 'no-such-harness'
    monkeypatch.setattr(unified_launcher, 'DEFAULT_FALLBACK_HARNESS_ROOT', missing_fallback)

    app_root = tmp_path / 'app'
    state_dir = tmp_path / 'state'
    app_root.mkdir()

    # Absent
    mgr_none = HarnessManager(app_root, state_dir)
    assert mgr_none.is_available() is False
    assert mgr_none.harness_root is None

    # Sibling personal-agent-harness
    sibling = _create_fake_harness(tmp_path / 'personal-agent-harness')
    mgr_sib = HarnessManager(app_root, state_dir)
    assert mgr_sib.is_available() is True
    assert mgr_sib.harness_root == sibling.resolve()

    # Bundled app_root/harness takes precedence over sibling
    bundled = _create_fake_harness(app_root / 'harness')
    mgr_bundled = HarnessManager(app_root, state_dir)
    assert mgr_bundled.harness_root == bundled.resolve()

    # Explicit takes precedence over bundled
    explicit = _create_fake_harness(tmp_path / 'custom-harness')
    mgr_exp = HarnessManager(app_root, state_dir, harness_root=explicit)
    assert mgr_exp.harness_root == explicit.resolve()


def test_ensure_harness_env_idempotent_preserves_existing_secrets(tmp_path, monkeypatch):
    monkeypatch.setattr(unified_launcher, 'DEFAULT_FALLBACK_HARNESS_ROOT', tmp_path / 'none')
    state_dir = tmp_path / 'state'
    mgr = HarnessManager(tmp_path / 'app', state_dir, port=8799)

    first = mgr.ensure_harness_env()
    assert mgr.env_path.is_file()
    assert len(first['HARNESS_TOKEN']) == 64
    assert len(first['CREDENTIAL_KEY']) == 64
    assert first['LOCAL_PORT'] == '8799'
    assert first['HARNESS_NATIVE_ACCOUNTS'] == '1'

    # Calling again must NEVER overwrite existing HARNESS_TOKEN or CREDENTIAL_KEY
    second = mgr.ensure_harness_env()
    assert second['HARNESS_TOKEN'] == first['HARNESS_TOKEN']
    assert second['CREDENTIAL_KEY'] == first['CREDENTIAL_KEY']

    # Pre-existing custom env file values preserved
    custom_dir = tmp_path / 'custom-state'
    custom_dir.mkdir()
    (custom_dir / 'harness.env').write_text(
        'HARNESS_TOKEN=existing_tok_12345678901234567890\nCREDENTIAL_KEY=existing_cred_key_abcdef\n',
        encoding='utf-8',
    )
    mgr2 = HarnessManager(tmp_path / 'app', custom_dir, port=8788)
    merged = mgr2.ensure_harness_env()
    assert merged['HARNESS_TOKEN'] == 'existing_tok_12345678901234567890'
    assert merged['CREDENTIAL_KEY'] == 'existing_cred_key_abcdef'
    assert merged['HARNESS_NATIVE_ACCOUNTS'] == '1'


def test_ensure_dashboard_link_writes_dpapi_credentials(tmp_path, monkeypatch):
    captured = {}

    def fake_dpapi(data: bytes) -> bytes:
        captured['raw'] = data
        return b'DPAPI:' + data

    monkeypatch.setattr(unified_launcher, '_protect_secret', fake_dpapi)
    state_dir = tmp_path / 'state'
    mgr = HarnessManager(tmp_path / 'app', state_dir)
    target = mgr.ensure_dashboard_link()

    assert target == state_dir / 'voice' / 'harness.dpapi'
    assert target.is_file()
    env = mgr.ensure_harness_env()
    assert captured['raw'] == env['HARNESS_TOKEN'].encode('utf-8')
    assert target.read_bytes() == b'DPAPI:' + env['HARNESS_TOKEN'].encode('utf-8')


def test_start_stop_and_graceful_absent_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(unified_launcher, 'DEFAULT_FALLBACK_HARNESS_ROOT', tmp_path / 'absent')
    monkeypatch.setattr(unified_launcher, '_protect_secret', lambda b: b'DPAPI:' + b)

    # Graceful no-op when absent
    absent_popen = MagicMock()
    absent_mgr = HarnessManager(tmp_path / 'empty-app', tmp_path / 'state1', popen=absent_popen)
    assert absent_mgr.start() is None
    absent_popen.assert_not_called()

    # Present -> launches with expected env & shell=False
    harness_root = _create_fake_harness(tmp_path / 'harness')
    proc = _fake_process(pid=777)
    popen = MagicMock(return_value=proc)
    mgr = HarnessManager(
        tmp_path / 'app',
        tmp_path / 'state2',
        harness_root=harness_root,
        port=8811,
        python_exe='C:/Py/pythonw.exe',
        popen=popen,
    )
    started = mgr.start()
    assert started is proc
    assert mgr.is_running() is True
    assert mgr.start() is proc
    assert popen.call_count == 1

    cmd = popen.call_args.args[0]
    kwargs = popen.call_args.kwargs
    assert cmd == ['C:/Py/pythonw.exe', '-m', 'harness.api.server']
    assert kwargs['shell'] is False
    assert kwargs['cwd'] == str(harness_root.resolve())
    env = kwargs['env']
    assert env['HARNESS_NATIVE_ACCOUNTS'] == '1'
    assert env['HARNESS_ROOT'] == str(harness_root.resolve())
    assert env['FRONTEND_DIST_DIR'] == str((harness_root / 'frontend' / 'dist').resolve())
    assert env['ASSISTANT_DATA_DIR'] == str((tmp_path / 'state2' / 'harness-data' / '.assistant').resolve())
    assert str((harness_root / 'backend' / 'src').resolve()) in env['PYTHONPATH']
    assert env['LOCAL_PORT'] == '8811'
    assert (tmp_path / 'state2' / 'voice' / 'harness.dpapi').is_file()

    mgr.stop()
    proc.terminate.assert_called_once()
    assert mgr.process is None
    assert mgr.is_running() is False


def test_stop_escalates_to_kill_on_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(unified_launcher, 'DEFAULT_FALLBACK_HARNESS_ROOT', tmp_path / 'absent')
    proc = MagicMock()
    proc.pid = 888
    proc.poll.return_value = None
    proc.wait.side_effect = [subprocess.TimeoutExpired(cmd='harness', timeout=0.1), 0]
    mgr = HarnessManager(tmp_path / 'app', tmp_path / 'state')
    mgr.process = proc
    mgr.stop(timeout=0.1)
    proc.terminate.assert_called_once()
    proc.kill.assert_called_once()
    assert mgr.process is None
