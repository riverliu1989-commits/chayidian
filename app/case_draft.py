from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from decimal import Decimal

from app.extraction import field_map
from app.lodging import derive_lodging_details
from app.locations import infer_city_from_text, resolve_city_with_evidence
from app.rules import money


def _city(place: str, supporting_cities: set[str] | None = None) -> tuple[str, str]:
    return resolve_city_with_evidence(place, supporting_cities)


def _destination_from_routes(routes: list[tuple[str, str]]) -> str:
    if routes and routes[0][0] == routes[-1][1]:
        return routes[0][1]
    # For an open or multi-stop trip suggest the final recorded arrival.
    return routes[-1][1] if routes else ""


def _raw_field_value(document: dict[str, object], field_name: str) -> str:
    for field in document.get("fields", []):
        if field.get("name") == field_name:
            return str(field.get("raw_value") or field.get("value") or "")
    return ""


def _add_other_expense(
    journeys: dict[tuple[str, str, str, str], dict[str, object]],
    label: str,
    amount: Decimal,
) -> None:
    if not amount:
        return
    for journey in journeys.values():
        for index in (1, 2):
            label_key = f"other_expense_{index}_label"
            amount_key = f"other_expense_{index}"
            current_label = str(journey.get(label_key, "")).strip()
            current_amount = money(journey.get(amount_key, 0))
            if current_label == label:
                journey[amount_key] = money(current_amount + amount)
                return
            if not current_label and current_amount == Decimal("0.00"):
                journey[label_key] = label
                journey[amount_key] = money(amount)
                return
    raise ValueError("差旅费报销单的其他费用栏已占满，无法继续填写改签费。")


def _route_closure_summary(
    travellers: list[str],
    traveller_routes: dict[str, list[tuple[datetime, str, str]]],
) -> dict[str, object]:
    details: list[dict[str, object]] = []
    for traveller in travellers:
        segments = sorted(traveller_routes.get(traveller, []), key=lambda item: item[0])
        connected = bool(segments) and all(
            segments[index][2] == segments[index + 1][1]
            for index in range(len(segments) - 1)
        )
        closed = bool(segments) and connected and segments[0][1] == segments[-1][2]
        details.append(
            {
                "traveller": traveller,
                "closed": closed,
                "segments": [
                    {
                        "travel_time": moment.isoformat(timespec="minutes"),
                        "departure": departure,
                        "arrival": arrival,
                    }
                    for moment, departure, arrival in segments
                ],
            }
        )
    return {
        "all_closed": bool(details) and all(bool(item["closed"]) for item in details),
        "travellers": details,
    }


def _supporting_location_cities(report: dict[str, object]) -> set[str]:
    """Gather only supplementary city evidence from non-transport materials."""

    cities: set[str] = set()
    for document in report.get("documents", []):
        if document.get("document_type") not in {"lodging_invoice", "card_receipt"}:
            continue
        values = field_map(document)
        text = " ".join(
            str(values.get(name, ""))
            for name in (
                "seller_name",
                "buyer_name",
                "remarks",
                "display_name",
                "merchant_description",
            )
        )
        city = infer_city_from_text(text)
        if city:
            cities.add(city)
    return cities


def _transport_document_datetime(document: dict[str, object]) -> datetime:
    values = field_map(document)
    try:
        if document.get("document_type") == "air_ticket":
            return datetime.fromisoformat(str(values["travel_datetime"]))
        return datetime.fromisoformat(
            f"{values['travel_date']}T{values['travel_time']}"
        )
    except (KeyError, ValueError):
        return datetime.max


def apply_extraction_to_case(
    case: dict[str, object], report: dict[str, object]
) -> dict[str, object]:
    """Prefill a case from extracted fields without inventing missing business data.

    Extracted values remain linked to the report. The caller must retain the
    report and block final generation until its critical fields are confirmed.
    """
    updated = deepcopy(case)
    manual_trip_fields = {
        str(value) for value in updated.get("manual_trip_fields", [])
    }
    # Rebuild extraction-owned values even when new data is zero or incomplete.
    # User-owned itinerary values and explicit lodging parameters remain intact.
    for key in ("transport_records", "journeys", "payment_records", "route_closure", "location_resolutions"):
        updated.pop(key, None)
    if updated.get("local_trip"):
        manual_trip_fields.add("travellers")
        updated["transport_kind"] = "local"
    if updated.get("transport_kind") not in {"self_drive", "local"}:
        for key in ("travellers", "start_date", "end_date", "destination"):
            if key not in manual_trip_fields:
                updated.pop(key, None)
    else:
        if updated.get("self_drive_dates_source") == "lodging_invoices":
            for key in ("start_date", "end_date"):
                if key not in manual_trip_fields:
                    updated.pop(key, None)
        if updated.get("self_drive_destination_source") == "documents" and "destination" not in manual_trip_fields:
            updated.pop("destination", None)
    if report.get("source_files"):
        updated["source_files"] = deepcopy(report["source_files"])
    transport_documents = [
        document
        for document in report.get("documents", [])
        if document.get("document_type")
        in {"air_ticket", "train_ticket", "train_ticket_image"}
        and document.get("fields")
    ]
    transport_documents.sort(
        key=lambda document: (
            _transport_document_datetime(document),
            str(field_map(document).get("passenger_name", "")),
            str(document.get("source_id", "")),
        )
    )
    has_air = any(
        document.get("document_type") == "air_ticket"
        for document in transport_documents
    )
    has_train = any(
        document.get("document_type") in {"train_ticket", "train_ticket_image"}
        for document in transport_documents
    )
    if has_air and has_train:
        updated["transport_kind"] = "mixed"
    elif has_air:
        updated["transport_kind"] = "plane"
    elif has_train:
        updated["transport_kind"] = "train"

    supporting_cities = _supporting_location_cities(report)

    records: list[dict[str, object]] = []
    journeys: dict[tuple[str, str, str, str], dict[str, object]] = {}
    travellers: list[str] = []
    datetimes: list[datetime] = []
    routes: list[tuple[str, str]] = []
    resolutions: list[dict[str, str]] = []
    traveller_routes: dict[str, list[tuple[datetime, str, str]]] = {}
    detected_special_events: set[str] = set()
    reschedule_fee_total = Decimal("0.00")

    for sequence, document in enumerate(transport_documents, 1):
        if document.get("document_type") == "air_ticket":
            values = field_map(document)
            required = (
                "passenger_name",
                "ticket_number",
                "origin",
                "destination",
                "flight_number",
                "travel_datetime",
                "ticket_total",
                "insurance_fee",
            )
            if any(not values.get(name) for name in required):
                continue
            travel_time = datetime.fromisoformat(str(values["travel_datetime"]))
            record = {
                "sequence": sequence,
                "transport_type": "plane",
                "source_id": document["source_id"],
                "source_name": document["original_name"],
                **{name: values[name] for name in required},
            }
            records.append(record)
            name = str(values["passenger_name"])
            if name not in travellers:
                travellers.append(name)
            datetimes.append(travel_time)
            origin = _raw_field_value(document, "origin")
            destination = _raw_field_value(document, "destination")
            origin_city, origin_method = _city(origin, supporting_cities)
            destination_city, destination_method = _city(destination, supporting_cities)
            routes.append((origin_city, destination_city))
            traveller_routes.setdefault(name, []).append(
                (travel_time, origin_city, destination_city)
            )
            resolutions.extend(
                (
                    {"raw": origin, "city": origin_city, "method": origin_method},
                    {"raw": destination, "city": destination_city, "method": destination_method},
                )
            )
            key = (travel_time.date().isoformat(), origin_city, destination_city, "飞机")
            journey = journeys.setdefault(
                key,
                {
                    "departure_month": travel_time.month,
                    "departure_day": travel_time.day,
                    "departure_place": origin_city,
                    "arrival_month": travel_time.month,
                    "arrival_day": travel_time.day,
                    "arrival_place": destination_city,
                    "person_count": 0,
                    "vehicle": "飞机",
                    "traffic_amount": Decimal("0.00"),
                    "other_expense_1_label": "保险",
                    "other_expense_1": Decimal("0.00"),
                },
            )
            journey["person_count"] = int(journey["person_count"]) + 1
            journey.setdefault("passenger_names", []).append(name.strip())
            journey["traffic_amount"] = money(journey["traffic_amount"]) + money(
                values["ticket_total"]
            )
            journey["other_expense_1"] = money(journey["other_expense_1"]) + money(
                values["insurance_fee"]
            )
        else:
            values = field_map(document)
            required = (
                "passenger_name",
                "travel_date",
                "travel_time",
                "departure_station",
                "arrival_station",
                "train_number",
                "amount",
            )
            if any(not values.get(name) for name in required):
                continue
            travel_time = datetime.fromisoformat(
                f"{values['travel_date']}T{values['travel_time']}"
            )
            record = {
                "sequence": sequence,
                "transport_type": "train",
                "source_id": document["source_id"],
                "path": document["source_path"],
                "passenger_name": values["passenger_name"],
                "travel_time": travel_time.isoformat(timespec="seconds"),
                "departure_station": _raw_field_value(document, "departure_station"),
                "arrival_station": _raw_field_value(document, "arrival_station"),
                "train_number": values["train_number"],
                "seat_class": values.get("seat_class", ""),
                "amount": f"{money(values['amount']):.2f}",
                "expense_type": str(values.get("expense_type", "ticket")),
            }
            records.append(record)
            name = str(values["passenger_name"])
            if name not in travellers:
                travellers.append(name)
            expense_type = str(values.get("expense_type", "ticket"))
            if expense_type == "reschedule_fee":
                detected_special_events.add("reschedule")
                reschedule_fee_total = money(
                    reschedule_fee_total + money(values["amount"])
                )
                continue
            if expense_type == "refund_fee":
                detected_special_events.add("refund")
                continue
            datetimes.append(travel_time)
            departure = _raw_field_value(document, "departure_station")
            arrival = _raw_field_value(document, "arrival_station")
            departure_city, departure_method = _city(departure, supporting_cities)
            arrival_city, arrival_method = _city(arrival, supporting_cities)
            routes.append((departure_city, arrival_city))
            traveller_routes.setdefault(name, []).append(
                (travel_time, departure_city, arrival_city)
            )
            resolutions.extend(
                (
                    {"raw": departure, "city": departure_city, "method": departure_method},
                    {"raw": arrival, "city": arrival_city, "method": arrival_method},
                )
            )
            key = (travel_time.date().isoformat(), departure_city, arrival_city, "火车")
            journey = journeys.setdefault(
                key,
                {
                    "departure_month": travel_time.month,
                    "departure_day": travel_time.day,
                    "departure_place": departure_city,
                    "arrival_month": travel_time.month,
                    "arrival_day": travel_time.day,
                    "arrival_place": arrival_city,
                    "person_count": 0,
                    "vehicle": "火车",
                    "traffic_amount": Decimal("0.00"),
                },
            )
            journey["person_count"] = int(journey["person_count"]) + 1
            journey.setdefault("passenger_names", []).append(name.strip())
            journey["traffic_amount"] = money(journey["traffic_amount"]) + money(
                values["amount"]
            )

    if records:
        updated["transport_records"] = records
        if "travellers" not in manual_trip_fields:
            updated["travellers"] = travellers
    if journeys:
        _add_other_expense(journeys, "改签费", reschedule_fee_total)
        updated["journeys"] = [_json_money(journey) for journey in journeys.values()]
        if "start_date" not in manual_trip_fields:
            updated["start_date"] = min(datetimes).date().isoformat()
        if "end_date" not in manual_trip_fields:
            updated["end_date"] = max(datetimes).date().isoformat()
        if "destination" not in manual_trip_fields:
            updated["destination"] = _destination_from_routes(routes)
        updated["location_resolutions"] = resolutions

    route_travellers = [name for name in travellers if traveller_routes.get(name)]
    if route_travellers and not updated.get("local_trip"):
        closure = _route_closure_summary(route_travellers, traveller_routes)
        updated["route_closure"] = closure
        if not bool(closure["all_closed"]):
            detected_special_events.add("itinerary_adjustment")
    else:
        updated.pop("route_closure", None)
    ordered_events = [
        event
        for event in ("refund", "reschedule", "itinerary_adjustment")
        if event in detected_special_events
    ]
    updated["detected_special_events"] = ordered_events
    if not updated.get("special_events_manual_override"):
        updated["special_events"] = ordered_events
    if not updated.get("special_trip_manual_override"):
        updated["special_trip"] = bool(ordered_events)
        updated["special_trip_source"] = "automatic" if ordered_events else ""

    lodging_documents = [
        document
        for document in report.get("documents", [])
        if document.get("document_type") == "lodging_invoice"
    ]
    lodging_amount = sum(
        (
            money(field_map(document).get("total_amount") or 0)
            for document in lodging_documents
        ),
        Decimal("0.00"),
    )
    updated.setdefault("attachments", {})["lodging_invoices"] = len(lodging_documents)
    lodging = updated.setdefault("lodging", {})
    lodging["actual_amount"] = f"{money(lodging_amount):.2f}"
    if (
        lodging_documents
        and updated.get("transport_kind") == "self_drive"
        and updated.get("self_drive_dates_source") != "user"
    ):
        invoice_dates: list[datetime] = []
        for document in lodging_documents:
            invoice_date = field_map(document).get("invoice_date")
            if not invoice_date:
                continue
            try:
                invoice_dates.append(datetime.fromisoformat(str(invoice_date)))
            except ValueError:
                continue
        if invoice_dates:
            updated["start_date"] = min(invoice_dates).date().isoformat()
            updated["end_date"] = max(invoice_dates).date().isoformat()
            updated["self_drive_dates_source"] = "lodging_invoices"

    payment_records: list[dict[str, object]] = []
    for document in report.get("documents", []):
        if document.get("document_type") != "card_receipt":
            continue
        values = field_map(document)
        required = ("transaction_time", "amount", "category", "display_name")
        if any(not values.get(name) for name in required):
            continue
        payment_records.append(
            {
                "source_id": document["source_id"],
                "sha256": document["source_sha256"],
                "transaction_time": values["transaction_time"],
                "amount": f"{money(values['amount']):.2f}",
                "category": values["category"],
                "display_name": values["display_name"],
            }
        )
    updated["payment_records"] = payment_records

    if (
        updated.get("transport_kind") == "self_drive"
        and updated.get("self_drive_destination_source") != "user"
    ):
        inferred: list[str] = []
        for document in lodging_documents:
            values = field_map(document)
            city = infer_city_from_text(
                " ".join(
                    str(values.get(name, ""))
                    for name in ("seller_name", "buyer_name", "remarks")
                )
            )
            if city and city not in inferred:
                inferred.append(city)
        if not inferred:
            for document in report.get("documents", []):
                if document.get("document_type") != "card_receipt":
                    continue
                values = field_map(document)
                city = infer_city_from_text(
                    f"{values.get('display_name', '')} {values.get('merchant_description', '')}"
                )
                if city and city not in inferred:
                    inferred.append(city)
        if inferred:
            updated["destination"] = inferred[0]
            updated["self_drive_destination_source"] = "documents"

    updated["lodging"] = derive_lodging_details(updated)

    updated["extraction_report"] = report
    return updated


def _json_money(journey: dict[str, object]) -> dict[str, object]:
    result = dict(journey)
    for key in ("traffic_amount", "other_expense_1", "other_expense_2"):
        if key in result:
            result[key] = f"{money(result[key]):.2f}"
    return result
