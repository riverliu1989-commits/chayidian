"""Upload signed release artifacts to Tencent Cloud COS (used by CI or local release)."""
from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.version import APP_VERSION, LEGACY_APP_NAME  # noqa: E402


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest().upper()


def main() -> int:
    region = os.environ["COS_REGION"].strip()
    secret_id = os.environ["COS_SECRET_ID"].strip()
    secret_key = os.environ["COS_SECRET_KEY"].strip()
    bucket = os.environ["COS_BUCKET"].strip()
    version = os.environ.get("APP_VERSION", APP_VERSION).strip()
    prefix = os.environ.get("COS_PREFIX", "releases/chayidian").strip("/")
    release_dir = Path(os.environ.get("RELEASE_DIR", "final-release"))
    setup_file = os.environ["SETUP_FILE"].strip()
    checksum_file = setup_file.removesuffix("_Setup.exe") + "_SHA256.txt"

    local_setup = release_dir / setup_file
    local_checksum = release_dir / checksum_file
    if not local_setup.is_file():
        raise FileNotFoundError(f"Missing release installer: {local_setup}")
    if not local_checksum.is_file():
        raise FileNotFoundError(f"Missing checksum file: {local_checksum}")

    digest = _sha256(local_setup)
    version_prefix = f"{prefix}/{version}" if prefix else version
    # Client update verification (app.cloud_update.setup_url & sign_update_manifest.py)
    # preserves LEGACY_APP_NAME in the hosted COS filename for seamless upgrades.
    update_setup_name = f"{LEGACY_APP_NAME}_V{version}_Setup.exe"
    uploads: list[tuple[Path, str, dict[str, str]]] = [
        (local_setup, f"{version_prefix}/{update_setup_name}", {"x-cos-meta-sha256": digest}),
        (local_checksum, f"{version_prefix}/{checksum_file}", {}),
    ]
    if setup_file != update_setup_name:
        uploads.append((local_setup, f"{version_prefix}/{setup_file}", {"x-cos-meta-sha256": digest}))

    from qcloud_cos import CosConfig, CosS3Client

    client = CosS3Client(CosConfig(Region=region, SecretId=secret_id, SecretKey=secret_key))
    for local_path, key, metadata in uploads:
        kwargs = {"Metadata": metadata} if metadata else {}
        client.upload_file(Bucket=bucket, LocalFilePath=str(local_path), Key=key, **kwargs)
        print(f"[COS] Uploaded {local_path.name} -> cos://{bucket}/{key}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
