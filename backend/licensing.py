"""Offline-verifiable Ed25519 Pro license system for AetherDeck ($29 one-time)."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import threading

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .security import require_origin
from .tls import dpapi

KEY_PREFIX = "ADPRO1"
LEGACY_KEY_PREFIX = "JPPRO1"
VALID_KEY_PREFIXES = frozenset({KEY_PREFIX, LEGACY_KEY_PREFIX})
PRODUCT_ID = "aetherdeck"
LEGACY_PRODUCT_ID = "jarvis-parallax"
VALID_PRODUCTS = frozenset({PRODUCT_ID, LEGACY_PRODUCT_ID})
VALID_TIERS = frozenset({"pro", "lifetime"})

# Default production placeholder Ed25519 verifying key (32-byte raw public key, base64url).
# Rotate in production via AETHERDECK_LICENSE_PUBLIC_KEY (or legacy PARALLAX_LICENSE_PUBLIC_KEY).
DEFAULT_PUBLIC_KEY = "2vYQg3Xl6eMrcDZMRG1UNEPTsXrv8Yunib1ceCohK98"
DEFAULT_CHECKOUT_URL = "https://aetherdeck.app/pro"

ENTITLEMENTS_MANIFEST: dict[str, list[dict[str, str]]] = {
    "free": [
        {"id": "core_telemetry", "title": "Core Live Telemetry", "detail": "Real-time CPU, GPU, memory, storage, and network readings."},
        {"id": "core_screens", "title": "Home, Live, Games & Flip Clock", "detail": "Desk cockpit screens and game library launcher."},
        {"id": "ambient_one", "title": "1 Ambient Scene", "detail": "Includes the default ambient desk backdrop."},
        {"id": "shortcuts_eight", "title": "8 App Shortcuts", "detail": "Pin up to 8 Windows applications on your Home screen."},
        {"id": "basic_media", "title": "Basic Media Keys", "detail": "Play/pause, track skip, mute, and volume buttons."},
        {"id": "single_tablet", "title": "1 Paired Tablet", "detail": "Approve one remote tablet browser over local HTTPS."},
    ],
    "pro": [
        {"id": "shortcuts_25", "title": "25 App Shortcuts", "detail": "Auto-discover and pin up to 25 Windows apps & custom icons."},
        {"id": "multi_tablet", "title": "Multi-Tablet Pairing", "detail": "Approve multiple tablets, phones, and secondary desk displays."},
        {"id": "rest_ddc", "title": "Rest Mode & DDC/CI Monitor Control", "detail": "One-tap display sleep, alarms, and hardware display power."},
        {"id": "ambient_widgets", "title": "All Ambient Scenes & Widget Packs", "detail": "Unlock every animated scene, weather, air quality, and F1 widget."},
        {"id": "voice_alerts", "title": "Jarvis Voice & Hardware Alerts", "detail": "Wake-word voice assistant with spoken thermal & system alerts."},
        {"id": "hwinfo_sensors", "title": "HWiNFO Deep Sensors", "detail": "Package temps, fan RPMs, drive thermals, and throttling flags."},
        {"id": "ai_cockpit", "title": "Embedded AI Agent Cockpit", "detail": "Chat with Jarvis, saved HTML/PDF artifacts, memory, and tools."},
    ],
}


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    if not isinstance(text, str) or not text:
        raise ValueError("Invalid base64url segment.")
    padding = "=" * (-len(text) % 4)
    try:
        return base64.urlsafe_b64decode(text + padding)
    except (ValueError, TypeError) as exc:
        raise ValueError("Malformed base64url encoding.") from exc


def generate_keypair() -> tuple[str, str]:
    """Generate a fresh Ed25519 keypair returning (public_key_b64, private_key_b64)."""
    private = Ed25519PrivateKey.generate()
    pub_raw = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    priv_raw = private.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    return _b64url_encode(pub_raw), _b64url_encode(priv_raw)


def sign_license(
    private_key_b64: str,
    email: str,
    tier: str = "pro",
    license_id: str | None = None,
    seats: int = 1,
    issued_at: str | None = None,
    product: str = PRODUCT_ID,
    key_prefix: str | None = None,
) -> str:
    """Mint an offline-verifiable ADPRO1 (or legacy JPPRO1) license key signed with Ed25519."""
    clean_email = (email or "").strip()
    if not clean_email or "@" not in clean_email or len(clean_email) > 254:
        raise ValueError("A valid email address is required.")
    if tier not in VALID_TIERS:
        raise ValueError(f"Tier must be one of {sorted(VALID_TIERS)}.")
    if product not in VALID_PRODUCTS:
        raise ValueError(f"Product must be one of {sorted(VALID_PRODUCTS)}.")
    prefix = key_prefix or (LEGACY_KEY_PREFIX if product == LEGACY_PRODUCT_ID else KEY_PREFIX)
    if prefix not in VALID_KEY_PREFIXES:
        raise ValueError(f"Key prefix must be one of {sorted(VALID_KEY_PREFIXES)}.")
    if type(seats) is not int or seats < 1 or seats > 1000:
        raise ValueError("Seats must be an integer between 1 and 1000.")

    priv_raw = _b64url_decode(private_key_b64.strip())
    if len(priv_raw) != 32:
        raise ValueError("Ed25519 private key must be 32 raw bytes.")
    private = Ed25519PrivateKey.from_private_bytes(priv_raw)

    id_tag = "JP" if prefix == LEGACY_KEY_PREFIX else "AD"
    lid = (license_id or f"{id_tag}-{secrets.token_hex(6).upper()}").strip()
    if not lid or len(lid) > 80:
        raise ValueError("Invalid licenseId.")
    ts = issued_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    # Validate ISO timestamp format
    datetime.fromisoformat(ts.replace("Z", "+00:00"))

    payload = {
        "product": product,
        "tier": tier,
        "licenseId": lid,
        "email": clean_email,
        "issuedAt": ts,
        "seats": seats,
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = _b64url_encode(payload_bytes)
    signing_input = f"{prefix}.{payload_b64}".encode("ascii")
    sig_b64 = _b64url_encode(private.sign(signing_input))
    return f"{prefix}.{payload_b64}.{sig_b64}"


def verify_license(key_str: str, public_key_b64: str | None = None) -> dict:
    """Verify an ADPRO1 or legacy JPPRO1 license key offline using Ed25519. Raises ValueError on failure."""
    if not isinstance(key_str, str):
        raise ValueError("License key must be a string.")
    cleaned = "".join(key_str.strip().split())
    parts = cleaned.split(".")
    if len(parts) != 3 or parts[0] not in VALID_KEY_PREFIXES:
        raise ValueError("Invalid license key format. Expected ADPRO1.<payload>.<signature> (or legacy JPPRO1).")
    prefix, payload_b64, sig_b64 = parts

    pub_b64 = (
        public_key_b64
        or os.environ.get("AETHERDECK_LICENSE_PUBLIC_KEY")
        or os.environ.get("PARALLAX_LICENSE_PUBLIC_KEY")
        or DEFAULT_PUBLIC_KEY
    ).strip()
    pub_raw = _b64url_decode(pub_b64)
    if len(pub_raw) != 32:
        raise ValueError("Configured Ed25519 verifying public key is invalid.")
    public = Ed25519PublicKey.from_public_bytes(pub_raw)

    signature = _b64url_decode(sig_b64)
    if len(signature) != 64:
        raise ValueError("Invalid Ed25519 signature length.")

    signing_input = f"{prefix}.{payload_b64}".encode("ascii")
    try:
        public.verify(signature, signing_input)
    except InvalidSignature:
        raise ValueError("License signature verification failed.") from None

    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("License payload is not valid JSON.") from exc

    if not isinstance(payload, dict):
        raise ValueError("License payload must be an object.")
    product = payload.get("product")
    if product not in VALID_PRODUCTS:
        raise ValueError("License key is not for AetherDeck.")
    tier = payload.get("tier")
    if tier not in VALID_TIERS:
        raise ValueError("License tier is not recognized.")
    license_id = payload.get("licenseId")
    if not isinstance(license_id, str) or not license_id.strip() or len(license_id) > 80:
        raise ValueError("License payload missing valid licenseId.")
    email = payload.get("email")
    if not isinstance(email, str) or "@" not in email or len(email) > 254:
        raise ValueError("License payload missing valid email.")
    issued_at = payload.get("issuedAt")
    if not isinstance(issued_at, str) or not issued_at.strip():
        raise ValueError("License payload missing issuedAt.")
    try:
        datetime.fromisoformat(issued_at.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("License issuedAt is not a valid ISO timestamp.") from None

    seats = payload.get("seats", 1)
    if type(seats) is not int or seats < 1:
        raise ValueError("License seats must be an integer >= 1.")

    return {
        "product": product,
        "tier": tier,
        "licenseId": license_id.strip(),
        "email": email.strip(),
        "issuedAt": issued_at.strip(),
        "seats": seats,
    }


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    if not domain:
        return "***"
    if len(local) <= 2:
        masked_local = local[0] + "*" * max(1, len(local) - 1)
    else:
        masked_local = f"{local[0]}{'*' * min(4, len(local) - 2)}{local[-1]}"
    return f"{masked_local}@{domain}"


def mask_license_id(license_id: str) -> str:
    if len(license_id) <= 8:
        return license_id[:2] + "…" + license_id[-2:] if len(license_id) > 4 else license_id
    return f"{license_id[:6]}…{license_id[-4:]}"


class LicenseActivateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=16, max_length=4096)


class LicenseStore:
    """Stores an activated Pro license key (Windows DPAPI encrypted on disk, or in-memory)."""

    def __init__(self, path: str | Path | None = None, public_key: str | None = None):
        self.path = Path(path) if path is not None else None
        self.public_key = public_key
        self.lock = threading.RLock()
        self._payload: dict | None = None
        if self.path and self.path.exists():
            self._load()

    def _effective_public_key(self) -> str:
        return (
            self.public_key
            or os.environ.get("AETHERDECK_LICENSE_PUBLIC_KEY")
            or os.environ.get("PARALLAX_LICENSE_PUBLIC_KEY")
            or DEFAULT_PUBLIC_KEY
        ).strip()

    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            raw = self.path.read_bytes()
            if not raw or len(raw) > 32768:
                return
            decoded: bytes
            if os.name == "nt":
                try:
                    decoded = dpapi(raw, decrypt=True)
                except OSError:
                    # Graceful fallback if file was saved as plaintext JSON (e.g. non-Windows or test fixture)
                    decoded = raw
            else:
                decoded = raw
            data = json.loads(decoded.decode("utf-8"))
            key_str = data.get("key") if isinstance(data, dict) else None
            if isinstance(key_str, str) and key_str.strip():
                self._payload = verify_license(key_str, public_key_b64=self._effective_public_key())
        except (OSError, ValueError, TypeError, UnicodeError):
            self._payload = None

    def _save(self, key_str: str) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        blob = json.dumps({"key": key_str}).encode("utf-8")
        if os.name == "nt":
            try:
                encoded = dpapi(blob, decrypt=False)
            except OSError:
                encoded = blob
        else:
            encoded = blob
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            temporary.write_bytes(encoded)
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def status(self) -> dict:
        with self.lock:
            payload = self._payload
            is_pro = payload is not None and payload.get("tier") in VALID_TIERS
            return {
                "product": PRODUCT_ID,
                "displayName": "AetherDeck Pro" if is_pro else "AetherDeck Free",
                "activeTier": payload["tier"] if is_pro else "free",
                "isPro": is_pro,
                "price": "$29 one-time",
                "checkoutUrl": (
                    os.environ.get("AETHERDECK_CHECKOUT_URL")
                    or os.environ.get("PARALLAX_CHECKOUT_URL")
                    or DEFAULT_CHECKOUT_URL
                ),
                "email": mask_email(payload["email"]) if payload else None,
                "licenseId": mask_license_id(payload["licenseId"]) if payload else None,
                "issuedAt": payload["issuedAt"] if payload else None,
                "seats": payload["seats"] if payload else None,
                "features": ENTITLEMENTS_MANIFEST,
                "entitlements": {
                    "maxShortcuts": 25 if is_pro else 8,
                    "multiTablet": is_pro,
                    "restAndDdc": is_pro,
                    "allAmbientAndWidgets": is_pro,
                    "jarvisVoiceAndAlerts": is_pro,
                    "hwinfoSensors": is_pro,
                    "aiCockpit": is_pro,
                },
            }

    def activate(self, key_str: str) -> dict:
        cleaned = "".join((key_str or "").strip().split())
        verified = verify_license(cleaned, public_key_b64=self._effective_public_key())
        with self.lock:
            self._save(cleaned)
            self._payload = verified
            return self.status()

    def deactivate(self) -> dict:
        with self.lock:
            self._payload = None
            if self.path and self.path.exists():
                try:
                    self.path.unlink()
                except OSError:
                    pass
            return self.status()


def license_router(licensing: LicenseStore, authenticate, owner) -> APIRouter:
    router = APIRouter(prefix="/api/license", tags=["license"])

    @router.get("", dependencies=[Depends(authenticate)])
    def get_license():
        return licensing.status()

    @router.post("/activate", dependencies=[Depends(owner), Depends(require_origin)])
    def activate_license(body: LicenseActivateRequest):
        try:
            return licensing.activate(body.key)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @router.post("/deactivate", dependencies=[Depends(owner), Depends(require_origin)])
    def deactivate_license():
        return licensing.deactivate()

    return router
