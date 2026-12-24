from __future__ import annotations

import json
from copy import deepcopy
from datetime import date
from decimal import Decimal
from itertools import combinations
from pathlib import Path

from app.lodging import derive_lodging_details
from app.extraction import blocking_extraction_issues
from app.rules import (
    local_allowance_rate,
    traveller_days,
    claim_receipt_count,
    money,
    nonnegative_money,
)


SCHEMA_VERSION = 1
SUPPORTED_TRANSPORT_KINDS = {"plane", "train", "mixed", "self_drive", "local"}
SPECIAL_EVENT_LABELS = {
    "refund": "退票",
    "reschedule": "改签",
    "itinerary_adjustment": "行程调整",
}


def _required_date(case: dict[str, object], key: str, label: str) -> date:
    value = str(case.get(key, "")).strip()
    if not value:
        raise ValueError(f"缺少{label}，请返回“核对信息”补充后再试。")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{label}格式不正确，请按“年-月-日”格式填写，例如 2026-07-22。") from None


def _required_text(case: dict[str, object], key: str, label: str) -> str:
    value = str(case.get(key, "")).strip()
    if not value:
        raise ValueError(f"缺少{label}，请返回“核对信息”补充后再试。")
    return value


def _sum_money(items: list[dict[str, object]], field: str) -> Decimal:
    return money(sum((money(item.get(field, 0)) for item in items), Decimal("0.00")))


def _format_chinese_date(value: date) -> str:
    return f"{value.year} 年 {value.month} 月 {value.day} 日"


def _format_travel_period(start: date, end: date) -> str:
    return f"{_format_chinese_date(start)}—{_format_chinese_date(end)}"


def _traveller_text(case: dict[str, object]) -> str:
    travellers = case.get("travellers")
    if not isinstance(travellers, list) or not travellers:
        raise ValueError("尚未识别到出差人，请返回核对信息并补充出差人。")
    names = [str(item).strip() for item in travellers]
    if any(not name for name in names):
        raise ValueError("出差人姓名不能为空，请返回核对信息进行修改。")
    if len(set(names)) != len(names):
        raise ValueError("出差人姓名存在重复，请返回核对信息进行修改。")
    return " ".join(names)


def _validate_case(case: dict[str, object]) -> tuple[date, date]:
    if int(case.get("schema_version", 0)) != SCHEMA_VERSION:
        raise ValueError(f"当前报销数据版本不正确，需要使用第 {SCHEMA_VERSION} 版数据，请重新读取材料。")
    if not str(case.get("case_id", "")).strip():
        raise ValueError("本次报销缺少案例编号，请新建一次报销后重新上传材料。")
    source_files = case.get("source_files", [])
    extraction_report = case.get("extraction_report")
    if source_files and not isinstance(extraction_report, dict):
        raise ValueError("已归档材料尚未生成识别报告")
    if isinstance(extraction_report, dict):
        report_case_id = extraction_report.get("case_id")
        if report_case_id is not None and str(report_case_id) != str(case["case_id"]):
            raise ValueError("识别报告属于其他案例")
        source_id_list = [str(item.get("id", "")) for item in source_files]
        source_ids = set(source_id_list)
        report_documents = list(extraction_report.get("documents", []))
        report_id_list = [str(item.get("source_id", "")) for item in report_documents]
        report_ids = set(report_id_list)
        if "" in source_ids or len(source_ids) != len(source_id_list):
            raise ValueError("源文件清单包含空编号或重复编号")
        if "" in report_ids or len(report_ids) != len(report_id_list):
            raise ValueError("识别报告包含空来源编号或重复来源编号")
        if source_ids != report_ids:
            raise ValueError("识别报告与当前源文件清单不一致，请重新识别")
        source_hashes = {
            str(item.get("id")): str(item.get("sha256")) for item in source_files
        }
        for document in report_documents:
            source_id = str(document.get("source_id"))
            if str(document.get("source_sha256")) != source_hashes.get(source_id):
                raise ValueError(f"识别来源校验失败：{source_id} 的文件哈希不一致")
        extraction_issues = blocking_extraction_issues(extraction_report)
        if extraction_issues:
            raise ValueError(
                "票据识别确认尚未完成：\n" + "\n".join(extraction_issues)
            )
    _traveller_text(case)
    transport_kind = str(case.get("transport_kind", ""))
    if transport_kind not in SUPPORTED_TRANSPORT_KINDS:
        raise ValueError("尚未确定本次交通方式，请返回“上传材料”上传交通票据或选择驾车出行、市内出差。")
    start = _required_date(case, "start_date", "出发日期")
    end = _required_date(case, "end_date", "返回日期")
    if end < start:
        raise ValueError("返程日期不能早于出发日期，请返回核对行程日期。")
    if transport_kind == "local" and (not case.get("local_trip") or case.get("transport_records")):
        raise ValueError("请重新核对市内出差和交通票据。")
    journeys = case.get("journeys")
    if transport_kind not in {"self_drive", "local"} and (
        not isinstance(journeys, list) or not journeys
    ):
        raise ValueError("尚未形成有效行程，请返回核对交通票据中的日期和地点。")
    transport = case.get("transport_records")
    if transport_kind not in {"self_drive", "local"} and (
        not isinstance(transport, list) or not transport
    ):
        raise ValueError("尚未识别到交通票据，请确认已经上传并核对火车票或飞机票。")
    receipts = case.get("payment_records", [])
    if not isinstance(receipts, list):
        raise ValueError("支付记录格式不正确。")
    if case.get("special_trip"):
        events = case.get("special_events", [])
        if not isinstance(events, list) or not events:
            raise ValueError("已选择特殊行程，请至少勾选退票、改签或行程调整中的一项。")
        unsupported = [event for event in events if event not in SPECIAL_EVENT_LABELS]
        if unsupported:
            raise ValueError("特殊行程事项不正确，请返回核对信息重新选择。")
        if not case.get("special_dates_confirmed"):
            raise ValueError("特殊行程需要核对并确认本次出差起止时间。")
        special_reason = _required_text(case, "special_reason", "特殊情况原因")
        if len(special_reason) > 500:
            raise ValueError("特殊情况原因不能超过 500 字，请精简后再试。")
    return start, end


def _split_allowance(journeys: list, counts: dict[str, int], rate: Decimal) -> None:
    """Use existing rows only when each traveller can be counted exactly once."""
    if len(journeys) > 6:  # The exporter rejects trips exceeding the form capacity.
        return
    candidates = []
    for index, journey in enumerate(journeys):
        names = set(journey.get("passenger_names", []))
        if not names or len(names) != int(journey["person_count"]) or not names <= counts.keys():
            continue
        days = {counts[name] for name in names}
        if len(days) == 1:
            candidates.append((index, names, days.pop()))

    # At most six detail rows. Prefer the fewest rows that cover everyone.
    for size in range(1, len(candidates) + 1):
        for group in combinations(candidates, size):
            if sum(len(names) for _, names, _ in group) != len(counts):
                continue
            if set().union(*(names for _, names, _ in group)) != counts.keys():
                continue
            for journey in journeys:
                journey["allowance_days"] = 0
                journey["allowance_amount"] = "0.00"
            for index, names, days in group:
                journeys[index]["allowance_days"] = days
                journeys[index]["allowance_amount"] = f"{money(days * len(names) * rate):.2f}"
            return


def _claim_input(
    case: dict[str, object],
    *,
    start: date,
    end: date,
    traveller: str,
) -> dict[str, object]:
    reimbursement_date = _required_date(case, "reimbursement_date", "报销日期")
    attachments = case.get("attachments", {})
    lodging = derive_lodging_details(case)
    has_lodging_invoice = bool(attachments.get("lodging_invoices", 0)) or any(
        record.get("category") in {"lodging_invoice", "paper_lodging_invoice"}
        for record in case.get("source_files", [])
    ) or any(
        document.get("document_type") == "lodging_invoice"
        for document in (case.get("extraction_report") or {}).get("documents", [])
    )
    if not str(lodging.get("actual_amount", "")).strip():
        if has_lodging_invoice:
            raise ValueError("住宿发票缺少金额，请返回“核对信息”修改住宿发票。")
        lodging["actual_amount"] = "0.00"
    actual = nonnegative_money(lodging["actual_amount"], "住宿票面金额")
    requested = str(case.get("lodging_reimbursement", "")).strip()
    lodging_amount = nonnegative_money(requested, "拟报住宿费") if requested else actual
    if lodging_amount > actual:
        raise ValueError("拟报住宿费不能超过住宿发票金额。")
    lodging["reimbursable_amount"] = f"{lodging_amount:.2f}"
    lodging["line_item_index"] = 0
    journeys = deepcopy(case.get("journeys", []))
    if case.get("transport_kind") in {"self_drive", "local"} and not journeys:
        destination = _required_text(case, "destination", "目的地")
        travellers = [
            str(value).strip()
            for value in case.get("travellers", [])
            if str(value).strip()
        ]
        journeys = [
            {
                "departure_month": start.month,
                "departure_day": start.day,
                "departure_place": _required_text(case, "departure_city", "出发地"),
                "arrival_month": end.month,
                "arrival_day": end.day,
                "arrival_place": destination,
                "person_count": max(len(travellers), 1),
                "vehicle": ("公车" if case.get("local_vehicle") == "official" else "市内") if case.get("local_trip") else "驾车",
                "traffic_amount": "0.00",
            }
        ]
    by_person = traveller_days(case, start, end)
    trip_days = (end - start).days + 1
    people = max(int(journey["person_count"]) for journey in journeys)
    person_days = sum(by_person.values()) if by_person else people * trip_days
    standard = nonnegative_money(case.get("allowance_standard") or 0, "每日补助")
    if case.get("local_trip") and not case.get("allowance_adjusted"):
        standard = local_allowance_rate(case.get("local_vehicle", "none"))
    override = str(case.get("allowance_total", "")).strip()
    if override and str(case.get("allowance_standard", "")).strip():
        raise ValueError("每日每人补助与补助总额仅可填写一项。")
    allowance = (
        nonnegative_money(override, "补助总额")
        if override else money(person_days * standard)
    )
    split_days = bool(by_person) and (len(set(by_person.values())) > 1 or len(by_person) != int(journeys[0]["person_count"]))
    days = 0 if split_days else next(iter(by_person.values()), trip_days)
    for index, journey in enumerate(journeys):
        journey["allowance_days"] = days if index == 0 and not override and standard else 0
        journey["allowance_amount"] = f"{allowance:.2f}" if index == 0 else "0.00"
        journey["lodging_amount"] = f"{lodging_amount:.2f}" if index == 0 else 0
        journey.setdefault("other_expense_1", 0)
    if split_days and not override and standard:
        _split_allowance(journeys, by_person, standard)
    return {
        "case_id": case["case_id"],
        "department": str(case.get("department", "")).strip(),
        "reimbursement_year": reimbursement_date.year,
        "reimbursement_month": reimbursement_date.month,
        "reimbursement_day": reimbursement_date.day,
        "traveller": traveller,
        "reason": _required_text(case, "reason", "出差事由"),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "attachments": {
            "transport_tickets": len(case.get("transport_records", [])),
            "lodging_invoices": int(attachments.get("lodging_invoices", 0)),
            "other_reimbursable_invoices": int(
                attachments.get("other_reimbursable_invoices", 0)
            ),
            "card_payment_receipts": len(case.get("payment_records", [])),
        },
        "allowance_standard": f"{(Decimal(0) if override else standard):.2f}",
        "allowance_days_by_person": by_person,
        "local_trip": bool(case.get("local_trip")),
        "local_vehicle": case.get("local_vehicle", "none") if case.get("local_trip") else "",
        "special_trip": bool(case.get("special_trip")),
        "cash_advance": case.get("cash_advance", 0),
        "lodging": lodging,
        "line_items": journeys,
    }


def _transport_input(case: dict[str, object]) -> tuple[str, dict[str, object]]:
    records = deepcopy(case.get("transport_records", []))
    fare_records = [
        record
        for record in records
        if str(record.get("expense_type", "ticket")) == "ticket"
    ]
    reschedule_fee_total = _sum_money(
        [
            record
            for record in records
            if str(record.get("expense_type", "ticket")) == "reschedule_fee"
        ],
        "amount",
    )
    if case["transport_kind"] == "train":
        return "train_tickets", {
            "case_id": case["case_id"],
            "tickets": records,
            "ticket_total": f"{_sum_money(fare_records, 'amount'):.2f}",
            "reschedule_fee_total": f"{reschedule_fee_total:.2f}",
        }
    if case["transport_kind"] in {"self_drive", "local"}:
        return case["transport_kind"], {
            "case_id": case["case_id"],
            "ticket_count": 0,
            "ticket_total": "0.00",
            "insurance_total": "0.00",
            "tickets": [],
        }
    ticket_total = money(
        sum(
            (
                money(
                    record.get(
                        "ticket_total",
                        record.get("amount", 0),
                    )
                )
                for record in fare_records
            ),
            Decimal("0.00"),
        )
    )
    insurance_total = _sum_money(records, "insurance_fee")
    return ("mixed_transport" if case["transport_kind"] == "mixed" else "plane_manifest"), {
        "case_id": case["case_id"],
        "ticket_count": len(records),
        "ticket_total": f"{ticket_total:.2f}",
        "insurance_total": f"{insurance_total:.2f}",
        "reschedule_fee_total": f"{reschedule_fee_total:.2f}",
        "tickets": records,
    }


def compile_case(case: dict[str, object]) -> dict[str, object]:
    """Compile one user-owned case file into every existing generator input.

    The unified case is the only editable business-data source. All counts,
    totals, application dates and compatibility files are derived here.
    """
    start, end = _validate_case(case)
    traveller = _traveller_text(case)
    claim = _claim_input(case, start=start, end=end, traveller=traveller)
    transport_kind, transport = _transport_input(case)

    receipts = deepcopy(case.get("payment_records", []))
    payment_total = _sum_money(receipts, "amount")
    card_receipts = {
        "case_id": case["case_id"],
        "expected_receipt_total": f"{payment_total:.2f}",
        "records": receipts,
    }

    traffic = _sum_money(claim["line_items"], "traffic_amount")
    other = money(
        sum(
            (
                money(item.get("other_expense_1", 0))
                + money(item.get("other_expense_2", 0))
                for item in claim["line_items"]
            ),
            Decimal("0.00"),
        )
    )
    source_traffic = money(transport.get("ticket_total", 0))
    if transport_kind == "train_tickets":
        source_traffic = _sum_money(
            [
                record
                for record in transport["tickets"]
                if str(record.get("expense_type", "ticket")) == "ticket"
            ],
            "amount",
        )
    source_other = money(
        money(transport.get("insurance_total", 0))
        + money(transport.get("reschedule_fee_total", 0))
    )
    if source_traffic != traffic:
        raise ValueError(
            "行程中的交通费合计与交通票据合计不一致："
            f"{traffic:.2f} 元与 {source_traffic:.2f} 元，请检查是否漏传或重复上传交通票据。"
        )
    if source_other != other:
        raise ValueError(
            "行程中的其他费用合计与交通票据附加费用不一致："
            f"{other:.2f} 元与 {source_other:.2f} 元，请返回核对相关票据。"
        )
    lodging = claim["lodging"]
    lodging_reimbursable = money(lodging["reimbursable_amount"])
    allowance = _sum_money(claim["line_items"], "allowance_amount")
    reimbursable_expense_total = money(traffic + lodging_reimbursable + other)
    documented_expense_total = money(traffic + money(lodging["actual_amount"]) + other)
    reimbursement_total = money(reimbursable_expense_total + allowance)
    reconciliation_warnings = deepcopy(case.get("warnings", []))
    if money(lodging["actual_amount"]) != lodging_reimbursable:
        reconciliation_warnings.append(
            "住宿发票实际金额 "
            f"{money(lodging['actual_amount']):.2f} 元，确认拟报销 "
            f"{lodging_reimbursable:.2f} 元，超出部分不计入报销。"
        )
    if receipts and payment_total != documented_expense_total:
        difference = abs(money(payment_total - documented_expense_total))
        reconciliation_warnings.append(
            f"支付记录合计 {payment_total:.2f} 元，票据支出 {documented_expense_total:.2f} 元，"
            f"相差 {difference:.2f} 元。请核对是否有退款、合并付款或遗漏。"
        )

    package_settings = case.get("package", {})
    package = {
        "package_id": case["case_id"],
        "package_name": package_settings.get(
            "name", f"{case['case_id']}完整报销材料包"
        ),
        "amounts": {
            "traffic": float(traffic),
            "lodging": float(lodging_reimbursable),
            "local_transport": 0.0,
            "other": float(other),
            "payment_proof_total": float(payment_total),
            "payment_record_count": len(receipts),
            "documented_expense_total": float(documented_expense_total),
            "reimbursable_expense_total": float(reimbursable_expense_total),
            "allowance": float(allowance),
            "reimbursement_total": float(reimbursement_total),
        },
        "materials": deepcopy(package_settings.get("materials", [])),
        "warnings": list(dict.fromkeys(str(item) for item in reconciliation_warnings)),
    }
    claim_count = claim_receipt_count(
        transport_tickets=len(case.get("transport_records", [])),
        lodging_invoices=int(claim["attachments"]["lodging_invoices"]),
        other_reimbursable_invoices=int(
            claim["attachments"]["other_reimbursable_invoices"]
        ),
    )
    return {
        "case_id": case["case_id"],
        "claim": claim,
        "transport_kind": transport_kind,
        "transport": transport,
        "card_receipts": card_receipts,
        "package": package,
        "provenance": deepcopy(case.get("extraction_report", {})),
        "derived": {
            "claim_receipt_count": claim_count,
            "paste_sheet_attachment_count": len(receipts),
            "payment_proof_total": f"{payment_total:.2f}",
            "documented_expense_total": f"{documented_expense_total:.2f}",
            "reimbursable_expense_total": f"{reimbursable_expense_total:.2f}",
            "payment_difference_from_documents": f"{money(payment_total - documented_expense_total):.2f}" if receipts else "",
            "reimbursement_total": f"{reimbursement_total:.2f}",
            "allowance": f"{allowance:.2f}",
        },
    }


def write_compiled_case(compiled: dict[str, object], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    names = {
        "claim": "claim.json",
        "transport": "transport.json",
        "card_receipts": "card_receipts.json",
        "package": "package.json",
        "provenance": "provenance.json",
    }
    paths: dict[str, Path] = {}
    for key, filename in names.items():
        path = output_dir / filename
        path.write_text(
            json.dumps(compiled[key], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        paths[key] = path
    audit_config = {
        "claim": str(paths["claim"]),
        "transport": str(paths["transport"]),
        "transport_kind": compiled["transport_kind"],
        "card_receipts": str(paths["card_receipts"]),
        "package": str(paths["package"]),
    }
    audit_path = output_dir / "audit_config.json"
    audit_path.write_text(
        json.dumps(audit_config, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    paths["audit_config"] = audit_path
    manifest_path = output_dir / "compiled_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "case_id": compiled["case_id"],
                "transport_kind": compiled["transport_kind"],
                "derived": compiled["derived"],
                "files": {key: str(path) for key, path in paths.items()},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    paths["manifest"] = manifest_path
    return paths
