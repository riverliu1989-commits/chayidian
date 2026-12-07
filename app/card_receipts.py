from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from app.rules import money
from app.workflow import CardReceipt, sort_card_receipts


@dataclass(frozen=True)
class ResolvedCardReceipt:
    path: Path
    sha256: str
    transaction_time: datetime
    amount: Decimal
    category: str
    display_name: str


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def load_receipt_metadata(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_card_receipts(
    source_directory: Path,
    metadata: dict[str, object],
) -> list[ResolvedCardReceipt]:
    return resolve_card_receipt_paths(
        [path for path in source_directory.iterdir() if path.is_file()],
        metadata,
    )


def resolve_card_receipt_paths(
    source_paths: list[Path],
    metadata: dict[str, object],
) -> list[ResolvedCardReceipt]:
    """Resolve metadata against original read-only paths without copying files."""
    paths_by_hash = {sha256_file(Path(path)): Path(path) for path in source_paths}
    resolved: list[ResolvedCardReceipt] = []
    for record in metadata["records"]:
        sha256 = record["sha256"].upper()
        if sha256 not in paths_by_hash:
            raise FileNotFoundError("有一张支付记录原件未找到，请重新上传支付记录后再试。")
        resolved.append(
            ResolvedCardReceipt(
                path=paths_by_hash[sha256],
                sha256=sha256,
                transaction_time=datetime.fromisoformat(record["transaction_time"]),
                amount=money(record["amount"]),
                category=record["category"],
                display_name=record["display_name"],
            )
        )

    sort_keys = [
        CardReceipt.build(
            transaction_time=receipt.transaction_time,
            amount=receipt.amount,
            category=receipt.category,
            source_name=receipt.sha256,
        )
        for receipt in resolved
    ]
    sorted_hashes = [receipt.source_name for receipt in sort_card_receipts(sort_keys)]
    resolved_by_hash = {receipt.sha256: receipt for receipt in resolved}
    return [resolved_by_hash[sha256] for sha256 in sorted_hashes]


def receipt_total(receipts: list[ResolvedCardReceipt]) -> Decimal:
    return money(sum((receipt.amount for receipt in receipts), Decimal("0.00")))


def validate_receipt_total(
    receipts: list[ResolvedCardReceipt],
    expected_total: Decimal | int | float | str,
) -> None:
    actual = receipt_total(receipts)
    expected = money(expected_total)
    if actual != expected:
        raise ValueError(
            f"支付记录排版合计为 {actual:.2f} 元，应为 {expected:.2f} 元，"
            "请检查是否漏传、重复上传或修改了支付记录。"
        )
