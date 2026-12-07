from __future__ import annotations

import json
import hashlib
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from app.case_draft import apply_extraction_to_case
from app.extraction import (
    REQUIRED_FIELDS,
    extract_source_manifest,
    extraction_summary,
    field_map,
    refresh_missing_train_route,
)
from app.locations import normalize_report_locations
from app.source_files import (
    DuplicateSourceFileError,
    detect_file_type,
    register_source_files,
    sha256_file,
)


def crop_brand_logo(source: Path, size: int = 28):
    """Return a circular, transparent crop of the supplied brand artwork."""

    from PIL import Image, ImageDraw

    with Image.open(source) as image:
        image = image.convert("RGBA")
        side = int(image.width * 0.91)
        left = (image.width - side) // 2
        top = (image.height - side) // 2
        circle = image.crop((left, top, left + side, top + side))
        circle = circle.resize((size, size), Image.Resampling.LANCZOS)
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
        circle.putalpha(mask)
        return circle

UPLOAD_CATEGORIES = {
    "transport_ticket": (
        "交通票据",
        "飞机行程单、机票全电发票或铁路 12306 电子票 PDF，以及铁路改签费，程序自动区分",
    ),
    "lodging_invoice": ("住宿电子发票", "酒店电子发票原版 PDF，将作为附件打印"),
    "paper_lodging_invoice": ("纸质住宿发票", "上传清晰照片用于识别；照片不打印，请保留纸质原件"),
    "payment_record": ("支付记录", "刷卡小票、公务卡记录或支付截图"),
    "supporting_document": ("辅助材料", "通知、审批单、邀请函等可选材料"),
}

LEGACY_CATEGORY_LABELS = {
    "air_ticket": "交通票据",
    "train_ticket": "交通票据",
    "paper_lodging_invoice": "纸质住宿发票",
    "card_receipt": "支付记录",
    "unknown_transport": "未识别交通票据",
    "supporting_document": "辅助材料",
    "payment_screenshot": "支付记录",
    **{key: value[0] for key, value in UPLOAD_CATEGORIES.items()},
}

DOCUMENT_LABELS = {
    "air_ticket": "飞机票",
    "train_ticket": "火车票",
    "train_ticket_image": "火车票照片",
    "lodging_invoice": "住宿发票",
    "card_receipt": "支付记录",
    "unknown_transport": "未识别交通票据",
    "supporting_document": "辅助材料",
    "unknown": "待识别材料",
}


def document_label(document: dict[str, object]) -> str:
    if document.get("category") == "paper_lodging_invoice":
        return "纸质住宿发票（照片不打印）"
    document_type = str(document.get("document_type", "unknown"))
    if document_type == "train_ticket":
        expense_type = str(field_map(document).get("expense_type", "ticket"))
        if expense_type == "reschedule_fee":
            return "火车改签费"
        if expense_type == "refund_fee":
            return "火车退票费"
    if document_type in DOCUMENT_LABELS:
        label = DOCUMENT_LABELS[document_type]
        if document_type != "unknown":
            return label
    category = str(document.get("category", ""))
    if category in {"air_ticket", "train_ticket", "transport_ticket"}:
        return "未识别交通票据"
    return DOCUMENT_LABELS.get(document_type, "材料")

FIELD_LABELS = {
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
    "seat_class": "座席/舱位",
    "amount": "金额",
    "expense_type": "票据性质",
    "invoice_number": "发票号码",
    "invoice_date": "开票日期",
    "seller_name": "销售方",
    "total_amount": "发票金额",
    "transaction_time": "交易时间",
    "category": "对应费用",
    "display_name": "记录名称",
    "merchant_description": "交易描述",
}

EDITOR_FIELDS = {
    "air_ticket": (
        "passenger_name", "ticket_number", "origin", "destination",
        "flight_number", "travel_datetime", "ticket_total", "insurance_fee", "seat_class",
    ),
    "train_ticket": (
        "passenger_name", "travel_date", "travel_time", "departure_station",
        "arrival_station", "train_number", "amount", "seat_class",
    ),
    "train_ticket_image": (
        "passenger_name", "travel_date", "travel_time", "departure_station",
        "arrival_station", "train_number", "amount", "seat_class",
    ),
    "lodging_invoice": ("invoice_number", "invoice_date", "seller_name", "total_amount"),
    "card_receipt": ("transaction_time", "amount", "category", "display_name"),
}

PAYMENT_CATEGORY_LABELS = {
    "ticket": "交通费",
    "lodging": "住宿费",
    "insurance": "保险费",
    "other": "其他",
}
PAYMENT_CATEGORY_CODES = {value: key for key, value in PAYMENT_CATEGORY_LABELS.items()}
RAIL_EXPENSE_TYPE_LABELS = {
    "ticket": "票价",
    "reschedule_fee": "改签费",
    "refund_fee": "退票费",
}

ALLOWED_SUFFIXES = {
    "transport_ticket": {".pdf", ".ofd"},
    "lodging_invoice": {".pdf"},
    "paper_lodging_invoice": {".jpg", ".jpeg", ".png", ".jfif", ".webp"},
    "payment_record": {".jpg", ".jpeg", ".png", ".jfif", ".heic", ".webp"},
    "supporting_document": {".pdf", ".ofd", ".jpg", ".jpeg", ".png", ".jfif", ".heic", ".webp", ".doc", ".docx", ".xls", ".xlsx"},
}


def make_case_id(now: datetime | None = None) -> str:
    moment = now or datetime.now()
    return f"trip_{moment:%Y%m%d_%H%M%S}_{uuid4().hex[:4]}"


def transport_kind_from_report(report: dict[str, object]) -> str:
    types = {
        str(document.get("document_type"))
        for document in report.get("documents", [])
    }
    if "air_ticket" in types and ({"train_ticket", "train_ticket_image"} & types):
        return "mixed"
    if "air_ticket" in types:
        return "plane"
    if {"train_ticket", "train_ticket_image"} & types:
        return "train"
    return ""


def stage2_missing_business(case: dict[str, object]) -> list[str]:
    labels = {
        "reason": "出差事由",
        "reimbursement_date": "报销日期",
    }
    missing = [label for key, label in labels.items() if not str(case.get(key, "")).strip()]
    if case.get("transport_kind") == "self_drive":
        for key, label in (("departure_city", "出发地"), ("destination", "目的地"),
                           ("start_date", "出发日期"), ("end_date", "返回日期")):
            if not str(case.get(key, "")).strip():
                missing.append(label)
    if case.get("special_trip"):
        if not case.get("special_events"):
            missing.append("特殊事项")
        if not case.get("special_dates_confirmed"):
            missing.append("特殊行程起止时间确认")
        if not str(case.get("special_reason", "")).strip():
            missing.append("特殊情况原因")
    return missing


def has_case_progress(
    case: dict[str, object],
    pending_source_files: dict[str, list[Path]],
    generation_result: dict[str, object] | None = None,
) -> bool:
    if (any(pending_source_files.values()) or case.get("source_files")
            or case.get("travellers") or case.get("special_trip") or generation_result):
        return True
    return any(
        bool(str(case.get(key, "")).strip())
        for key in ("department", "contact", "reason", "destination", "start_date", "end_date")
    )


def document_review_state(document: dict[str, object]) -> str:
    """Return one UI state shared by tree, buttons and stage navigation."""

    document_type = str(document.get("document_type", "unknown"))
    if document_type == "supporting_document":
        return "confirmed"
    if document.get("status") == "error":
        return "error"
    required = REQUIRED_FIELDS.get(document_type)
    if required is None:
        return "incomplete"
    fields = field_map(document)
    if any(fields.get(name) in {None, ""} for name in required):
        return "incomplete"
    if document.get("status") == "confirmed":
        return "confirmed"
    return "ready_to_confirm"


def review_state_counts(report: dict[str, object]) -> dict[str, int]:
    counts = {"confirmed": 0, "ready_to_confirm": 0, "incomplete": 0, "error": 0}
    for document in report.get("documents", []):
        if document.get("document_type") == "supporting_document":
            continue
        state = document_review_state(document)
        counts[state] += 1
    return counts


def process_uploaded_materials(
    case: dict[str, object],
    pending_source_files: dict[str, list[Path]],
) -> dict[str, object]:
    """Recognize uploads in place without copying or modifying source files."""

    updated = deepcopy(case)
    case_id = str(updated["case_id"])
    existing_records = updated.get("source_files", [])
    current_hashes: dict[str, str] = {}
    for record in existing_records:
        source = Path(str(record["archived_path"]))
        digest = sha256_file(source)
        if digest in current_hashes:
            raise DuplicateSourceFileError(
                f"重复材料：《{source.name}》与《{current_hashes[digest]}》内容相同。"
            )
        current_hashes[digest] = source.name
        record.update(sha256=digest, size_bytes=source.stat().st_size, file_type=detect_file_type(source))
    if any(pending_source_files.values()):
        manifest = register_source_files(
            case_id,
            pending_source_files,
            existing_manifest={"case_id": case_id, "records": updated.get("source_files", [])},
        )
        updated["source_files"] = manifest["records"]

    records = updated.get("source_files", [])
    old_report = case.get("extraction_report", {})
    old_documents = {
        str(document.get("source_id")): document
        for document in old_report.get("documents", [])
    } if isinstance(old_report, dict) and old_report.get("case_id") == case_id else {}
    reused: dict[str, dict[str, object]] = {}
    to_extract = []
    for record in records:
        previous = old_documents.get(str(record["id"]))
        if (
            previous and previous.get("source_sha256") == record["sha256"]
            and previous.get("category") == record["category"]
            and previous.get("status") != "error"
            and (previous.get("fields") or previous.get("document_type") == "supporting_document")
        ):
            document = deepcopy(previous)
            document.update(source_path=record["archived_path"], original_name=record["original_name"], source_sha256=record["sha256"])
            refresh_missing_train_route(document, Path(str(record["archived_path"])))
            reused[str(record["id"])] = document
        else:
            to_extract.append(record)
    report = extract_source_manifest({"case_id": case_id, "records": to_extract})
    extracted = {str(document["source_id"]): document for document in report["documents"]}
    report["source_files"] = deepcopy(records)
    report["documents"] = [reused.get(str(record["id"]), extracted.get(str(record["id"]))) for record in records]
    if any(document is None for document in report["documents"]):
        raise ValueError("识别结果与材料清单不一致，请重新识别。")
    report["summary"] = extraction_summary(report)
    normalize_report_locations(report)
    if any(
        document.get("document_type") == "train_ticket_image"
        for document in report.get("documents", [])
    ):
        raise ValueError("火车票仅支持从铁路12306下载的正规电子票PDF，请重新上传PDF原件。")
    kind = transport_kind_from_report(report)
    if kind:
        updated["transport_kind"] = kind
    updated["extraction_report"] = report
    updated["extraction_report_path"] = ""
    return apply_extraction_to_case(updated, report)


def case_input_fingerprint(case: dict[str, object]) -> str:
    """Bind a generated PDF to the complete case that produced it."""
    payload = json.dumps(case, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
