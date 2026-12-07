from __future__ import annotations

import json
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageOps
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.train_tickets import (
    TrainTicket,
    reschedule_fee_total,
    sort_train_tickets,
    ticket_total,
)


FONT = "STSong-Light"
def _source_image(ticket: TrainTicket) -> Image.Image:
    if ticket.path.suffix.lower() == ".pdf":
        # Render in-process.  The previous pdftoppm subprocess briefly opened
        # a console window every time a rail-ticket PDF was rendered, and its
        # hard-coded executable path also made the packaged app non-portable.
        document = pdfium.PdfDocument(str(ticket.path))
        try:
            if len(document) < 1:
                raise ValueError(f"火车票 PDF 没有可用页面：{ticket.path.name}")
            page = document[0]
            try:
                bitmap = page.render(scale=220 / 72)
                try:
                    return bitmap.to_pil().convert("RGB").copy()
                finally:
                    bitmap.close()
            finally:
                page.close()
        finally:
            document.close()
    return ImageOps.exif_transpose(Image.open(ticket.path)).convert("RGB")


def _oriented_ticket(ticket: TrainTicket) -> Image.Image:
    image = _source_image(ticket)
    # Phone photographs are commonly stored in portrait orientation although
    # the rail e-ticket itself is landscape. Rotate once to retain the whole
    # ticket and its QR code at a readable scale on the A4 sheet.
    if image.height > image.width:
        image = image.rotate(90, expand=True)
    return image


def _fit_box(width: float, height: float, image: Image.Image) -> tuple[float, float]:
    scale = min(width / image.width, height / image.height)
    return image.width * scale, image.height * scale


def write_ticket_pdf(tickets: list[TrainTicket], output_path: Path) -> None:
    """Lay out sorted tickets on as many readable A4 pages as necessary."""

    if not tickets:
        raise ValueError("至少需要上传一张火车票。")
    if any(not ticket.path.is_file() for ticket in tickets):
        missing = [str(ticket.path) for ticket in tickets if not ticket.path.is_file()]
        raise FileNotFoundError("以下火车票原件不存在：" + "、".join(missing))

    tickets_per_page = 4
    page_count = (len(tickets) + tickets_per_page - 1) // tickets_per_page
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pdfmetrics.registerFont(UnicodeCIDFont(FONT))
    page_width, page_height = landscape(A4)
    pdf = canvas.Canvas(str(output_path), pagesize=(page_width, page_height), pageCompression=1)
    pdf.setTitle("火车票（按出差人、出行时间排序）")

    margin = 28
    header_y = page_height - 28
    for page_index in range(page_count):
        page_tickets = tickets[
            page_index * tickets_per_page : (page_index + 1) * tickets_per_page
        ]
        pdf.setFillColor(colors.HexColor("#17365D"))
        pdf.setFont(FONT, 15)
        pdf.drawString(margin, header_y, "火车票（按出差人、出行时间排序）")
        pdf.setFont(FONT, 9)
        pdf.setFillColor(colors.HexColor("#4F6072"))
        pdf.drawRightString(
            page_width - margin,
            header_y,
            f"第{page_index + 1}/{page_count}页  本页{len(page_tickets)}张  "
            f"共{len(tickets)}张  票价¥{ticket_total(tickets):,.2f}  "
            f"改签费¥{reschedule_fee_total(tickets):,.2f}",
        )
        pdf.setStrokeColor(colors.HexColor("#9AA7B5"))
        pdf.line(margin, header_y - 9, page_width - margin, header_y - 9)

        columns = 1 if len(page_tickets) <= 2 else 2
        rows = (len(page_tickets) + columns - 1) // columns
        available_height = page_height - 96
        gap_x = 12
        gap_y = 8
        slot_width = (page_width - margin * 2 - gap_x * (columns - 1)) / columns
        slot_height = (available_height - gap_y * (rows - 1)) / rows
        for local_index, ticket in enumerate(page_tickets):
            global_index = page_index * tickets_per_page + local_index
            row = local_index // columns
            column = local_index % columns
            slot_left = margin + column * (slot_width + gap_x)
            slot_top = header_y - 22 - row * (slot_height + gap_y)
            expense_label = {
                "reschedule_fee": "改签费",
                "refund_fee": "退票费",
            }.get(ticket.expense_type, "票价")
            label = (
                f"{global_index + 1}. {ticket.passenger_name}  |  "
                f"{ticket.travel_time:%Y-%m-%d %H:%M}  |  "
                f"{ticket.departure_station}—{ticket.arrival_station}  |  "
                f"{ticket.train_number} {ticket.seat_class}  {expense_label}¥{ticket.amount:,.2f}"
            )
            pdf.setFillColor(colors.HexColor("#17365D"))
            pdf.setFont(FONT, 9)
            if len(label) > (80 if columns == 1 else 42):
                label = (
                    f"{global_index + 1}. {ticket.passenger_name} | "
                    f"{ticket.travel_time:%m-%d %H:%M} | {ticket.train_number} | "
                    f"{expense_label}¥{ticket.amount:,.2f}"
                )
            pdf.drawString(slot_left, slot_top, label)
            image = _oriented_ticket(ticket)
            max_width = slot_width
            max_height = slot_height - 32
            draw_width, draw_height = _fit_box(max_width, max_height, image)
            x = slot_left + (slot_width - draw_width) / 2
            y = slot_top - 12 - draw_height
            pdf.setStrokeColor(colors.HexColor("#C7D2DF"))
            pdf.rect(x - 3, y - 3, draw_width + 6, draw_height + 6, stroke=1, fill=0)
            pdf.drawImage(
                ImageReader(image), x, y, width=draw_width, height=draw_height,
                preserveAspectRatio=True, mask="auto",
            )

        pdf.setFillColor(colors.HexColor("#4F6072"))
        pdf.setFont(FONT, 7.5)
        pdf.drawString(margin, 18, "排序规则：出差人姓名升序；同一人按出行时间升序。")
        pdf.drawRightString(page_width - margin, 18, f"A4 第{page_index + 1}/{page_count}页")
        pdf.showPage()
    pdf.save()


def build_train_ticket_pdf(
    payload: dict[str, object],
    output_path: Path,
    *,
    root: Path = ROOT,
) -> list[TrainTicket]:
    tickets = sort_train_tickets(
        [
            TrainTicket(
                path=(root / str(item["path"])).resolve(),
                passenger_name=item["passenger_name"],
                travel_time=datetime.fromisoformat(item["travel_time"]),
                departure_station=item["departure_station"],
                arrival_station=item["arrival_station"],
                train_number=item["train_number"],
                seat_class=item["seat_class"],
                amount=Decimal(str(item["amount"])),
                expense_type=str(item.get("expense_type", "ticket")),
            )
            for item in payload["tickets"]
        ]
    )
    write_ticket_pdf(tickets, output_path)
    return tickets


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: build_train_ticket_sheet.py TICKETS_JSON OUTPUT_PDF")
    data_path = Path(sys.argv[1])
    output_path = Path(sys.argv[2])
    payload = json.loads(data_path.read_text(encoding="utf-8"))
    tickets = build_train_ticket_pdf(payload, output_path)
    print(f"generated={output_path}")
    print(f"ticket_count={len(tickets)} total={ticket_total(tickets):.2f}")
    print("order=" + " > ".join(f"{ticket.passenger_name}:{ticket.travel_time:%Y-%m-%d %H:%M}" for ticket in tickets))


if __name__ == "__main__":
    main()
