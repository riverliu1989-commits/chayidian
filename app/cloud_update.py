"""Check, download, and verify the product's signed release on request."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import ssl
import sys
import tempfile
import time
from dataclasses import replace
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
from typing import BinaryIO
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from uuid import uuid4

from app.software_update import (
    UpdatePackage,
    UpdatePackageError,
    find_staged_update,
    normalized_version,
    parse_version,
    prepare_update_package,
    read_windows_version_info,
)
from app.update_signing import MAX_INSTALLER_SIZE, MAX_MANIFEST_SIZE, verify_signed_manifest
from app.version import APP_VERSION, LEGACY_APP_NAME


RELEASE_URL = "https://fcstudio-chailv-updates-1349434946.cos.ap-guangzhou.myqcloud.com/releases/chayidian"
LEGACY_VERSION = "1.3.0"
REQUEST_TIMEOUT = 10
DOWNLOAD_TIMEOUT_SECONDS = 300
_STATE_FILENAME = "cloud_update_state.json"
_APPMODEL_ERROR_NO_PACKAGE = 15700
_ERROR_INSUFFICIENT_BUFFER = 122


def is_msix_packaged() -> bool:
    """Return True when running inside a Microsoft Store / MSIX package."""
    if sys.platform != "win32":
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        length = ctypes.c_uint32(0)
        rc = int(kernel32.GetCurrentPackageFullName(ctypes.byref(length), None))
        return rc in (0, _ERROR_INSUFFICIENT_BUFFER)
    except Exception:
        return False


class UpdateCheckError(ValueError):
    """The latest release could not be confirmed."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def setup_url(version: str) -> str:
    filename = quote(f"{LEGACY_APP_NAME}_V{version}_Setup.exe")
    return f"{RELEASE_URL}/{version}/{filename}"


def _open(url: str, *, method: str = "GET", timeout: float = REQUEST_TIMEOUT):
    if not url.startswith("https://"):
        raise UpdateCheckError("更新服务连接必须使用安全的 HTTPS 协议。")
    tls_context = ssl.create_default_context()
    tls_context.minimum_version = ssl.TLSVersion.TLSv1_2
    request = Request(url, method=method, headers={
        "Accept-Encoding": "identity",
        "Cache-Control": "no-cache",
        "User-Agent": "Chayidian-Update",
    })
    return build_opener(_NoRedirect(), HTTPSHandler(context=tls_context)).open(
        request, timeout=timeout
    )


def _fetch_manifest() -> bytes:
    deadline = time.monotonic() + REQUEST_TIMEOUT
    url = f"{RELEASE_URL}/latest.json"
    with _open(url) as response:
        if response.status != 200 or response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise UpdateCheckError("更新服务器返回的数据格式不受支持。")
        if response.geturl() != url:
            raise UpdateCheckError("更新服务器要求跳转地址，已停止联网操作。")
        content = bytearray()
        while len(content) <= MAX_MANIFEST_SIZE:
            block = response.read1(MAX_MANIFEST_SIZE + 1 - len(content))
            if time.monotonic() >= deadline:
                raise UpdateCheckError("检查更新超时，请稍后重试。")
            if not block:
                return bytes(content)
            content.extend(block)
        raise UpdateCheckError("更新发布清单大小异常。")


def _verified_release(envelope: dict) -> dict:
    try:
        release = verify_signed_manifest(envelope)
    except (ValueError, RecursionError) as error:
        raise UpdateCheckError("无法核验更新发布信息，请稍后重试。") from error
    if release["download_url"] != setup_url(release["version"]):
        raise UpdateCheckError("更新安装包地址与差1点发布地址不一致。")
    return release


def _version_parts(version: str) -> tuple[int, ...]:
    return tuple(map(int, version.split(".")))


def _read_state_file(path: Path) -> dict:
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_MANIFEST_SIZE + 1)
        if len(data) > MAX_MANIFEST_SIZE:
            raise UpdateCheckError("本机更新记录大小异常，已停止更新。")
        state = json.loads(data.decode("utf-8-sig"))
    except UpdateCheckError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError) as error:
        raise UpdateCheckError("无法读取本机更新记录，已停止更新。") from error
    if not isinstance(state, dict) or not isinstance(state.get("version"), str):
        raise UpdateCheckError("本机更新记录不完整，已停止更新。")
    return state


def _remember_manifest(payload: dict, update_root: Path) -> None:
    root = Path(update_root)
    state_path = root / _STATE_FILENAME
    identity = {key: payload[key] for key in ("product_name", "version", "filename", "size", "sha256")}
    identity["sha256"] = identity["sha256"].lower()
    fingerprint = hashlib.sha256(
        json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    offered_time = datetime.fromisoformat(payload["published_at"].replace("Z", "+00:00"))
    next_state = {
        "version": payload["version"],
        "identity_sha256": fingerprint,
        "published_at": offered_time.isoformat(),
    }
    if state_path.exists():
        state = _read_state_file(state_path)
        try:
            previous = parse_version(state["version"])
            previous_time = datetime.fromisoformat(state["published_at"])
            if previous_time.tzinfo is None or not re.fullmatch(r"[a-f0-9]{64}", str(state["identity_sha256"])):
                raise ValueError("invalid update record")
        except (KeyError, TypeError, ValueError) as error:
            raise UpdateCheckError("本机更新记录无效，已停止更新。") from error
        offered = parse_version(payload["version"])
        if offered < previous:
            raise UpdateCheckError("服务器提供的更新版本早于已发现版本，已停止更新。")
        if offered_time < previous_time:
            raise UpdateCheckError("更新发布信息早于已核准记录，已停止更新。")
        if offered == previous:
            if state["identity_sha256"] != fingerprint:
                raise UpdateCheckError("同一版本的安装包身份发生变化，已停止更新。")
            if state == next_state:
                return
    temporary = root / f".{_STATE_FILENAME}.{uuid4().hex}.part"
    try:
        root.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(next_state), encoding="utf-8")
        os.replace(temporary, state_path)
    except OSError as error:
        raise UpdateCheckError("无法保存本机更新记录，请检查本机目录权限。") from error
    finally:
        temporary.unlink(missing_ok=True)


def _stream_download(
    url: str,
    *,
    sink: BinaryIO,
    expected_size: int,
    total_seconds: float = DOWNLOAD_TIMEOUT_SECONDS,
) -> str:
    if not 1 <= expected_size <= MAX_INSTALLER_SIZE:
        raise UpdateCheckError("更新安装包大小超过允许范围。")
    deadline = time.monotonic() + total_seconds
    digest = hashlib.sha256()
    received = 0
    try:
        with _open(url, timeout=min(REQUEST_TIMEOUT, total_seconds)) as response:
            if response.status != 200:
                raise UpdateCheckError("更新服务器返回异常，下载未完成。")
            if response.geturl() != url:
                raise UpdateCheckError("更新服务器要求跳转地址，已停止下载。")
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise UpdateCheckError("更新服务器返回的数据格式不受支持。")
            declared_size = response.headers.get("Content-Length")
            if declared_size is not None:
                try:
                    length = int(declared_size)
                except (TypeError, ValueError) as error:
                    raise UpdateCheckError("更新服务器返回的数据大小不正确。") from error
                if length != expected_size:
                    raise UpdateCheckError("更新安装包大小与发布信息不符。")
            read = getattr(response, "read1", None) or response.read
            while True:
                if time.monotonic() >= deadline:
                    raise UpdateCheckError("下载新版安装包超时，请稍后重试。")
                block = read(min(64 * 1024, expected_size - received + 1))
                if time.monotonic() >= deadline:
                    raise UpdateCheckError("下载新版安装包超时，请稍后重试。")
                if not block:
                    break
                received += len(block)
                if received > expected_size:
                    raise UpdateCheckError("下载的数据超过发布信息声明的大小。")
                digest.update(block)
                sink.write(block)
    except UpdateCheckError:
        raise
    except HTTPError as error:
        error.close()
        if 300 <= error.code < 400:
            raise UpdateCheckError("更新服务器要求跳转地址，已停止下载。") from error
        raise UpdateCheckError("下载新版安装包失败，请稍后重试。") from error
    except (OSError, HTTPException, ValueError) as error:
        raise UpdateCheckError("无法连接更新服务器或下载中断，请检查网络后重试。") from error
    if received != expected_size:
        raise UpdateCheckError("安装包下载不完整，请稍后重试。")
    return digest.hexdigest().upper()


def _confirm_legacy_release() -> None:
    with _open(setup_url(LEGACY_VERSION), method="HEAD") as response:
        digest = response.headers.get("x-cos-meta-sha256", "")
        size = int(response.headers.get("Content-Length", "0"))
        if response.status != 200 or size <= 0 or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            raise UpdateCheckError("无法确认云端最新版本，请稍后重试。")


def check_for_update(*, update_root: Path | None = None) -> dict | None:
    if is_msix_packaged():
        # Microsoft Store manages updates for MSIX-packaged installs.
        return None
    try:
        try:
            content = _fetch_manifest()
        except HTTPError as error:
            error.close()
            if error.code != 404 or _version_parts(APP_VERSION) < _version_parts(LEGACY_VERSION):
                raise
            # Releases before the signed list only hosted a setup and checksum.
            _confirm_legacy_release()
            return None
    except HTTPError as error:
        error.close()
        if 300 <= error.code < 400:
            raise UpdateCheckError("更新服务器要求跳转地址，已停止联网操作。") from error
        raise UpdateCheckError("暂时无法检查更新，请稍后重试。") from error
    except UpdateCheckError:
        raise
    except (OSError, HTTPException, ValueError) as error:
        raise UpdateCheckError("无法连接更新服务器，请检查网络后重试。") from error
    try:
        envelope = json.loads(content.decode("utf-8-sig"))
    except (ValueError, RecursionError) as error:
        raise UpdateCheckError("更新发布清单格式不正确。") from error
    release = _verified_release(envelope)
    if update_root is not None:
        _remember_manifest(release, update_root)
    return envelope if parse_version(release["version"]) > parse_version(APP_VERSION) else None


def download_update_package(
    envelope: dict,
    update_root: Path,
    *,
    current_version: str = APP_VERSION,
    version_info_reader=None,
) -> UpdatePackage:
    if is_msix_packaged():
        raise UpdateCheckError("微软商店版由 Microsoft Store 自动管理更新。")
    payload = _verified_release(envelope)
    if parse_version(payload["version"]) <= parse_version(current_version):
        raise UpdateCheckError("该更新版本不高于当前软件版本。")
    root = Path(update_root)
    _remember_manifest(payload, root)
    cached = find_staged_update(
        root,
        envelope,
        current_version=current_version,
        version_info_reader=version_info_reader,
    )
    if cached is not None:
        return cached
    try:
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="cloud-download-", dir=root) as directory:
            setup = Path(directory) / payload["filename"]
            part = setup.with_suffix(".exe.part")
            with part.open("wb") as target:
                actual_sha256 = _stream_download(
                    payload["download_url"],
                    sink=target,
                    expected_size=payload["size"],
                )
            if actual_sha256 != payload["sha256"].upper():
                raise UpdateCheckError("安装包完整性校验失败，请重新下载。")
            os.replace(part, setup)
            package = prepare_update_package(
                setup,
                root,
                current_version=current_version,
                version_info_reader=version_info_reader,
                expected_envelope=envelope,
            )
            if package.version != normalized_version(payload["version"]):
                raise UpdateCheckError("安装包内的软件版本与更新信息不一致。")
            if package.staged_path is None:
                raise UpdateCheckError("更新安装包未能保存到本机。")
            return replace(package, source_path=package.staged_path)
    except UpdateCheckError:
        raise
    except UpdatePackageError as error:
        raise UpdateCheckError(str(error)) from error
    except OSError as error:
        raise UpdateCheckError("无法保存更新安装包，请检查磁盘空间和目录权限。") from error


def verified_download_url(envelope: dict) -> str:
    return _verified_release(envelope)["download_url"]
