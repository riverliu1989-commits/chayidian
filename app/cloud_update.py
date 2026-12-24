"""Check the product's signed release list on request."""
from __future__ import annotations

import ctypes
import json
import re
import ssl
import sys
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener

from app.update_signing import MAX_MANIFEST_SIZE, verify_signed_manifest
from app.version import APP_VERSION, LEGACY_APP_NAME


RELEASE_URL = "https://fcstudio-chailv-updates-1349434946.cos.ap-guangzhou.myqcloud.com/releases/chayidian"
LEGACY_VERSION = "1.3.0"
REQUEST_TIMEOUT = 10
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


def _open(url: str, *, method: str = "GET"):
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
        request, timeout=REQUEST_TIMEOUT
    )


def _fetch_manifest() -> bytes:
    deadline = time.monotonic() + REQUEST_TIMEOUT
    with _open(f"{RELEASE_URL}/latest.json") as response:
        if response.status != 200 or response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise UpdateCheckError("更新服务器返回的数据格式不受支持。")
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


def _confirm_legacy_release() -> None:
    with _open(setup_url(LEGACY_VERSION), method="HEAD") as response:
        digest = response.headers.get("x-cos-meta-sha256", "")
        size = int(response.headers.get("Content-Length", "0"))
        if response.status != 200 or size <= 0 or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            raise UpdateCheckError("无法确认云端最新版本，请稍后重试。")


def check_for_update() -> dict | None:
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
    return envelope if _version_parts(release["version"]) > _version_parts(APP_VERSION) else None


def verified_download_url(envelope: dict) -> str:
    return _verified_release(envelope)["download_url"]
