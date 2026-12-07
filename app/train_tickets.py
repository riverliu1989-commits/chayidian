from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from app.rules import money


@dataclass(frozen=True)
class TrainTicket:
    path: Path
    passenger_name: str
    travel_time: datetime
    departure_station: str
    arrival_station: str
    train_number: str
    seat_class: str
    amount: Decimal
    expense_type: str = "ticket"


def sort_train_tickets(tickets: list[TrainTicket]) -> list[TrainTicket]:
    """Put all rail tickets in the required passenger-then-time order."""
    return sorted(
        tickets,
        key=lambda ticket: (
            ticket.passenger_name,
            ticket.travel_time,
            ticket.departure_station,
            ticket.arrival_station,
            ticket.train_number,
        ),
    )


def ticket_total(tickets: list[TrainTicket]) -> Decimal:
    return money(
        sum(
            (
                ticket.amount
                for ticket in tickets
                if ticket.expense_type == "ticket"
            ),
            Decimal("0.00"),
        )
    )


def reschedule_fee_total(tickets: list[TrainTicket]) -> Decimal:
    return money(
        sum(
            (
                ticket.amount
                for ticket in tickets
                if ticket.expense_type == "reschedule_fee"
            ),
            Decimal("0.00"),
        )
    )
