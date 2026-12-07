from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path


SUPPORTED_CATEGORIES = {
    "air_ticket",
    "train_ticket",
    "transport_ticket",
    "lodging_invoice",
    "paper_lodging_invoice",
    "card_receipt",
    "payment_screenshot",
    "payment_record",
    "supporting_document",
}

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".jfif", ".heic", ".webp"}
DOCUMENT_SUFFIXES = {".pdf", ".ofd"}
MAX_SOURCE_FILE_BYTES = 100 * 1024 * 1024


class DuplicateSourceFileError(ValueError):
    pass


class SourceFileAccessError(OSError):
    pass


@dataclass(frozen=True)
class ArchivedSourceFile:
    id: str
    category: str
    original_name: str
    original_path: str
    archived_path: str
    sha256: str
    size_bytes: int
    file_type: str


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def detect_file_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix == ".pdf":
        return "pdf"
    if suffix == ".ofd":
        return "ofd"
    if suffix in {".doc", ".docx", ".xls", ".xlsx"}:
        return "office"
    # Some mobile/WeChat downloads have no extension at all. Detect their
    # actual content so valid payment screenshots are not rejected.
    try:
        with path.open("rb") as handle:
            header = handle.read(16)
    except OSError:
        return "unknown"
    if header.startswith(b"%PDF-"):
        return "pdf"
    if (
        header.startswith(b"\xff\xd8\xff")
        or header.startswith(b"\x89PNG\r\n\x1a\n")
        or (header.startswith(b"RIFF") and header[8:12] == b"WEBP")
        or (len(header) >= 12 and header[4:8] == b"ftyp" and header[8:12] in {b"heic", b"heix", b"mif1"})
    ):
        return "image"
    return "unknown"


def archive_source_files(
    case_id: str,
    files_by_category: dict[str, list[Path]],
    destination_root: Path,
    existing_manifest: dict[str, object] | None = None,
) -> dict[str, object]:
    """Copy user-selected source files into one case-owned archive directory.

    The archive is intentionally independent from OCR or parsing. Each later
    extraction result should point back to a record from this manifest.
    """
    _validate_case_id(case_id)
    archive_dir = destination_root / case_id / "source_files"
    archive_dir.mkdir(parents=True, exist_ok=True)

    existing_records = list((existing_manifest or {}).get("records", []))
    if existing_manifest and str(existing_manifest.get("case_id")) != case_id:
        raise ValueError("existing manifest belongs to a different case")
    records: list[ArchivedSourceFile] = [
        ArchivedSourceFile(**record) for record in existing_records
    ]
    seen_hashes: dict[str, ArchivedSourceFile] = {
        record.sha256: record for record in records
    }
    sequence = _next_sequence(records)

    prepared: list[tuple[str, Path, str]] = []
    preflight_hashes = dict(seen_hashes)
    for category, paths in files_by_category.items():
        if category not in SUPPORTED_CATEGORIES:
            raise ValueError(f"unsupported source category: {category}")
        for source_path in paths:
            source = Path(source_path).resolve()
            if not source.is_file():
                raise FileNotFoundError(source)
            try:
                size_bytes = source.stat().st_size
                if size_bytes > MAX_SOURCE_FILE_BYTES:
                    raise SourceFileAccessError(
                        f"文件《{source.name}》体积超过 100 MB 上限，请确认选择了正确的票据或附件文件。"
                    )
                sha256 = sha256_file(source)
            except SourceFileAccessError:
                raise
            except OSError as error:
                raise SourceFileAccessError(
                    f"无法读取《{source.name}》。请关闭正在占用该文件的程序，"
                    "确认当前 Windows 用户有读取权限；如文件显示“加密”属性，"
                    "请先另存为普通文件后重新上传。"
                ) from error
            if sha256 in preflight_hashes:
                previous = preflight_hashes[sha256]
                previous_name = getattr(previous, "original_name", Path(str(previous)).name)
                raise DuplicateSourceFileError(
                    "duplicate source file: "
                    f"{source.name} matches {previous_name}"
                )
            prepared.append((category, source, sha256))
            preflight_hashes[sha256] = source

    for category, source, sha256 in prepared:
        record_id = f"src_{sequence:04d}"
        target_name = _archive_filename(sequence, sha256, source.name)
        target = archive_dir / category / target_name
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(source, target)
        except OSError as error:
            raise SourceFileAccessError(
                f"无法归档《{source.name}》。请关闭正在占用该文件的程序，"
                "确认应用可以写入本地用户目录后重试。"
            ) from error

        record = ArchivedSourceFile(
            id=record_id,
            category=category,
            original_name=source.name,
            original_path=str(source),
            archived_path=str(target.resolve()),
            sha256=sha256,
            size_bytes=source.stat().st_size,
            file_type=detect_file_type(source),
        )
        records.append(record)
        sequence += 1

    manifest = {
        "case_id": case_id,
        "source_file_count": len(records),
        "records": [asdict(record) for record in records],
    }
    return manifest


def register_source_files(
    case_id: str,
    files_by_category: dict[str, list[Path]],
    existing_manifest: dict[str, object] | None = None,
) -> dict[str, object]:
    """Register user-selected files without copying or modifying them.

    The desktop application uses this read-only path during recognition.  It
    deliberately avoids building a shadow archive of tickets in AppData, which
    both wastes space and resembles the bulk file activity used by ransomware.
    The original path remains the auditable source of every extracted value.
    """
    _validate_case_id(case_id)
    existing_records = list((existing_manifest or {}).get("records", []))
    if existing_manifest and str(existing_manifest.get("case_id")) != case_id:
        raise ValueError("existing manifest belongs to a different case")
    records: list[ArchivedSourceFile] = [
        ArchivedSourceFile(**record) for record in existing_records
    ]
    seen_hashes: dict[str, ArchivedSourceFile] = {
        record.sha256: record for record in records
    }
    sequence = _next_sequence(records)

    for category, paths in files_by_category.items():
        if category not in SUPPORTED_CATEGORIES:
            raise ValueError(f"unsupported source category: {category}")
        for source_path in paths:
            source = Path(source_path).resolve()
            if not source.is_file():
                raise FileNotFoundError(source)
            try:
                size_bytes = source.stat().st_size
                if size_bytes > MAX_SOURCE_FILE_BYTES:
                    raise SourceFileAccessError(
                        f"文件《{source.name}》体积超过 100 MB 上限，请确认选择了正确的票据或附件文件。"
                    )
                sha256 = sha256_file(source)
            except SourceFileAccessError:
                raise
            except OSError as error:
                raise SourceFileAccessError(
                    f"无法读取《{source.name}》。请关闭正在占用该文件的程序，"
                    "确认当前 Windows 用户有读取权限后重试。"
                ) from error
            if sha256 in seen_hashes:
                previous = seen_hashes[sha256]
                raise DuplicateSourceFileError(
                    f"重复上传：《{source.name}》与《{previous.original_name}》内容相同。"
                )
            record = ArchivedSourceFile(
                id=f"src_{sequence:04d}",
                category=category,
                original_name=source.name,
                original_path=str(source),
                archived_path=str(source),
                sha256=sha256,
                size_bytes=size_bytes,
                file_type=detect_file_type(source),
            )
            records.append(record)
            seen_hashes[sha256] = record
            sequence += 1

    return {
        "case_id": case_id,
        "source_file_count": len(records),
        "records": [asdict(record) for record in records],
        "storage_mode": "read_only_originals",
    }


def write_source_manifest(manifest: dict[str, object], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def load_source_manifest(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def _archive_filename(sequence: int, sha256: str, original_name: str) -> str:
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", original_name).strip()
    if not safe_name:
        safe_name = "source_file"
    return f"{sequence:03d}_{sha256[:12]}_{safe_name}"


def _next_sequence(records: list[ArchivedSourceFile]) -> int:
    sequences: list[int] = []
    for record in records:
        match = re.fullmatch(r"src_(\d+)", record.id)
        if match:
            sequences.append(int(match.group(1)))
    return max(sequences, default=0) + 1


def _validate_case_id(case_id: str) -> None:
    if not case_id or case_id in {".", ".."}:
        raise ValueError("case_id is required")
    if Path(case_id).name != case_id or re.search(r'[<>:"/\\|?*\x00-\x1f]', case_id):
        raise ValueError("case_id contains invalid path characters")
