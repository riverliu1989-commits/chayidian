"""Validate, stage, and launch verified Windows update installers."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from app.update_signing import (
    MAX_INSTALLER_SIZE,
    UpdateSignatureError,
    read_manifest_file,
    verify_signed_manifest,
)
from app.version import APP_NAME, APP_VERSION, LEGACY_APP_NAME


class UpdatePackageError(ValueError):
    """An update package is missing, invalid, damaged, or not newer."""


@dataclass(frozen=True)
class UpdatePackage:
    source_path: Path
    version: str
    version_label: str
    sha256: str
    size: int
    staged_path: Path | None = None
    signed_manifest: dict | None = None


def parse_version(value: str) -> tuple[int, int, int, int]:
    text = str(value).strip()
    if text[:1].lower() == "v":
        text = text[1:]
    parts = text.split(".")
    if not 1 <= len(parts) <= 4 or any(not part.isdigit() for part in parts):
        raise UpdatePackageError(f"无法识别版本号：{value}")
    numbers = [int(part) for part in parts]
    return tuple((numbers + [0, 0, 0, 0])[:4])  # type: ignore[return-value]


def normalized_version(value: str) -> str:
    numbers = list(parse_version(value))
    while len(numbers) > 3 and numbers[-1] == 0:
        numbers.pop()
    return ".".join(str(number) for number in numbers)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def read_windows_version_info(path: Path) -> dict[str, str]:
    if os.name != "nt":
        raise UpdatePackageError("软件更新安装包只能在 Windows 中检查。")
    try:
        import win32api

        translations = win32api.GetFileVersionInfo(
            str(path), r"\VarFileInfo\Translation"
        )
        result: dict[str, str] = {}
        for language, codepage in translations:
            prefix = rf"\StringFileInfo\{language:04X}{codepage:04X}"
            for key in ("ProductName", "ProductVersion", "FileVersion"):
                if result.get(key):
                    continue
                try:
                    value = win32api.GetFileVersionInfo(str(path), f"{prefix}\\{key}")
                except Exception:
                    continue
                if str(value).strip():
                    result[key] = str(value).strip()
        return result
    except UpdatePackageError:
        raise
    except Exception as error:
        raise UpdatePackageError("无法读取安装包信息，请重试下载新版安装包。") from error


def manifest_path_for(setup_path: Path, version_label: str) -> Path:
    return setup_path.with_name(f"{LEGACY_APP_NAME}_{version_label}_manifest.json")


def checksum_path_for(setup_path: Path, version_label: str) -> Path:
    return setup_path.with_name(f"{LEGACY_APP_NAME}_{version_label}_SHA256.txt")


def _atomic_write_text(path: Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.part")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _verified_package_payload(package: UpdatePackage, path: Path) -> dict:
    try:
        payload = verify_signed_manifest(package.signed_manifest)
    except UpdateSignatureError as error:
        raise UpdatePackageError(str(error)) from error
    if (
        normalized_version(payload["version"]) != package.version
        or package.version_label != f"V{package.version}"
        or payload["filename"] != path.name
        or payload["sha256"].upper() != package.sha256
        or payload["size"] != package.size
    ):
        raise UpdatePackageError("安装包与发布签名不匹配，已停止更新。")
    if path.stat().st_size != payload["size"]:
        raise UpdatePackageError("安装包大小校验失败，已停止更新。")
    return payload


def validate_update_package(
    setup_path: Path,
    *,
    current_version: str = APP_VERSION,
    version_info_reader=None,
    expected_envelope: dict | None = None,
) -> UpdatePackage:
    path = Path(setup_path).resolve()
    if not path.is_file() or path.suffix.casefold() != ".exe":
        raise UpdatePackageError("更新安装包缺失或格式不正确。")

    reader = read_windows_version_info if version_info_reader is None else version_info_reader
    info = reader(path)
    product_name = str(info.get("ProductName", "")).strip()
    if product_name not in {APP_NAME, LEGACY_APP_NAME}:
        raise UpdatePackageError("下载的文件不是差1点安装包，已停止更新。")
    raw_version = str(info.get("ProductVersion") or info.get("FileVersion") or "")
    version = normalized_version(raw_version)
    if parse_version(version) <= parse_version(current_version):
        raise UpdatePackageError(
            f"安装包版本为 V{version}，不高于当前版本 V{normalized_version(current_version)}。"
        )

    version_label = f"V{version}"
    signed_manifest = (
        expected_envelope
        if expected_envelope is not None
        else read_manifest_file(manifest_path_for(path, version_label))
    )
    try:
        payload = verify_signed_manifest(signed_manifest)
    except UpdateSignatureError as error:
        raise UpdatePackageError(str(error)) from error
    if payload["filename"] != path.name or normalized_version(payload["version"]) != version:
        raise UpdatePackageError("更新签名与安装包名称或版本不匹配，已停止更新。")
    size = path.stat().st_size
    if not 1 <= size <= MAX_INSTALLER_SIZE or size != payload["size"]:
        raise UpdatePackageError("安装包大小校验失败，文件可能不完整或已被修改。")
    expected_sha256 = payload["sha256"].upper()
    actual_sha256 = sha256_file(path)
    if actual_sha256 != expected_sha256:
        raise UpdatePackageError("安装包 SHA-256 校验失败，文件可能不完整或已被修改。")

    return UpdatePackage(
        source_path=path,
        version=version,
        version_label=version_label,
        sha256=actual_sha256,
        size=size,
        signed_manifest=signed_manifest,
    )


def stage_update_package(package: UpdatePackage, update_root: Path) -> UpdatePackage:
    import shutil

    _verified_package_payload(package, package.source_path)
    target_dir = Path(update_root) / package.version_label
    target_dir.mkdir(parents=True, exist_ok=True)
    destination = target_dir / package.source_path.name
    if not destination.is_file() or sha256_file(destination) != package.sha256:
        temporary = target_dir / f".{package.source_path.name}.{uuid4().hex}.part"
        try:
            shutil.copy2(package.source_path, temporary)
            if sha256_file(temporary) != package.sha256:
                raise UpdatePackageError("安装包保存到本机后校验失败，请重新下载。")
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
    _atomic_write_text(
        manifest_path_for(destination, package.version_label),
        json.dumps(package.signed_manifest, ensure_ascii=False, indent=2, allow_nan=False),
    )
    _atomic_write_text(
        checksum_path_for(destination, package.version_label),
        f"{package.sha256}  {destination.name}\n",
    )
    return replace(package, staged_path=destination)


def prepare_update_package(
    setup_path: Path,
    update_root: Path,
    *,
    current_version: str = APP_VERSION,
    version_info_reader=None,
    expected_envelope: dict | None = None,
) -> UpdatePackage:
    package = validate_update_package(
        setup_path,
        current_version=current_version,
        version_info_reader=version_info_reader,
        expected_envelope=expected_envelope,
    )
    return stage_update_package(package, update_root)


def find_staged_update(
    update_root: Path,
    expected_envelope: dict,
    *,
    current_version: str = APP_VERSION,
    version_info_reader=None,
) -> UpdatePackage | None:
    """Return an already-downloaded update only if it matches the signed manifest."""
    try:
        payload = verify_signed_manifest(expected_envelope)
    except UpdateSignatureError:
        return None
    version = normalized_version(payload["version"])
    if parse_version(version) <= parse_version(current_version):
        return None
    candidate = Path(update_root) / f"V{version}" / payload["filename"]
    if not candidate.is_file():
        return None
    try:
        package = validate_update_package(
            candidate,
            current_version=current_version,
            version_info_reader=version_info_reader,
            expected_envelope=expected_envelope,
        )
    except (OSError, UpdatePackageError):
        return None
    return replace(package, staged_path=candidate.resolve())


def launch_update_installer(package: UpdatePackage) -> subprocess.Popen[bytes]:
    if package.staged_path is None or not package.staged_path.is_file():
        raise UpdatePackageError("本机更新缓存中的安装包不存在，请重新下载。")
    _verified_package_payload(package, package.staged_path)
    if sha256_file(package.staged_path) != package.sha256:
        raise UpdatePackageError("本机更新缓存校验失败，请重新下载安装包。")
    return subprocess.Popen(
        [str(package.staged_path), "/SP-", "/CLOSEAPPLICATIONS", "/NORESTART"],
        cwd=str(package.staged_path.parent),
        close_fds=True,
    )
