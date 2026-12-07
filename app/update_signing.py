from __future__ import annotations

import base64
import binascii
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.runtime_paths import RESOURCE_ROOT
from app.version import LEGACY_APP_NAME


MAX_INSTALLER_SIZE = 1024 * 1024 * 1024
MAX_MANIFEST_SIZE = 64 * 1024
PUBLIC_KEYS_PATH = RESOURCE_ROOT / "app" / "config" / "update_public_keys.json"
_VERSION_PATTERN = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", re.ASCII)
_KEY_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,64}", re.ASCII)
_CONTROL_PATTERN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class UpdateSignatureError(ValueError):
    """An update cannot be authenticated safely."""


def canonical_payload(payload: dict) -> bytes:
    try:
        return json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError, OverflowError, RecursionError) as error:
        raise UpdateSignatureError("更新发布信息格式不正确，已停止更新。") from error


def _decode_base64(value: object, expected_size: int) -> bytes:
    try:
        if not isinstance(value, str):
            raise ValueError("not text")
        result = base64.b64decode(value, validate=True)
        if len(result) != expected_size:
            raise ValueError("wrong size")
        return result
    except (ValueError, binascii.Error) as error:
        raise UpdateSignatureError("更新签名或发布公钥格式不正确，已停止更新。") from error


def _reject_constant(value: str):
    raise ValueError(value)


def read_manifest_file(path: Path) -> dict:
    try:
        with Path(path).open("rb") as handle:
            content = handle.read(MAX_MANIFEST_SIZE + 1)
        if len(content) > MAX_MANIFEST_SIZE:
            raise ValueError("too large")
        envelope = json.loads(content.decode("utf-8-sig"), parse_constant=_reject_constant)
        if not isinstance(envelope, dict):
            raise ValueError("not object")
        return envelope
    except (OSError, ValueError, UnicodeError, RecursionError) as error:
        raise UpdateSignatureError("没有找到有效的更新签名文件，请取得完整的新版更新包。") from error


def load_trusted_keys() -> dict[str, str]:
    try:
        data = read_manifest_file(PUBLIC_KEYS_PATH)
        keys = data.get("keys")
        if not isinstance(keys, dict) or not keys:
            raise ValueError("no trusted keys")
        for key_id, public_key in keys.items():
            if not isinstance(key_id, str) or not _KEY_ID_PATTERN.fullmatch(key_id):
                raise ValueError("invalid key id")
            _decode_base64(public_key, 32)
        return keys
    except (ValueError, OSError) as error:
        raise UpdateSignatureError("尚未配置有效的更新发布公钥，已停止更新。请联系软件发布者。") from error


def _utc_timestamp(value: object) -> datetime:
    try:
        if not isinstance(value, str) or len(value) > 40:
            raise ValueError("invalid timestamp")
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if timestamp.tzinfo is None or timestamp.utcoffset().total_seconds() != 0:
            raise ValueError("timestamp must be UTC")
        return timestamp
    except (ValueError, AttributeError, OverflowError) as error:
        raise UpdateSignatureError("更新发布时间格式不正确，已停止更新。") from error


def verify_signed_manifest(
    envelope: dict,
    *,
    trusted_keys: dict | None = None,
    now: datetime | None = None,
) -> dict:
    if not isinstance(envelope, dict) or not isinstance(envelope.get("payload"), dict):
        raise UpdateSignatureError("更新签名文件格式不正确，已停止更新。")
    payload = envelope["payload"]
    key_id = envelope.get("key_id")
    if not isinstance(key_id, str) or not _KEY_ID_PATTERN.fullmatch(key_id):
        raise UpdateSignatureError("更新发布者身份无效，已停止更新。")
    keys = load_trusted_keys() if trusted_keys is None else trusted_keys
    if not isinstance(keys, dict) or key_id not in keys:
        raise UpdateSignatureError("无法确认更新发布者身份，已停止更新。")
    try:
        key = Ed25519PublicKey.from_public_bytes(_decode_base64(keys[key_id], 32))
        key.verify(_decode_base64(envelope.get("signature"), 64), canonical_payload(payload))
    except (InvalidSignature, ValueError) as error:
        raise UpdateSignatureError("更新发布签名校验失败，文件可能已被修改。") from error

    if type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
        raise UpdateSignatureError("不支持此更新发布信息格式，已停止更新。")
    # Existing clients identify this update channel by the original product name.
    if payload.get("product_name") != LEGACY_APP_NAME:
        raise UpdateSignatureError("更新签名中的软件名称不正确，已停止更新。")
    version = payload.get("version")
    if not isinstance(version, str) or len(version) > 32 or not _VERSION_PATTERN.fullmatch(version):
        raise UpdateSignatureError("更新签名中的版本号不正确，已停止更新。")
    if payload.get("filename") != f"{LEGACY_APP_NAME}_V{version}_Setup.exe":
        raise UpdateSignatureError("更新签名中的安装包文件名不正确，已停止更新。")
    digest = payload.get("sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9A-Fa-f]{64}", digest, re.ASCII):
        raise UpdateSignatureError("更新签名中的安装包校验值不正确，已停止更新。")
    size = payload.get("size")
    if type(size) is not int or not 1 <= size <= MAX_INSTALLER_SIZE:
        raise UpdateSignatureError("更新签名中的安装包大小不正确，已停止更新。")
    notes = payload.get("notes")
    if not isinstance(notes, str) or len(notes) > 2000 or _CONTROL_PATTERN.search(notes):
        raise UpdateSignatureError("更新说明格式不正确，已停止更新。")
    download_url = payload.get("download_url")
    if not isinstance(download_url, str) or len(download_url) > 4096:
        raise UpdateSignatureError("更新下载地址格式不正确，已停止更新。")
    if download_url:
        try:
            parsed = urlsplit(download_url)
            if (
                parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.fragment or parsed.port not in (None, 443)
                or "\\" in download_url or any(character.isspace() for character in download_url)
                or _CONTROL_PATTERN.search(download_url)
            ):
                raise ValueError("invalid https URL")
        except ValueError as error:
            raise UpdateSignatureError("更新下载地址必须为安全的 HTTPS 地址，已停止更新。") from error
    published_at = _utc_timestamp(payload.get("published_at"))
    expires_at = _utc_timestamp(payload.get("expires_at"))
    checked_at = now if now is not None else datetime.now(timezone.utc)
    if checked_at.tzinfo is None:
        raise UpdateSignatureError("无法确认当前时间，已停止更新。")
    if published_at > checked_at or expires_at <= published_at or expires_at <= checked_at:
        raise UpdateSignatureError("更新发布信息尚未生效或已经过期，请取得新的更新包。")
    return dict(payload)
