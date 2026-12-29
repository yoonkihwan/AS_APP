"""미사용 화면 정리 후에도 데이터와 기존 조회 경로를 보호한다."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import NoReverseMatch, reverse

from hr_app.models import AttendanceRecord
from mark_legacy_data import run
from master_data.models import Brand, Company, OutsourceCompany, Tool

from .models import Inventory, InventoryBatch, OutboundBatch


class CleanupTests(TestCase):
    """정리한 URL과 과거 데이터 이관 도구의 기본 동작을 검증한다."""

    def test_retired_routes_do_not_allow_writes(self):
        """기존 직원 세션으로도 폐기한 전용 페이지나 저장 경로에 접근할 수 없다."""
        user = get_user_model().objects.create_superuser("manager")
        self.client.force_login(user)
        record = AttendanceRecord.objects.create(user=user, date=date(2026, 1, 1))
        for url in ["/hr/", "/hr/api/calendar/", "/hr/hr_app/calendar/", "/inventory/barcode-manage/"]:
            self.assertEqual(self.client.get(url).status_code, 404)
        for action in ["inbound", "outbound"]:
            result = self.client.post(f"/inventory/barcode-api/{action}/", {"serial": "SN-1"})
            self.assertEqual(result.status_code, 404)
        with self.assertRaises(NoReverseMatch):
            reverse("admin:api_parts_for_tool", args=[1])
        self.assertTrue(AttendanceRecord.objects.filter(pk=record.pk).exists())
        self.assertFalse(Inventory.all_objects.exists())

    def test_legacy_script_default_is_read_only(self):
        """과거 배포 명령을 다시 실행해도 현재 재고가 구 이력으로 이동하지 않는다."""
        day = date(2026, 1, 1)
        supplier = OutsourceCompany.objects.create(name="공급사")
        batch = InventoryBatch.objects.create(inbound_date=day, supplier=supplier)
        Inventory.objects.create(
            tool=Tool.objects.create(brand=Brand.objects.create(name="시험"), model_name="M-1"),
            date=day, supplier=supplier, batch=batch, serial="SN-1",
        )
        OutboundBatch.objects.create(release_company=Company.objects.create(name="납품처"), release_date=day)
        self.assertEqual(run(), {"재고 이력": 1, "입고 묶음": 1, "출고 묶음": 1})
        self.assertEqual(Inventory.objects.get().serial, "SN-1")
        self.assertFalse(InventoryBatch.objects.get().is_legacy)
        self.assertFalse(OutboundBatch.objects.get().is_legacy)
