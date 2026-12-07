from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any


def upright_receipt(image, engine):
    """Estimate page direction from several printed lines before reading the fields."""
    from collections import Counter
    import math
    import numpy as np
    from PIL import Image, ImageOps

    image = ImageOps.exif_transpose(image).convert("RGB")
    preview = image.copy()
    preview.thumbnail((1150, 1150))
    pixels = engine.load_img(preview)
    boxes = engine.text_det(pixels).boxes
    if boxes is None or not len(boxes):
        return image
    horizontal = boxes[:, 1] - boxes[:, 0]
    vertical = boxes[:, 3] - boxes[:, 0]
    widths = np.linalg.norm(horizontal, axis=1)
    heights = np.linalg.norm(vertical, axis=1)
    lengths = np.maximum(widths, heights)
    ratio = lengths / np.maximum(1, np.minimum(widths, heights))
    indices = [i for i in np.argsort(-lengths) if ratio[i] >= 2 and lengths[i] >= 20][:9]
    if not indices:
        return image
    crops = engine.crop_text_regions(pixels, boxes[indices])
    directions = engine.text_cls(crops).cls_res or []
    votes = Counter()
    slopes = []
    for i, (direction, confidence) in zip(indices, directions):
        sideways = heights[i] > widths[i]
        turn = (90 if sideways else 0) + (180 if direction == "180" else 0)
        votes[turn] += max(0, float(confidence) - .5)
        dx, dy = horizontal[i]
        slopes.append(math.degrees(math.atan2(dy, dx)))
    if not votes:
        return image
    turn = votes.most_common(1)[0][0]
    if turn:
        image = image.transpose({90: Image.Transpose.ROTATE_90, 180: Image.Transpose.ROTATE_180,
                                 270: Image.Transpose.ROTATE_270}[turn])
    tilt = float(np.median(slopes))
    if len(slopes) >= 3 and 1.2 <= abs(tilt) <= 15 and np.median(np.abs(np.asarray(slopes)-tilt)) < 2:
        image = image.rotate(tilt, Image.Resampling.BICUBIC, expand=True, fillcolor="white")
    return image


_MODEL_FILES = {
    "Det.model_path": "PP-OCRv6_det_small.onnx",
    "Cls.model_path": "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
    "Rec.model_path": "PP-OCRv6_rec_small.onnx",
}
# This deployed recognition model embeds its character dictionary.  Its SHA256
# matches rapidocr/default_models.yaml; reject replacements before RapidOCR can
# fall back to downloading an external dictionary.
_REC_MODEL_SHA256 = "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"


def create_offline_ocr() -> Any:
    """Initialize the existing bundled OCR models without online repair."""

    try:
        import rapidocr
    except ImportError as exc:  # pragma: no cover - deployment guard
        raise RuntimeError("图片OCR组件未安装，请重新安装软件。") from exc

    model_dir = Path(rapidocr.__file__).resolve().parent / "models"
    model_paths = {key: model_dir / name for key, name in _MODEL_FILES.items()}
    if not all(path.is_file() for path in model_paths.values()):
        raise RuntimeError("图片识别模型不完整，请重新安装软件。")

    try:
        with model_paths["Rec.model_path"].open("rb") as model:
            model_sha256 = hashlib.file_digest(model, "sha256").hexdigest()
    except OSError as exc:
        raise RuntimeError("图片识别模型无法读取，请重新安装软件。") from exc
    if model_sha256 != _REC_MODEL_SHA256:
        raise RuntimeError("图片识别模型损坏，请重新安装软件。")

    # Explicit paths bypass RapidOCR's automatic model-download branch.
    return rapidocr.RapidOCR(params={key: str(path) for key, path in model_paths.items()})
