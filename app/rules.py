from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Collection


CENT = Decimal("0.01")
DEFAULT_ALLOWANCE_PER_PERSON_DAY = Decimal("180.00")
FINANCIAL_DIGITS = "零壹贰叁肆伍陆柒捌玖"
INTEGER_UNITS = ("", "拾", "佰", "仟")
GROUP_UNITS = ("", "万", "亿")


def _document_count(value: int, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field_name} must be an integer")
    if value < 0:
        raise ValueError(f"{field_name}不能为负数，请核对金额。")
    return value


def claim_receipt_count(
    *,
    transport_tickets: int,
    lodging_invoices: int,
    other_reimbursable_invoices: int = 0,
) -> int:
    """Count original reimbursable vouchers for internal material checks.

    Payment slips, paste sheets, travel applications and notices are supporting
    documents, so they are intentionally excluded here. The printed claim now
    leaves its 附单据数 field blank for manual completion.
    """
    return sum(
        (
            _document_count(transport_tickets, "transport_tickets"),
            _document_count(lodging_invoices, "lodging_invoices"),
            _document_count(
                other_reimbursable_invoices,
                "other_reimbursable_invoices",
            ),
        )
    )


def paste_sheet_attachment_count(*, laid_out_documents: int) -> int:
    """Count laid-out documents for internal checks, not printed form filling."""
    return _document_count(laid_out_documents, "laid_out_documents")


def uppercase_document_count(value: int) -> str:
    """Render a document count with Chinese financial uppercase numerals."""

    count = _document_count(value, "附件张数")
    if count == 0:
        return FINANCIAL_DIGITS[0]
    if count > 9999:
        raise ValueError("附件张数超过可填写范围，请核对上传材料。")
    return _uppercase_group(count)


def is_workday(
    value: date,
    *,
    holidays: Collection[date] = (),
    adjusted_workdays: Collection[date] = (),
) -> bool:
    """Return whether a date is a working day under an overridable China calendar."""
    if value in adjusted_workdays:
        return True
    if value in holidays:
        return False
    return value.weekday() < 5


def previous_workday(
    reference_date: date,
    *,
    lead_workdays: int = 1,
    holidays: Collection[date] = (),
    adjusted_workdays: Collection[date] = (),
) -> date:
    """Select a working date strictly before reference_date."""
    if lead_workdays < 1:
        raise ValueError("出差申请表填表日期至少应早于出发日期一个工作日。")

    candidate = reference_date
    remaining = lead_workdays
    while remaining:
        candidate -= timedelta(days=1)
        if is_workday(
            candidate,
            holidays=holidays,
            adjusted_workdays=adjusted_workdays,
        ):
            remaining -= 1
    return candidate


def money(value: Decimal | int | float | str) -> Decimal:
    """Normalize a monetary value to cents using conventional half-up rounding."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def nonnegative_money(value: object, label: str) -> Decimal:
    try:
        amount = money(value)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"{label}必须填写有效金额。") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"{label}须为大于或等于 0 的金额。")
    return amount


def application_estimated_cost(
    actual_reimbursement: Decimal | int | float | str,
    *,
    step_yuan: int = 500,
) -> Decimal:
    """Return the smallest step-sized integer budget strictly above actual spend."""
    if step_yuan <= 0:
        raise ValueError("预计费用的取整步长必须大于零。")
    actual = money(actual_reimbursement)
    if actual < 0:
        raise ValueError("实际报销金额不能为负数，请核对金额。")
    step = Decimal(step_yuan)
    quotient = (actual / step).to_integral_value(rounding=ROUND_HALF_UP)
    candidate = quotient * step
    if candidate <= actual:
        candidate += step
    return money(candidate)


def uppercase_cny_integer(value: Decimal | int | float | str) -> str:
    """Render a non-negative whole-yuan amount in Chinese financial uppercase."""
    amount = money(value)
    if amount < 0:
        raise ValueError("金额不能为负数，请核对金额。")
    if amount != amount.to_integral_value():
        raise ValueError("该金额必须填写为整元，请核对金额。")
    number = int(amount)
    if number == 0:
        return "零元"

    group_values: list[int] = []
    groups: list[str] = []
    while number:
        group_value = number % 10000
        group_values.append(group_value)
        groups.append(_uppercase_group(group_value))
        number //= 10000

    parts: list[str] = []
    pending_zero = False
    for index in range(len(groups) - 1, -1, -1):
        group = groups[index]
        if not group:
            pending_zero = bool(parts)
            continue
        if pending_zero or (parts and group_values[index] < 1000):
            if not parts[-1].endswith("零"):
                parts.append("零")
        parts.append(group.lstrip("零") + GROUP_UNITS[index])
        pending_zero = False
    return "".join(parts).rstrip("零") + "元"


def application_estimated_cost_uppercase(
    actual_reimbursement: Decimal | int | float | str,
    *,
    step_yuan: int = 500,
) -> str:
    return uppercase_cny_integer(
        application_estimated_cost(actual_reimbursement, step_yuan=step_yuan)
    )


def _uppercase_group(value: int) -> str:
    if not 0 <= value <= 9999:
        raise ValueError("金额分组超出表格可填写范围，请核对报销总额。")
    result: list[str] = []
    zero_pending = False
    for position in range(3, -1, -1):
        unit_value = 10**position
        digit = value // unit_value
        value %= unit_value
        if digit:
            if zero_pending:
                result.append("零")
                zero_pending = False
            result.append(FINANCIAL_DIGITS[digit] + INTEGER_UNITS[position])
        elif result and value:
            zero_pending = True
    return "".join(result)


def inclusive_trip_days(start_date: date, end_date: date) -> int:
    """Return natural calendar days, including both departure and return dates."""
    if end_date < start_date:
        raise ValueError("返程日期不能早于出发日期，请核对行程日期。")
    return (end_date - start_date).days + 1


def local_allowance_rate(vehicle: str) -> Decimal:
    if vehicle == "official":
        return Decimal("40.00")
    if vehicle == "none":
        return Decimal("80.00")
    raise ValueError("请选择市内出差是否请公车。")


def traveller_days(case: dict, start: date, end: date) -> dict[str, int]:
    """Count actual travel spans separately from the overall reporting period."""
    names = case.get("travellers", [])
    local = case.get("local_trip")
    if local and start != end:
        raise ValueError("市内出差仅限当天，请核对出差日期。")
    if not local and not case.get("special_trip"):
        return {}
    dates = {}
    for record in case.get("transport_records", []):
        if record.get("expense_type", "ticket") != "ticket":
            continue
        name = str(record.get("passenger_name", "")).strip()
        raw = record.get("travel_time") or record.get("travel_datetime")
        try:
            day = date.fromisoformat(str(raw)[:10])
        except ValueError:
            raise ValueError("请核对实际出行票据的出发日期。") from None
        if not start <= day <= end:
            if local:
                raise ValueError("市内出差的实际出行票据须与出差日期一致。")
            raise ValueError("特殊行程中的实际出行票据日期必须位于已确认的出差起止时间内。")
        dates.setdefault(name, []).append(day)
    if local:
        if any(name not in names for name in dates):
            raise ValueError("市内出差人员未包含全部乘车人，请核对姓名。")
        return {name: 1 for name in names}
    # A sole traveller can confirm a longer period with only one leg on file.
    if case.get("transport_kind") == "self_drive" or (len(names) == 1 and len(dates.get(names[0], [])) == 1):
        return {}
    if not dates or not set(dates).issubset(names):
        raise ValueError("请核对出差人和实际出行票据的乘客姓名。")
    return {name: inclusive_trip_days(min(days), max(days)) for name, days in dates.items()}


def allowance_amount(
    start_date: date,
    end_date: date,
    person_count: int,
    daily_rate: Decimal = DEFAULT_ALLOWANCE_PER_PERSON_DAY,
) -> Decimal:
    if person_count < 1:
        raise ValueError("出差人数至少应为 1 人，请核对出差人。")
    days = inclusive_trip_days(start_date, end_date)
    return money(money(daily_rate) * days * person_count)


def lodging_reimbursable_amount(
    actual_amount: Decimal | int | float | str,
    nightly_limit_per_person: Decimal | int | float | str,
    nights: int,
    person_count: int = 1,
) -> Decimal:
    """Cap lodging reimbursement at the ordinary-employee per-person limit."""
    if nights < 0:
        raise ValueError("住宿晚数不能为负数，请核对住宿信息。")
    if person_count < 1:
        raise ValueError("住宿人数至少应为 1 人，请核对出差人和住宿信息。")
    actual = money(actual_amount)
    limit = money(nightly_limit_per_person) * nights * person_count
    return money(min(actual, limit))


@dataclass(frozen=True)
class ClaimTotals:
    traffic: Decimal = Decimal("0.00")
    allowance: Decimal = Decimal("0.00")
    lodging: Decimal = Decimal("0.00")
    local_transport: Decimal = Decimal("0.00")
    other: Decimal = Decimal("0.00")

    @property
    def reimbursement_total(self) -> Decimal:
        return money(
            self.traffic
            + self.allowance
            + self.lodging
            + self.local_transport
            + self.other
        )

    @property
    def receipt_paste_total(self) -> Decimal:
        """The receipt-paste sheet total explicitly excludes the allowance."""
        return money(
            self.traffic + self.lodging + self.local_transport + self.other
        )


def build_claim_totals(
    *,
    traffic: Decimal | int | float | str = 0,
    allowance: Decimal | int | float | str = 0,
    lodging: Decimal | int | float | str = 0,
    local_transport: Decimal | int | float | str = 0,
    other: Decimal | int | float | str = 0,
    local_transport_enabled: bool = False,
) -> ClaimTotals:
    return ClaimTotals(
        traffic=money(traffic),
        allowance=money(allowance),
        lodging=money(lodging),
        local_transport=money(local_transport if local_transport_enabled else 0),
        other=money(other),
    )
