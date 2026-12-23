# Shared Jarvis workspace

Use Python 3.14, Git and the normal Jarvis HTTPS setup. From the Jarvis checkout, install the pinned package with the other dependencies.

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m backend.agent.dashboard D:\projects\personal-agent-harness\.docker.env
```

Start the [matching harness server](https://github.com/SupradeepDanturti/personal-agent-harness#quick-start-with-make) on 127.0.0.1 port 8788 before the second command. Substitute the actual path of the environment file on this PC. The command checks the connection and saves only a Windows-encrypted token in private state. Repeat it after token rotation. Restart Jarvis with its usual restart script after installing the backend.

Open More → Chat with Jarvis. The embedded workspace includes the model picker, queue, workflows, approvals, memory and artifacts. Every approved device has the same workspace access, including connected services. Only approve trusted devices. Revocation blocks subsequent requests. The PC must remain unlocked and Personal assistant enabled. Manual browser takeover remains local to the harness.

Switching dashboard screens or browser tabs keeps the current workspace, draft and open artifact in place. Jarvis checks access before showing the workspace again and discards it on lock, assistant disablement or loss of device approval. A full browser refresh still opens a new workspace frame.

Voice uses the same main conversation. The optional microphone stack still requires a transcription key. Wake detection, speech playback, the saved introduction and explicit Rest requests stay local. Earlier dashboard memory, Sheets settings and files remain separate. Review workspace access before sharing a tablet. A submitted workflow can continue in the harness after the dashboard disconnects.

Try asking “How much RAM am I using?”, “Show the games screen”, “Open Steam” or “Turn down the volume”. A turn can change screens once and perform one physical control. Tools are only available to the initiating Jarvis chat or voice turn. Each request has its own reply, even when queued. Background jobs cannot control the PC through this connection.
