import subprocess
import sys
from unittest.mock import Mock


def test_disabled_dashboard_never_imports_the_optional_agents_sdk():
    subprocess.run([sys.executable, '-c',
        "import sys; import backend.main; assert 'agents' not in sys.modules; "
        "assert 'backend.agent.voice_agent' not in sys.modules"], check=True)


def test_late_parent_result_cannot_be_misattributed_to_the_next_tool():
    import threading
    from backend.voice_worker import request_tool_action
    pipe, control = Mock(), Mock()
    messages = []
    def sent(event):
        messages.extend([{'type': 'result', 'id': 'old-request', 'result': {'ok': True, 'message': 'Old result'}},
                         {'type': 'alerts', 'enabled': False},
                         {'type': 'result', 'id': event['id'], 'result': {'ok': True, 'message': 'New result'}}])
    pipe.send.side_effect = sent
    pipe.poll.side_effect = lambda *args: bool(messages)
    pipe.recv.side_effect = lambda: messages.pop(0)
    assert request_tool_action(pipe, threading.Event(), 'show_screen', {'screen': 'games'},
                               lambda: True, control)['message'] == 'New result'
    assert control.call_count == 2
