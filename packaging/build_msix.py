"""Build an unsigned MSIX from the already-tested Windows application.

Use the identity values assigned by Partner Center for a Store submission
(auto-loaded from packaging/store_identity.json when omitted).
The resulting package is signed by Microsoft after certification.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from app.version import APP_NAME, APP_VERSION  # noqa: E402

DEFAULT_IDENTITY_FILE = ROOT / "packaging" / "store_identity.json"


def _load_store_defaults(path: Path = DEFAULT_IDENTITY_FILE) -> dict[str, str]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            return {str(k): str(v).strip() for k, v in data.items() if isinstance(v, str)}
    except (OSError, ValueError):
        pass
    return {}


def find_makeappx(explicit: Path | None = None) -> Path | None:
    """Locate Windows SDK makeappx.exe (x64 preferred)."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    which_tool = shutil.which("makeappx")
    if which_tool:
        candidates.append(Path(which_tool))
    local_tools = ROOT.parent / "tools" / "winsdk_buildtools" / "pkg" / "bin"
    if local_tools.is_dir():
        candidates.extend(sorted(local_tools.glob("*/x64/makeappx.exe"), reverse=True))
    for prog in (
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("ProgramFiles", r"C:\Program Files"),
    ):
        kits_bin = Path(prog) / "Windows Kits" / "10" / "bin"
        if kits_bin.is_dir():
            candidates.extend(sorted(kits_bin.glob("10.*/x64/makeappx.exe"), reverse=True))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def main(argv: list[str] | None = None) -> int:
    defaults = _load_store_defaults()
    parser = argparse.ArgumentParser(description="为 Microsoft Store 制作未签名 MSIX")
    parser.add_argument("--identity", default=defaults.get("identity", ""), help="Partner Center 分配的程序包名称")
    parser.add_argument("--publisher", default=defaults.get("publisher", ""), help="Partner Center 分配的发布者标识，包含 CN=")
    parser.add_argument("--publisher-display-name", default=defaults.get("publisher_display_name", ""), help="Partner Center 的发布者显示名称")
    parser.add_argument("--makeappx", type=Path, default=None, help="Microsoft SDK 中的 MakeAppx.exe（留空自动查找）")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "release" / f"{APP_NAME}_V{APP_VERSION}_Store.msix",
        help="输出的 MSIX 路径",
    )
    parser.add_argument("--overwrite", action="store_true", help="若目标 .msix 已存在则覆盖重建")
    args = parser.parse_args(argv)

    if not all((args.identity.strip(), args.publisher.strip(), args.publisher_display_name.strip())):
        parser.error("程序包身份、发布者标识及显示名称均不能为空（可写入 packaging/store_identity.json）。")
    makeappx = find_makeappx(args.makeappx)
    if makeappx is None:
        parser.error("找不到 MakeAppx.exe，请安装 Windows SDK 或传入 --makeappx 路径。")
    source = ROOT / "dist" / "windows" / "差一点"
    if not (source / "差一点.exe").is_file():
        parser.error("缺少已构建的 Windows 程序，请先完成本地构建与测试。")
    output = args.output.resolve()
    if output.suffix.lower() != ".msix":
        parser.error("输出文件必须以 .msix 结尾。")
    if output.exists():
        if not args.overwrite:
            parser.error("输出文件已存在，请传入 --overwrite 或选择新路径。")
        output.unlink()
    output.parent.mkdir(parents=True, exist_ok=True)
    build_dir = ROOT / "build"
    build_dir.mkdir(exist_ok=True)

    version = APP_VERSION + ".0"
    manifest = f'''<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
 xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
 xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
 IgnorableNamespaces="uap rescap">
 <Identity Name={quoteattr(args.identity)} Publisher={quoteattr(args.publisher)} Version={quoteattr(version)} ProcessorArchitecture="x64"/>
 <Properties><DisplayName>{escape(APP_NAME)}</DisplayName><PublisherDisplayName>{escape(args.publisher_display_name)}</PublisherDisplayName><Logo>Assets\\StoreLogo.png</Logo><Description>国内差旅报销材料整理工具</Description></Properties>
 <Resources><Resource Language="zh-cn"/></Resources>
 <Dependencies><TargetDeviceFamily Name="Windows.Desktop" MinVersion="10.0.17763.0" MaxVersionTested="10.0.26100.0"/></Dependencies>
 <Applications><Application Id="App" Executable="差一点.exe" EntryPoint="Windows.FullTrustApplication">
 <uap:VisualElements DisplayName={quoteattr(APP_NAME)} Description="国内差旅报销材料整理工具" BackgroundColor="transparent" Square150x150Logo="Assets\\Square150x150Logo.png" Square44x44Logo="Assets\\Square44x44Logo.png"/>
 </Application></Applications>
 <Capabilities><rescap:Capability Name="runFullTrust"/></Capabilities>
</Package>'''
    with tempfile.TemporaryDirectory(prefix="msix-stage-", dir=build_dir) as temp:
        staging = Path(temp) / "package"
        shutil.copytree(source, staging)
        guide_pdf = ROOT / "docs" / "差1点_使用说明与安全承诺.pdf"
        if guide_pdf.is_file():
            shutil.copy2(guide_pdf, staging / guide_pdf.name)
        assets = staging / "Assets"
        assets.mkdir(exist_ok=True)
        with Image.open(ROOT / "app" / "assets" / "travel_assistant_icon_v12.png") as original:
            icon = original.convert("RGBA")
        for filename, size in (("StoreLogo.png", 50), ("Square44x44Logo.png", 44), ("Square150x150Logo.png", 150)):
            image = icon.copy()
            image.thumbnail((size, size), Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (size, size), (255, 255, 255, 0))
            canvas.alpha_composite(image, ((size - image.width) // 2, (size - image.height) // 2))
            canvas.save(assets / filename)
        (staging / "AppxManifest.xml").write_text(manifest, encoding="utf-8")
        subprocess.run([str(makeappx.resolve()), "pack", "/o", "/d", str(staging), "/p", str(output)], check=True)
    print(f"未签名的商店提交包已生成：{output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
