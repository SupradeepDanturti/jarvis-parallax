import base64
import importlib.util
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi.testclient import TestClient
import pytest

from backend.licensing import (
    DEFAULT_PUBLIC_KEY,
    LicenseStore,
    generate_keypair,
    sign_license,
    verify_license,
)
from backend.main import create_app

ORIGIN = {"origin": "http://testserver"}


def _load_cli_module():
    script = Path(__file__).resolve().parents[1] / "scripts" / "generate-license-key.py"
    spec = importlib.util.spec_from_file_location("generate_license_key_cli", script)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_default_public_key_is_valid_ed25519_key():
    pad = "=" * (-len(DEFAULT_PUBLIC_KEY) % 4)
    raw = base64.urlsafe_b64decode(DEFAULT_PUBLIC_KEY + pad)
    assert len(raw) == 32
    pub = Ed25519PublicKey.from_public_bytes(raw)
    assert pub is not None


def test_sign_and_verify_ed25519_round_trip():
    pub, priv = generate_keypair()
    key = sign_license(priv, email="alex@example.com", tier="pro", license_id="AD-TEST-0001", seats=2)
    assert key.startswith("ADPRO1.")
    payload = verify_license(key, public_key_b64=pub)
    assert payload["product"] == "aetherdeck"
    assert payload["tier"] == "pro"
    assert payload["email"] == "alex@example.com"
    assert payload["licenseId"] == "AD-TEST-0001"
    assert payload["seats"] == 2
    assert payload["issuedAt"]

    # Whitespace/newlines pasted from email should still verify cleanly
    assert verify_license(f"  {key[:20]}\n{key[20:]}  ", public_key_b64=pub) == payload

    # Backward compatibility: legacy JPPRO1 / jarvis-parallax keys verify cleanly
    legacy_key = sign_license(
        priv,
        email="legacy@example.com",
        tier="lifetime",
        license_id="JP-LEGACY-0001",
        seats=1,
        product="jarvis-parallax",
    )
    assert legacy_key.startswith("JPPRO1.")
    legacy_payload = verify_license(legacy_key, public_key_b64=pub)
    assert legacy_payload["product"] == "jarvis-parallax"
    assert legacy_payload["tier"] == "lifetime"
    assert legacy_payload["email"] == "legacy@example.com"
    assert legacy_payload["licenseId"] == "JP-LEGACY-0001"


def test_verify_rejects_tampered_or_wrong_key():
    pub, priv = generate_keypair()
    other_pub, _ = generate_keypair()
    key = sign_license(priv, email="buyer@example.com", tier="lifetime")
    prefix, payload_b64, sig_b64 = key.split(".")

    # Wrong verifying key
    with pytest.raises(ValueError):
        verify_license(key, public_key_b64=other_pub)

    # Tampered payload
    flipped = ("A" if payload_b64[0] != "A" else "B") + payload_b64[1:]
    with pytest.raises(ValueError):
        verify_license(f"{prefix}.{flipped}.{sig_b64}", public_key_b64=pub)

    # Tampered signature
    bad_sig = ("A" if sig_b64[0] != "A" else "B") + sig_b64[1:]
    with pytest.raises(ValueError):
        verify_license(f"{prefix}.{payload_b64}.{bad_sig}", public_key_b64=pub)

    # Wrong prefix
    with pytest.raises(ValueError):
        verify_license(f"JPPRO2.{payload_b64}.{sig_b64}", public_key_b64=pub)

    # Garbage input
    for bad in ("", "not-a-key", "ADPRO1.onlytwo", "ADPRO1.abc.def.ghi", "JPPRO1.onlytwo"):
        with pytest.raises(ValueError):
            verify_license(bad, public_key_b64=pub)


def test_license_store_persistence_and_masking(tmp_path):
    pub, priv = generate_keypair()
    key = sign_license(priv, email="commander@stark.dev", tier="pro", license_id="JP-1234567890")
    license_file = tmp_path / "license.json"

    store = LicenseStore(path=license_file, public_key=pub)
    initial = store.status()
    assert initial["product"] == "aetherdeck"
    assert initial["displayName"] == "AetherDeck Free"
    assert initial["isPro"] is False
    assert initial["activeTier"] == "free"
    assert initial["entitlements"]["maxShortcuts"] == 8

    activated = store.activate(key)
    assert activated["displayName"] == "AetherDeck Pro"
    assert activated["isPro"] is True
    assert activated["activeTier"] == "pro"
    assert activated["entitlements"]["maxShortcuts"] == 25
    assert activated["email"] != "commander@stark.dev"
    assert activated["email"].endswith("@stark.dev")
    assert key not in json.dumps(activated)
    assert license_file.exists()

    # Reload from disk
    reloaded = LicenseStore(path=license_file, public_key=pub)
    assert reloaded.status()["isPro"] is True
    assert reloaded.status()["activeTier"] == "pro"

    # Deactivate removes stored file
    deactivated = reloaded.deactivate()
    assert deactivated["isPro"] is False
    assert not license_file.exists()


def test_license_api_authorization_and_lifecycle(monkeypatch):
    pub, priv = generate_keypair()
    # Legacy JPPRO1 key also activates cleanly via Store & API
    legacy_key = sign_license(priv, email="legacy@example.com", tier="pro", product="jarvis-parallax")
    monkeypatch.setenv("AETHERDECK_LICENSE_PUBLIC_KEY", pub)
    valid_key = sign_license(priv, email="owner@example.com", tier="pro", license_id="AD-API-9999")

    app = create_app(pairing_code="ABCD1234")
    with TestClient(app, client=("127.0.0.1", 50000)) as owner_client:
        # Unauthenticated rejected
        assert owner_client.get("/api/license").status_code == 401
        assert owner_client.post("/api/license/activate", json={"key": valid_key}, headers=ORIGIN).status_code == 401

        # Pair owner
        assert owner_client.post("/api/pair", json={"code": "ABCD1234", "name": "PC"}, headers=ORIGIN).status_code == 200

        # Initial free status
        status = owner_client.get("/api/license")
        assert status.status_code == 200
        assert status.json()["isPro"] is False
        assert status.json()["activeTier"] == "free"

        # Origin check enforced
        assert owner_client.post("/api/license/activate", json={"key": valid_key}).status_code == 403
        # Extra fields forbidden
        assert owner_client.post("/api/license/activate", json={"key": valid_key, "extra": 1}, headers=ORIGIN).status_code == 422
        # Invalid key -> 400
        assert owner_client.post("/api/license/activate", json={"key": "ADPRO1.invalidpayload.invalidsignature"}, headers=ORIGIN).status_code == 400

        # Valid legacy JPPRO1 activation
        leg_res = owner_client.post("/api/license/activate", json={"key": legacy_key}, headers=ORIGIN)
        assert leg_res.status_code == 200
        assert leg_res.json()["isPro"] is True
        assert leg_res.json()["displayName"] == "AetherDeck Pro"

        # Valid ADPRO1 activation
        res = owner_client.post("/api/license/activate", json={"key": valid_key}, headers=ORIGIN)
        assert res.status_code == 200
        body = res.json()
        assert body["isPro"] is True
        assert body["activeTier"] == "pro"
        assert valid_key not in res.text

        # Non-owner approved tablet can read /api/license, cannot activate or deactivate
        with TestClient(app, base_url="https://testserver", client=("192.168.1.50", 51000)) as tablet:
            req = tablet.post("/api/device/request", json={"name": "Redmi"}, headers={"origin": "https://testserver"})
            assert req.status_code == 200
            dev_id = req.json()["device"]["id"]
            assert owner_client.post(f"/api/devices/{dev_id}/approve", headers=ORIGIN).status_code == 200
            assert tablet.post("/api/device/activate", headers={"origin": "https://testserver"}).status_code == 200

            t_status = tablet.get("/api/license")
            assert t_status.status_code == 200
            assert t_status.json()["isPro"] is True
            assert valid_key not in t_status.text
            assert tablet.post("/api/license/activate", json={"key": valid_key}, headers={"origin": "https://testserver"}).status_code == 403
            assert tablet.post("/api/license/deactivate", headers={"origin": "https://testserver"}).status_code == 403

        # Owner deactivate
        deact = owner_client.post("/api/license/deactivate", headers=ORIGIN)
        assert deact.status_code == 200
        assert deact.json()["isPro"] is False
        assert deact.json()["activeTier"] == "free"


def test_generate_license_key_cli(monkeypatch, tmp_path, capsys):
    cli = _load_cli_module()
    assert cli.main(["keygen"]) == 0
    kp = json.loads(capsys.readouterr().out)
    assert kp["publicKey"] and kp["privateKey"]

    monkeypatch.setenv("AETHERDECK_SIGNING_KEY", kp["privateKey"])
    assert cli.main(["issue", "--private-key-env", "AETHERDECK_SIGNING_KEY", "--email", "pro@user.test", "--tier", "pro"]) == 0
    issued = capsys.readouterr().out.strip()
    assert issued.startswith("ADPRO1.")

    assert cli.main(["verify", f"--key={issued}", f"--public-key={kp['publicKey']}"]) == 0
    verified = json.loads(capsys.readouterr().out)
    assert verified["product"] == "aetherdeck"
    assert verified["email"] == "pro@user.test"
    assert verified["tier"] == "pro"

    assert cli.main(["issue", "--private-key-env", "AETHERDECK_SIGNING_KEY", "--email", "legacy@user.test", "--product", "jarvis-parallax"]) == 0
    issued_legacy = capsys.readouterr().out.strip()
    assert issued_legacy.startswith("JPPRO1.")
    assert verify_license(issued_legacy, public_key_b64=kp["publicKey"])["product"] == "jarvis-parallax"

    key_file = tmp_path / "signing.key"
    key_file.write_text(kp["privateKey"], encoding="utf-8")
    assert cli.main(["issue", "--private-key-file", str(key_file), "--email", "life@user.test", "--tier", "lifetime", "--seats", "3"]) == 0
    issued2 = capsys.readouterr().out.strip()
    assert verify_license(issued2, public_key_b64=kp["publicKey"])["seats"] == 3
