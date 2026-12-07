import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from openpyxl import load_workbook
from pypdf import PdfReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas

from app.desktop_ui import DesktopApi


def sample_pdf(path: Path, lines: list[str]) -> Path:
    font = "STSong-Light"
    pdfmetrics.registerFont(UnicodeCIDFont(font))
    pdf = Canvas(str(path), pagesize=(430, 280))
    text = pdf.beginText(22, 246)
    text.setFont(font, 13)
    for line in lines:
        text.textLine(line)
    pdf.drawText(text)
    pdf.save()
    return path


class PublicWorkflowTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.api = DesktopApi()

    def dispatch(self, action, payload=None):
        response = self.api.dispatch(action, payload)
        self.assertTrue(response["ok"], response.get("message"))
        return response["state"]

    def generate(self):
        with patch("app.package_service.desktop_output_root", return_value=self.root):
            return self.dispatch("generate", {"warnings_confirmed": True})["result"]

    def test_self_drive_without_payment_or_attachments(self):
        self.dispatch("self_drive", {"names": "示例出差人"})
        self.dispatch("recognize")
        self.dispatch("patch", {
            "departure_city": "杭州", "destination": "宁波", "start_date": "2026-09-05",
            "end_date": "2026-09-06", "reason": "产品交流", "reimbursement_date": "2026-09-07",
        })
        state = self.dispatch("stage", {"stage": 3})
        self.assertTrue(state["preflight"]["ready"], state["preflight"]["blockers"])
        self.assertEqual(state["preflight"]["summary"]["payment_total"], "")
        result = self.generate()
        self.assertEqual(result["reimbursement_total"], "360.00")
        self.assertEqual(len(PdfReader(result["final_pdf"]).pages), 1)
        workbook = load_workbook(result["claim_xlsx"], read_only=True, data_only=True)
        try:
            self.assertEqual(workbook.active["D9"].value, "杭州")
            self.assertEqual(workbook.active["J9"].value, "宁波")
            self.assertEqual(workbook.active["AB15"].value, 360)
        finally:
            workbook.close()

    def test_train_lodging_custom_amounts_and_optional_approval(self):
        outward = sample_pdf(self.root / "去程_合成.pdf", [
            "铁路电子客票", "姓名：测试乘客 乘车日期：2026-09-05 时间：14:36",
            "杭州东站 → 南京南站 G915 二等座 票价 ¥120.00",
        ])
        inward = sample_pdf(self.root / "返程_合成.pdf", [
            "铁路电子客票", "姓名：测试乘客 乘车日期：2026-09-06 时间：15:38",
            "南京南站 → 杭州东站 G916 二等座 票价 ¥110.00",
        ])
        lodging = sample_pdf(self.root / "住宿_合成.pdf", [
            "电子发票 发票号码：10000000000000000001", "开票日期：2026年09月06日",
            "销售方名称：示例酒店", "价税合计（小写） ¥320.00",
        ])
        appendix = sample_pdf(self.root / "审批_合成.pdf", ["示例单位的自有审批附件"])
        self.api._controller.add_paths("transport_ticket", [outward, inward])
        self.api._controller.add_paths("lodging_invoice", [lodging])
        self.api._controller.add_paths("supporting_document", [appendix])
        self.dispatch("recognize")
        self.dispatch("confirm")
        self.dispatch("patch", {
            "department": "示例单位", "reason": "产品交流", "reimbursement_date": "2026-09-07",
            "allowance_adjusted": True, "allowance_mode": "total",
            "allowance_total": "100.25",
        })
        state = self.dispatch("stage", {"stage": 3})
        self.assertFalse(state["case"]["lodging_adjusted"])
        self.assertEqual(state["preflight"]["summary"]["lodging"], "320.00")
        self.dispatch("stage", {"stage": 2})
        self.dispatch("patch", {"lodging_adjusted": True, "lodging_reimbursement": "280.50"})
        state = self.dispatch("stage", {"stage": 3})
        self.assertTrue(state["preflight"]["ready"], state["preflight"]["blockers"])
        self.assertEqual(state["case"]["destination"], "南京")
        self.assertEqual(state["preflight"]["summary"]["lodging_actual"], "320.00")
        self.assertEqual(state["preflight"]["summary"]["reimbursement_total"], "610.75")
        self.assertFalse(self.api.dispatch("generate")["ok"])
        order = [item["id"] for item in state["preflight"]["material_order"]]
        self.assertEqual(order[-1], "supporting_documents")
        order = [order[-1], *order[:-1]]
        state = self.dispatch("reorder_materials", {"ids": order})
        self.assertEqual([item["id"] for item in state["preflight"]["material_order"]], order)
        result = self.generate()
        self.assertEqual(result["reimbursement_total"], "610.75")
        pages = PdfReader(result["final_pdf"]).pages
        self.assertGreaterEqual(len(pages), 4)
        self.assertIn("自有审批附件", pages[0].extract_text())
        manifest = json.loads(Path(result["manifest"]).read_text(encoding="utf-8"))
        self.assertEqual([item["id"] for item in manifest["materials"]], order)
        self.assertEqual(self.api._controller.output_path("claim_xlsx").suffix, ".xlsx")
        self.dispatch("stage", {"stage": 2})
        self.dispatch("patch", {"lodging_reimbursement": "320.01"})
        self.assertFalse(self.dispatch("stage", {"stage": 3})["preflight"]["ready"])
        self.dispatch("stage", {"stage": 2})
        self.dispatch("patch", {"lodging_reimbursement": "0"})
        state = self.dispatch("stage", {"stage": 3})
        self.assertEqual(state["preflight"]["summary"]["lodging"], "0.00")
        self.dispatch("stage", {"stage": 2})
        state = self.dispatch("patch", {"lodging_adjusted": False, "lodging_reimbursement": "0"})
        self.assertEqual(state["case"]["lodging_reimbursement"], "")
        state = self.dispatch("stage", {"stage": 3})
        self.assertEqual(state["preflight"]["summary"]["lodging"], "320.00")

    def test_allowance_modes_calculation_and_reset(self):
        self.dispatch("self_drive", {"names": "测试甲 测试乙"})
        self.dispatch("recognize")
        self.dispatch("patch", {
            "departure_city": "杭州", "destination": "宁波", "start_date": "2026-09-05",
            "end_date": "2026-09-06", "reason": "产品交流", "reimbursement_date": "2026-09-07",
        })
        cases = [
            ({}, "720.00"),
            ({"allowance_adjusted": True, "allowance_standard": "73.50"}, "294.00"),
            ({"allowance_standard": "0"}, "0.00"),
            ({"allowance_standard": ""}, "0.00"),
            ({"allowance_mode": "total", "allowance_total": "100.25"}, "100.25"),
            ({"allowance_total": "0"}, "0.00"),
            ({"allowance_total": ""}, "0.00"),
            ({"allowance_mode": "daily"}, "720.00"),
            ({"allowance_standard": "90"}, "360.00"),
            ({"allowance_adjusted": False}, "720.00"),
            ({"end_date": "2026-09-05"}, "360.00"),
        ]
        for values, expected in cases:
            with self.subTest(values=values):
                self.dispatch("stage", {"stage": 2})
                self.dispatch("patch", values)
                state = self.dispatch("stage", {"stage": 3})
                self.assertTrue(state["preflight"]["ready"], state["preflight"]["blockers"])
                self.assertEqual(state["preflight"]["summary"]["allowance"], expected)
                self.assertEqual(state["case"]["allowance"]["final_amount"], expected)
                self.assertFalse(state["case"]["allowance_standard"] and state["case"]["allowance_total"])

        self.dispatch("stage", {"stage": 2})
        self.dispatch("patch", {"allowance_adjusted": True, "allowance_mode": "total", "allowance_total": "45"})
        state = self.dispatch("patch", {"allowance_adjusted": False})
        self.assertEqual(state["case"]["allowance_standard"], "180")
        self.assertEqual(state["case"]["allowance_total"], "")
        state = self.dispatch("restart", {"confirmed": True})
        self.assertFalse(state["case"]["allowance_adjusted"])
        self.assertEqual(state["case"]["allowance_standard"], "180")

    def test_allowance_rejects_conflicting_values(self):
        response = self.api.dispatch("patch", {
            "allowance_adjusted": True, "allowance_standard": "180", "allowance_total": "100",
        })
        self.assertFalse(response["ok"])
        self.assertIn("仅可填写一项", response["message"])
        self.assertFalse(self.api._controller.case["allowance_adjusted"])
        self.assertFalse(self.api.dispatch("patch", {"allowance_mode": "invalid"})["ok"])

    def test_allowance_rejects_negative_amounts(self):
        self.dispatch("self_drive", {"names": "测试甲"})
        self.dispatch("recognize")
        self.dispatch("patch", {
            "departure_city": "杭州", "destination": "宁波", "start_date": "2026-09-05",
            "end_date": "2026-09-06", "reason": "产品交流",
        })
        for values in (
            {"allowance_adjusted": True, "allowance_standard": "-1"},
            {"allowance_mode": "total", "allowance_total": "-1"},
        ):
            self.dispatch("stage", {"stage": 2})
            self.dispatch("patch", values)
            self.assertFalse(self.dispatch("stage", {"stage": 3})["preflight"]["ready"])
