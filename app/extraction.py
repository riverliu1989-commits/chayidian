from __future__ import annotations

import json
import logging
import re
from collections import Counter
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any

from app.air_tickets import parse_air_ticket
from app.offline_ocr import create_offline_ocr, upright_receipt
from app.rules import money


EXTRACTION_SCHEMA_VERSION = 1
_TRAIN_ROUTE_FIELDS = frozenset({"departure_station", "arrival_station", "train_number"})
REQUIRED_FIELDS = {
    "air_ticket": {
        "passenger_name",
        "ticket_number",
        "origin",
        "destination",
        "flight_number",
        "travel_datetime",
        "ticket_total",
        "insurance_fee",
    },
    "train_ticket": {
        "passenger_name",
        "travel_date",
        "travel_time",
        "departure_station",
        "arrival_station",
        "train_number",
        "amount",
    },
    "train_ticket_image": {
        "passenger_name",
        "travel_date",
        "travel_time",
        "departure_station",
        "arrival_station",
        "train_number",
        "amount",
    },
    "lodging_invoice": {"invoice_number", "total_amount"},
    "card_receipt": {"transaction_time", "amount", "category", "display_name"},
}

FIELD_DISPLAY_NAMES = {
    "passenger_name": "出差人",
    "ticket_number": "票号",
    "origin": "出发地",
    "destination": "到达地",
    "flight_number": "航班号",
    "travel_datetime": "出行时间",
    "ticket_total": "票款金额",
    "insurance_fee": "保险费",
    "travel_date": "乘车日期",
    "travel_time": "乘车时间",
    "departure_station": "出发站",
    "arrival_station": "到达站",
    "train_number": "车次",
    "amount": "金额",
    "expense_type": "票据性质",
    "invoice_number": "发票号码",
    "total_amount": "发票金额",
    "transaction_time": "交易时间",
    "category": "对应费用",
    "display_name": "记录名称",
}


def display_field_names(names: list[str] | set[str]) -> list[str]:
    return [FIELD_DISPLAY_NAMES.get(name, name) for name in names]


AIR_TICKET_MARKERS = (
    "航空运输电子客票行程单",
    "航空运输电子客票",
    "电子客票号码",
    "客票级别",
    "民航发展基金",
    "交通运输服务*客票款",
    "客票验证/行程查询",
    "航班号",
)

TRAIN_TICKET_MARKERS = (
    "铁路电子客票",
    "中国铁路",
    "电子客票号",
    "12306",
    "乘车日期",
    "开车时间",
    "车次",
    "检票口",
)


_OCR_ENGINE: Any | None = None


@dataclass(frozen=True)
class ExtractedField:
    name: str
    value: Any
    confidence: float
    critical: bool
    confirmed: bool
    method: str
    evidence: str = ""


def _field(
    name: str,
    value: Any,
    *,
    confidence: float,
    critical: bool,
    method: str,
    evidence: str = "",
) -> dict[str, object]:
    return asdict(
        ExtractedField(
            name=name,
            value=value,
            confidence=confidence,
            critical=critical,
            confirmed=False,
            method=method,
            evidence=evidence,
        )
    )


def _pdf_text(path: Path) -> str:
    """Extract a PDF text layer, tolerating non-standard embedded fonts.

    Some official railway e-ticket PDFs contain both ``/FontFile2`` and
    ``/FontFile3`` in one descriptor.  pypdf rejects those files even though
    browsers and pdfplumber render/read them correctly, so pdfplumber is the
    primary reader and pypdf is retained as a deployment fallback.
    """

    try:
        import pdfplumber

        with pdfplumber.open(path) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages)
    except Exception as plumber_error:
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception as pypdf_error:  # pragma: no cover - corrupt PDF guard
            raise RuntimeError(
                f"PDF 文本层读取失败（pdfplumber: {plumber_error}; pypdf: {pypdf_error}）"
            ) from pypdf_error


def _apply_train_route_row(
    text: str, fields: list[dict[str, object]], *, method: str,
    wanted: frozenset[str] = _TRAIN_ROUTE_FIELDS,
) -> bool:
    route = re.search(
        r"(?m)^\s*([\u4e00-\u9fff]{2,12})\s+([GDCZTKLS]\d{1,5})\s+"
        r"([\u4e00-\u9fff]{2,12})\s*$",
        text,
        re.IGNORECASE,
    )
    if not route:
        return False
    departure, train_number, arrival = route.groups()
    for name, value in (
        ("departure_station", departure.removesuffix("站")),
        ("arrival_station", arrival.removesuffix("站")),
        ("train_number", train_number.upper()),
    ):
        if name in wanted:
            _replace_field(
                fields, name, value, confidence=0.96, critical=True,
                method=method, evidence=route.group(0).strip(),
            )
    return True


def _fill_train_route_from_pdfium(path: Path, fields: list[dict[str, object]]) -> bool:
    present = {field["name"] for field in fields if field.get("value") not in {None, ""}}
    missing = _TRAIN_ROUTE_FIELDS - present
    if not missing:
        return False
    try:
        from pypdfium2 import PdfDocument, PdfiumError
    except ImportError:  # pragma: no cover - deployment guard
        return False
    try:
        # PDFium decodes railway fonts whose text appears as (cid:...) in pdfplumber.
        with PdfDocument(path) as pdf:
            if not len(pdf):
                return False
            return any(
                _apply_train_route_row(line, fields, method="pdfium_route_row", wanted=missing)
                for line in pdf[0].get_textpage().get_text_bounded().splitlines()
            )
    except (OSError, PdfiumError):
        return False


def refresh_missing_train_route(document: dict[str, object], path: Path) -> None:
    """Fill gaps in a previously recognized PDF while preserving reviewed values."""
    if document.get("document_type") != "train_ticket":
        return
    if _fill_train_route_from_pdfium(path, document["fields"]):
        _refresh_document_status(document)


def parse_train_ticket_pdf(path: Path, text: str | None = None) -> list[dict[str, object]]:
    fields = parse_train_ticket_text(_pdf_text(path) if text is None else text)
    _fill_train_route_from_pdfium(path, fields)
    present = {str(field["name"]) for field in fields}
    if {"departure_station", "arrival_station"}.issubset(present):
        return fields
    try:
        import pdfplumber
    except ImportError:  # pragma: no cover - deployment guard
        return fields
    with pdfplumber.open(path) as pdf:
        words = pdf.pages[0].extract_words() if pdf.pages else []
    train_words = [word for word in words if re.fullmatch(r"[GDCZTKLS]\d{1,5}", word["text"])]
    if not train_words:
        return fields
    train = train_words[0]
    same_row = [
        word
        for word in words
        if abs(float(word["top"]) - float(train["top"])) <= 4
        and re.fullmatch(r"[\u4e00-\u9fff]{2,12}", word["text"])
        and word["text"] != "站"
    ]
    left = [word for word in same_row if float(word["x1"]) < float(train["x0"])]
    right = [word for word in same_row if float(word["x0"]) > float(train["x1"])]
    for name, candidates in (("departure_station", left), ("arrival_station", right)):
        if name in present or not candidates:
            continue
        candidate = max(candidates, key=lambda word: len(str(word["text"])))
        fields.append(
            _field(
                name,
                str(candidate["text"]).removesuffix("站"),
                confidence=0.96,
                critical=True,
                method="pdf_layout_coordinates",
                evidence=f"x={float(candidate['x0']):.1f}, y={float(candidate['top']):.1f}",
            )
        )
    return fields


def classify_transport_text(text: str) -> str:
    """Classify a generic transport document without trusting the upload button.

    The UI deliberately exposes one transport upload category.  This classifier
    keeps the business type tied to the document itself, so a plane document can
    never be rejected merely because a case still has the old default of train.
    """
    compact = re.sub(r"\s+", "", text)
    air_score = sum(marker in compact for marker in AIR_TICKET_MARKERS)
    train_score = sum(marker in compact for marker in TRAIN_TICKET_MARKERS)
    if re.search(r"\b(?=[A-Z0-9]{5,6}\b)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{2}\d{3,4}\b", text, re.IGNORECASE):
        air_score += 1
    if re.search(r"\b[GDCZTKLS]\d{1,5}\b", text, re.IGNORECASE):
        train_score += 2
    if air_score > train_score and air_score:
        return "air_ticket"
    if train_score > air_score and train_score:
        return "train_ticket"
    return "unknown_transport"


def is_air_transport_invoice_text(text: str) -> bool:
    """Return whether *text* is an airline fully digital VAT invoice.

    A generic VAT invoice must not be accepted as an air ticket merely because
    it contains an amount.  Airline invoices consistently identify the ticket
    fare and at least one airline-specific charge or verification phrase.
    """

    compact = re.sub(r"\s+", "", text)
    return "电子发票" in compact and "交通运输服务*客票款" in compact and any(
        marker in compact
        for marker in ("民航发展基金", "客运燃油附加费", "客票验证/行程查询")
    )


def parse_air_transport_invoice_text(text: str) -> list[dict[str, object]]:
    """Extract the fields that an airline fully digital invoice actually has.

    These invoices contain the passenger, e-ticket number, route and paid
    total in the remarks, but do not contain the flight number or travel date.
    Missing journey fields are deliberately left blank for user confirmation;
    the invoice date is never substituted for the flight date.
    """

    normalized = re.sub(r"[ \t]+", " ", text.replace("\u00a0", " "))
    fields: list[dict[str, object]] = []

    def add(
        name: str,
        value: object,
        *,
        critical: bool,
        evidence: str,
        confidence: float = 0.96,
    ) -> None:
        if value in {None, ""}:
            return
        fields.append(
            _field(
                name,
                value,
                confidence=confidence,
                critical=critical,
                method="pdf_text_air_invoice",
                evidence=evidence,
            )
        )

    invoice = _first([r"发票号码\s*[:：]\s*(\d{18,24})"], normalized)
    if invoice:
        add("invoice_number", invoice[0], critical=False, evidence=invoice[1])

    invoice_date = _first(
        [r"开票日期\s*[:：]\s*((?:20)\d{2}年\d{1,2}月\d{1,2}日)"],
        normalized,
    )
    if invoice_date:
        add(
            "invoice_date",
            _normalize_date(invoice_date[0]),
            critical=False,
            evidence=invoice_date[1],
        )

    total = _first(
        [r"价税合计（大写）.*?（小写）\s*[¥￥]\s*(\d+(?:\.\d{1,2})?)"],
        normalized,
        re.DOTALL,
    )
    if total:
        add(
            "ticket_total",
            f"{money(total[0]):.2f}",
            critical=True,
            evidence=total[1],
        )

    # Typical airline remark:
    # 7842405850895 GP260825452642 李国辉 2207***********43X 哈尔滨-西安()
    remark = re.search(
        r"(?<![\d.])(\d{13})(?![\d.])\s+\S+\s+"
        r"([\u4e00-\u9fff·]{2,20})\s+\S+\s+"
        r"([\u4e00-\u9fff]{2,20})\s*[-—－]\s*([\u4e00-\u9fff]{2,20})\s*[（(]",
        normalized,
    )
    if remark:
        evidence = remark.group(0).strip()
        add("ticket_number", remark.group(1), critical=True, evidence=evidence)
        add("passenger_name", remark.group(2), critical=True, evidence=evidence)
        add("origin", remark.group(3), critical=True, evidence=evidence)
        add("destination", remark.group(4), critical=True, evidence=evidence)

    add(
        "insurance_fee",
        "0.00",
        critical=True,
        confidence=0.90,
        evidence="全电发票未列示保险费，按0元待确认",
    )
    return fields


def parse_air_ticket_pdf_text(text: str) -> list[dict[str, object]]:
    if is_air_transport_invoice_text(text):
        return parse_air_transport_invoice_text(text)
    compact = re.sub(r"[ \t]+", " ", text.replace("\u00a0", " "))
    fields: list[dict[str, object]] = []
    specifications = (
        ("passenger_name", [r"(?:旅客姓名|乘机人|姓名)\s*[:：]?\s*([\u4e00-\u9fff·]{2,20})"], True),
        ("ticket_number", [r"(?:电子客票号码|客票号码|票号)\s*[:：]?\s*(\d{10,14})", r"\b(\d{13})\b"], True),
        ("origin", [r"(?:始发地|出发地|自)\s*[:：]?\s*([^\n，,]{2,30}?)(?=\s*(?:目的地|到达地|至|航班号|航班|$))"], True),
        ("destination", [r"(?:目的地|到达地|至)\s*[:：]?\s*([^\n，,]{2,30}?)(?=\s*(?:航班号|航班|乘机日期|日期|$))"], True),
        (
            "flight_number",
            [
                r"(?:航班号|航班)\s*[:：]?\s*((?=[A-Z0-9]{5,6}\b)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{2}\d{3,4})",
                r"\b((?=[A-Z0-9]{5,6}\b)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{2}\d{3,4})\b",
            ],
            True,
        ),
        ("seat_class", [r"(?:座位等级|舱位|客票级别)\s*[:：]?\s*([^\s，,]{1,12})"], False),
        ("ticket_total", [r"(?:票价合计|合计金额|价税合计|实付金额)\s*[:：]?\s*[¥￥]?\s*(\d+(?:\.\d{1,2})?)", r"CNY\s*(\d+(?:\.\d{1,2})?)"], True),
        ("insurance_fee", [r"(?:保险费|航空意外险)\s*[:：]?\s*[¥￥]?\s*(\d+(?:\.\d{1,2})?)"], True),
    )
    for name, patterns, critical in specifications:
        found = _first(patterns, compact, re.IGNORECASE)
        if not found:
            continue
        value, evidence = found
        if name in {"ticket_total", "insurance_fee"}:
            value = f"{money(value):.2f}"
        fields.append(_field(name, value, confidence=0.86, critical=critical, method="pdf_text_regex", evidence=evidence))

    cny_amounts = re.findall(r"\bCNY\s*(\d+(?:\.\d{1,2})?)", compact, re.IGNORECASE)
    if len(cny_amounts) >= 2:
        _replace_field(
            fields,
            "ticket_total",
            f"{money(cny_amounts[-1]):.2f}",
            confidence=0.90,
            critical=True,
            method="pdf_text_total_last_cny",
            evidence=f"CNY {cny_amounts[-1]}",
        )

    date_found = _first([
        r"(?:乘机日期|航班日期|日期)\s*[:：]?\s*((?:20)\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?)",
        r"((?:20)\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?)",
    ], compact)
    time_found = _first([r"(?:起飞时间|时间)\s*[:：]?\s*([0-2]?\d:[0-5]\d)", r"\b([0-2]?\d:[0-5]\d)\b"], compact)
    if date_found:
        date_value = _normalize_date(date_found[0])
        time_value = time_found[0] if time_found else "00:00"
        if len(time_value) == 4:
            time_value = "0" + time_value
        fields.append(_field("travel_datetime", f"{date_value}T{time_value}", confidence=0.84, critical=True, method="pdf_text_regex", evidence=date_found[1]))
    if not any(field["name"] == "insurance_fee" for field in fields):
        fields.append(_field("insurance_fee", "0.00", confidence=0.70, critical=True, method="default_zero_requires_confirmation", evidence="未发现保险费字段"))
    return fields


def _replace_field(
    fields: list[dict[str, object]],
    name: str,
    value: object,
    *,
    confidence: float,
    critical: bool,
    method: str,
    evidence: str,
) -> None:
    fields[:] = [field for field in fields if field.get("name") != name]
    fields.append(
        _field(
            name,
            value,
            confidence=confidence,
            critical=critical,
            method=method,
            evidence=evidence,
        )
    )


def parse_air_ticket_layout_words(words: list[dict[str, object]]) -> list[dict[str, object]]:
    """Parse the fixed electronic air-ticket grid using its printed anchors.

    Reading the whole PDF as a linear string loses the table relationships: a
    header such as ``有效身份证件号码`` can appear immediately after ``旅客姓名``
    and was previously mistaken for the passenger.  Coordinates preserve the
    row/column meaning without training on a particular passenger or route.
    """

    normalized = [
        {
            "text": str(word.get("text", "")).strip(),
            "x0": float(word.get("x0", 0)),
            "x1": float(word.get("x1", word.get("x0", 0))),
            "top": float(word.get("top", 0)),
        }
        for word in words
        if str(word.get("text", "")).strip()
    ]
    fields: list[dict[str, object]] = []

    def anchor(fragment: str) -> dict[str, object] | None:
        return next((word for word in normalized if fragment in str(word["text"])), None)

    def add(name: str, value: object, *, critical: bool = True, evidence: str = "") -> None:
        if value in {None, ""}:
            return
        _replace_field(
            fields,
            name,
            value,
            confidence=0.97,
            critical=critical,
            method="pdf_layout_coordinates",
            evidence=evidence,
        )

    passenger_header = anchor("旅客姓名")
    if passenger_header:
        candidates = [
            word
            for word in normalized
            if float(passenger_header["top"]) + 5 <= float(word["top"]) <= float(passenger_header["top"]) + 28
            and float(word["x0"]) < 170
            and re.fullmatch(r"[\u4e00-\u9fff·]{2,20}", str(word["text"]))
        ]
        if candidates:
            candidate = min(candidates, key=lambda word: (float(word["top"]), float(word["x0"])))
            add("passenger_name", candidate["text"], evidence=str(candidate["text"]))

    ticket_word = next(
        (word for word in normalized if re.search(r"电子客票号码[:：]?\s*\d{10,14}", str(word["text"]))),
        None,
    )
    if ticket_word:
        match = re.search(r"(\d{10,14})", str(ticket_word["text"]))
        if match:
            add("ticket_number", match.group(1), evidence=str(ticket_word["text"]))
    else:
        label = anchor("电子客票号码")
        if label:
            number = next((w["text"] for w in normalized if abs(w["top"] - label["top"]) <= 4
                           and w["x0"] >= label["x0"] and re.fullmatch(r"\d{13}", w["text"])), None)
            add("ticket_number", number, evidence=str(number or ""))

    route_header = anchor("航班号")
    route_words: list[dict[str, object]] = []
    if route_header:
        route_rows = [
            word
            for word in normalized
            if float(route_header["top"]) + 8 <= float(word["top"]) <= float(route_header["top"]) + 45
        ]
        date_header = next((w for w in normalized if w["text"] == "日期"), None)
        date_candidates = [
            word for word in route_rows
            if re.fullmatch(r"20\d{2}年\d{1,2}月\d{1,2}日", re.sub(r"\s+", "", str(word["text"])))
            and (not date_header or word["x0"] - 4 <= (date_header["x0"] + date_header["x1"]) / 2 <= word["x1"] + 4)
        ]
        if date_candidates:
            route_y = min(float(word["top"]) for word in date_candidates)
            route_words = [word for word in route_rows if abs(float(word["top"]) - route_y) <= 4]
            date_text = re.sub(r"\s+", "", str(date_candidates[0]["text"]))
            time_word = next((word for word in route_words if re.fullmatch(r"[0-2]?\d:[0-5]\d", str(word["text"]))), None)
            if time_word:
                time_value = str(time_word["text"])
                if len(time_value) == 4:
                    time_value = "0" + time_value
                add(
                    "travel_datetime",
                    f"{_normalize_date(date_text)}T{time_value}",
                    evidence=f"{date_text} {time_value}",
                )

        flight_word = next(
            (
                word for word in route_words
                if re.fullmatch(r"(?=[A-Z0-9]{4,6}$)(?=.*[A-Z])[A-Z0-9]{2}\d{3,4}", str(word["text"]), re.IGNORECASE)
            ),
            None,
        )
        if flight_word:
            add("flight_number", str(flight_word["text"]).upper(), evidence=str(flight_word["text"]))
        seat_header = anchor("座位等级")
        seat_word = next(
            (
                word for word in route_words
                if (seat_header is not None and abs(float(word["x0"]) - float(seat_header["x0"])) <= 15)
                and re.fullmatch(r"[A-Z][A-Z0-9]?(?:[\u4e00-\u9fff]+舱)?", str(word["text"]), re.IGNORECASE)
            ),
            None,
        )
        if seat_word:
            add("seat_class", str(seat_word["text"]), critical=False, evidence=str(seat_word["text"]))

    origin_word = next((word for word in normalized if re.match(r"自\s*[:：]", str(word["text"]))), None)
    carrier_header = anchor("承运人")
    # The carrier cell can start left of its centered header. Keep the
    # left-side route cells separate from the airline name.
    route_right = float(carrier_header["x0"]) - 10 if carrier_header else 170
    total_header = anchor("合计")

    def route_place(word: dict[str, object] | None, prefix: str) -> str:
        if not word:
            return ""
        y = float(word["top"])
        pieces = [
            str(item["text"])
            for item in sorted(normalized, key=lambda item: float(item["x0"]))
            if abs(float(item["top"]) - y) <= 4 and float(item["x0"]) < route_right
        ]
        value = " ".join(pieces)
        value = re.sub(rf"^{prefix}\s*[:：]\s*", "", value)
        value = re.sub(r"\s+[A-Z]{3}$", "", value).strip()
        return value

    add("origin", route_place(origin_word, "自"), evidence=str(origin_word["text"]) if origin_word else "")
    # Some issuers extract the label "至:" and the airport in separate words.
    for word in normalized:
        if (re.match(r"^至\s*[:：]", str(word["text"]))
                and (origin_word is None or float(word["top"]) > float(origin_word["top"]) + 5)
                and (total_header is None or float(word["top"]) < float(total_header["top"]))):
            destination = route_place(word, "至")
            if destination:
                add("destination", destination, evidence=destination)
                break

    if total_header:
        amount_candidates = [
            word
            for word in normalized
            if float(word["x0"]) >= float(total_header["x0"])
            and float(total_header["top"]) + 4 <= float(word["top"]) <= float(total_header["top"]) + 30
            and re.fullmatch(r"(?:CNY\s*|[￥¥])?\d+\.\d{1,2}", str(word["text"]), re.I)
        ]
        if amount_candidates:
            amount_word = max(amount_candidates, key=lambda word: float(word["x0"]))
            amount = re.search(r"\d+\.\d{1,2}", str(amount_word["text"]))[0]
            add("ticket_total", f"{money(amount):.2f}", evidence=str(amount_word["text"]))

    insurance_word = anchor("保险费")
    if insurance_word:
        row = " ".join(str(w["text"]) for w in normalized if w["x0"] >= insurance_word["x0"]
                       and abs(w["top"] - insurance_word["top"]) <= 4)
        match = re.match(r"保险费[:：]?\s*[¥￥]?\s*(\d+(?:\.\d{1,2})?|X{2,})\b", row, re.I)
        if match:
            value = "0" if match[1].upper().startswith("X") else match[1]
            add("insurance_fee", f"{money(value):.2f}", evidence=match[0])
    return fields


def _air_pdf_fields(page, text: str) -> list[dict[str, object]]:
    if is_air_transport_invoice_text(text):
        return parse_air_transport_invoice_text(text)
    if page is None:
        return parse_air_ticket_pdf_text(text)
    words = page.extract_words(x_tolerance=2, y_tolerance=2)
    layout_fields = parse_air_ticket_layout_words(words)
    if all(label in text for label in ("电子客票号码", "航班号", "座位等级", "民航发展基金")):
        # In an itinerary grid, a fare component or issue date must never stand
        # in for the total or departure time. Read only the labelled cells.
        try:
            _complete_air_grid(page, words, layout_fields)
        except Exception:
            # Keep readable fields available for review if rendering or OCR fails.
            logging.getLogger(__name__).exception("Could not read remaining air itinerary cells")
        return layout_fields
    layout_names = {str(field["name"]) for field in layout_fields}
    fallback = parse_air_ticket_pdf_text(text)
    safe_fallback_names = {"ticket_number", "ticket_total", "insurance_fee", "travel_datetime"}
    layout_fields.extend(
        field
        for field in fallback
        if field["name"] not in layout_names and field["name"] in safe_fallback_names
    )
    return layout_fields


def _complete_air_grid(page, words, fields):
    """Recover numbers drawn as paths or pixels in an otherwise searchable grid."""
    from PIL import ImageChops, ImageOps

    present = {f["name"] for f in fields}
    labels = {w["text"].rstrip(":："): w for w in words}
    origin = next((w for w in words if re.match(r"自\s*[:：]", w["text"])), None)
    date_header = labels.get("日期")
    grid = [edge for edge in (*page.rects, *page.lines)
            if edge["height"] > 15 and edge["width"] <= 2]
    image = None
    for field, label, pattern in (
        ("flight_number", "航班号", r"(?=[A-Z0-9]*[A-Z])[A-Z0-9]{2}\d{3,4}"),
        ("travel_datetime", "时间", r"(?:[01]?\d|2[0-3]):[0-5]\d"),
        ("ticket_total", "合计", r"(?:CNY|[￥¥])?(\d+\.\d{2})"),
        ("ticket_number", "电子客票号码", r"\d{13}"),
        ("insurance_fee", "保险费", r"(\d+\.\d{2}|X{2,})"),
    ):
        header = labels.get(label)
        if field in present or not header:
            continue
        x = (header["x0"] + header["x1"]) / 2
        y = (header["top"] + header["bottom"]) / 2
        borders = sorted(e["x0"] for e in grid if e["top"] <= y <= e["bottom"])
        left = max((b for b in borders if b < x), default=None)
        right = min((b for b in borders if b > x), default=None)
        if left is None or right is None:
            continue
        left, right = left + 2, right - 1
        height = header["height"]
        if field in {"flight_number", "travel_datetime"}:
            if not origin:
                continue
            top, bottom = origin["top"] - height * .4, origin["bottom"] + height * .4
        elif field == "ticket_total":
            top, bottom = header["bottom"] + 1, header["bottom"] + height * 1.6
        else:
            left = header["x1"] - 3
            right = min((w["x0"] - 1 for w in words if left < w["x0"] < right
                         and abs(w["top"] - header["top"]) < 4 and w["text"].endswith((":", "："))), default=right)
            top, bottom = header["top"] - 2, header["bottom"] + 3
        if right <= left:
            continue
        if image is None:
            # Keep page geometry and rendering in the same (upright) coordinates.
            scale = min(4, 4000 / max(page.width, page.height))
            image = page.to_image(resolution=72 * scale, antialias=True)
        crop = image.original.crop(tuple(round(v * image.scale) for v in
                                   (left - image.bbox[0], top - image.bbox[1],
                                    right - image.bbox[0], bottom - image.bbox[1]))).convert("RGB")
        ink = ImageChops.invert(crop.convert("L")).point(lambda p: 255 if p > 130 else 0).getbbox()
        if not ink:
            continue
        result = _ocr_engine()(ImageOps.expand(crop.crop(ink), border=8, fill="white"),
                               use_det=False, use_cls=False)
        if not result.txts or not result.scores or result.scores[0] < .90:
            continue
        value = re.sub(r"\s+", "", result.txts[0]).upper().replace("：", ":")
        match = re.fullmatch(pattern, value)
        if not match:
            continue
        if field == "travel_datetime":
            if not date_header:
                continue
            dates = [w["text"] for w in words if abs(w["top"] - origin["top"]) <= 4
                     and w["x0"] <= (date_header["x0"] + date_header["x1"]) / 2 <= w["x1"]
                     and re.fullmatch(r"20\d{2}年\d{1,2}月\d{1,2}日", w["text"])]
            if len(dates) != 1:
                continue
            value = _normalize_date(dates[0]) + "T" + value.zfill(5)
        elif field in {"ticket_total", "insurance_fee"}:
            value = "0.00" if match[1].startswith("X") else match[1]
        _replace_field(fields, field, value, confidence=float(result.scores[0]), critical=True,
                       method="pdf_cell_ocr", evidence=f"{label} {result.txts[0]}")


def _read_transport_pdf(path: Path, category: str):
    """Orient the printed text before classification, without changing the upload."""
    with ExitStack() as files:
        source = path
        page = None
        try:
            import pdfplumber
            pdf = files.enter_context(pdfplumber.open(source))
            if pdf.pages:
                page = pdf.pages[0]
                # Character matrices include both the page rotation and the
                # issuer's own transforms. Ignore isolated rotated captions.
                angles = Counter()
                for char in page.chars:
                    a, b = char["matrix"][:2]
                    angle = (90 if b > 0 else 270) if abs(b) > abs(a) else (0 if a >= 0 else 180)
                    angles[angle] += 1
                if angles:
                    angle, count = angles.most_common(1)[0]
                    if angle and count > len(page.chars) * .75:
                        from pypdf import PdfReader, PdfWriter
                        normalized = PdfWriter()
                        normalized.add_page(PdfReader(path).pages[0]).rotate(angle)
                        source = files.enter_context(BytesIO())
                        normalized.write(source)
                        source.seek(0)
                        pdf = files.enter_context(pdfplumber.open(source))
                        page = pdf.pages[0]
            text = "\n".join(p.extract_text() or "" for p in pdf.pages)
        except Exception:
            page, source, text = None, path, _pdf_text(path)
        kind = classify_transport_text(text) if category == "transport_ticket" else category
        if page is not None and (not text.strip() or kind == "unknown_transport" and page.images):
            scan_kind, scan_fields = _scanned_transport(page, category)
            if scan_kind != "unknown_transport":
                return scan_kind, scan_fields
        if kind == "air_ticket":
            return kind, _air_pdf_fields(page, text)
        if kind == "train_ticket":
            return kind, parse_train_ticket_pdf(source, text)
        return kind, []


def parse_air_ticket_pdf(path: Path) -> list[dict[str, object]]:
    return _read_transport_pdf(path, "air_ticket")[1]


def _ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        _OCR_ENGINE = create_offline_ocr()
    return _OCR_ENGINE


def _page_image(page):
    return page.to_image(resolution=min(288, 72 * 3600 / max(page.width, page.height)),
                         antialias=True).original


def _whole_page_ocr(image):
    # RapidOCR retains switches between calls. Explicitly restore page mode
    # after reading individual cells with detection turned off.
    return _ocr_engine()(image, use_det=True, use_cls=True, use_rec=True)


def _scanned_transport(page, category):
    """OCR only when the PDF text layer cannot identify the ticket."""
    from PIL import ImageChops, ImageOps

    image = upright_receipt(_page_image(page), _ocr_engine())
    result = _whole_page_ocr(image)
    words = []
    # The layout reader works in landscape-page points, independent of scan DPI.
    scale = 842 / image.width
    for box, text, score in zip(result.boxes if result.boxes is not None else [],
                                result.txts or (), result.scores or ()):
        x0, y0 = box.min(axis=0)
        x1, y1 = box.max(axis=0)
        if score < .97 and re.fullmatch(r"[A-Z0-9]{2}\d{3,4}", text):
            crop = image.crop((int(x0)-2, int(y0)-2, int(x1)+3, int(y1)+3)).convert("RGB")
            ink = ImageChops.invert(crop.convert("L")).point(lambda p: 255 if p > 130 else 0).getbbox()
            if ink:
                reread = _ocr_engine()(ImageOps.expand(crop.crop(ink), border=8, fill="white"),
                                      use_det=False, use_cls=False)
                if reread.txts and reread.scores[0] > max(.97, score):
                    text, score = reread.txts[0], reread.scores[0]
                elif not reread.txts or reread.txts[0] != text:
                    continue
        if score >= .80:
            words.append(dict(text=text, x0=float(x0)*scale, x1=float(x1)*scale,
                              top=float(y0)*scale, bottom=float(y1)*scale))
    # Recreate printed rows so railway stations and full digital invoices
    # retain their left-to-right relationships.
    rows = []
    for w in sorted(words, key=lambda w: w["top"]):
        if not rows or abs(w["top"] - rows[-1][0]["top"]) > 4:
            rows.append([])
        rows[-1].append(w)
    text = "\n".join(" ".join(w["text"] for w in sorted(row, key=lambda w: w["x0"])) for row in rows)
    kind = classify_transport_text(text) if category == "transport_ticket" else category
    if kind == "air_ticket":
        fields = (parse_air_transport_invoice_text(text) if is_air_transport_invoice_text(text)
                  else parse_air_ticket_layout_words(words))
    elif kind == "train_ticket":
        fields = parse_train_ticket_text(text)
    else:
        fields = []
    for field in fields:
        field["method"] = "local_rapidocr"
    return kind, fields


def _open_photo(path):
    from PIL import Image
    if path.suffix.lower() == ".heic":
        from pillow_heif import register_heif_opener
        register_heif_opener()
    return Image.open(path)


def _ocr_result(path: Path) -> tuple[list[str], list[float]]:
    with _open_photo(path) as source:
        image = upright_receipt(source, _ocr_engine())
    result = _whole_page_ocr(image)
    return list(result.txts or ()), list(result.scores or ())


def parse_payment_record_ocr_lines(
    texts: list[str], scores: list[float] | None = None
) -> list[dict[str, object]]:
    """Extract a bank transaction screenshot without any online service."""

    cleaned = [re.sub(r"\s+", " ", text).strip() for text in texts if text.strip()]
    joined = "\n".join(cleaned)
    confidence = min(scores or [0.90])
    confidence = max(0.70, min(confidence, 0.99))
    fields: list[dict[str, object]] = []

    datetime_match = re.search(
        r"(20\d{2})[/.年-](\d{1,2})[/.月-](\d{1,2})日?\s*"
        r"([0-2]?\d):([0-5]\d)(?::[0-5]\d)?",
        joined,
    )
    date_match = datetime_match or re.search(
        r"(?:交易时间|支付时间)\s*[:：]?\s*(20\d{2})[/.年-](\d{1,2})[/.月-](\d{1,2})日?", joined)
    if date_match:
        parts = [int(part) for part in date_match.groups()]
        try:
            value = (datetime(*parts).isoformat(timespec="minutes") if datetime_match
                     else date(*parts).isoformat())
        except ValueError:
            pass  # Preserve the amount if OCR produced an impossible calendar date.
        else:
            fields.append(_field("transaction_time", value, confidence=confidence, critical=True,
                                 method="local_rapidocr", evidence=date_match[0]))

    amount_evidence = ""
    amount_value = ""
    standalone = {}
    for line in cleaned:
        amount_match = re.fullmatch(
            r"\s*(?:[-−－]\s*)?(?:[¥￥]|RMB|CNY)?\s*([\d,]+\.\d{1,2})\s*(?:元)?\s*",
            line,
        )
        if not amount_match:
            continue
        # A standalone decimal amount is safe here; times and order numbers do
        # not contain a decimal point.  Reimbursement uses the absolute charge.
        standalone[amount_match.group(1).replace(",", "")] = line
    if len(standalone) == 1:
        amount_value, amount_evidence = next(iter(standalone.items()))
    # A transaction amount takes precedence over a separately displayed balance.
    labelled = re.search(
        r"(?:交易金额|支付金额|结算金额|订单金额|(?:^|\n)金额)\s*[:：]?\s*"
        r"(?:[-−－]\s*)?(?:[¥￥]|RMB|CNY)?\s*([\d,]+(?:\.\d{1,2})?)", joined, re.I)
    if labelled:
        amount_value, amount_evidence = labelled[1].replace(",", ""), labelled[0]
    if amount_value:
        fields.append(_field("amount", f"{money(amount_value):.2f}", confidence=confidence, critical=True, method="local_rapidocr", evidence=amount_evidence))

    def value_after_label(*labels: str) -> str:
        for index, line in enumerate(cleaned):
            for label in labels:
                if label not in line:
                    continue
                inline = line.split(label, 1)[1].lstrip("：: ")
                if inline:
                    return inline
                if index + 1 < len(cleaned):
                    return cleaned[index + 1]
        return ""

    description = value_after_label("交易描述", "商户全称", "商品", "商户名称")
    classification_text = " ".join(cleaned)
    category = "other"
    display_name = "支付记录"
    if re.search(r"酒店|宾馆|住宿|旅馆", classification_text):
        category = "lodging"
        display_name = "住宿费"
    elif re.search(r"航空|机票|民航|铁路|火车|12306|客票", classification_text):
        category = "ticket"
        display_name = "交通票据"
    elif re.search(r"保险|意外险", classification_text):
        category = "insurance"
        display_name = "保险费"
    if description:
        fields.append(_field("merchant_description", description, confidence=confidence, critical=False, method="local_rapidocr", evidence=description))
    fields.append(_field("category", category, confidence=confidence, critical=True, method="local_rapidocr", evidence=description or "未识别到交易描述"))
    fields.append(_field("display_name", display_name, confidence=confidence, critical=True, method="local_rapidocr", evidence=description or "默认名称"))
    return fields


def parse_payment_record_image(path: Path) -> list[dict[str, object]]:
    texts, scores = _ocr_result(path)
    return parse_payment_record_ocr_lines(texts, scores)


def lodging_photo_quality(path: Path) -> list[str]:
    """Return capture-quality guidance without attempting invoice validation."""

    from PIL import Image, ImageOps

    issues: list[str] = []
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source)
        width, height = image.size
        if min(width, height) < 700 or max(width, height) < 1100:
            issues.append("照片分辨率偏低，请重新正面拍摄整张发票，确保四角完整、文字清晰")
    return issues


def parse_lodging_invoice_image(path: Path) -> list[dict[str, object]]:
    """OCR a paper lodging invoice photo with a conservative enhancement pass."""

    with _open_photo(path) as source:
        return _lodging_image_fields(source)


def _lodging_image_fields(source):
    from PIL import Image, ImageEnhance, ImageOps

    image = upright_receipt(source, _ocr_engine())
    result = _whole_page_ocr(image)
    fields = parse_lodging_invoice_text("\n".join(result.txts or ()))
    present = {f["name"] for f in fields}
    if REQUIRED_FIELDS["lodging_invoice"] - present:
        scale = min(3, 2200 / max(image.size))
        if scale > 1:
            image = image.resize((round(image.width*scale), round(image.height*scale)), Image.Resampling.LANCZOS)
        enhanced = ImageEnhance.Sharpness(ImageOps.autocontrast(image, cutoff=1)).enhance(1.35)
        second = _whole_page_ocr(enhanced)
        fields.extend(f for f in parse_lodging_invoice_text("\n".join(second.txts or ())) if f["name"] not in present)
    confidence = min(result.scores or [.80])
    for field in fields:
        field["method"] = "local_rapidocr"
        field["confidence"] = min(float(field.get("confidence", confidence)), confidence)
    return fields


def _first(patterns: list[str], text: str, flags: int = 0) -> tuple[str, str] | None:
    for pattern in patterns:
        match = re.search(pattern, text, flags)
        if match:
            return match.group(1).strip(), match.group(0).strip()
    return None


def _normalize_date(value: str) -> str:
    value = re.sub(r"\s+", "", value).replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y年%m月%d日", "%Y%m%d"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError(f"unsupported date: {value}")


def parse_train_ticket_text(text: str) -> list[dict[str, object]]:
    compact = re.sub(r"[ \t]+", " ", text.replace("\u00a0", " "))
    fields: list[dict[str, object]] = []

    compact_without_space = re.sub(r"\s+", "", text)
    expense_type = "ticket"
    expense_evidence = "普通铁路电子客票"
    if "改签费" in compact_without_space:
        expense_type = "reschedule_fee"
        expense_evidence = "改签费"
    elif "退票费" in compact_without_space:
        expense_type = "refund_fee"
        expense_evidence = "退票费"
    fields.append(
        _field(
            "expense_type",
            expense_type,
            confidence=0.99,
            critical=False,
            method="railway_expense_marker",
            evidence=expense_evidence,
        )
    )

    specifications = (
        (
            "passenger_name",
            [
                r"(?:旅客姓名|姓名)\s*[:：]?\s*([\u4e00-\u9fff·]{2,20})",
                r"[0-9Xx]{6,10}\*{2,8}[0-9Xx]{3,6}\s+([\u4e00-\u9fff·]{2,20})",
            ],
            True,
        ),
        (
            "travel_date",
            [
                r"((?:20)\d{2}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}\s*日?)\s+"
                r"[0-2]?\d:[0-5]\d\s*开",
                r"乘车日期\s*[:：]?\s*((?:20)\d{6})",
                r"((?:20)\d{2}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}\s*日?)",
            ],
            True,
        ),
        (
            "travel_time",
            [
                r"(?:开车时间|时间)\s*[:：]?\s*([0-2]?\d:[0-5]\d)",
                r"\b([0-2]?\d:[0-5]\d)\s*开",
            ],
            True,
        ),
        ("train_number", [r"\b([GDCZTKLS]\d{1,5})\b"], True),
        (
            "seat_class",
            [r"((?:商务|特等|一等|二等|软卧|硬卧|软座|硬座|无座)座?)"],
            False,
        ),
        (
            "amount",
            [
                r"[¥￥]\s*(\d+(?:\.\d{1,2})?)",
                r"(?:票价|金额|价税合计)[^\d¥￥]{0,12}[¥￥]?\s*(\d+(?:\.\d{1,2})?)",
                r"(\d+(?:\.\d{1,2})?)\s*元",
            ],
            True,
        ),
    )
    for name, patterns, critical in specifications:
        found = _first(patterns, compact, re.IGNORECASE)
        if not found:
            continue
        value, evidence = found
        if name == "travel_date":
            value = _normalize_date(value)
        elif name == "travel_time" and len(value) == 4:
            value = "0" + value
        elif name == "amount":
            value = f"{money(value):.2f}"
        fields.append(
            _field(
                name,
                value,
                confidence=0.88,
                critical=critical,
                method="pdf_text_regex",
                evidence=evidence,
            )
        )

    _apply_train_route_row(text, fields, method="pdf_text_route_row")

    route_patterns = [
        r"(?:出发站|发站)\s*[:：]?\s*([\u4e00-\u9fff]{2,12}(?:站)?)",
        r"([\u4e00-\u9fff]{2,12}站)\s*(?:→|—|至)",
    ]
    arrival_patterns = [
        r"(?:到达站|到站)\s*[:：]?\s*([\u4e00-\u9fff]{2,12}(?:站)?)",
        r"(?:→|—|至)\s*([\u4e00-\u9fff]{2,12}站)",
    ]
    for name, patterns in (
        ("departure_station", route_patterns),
        ("arrival_station", arrival_patterns),
    ):
        if any(field.get("name") == name for field in fields):
            continue
        found = _first(patterns, compact)
        if found:
            value, evidence = found
            fields.append(
                _field(
                    name,
                    value.removesuffix("站"),
                    confidence=0.82,
                    critical=True,
                    method="pdf_text_regex",
                    evidence=evidence,
                )
            )
    return fields


def parse_lodging_invoice_text(text: str) -> list[dict[str, object]]:
    compact = re.sub(r"[ \t]+", " ", text.replace("\u00a0", " "))
    fields: list[dict[str, object]] = []
    specifications = (
        (
            "invoice_number",
            [
                r"(?:发票号码|数电票号码)\s*[:：]?\s*(\d{8,24})",
                r"\b(\d{20})\b",
            ],
            True,
            0.96,
        ),
        (
            "invoice_date",
            [
                r"(?:开票日期)\s*[:：]?\s*((?:20)\d{2}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}\s*日?)",
                r"((?:20)\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)",
            ],
            False,
            0.94,
        ),
        (
            "seller_name",
            [
                r"(?:销售方名称|销方名称)\s*[:：]?\s*([^\n]{2,80})",
                r"销售方信息[^\n]*\n\s*名称\s*[:：]?\s*([^\n]{2,80})",
            ],
            False,
            0.82,
        ),
        (
            "total_amount",
            [
                r"[零壹贰叁肆伍陆柒捌玖拾佰仟万亿圆元角分]{2,40}(?:圆|元)整\s*[¥￥]\s*(\d+(?:\.\d{1,2})?)",
                r"价税合计(?:\s*\(小写\))?[\s\S]{0,240}?[¥￥]\s*(\d+(?:\.\d{1,2})?)",
                r"(?:合计金额|发票金额)\s*[:：]?\s*[¥￥]?\s*(\d+(?:\.\d{1,2})?)",
            ],
            True,
            0.94,
        ),
    )
    for name, patterns, critical, confidence in specifications:
        found = _first(patterns, compact, re.IGNORECASE)
        if not found:
            continue
        value, evidence = found
        if name == "invoice_date":
            try:
                value = _normalize_date(value)
            except ValueError:
                continue
        elif name == "total_amount":
            value = f"{money(value):.2f}"
        fields.append(
            _field(
                name,
                value,
                confidence=confidence,
                critical=critical,
                method="pdf_text_regex",
                evidence=evidence,
            )
        )
    return fields


def _air_ticket_fields(path: Path) -> list[dict[str, object]]:
    ticket = parse_air_ticket(path)
    values = (
        ("invoice_number", ticket.invoice_number, True),
        ("passenger_name", ticket.passenger_name, True),
        ("ticket_number", ticket.ticket_number, True),
        ("origin", ticket.origin, True),
        ("destination", ticket.destination, True),
        ("carrier", ticket.carrier, False),
        ("flight_number", ticket.flight_number, True),
        ("seat_class", ticket.seat_class, False),
        ("travel_datetime", ticket.travel_datetime.isoformat(timespec="minutes"), True),
        ("ticket_total", f"{ticket.ticket_total:.2f}", True),
        ("insurance_fee", f"{ticket.insurance_fee:.2f}", True),
        ("invoice_date", ticket.invoice_date.date().isoformat(), False),
        ("buyer_name", ticket.buyer_name, False),
    )
    return [
        _field(
            name,
            value,
            confidence=0.99,
            critical=critical,
            method="ofd_structured_text",
        )
        for name, value, critical in values
    ]


def _document_result(record: dict[str, object]) -> dict[str, object]:
    path = Path(str(record["archived_path"]))
    category = str(record["category"])
    file_type = str(record["file_type"])
    result: dict[str, object] = {
        "source_id": record["id"],
        "source_sha256": record["sha256"],
        "source_path": str(path),
        "original_name": record["original_name"],
        "category": category,
        "document_type": "unknown",
        "status": "manual_review",
        "fields": [],
        "issues": [],
    }
    try:
        if category in {"air_ticket", "transport_ticket"} and path.suffix.lower() == ".ofd":
            result["document_type"] = "air_ticket"
            result["fields"] = _air_ticket_fields(path)
        elif category in {"air_ticket", "train_ticket", "transport_ticket"} and file_type == "pdf":
            result["document_type"], result["fields"] = _read_transport_pdf(path, category)
            if result["document_type"] == "unknown_transport":
                result["issues"] = ["无法自动区分飞机票或火车票，请选择票据类型并补充字段"]
                return result
        elif category == "lodging_invoice" and file_type == "pdf":
            result["document_type"] = "lodging_invoice"
            result["fields"] = parse_lodging_invoice_text(_pdf_text(path))
            present = {f["name"] for f in result["fields"]}
            if REQUIRED_FIELDS["lodging_invoice"] - present:
                import pdfplumber
                with pdfplumber.open(path) as pdf:
                    if pdf.pages and pdf.pages[0].images:
                        recovered = _lodging_image_fields(_page_image(pdf.pages[0]))
                        result["fields"].extend(f for f in recovered if f["name"] not in present)
        elif category == "paper_lodging_invoice" and file_type == "image":
            result["document_type"] = "lodging_invoice"
            result["fields"] = parse_lodging_invoice_image(path)
            result["quality_warnings"] = lodging_photo_quality(path)
        elif category in {"card_receipt", "payment_screenshot", "payment_record"}:
            result["document_type"] = "card_receipt"
            result["fields"] = parse_payment_record_image(path)
        elif category in {"train_ticket", "transport_ticket"} and file_type == "image":
            result["document_type"] = "train_ticket_image"
            texts, _ = _ocr_result(path)
            result["fields"] = parse_train_ticket_text("\n".join(texts))
        elif category == "supporting_document":
            result["document_type"] = "supporting_document"
            result["status"] = "confirmed"
            result["issues"] = []
            return result
        else:
            result["issues"] = ["当前材料类型不自动提取，保留原件并等待人工确认"]
            return result
    except Exception as error:
        result["status"] = "error"
        # Keep the technical diagnostic in the archive for developers, but do
        # not expose PDF/OCR/library exceptions in the user-facing workflow.
        result["internal_diagnostic"] = str(error)
        result["issues"] = ["该票据暂时无法识别，请查看原件并手动补充关键信息"]
        return result

    fields = list(result["fields"])
    if not fields:
        result["issues"] = ["未提取到可用字段，需要人工录入"]
        return result
    missing = _missing_required_fields(result)
    if missing:
        result["issues"] = ["缺少必要字段：" + "、".join(display_field_names(missing))]
    result["status"] = "needs_confirmation" if any(
        bool(item["critical"]) for item in fields
    ) else "extracted"
    return result


def extract_source_manifest(manifest: dict[str, object]) -> dict[str, object]:
    documents = [_document_result(record) for record in manifest.get("records", [])]
    report = {
        "schema_version": EXTRACTION_SCHEMA_VERSION,
        "case_id": manifest["case_id"],
        "source_files": deepcopy(list(manifest.get("records", []))),
        "documents": documents,
    }
    report["summary"] = extraction_summary(report)
    return report


def extraction_summary(report: dict[str, object]) -> dict[str, int]:
    documents = list(report.get("documents", []))
    return {
        "source_count": len(documents),
        "extracted_count": sum(
            item.get("status") in {"extracted", "needs_confirmation", "confirmed"}
            for item in documents
        ),
        "manual_review_count": sum(item.get("status") == "manual_review" for item in documents),
        "error_count": sum(item.get("status") == "error" for item in documents),
        "unconfirmed_critical_count": sum(
            bool(field.get("critical")) and not bool(field.get("confirmed"))
            for item in documents
            for field in item.get("fields", [])
        ),
    }


def confirm_field(
    report: dict[str, object],
    source_id: str,
    field_name: str,
    value: object | None = None,
) -> None:
    for document in report.get("documents", []):
        if document.get("source_id") != source_id:
            continue
        for field in document.get("fields", []):
            if field.get("name") == field_name:
                if value is not None:
                    field["value"] = value
                    field["method"] = "user_corrected"
                    field["confidence"] = 1.0
                field["confirmed"] = True
                _refresh_document_status(document)
                report["summary"] = extraction_summary(report)
                return
        raise KeyError(f"field not found: {source_id}/{field_name}")
    raise KeyError(f"source not found: {source_id}")


def add_manual_field(
    report: dict[str, object], source_id: str, field_name: str, value: object
) -> None:
    for document in report.get("documents", []):
        if document.get("source_id") != source_id:
            continue
        fields = document.setdefault("fields", [])
        if any(field.get("name") == field_name for field in fields):
            confirm_field(report, source_id, field_name, value)
            return
        fields.append(
            {
                "name": field_name,
                "value": value,
                "confidence": 1.0,
                "critical": True,
                "confirmed": True,
                "method": "user_entered",
                "evidence": "",
            }
        )
        document["issues"] = []
        _refresh_document_status(document)
        report["summary"] = extraction_summary(report)
        return
    raise KeyError(f"source not found: {source_id}")


def confirm_document(report: dict[str, object], source_id: str) -> None:
    for document in report.get("documents", []):
        if document.get("source_id") != source_id:
            continue
        document_type = str(document.get("document_type", "unknown"))
        if document_type == "supporting_document":
            document["status"] = "confirmed"
            document["issues"] = []
            report["summary"] = extraction_summary(report)
            return
        if document_type not in REQUIRED_FIELDS:
            raise ValueError("请先选择正确的票据类型，再确认字段")
        missing = _missing_required_fields(document)
        if missing:
            raise ValueError("该材料缺少必要字段：" + "、".join(display_field_names(missing)))
        if any(field.get("critical") and not field.get("confirmed") for field in document.get("fields", [])):
            raise ValueError("该材料仍有未确认的关键字段")
        document["status"] = "confirmed"
        document["issues"] = []
        report["summary"] = extraction_summary(report)
        return
    raise KeyError(f"source not found: {source_id}")


def accept_recognized_document(report: dict[str, object], source_id: str) -> None:
    """Accept every populated field in one document as a deliberate UI action.

    ``confirm_document`` remains the strict low-level guard: it never silently
    turns extracted values into confirmed values.  This function represents an
    explicit click on “确认这张票据/全部确认”, so it first validates completeness
    and then records the user's acceptance of every displayed value.
    """

    for document in report.get("documents", []):
        if document.get("source_id") != source_id:
            continue
        document_type = str(document.get("document_type", "unknown"))
        if document_type == "supporting_document":
            confirm_document(report, source_id)
            return
        if document.get("status") == "error":
            details = "；".join(str(item) for item in document.get("issues", []))
            raise ValueError(details or "该材料识别失败，请修改后再确认")
        if document_type not in REQUIRED_FIELDS:
            raise ValueError("请先选择正确的票据类型，再确认字段")
        missing = _missing_required_fields(document)
        if missing:
            raise ValueError("缺少必要字段：" + "、".join(display_field_names(missing)))
        for field in document.get("fields", []):
            if field.get("value") not in {None, ""}:
                field["confirmed"] = True
        confirm_document(report, source_id)
        return
    raise KeyError(f"source not found: {source_id}")


def _refresh_document_status(document: dict[str, object]) -> None:
    fields = document.get("fields", [])
    missing = _missing_required_fields(document)
    if missing:
        document["status"] = "needs_confirmation"
        document["issues"] = ["缺少必要字段：" + "、".join(display_field_names(missing))]
    elif any(field.get("critical") and not field.get("confirmed") for field in fields):
        document["status"] = "needs_confirmation"
        document["issues"] = []
    elif fields:
        document["status"] = "confirmed"
        document["issues"] = []


def _missing_required_fields(document: dict[str, object]) -> list[str]:
    required = REQUIRED_FIELDS.get(str(document.get("document_type")), set())
    present = {
        str(field.get("name"))
        for field in document.get("fields", [])
        if field.get("value") not in {None, ""}
    }
    return sorted(required - present)


def blocking_extraction_issues(report: dict[str, object]) -> list[str]:
    issues: list[str] = []
    lodging_invoice_sources: dict[str, list[str]] = {}
    for document in report.get("documents", []):
        if document.get("document_type") == "supporting_document":
            continue
        source = str(document.get("original_name", document.get("source_id", "材料")))
        if document.get("document_type") == "lodging_invoice":
            invoice_number = str(field_map(document).get("invoice_number", "")).strip()
            if invoice_number:
                lodging_invoice_sources.setdefault(invoice_number, []).append(source)
        photo_guidance = ""
        if document.get("category") == "paper_lodging_invoice":
            quality_warnings = [
                str(item) for item in document.get("quality_warnings", [])
            ]
            if quality_warnings:
                photo_guidance = "；" + "；".join(quality_warnings)
        if document.get("status") in {"error", "manual_review"}:
            missing = _missing_required_fields(document)
            if missing:
                issues.append(
                    f"《{source}》缺少必要字段，未识别到【{'、'.join(display_field_names(missing))}】。"
                    "请选中该票据，点击“手动修改”补充；若文件本身打不开，"
                    f"请重新取得原件后上传{photo_guidance}。"
                )
            else:
                issues.append(
                    f"《{source}》未能自动识别。请确认文件能正常打开、不是加密或损坏文件，"
                    "并优先重新上传原网站下载的原版文件。"
                )
        missing = _missing_required_fields(document)
        if missing and document.get("status") not in {"error", "manual_review"}:
            issues.append(
                f"《{source}》缺少【{'、'.join(display_field_names(missing))}】。"
                f"请选中该票据，点击“手动修改”补充{photo_guidance}。"
            )
        unconfirmed = [
            FIELD_DISPLAY_NAMES.get(str(field.get("name", "")), str(field.get("name", "")))
            for field in document.get("fields", [])
            if field.get("critical")
            and field.get("value") not in {None, ""}
            and not field.get("confirmed")
        ]
        if unconfirmed:
            issues.append(
                f"《{source}》的【{'、'.join(unconfirmed)}】尚未确认。"
                "请核对原件后确认该票据。"
            )
    for invoice_number, sources in lodging_invoice_sources.items():
        if len(sources) > 1:
            issues.append(
                f"住宿发票号码【{invoice_number}】重复，涉及《{'》《'.join(sources)}》。"
                "请移除重复上传的电子发票或纸质发票照片。"
            )
    return issues


def field_map(document: dict[str, object]) -> dict[str, object]:
    return {str(field["name"]): field.get("value") for field in document.get("fields", [])}


def write_extraction_report(report: dict[str, object], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def load_extraction_report(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8"))
