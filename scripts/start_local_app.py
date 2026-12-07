from __future__ import annotations

import json
import sys
import traceback
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.runtime_paths import RESOURCE_ROOT, USER_DATA_ROOT
from app.version import APP_DISPLAY_NAME, APP_VERSION_LABEL


def self_test() -> int:
    progress_log = USER_DATA_ROOT / "安装自检进度.log"

    def progress(message: str) -> None:
        progress_log.parent.mkdir(parents=True, exist_ok=True)
        with progress_log.open("a", encoding="utf-8") as handle:
            handle.write(f"{datetime.now().isoformat(timespec='seconds')} {message}\n")

    progress(f"开始 {APP_VERSION_LABEL} 安装自检")
    required = [
        RESOURCE_ROOT / path for path in (
            "app/templates/travel_claim_final_render_master.xlsx",
            "app/templates/travel_claim_template_integrity.json",
            "app/mappings/travel_claim_form.json",
            "app/config/update_public_keys.json",
            "app/assets/Studio_Circle_source.png",
            "app/assets/travel_assistant_icon_v12.png",
            "app/assets/travel_assistant_v12.ico",
            "app/ui/index.html", "app/ui/desktop.css", "app/ui/desktop.js",
            "app/ui/startup.html", "app/ui/splash-animation.gif", "app/ui/splash-still.png",
            "app/ui/contact-qr.png", "app/ui/contact-brand.png",
        )
    ]
    missing = [str(path) for path in required if not path.is_file()]
    dependencies: dict[str, str] = {}
    modules = (
        "pypdf",
        "pdfplumber",
        "PIL",
        "reportlab",
        "rapidocr",
        "onnxruntime",
        "easyofd",
        "cryptography",
        "win32com.client",
        "webview",
    )
    for module_name in modules:
        progress(f"检查运行依赖：{module_name}")
        try:
            module = __import__(module_name, fromlist=["*"])
            dependencies[module_name] = str(getattr(module, "__version__", "available"))
        except Exception as error:
            dependencies[module_name] = f"missing: {type(error).__name__}"
            missing.append(f"运行依赖：{module_name}")

    try:
        progress("初始化本地 OCR（ONNX Runtime）")
        from app.offline_ocr import create_offline_ocr

        create_offline_ocr()
        dependencies["rapidocr_models"] = "available"
        progress("本地 OCR 初始化通过")
    except Exception as error:
        dependencies["rapidocr_models"] = f"missing: {type(error).__name__}"
        missing.append("运行依赖：rapidocr_models")
    if sys.platform == "win32":
        try:
            import winreg

            for program_id in ("Excel.Application", "Word.Application"):
                progress(f"检查外部环境：{program_id}")
                try:
                    with winreg.OpenKey(
                        winreg.HKEY_CLASSES_ROOT, rf"{program_id}\CLSID"
                    ):
                        dependencies[program_id] = "registered"
                except OSError:
                    dependencies[program_id] = "not registered"
                    if program_id == "Excel.Application":
                        missing.append("外部环境：Microsoft Excel")
        except Exception as error:
            dependencies["office_registration_check"] = (
                f"failed: {type(error).__name__}"
            )
    try:
        progress("检查新版界面与 WebView2 运行时")
        from app.desktop_ui import webview_runtime_version

        dependencies["WebView2"] = webview_runtime_version()
    except Exception as error:
        dependencies["WebView2"] = f"missing: {type(error).__name__}"
        missing.append("新版界面运行环境：Microsoft Edge WebView2 Runtime / .NET Framework 4.6.2+")
    payload = {
        "application": APP_DISPLAY_NAME,
        "version": APP_VERSION_LABEL,
        "status": "passed" if not missing else "failed",
        "resource_root": str(RESOURCE_ROOT),
        "user_data_root": str(USER_DATA_ROOT),
        "missing": missing,
        "dependencies": dependencies,
    }
    output = USER_DATA_ROOT / "安装自检结果.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    progress(f"自检完成：{payload['status']}")
    return 0 if not missing else 1


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(self_test())
    if "--ui-self-test" in sys.argv:
        from app.packaged_ui_selftest import run_ui_selftest

        raise SystemExit(run_ui_selftest())
    try:
        from app.startup_window import launch

        launch()
    except Exception:
        USER_DATA_ROOT.mkdir(parents=True, exist_ok=True)
        log = USER_DATA_ROOT / "启动错误.txt"
        log.write_text(traceback.format_exc(), encoding="utf-8")
        try:
            from tkinter import messagebox

            messagebox.showerror(APP_DISPLAY_NAME, f"应用启动失败，诊断信息已保存到：\n{log}")
        except Exception:
            pass
        raise
