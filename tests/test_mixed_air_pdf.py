"""A sideways searchable itinerary with numbers present only in the artwork."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

from app.extraction import extract_source_manifest, field_map, parse_payment_record_image, parse_payment_record_ocr_lines


class MixedAirTicketTests(unittest.TestCase):
    def test_rotated_payment_keeps_amount_and_time(self):
        image = Image.new("RGB", (720, 460), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype("msyh.ttc", 32)
        for i, line in enumerate(("交易明细", "账户余额 2300.00", "交易金额 285.50",
                                  "交易时间 2026-08-12 08:36", "商户名称 示例酒店")):
            draw.text((44, 35 + 75*i), line, fill="black", font=font)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "payment.png"
            for angle in (0, 90, 180, 270):
                with self.subTest(angle=angle):
                    image.rotate(angle, expand=True).save(path)
                    v = field_map({"fields": parse_payment_record_image(path)})
                    self.assertEqual((v["amount"], v["transaction_time"]), ("285.50", "2026-08-12T08:36"))

    def test_bad_date_does_not_erase_amount_or_promote_a_balance(self):
        values = field_map({"fields": parse_payment_record_ocr_lines(
            ["5000.00", "交易金额", "35.10", "交易时间 2026-13-90 10:30"])})
        self.assertEqual(values["amount"], "35.10")
        self.assertNotIn("transaction_time", values)
        self.assertNotIn("amount", field_map({"fields": parse_payment_record_ocr_lines(["5000.00", "35.10"])}))

    def test_sideways_cells_and_unreadable_amount(self):
        with TemporaryDirectory() as folder:
            original = Path(folder) / "source.pdf"
            pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
            for amount in ("876.50", "----"):
                pdf = Canvas(str(original), pagesize=(800, 500))

                def label(x, y, value):
                    pdf.setFont("STSong-Light", 10)
                    pdf.drawString(x, 500 - y, value)

                def number(x, y, value):
                    font = ImageFont.truetype("arial.ttf", 40)
                    im = Image.new("RGB", (round(font.getlength(value)) + 12, 54), "white")
                    ImageDraw.Draw(im).text((4, 1), value, font=font, fill="black")
                    pdf.drawImage(ImageReader(im), x, 500-y-2, width=im.width/4, height=im.height/4)

                for x, y, text in [(60, 110, "旅客姓名"), (60, 130, "测试员"),
                                    (206, 166, "承运人"), (270, 166, "航班号"),
                                    (325, 166, "座位等级"), (385, 166, "日期"), (441, 166, "时间"),
                                    (60, 200, "自:北京"), (60, 230, "至:上海"),
                                    (325, 200, "Y经济舱"), (367, 200, "2026年11月12日"),
                                    (265, 275, "票价"), (470, 275, "民航发展基金"), (665, 275, "合计"),
                                    (64, 320, "电子客票号码："), (665, 320, "保险费：")]:
                    label(x, y, text)
                for x in [55, 260, 312, 357, 430, 465, 660, 780]:
                    pdf.line(x, 500-340, x, 500-150)
                for x, y, value in [(270, 200, "CZ3217"), (437, 200, "16:42"),
                                    (710, 290, amount), (137, 320, "9991234567890"),
                                    (718, 320, "35.00")]:
                    number(x, y, value)
                pdf.save()
                writer = PdfWriter()
                writer.add_page(PdfReader(original).pages[0]).rotate(270)
                ticket = Path(folder) / "upload.pdf"
                writer.write(ticket)
                record = dict(id="1", archived_path=str(ticket), category="transport_ticket",
                              original_name="upload.pdf", sha256="test", file_type="pdf")
                doc = extract_source_manifest({"case_id": "case", "records": [record]})["documents"][0]
                self.assertEqual(doc["document_type"], "air_ticket")
                values = field_map(doc)
                self.assertEqual(values["flight_number"], "CZ3217")
                self.assertEqual(values["travel_datetime"], "2026-11-12T16:42")
                self.assertEqual(values["ticket_number"], "9991234567890")
                self.assertEqual(values["insurance_fee"], "35.00")
                if amount == "----":
                    self.assertNotIn("ticket_total", values)
                    self.assertTrue(doc["issues"])
                else:
                    self.assertEqual(values["ticket_total"], amount)
                    self.assertFalse(doc["issues"])
