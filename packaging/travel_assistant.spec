# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs


ROOT = Path(SPECPATH).parent
datas = [
    (str(ROOT / "app/templates/travel_claim_final_render_master.xlsx"), "app/templates"),
    (str(ROOT / "app/templates/travel_claim_template_integrity.json"), "app/templates"),
    (str(ROOT / "app/mappings/travel_claim_form.json"), "app/mappings"),
    (str(ROOT / "app/config/update_public_keys.json"), "app/config"),
    *[(str(ROOT / "app/assets" / name), "app/assets") for name in (
        "Studio_Circle_source.png", "travel_assistant_icon_v12.png", "travel_assistant_v12.ico",
    )],
    (str(ROOT / "app/ui"), "app/ui"),
]
binaries = []
hiddenimports = ["pythoncom", "pywintypes", "win32com", "win32com.client", "win32timezone"]

for package in ("rapidocr", "easyofd", "webview", "pythonnet", "clr_loader"):
    package_datas, package_binaries, package_hidden = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    # The application deliberately uses RapidOCR's ONNX Runtime engine.  The
    # package also exposes optional PyTorch/TensorRT backends; collecting them
    # makes first launch slower and adds hundreds of megabytes without adding
    # any capability used by the application.
    hiddenimports += [
        name
        for name in package_hidden
        if not name.startswith(
            (
                "rapidocr.inference_engine.pytorch",
                "rapidocr.inference_engine.tensorrt",
            )
        )
    ]
binaries += collect_dynamic_libs("onnxruntime")

a = Analysis(
    [str(ROOT / "scripts" / "start_local_app.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "matplotlib",
        "IPython",
        "notebook",
        "jupyter",
        "torch",
        "transformers",
        "tensorflow",
        "pandas",
        "av",
        "fsspec",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="差一点",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX-packed PyInstaller executables are frequently flagged by heuristic
    # antivirus engines.  Keep the executable unpacked and transparent.
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "app" / "assets" / "travel_assistant_v12.ico"),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="差一点",
)
