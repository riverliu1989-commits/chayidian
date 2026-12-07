from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageOps
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.card_receipts import (
    load_receipt_metadata,
    receipt_total,
    resolve_card_receipt_paths,
    resolve_card_receipts,
    validate_receipt_total,
)


FONT = "STSong-Light"


def draw_receipt_card(
    pdf: canvas.Canvas,
    receipt,
    *,
    sequence: int,
    x: float,
    y: float,
    width: float,
    height: float,
) -> None:
    pdf.setStrokeColor(colors.HexColor("#9AA7B5"))
    pdf.setFillColor(colors.white)
    pdf.roundRect(x, y, width, height, 5, stroke=1, fill=1)

    label_height = 35
    pdf.setFillColor(colors.HexColor("#EAF1F8"))
    pdf.roundRect(x, y + height - label_height, width, label_height, 5, stroke=0, fill=1)
    pdf.setFillColor(colors.HexColor("#17365D"))
    pdf.setFont(FONT, 9)
    pdf.drawString(x + 7, y + height - 13, f"{sequence}. {receipt.display_name}")
    pdf.setFont(FONT, 7.5)
    pdf.drawString(
        x + 7,
        y + height - 27,
        receipt.transaction_time.strftime("%Y-%m-%d %H:%M"),
    )
    amount_text = f"¥{receipt.amount:,.2f}"
    pdf.setFont(FONT, 9)
    pdf.drawRightString(x + width - 7, y + height - 25, amount_text)

    with Image.open(receipt.path) as source:
        source = ImageOps.exif_transpose(source).convert("RGB")
        image_width, image_height = source.size
        max_width = width - 12
        max_height = height - label_height - 12
        scale = min(max_width / image_width, max_height / image_height)
        draw_width = image_width * scale
        draw_height = image_height * scale
        draw_x = x + (width - draw_width) / 2
        draw_y = y + 6 + (max_height - draw_height) / 2
        pdf.drawImage(
            ImageReader(source),
            draw_x,
            draw_y,
            width=draw_width,
            height=draw_height,
            preserveAspectRatio=True,
            mask="auto",
        )


def write_receipt_pdf(receipts, output_path: Path) -> int:
    """Write original payment screenshots on landscape A4 pages, four per page."""

    if not receipts:
        raise ValueError("至少需要上传一张支付记录。")
    per_page = 4
    page_count = (len(receipts) + per_page - 1) // per_page
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pdfmetrics.registerFont(UnicodeCIDFont(FONT))
    page_width, page_height = landscape(A4)
    pdf = canvas.Canvas(str(output_path), pagesize=landscape(A4), pageCompression=1)
    pdf.setTitle("支付记录（按交易时间排序）")

    margin_x = 24
    top_y = page_height - 24
    for page_index in range(page_count):
        page_receipts = receipts[page_index * per_page : (page_index + 1) * per_page]
        pdf.setFillColor(colors.HexColor("#17365D"))
        pdf.setFont(FONT, 15)
        pdf.drawString(margin_x, top_y, "支付记录（按交易时间排序）")
        pdf.setFont(FONT, 9)
        pdf.setFillColor(colors.HexColor("#4F6072"))
        pdf.drawRightString(
            page_width - margin_x,
            top_y,
            f"第{page_index + 1}/{page_count}页  本页{len(page_receipts)}笔  "
            f"共{len(receipts)}笔  合计¥{receipt_total(receipts):,.2f}",
        )
        pdf.setStrokeColor(colors.HexColor("#9AA7B5"))
        pdf.line(margin_x, top_y - 8, page_width - margin_x, top_y - 8)

        columns = 2
        rows = 1 if len(page_receipts) <= columns else 2
        gap_x = 10
        gap_y = 12
        content_top = top_y - 22
        content_bottom = 34
        card_width = (page_width - 2 * margin_x - gap_x * (columns - 1)) / columns
        card_height = (content_top - content_bottom - gap_y * (rows - 1)) / rows
        for local_index, receipt in enumerate(page_receipts):
            row = local_index // columns
            column = local_index % columns
            x = margin_x + column * (card_width + gap_x)
            y = content_top - (row + 1) * card_height - row * gap_y
            draw_receipt_card(
                pdf,
                receipt,
                sequence=page_index * per_page + local_index + 1,
                x=x,
                y=y,
                width=card_width,
                height=card_height,
            )

        pdf.setFillColor(colors.HexColor("#4F6072"))
        pdf.setFont(FONT, 7.5)
        pdf.drawString(margin_x, 18, "排序规则：交易时间升序；同一时间主费用在前、保险在后。")
        pdf.drawRightString(page_width - margin_x, 18, f"A4 第{page_index + 1}/{page_count}页")
        pdf.showPage()
    pdf.save()
    return page_count
def build_card_receipt_pdf(
    metadata_path: Path,
    source_directory: Path,
    output_path: Path,
) -> tuple[list, int]:
    metadata = load_receipt_metadata(metadata_path)
    receipts = resolve_card_receipts(source_directory, metadata)
    validate_receipt_total(receipts, metadata["expected_receipt_total"])
    page_count = write_receipt_pdf(receipts, output_path)
    return receipts, page_count


def build_card_receipt_pdf_from_paths(
    metadata_path: Path,
    source_paths: list[Path],
    output_path: Path,
) -> tuple[list, int]:
    metadata = load_receipt_metadata(metadata_path)
    receipts = resolve_card_receipt_paths(source_paths, metadata)
    validate_receipt_total(receipts, metadata["expected_receipt_total"])
    page_count = write_receipt_pdf(receipts, output_path)
    return receipts, page_count


def main() -> None:
    metadata_path = Path(sys.argv[1])
    source_directory = Path(sys.argv[2])
    output_path = Path(sys.argv[3])

    receipts, page_count = build_card_receipt_pdf(
        metadata_path, source_directory, output_path
    )

    print(f"generated={output_path}")
    print(f"page_count={page_count} receipt_count={len(receipts)} total={receipt_total(receipts):.2f}")
    print("order=" + " > ".join(receipt.display_name for receipt in receipts))


if __name__ == "__main__":
    main()
