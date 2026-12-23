"""Zero-Friction 60-Second Setup Wizard API (owner-only)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from fastapi import APIRouter, Depends

from .agent.dashboard import credentials as harness_credentials
from .connection_info import network_addresses
from .qrcode_svg import qr_data_uri


def _ca_info(state_dir: Path) -> tuple[bool, str | None]:
    ca_path = Path(state_dir) / "tls" / "ca.pem"
    if not ca_path.is_file():
        return False, None
    try:
        certificate = x509.load_pem_x509_certificate(ca_path.read_bytes())
        fingerprint = certificate.fingerprint(hashes.SHA256()).hex().upper()
        return True, fingerprint
    except (OSError, ValueError):
        return False, None


def _format_fingerprint(fp: str | None) -> str | None:
    if not fp:
        return None
    return ":".join(fp[i:i + 2] for i in range(0, len(fp), 2))


def setup_router(
    state_dir: Path,
    devices,
    voice,
    assistant,
    licensing,
    owner,
    port_getter: Callable[[], int] | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/setup", tags=["setup"])
    base_dir = Path(state_dir)

    @router.get("/status", dependencies=[Depends(owner)])
    def setup_status():
        https_ready, ca_fingerprint = _ca_info(base_dir)
        addresses = network_addresses()
        primary_ip = addresses[0][1] if addresses else None

        try:
            dashboard_port = int(port_getter()) if port_getter else int(os.environ.get("G16_PORT", "18761"))
        except (TypeError, ValueError):
            dashboard_port = 18761
        try:
            setup_port = int(os.environ.get("G16_SETUP_PORT", "18760"))
        except ValueError:
            setup_port = 18760

        # Never embed any token, cookie, or recovery code in setup/dashboard URLs.
        setup_url = f"http://{primary_ip}:{setup_port}" if primary_ip else None
        dashboard_url = f"https://{primary_ip}:{dashboard_port}" if primary_ip else None
        setup_qr = qr_data_uri(setup_url) if setup_url else None
        dashboard_qr = qr_data_uri(dashboard_url) if dashboard_url else None

        all_devices = devices.list()
        approved_list = [d for d in all_devices if d.get("status") == "approved"]
        approved_tablets = [d for d in approved_list if d.get("role") != "owner"]
        pending_list = [
            {
                "id": d["id"],
                "name": d["name"],
                "fingerprint": d["fingerprint"],
                "address": d["address"],
                "created": d["created"],
            }
            for d in all_devices
            if d.get("status") == "pending"
        ]

        voice_dir = getattr(voice, "directory", None)
        harness_connected = bool(voice_dir and harness_credentials(voice_dir).is_file())
        voice_phase = getattr(voice, "phase", "off")
        assistant_enabled = bool(getattr(assistant, "enabled", False))

        license_status = licensing.status()
        license_tier = license_status["activeTier"]
        is_pro = bool(license_status["isPro"])

        steps = [
            {
                "id": "https",
                "title": "Local HTTPS certificate authority",
                "done": https_ready,
                "detail": (
                    "Private CA ready with DPAPI-protected signing key."
                    if https_ready
                    else "Run the TLS setup launcher on Windows to generate your local CA."
                ),
            },
            {
                "id": "network",
                "title": "Wi-Fi / LAN address detected",
                "done": bool(primary_ip),
                "detail": (
                    f"Ready on {primary_ip} ({addresses[0][0]})."
                    if primary_ip
                    else "Connect your PC and tablet to the same Wi-Fi network."
                ),
            },
            {
                "id": "tablet",
                "title": "Tablet paired & approved",
                "done": len(approved_tablets) > 0,
                "detail": (
                    f"{len(approved_tablets)} remote device(s) approved."
                    if approved_tablets
                    else (
                        f"{len(pending_list)} pending browser waiting for your approval."
                        if pending_list
                        else "Scan Step 1 to install the CA, then scan Step 2 to open Parallax."
                    )
                ),
            },
            {
                "id": "jarvis",
                "title": "Jarvis Voice or AI workspace",
                "done": bool(voice_phase != "off" or assistant_enabled or harness_connected),
                "detail": (
                    "Voice or AI cockpit active."
                    if (voice_phase != "off" or assistant_enabled or harness_connected)
                    else "Optional: enable Jarvis Voice or link your local AI workspace."
                ),
            },
            {
                "id": "pro",
                "title": "Jarvis Parallax Pro license",
                "done": is_pro,
                "detail": (
                    f"Active ({license_tier.upper()})."
                    if is_pro
                    else "Free tier active. Upgrade ($29 one-time) for all scenes, 25 shortcuts & AI cockpit."
                ),
            },
        ]

        return {
            "httpsReady": https_ready,
            "caFingerprint": ca_fingerprint,
            "caFingerprintFormatted": _format_fingerprint(ca_fingerprint),
            "addresses": [{"adapter": adapter, "ip": ip} for adapter, ip in addresses],
            "primaryIp": primary_ip,
            "dashboardPort": dashboard_port,
            "setupPort": setup_port,
            "setupUrl": setup_url,
            "dashboardUrl": dashboard_url,
            "setupQrDataUri": setup_qr,
            "dashboardQrDataUri": dashboard_qr,
            "approvedDevices": len(approved_list),
            "approvedTablets": len(approved_tablets),
            "pendingDevices": len(pending_list),
            "pendingList": pending_list,
            "harnessConnected": harness_connected,
            "voicePhase": voice_phase,
            "assistantEnabled": assistant_enabled,
            "licenseTier": license_tier,
            "isPro": is_pro,
            "completedSteps": sum(1 for step in steps if step["done"]),
            "totalSteps": len(steps),
            "steps": steps,
        }

    return router
