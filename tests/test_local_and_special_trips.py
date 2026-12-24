import json
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from app.case_file import compile_case
from app.desktop_ui import DesktopController, allowance_display
from app.package_service import MAPPING, preflight_case
from app.travel_claim import build_travel_claim


class TripAllowanceTests(unittest.TestCase):
    def setUp(self):
        self.controller = DesktopController()
        self.controller.local_trip("测试甲 测试乙")
        self.controller.recognize()
        self.controller.patch_form(dict(reason="现场核查", department="测试", contact="123",
                                        start_date="2026-05-06"))
        self.case = self.controller.case

    def test_local_without_attachments(self):
        self.controller.change_stage(3)
        state = self.controller.state()
        self.assertTrue(state["preflight"]["ready"], state["preflight"]["blockers"])
        self.assertEqual(state["case"]["allowance"]["final_amount"], "160.00")
        self.assertEqual(state["preflight"]["summary"]["reimbursement_total"], "160.00")
        ids = {item["id"] for item in state["preflight"]["material_order"]}
        self.assertFalse(ids & {"card_receipts", "transport_tickets", "lodging_invoices"})
        claim = compile_case(self.case)["claim"]
        self.assertEqual(claim["line_items"][0]["allowance_days"], 1)
        self.assertEqual(claim["allowance_standard"], "80.00")
        self.assertEqual(claim["start_date"], claim["end_date"])

    def test_official_car_can_be_changed_before_generation(self):
        self.controller.local_trip("测试甲 测试乙", "official")
        self.controller.recognize()
        self.controller.change_stage(3)
        state = self.controller.state()
        self.assertEqual(state["case"]["allowance"]["final_amount"], "80.00")
        self.assertEqual(state["preflight"]["summary"]["reimbursement_total"], "80.00")
        claim = compile_case(self.controller.case)["claim"]
        self.assertEqual(claim["allowance_standard"], "40.00")
        self.assertEqual(claim["line_items"][0]["vehicle"], "公车")
        self.controller.patch_form({"local_vehicle": "none"})
        self.assertEqual(self.controller.state()["case"]["allowance"]["final_amount"], "160.00")
        with self.assertRaises(ValueError):
            self.controller.patch_form({"local_vehicle": "unknown"})
        self.controller.clear_local()
        self.assertEqual(self.controller.case["allowance_standard"], "180")

    def test_local_one_day_only(self):
        self.case["end_date"] = "2026-05-07"
        with self.assertRaisesRegex(ValueError, "当天"):
            compile_case(self.case)

    def add_tickets(self):
        self.case.update(transport_kind="train", journeys=[dict(
            departure_month=5, departure_day=6, arrival_month=5, arrival_day=6,
            departure_place="东站", arrival_place="西站", person_count=1,
            vehicle="火车", traffic_amount="30.00")],
            transport_records=[dict(passenger_name="测试甲", travel_time="2026-05-06T08:00", amount="30.00")])

    def test_local_ticket_for_one_traveller_does_not_drop_the_other(self):
        self.add_tickets()
        self.assertEqual(compile_case(self.case)["derived"]["reimbursement_total"], "190.00")
        self.controller.patch_form({"local_vehicle": "official"})
        self.case = self.controller.case
        self.assertEqual(compile_case(self.case)["derived"]["reimbursement_total"], "110.00")
        self.case["transport_records"][0]["travel_time"] = "2026-05-07T09:00"
        self.assertFalse(preflight_case(self.case)["ready"])

    def test_separate_dates_exclude_fees_and_count_same_day_once(self):
        self.add_tickets()
        self.case.update(local_trip=False, special_trip=True, special_dates_confirmed=True,
                         special_events=["itinerary_adjustment"], special_position="职员",
                         special_reason="行程调整", end_date="2026-05-09", allowance_standard="180")
        self.case["transport_records"].extend([
            dict(passenger_name="测试甲", travel_time="2026-05-06T14:00", amount=0),
            dict(passenger_name="测试甲", travel_time="2026-05-09T14:00", expense_type="refund_fee", amount=0),
            dict(passenger_name="测试乙", travel_datetime="2026-05-06T18:00", ticket_total=0),
            dict(passenger_name="测试乙", travel_time="2026-05-09T10:00", amount=0),
        ])
        compiled = compile_case(self.case)
        self.assertEqual(compiled["claim"]["allowance_days_by_person"], {"测试甲": 1, "测试乙": 4})
        self.assertEqual(compiled["derived"]["allowance"], "900.00")
        self.assertEqual(compiled["claim"]["line_items"][0]["allowance_amount"], "900.00")
        self.assertEqual(allowance_display(self.case)["final_amount"], "900.00")

    def test_mixed_days_preserve_bilingual_header_and_count_each_person_once(self):
        self.add_tickets()
        row = self.case["journeys"][0]
        self.case.update(local_trip=False, special_trip=True, special_dates_confirmed=True,
                         special_events=["itinerary_adjustment"], special_position="职员",
                         special_reason="行程调整", end_date="2026-05-09", allowance_standard="180",
                         journeys=[dict(row, person_count=2, passenger_names=["测试甲", "测试乙"]),
                                   dict(row, passenger_names=["测试甲"], traffic_amount=0),
                                   dict(row, passenger_names=["测试乙"], traffic_amount=0,
                                        departure_day=9, arrival_day=9)])
        self.case["transport_records"].extend([
            dict(passenger_name="测试乙", travel_time="2026-05-06T08:00", amount=0),
            dict(passenger_name="测试乙", travel_time="2026-05-09T10:00", amount=0),
        ])
        claim = compile_case(self.case)["claim"]
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "claim.json"
            output = Path(folder) / "claim.xlsx"
            source.write_text(json.dumps(claim), encoding="utf-8")
            build_travel_claim(MAPPING, source, output)
            sheet = load_workbook(output, data_only=True).active
            self.assertEqual(sheet["W7"].value, "天数 DAYS")
            self.assertFalse(sheet["W9"].value)
            self.assertEqual([sheet[a].value for a in ("AY5", "W10", "W11")], [4, 1, 4])
            self.assertEqual([sheet[a].value for a in ("AB10", "AB11", "AB15")], [180, 720, 900])
