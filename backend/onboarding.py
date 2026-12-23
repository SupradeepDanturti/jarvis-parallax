"""Public certificate download only. No credentials, telemetry, or controls."""
import html
import math
import threading
import time
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from .connection_info import network_addresses
from .qrcode_svg import qr_svg


def _format_fingerprint(hex_fp: str) -> str:
    return ":".join(hex_fp[i:i + 2] for i in range(0, len(hex_fp), 2))

CLOSED_MESSAGE = 'Pairing window closed. Open a 10-minute window from AetherDeck on your PC.'


class PairingWindow:
    """Thread-safe on-demand window controlling certificate setup availability."""

    def __init__(self, wall=time.time, monotonic=time.monotonic):
        self.wall = wall
        self.monotonic = monotonic
        self._lock = threading.RLock()
        self._expires_wall: float | None = None
        self._expires_mono: float | None = None

    def _clear_if_expired(self):
        if self._expires_mono is not None and self.monotonic() >= self._expires_mono:
            self._expires_wall = None
            self._expires_mono = None

    def open(self, minutes: int = 10) -> dict:
        clamped = max(1, min(15, int(minutes)))
        with self._lock:
            self._expires_mono = self.monotonic() + clamped * 60.0
            self._expires_wall = self.wall() + clamped * 60.0
            return self.status()

    def close(self) -> dict:
        with self._lock:
            self._expires_wall = None
            self._expires_mono = None
            return {'open': False, 'expiresAt': None, 'remainingSeconds': 0}

    def is_open(self) -> bool:
        with self._lock:
            self._clear_if_expired()
            return self._expires_mono is not None

    def status(self) -> dict:
        with self._lock:
            self._clear_if_expired()
            if self._expires_mono is None:
                return {'open': False, 'expiresAt': None, 'remainingSeconds': 0}
            remaining = max(0, int(math.ceil(self._expires_mono - self.monotonic())))
            return {
                'open': True,
                'expiresAt': self._expires_wall,
                'remainingSeconds': remaining,
            }


def create_onboarding(tls_directory, dashboard_port, window: PairingWindow | None = None):
    directory = Path(tls_directory)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def require_window():
        if window is not None and not window.is_open():
            raise HTTPException(403, CLOSED_MESSAGE)

    @app.middleware('http')
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
        return response

    @app.get('/', response_class=HTMLResponse)
    def index():
        require_window()
        certificate = x509.load_pem_x509_certificate((directory / 'ca.pem').read_bytes())
        fingerprint = certificate.fingerprint(hashes.SHA256()).hex().upper()
        fingerprint_pretty = _format_fingerprint(fingerprint)
        addresses = network_addresses()
        ip = addresses[0][1] if addresses else 'localhost'
        raw_url = f'https://{ip}:{dashboard_port}'
        url = html.escape(raw_url, quote=True)
        dashboard_qr = qr_svg(raw_url, quiet_zone=4, module_size=5)
        return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AetherDeck · Tablet Setup</title>
<style>
:root{{--bg:#080b11;--card:#11161f;--border:#232b36;--text:#eef2f7;--muted:#93a0b2;--accent:#bbf780;--warn:#ffc083}}
*{{box-sizing:border-box}}
body{{margin:0;background:radial-gradient(circle at 20% 0%,#141d18 0%,var(--bg) 52%);color:var(--text);font:15px/1.65 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;padding:28px 18px 48px}}
main{{max-width:720px;margin:0 auto}}
.kicker{{font-size:11px;letter-spacing:2.4px;text-transform:uppercase;color:var(--accent);font-weight:600}}
h1{{font-size:32px;letter-spacing:-.8px;margin:8px 0 8px;line-height:1.15}}
.lead{{color:var(--muted);margin:0 0 24px}}
.card{{background:var(--card);border:1px solid var(--border);border-radius:14px;padding:20px;margin:16px 0}}
.card h2{{font-size:16px;margin:0 0 10px;letter-spacing:-.2px}}
.cta{{display:block;padding:15px 18px;border-radius:10px;background:var(--accent);color:#0f1708;font-weight:700;text-align:center;text-decoration:none;margin:14px 0 6px}}
.cta-secondary{{display:block;padding:13px 16px;border-radius:10px;border:1px solid #bbf78055;color:var(--accent);font-weight:600;text-align:center;text-decoration:none;margin:12px 0 0;word-break:break-all}}
.os-grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(195px,1fr));gap:12px;margin-top:12px}}
.os-box{{background:#0b0f16;border:1px solid var(--border);border-radius:10px;padding:14px}}
.os-box h3{{font-size:13px;margin:0 0 8px;color:var(--accent);letter-spacing:.3px}}
.os-box ol{{margin:0;padding-left:18px;font-size:13px;color:#cfd7e3}}
.os-box li{{margin:6px 0}}
.fp-box{{background:#090d13;border:1px solid #bbf78044;border-radius:10px;padding:14px;margin-top:10px}}
.fp-label{{font-size:11px;letter-spacing:1.4px;text-transform:uppercase;color:var(--muted);display:block;margin-bottom:6px}}
code{{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px;color:var(--accent);overflow-wrap:anywhere;display:block}}
.qr-wrap{{display:flex;flex-wrap:wrap;gap:20px;align-items:center}}
.qr-frame{{background:#ffffff;padding:10px;border-radius:12px;display:inline-flex;flex-shrink:0}}
.qr-frame svg{{display:block;width:168px;height:168px}}
.qr-meta{{flex:1;min-width:220px}}
.warn{{font-size:13px;color:var(--warn);margin:12px 0 0}}
.foot{{font-size:12px;color:var(--muted);margin-top:20px}}
a{{color:var(--accent)}}
</style>
</head>
<body>
<main>
  <span class="kicker">AETHERDECK · TABLET SETUP</span>
  <h1>Pair your tablet in 60 seconds.</h1>
  <p class="lead">One local CA certificate install. One PC approval. Then encrypted HTTPS on your Wi-Fi.</p>

  <section class="card">
    <h2>1. Install the Local CA Certificate</h2>
    <p>Download the public CA certificate below (or transfer <strong>G16 Dashboard CA.cer</strong> from your PC over USB to avoid relying on HTTP).</p>
    <a class="cta" href="/G16-Dashboard-CA.cer">Download G16 Dashboard CA.cer</a>
    <div class="os-grid">
      <div class="os-box">
        <h3>Android / Redmi</h3>
        <ol>
          <li>Open <strong>Settings</strong> and search for <strong>CA certificate</strong>.</li>
          <li>Choose <strong>Install anyway</strong>, then pick <code>G16 Dashboard CA.cer</code>.</li>
          <li>Verify the SHA-256 fingerprint below matches your PC.</li>
        </ol>
      </div>
      <div class="os-box">
        <h3>iPadOS / iOS</h3>
        <ol>
          <li>Tap Download in Safari and allow the configuration profile.</li>
          <li>Open <strong>Settings → Profile Downloaded</strong> and install it.</li>
          <li>Go to <strong>General → About → Certificate Trust Settings</strong> and enable full trust.</li>
        </ol>
      </div>
      <div class="os-box">
        <h3>Windows</h3>
        <ol>
          <li>Open <code>G16 Dashboard CA.cer</code> and select <strong>Install Certificate</strong>.</li>
          <li>Choose <strong>Current User → Trusted Root Certification Authorities</strong>.</li>
          <li>Confirm the fingerprint matches before clicking Yes.</li>
        </ol>
      </div>
    </div>
  </section>

  <section class="card">
    <h2>2. Verify Certificate SHA-256 Fingerprint</h2>
    <p>Always compare the installed certificate&rsquo;s SHA-256 fingerprint with the trusted connection file or Setup &amp; Pro screen on your PC. Never bypass browser certificate warnings.</p>
    <div class="fp-box">
      <span class="fp-label">Expected Local CA SHA-256</span>
      <code>{fingerprint_pretty}</code>
      <span class="fp-label">Compact Hex</span>
      <code>{fingerprint}</code>
    </div>
    <p class="warn">Tip: Copying <code>G16 Dashboard CA.cer</code> via USB avoids relying on this HTTP setup page.</p>
  </section>

  <section class="card">
    <h2>3. Open AetherDeck over HTTPS</h2>
    <div class="qr-wrap">
      <div class="qr-frame">{dashboard_qr}</div>
      <div class="qr-meta">
        <p>After trusting the CA certificate, scan this QR code or tap the link below to open your encrypted dashboard and request approval.</p>
        <p>On your PC, open <strong>Setup &amp; Pro</strong> or <strong>Device access</strong> and match the 8-character device fingerprint before approving.</p>
        <a class="cta-secondary" href="{url}">{url}</a>
      </div>
    </div>
  </section>

  <p class="foot">This setup page serves only the public CA certificate. It contains no login, recovery code, telemetry, or Windows controls.</p>
</main>
</body>
</html>'''

    @app.get('/G16-Dashboard-CA.cer')
    def certificate():
        require_window()
        return FileResponse(directory / 'G16 Dashboard CA.cer',
                            media_type='application/x-x509-ca-cert', filename='G16 Dashboard CA.cer')

    return app
