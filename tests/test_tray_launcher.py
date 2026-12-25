"""Unit tests for the Windows tray launcher and launch-site screenshot integrity."""
from __future__ import annotations

import re
import sqlite3
import subprocess
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from scripts.tray_launcher import TrayController, build_arg_parser


REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_fake_process(pid: int = 43210, alive: bool = True) -> MagicMock:
    proc = MagicMock()
    proc.pid = pid
    state = {'alive': alive}
    proc.poll.side_effect = lambda: None if state['alive'] else 0

    def _terminate():
        state['alive'] = False

    def _kill():
        state['alive'] = False

    proc.terminate.side_effect = _terminate
    proc.kill.side_effect = _kill
    proc.wait.return_value = 0
    return proc


def test_needs_https_setup_tracks_ca_pem(tmp_path):
    controller = TrayController(root=tmp_path)
    assert controller.needs_https_setup() is True

    ca_pem = tmp_path / '.state' / 'private' / 'tls' / 'ca.pem'
    ca_pem.parent.mkdir(parents=True, exist_ok=True)
    ca_pem.write_text('-----BEGIN CERTIFICATE-----\nTEST\n-----END CERTIFICATE-----\n', encoding='utf-8')
    assert controller.needs_https_setup() is False


def test_bootstrap_https_runs_in_process_without_powershell(tmp_path):
    runner = MagicMock()
    bootstrapper = MagicMock(return_value={'rotated': True, 'acl_ok': True, 'trusted': True})
    controller = TrayController(root=tmp_path, runner=runner, https_bootstrapper=bootstrapper)
    result = controller.bootstrap_https()

    assert result == {'rotated': True, 'acl_ok': True, 'trusted': True}
    bootstrapper.assert_called_once_with(tmp_path.resolve(), trust_store=True, logger=controller.logger)
    runner.assert_not_called()


def test_bootstrap_https_logs_and_reraises_on_failure(tmp_path):
    logger = MagicMock()
    bootstrapper = MagicMock(side_effect=RuntimeError('tls boom'))
    controller = TrayController(root=tmp_path, https_bootstrapper=bootstrapper, logger=logger)
    with pytest.raises(RuntimeError, match='tls boom'):
        controller.bootstrap_https()
    assert logger.exception.called


def test_server_start_stop_restart_respects_flags(tmp_path):
    run_script = tmp_path / 'scripts' / 'run-server.py'
    run_script.parent.mkdir(parents=True, exist_ok=True)
    run_script.write_text('# stub\n', encoding='utf-8')

    proc1 = _make_fake_process(pid=1001)
    proc2 = _make_fake_process(pid=1002)
    popen = MagicMock(side_effect=[proc1, proc2])

    controller = TrayController(
        root=tmp_path,
        port=19001,
        setup_port=19000,
        no_jarvis=True,
        no_assistant=True,
        bundle_harness=False,
        python_executable='C:/Python/pythonw.exe',
        popen=popen,
    )

    started = controller.start_server()
    assert started is proc1
    assert controller.is_server_running() is True

    # Calling start_server again while running must not spawn a duplicate process.
    assert controller.start_server() is proc1
    assert popen.call_count == 1

    cmd = popen.call_args.args[0]
    kwargs = popen.call_args.kwargs
    assert cmd == [
        'C:/Python/pythonw.exe',
        str(run_script.resolve()),
        '--port',
        '19001',
        '--setup-port',
        '19000',
        '--no-jarvis',
        '--no-assistant',
    ]
    assert kwargs['shell'] is False
    assert kwargs['cwd'] == str(tmp_path.resolve())

    restarted = controller.restart_server()
    assert proc1.terminate.called
    assert restarted is proc2
    assert popen.call_count == 2

    controller.stop_server()
    assert proc2.terminate.called
    assert controller.process is None
    assert controller.is_server_running() is False


def test_stop_server_escalates_to_kill_on_timeout(tmp_path):
    proc = MagicMock()
    proc.pid = 5555
    proc.poll.return_value = None
    proc.wait.side_effect = [subprocess.TimeoutExpired(cmd='run-server', timeout=0.1), 0]

    controller = TrayController(root=tmp_path, popen=MagicMock(return_value=proc))
    controller.process = proc
    controller.stop_server(timeout=0.1)

    proc.terminate.assert_called_once()
    proc.kill.assert_called_once()
    assert controller.process is None


def test_dashboard_url_and_first_launch_setup_detection(tmp_path):
    controller = TrayController(root=tmp_path, port=18765, bundle_harness=False)
    assert controller.dashboard_url() == 'https://localhost:18765'
    assert controller.dashboard_url('') == 'https://localhost:18765'
    assert controller.dashboard_url('setup') == 'https://localhost:18765/#setup'
    assert controller.dashboard_url('chatgpt') == 'https://localhost:18765/#chatgpt'
    assert controller.dashboard_url('#devices') == 'https://localhost:18765/#devices'

    # No Harness bundled/linked and no devices -> opens #setup
    assert controller.has_approved_devices() is False
    assert controller.initial_url() == 'https://localhost:18765/#setup'

    # Harness bundled/linked and no approved devices -> opens #chatgpt
    fake_harness = tmp_path / 'harness'
    (fake_harness / 'backend' / 'src' / 'harness').mkdir(parents=True, exist_ok=True)
    controller_with_harness = TrayController(root=tmp_path, port=18765, bundle_harness=True, harness_root=fake_harness)
    assert controller_with_harness.initial_url() == 'https://localhost:18765/#chatgpt'

    # Create devices.sqlite3 with an active approved device -> opens base URL
    db_path = tmp_path / '.state' / 'private' / 'devices.sqlite3'
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    with conn:
        conn.execute(
            '''CREATE TABLE devices (
                id TEXT PRIMARY KEY, credential_hash TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL, address TEXT NOT NULL, role TEXT NOT NULL,
                status TEXT NOT NULL, created REAL NOT NULL,
                expires REAL NOT NULL, last_seen REAL NOT NULL)'''
        )
        now = time.time()
        conn.execute(
            'INSERT INTO devices VALUES (?,?,?,?,?,?,?,?,?)',
            ('dev1', 'hash1', 'Redmi Pad Pro', '192.168.1.50', 'device', 'approved', now, now + 86400, now),
        )
    conn.close()

    assert controller.has_approved_devices() is True
    assert controller.initial_url() == 'https://localhost:18765'
    assert controller_with_harness.initial_url() == 'https://localhost:18765'


def test_menu_items_and_actions(tmp_path):
    opened_urls = []
    opened_folders = []
    proc1 = _make_fake_process(pid=1)
    proc2 = _make_fake_process(pid=2)
    popen = MagicMock(side_effect=[proc1, proc2])
    harness_mgr = MagicMock()
    harness_mgr.is_available.return_value = True

    controller = TrayController(
        root=tmp_path,
        port=18761,
        popen=popen,
        browser_opener=opened_urls.append,
        folder_opener=opened_folders.append,
        harness_manager=harness_mgr,
    )

    items = controller.menu_items()
    non_sep = [item for item in items if item['action'] != 'separator']
    labels = [item['label'] for item in non_sep]
    assert labels == [
        'Open AetherDeck',
        'Sign in with ChatGPT',
        'Pair a Tablet / QR Setup',
        'Device Access',
        'Restart Server',
        'Open Logs Folder',
        'Quit',
    ]

    by_key = {item['key']: item for item in non_sep}
    assert by_key['open_home']['section'] == ''
    assert by_key['chatgpt_signin']['section'] == 'chatgpt'
    assert by_key['pair_tablet']['section'] == 'setup'
    assert by_key['device_access']['section'] == 'devices'

    controller.execute_menu_action(by_key['open_home']['id'])
    controller.execute_menu_action(by_key['chatgpt_signin']['id'])
    controller.execute_menu_action(by_key['pair_tablet']['id'])
    controller.execute_menu_action(by_key['device_access']['id'])
    assert opened_urls == [
        'https://localhost:18761',
        'https://localhost:18761/#chatgpt',
        'https://localhost:18761/#setup',
        'https://localhost:18761/#devices',
    ]

    controller.execute_menu_action(by_key['open_logs']['id'])
    assert opened_folders == [str((tmp_path / '.state' / 'private').resolve())]

    controller.start_server()
    assert harness_mgr.start.called
    controller.execute_menu_action(by_key['restart_server']['id'])
    assert controller.process is proc2
    assert harness_mgr.stop.called

    action = controller.execute_menu_action(by_key['quit']['id'])
    assert action == 'quit'
    assert controller.process is None


def test_ensure_icon_generates_valid_ico(tmp_path):
    controller = TrayController(root=tmp_path)
    icon_path = controller.ensure_icon()
    assert icon_path is not None
    assert icon_path.name == 'aetherdeck.ico'
    assert icon_path.is_file()
    header = icon_path.read_bytes()[:4]
    # Standard Windows ICO header: reserved=0x0000, type=0x0001
    assert header == b'\x00\x00\x01\x00'


def test_cli_arg_parser_defaults_and_flags():
    parser = build_arg_parser()
    defaults = parser.parse_args([])
    assert defaults.port == 18761
    assert defaults.setup_port == 18760
    assert defaults.no_jarvis is False
    assert defaults.no_assistant is False
    assert defaults.no_browser is False

    custom = parser.parse_args(['--port', '18800', '--setup-port', '18799', '--no-jarvis', '--no-assistant', '--no-browser'])
    assert custom.port == 18800
    assert custom.setup_port == 18799
    assert custom.no_jarvis is True
    assert custom.no_assistant is True
    assert custom.no_browser is True


def test_launch_site_screenshots_all_exist():
    launch_dir = REPO_ROOT / 'docs' / 'launch-site'
    html_text = (launch_dir / 'index.html').read_text(encoding='utf-8')
    js_text = (launch_dir / 'app.js').read_text(encoding='utf-8')

    pattern = re.compile(r'\.\./screenshots/[A-Za-z0-9._-]+')
    html_refs = set(pattern.findall(html_text))
    js_refs = set(pattern.findall(js_text))
    all_refs = html_refs | js_refs

    assert len(html_refs) >= 4, 'Expected verified screenshot references in docs/launch-site/index.html'
    assert len(js_refs) >= 8, 'Expected verified gallery screenshot references in docs/launch-site/app.js'

    missing = []
    for rel_ref in sorted(all_refs):
        resolved = (launch_dir / rel_ref).resolve()
        if not resolved.is_file():
            missing.append(f'{rel_ref} -> {resolved}')
    assert not missing, f'Missing launch-site screenshots: {missing}'
