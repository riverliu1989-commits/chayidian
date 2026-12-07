"""Build an unsigned MSIX from the already-tested Windows application.

Use the identity values assigned by Partner Center for a Store submission.
The resulting package is signed by Microsoft after certification.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.version import APP_NAME, APP_VERSION  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="为 Microsoft Store 制作未签名 MSIX")
    parser.add_argument("--identity", required=True, help="Partner Center 分配的程序包名称")
    parser.add_argument("--publisher", required=True, help="Partner Center 分配的发布者标识，包含 CN=")
    parser.add_argument("--publisher-display-name", required=True, help="Partner Center 的发布者显示名称")
    parser.add_argument("--makeappx", required=True, type=Path, help="Microsoft SDK 中的 MakeAppx.exe")
    parser.add_argument("--output", required=True, type=Path, help="输出的 MSIX 路径")
    args = parser.parse_args()

    if not all((args.identity.strip(), args.publisher.strip(), args.publisher_display_name.strip())):
        parser.error("程序包身份、发布者标识及显示名称均不能为空。")
    if not args.makeappx.is_file():
        parser.error("找不到 MakeAppx.exe。")
    source = ROOT / "dist" / "windows" / "差一点"
    if not (source / "差一点.exe").is_file():
        parser.error("缺少已构建的 Windows 程序，请先完成本地构建与测试。")
    output = args.output.resolve()
    if output.suffix.lower() != ".msix":
        parser.error("输出文件必须以 .msix 结尾。")
    if output.exists():
        parser.error("输出文件已存在，请选择新路径。")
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
        subprocess.run([str(args.makeappx.resolve()), "pack", "/d", str(staging), "/p", str(output)], check=True)
    print(f"未签名的商店提交包已生成：{output}")


if __name__ == "__main__":
    main()
