"""Verify code signature, sign update manifest, render landing page, and publish to Tencent COS."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
import ssl
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
PACKAGING_DIR = Path(__file__).resolve().parent
for _path in (str(PACKAGING_DIR), str(ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from app.cloud_update import RELEASE_URL, setup_url  # noqa: E402
from app.update_signing import MAX_MANIFEST_SIZE, verify_signed_manifest  # noqa: E402
from app.version import APP_NAME, APP_VERSION, LEGACY_APP_NAME  # noqa: E402
from antivirus_submit_helper import (  # noqa: E402
    copy_file_to_clipboard,
    file_hashes,
    open_submission_portals,
    render_whitelist_submission,
)
from codesign_helper import check_authenticode as check_authenticode_signature  # noqa: E402
from sign_update_manifest import sign_manifest  # noqa: E402


COS_BUCKET = "fcstudio-chailv-updates-1349434946"
COS_REGION = "ap-guangzhou"
COS_PREFIX = "releases/chayidian"
IMMUTABLE_CACHE = "public, max-age=31536000, immutable"
LATEST_CACHE = "no-cache, no-store, max-age=0"


class ReleasePublishError(ValueError):
    """Publishing aborted without leaking secrets."""


def sha256_file(path: Path) -> str:
    return str(file_hashes(path)["sha256"])


def render_download_page(
    template_path: Path,
    *,
    version: str,
    filename: str,
    download_url: str,
    sha256: str,
    size_bytes: int | None = None,
    repo_url: str = "https://github.com/riverliu1989-commits/chayidian",
    contact_qr_data_uri: str = "",
) -> str:
    html = template_path.read_text(encoding="utf-8")
    size_mb = str(max(1, math.ceil(size_bytes / (1024 * 1024)))) if size_bytes else "140"
    qr_html = (
        f'<img src="{contact_qr_data_uri}" alt="联系二维码" '
        'style="width:76px;height:76px;border-radius:8px;border:1px solid #dde3ec;flex-shrink:0;">'
        if contact_qr_data_uri
        else ""
    )
    return (
        html.replace("__APP_VERSION__", version)
        .replace("__DISPLAY_FILENAME__", filename)
        .replace("__DOWNLOAD_URL__", download_url)
        .replace("__SHA256__", sha256)
        .replace("__FILE_SIZE_MB__", size_mb)
        .replace("__REPO_URL__", repo_url.rstrip("/"))
        .replace("__CONTACT_QR_HTML__", qr_html)
    )


def _public_setup_url(version: str, public_base_url: str = "") -> str:
    base = public_base_url.strip().rstrip("/")
    if not base:
        return setup_url(version)
    filename = f"{LEGACY_APP_NAME}_V{version}_Setup.exe"
    return f"{base}/{COS_PREFIX}/{version}/{quote(filename)}"


def _image_data_uri(path: Path) -> str:
    if not path.is_file():
        return ""
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _load_cos_credentials(credentials_path: Path) -> dict[str, str]:
    secret_id = os.environ.get("COS_SECRET_ID", "").strip()
    secret_key = os.environ.get("COS_SECRET_KEY", "").strip()
    if secret_id or secret_key:
        if not secret_id or not secret_key:
            raise ReleasePublishError("环境变量 COS_SECRET_ID 与 COS_SECRET_KEY 必须同时配置。")
        return {
            "secret_id": secret_id,
            "secret_key": secret_key,
            "security_token": os.environ.get("COS_SECURITY_TOKEN") or "",
        }
    if not credentials_path.is_file():
        raise ReleasePublishError(f"未找到受保护的腾讯云发布凭据：{credentials_path}")
    try:
        import win32crypt

        encrypted = credentials_path.read_bytes()
        if len(encrypted) > 32 * 1024:
            raise ValueError("oversized credentials")
        raw = win32crypt.CryptUnprotectData(encrypted, None, None, None, 0)[1]
        data = json.loads(raw.decode("utf-8"))
        if not data.get("secret_id") or not data.get("secret_key"):
            raise ValueError("missing credentials")
        return {
            "secret_id": str(data["secret_id"]),
            "secret_key": str(data["secret_key"]),
            "security_token": str(data.get("security_token") or ""),
        }
    except Exception as exc:
        raise ReleasePublishError("无法解密本机腾讯云发布凭据，请检查 Windows DPAPI 凭据。") from exc


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, newurl):
        raise ReleasePublishError("公开下载核对遇到重定向，已停止发布。")


def _verify_public_https(url: str, expected_size: int, expected_sha256: str) -> None:
    tls = ssl.create_default_context()
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=tls))
    request = urllib.request.Request(url, headers={"Accept-Encoding": "identity", "User-Agent": "Chayidian-Release-Verify"})
    digest = hashlib.sha256()
    received = 0
    try:
        with opener.open(request, timeout=300) as response:
            if response.getcode() != 200:
                raise ReleasePublishError(f"公开下载状态异常：{response.getcode()}")
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > expected_size:
                    raise ReleasePublishError("云端文件大小超出预期。")
                digest.update(chunk)
    except ReleasePublishError:
        raise
    except (urllib.error.URLError, OSError) as exc:
        raise ReleasePublishError("公开下载核对失败，请检查网络或 COS 匿名读权限。") from exc
    if received != expected_size or digest.hexdigest().upper() != expected_sha256.upper():
        raise ReleasePublishError("云端安装包校验值或大小与本地不一致。")


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("."))


def _create_cos_client(credentials: dict[str, str]):
    try:
        from qcloud_cos import CosConfig, CosS3Client
    except ImportError as exc:
        raise ReleasePublishError("缺少 cos-python-sdk-v5，请运行: pip install cos-python-sdk-v5") from exc

    return CosS3Client(
        CosConfig(
            Region=COS_REGION,
            SecretId=credentials["secret_id"],
            SecretKey=credentials["secret_key"],
            Token=credentials["security_token"] or None,
            Scheme="https",
            Timeout=60,
            AllowRedirects=False,
            VerifySSL=True,
        ),
        retry=0,
    )


def _upload_to_cos(
    *,
    credentials: dict[str, str] | None,
    version: str,
    setup: Path,
    checksum_file: Path,
    download_html: Path,
    latest_json: Path,
    sha256_upper: str,
    stage_only: bool = False,
    promote_only: bool = False,
    client=None,
    public_verify=None,
) -> list[str]:
    if stage_only and promote_only:
        raise ReleasePublishError("--stage-only 与 --promote-only 不可同时使用。")
    if client is None:
        if credentials is None:
            raise ReleasePublishError("缺少腾讯云 COS 凭据。")
        client = _create_cos_client(credentials)

    latest_key = f"{COS_PREFIX}/latest.json"
    try:
        resp = client.get_object(Bucket=COS_BUCKET, Key=latest_key)
        stream = resp["Body"].get_raw_stream()
        try:
            raw = stream.read(MAX_MANIFEST_SIZE + 1)
        finally:
            stream.close()
        remote_env = json.loads(raw.decode("utf-8-sig"))
        published = datetime.fromisoformat(remote_env["payload"]["published_at"].replace("Z", "+00:00"))
        remote_payload = verify_signed_manifest(remote_env, now=published)
        if _version_tuple(remote_payload["version"]) > _version_tuple(version):
            raise ReleasePublishError("云端已有更高版本，禁止回退发布。")
        if remote_payload["version"] == version and remote_payload["sha256"].upper() != sha256_upper:
            raise ReleasePublishError("云端同版本安装包 SHA-256 不同，禁止覆盖；请递增版本号。")
    except ReleasePublishError:
        raise
    except Exception as exc:
        if getattr(exc, "get_status_code", lambda: None)() != 404:
            raise ReleasePublishError("无法核验云端现有 latest.json，已终止发布。") from exc

    compat_name = f"{LEGACY_APP_NAME}_V{version}_Setup.exe"
    version_prefix = f"{COS_PREFIX}/{version}"
    immutable_uploads = [
        (setup, f"{version_prefix}/{compat_name}", "application/octet-stream", sha256_upper),
        (setup, f"{version_prefix}/{setup.name}", "application/octet-stream", sha256_upper),
        (checksum_file, f"{version_prefix}/{checksum_file.name}", "text/plain; charset=utf-8", sha256_file(checksum_file)),
    ]

    uploaded_keys: list[str] = []
    if promote_only:
        for local_path, key, _content_type, file_sha in immutable_uploads:
            try:
                head = {str(k).lower(): str(v) for k, v in client.head_object(Bucket=COS_BUCKET, Key=key).items()}
            except Exception as exc:
                raise ReleasePublishError(f"云端尚未预发布 {key}，请先运行 --stage-only（或 -Mode Stage）。") from exc
            if head.get("content-length") != str(local_path.stat().st_size) or head.get("x-cos-meta-sha256", "").upper() != file_sha:
                raise ReleasePublishError(f"云端预发布文件与本地不一致，未切换最新版本：{key}")
    else:
        for local_path, key, content_type, file_sha in immutable_uploads:
            try:
                head = {str(k).lower(): str(v) for k, v in client.head_object(Bucket=COS_BUCKET, Key=key).items()}
                if head.get("content-length") == str(local_path.stat().st_size) and head.get("x-cos-meta-sha256", "").upper() == file_sha:
                    uploaded_keys.append(key)
                    continue
                raise ReleasePublishError(f"云端同版本文件已存在且内容不一致：{key}")
            except ReleasePublishError:
                raise
            except Exception as exc:
                if getattr(exc, "get_status_code", lambda: None)() != 404:
                    raise ReleasePublishError(f"检查云端文件状态失败：{key}") from exc

            with local_path.open("rb") as body:
                client.put_object(
                    Bucket=COS_BUCKET,
                    Key=key,
                    Body=body,
                    EnableMD5=True,
                    ContentLength=str(local_path.stat().st_size),
                    ContentType=content_type,
                    CacheControl=IMMUTABLE_CACHE,
                    Metadata={"x-cos-meta-sha256": file_sha, "x-cos-forbid-overwrite": "true"},
                )
            uploaded_keys.append(key)

    verifier = _verify_public_https if public_verify is None else public_verify
    verifier(setup_url(version), setup.stat().st_size, sha256_upper)

    if stage_only:
        return uploaded_keys

    mutable_uploads = [
        (download_html, f"{COS_PREFIX}/download.html", "text/html; charset=utf-8"),
        (latest_json, latest_key, "application/json; charset=utf-8"),
    ]
    for local_path, key, content_type in mutable_uploads:
        file_sha = sha256_file(local_path)
        with local_path.open("rb") as body:
            client.put_object(
                Bucket=COS_BUCKET,
                Key=key,
                Body=body,
                EnableMD5=True,
                ContentLength=str(local_path.stat().st_size),
                ContentType=content_type,
                CacheControl=LATEST_CACHE,
                Metadata={"x-cos-meta-sha256": file_sha},
            )
        uploaded_keys.append(key)

    return uploaded_keys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="差1点 签名校验、清单签发与腾讯云 COS 原子发布")
    parser.add_argument("--setup", type=Path, default=ROOT / "release" / f"{APP_NAME}_V{APP_VERSION}_Setup.exe")
    parser.add_argument("--private-key", type=Path, default=ROOT.parent / "publisher_private" / "update-signing-key.pem")
    parser.add_argument("--credentials", type=Path, default=ROOT.parent / "publisher_private" / "cos-credentials.dpapi")
    parser.add_argument("--repo-url", default=os.environ.get("CHAYIDIAN_REPO_URL", "https://github.com/riverliu1989-commits/chayidian"))
    parser.add_argument("--public-base-url", default=os.environ.get("CHAYIDIAN_PUBLIC_BASE_URL", ""))
    parser.add_argument("--notes-file", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="仅在本地生成发布文件与加白申诉单，不联网上传")
    parser.add_argument("--allow-unsigned", action="store_true", help="允许未进行 Authenticode 代码签名的包（仅限本地预演或内测）")
    phase = parser.add_mutually_exclusive_group()
    phase.add_argument("--stage-only", action="store_true", help="仅预上传带版本号目录，不切换 download.html 与 latest.json")
    phase.add_argument("--promote-only", action="store_true", help="仅校验已预传安装包并正式切换 download.html 与 latest.json")
    parser.add_argument("--copy-clipboard", action="store_true", help="将 360/WDSI 加白提交单写入系统剪贴板")
    parser.add_argument("--open-portals", action="store_true", help="在资源管理器选中安装包并打开 360/WDSI 申报页面")
    args = parser.parse_args(argv)

    setup = args.setup.resolve()
    if not setup.is_file():
        print(f"[FAIL] 找不到安装包：{setup}", file=sys.stderr)
        return 1
    if setup.name != f"{APP_NAME}_V{APP_VERSION}_Setup.exe":
        print(f"[FAIL] 安装包名称必须与当前版本 {APP_NAME} V{APP_VERSION} 一致：{setup.name}", file=sys.stderr)
        return 1

    try:
        sig = check_authenticode_signature(setup)
        if sig["status"] != "Valid":
            if not args.allow_unsigned:
                raise ReleasePublishError(
                    f"安全门禁拦截：安装包尚未通过正规代码签名（Authenticode Status={sig['status']}）。"
                    "请先从 SignPath 下载或本机签名安装包，或在本地预演时显式传入 --allow-unsigned。"
                )
            print(f"[WARN] 跳过代码签名拦截（Status={sig['status']}），仅限本地预演/内测。")
        else:
            print(f"[OK] Authenticode 代码签名有效：{sig['subject']}")

        notes = args.notes_file.read_text(encoding="utf-8-sig") if args.notes_file else ""
        envelope = sign_manifest(setup, args.private_key.resolve(), notes)
        hashes = file_hashes(setup)
        md5_upper = str(hashes["md5"])
        sha256_upper = str(hashes["sha256"])
        size_bytes = int(hashes["size"])
        download_url = setup_url(APP_VERSION)
        landing_download_url = _public_setup_url(APP_VERSION, args.public_base_url)
        contact_qr_uri = _image_data_uri(ROOT / "app" / "ui" / "contact-qr.png")

        inner_candidate = ROOT / "dist" / "windows" / LEGACY_APP_NAME / f"{LEGACY_APP_NAME}.exe"
        inner_info = None
        if inner_candidate.is_file():
            inner_info = {
                "name": inner_candidate.name,
                **file_hashes(inner_candidate),
                "signature": check_authenticode_signature(inner_candidate),
            }

        cloud_dir = (ROOT / "release" / "cloud" / f"V{APP_VERSION}").resolve()
        cloud_dir.mkdir(parents=True, exist_ok=True)
        latest_json = cloud_dir / "latest.json"
        latest_json.write_text(json.dumps(envelope, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        checksum_file = cloud_dir / f"{APP_NAME}_V{APP_VERSION}_SHA256.txt"
        checksum_file.write_text(f"{sha256_upper}  {setup.name}\n", encoding="utf-8")

        template_path = ROOT / "packaging" / "download_page_template.html"
        download_html = cloud_dir / "download.html"
        download_html.write_text(
            render_download_page(
                template_path,
                version=APP_VERSION,
                filename=setup.name,
                download_url=landing_download_url,
                sha256=sha256_upper,
                size_bytes=size_bytes,
                repo_url=args.repo_url,
                contact_qr_data_uri=contact_qr_uri,
            ),
            encoding="utf-8",
        )

        whitelist_file = cloud_dir / f"杀软加白提交单_V{APP_VERSION}.txt"
        whitelist_file.write_text(
            render_whitelist_submission(
                version=APP_VERSION,
                setup_name=setup.name,
                size_bytes=size_bytes,
                md5=md5_upper,
                sha256=sha256_upper,
                download_url=download_url,
                repo_url=args.repo_url,
                signer_status=sig["status"],
                signer_subject=sig["subject"],
                inner_info=inner_info,
            ),
            encoding="utf-8",
        )

        copied = copy_file_to_clipboard(whitelist_file) if args.copy_clipboard else False
        status = "prepared_offline" if args.dry_run else ("staged" if args.stage_only else ("promoted" if args.promote_only else "published"))
        result = {
            "status": status,
            "version": APP_VERSION,
            "md5": md5_upper,
            "sha256": sha256_upper,
            "size": size_bytes,
            "signature_status": sig["status"],
            "cloud_dir": str(cloud_dir),
            "latest_json": str(latest_json),
            "download_html": str(download_html),
            "whitelist_file": str(whitelist_file),
            "copied_to_clipboard": copied,
            "staged_setup_url": download_url,
            "landing_url": f"{RELEASE_URL}/download.html",
            "latest_url": f"{RELEASE_URL}/latest.json",
        }
        if not args.dry_run:
            credentials = _load_cos_credentials(args.credentials.resolve())
            result["uploaded_keys"] = _upload_to_cos(
                credentials=credentials,
                version=APP_VERSION,
                setup=setup,
                checksum_file=checksum_file,
                download_html=download_html,
                latest_json=latest_json,
                sha256_upper=sha256_upper,
                stage_only=args.stage_only,
                promote_only=args.promote_only,
            )

        if args.open_portals and not args.dry_run:
            open_submission_portals(setup)

        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ReleasePublishError, ValueError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
