from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.rules import money


@dataclass(frozen=True)
class CardReceipt:
    transaction_time: datetime
    amount: Decimal
    category: str
    source_name: str

    @classmethod
    def build(
        cls,
        *,
        transaction_time: datetime,
        amount: Decimal | int | float | str,
        category: str,
        source_name: str,
    ) -> "CardReceipt":
        return cls(transaction_time, money(amount), category, source_name)


def sort_card_receipts(receipts: list[CardReceipt]) -> list[CardReceipt]:
    """Sort by transaction time; place the main charge before insurance ties."""
    category_priority = {"ticket": 0, "lodging": 0, "insurance": 1}
    return sorted(
        receipts,
        key=lambda receipt: (
            receipt.transaction_time,
            category_priority.get(receipt.category, 2),
            -receipt.amount,
            receipt.source_name,
        ),
    )
