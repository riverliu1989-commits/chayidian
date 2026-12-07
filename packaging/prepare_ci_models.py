"""Ensure pinned RapidOCR ONNX models are present and SHA-256 verified before packaging.

Used by GitHub Actions (and clean local environments) prior to running PyInstaller
so the bundled desktop application remains 100% offline with zero runtime downloads.
"""
from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODELS = (
    (
        "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.9.1/onnx/PP-OCRv4/cls/ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    ),
    (
        "PP-OCRv6_det_small.onnx",
        "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.9.1/onnx/PP-OCRv6/det/PP-OCRv6_det_small.onnx",
        "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    ),
    (
        "PP-OCRv6_rec_small.onnx",
        "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.9.1/onnx/PP-OCRv6/rec/PP-OCRv6_rec_small.onnx",
        "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    ),
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_verified(url: str, target: Path, expected_sha256: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, suffix=".part") as tmp:
        tmp_path = Path(tmp.name)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Chayidian-CI-Builder/1.0"})
        with urllib.request.urlopen(request, timeout=120) as response, tmp_path.open("wb") as out:
            shutil.copyfileobj(response, out, length=1024 * 1024)
        actual = sha256_file(tmp_path)
        if actual != expected_sha256:
            raise RuntimeError(
                f"SHA-256 mismatch for {target.name}: expected {expected_sha256}, got {actual}"
            )
        tmp_path.replace(target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def main() -> int:
    import rapidocr

    model_dir = Path(rapidocr.__file__).resolve().parent / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    for filename, url, expected_sha256 in MODELS:
        target = model_dir / filename
        if target.is_file() and sha256_file(target) == expected_sha256:
            print(f"[OK] {filename} verified ({expected_sha256[:12]}...)")
            continue
        print(f"[DL] Fetching {filename} ...")
        download_verified(url, target, expected_sha256)
        print(f"[OK] {filename} downloaded & verified ({expected_sha256[:12]}...)")

    # Confirm offline initialization succeeds via the application's own guard.
    from app.offline_ocr import create_offline_ocr

    create_offline_ocr()
    print("[OK] app.offline_ocr.create_offline_ocr() initialized cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
