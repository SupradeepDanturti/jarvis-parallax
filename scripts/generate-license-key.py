"""CLI utility to generate Ed25519 keypairs, issue, and verify AetherDeck Pro license keys."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.licensing import DEFAULT_PUBLIC_KEY, generate_keypair, sign_license, verify_license


def _cmd_keygen(_args: argparse.Namespace) -> int:
    pub, priv = generate_keypair()
    print(json.dumps({"publicKey": pub, "privateKey": priv}, indent=2))
    return 0


def _read_private_key(args: argparse.Namespace) -> str:
    if args.private_key_env:
        value = os.environ.get(args.private_key_env, "").strip()
        if not value:
            raise SystemExit(f"Environment variable {args.private_key_env} is empty or not set.")
        return value
    if args.private_key_file:
        return Path(args.private_key_file).read_text(encoding="utf-8").strip()
    if args.private_key:
        return args.private_key.strip()
    raise SystemExit("Provide one of --private-key-env, --private-key-file, or --private-key.")


def _cmd_issue(args: argparse.Namespace) -> int:
    private_key = _read_private_key(args)
    try:
        key = sign_license(
            private_key_b64=private_key,
            email=args.email,
            tier=args.tier,
            license_id=args.license_id,
            seats=args.seats,
            product=args.product,
        )
    except ValueError as exc:
        raise SystemExit(f"Error: {exc}") from None
    print(key)
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    pub = (
        args.public_key
        or os.environ.get("AETHERDECK_LICENSE_PUBLIC_KEY")
        or os.environ.get("PARALLAX_LICENSE_PUBLIC_KEY")
        or DEFAULT_PUBLIC_KEY
    )
    try:
        payload = verify_license(args.key, public_key_b64=pub)
    except ValueError as exc:
        raise SystemExit(f"Invalid license: {exc}") from None
    print(json.dumps(payload, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AetherDeck Ed25519 License Key Tool")
    sub = parser.add_subparsers(dest="command", required=True)

    p_keygen = sub.add_parser("keygen", help="Generate a new Ed25519 public/private keypair (base64url)")
    p_keygen.set_defaults(func=_cmd_keygen)

    p_issue = sub.add_parser("issue", help="Mint a signed ADPRO1 (or legacy JPPRO1) license key")
    key_group = p_issue.add_mutually_exclusive_group(required=True)
    key_group.add_argument("--private-key-env", help="Name of environment variable holding the base64url private key")
    key_group.add_argument("--private-key-file", help="Path to a file containing the base64url private key")
    key_group.add_argument("--private-key", help="Base64url private key (local dev only)")
    p_issue.add_argument("--email", required=True, help="Buyer email address")
    p_issue.add_argument("--tier", choices=("pro", "lifetime"), default="pro", help="License tier")
    p_issue.add_argument(
        "--product",
        choices=("aetherdeck", "jarvis-parallax"),
        default="aetherdeck",
        help="Product identifier (default: aetherdeck; jarvis-parallax issues legacy JPPRO1)",
    )
    p_issue.add_argument("--license-id", default=None, help="Optional custom license ID")
    p_issue.add_argument("--seats", type=int, default=1, help="Number of seats (default: 1)")
    p_issue.set_defaults(func=_cmd_issue)

    p_verify = sub.add_parser("verify", help="Verify an ADPRO1 or legacy JPPRO1 license key offline and print its payload")
    p_verify.add_argument("--key", required=True, help="ADPRO1 or legacy JPPRO1 license key to verify")
    p_verify.add_argument("--public-key", default=None, help="Base64url Ed25519 verifying public key")
    p_verify.set_defaults(func=_cmd_verify)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
