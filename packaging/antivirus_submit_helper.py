"""Generate per-version 360 & Microsoft WDSI whitelisting forms and open portals."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import webbrowser
from pathlib import Path

PACKAGING_DIR = Path(__file__).resolve().parent
ROOT = PACKAGING_DIR.parent
for _path in (str(PACKAGING_DIR), str(ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from app.cloud_update import setup_url  # noqa: E402
from app.version import APP_NAME, APP_VERSION  # noqa: E402
from codesign_helper import check_authenticode  # noqa: E402

PORTAL_URLS = (
    "https://open.soft.360.cn/report.php",
    "https://www.microsoft.com/en-us/wdsi/filesubmission",
    "https://www.virustotal.com/gui/home/upload",
)


def file_hashes(path: Path) -> dict[str, object]:
    """Compute byte size, uppercase MD5, and uppercase SHA-256."""
    resolved = Path(path).resolve()
    md5_hash = hashlib.md5()
    sha256_hash = hashlib.sha256()
    size = 0
    with resolved.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            size += len(chunk)
            md5_hash.update(chunk)
            sha256_hash.update(chunk)
    return {
        "size": size,
        "md5": md5_hash.hexdigest().upper(),
        "sha256": sha256_hash.hexdigest().upper(),
    }


def render_whitelist_submission(
    *,
    version: str,
    setup_name: str,
    size_bytes: int,
    md5: str,
    sha256: str,
    download_url: str,
    repo_url: str,
    signer_status: str,
    signer_subject: str,
    inner_info: dict[str, object] | None = None,
) -> str:
    """Render 360 + Microsoft WDSI + Huorong ready-to-paste submission form."""
    repo = repo_url.rstrip("/")
    is_signed = signer_status == "Valid"
    if is_signed:
        sign_note = signer_subject or "有效 Authenticode 代码签名"
        wdsi_signing_desc = "Authenticode-signed"
        cn_pkg_label = "签名安装包"
    else:
        sign_note = "尚未进行 Authenticode 代码签名（当前提供开源仓库、GitHub Actions 透明构建与 MD5/SHA-256 校验）"
        wdsi_signing_desc = "unsigned (no Authenticode certificate yet; open-source build with SHA-256 checksum)"
        cn_pkg_label = "安装包"
    if isinstance(inner_info, dict):
        inner_sig = inner_info.get("signature") or {}
        inner_line = (
            f"内层主程序：{inner_info.get('name', '差一点.exe')} | MD5：{inner_info.get('md5', '')} | "
            f"签名：{inner_sig.get('status', 'Unknown')} ({inner_sig.get('subject') or '无'})"
        )
    else:
        inner_line = "内层主程序：差一点.exe（随安装包封装）"

    return (
        f"============================================================\n"
        f"「{APP_NAME}」V{version} 360 与 SmartScreen 预发布加白提交单\n"
        f"============================================================\n"
        f"安装包：{setup_name}\n"
        f"大小：{size_bytes:,} 字节\n"
        f"MD5（360 官网申报必填）：{md5}\n"
        f"SHA-256：{sha256}\n"
        f"签名状态：{signer_status}（{sign_note}）\n"
        f"{inner_line}\n"
        f"COS 更新直链：{download_url}\n"
        f"GitHub 开源仓库：{repo}\n"
        f"\n"
        f"------------------------------------------------------------\n"
        f"【1】Microsoft Defender / SmartScreen（https://www.microsoft.com/en-us/wdsi/filesubmission）\n"
        f"身份选：Software developer | 产品选：Microsoft Defender SmartScreen\n"
        f"------------------------------------------------------------\n"
        f"Submitting our open-source (Apache-2.0), {wdsi_signing_desc} Windows desktop installer "
        f'"{setup_name}" (Chayidian v{version}) for proactive SmartScreen reputation and false-positive verification.\n\n'
        f"Authenticode status: {signer_status}"
        + (f" ({signer_subject})\n" if is_signed and signer_subject else "\n")
        + f"Repository & transparent GitHub Actions build logs:\n"
        f"{repo}\n\n"
        f"MD5: {md5}\n"
        f"SHA-256: {sha256}\n"
        f"Download URL: {download_url}\n\n"
        f"Technical details:\n"
        f"- Packaged with Python 3.13 + PyInstaller (unpacked/no UPX) + Inno Setup 6 "
        f"(PrivilegesRequired=lowest, SolidCompression=no).\n"
        f"- Processes local domestic travel PDFs/OFDs and receipt images offline using bundled "
        f"RapidOCR (ONNX Runtime) models to generate editable Excel claim sheets and print-ready PDFs.\n"
        f"- Zero telemetry, zero document upload, no persistence/background service. Only performs a "
        f"read-only HTTPS GET check against a static Ed25519-signed version manifest (latest.json) "
        f"on Tencent Cloud COS when checking for updates, and downloads the installer over HTTPS "
        f"(TLS 1.2+, redirects disabled) inside the app only after explicit user confirmation.\n\n"
        f"------------------------------------------------------------\n"
        f"【2】360 安全认证 / 误报申诉（https://open.soft.360.cn/report.php | https://fuwu.360.cn/shensu/putong）\n"
        f"    火绒安全论坛（https://bbs.huorong.cn/forum-59-1.html）| 腾讯电脑管家误报申诉\n"
        f"------------------------------------------------------------\n"
        f"【开发者主动报备 / 开源软件白名单申请】\n"
        f"软件名称：{APP_NAME}（Chayidian）V{version}\n"
        f"开源协议与源码仓库：Apache-2.0 开源免费软件，完整源码与构建流水线公开于 {repo}\n"
        f"数字签名状态：{signer_status}（{sign_note}）\n"
        f"安装包文件名：{setup_name}\n"
        f"安装包大小：{size_bytes:,} 字节\n"
        f"安装包 MD5：{md5}\n"
        f"安装包 SHA-256：{sha256}\n"
        f"官方下载地址：{download_url}\n\n"
        f"技术架构与安全行为说明：\n"
        f"1. 本软件为面向企事业单位日常差旅报销材料整理的免费开源桌面工具，采用 Python 3.13 + PyInstaller + Inno Setup 6 标准打包，未使用任何加壳/混淆/UPX 压缩（Inno Setup 已显式配置 SolidCompression=no、PrivilegesRequired=lowest 普通用户权限安装）。\n"
        f"2. 安装包内置离线 RapidOCR（ONNX Runtime）文字识别模型，确保用户票据 100% 在本机离线解析，绝不上传任何用户文档或隐私数据。\n"
        f"3. 网络行为说明：程序无后台驻留服务、无开机自启、无注册表敏感项篡改；仅在启动后或用户点击「检查更新」时，通过标准 HTTPS 只读拉取腾讯云 COS 静态存储桶上的 Ed25519 签名版本清单（latest.json），并在用户确认后于软件内下载校验安装包，不含任何用户数据上传。\n"
        f"恳请安全中心审核并将本{cn_pkg_label}及主程序纳入安全白名单，避免误报影响办公用户正常使用，感谢！\n"
    )


def copy_file_to_clipboard(text_file: Path) -> bool:
    """Copy UTF-8 file contents to Windows clipboard without cp936 mojibake."""
    escaped = str(Path(text_file).resolve()).replace("'", "''")
    script = f"Get-Content -LiteralPath '{escaped}' -Raw -Encoding UTF8 | Set-Clipboard"
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return proc.returncode == 0


def open_submission_portals(
    setup_path: Path,
    urls: tuple[str, ...] = PORTAL_URLS,
    *,
    version: str = APP_VERSION,
) -> None:
    """Launch sibling 360 autofill helper when present, else Explorer + browser tabs."""
    resolved = Path(setup_path).resolve()
    autofill_script = ROOT.parent / "scripts" / "open_360_autofill.py"
    if autofill_script.is_file():
        creation_flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        subprocess.Popen(
            [sys.executable, "-B", "-X", "utf8", str(autofill_script), "--app", "chayidian", "--setup", str(resolved), "--version", version],
            creationflags=creation_flags,
        )
        return
    subprocess.Popen(["explorer.exe", f"/select,{resolved}"])
    for url in urls:
        webbrowser.open(url, new=2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="差1点 360/WDSI 加白提交单生成与申报辅助工具")
    parser.add_argument("--setup", type=Path, required=True)
    parser.add_argument("--inner-exe", type=Path, default=None)
    parser.add_argument("--version", default=APP_VERSION)
    parser.add_argument("--repo-url", default="https://github.com/riverliu1989-commits/chayidian")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--copy-clipboard", action="store_true")
    parser.add_argument("--open-portals", action="store_true")
    args = parser.parse_args(argv)

    hashes = file_hashes(args.setup)
    sig = check_authenticode(args.setup)
    inner_info = None
    if args.inner_exe is not None and args.inner_exe.is_file():
        inner_info = {
            "name": args.inner_exe.name,
            **file_hashes(args.inner_exe),
            "signature": check_authenticode(args.inner_exe),
        }
    text = render_whitelist_submission(
        version=args.version,
        setup_name=args.setup.name,
        size_bytes=int(hashes["size"]),
        md5=str(hashes["md5"]),
        sha256=str(hashes["sha256"]),
        download_url=setup_url(args.version),
        repo_url=args.repo_url,
        signer_status=sig["status"],
        signer_subject=sig["subject"],
        inner_info=inner_info,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(text, encoding="utf-8")
    copied = copy_file_to_clipboard(args.output) if args.copy_clipboard else False
    if args.open_portals:
        open_submission_portals(args.setup)
    print(json.dumps({"output": str(args.output), "md5": hashes["md5"], "sha256": hashes["sha256"], "copied": copied}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
