"""Headless verification of the PyInstaller bundle on CI runners without Microsoft Excel."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUNDLE_DIR = ROOT / "dist" / "windows" / "差一点"
INTERNAL_DIR = BUNDLE_DIR / "_internal"

REQUIRED_RESOURCES = (
    "app/templates/travel_claim_final_render_master.xlsx",
    "app/templates/travel_claim_template_integrity.json",
    "app/mappings/travel_claim_form.json",
    "app/config/update_public_keys.json",
    "app/assets/Studio_Circle_source.png",
    "app/assets/travel_assistant_icon_v12.png",
    "app/assets/travel_assistant_v12.ico",
    "app/ui/index.html",
    "app/ui/desktop.css",
    "app/ui/desktop.js",
    "app/ui/startup.html",
    "app/ui/splash-animation.gif",
    "app/ui/splash-still.png",
    "app/ui/contact-qr.png",
    "app/ui/contact-brand.png",
)

EXPECTED_MODELS = {
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx": "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    "PP-OCRv6_det_small.onnx": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    "PP-OCRv6_rec_small.onnx": "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    exe_path = BUNDLE_DIR / "差一点.exe"
    if not exe_path.is_file():
        print(f"[FAIL] Missing executable: {exe_path}", file=sys.stderr)
        return 1

    base = INTERNAL_DIR if INTERNAL_DIR.is_dir() else BUNDLE_DIR
    missing = [rel for rel in REQUIRED_RESOURCES if not (base / rel).is_file()]
    if missing:
        print("[FAIL] Missing bundled resources:", file=sys.stderr)
        for item in missing:
            print(f"  - {item}", file=sys.stderr)
        return 1

    integrity = json.loads(
        (base / "app/templates/travel_claim_template_integrity.json").read_text(encoding="utf-8")
    )
    master_sha = sha256_file(base / "app/templates/travel_claim_final_render_master.xlsx")
    if integrity.get("sha256") != master_sha:
        print("[FAIL] Bundled Excel render master SHA-256 mismatch.", file=sys.stderr)
        return 1

    model_dir = base / "rapidocr" / "models"
    for name, expected in EXPECTED_MODELS.items():
        model_path = model_dir / name
        if not model_path.is_file():
            print(f"[FAIL] Missing bundled OCR model: {model_path}", file=sys.stderr)
            return 1
        actual = sha256_file(model_path)
        if actual != expected:
            print(f"[FAIL] OCR model SHA-256 mismatch for {name}: {actual}", file=sys.stderr)
            return 1

    print(f"[OK] Verified bundle {exe_path} ({exe_path.stat().st_size:,} bytes), resources, template, and 3 OCR models.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
