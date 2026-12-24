from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Iterable

from pypdf import PageObject, PdfReader, PdfWriter, Transformation


MM_TO_POINTS = 72 / 25.4
A4_PORTRAIT = (210 * MM_TO_POINTS, 297 * MM_TO_POINTS)
A4_LANDSCAPE = (297 * MM_TO_POINTS, 210 * MM_TO_POINTS)


@dataclass(frozen=True)
class PackageMaterial:
    order: int
    material_id: str
    name: str
    path: Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def load_package_config(
    path: Path,
    root: Path,
) -> tuple[list[PackageMaterial], list[str], dict[str, object]]:
    config = json.loads(path.read_text(encoding="utf-8"))
    materials = [
        PackageMaterial(
            order=int(item["order"]),
            material_id=item["id"],
            name=item["name"],
            path=(root / item["path"]).resolve(),
        )
        for item in config["materials"]
    ]
    materials.sort(key=lambda item: item.order)
    expected_orders = list(range(1, len(materials) + 1))
    actual_orders = [item.order for item in materials]
    if actual_orders != expected_orders:
        raise ValueError(f"材料顺序不连续，当前顺序为 {actual_orders}，请重新生成材料包。")
    for material in materials:
        if not material.path.is_file():
            raise FileNotFoundError(
                f"缺少第 {material.order} 项材料“{material.name}”，请重新生成该材料。"
            )
    return materials, list(config.get("warnings", [])), validate_amount_chain(config.get("amounts", {}))


def validate_amount_chain(values: dict[str, object]) -> dict[str, object]:
    if not values:
        return {}
    amounts = {key: Decimal(str(value)).quantize(Decimal("0.01")) for key, value in values.items()}
    traffic = amounts.get("traffic", amounts.get("ticket_transport", Decimal("0.00")))
    other = amounts.get("other", amounts.get("ticket_insurance", Decimal("0.00")))
    lodging = amounts.get("lodging", Decimal("0.00"))
    local_transport = amounts.get("local_transport", Decimal("0.00"))
    receipt_total = amounts.get("payment_proof_total", amounts.get("card_receipt_total"))
    if receipt_total is None:
        raise ValueError("报销数据中缺少支付记录合计，请返回核对支付记录。")
    documented_expense_total = amounts.get("documented_expense_total")
    has_payment = bool(amounts.get("payment_record_count", 1))
    if has_payment and documented_expense_total is not None and receipt_total != documented_expense_total:
        raise ValueError(
            "支付记录合计与票据实际支出合计不一致："
            f"{receipt_total:.2f} 元与 {documented_expense_total:.2f} 元，请检查是否漏传或重复上传票据。"
        )
    reimbursable_expense_calculated = traffic + lodging + local_transport + other
    expected_reimbursable_expense = amounts.get("reimbursable_expense_total")
    if (
        expected_reimbursable_expense is not None
        and reimbursable_expense_calculated != expected_reimbursable_expense
    ):
        raise ValueError(
            "可报销费用计算结果不一致：程序计算为 "
            f"{reimbursable_expense_calculated:.2f} 元，记录为 {expected_reimbursable_expense:.2f} 元，请重新核对金额。"
        )
    reimbursement_calculated = reimbursable_expense_calculated + amounts["allowance"]
    if reimbursement_calculated != amounts["reimbursement_total"]:
        raise ValueError(
            "报销总额计算结果不一致：程序计算为 "
            f"{reimbursement_calculated:.2f} 元，记录为 {amounts['reimbursement_total']:.2f} 元，请重新核对金额。"
        )
    return {
        "status": "passed",
        "traffic": f"{traffic:.2f}",
        "lodging": f"{lodging:.2f}",
        "local_transport": f"{local_transport:.2f}",
        "other": f"{other:.2f}",
        "payment_proof_total": f"{receipt_total:.2f}",
        "payment_difference_from_reimbursable_expenses": (
            f"{receipt_total - reimbursable_expense_calculated:.2f}" if has_payment else ""
        ),
        "allowance": f"{amounts['allowance']:.2f}",
        "reimbursement_total": f"{amounts['reimbursement_total']:.2f}",
        "receipt_formula": (
            f"{traffic:.2f} + {lodging:.2f} + {local_transport:.2f} + "
            f"{other:.2f} = {reimbursable_expense_calculated:.2f}"
        ),
        "reimbursement_formula": (
            f"{reimbursable_expense_calculated:.2f} + {amounts['allowance']:.2f} = "
            f"{reimbursement_calculated:.2f}"
        ),
    }


def _is_close(value: float, expected: float, tolerance: float = 3.0) -> bool:
    return abs(value - expected) <= tolerance


def _place_on_a4(page: PageObject) -> tuple[PageObject, dict[str, object]]:
    source_width = float(page.mediabox.width)
    source_height = float(page.mediabox.height)
    target_width, target_height = A4_LANDSCAPE if source_width > source_height else A4_PORTRAIT

    if _is_close(source_width, target_width) and _is_close(source_height, target_height):
        return page, {
            "source_size_points": [round(source_width, 2), round(source_height, 2)],
            "output_size": "A4_landscape" if source_width > source_height else "A4_portrait",
            "scale": 1.0,
            "placement": "source_page_already_a4",
        }

    scale = min(1.0, target_width / source_width, target_height / source_height)
    offset_x = (target_width - source_width * scale) / 2
    offset_y = (target_height - source_height * scale) / 2
    target = PageObject.create_blank_page(width=target_width, height=target_height)
    target.merge_transformed_page(
        page,
        Transformation().scale(scale).translate(offset_x, offset_y),
    )
    return target, {
        "source_size_points": [round(source_width, 2), round(source_height, 2)],
        "output_size": "A4_landscape" if target_width > target_height else "A4_portrait",
        "scale": round(scale, 6),
        "placement": "centered_on_a4_without_upscaling",
    }


def build_package(
    materials: Iterable[PackageMaterial],
    output_path: Path,
    *,
    warnings: list[str] | None = None,
    amount_checks: dict[str, object] | None = None,
    title: str = "完整报销材料包",
) -> dict[str, object]:
    writer = PdfWriter()
    material_records: list[dict[str, object]] = []
    next_page_number = 1

    for material in materials:
        reader = PdfReader(material.path)
        if not reader.pages:
            raise ValueError(f"材料“{material.name}”没有可打印页面，请检查原文件。")
        start_page = next_page_number
        page_records: list[dict[str, object]] = []
        outline_parent = writer.add_outline_item(material.name, len(writer.pages))
        for source_page_index, source_page in enumerate(reader.pages, start=1):
            output_page, placement = _place_on_a4(source_page)
            writer.add_page(output_page)
            if len(reader.pages) > 1:
                writer.add_outline_item(
                    f"{material.name} {source_page_index}",
                    len(writer.pages) - 1,
                    parent=outline_parent,
                )
            page_records.append(
                {
                    "source_page": source_page_index,
                    "package_page": next_page_number,
                    **placement,
                }
            )
            next_page_number += 1
        material_records.append(
            {
                "order": material.order,
                "id": material.material_id,
                "name": material.name,
                "path": str(material.path),
                "sha256": sha256_file(material.path),
                "source_page_count": len(reader.pages),
                "package_page_range": [start_page, next_page_number - 1],
                "pages": page_records,
            }
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    writer.add_metadata(
        {
            "/Title": title,
            "/Subject": "按财务手续顺序合并的A4打印材料",
        }
    )
    with output_path.open("wb") as handle:
        writer.write(handle)

    return {
        "output_pdf": str(output_path),
        "page_count": len(writer.pages),
        "all_pages_a4": True,
        "materials": material_records,
        "amount_checks": amount_checks or {},
        "warnings": warnings or [],
    }


def write_manifest(manifest: dict[str, object], output_path: Path) -> None:
    output_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
