from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

from app.rules import money


_PAGE_CONTENT = "Doc_0/Pages/Page_0/Content.xml"
_MONEY_PREFIX = re.compile(r"^CNY\s+", re.IGNORECASE)
_MAX_OFD_ENTRIES = 512
_MAX_OFD_ENTRY_BYTES = 16 * 1024 * 1024
_MAX_OFD_TOTAL_BYTES = 64 * 1024 * 1024
_XML_ENTITY_DECL = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def validate_safe_ofd_archive(path: Path) -> None:
    """Reject zip bombs, traversal entries, and XML entity expansion before reading an OFD."""

    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if not infos or len(infos) > _MAX_OFD_ENTRIES:
                raise ValueError("OFD 票据结构异常，条目数量超出安全范围。")
            total_uncompressed = 0
            for info in infos:
                raw_name = info.filename.replace("\\", "/")
                parts = [part for part in raw_name.split("/") if part]
                if (
                    raw_name.startswith("/")
                    or ":" in raw_name
                    or ".." in parts
                    or "\x00" in raw_name
                ):
                    raise ValueError("OFD 票据包含不安全的内部路径。")
                if info.file_size < 0 or info.file_size > _MAX_OFD_ENTRY_BYTES:
                    raise ValueError("OFD 票据内部文件体积超出安全限制。")
                total_uncompressed += info.file_size
                if total_uncompressed > _MAX_OFD_TOTAL_BYTES:
                    raise ValueError("OFD 票据解压总大小超出安全限制。")
                if raw_name.lower().endswith(".xml"):
                    data = archive.read(info.filename)
                    if _XML_ENTITY_DECL.search(data):
                        raise ValueError("OFD 票据 XML 包含不受支持的实体声明。")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"OFD 票据文件损坏或格式不受支持：{path.name}") from exc


@dataclass(frozen=True)
class AirTicket:
    source_path: Path
    invoice_number: str
    passenger_name: str
    ticket_number: str
    origin: str
    destination: str
    carrier: str
    flight_number: str
    seat_class: str
    travel_datetime: datetime
    fare_class: str
    baggage_allowance: str
    ticket_total: Decimal
    insurance_fee: Decimal
    invoice_date: datetime
    buyer_name: str


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _text_codes(xml_bytes: bytes) -> list[str]:
    root = ET.fromstring(xml_bytes)
    values: list[str] = []
    for node in root.iter():
        if _local_name(node.tag) != "TextCode":
            continue
        value = (node.attrib.get("Value") or node.text or "").strip()
        if value:
            values.append(value)
    return values


def _parse_chinese_date(value: str) -> datetime:
    return datetime.strptime(value, "%Y年%m月%d日")


def _parse_cny(value: str) -> Decimal:
    return money(_MONEY_PREFIX.sub("", value).strip())


def parse_air_ticket(path: Path) -> AirTicket:
    """Parse the standard electronic air-ticket itinerary OFD used in this project.

    The invoice is a structured OFD file, so this reads its embedded text layer and
    never sends ticket data to OCR or a network service.
    """
    validate_safe_ofd_archive(path)
    with zipfile.ZipFile(path) as archive:
        try:
            values = _text_codes(archive.read(_PAGE_CONTENT))
        except KeyError as exc:
            raise ValueError(f"unsupported OFD layout in {path.name}: page content missing") from exc

    if len(values) < 33:
        raise ValueError(
            f"unsupported OFD layout in {path.name}: expected at least 33 text fields, got {len(values)}"
        )
    if not values[15].upper().startswith("CNY "):
        raise ValueError(f"unsupported OFD layout in {path.name}: ticket total field not found")

    travel_datetime = datetime.combine(
        _parse_chinese_date(values[28]).date(),
        datetime.strptime(values[29], "%H:%M").time(),
    )
    return AirTicket(
        source_path=path,
        invoice_number=values[5],
        passenger_name=values[6],
        ticket_number=values[16],
        origin=values[24],
        destination=values[32],
        carrier=values[25],
        flight_number=values[26],
        seat_class=values[27],
        travel_datetime=travel_datetime,
        fare_class=values[30],
        baggage_allowance=values[31],
        ticket_total=_parse_cny(values[15]),
        insurance_fee=money(values[18]),
        invoice_date=_parse_chinese_date(values[21]),
        buyer_name=values[22],
    )


def load_air_tickets(source_directory: Path) -> list[AirTicket]:
    tickets = [parse_air_ticket(path) for path in source_directory.glob("*.ofd")]
    if not tickets:
        raise FileNotFoundError(f"no OFD tickets found in {source_directory}")
    validate_no_duplicate_tickets(tickets)
    return sorted(
        tickets,
        key=lambda ticket: (
            ticket.travel_datetime,
            ticket.passenger_name,
            ticket.ticket_number,
        ),
    )


def validate_no_duplicate_tickets(tickets: list[AirTicket]) -> None:
    for attribute, label in (
        ("invoice_number", "invoice number"),
        ("ticket_number", "electronic ticket number"),
    ):
        seen: set[str] = set()
        duplicates: set[str] = set()
        for ticket in tickets:
            value = getattr(ticket, attribute)
            if value in seen:
                duplicates.add(value)
            seen.add(value)
        if duplicates:
            values = ", ".join(sorted(duplicates))
            raise ValueError(f"duplicate {label}: {values}")


def ticket_total(tickets: list[AirTicket]) -> Decimal:
    return money(sum((ticket.ticket_total for ticket in tickets), Decimal("0.00")))


def insurance_total(tickets: list[AirTicket]) -> Decimal:
    return money(sum((ticket.insurance_fee for ticket in tickets), Decimal("0.00")))


def validate_ticket_total(
    tickets: list[AirTicket],
    expected_total: Decimal | int | float | str,
) -> None:
    actual = ticket_total(tickets)
    expected = money(expected_total)
    if actual != expected:
        raise ValueError(f"air ticket total {actual:.2f} does not match expected {expected:.2f}")
