import base64
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.devices import DeviceStore
from backend.licensing import LicenseStore, generate_keypair, sign_license
from backend.main import create_app
from backend.onboarding import create_onboarding
from backend.setup_wizard import setup_router
from backend.tls import ensure_tls

ORIGIN = {"origin": "http://testserver"}


def test_setup_status_requires_owner_and_exposes_no_secrets(monkeypatch, tmp_path):
    ensure_tls(tmp_path / "tls", [("Wi-Fi", "192.168.1.42")])
    expected_fp = x509.load_pem_x509_certificate((tmp_path / "tls" / "ca.pem").read_bytes()).fingerprint(hashes.SHA256()).hex().upper()

    pub, priv = generate_keypair()
    monkeypatch.setenv("PARALLAX_LICENSE_PUBLIC_KEY", pub)
    app = create_app(pairing_code="ABCD1234", voice_dir=tmp_path / "voice")

    # Mount a test-scoped setup_router using tmp_path so we don't depend on workspace .state/private
    with patch("backend.setup_wizard.network_addresses", return_value=[("Wi-Fi", "192.168.1.42")]):
        with TestClient(app, client=("127.0.0.1", 50000)) as owner_client:
            # Unauthenticated rejected
            assert owner_client.get("/api/setup/status").status_code == 401

            # Pair owner
            assert owner_client.post("/api/pair", json={"code": "ABCD1234", "name": "PC"}, headers=ORIGIN).status_code == 200
            owner_cookie = owner_client.cookies.get("g16_device")

            res = owner_client.get("/api/setup/status")
            assert res.status_code == 200
            data = res.json()
            assert data["setupUrl"] == "http://192.168.1.42:18760"
            assert data["dashboardUrl"] == "https://192.168.1.42:18761"
            assert data["setupQrDataUri"].startswith("data:image/svg+xml;base64,")
            assert data["dashboardQrDataUri"].startswith("data:image/svg+xml;base64,")
            assert data["approvedDevices"] == 1
            assert data["pendingDevices"] == 0
            assert data["harnessConnected"] is False
            assert data["licenseTier"] == "free"
            assert len(data["steps"]) == 5

            # Ensure no recovery code or session cookie appears anywhere in URLs or QR SVGs
            setup_svg = base64.b64decode(data["setupQrDataUri"].split(",", 1)[1]).decode("utf-8")
            dash_svg = base64.b64decode(data["dashboardQrDataUri"].split(",", 1)[1]).decode("utf-8")
            for secret in ("ABCD1234", owner_cookie):
                assert secret not in data["setupUrl"]
                assert secret not in data["dashboardUrl"]
                assert secret not in setup_svg
                assert secret not in dash_svg

            # Remote tablet requests approval -> appears in pendingList, and cannot call /api/setup/status
            with TestClient(app, base_url="https://testserver", client=("192.168.1.99", 52000)) as tablet:
                req = tablet.post("/api/device/request", json={"name": "Redmi Pad"}, headers={"origin": "https://testserver"})
                assert req.status_code == 200
                dev_id = req.json()["device"]["id"]

                mid = owner_client.get("/api/setup/status").json()
                assert mid["pendingDevices"] == 1
                assert mid["pendingList"][0]["name"] == "Redmi Pad"

                assert owner_client.post(f"/api/devices/{dev_id}/approve", headers=ORIGIN).status_code == 200
                assert tablet.post("/api/device/activate", headers={"origin": "https://testserver"}).status_code == 200
                assert tablet.get("/api/setup/status").status_code == 403

            after = owner_client.get("/api/setup/status").json()
            assert after["approvedDevices"] == 2
            assert after["approvedTablets"] == 1
            assert after["pendingDevices"] == 0
            tablet_step = next(s for s in after["steps"] if s["id"] == "tablet")
            assert tablet_step["done"] is True

    # Test setup_router directly with our tmp_path CA and harness marker
    (tmp_path / "voice").mkdir(parents=True, exist_ok=True)
    (tmp_path / "voice" / "harness.dpapi").write_bytes(b"opaque-encrypted-blob")

    class _VoiceStub:
        directory = tmp_path / "voice"
        phase = "listening"

    class _AssistantStub:
        enabled = True

    store = LicenseStore(path=None, public_key=pub)
    store.activate(sign_license(priv, email="sir@parallax.dev", tier="pro"))
    mini = FastAPI()
    mini.include_router(
        setup_router(
            state_dir=tmp_path,
            devices=DeviceStore(":memory:"),
            voice=_VoiceStub(),
            assistant=_AssistantStub(),
            licensing=store,
            owner=lambda: {"role": "owner"},
            port_getter=lambda: 19999,
        )
    )
    with patch("backend.setup_wizard.network_addresses", return_value=[("Wi-Fi", "10.0.0.15")]):
        with TestClient(mini) as mini_client:
            payload = mini_client.get("/api/setup/status").json()
            assert payload["httpsReady"] is True
            assert payload["caFingerprint"] == expected_fp
            assert payload["dashboardUrl"] == "https://10.0.0.15:19999"
            assert payload["harnessConnected"] is True
            assert payload["voicePhase"] == "listening"
            assert payload["assistantEnabled"] is True
            assert payload["licenseTier"] == "pro"
            assert payload["isPro"] is True


def test_upgraded_onboarding_html_has_qr_os_guides_and_strict_csp(tmp_path):
    ensure_tls(tmp_path, [("Wi-Fi", "192.168.2.12")])
    with patch("backend.onboarding.network_addresses", return_value=[("Wi-Fi", "192.168.2.12")]):
        with TestClient(create_onboarding(tmp_path, 18761)) as client:
            res = client.get("/")
            assert res.status_code == 200
            assert res.headers["content-security-policy"] == "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
            html = res.text
            assert "Jarvis Parallax" in html
            assert "Android" in html and "iPadOS" in html and "Windows" in html
            assert "<svg " in html
            assert "https://192.168.2.12:18761" in html
            assert "/G16-Dashboard-CA.cer" in html
            assert "<script" not in html.lower()
