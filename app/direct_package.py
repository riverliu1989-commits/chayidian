"""Render an editable claim and available originals after explicit confirmation."""

import json
from datetime import date
from decimal import InvalidOperation
from pathlib import Path

from app.extraction import field_map
from app.package_builder import PackageMaterial, build_package, write_manifest
from app.rules import money
from app.travel_claim import build_travel_claim, validate_travel_claim_data


def known_date(value):
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def known_amount(value):
    if value in (None, ""):
        return ""
    try:
        amount = money(value)
        return f"{amount:.2f}" if amount.is_finite() and amount >= 0 else ""
    except (ValueError, TypeError, InvalidOperation):
        return ""


def partial_claim(case, allowance):
    start, end = (known_date(case.get(key)) for key in ("start_date", "end_date"))
    reimbursement = known_date(case.get("reimbursement_date"))
    names = [str(name) for name in case.get("travellers", []) if str(name).strip()]
    kind = str(case.get("transport_kind", ""))
    rows = [dict(line) for line in case.get("journeys", [])]
    if not rows:
        for document in case.get("extraction_report", {}).get("documents", []):
            document_kind = document.get("document_type")
            if document_kind not in {"air_ticket", "train_ticket", "train_ticket_image"}:
                continue
            fields = field_map(document)
            if fields.get("expense_type", "ticket") != "ticket":
                continue
            travel = known_date(fields.get("travel_datetime") or fields.get("travel_date"))
            name = str(fields.get("passenger_name") or "").strip()
            if name and name not in names:
                names.append(name)
            rows.append({
                "departure_month": travel.month if travel else "",
                "departure_day": travel.day if travel else "",
                "arrival_month": travel.month if travel else "",
                "arrival_day": travel.day if travel else "",
                "departure_place": fields.get("origin") or fields.get("departure_station") or "",
                "arrival_place": fields.get("destination") or fields.get("arrival_station") or "",
                "person_count": 1 if name else "",
                "vehicle": "飞机" if document_kind == "air_ticket" else "火车",
                "traffic_amount": known_amount(fields.get("ticket_total", fields.get("amount"))),
            })
    if not rows and (start or end or kind or case.get("departure_city") or case.get("destination") or allowance):
        rows.append({
            "departure_month": start.month if start else "",
            "departure_day": start.day if start else "",
            "arrival_month": end.month if end else "",
            "arrival_day": end.day if end else "",
            "departure_place": case.get("departure_city", ""),
            "arrival_place": case.get("destination", ""),
            "person_count": len(names) or "",
            "vehicle": {"local": "公车" if case.get("local_vehicle") == "official" else "市内", "self_drive": "驾车", "plane": "飞机", "train": "火车", "mixed": "飞机、火车"}.get(kind, ""),
            "traffic_amount": "",
        })
    for index, row in enumerate(rows):
        row["allowance_days"] = 0
        row["allowance_amount"] = (known_amount(allowance) or "0.00") if index == 0 else "0.00"

    return {
        "case_id": case["case_id"],
        "department": case.get("department", ""),
        "traveller": "、".join(names),
        "reason": case.get("reason", ""),
        "start_date": start.isoformat() if start else "",
        "end_date": end.isoformat() if end else "",
        "reimbursement_year": reimbursement.year if reimbursement else "",
        "reimbursement_month": reimbursement.month if reimbursement else "",
        "reimbursement_day": reimbursement.day if reimbursement else "",
        "attachments": case.get("attachments", {}),
        "allowance_standard": known_amount(case.get("allowance_standard")) or "0.00",
        "line_items": rows,
    }


def generate_direct_package(case, allowance, output_root):
    # Use the application's normal templates, conversions and PDF merge.
    from app import package_service as service

    preflight = service.preflight_case(case)
    compiled = preflight["compiled"]
    claim = compiled["claim"] if compiled else None
    if claim is not None:
        try:
            validate_travel_claim_data(service.MAPPING, claim)
        except (ValueError, TypeError, KeyError, InvalidOperation):
            claim = None
    partial = claim is None
    if partial:
        claim = partial_claim(case, allowance)

    base = service._unique_output_directory(output_root, service.case_output_folder_name(case))
    editable = base / "可编辑文件"
    print_dir = base / "打印文件"
    inputs = base / "程序数据"
    for folder in (editable, print_dir, inputs):
        folder.mkdir(parents=True, exist_ok=True)
    claim_json = inputs / "claim.json"
    claim_json.write_text(json.dumps(claim, ensure_ascii=False, indent=2), encoding="utf-8")
    claim_xlsx = editable / "01_差旅费报销单.xlsx"
    claim_pdf = print_dir / "01_差旅费报销单.pdf"
    built = build_travel_claim(service.MAPPING, claim_json, claim_xlsx, partial=partial)
    service._export_office(claim_xlsx, claim_pdf)

    sections = {"travel_claim": claim_pdf}
    groups = {
        "lodging_invoices": {"lodging_invoice"},
        "transport_tickets": {"transport_ticket", "air_ticket", "train_ticket"},
        "card_receipts": {"card_receipt", "payment_screenshot", "payment_record"},
        "supporting_documents": {"supporting_document"},
    }
    listed = [
        item for item in preflight["material_order"]
        if item["id"] in groups or item["id"] == "travel_claim"
    ]
    for item in listed:
        key = item["id"]
        if key not in groups:
            continue
        paths = service._source_paths(case, groups[key])
        if not paths:
            continue
        output = print_dir / f"{len(sections) + 1:02d}_{item['name']}.pdf"
        if key == "transport_tickets" and case.get("transport_kind") == "plane":
            service._build_air_pages(service._ordered_air_paths(case), output)
        else:
            service._build_supporting_pdf(paths, output)
        sections[key] = output

    materials = [
        PackageMaterial(index, item["id"], item["name"], sections[item["id"]])
        for index, item in enumerate((entry for entry in listed if entry["id"] in sections), start=1)
    ]
    case_id = case["case_id"]
    pdf = base / f"{case_id}_完整报销材料包.pdf"
    manifest = build_package(materials, pdf, title="完整报销材料包")
    manifest_path = base / "材料包清单.json"
    write_manifest(manifest, manifest_path)
    result = {
        "status": "completed",
        "direct": True,
        "case_id": case_id,
        "output_directory": str(base),
        "editable_directory": str(editable),
        "claim_xlsx": str(claim_xlsx),
        "final_pdf": str(pdf),
        "manifest": str(manifest_path),
        "page_count": manifest["page_count"],
        "reimbursement_total": built.reimbursement_total,
        "warnings": [],
    }
    (base / "生成结果.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result
