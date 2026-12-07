"""Prepare a signed latest.json for an existing Chayidian installer."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.cloud_update import setup_url
from app.update_signing import PUBLIC_KEYS_PATH, canonical_payload, verify_signed_manifest
from app.version import APP_NAME, APP_VERSION, LEGACY_APP_NAME


def sign_manifest(setup: Path, private_key_path: Path, notes: str) -> dict:
    import win32api

    if setup.name != f"{APP_NAME}_V{APP_VERSION}_Setup.exe":
        raise ValueError(f"安装包名称必须与当前{APP_NAME}版本号一致。")
    setup = setup.resolve(strict=True)
    try:
        info = win32api.GetFileVersionInfo(str(setup), "\\")
        translations = win32api.GetFileVersionInfo(str(setup), r"\VarFileInfo\Translation")
        product_names = [
            (win32api.GetFileVersionInfo(
                str(setup), f"\\StringFileInfo\\{lang:04x}{page:04x}\\ProductName"
            ) or "").strip()
            for lang, page in translations
        ]
    except win32api.error as error:
        raise ValueError("无法读取 Windows 安装包版本。") from error
    major, minor, patch = map(int, APP_VERSION.split("."))
    if (info["ProductVersionMS"], info["ProductVersionLS"]) != ((major << 16) | minor, patch << 16):
        raise ValueError("Windows 安装包版本与当前版本号不一致。")
    if APP_NAME not in product_names:
        raise ValueError("安装包产品名称不正确。")
    with setup.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    signer = serialization.load_pem_private_key(private_key_path.read_bytes(), password=None)
    if not isinstance(signer, Ed25519PrivateKey):
        raise ValueError("发布签名密钥格式不正确。")
    published = datetime.now(timezone.utc).replace(microsecond=0)
    payload = {
        "schema_version": 1,
        "product_name": LEGACY_APP_NAME,
        "version": APP_VERSION,
        "filename": f"{LEGACY_APP_NAME}_V{APP_VERSION}_Setup.exe",
        "sha256": digest,
        "size": setup.stat().st_size,
        "published_at": published.isoformat(),
        "expires_at": (published + timedelta(days=90)).isoformat(),
        "download_url": setup_url(APP_VERSION),
        "notes": notes,
    }
    envelope = {
        "payload": payload,
        "key_id": hashlib.sha256(signer.public_key().public_bytes_raw()).hexdigest()[:16],
        "signature": base64.b64encode(signer.sign(canonical_payload(payload))).decode("ascii"),
    }
    verify_signed_manifest(envelope)
    return envelope


def main() -> None:
    parser = argparse.ArgumentParser(description=f"为{APP_NAME}生成已签名的最新版本清单，不联网。")
    parser.add_argument("--setup", type=Path, default=ROOT / "release" / f"{APP_NAME}_V{APP_VERSION}_Setup.exe")
    parser.add_argument("--private-key", type=Path, default=ROOT.parent / "publisher_private" / "update-signing-key.pem")
    parser.add_argument("--output", type=Path, default=ROOT / "release" / "cloud" / "latest.json")
    parser.add_argument("--notes-file", type=Path)
    args = parser.parse_args()
    protected_paths = [args.setup, args.private_key, PUBLIC_KEYS_PATH]
    if args.notes_file:
        protected_paths.append(args.notes_file)
    if args.output.suffix != ".json" or args.output.resolve() in {path.resolve() for path in protected_paths}:
        parser.error("清单必须输出至独立的 JSON 文件。")
    try:
        notes = args.notes_file.read_text(encoding="utf-8-sig") if args.notes_file else ""
        envelope = sign_manifest(args.setup, args.private_key, notes)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(envelope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")
    print(args.output)


if __name__ == "__main__":
    main()
