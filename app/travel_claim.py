from __future__ import annotations

import hashlib
import json
import re
import zipfile
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

from app.rules import (
    build_claim_totals,
    claim_receipt_count,
    inclusive_trip_days,
    money,
    nonnegative_money,
)


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS = {"m": MAIN_NS}
ET.register_namespace("", MAIN_NS)
ET.register_namespace(
    "r",
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
)
ET.register_namespace(
    "x14ac",
    "http://schemas.microsoft.com/office/spreadsheetml/2009/9/ac",
)
ET.register_namespace(
    "mc",
    "http://schemas.openxmlformats.org/markup-compatibility/2006",
)
ET.register_namespace(
    "xr",
    "http://schemas.microsoft.com/office/spreadsheetml/2014/revision",
)
FINANCIAL_DIGITS = "零壹贰叁肆伍陆柒捌玖"
WORKSHEET_MEMBER = "xl/worksheets/sheet1.xml"
XR2_NAMESPACE = "http://schemas.microsoft.com/office/spreadsheetml/2015/revision2"
XR3_NAMESPACE = "http://schemas.microsoft.com/office/spreadsheetml/2016/revision3"
TEMPLATE_INTEGRITY_FILE = "travel_claim_template_integrity.json"


@dataclass(frozen=True)
class ClaimBuildResult:
    output_path: str
    source_template: str
    receipt_count: int
    reimbursement_total: str
    lodging_check: dict[str, str]
    changed_cells: list[str]
    formula_cells: list[str]
    normalized_style_cells: list[str]
    worksheet_structure_unchanged: bool
    non_worksheet_members_byte_identical: bool
    source_sha256: str
    output_sha256: str


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _money_text(value: Decimal) -> str:
    return format(money(value), "f")


def _uppercase_digit_values(amount: Decimal) -> list[str]:
    cents = int(money(amount) * 100)
    if cents >= 10_000_000_00:
        raise ValueError("报销金额超过当前差旅费报销单可填写的最高位数。")
    raw = f"{cents:010d}"
    return [FINANCIAL_DIGITS[int(digit)] for digit in raw]


def _cells(sheet: ET.Element) -> dict[str, ET.Element]:
    return {
        cell.attrib["r"]: cell
        for cell in sheet.findall(".//m:sheetData/m:row/m:c", NS)
    }


def _require_cell(sheet: ET.Element, address: str) -> ET.Element:
    cell = _cells(sheet).get(address)
    if cell is None:
        raise ValueError(
            f"template is incompatible: required existing cell {address} is missing"
        )
    return cell


def _cell_xml_pattern(address: str) -> re.Pattern[bytes]:
    """Match exactly one cell without reserializing its worksheet XML.

    Excel templates contain compatibility namespace declarations whose prefix
    spelling is significant to ``mc:Ignorable``.  Serializing the complete
    sheet through ElementTree changes those prefixes and can make Excel repair
    the generated workbook.  The claim builder therefore replaces only the
    payload of mapped cells and preserves every other worksheet byte.
    """

    reference = re.escape(address.encode("ascii"))
    return re.compile(
        rb'<c\b(?=[^>]*\br="' + reference + rb'")'
        rb'(?P<attributes>[^>]*?)(?P<body>/\s*>|>.*?</c>)',
        re.DOTALL,
    )


def _without_cell_type(attributes: bytes) -> bytes:
    return re.sub(rb"\s+t=(?:\"[^\"]*\"|'[^']*')", b"", attributes)


def _replace_cell_payload(
    worksheet_xml: bytes,
    address: str,
    payload: bytes,
    *,
    inline_string: bool,
) -> bytes:
    pattern = _cell_xml_pattern(address)
    matches = list(pattern.finditer(worksheet_xml))
    if len(matches) != 1:
        raise ValueError(
            f"template is incompatible: expected one existing cell {address}, "
            f"found {len(matches)}"
        )

    def replacement(match: re.Match[bytes]) -> bytes:
        attributes = _without_cell_type(match.group("attributes"))
        if inline_string:
            attributes += b' t="inlineStr"'
        return b"<c" + attributes + b">" + payload + b"</c>"

    return pattern.sub(replacement, worksheet_xml, count=1)


_ILLEGAL_XML_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FORMULA_TRIGGER = re.compile(r"^\s*[=+\-@]")


def _sanitize_cell_text(value: object) -> str:
    text = _ILLEGAL_XML_CHARS.sub("", str(value))
    if _FORMULA_TRIGGER.match(text):
        return "'" + text.lstrip()
    return text


def _replace_cell_value(worksheet_xml: bytes, address: str, value: object) -> bytes:
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        numeric = _money_text(value) if isinstance(value, Decimal) else str(value)
        return _replace_cell_payload(
            worksheet_xml,
            address,
            f"<v>{numeric}</v>".encode("utf-8"),
            inline_string=False,
        )
    cleaned = _sanitize_cell_text(value)
    escaped = xml_escape(cleaned)
    preserve = ' xml:space="preserve"' if cleaned != cleaned.strip() else ""
    return _replace_cell_payload(
        worksheet_xml,
        address,
        f"<is><t{preserve}>{escaped}</t></is>".encode("utf-8"),
        inline_string=True,
    )


def _replace_cell_formula(
    worksheet_xml: bytes,
    address: str,
    formula: str,
    cached_value: Decimal,
) -> bytes:
    payload = (
        f"<f>{xml_escape(formula)}</f><v>{_money_text(cached_value)}</v>"
    ).encode("utf-8")
    return _replace_cell_payload(
        worksheet_xml,
        address,
        payload,
        inline_string=False,
    )


def _payload_snapshot(sheet: ET.Element) -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    for address, cell in _cells(sheet).items():
        payload = ET.Element("payload", {"t": cell.attrib.get("t", "")})
        for child in cell:
            if child.tag in {
                f"{{{MAIN_NS}}}f",
                f"{{{MAIN_NS}}}v",
                f"{{{MAIN_NS}}}is",
            }:
                payload.append(ET.fromstring(ET.tostring(child, encoding="utf-8")))
        result[address] = ET.tostring(payload, encoding="utf-8")
    return result


def _resolve_template(mapping_path: Path, mapping: dict[str, object]) -> Path:
    for key in ("source_template", "template"):
        relative_path = mapping.get(key)
        if relative_path:
            candidate = (mapping_path.parent / str(relative_path)).resolve()
            if candidate.is_file():
                return candidate
    raise FileNotFoundError("neither source_template nor template can be found")


def _verify_template_integrity(template_path: Path) -> None:
    manifest_path = template_path.with_name(TEMPLATE_INTEGRITY_FILE)
    if not manifest_path.is_file():
        raise FileNotFoundError(f"缺少报销单母版校验文件：{manifest_path.name}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected_name = str(manifest.get("template_file", ""))
    expected_hash = str(manifest.get("sha256", "")).lower()
    actual_hash = _sha256(template_path)
    if expected_name != template_path.name or expected_hash != actual_hash:
        raise ValueError(
            "差旅费报销单母版已发生变化，系统为避免输出格式错误已停止生成。"
            "请使用经确认的原始模板重新建立母版。"
        )


def _validate_case_dates(data: dict[str, object], start: date, end: date) -> None:
    line_items = data.get("line_items")
    if not isinstance(line_items, list) or not line_items:
        raise ValueError("尚未形成有效行程，请返回核对交通票据。")
    if data.get("special_trip"):
        return
    first = line_items[0]
    last = line_items[-1]
    if (int(first["departure_month"]), int(first["departure_day"])) != (
        start.month,
        start.day,
    ):
        raise ValueError("第一段行程的出发日期与本次出差开始日期不一致，请核对日期。")
    if (int(last["arrival_month"]), int(last["arrival_day"])) != (
        end.month,
        end.day,
    ):
        raise ValueError("最后一段行程的到达日期与本次出差结束日期不一致，请核对日期。")


def _prepare_values(
    mapping: dict[str, object],
    data: dict[str, object],
    *,
    partial: bool = False,
) -> tuple[
    dict[str, object],
    dict[str, tuple[str, Decimal]],
    int,
    Decimal,
    dict[str, str],
]:
    start = date.fromisoformat(str(data["start_date"])) if data["start_date"] or not partial else None
    end = date.fromisoformat(str(data["end_date"])) if data["end_date"] or not partial else None
    if not partial:
        _validate_case_dates(data, start, end)
    trip_days = inclusive_trip_days(start, end) if start and end and (not partial or start <= end) else 0
    line_items = data["line_items"]
    line_rows = mapping["line_item_rows"]
    if len(line_items) > len(line_rows):
        raise ValueError("本次行程超过差旅费报销单可填写的 6 行，请拆分报销或联系财务确认。")

    attachments = data.get("attachments")
    if not isinstance(attachments, dict):
        raise ValueError("缺少附件信息，暂时无法核对上传材料。")
    receipt_count = claim_receipt_count(
        transport_tickets=int(attachments.get("transport_tickets", 0)),
        lodging_invoices=int(attachments.get("lodging_invoices", 0)),
        other_reimbursable_invoices=int(
            attachments.get("other_reimbursable_invoices", 0)
        ),
    )

    lodging_check: dict[str, str] = {}
    lodging_policy = data.get("lodging")
    calculated_lodging: Decimal | None = None
    lodging_line_index = 0
    if lodging_policy is not None:
        if not isinstance(lodging_policy, dict):
            raise ValueError("住宿信息格式不正确，请返回核对住宿发票。")
        actual = nonnegative_money(lodging_policy["actual_amount"], "住宿票面金额")
        calculated_lodging = nonnegative_money(lodging_policy["reimbursable_amount"], "拟报住宿费")
        lodging_line_index = int(lodging_policy.get("line_item_index", 0))
        if not 0 <= lodging_line_index < len(line_items):
            raise ValueError("住宿费用没有对应到有效行程。")
        stated_lodging = sum(
            (money(line.get("lodging_amount", 0)) for line in line_items),
            Decimal("0.00"),
        )
        if calculated_lodging > actual or stated_lodging != calculated_lodging:
            raise ValueError("拟报住宿费与票面金额或行程金额不一致。")
        lodging_check = {
            "status": "passed",
            "actual_amount": f"{actual:.2f}",
            "reimbursable_amount": f"{calculated_lodging:.2f}",
        }

    prepared_lines: list[dict[str, object]] = []
    for index, line in enumerate(line_items):
        allowance_days = int(line.get("allowance_days", trip_days if index == 0 else 0))
        allowance_standard = money(
            line.get("allowance_standard", data["allowance_standard"])
        )
        allowance = money(
            line.get(
                "allowance_amount",
                allowance_days * allowance_standard * int(line["person_count"] or 0),
            )
        )
        traffic = money((line.get("traffic_amount") or 0) if partial else line.get("traffic_amount", 0))
        lodging = (
            calculated_lodging
            if calculated_lodging is not None and index == lodging_line_index
            else (
                Decimal("0.00")
                if calculated_lodging is not None
                else money(line.get("lodging_amount", 0))
            )
        )
        local_transport = Decimal("0.00")
        other_1 = money(line.get("other_expense_1", 0))
        other_2 = money(line.get("other_expense_2", 0))
        subtotal = money(
            traffic + allowance + lodging + local_transport + other_1 + other_2
        )
        prepared_lines.append(
            {
                "source": line,
                "allowance_days": allowance_days,
                "allowance_standard": allowance_standard,
                "allowance": allowance,
                "traffic": traffic,
                "lodging": lodging,
                "local_transport": local_transport,
                "other_1": other_1,
                "other_2": other_2,
                "subtotal": subtotal,
            }
        )

    allowance_adjustment = money(data.get("allowance_adjustment_amount", 0))
    if allowance_adjustment:
        allowance_line = next(
            (item for item in prepared_lines if item["allowance"] > Decimal("0.00")),
            None,
        )
        if allowance_line is None or allowance_adjustment > allowance_line["allowance"]:
            raise ValueError("补助调整金额超过了差旅费报销单中的原补助金额。")
        allowance_line["allowance"] = money(
            allowance_line["allowance"] - allowance_adjustment
        )
        allowance_line["subtotal"] = money(
            allowance_line["traffic"]
            + allowance_line["allowance"]
            + allowance_line["lodging"]
            + allowance_line["local_transport"]
            + allowance_line["other_1"]
            + allowance_line["other_2"]
        )

    totals = build_claim_totals(
        traffic=sum((item["traffic"] for item in prepared_lines), Decimal("0.00")),
        allowance=sum(
            (item["allowance"] for item in prepared_lines), Decimal("0.00")
        ),
        lodging=sum((item["lodging"] for item in prepared_lines), Decimal("0.00")),
        local_transport=0,
        other=sum(
            (item["other_1"] + item["other_2"] for item in prepared_lines),
            Decimal("0.00"),
        ),
    )
    total_other_1 = sum(
        (item["other_1"] for item in prepared_lines), Decimal("0.00")
    )
    total_other_2 = sum(
        (item["other_2"] for item in prepared_lines), Decimal("0.00")
    )

    values: dict[str, object] = {
        "H2": data["department"],
        "X2": data["reimbursement_year"],
        "AB2": data["reimbursement_month"],
        "AE2": data["reimbursement_day"],
        "E4": data["traveller"],
        "S4": data["reason"],
        "AO4": start.year if start else "",
        "AR4": start.month if start else "",
        "AU4": start.day if start else "",
        "AY5": trip_days or "",
        "AO6": end.year if end else "",
        "AR6": end.month if end else "",
        "AU6": end.day if end else "",
        # 财务口径要求该栏打印后人工填写；只写入空括号，不改变模板样式。
        "BA9": "( )",
        "AF16": f"¥{totals.reimbursement_total:,.2f}",
    }
    formulas: dict[str, tuple[str, Decimal]] = {}
    for row, item in zip(line_rows, prepared_lines, strict=False):
        line = item["source"]
        values.update(
            {
                f"B{row}": line["departure_month"],
                f"C{row}": line["departure_day"],
                f"D{row}": line["departure_place"],
                f"H{row}": line["arrival_month"],
                f"I{row}": line["arrival_day"],
                f"J{row}": line["arrival_place"],
                f"N{row}": line["person_count"],
                f"O{row}": line["vehicle"],
                f"S{row}": "" if partial and line.get("traffic_amount") == "" else item["traffic"],
                f"W{row}": "" if data.get("use_person_days") else item["allowance_days"] or "",
                f"X{row}": (
                    item["allowance_standard"]
                    if item["allowance_days"] or (data.get("allowance_days_by_person")
                        and item["allowance"] and item["allowance_standard"]) else ""
                ),
                f"AB{row}": item["allowance"] if item["allowance"] else "",
                f"AF{row}": item["lodging"] if item["lodging"] else "",
                f"AJ{row}": (
                    item["local_transport"] if item["local_transport"] else ""
                ),
                f"AN{row}": item["other_1"] if item["other_1"] else "",
                f"AR{row}": item["other_2"] if item["other_2"] else "",
            }
        )
        if line.get("other_expense_1_label"):
            values["AN8"] = line["other_expense_1_label"]
        if line.get("other_expense_2_label"):
            values["AR8"] = line["other_expense_2_label"]

    total_fields = {
        "S15": totals.traffic,
        "AB15": totals.allowance,
        "AF15": totals.lodging,
        "AJ15": totals.local_transport,
        "AN15": total_other_1,
        "AR15": total_other_2,
        "AV15": totals.reimbursement_total,
    }
    for address, cached_value in total_fields.items():
        if cached_value == Decimal("0.00"):
            continue
        column = re.match(r"[A-Z]+", address).group()
        formulas[address] = (f"SUM({column}9:{column}14)", cached_value)
    formulas["AV15"] = (
        "SUM(S15,AB15,AF15,AJ15,AN15,AR15)",
        totals.reimbursement_total,
    )

    cash_advance = money(data.get("cash_advance", 0))
    if cash_advance:
        values["AS16"] = f"¥{cash_advance:,.2f}"
        settlement = money(totals.reimbursement_total - cash_advance)
        values["AS17"] = f"¥{abs(settlement):,.2f}"

    values.update(
        dict(
            zip(
                mapping["amount_section"]["uppercase_digit_cells"],
                _uppercase_digit_values(totals.reimbursement_total),
                strict=True,
            )
        )
    )
    return values, formulas, receipt_count, totals.reimbursement_total, lodging_check


def validate_travel_claim_data(
    mapping_path: Path,
    data: dict[str, object],
) -> None:
    """Run the same deterministic checks used by final workbook generation."""

    mapping = json.loads(mapping_path.resolve().read_text(encoding="utf-8"))
    _prepare_values(mapping, data)


def _writable_cells(mapping: dict) -> set[str]:
    """Derive permitted targets from the form mapping, independently of export values."""
    header = mapping["header"]
    amount = mapping["amount_section"]
    cells = set(amount["uppercase_digit_cells"])
    for section in (header, header["travel_period"], amount):
        for field in section.values():
            if isinstance(field, dict):
                cells.update(field[key] for key in ("write_cell", "cell") if key in field)
    for row in mapping["line_item_rows"]:
        for address in mapping["line_item"].values():
            cells.add(address.format(row=row).split(":")[0])
    cells.update(address.split(":")[0] for address in mapping["totals"].values()
                 if isinstance(address, str))
    return cells


def build_travel_claim(
    mapping_path: Path,
    data_path: Path,
    output_path: Path,
    *,
    manifest_path: Path | None = None,
    partial: bool = False,
) -> ClaimBuildResult:
    mapping_path = mapping_path.resolve()
    data_path = data_path.resolve()
    output_path = output_path.resolve()
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    data = json.loads(data_path.read_text(encoding="utf-8"))
    template_path = _resolve_template(mapping_path, mapping)
    _verify_template_integrity(template_path)
    values, formulas, receipt_count, reimbursement_total, lodging_check = _prepare_values(
        mapping,
        data,
        partial=partial,
    )
    target_cells = set(values) | set(formulas)
    unmapped = target_cells - _writable_cells(mapping)
    if unmapped:
        raise ValueError("禁止改写差旅费报销单的固定内容：" + ", ".join(sorted(unmapped)))

    with zipfile.ZipFile(template_path, "r") as source_archive:
        source_infos = source_archive.infolist()
        members = {info.filename: source_archive.read(info.filename) for info in source_infos}
    if WORKSHEET_MEMBER not in members:
        raise ValueError(f"template does not contain {WORKSHEET_MEMBER}")

    repairs = mapping.get("template_repairs", {})
    if repairs:
        raise ValueError("差旅费报销单母版不允许由程序修改样式，请重新建立经确认的母版。")

    original_xml = members[WORKSHEET_MEMBER]
    original_sheet = ET.fromstring(original_xml)
    original_payloads = _payload_snapshot(original_sheet)

    missing_targets = sorted(target_cells - set(original_payloads))
    if missing_targets:
        raise ValueError(
            "template is incompatible; mapped cells are missing: "
            + ", ".join(missing_targets)
        )
    generated_xml = original_xml
    for address, value in values.items():
        generated_xml = _replace_cell_value(generated_xml, address, value)
    for address, (formula, cached_value) in formulas.items():
        generated_xml = _replace_cell_formula(
            generated_xml,
            address,
            formula,
            cached_value,
        )

    generated_sheet = ET.fromstring(generated_xml)
    generated_payloads = _payload_snapshot(generated_sheet)
    changed_cells = sorted(
        address
        for address in original_payloads
        if original_payloads[address] != generated_payloads[address]
    )
    unexpected_changes = sorted(set(changed_cells) - target_cells)
    if unexpected_changes:
        raise AssertionError(
            "non-mapped cells changed: " + ", ".join(unexpected_changes)
        )
    # Only payloads of mapped cells are replaced.  The remaining worksheet,
    # its prefixes, style references and printer configuration stay byte-for-byte
    # identical to the immutable Excel template.
    structure_unchanged = True
    members[WORKSHEET_MEMBER] = generated_xml
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_path, "w") as output_archive:
        for info in source_infos:
            output_archive.writestr(info, members[info.filename])

    with zipfile.ZipFile(output_path, "r") as generated_archive:
        output_names = generated_archive.namelist()
        if output_names != [info.filename for info in source_infos]:
            raise AssertionError("ZIP member order changed")
        non_sheet_identical = all(
            generated_archive.read(name) == content
            for name, content in members.items()
            if name != WORKSHEET_MEMBER
        )
    if not non_sheet_identical:
        raise AssertionError("a non-worksheet XLSX member changed")

    result = ClaimBuildResult(
        output_path=str(output_path),
        source_template=str(template_path),
        receipt_count=receipt_count,
        reimbursement_total=_money_text(reimbursement_total),
        lodging_check=lodging_check,
        changed_cells=changed_cells,
        formula_cells=sorted(formulas),
        normalized_style_cells=[],
        worksheet_structure_unchanged=structure_unchanged,
        non_worksheet_members_byte_identical=non_sheet_identical,
        source_sha256=_sha256(template_path),
        output_sha256=_sha256(output_path),
    )
    if manifest_path is not None:
        manifest_path = manifest_path.resolve()
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(asdict(result), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return result
