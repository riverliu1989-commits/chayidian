from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path


DEFAULT_DATA_PATH = Path(__file__).with_name("data") / "lodging_limits.json"


def load_lodging_records(path: Path = DEFAULT_DATA_PATH) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload["records"]


def normalize_province_or_region(value: str) -> str:
    """Return the lodging-table form of a province-level place name."""

    normalized = str(value or "").strip().replace(" ", "")
    for suffix in (
        "壮族自治区", "回族自治区", "维吾尔自治区", "特别行政区", "自治区", "省", "市",
    ):
        if normalized.endswith(suffix):
            normalized = normalized[: -len(suffix)]
            break
    return normalized


def normalize_city(value: str) -> str:
    """Remove harmless administrative suffixes without changing the place."""

    normalized = str(value or "").strip().replace(" ", "")
    # “郑州、福州、常州”等城市名称本身以“州”结尾，不能把“州”当作
    # 通用行政后缀删除；自治州仍由更具体的“自治州”后缀处理。
    for suffix in ("自治州", "地区", "市", "盟"):
        if normalized.endswith(suffix):
            normalized = normalized[: -len(suffix)]
            break
    return normalized


def _area_matches(area_text: str, city: str) -> bool:
    if not area_text:
        return False
    if area_text in {"全市", "全省"}:
        return True
    wanted = normalize_city(city)
    areas = [normalize_city(item) for item in area_text.replace("、", "，").split("，")]
    return bool(wanted) and wanted in areas


def infer_province_or_region(city: str, records: list[dict] | None = None) -> str:
    """Infer a province from an explicitly listed city in the limit table."""

    records = records or load_lodging_records()
    wanted = normalize_city(city)
    matches = {
        normalize_province_or_region(record["province_or_region"])
        for record in records
        if record.get("regular_area") not in {"全市", "全省", "其他地区"}
        and _area_matches(str(record.get("regular_area", "")), wanted)
    }
    if len(matches) == 1:
        return matches.pop()
    # Municipalities and separately listed cities use a province-level row
    # whose name is the same as the destination.
    province_rows = {
        normalize_province_or_region(record["province_or_region"])
        for record in records
    }
    return wanted if wanted in province_rows else ""


def derive_lodging_details(
    case: dict[str, object], records: list[dict] | None = None
) -> dict[str, object]:
    """Derive routine lodging inputs from the confirmed itinerary.

    These values are calculation inputs, not information a normal user should
    have to enter again. Existing explicit values remain authoritative.
    """

    lodging = dict(case.get("lodging", {}))
    itinerary_owned = lodging.get("location_source") == "itinerary"
    had_explicit_location = bool(lodging.get("city") or lodging.get("province_or_region"))
    city = normalize_city(
        str(case.get("destination", "") if itinerary_owned else lodging.get("city") or case.get("destination", ""))
    )
    province = normalize_province_or_region(
        "" if itinerary_owned else str(lodging.get("province_or_region", ""))
    )
    if city:
        lodging["city"] = city
    if province:
        lodging["province_or_region"] = province
    if not lodging.get("location_source") and not had_explicit_location and city and province:
        lodging["location_source"] = "itinerary"

    if case.get("start_date") and case.get("end_date"):
        try:
            start = date.fromisoformat(str(case["start_date"]))
            end = date.fromisoformat(str(case["end_date"]))
            nights_source = str(lodging.get("nights_source", ""))
            if not lodging.get("nights") or nights_source == "itinerary":
                lodging["nights"] = max((end - start).days, 1)
                lodging["nights_source"] = "itinerary"
        except ValueError:
            pass
    if case.get("local_trip") and not case.get("attachments", {}).get("lodging_invoices") and not Decimal(str(lodging.get("actual_amount") or 0)):
        lodging["nights"] = 0
    if not lodging.get("person_count") or lodging.get("person_count_source") == "travellers":
        travellers = [value for value in case.get("travellers", []) if str(value).strip()]
        lodging["person_count"] = max(len(travellers), 1)
        lodging["person_count_source"] = "travellers"
    lodging.setdefault("line_item_index", 0)
    return lodging


def ordinary_regular_limit(
    province_or_region: str,
    city: str,
    records: list[dict] | None = None,
) -> Decimal:
    records = records or load_lodging_records()
    province_or_region = normalize_province_or_region(province_or_region)
    city = normalize_city(city)
    candidates = [
        record
        for record in records
        if normalize_province_or_region(record["province_or_region"]) == province_or_region
        and record["ordinary_employee_limit"] is not None
    ]
    for record in candidates:
        if _area_matches(record["regular_area"], city):
            return Decimal(record["ordinary_employee_limit"])
    for record in candidates:
        if record["regular_area"] == "其他地区":
            return Decimal(record["ordinary_employee_limit"])
    raise LookupError(
        f"暂未找到{province_or_region}{city}的普通职工住宿限额，请核对目的地或联系财务确认标准。"
    )
