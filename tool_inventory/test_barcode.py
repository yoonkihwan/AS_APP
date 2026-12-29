"""작업자 스캔, 구 Windows 실행 파일과 퀵 리포트의 호환성을 확인한다."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from master_data.models import Brand, OutsourceCompany, Tool

from .models import Inventory


class BarcodeTests(TestCase):
    """운영 장비와 분리된 가상 품목으로 바코드 조회와 화면 선택을 검증한다."""

    @classmethod
    def setUpTestData(cls):
        """재고·출고·구 이력에 각각 다른 시리얼을 준비한다."""
        cls.staff = get_user_model().objects.create_user("worker", is_staff=True)
        cls.tool = Tool.objects.create(brand=Brand.objects.create(name="시험"), model_name="M-101")
        cls.master = f"TOOL-{cls.tool.brand_id}-{cls.tool.pk}"
        supplier = OutsourceCompany.objects.create(name="공급사")
        for serial, status, legacy in [
            ("S+1", "재고", False), ("S2", "출고", False), ("S3", "재고", True)
        ]:
            Inventory.all_objects.create(
                serial=serial, status=status, is_legacy=legacy, date=date(2026, 1, 1),
                tool=cls.tool, supplier=supplier,
            )
        cls.lookup = reverse("tool_admin:barcode_api_lookup")
        cls.info = reverse("tool_admin:barcode_api_tool_info")
        cls.inbound = reverse("tool_admin:tool_inventory_inventorybatch_add")
        cls.outbound = reverse("tool_admin:tool_inventory_outboundbatch_add")

    def test_only_active_staff_see_inventory(self):
        """비로그인 및 일반 회원은 품목이나 시리얼 정보를 열람할 수 없다."""
        member = get_user_model().objects.create_user("member")
        for user in (None, member):
            if user:
                self.client.force_login(user)
            for url, params in [(self.lookup, {"serial": "S+1"}), (self.info, {"tool_id": self.tool.pk})]:
                response = self.client.get(url, params)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json(), {"success": False})

    def test_windows_probe_is_constant_and_does_not_disclose_stock(self):
        """구 EXE가 로그인 쿠키 없이 보내는 사전 요청은 항상 같은 응답을 받는다."""
        for serial in ("M-101", "S+1", "S2", "S3", "NEW"):
            response = self.client.get(self.lookup, {"serial": serial}, HTTP_USER_AGENT="BarcodeAgent")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"success": False, "requires_login": True})
            self.assertIn("no-store", response["Cache-Control"])
        # 실제 Windows 프로그램은 found가 없으면 이 경로를 브라우저로 연다.
        page = self.client.get(self.inbound, {"serial": "S+1"})
        self.assertEqual(page.status_code, 302)
        self.assertIn("/inventory/login/?next=", page.url)

    def test_authenticated_windows_route(self):
        """로그인 후 재고는 출고로, 모델 코드는 품목 선택으로, 그 외는 입고로 연결한다."""
        self.client.force_login(self.staff)
        self.assertRedirects(self.client.get(self.inbound, {"serial": "s+1"}), self.outbound + "?serial=S%2B1")
        self.assertRedirects(
            self.client.get(self.inbound, {"serial": "M-101"}),
            self.inbound + "?initial_master=" + self.master,
        )
        for serial in ("S2", "S3", "NEW"):
            self.assertEqual(self.client.get(self.inbound, {"serial": serial}).status_code, 200)
        self.assertEqual(Inventory.all_objects.count(), 3)

    def test_inventory_states_and_tool_master(self):
        """기존 모델명 판정과 현재 재고 판정을 구분하고 구 이력을 출고하지 않는다."""
        self.client.force_login(self.staff)
        for serial, stock in [("s+1", True), ("S2", False), ("S3", False)]:
            data = self.client.get(self.lookup, {"serial": serial}).json()
            self.assertTrue(data["found"])
            self.assertEqual(data["is_stock"], stock)
            self.assertEqual(data["tool_id"], self.tool.pk)
            self.assertEqual(data["serial"], serial.upper())
            self.assertNotIn("supplier_name", data)
        self.assertFalse(self.client.get(self.lookup, {"serial": "NEW"}).json()["found"])
        model = self.client.get(self.lookup, {"serial": "M101"}).json()
        self.assertTrue(model["is_tool_model"])
        self.assertEqual(model["brand_id"], self.tool.brand_id)
        info = self.client.get(self.info, {"tool_id": self.tool.pk}).json()
        self.assertEqual(info["brand_id"], self.tool.brand_id)
        self.assertEqual(self.client.get(self.info, {"tool_id": "invalid"}).status_code, 400)

    def test_print_sheet_and_quick_reports(self):
        """품목 바코드 값과 두 가지 퀵 리포트 PDF의 응답 형식을 확인한다."""
        self.client.force_login(self.staff)
        sheet = reverse("tool_admin:barcode_sheet")
        self.assertContains(self.client.get(reverse("tool_admin:index")), sheet)
        self.assertContains(self.client.get(sheet), f'data-value="{self.master}"')
        for report in ("dashboard_stock_pdf", "dashboard_history_pdf"):
            response = self.client.get(
                reverse(f"tool_admin:{report}"), {"start": "2026-01-01", "end": "2026-01-02"}
            )
            self.assertEqual(response["Content-Type"], "application/pdf")
            self.assertTrue(b"".join(response.streaming_content).startswith(b"%PDF-"))
