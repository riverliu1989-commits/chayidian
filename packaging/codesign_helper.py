"""Windows Authenticode code signing helper for local and Inno Setup builds.

Supports signing inner PyInstaller executables, Inno Setup uninstallers, and
outer Setup installers via either:
- Windows Certificate Store SHA-1 thumbprint (--thumbprint / CODESIGN_THUMBPRINT),
  which works seamlessly with Certum SimplySign, USB tokens, or installed certs.
- PFX file (--pfx / CODESIGN_PFX_PATH and optional CODESIGN_PFX_PASSWORD).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_TIMESTAMP_URLS = (
    "http://time.certum.pl",
    "http://timestamp.digicert.com",
    "http://timestamp.sectigo.com",
)


class CodeSignError(RuntimeError):
    """Raised when signtool cannot be found or signing/verification fails."""


def find_signtool(explicit: str | Path | None = None) -> Path:
    """Locate Windows SDK signtool.exe (x64 preferred)."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env_tool = os.environ.get("CODESIGN_SIGNTOOL", "").strip()
    if env_tool:
        candidates.append(Path(env_tool))
    which_tool = shutil.which("signtool")
    if which_tool:
        candidates.append(Path(which_tool))
    for program_files in (
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("ProgramFiles", r"C:\Program Files"),
    ):
        kits_bin = Path(program_files) / "Windows Kits" / "10" / "bin"
        if kits_bin.is_dir():
            versions = sorted(kits_bin.glob("10.*/x64/signtool.exe"), reverse=True)
            candidates.extend(versions)
            x86_versions = sorted(kits_bin.glob("10.*/x86/signtool.exe"), reverse=True)
            candidates.extend(x86_versions)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise CodeSignError(
        "未找到 Windows SDK signtool.exe。请安装 Windows 10/11 SDK，"
        "或通过 --signtool / 环境变量 CODESIGN_SIGNTOOL 指定 signtool.exe 路径。"
    )


def check_authenticode(target: Path) -> dict[str, str]:
    """Return Authenticode status, signer subject, and thumbprint via PowerShell."""
    resolved = Path(target).resolve()
    if not resolved.is_file():
        return {"status": "NotFound", "subject": "", "thumbprint": ""}
    escaped = str(resolved).replace("'", "''")
    script = (
        "$ErrorActionPreference='Stop';"
        f"$sig=Get-AuthenticodeSignature -LiteralPath '{escaped}';"
        "@{Status=[string]$sig.Status;"
        "Subject=if($sig.SignerCertificate){[string]$sig.SignerCertificate.Subject}else{''};"
        "Thumbprint=if($sig.SignerCertificate){[string]$sig.SignerCertificate.Thumbprint}else{''}}"
        "|ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return {"status": "Unknown", "subject": "", "thumbprint": ""}
    info = json.loads(result.stdout.strip())
    return {
        "status": str(info.get("Status", "Unknown")),
        "subject": str(info.get("Subject", "")),
        "thumbprint": str(info.get("Thumbprint", "")),
    }


def sign_file(
    target: Path,
    *,
    thumbprint: str = "",
    pfx_path: str | Path = "",
    pfx_password: str = "",
    description: str = "",
    signtool_path: str | Path | None = None,
    timestamp_urls: tuple[str, ...] = DEFAULT_TIMESTAMP_URLS,
    runner=subprocess.run,
) -> dict[str, str]:
    """Sign a PE executable or installer with SHA-256 Authenticode and RFC3161 timestamp."""
    file_path = Path(target).resolve()
    if not file_path.is_file():
        raise CodeSignError(f"待签名文件不存在：{file_path}")

    thumb = (thumbprint or os.environ.get("CODESIGN_THUMBPRINT", "")).strip()
    pfx = str(pfx_path or os.environ.get("CODESIGN_PFX_PATH", "")).strip()
    password = pfx_password or os.environ.get("CODESIGN_PFX_PASSWORD", "")

    if thumb and pfx:
        raise CodeSignError("不可同时指定证书指纹（Thumbprint）与 PFX 文件，请二选一。")
    if not thumb and not pfx:
        raise CodeSignError("未配置代码签名证书：请传入 --thumbprint 或 --pfx（或设置环境变量）。")
    if pfx and not Path(pfx).is_file():
        raise CodeSignError(f"找不到 PFX 证书文件：{pfx}")

    signtool = find_signtool(signtool_path)
    base_cmd = [str(signtool), "sign", "/fd", "sha256"]
    if thumb:
        if os.environ.get("CODESIGN_MACHINE_STORE") == "1":
            base_cmd.extend(["/sha1", thumb, "/sm"])
        else:
            base_cmd.extend(["/sha1", thumb])
    else:
        base_cmd.extend(["/f", str(Path(pfx).resolve())])
        if password:
            base_cmd.extend(["/p", password])
    if description:
        base_cmd.extend(["/d", description])

    urls = tuple(url for url in timestamp_urls if url) or DEFAULT_TIMESTAMP_URLS
    last_error = ""
    for ts_url in urls:
        cmd = [*base_cmd, "/td", "sha256", "/tr", ts_url, str(file_path)]
        proc = runner(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
        if proc.returncode == 0:
            return {"status": "Signed", "timestamp_url": ts_url, "file": str(file_path)}
        stderr = (proc.stderr or proc.stdout or "").strip()
        last_error = stderr[:400] if stderr else f"exit code {proc.returncode}"
    raise CodeSignError(f"代码签名失败（已尝试 {len(urls)} 个时间戳服务器）：{last_error}")


def build_inno_signtool_param(
    script_path: Path,
    *,
    thumbprint: str = "",
    pfx_path: str | Path = "",
    description: str = "",
    python_exe: str = sys.executable,
) -> str:
    """Build ISCC `/S` SignTool parameter without leaking PFX password on CLI."""
    parts = [f'"{python_exe}"', "-B", "-X", "utf8", f'"{Path(script_path).resolve()}"', "sign", "--file", "$f"]
    if thumbprint:
        parts.extend(["--thumbprint", thumbprint])
    elif pfx_path:
        parts.extend(["--pfx", str(Path(pfx_path).resolve())])
    if description:
        parts.extend(["--description", description])
    return "byparam=" + " ".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Windows Authenticode 代码签名辅助工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p_sign = sub.add_parser("sign", help="签名单个 .exe 文件")
    p_sign.add_argument("--file", type=Path, required=True)
    p_sign.add_argument("--thumbprint", default="")
    p_sign.add_argument("--pfx", default="")
    p_sign.add_argument("--description", default="")
    p_sign.add_argument("--signtool", default="")
    p_sign.add_argument("--timestamp-url", default="")

    p_verify = sub.add_parser("verify", help="检查文件 Authenticode 签名状态")
    p_verify.add_argument("--file", type=Path, required=True)
    p_verify.add_argument("--require-valid", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "sign":
            urls = (args.timestamp_url,) if args.timestamp_url else DEFAULT_TIMESTAMP_URLS
            res = sign_file(
                args.file,
                thumbprint=args.thumbprint,
                pfx_path=args.pfx,
                description=args.description,
                signtool_path=args.signtool or None,
                timestamp_urls=urls,
            )
            info = check_authenticode(args.file)
            res.update(info)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        info = check_authenticode(args.file)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        if args.require_valid and info["status"] != "Valid":
            return 2
        return 0
    except CodeSignError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
