"""입고 묶음 수정의 일괄 저장·취소와 입출고 양식의 삭제 행 처리를 검사한다."""

from datetime import date
from unittest.mock import patch

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from master_data.models import Brand, Company, OutsourceCompany, Tool

from .models import Inventory, InventoryBatch, OutboundBatch
from .operations import lock_receipt_serials


class ReceiptEditTests(TestCase):
    """진짜 관리자 인라인의 기존 행·추가 행·삭제 요청을 조합해 검증한다."""

    @classmethod
    def setUpTestData(cls):
        """가상 입고처 두 곳과 한 품목을 준비한다."""
        cls.worker = get_user_model().objects.create_user("receipt_worker", is_staff=True)
        cls.first = OutsourceCompany.objects.create(name="이전 공급처")
        cls.second = OutsourceCompany.objects.create(name="새 공급처")
        cls.tool = Tool.objects.create(brand=Brand.objects.create(name="시험"), model_name="드릴")
        cls.batch = InventoryBatch.objects.create(inbound_date=date(2026, 1, 1), supplier=cls.first)
        cls.original = Inventory.objects.create(
            tool=cls.tool, supplier=cls.first, date=cls.batch.inbound_date, batch=cls.batch, serial="OLD-1"
        )
        cls.original.refresh_from_db()

    def setUp(self):
        """일반 작업자의 권한으로 입고 화면을 사용한다."""
        self.client.force_login(self.worker)

    def submit(self, existing, extra):
        """입고일과 입고처를 바꾸고 기존 행과 새 행을 함께 제출한다."""
        if existing:
            url = reverse("tool_admin:tool_inventory_inventorybatch_change", args=[self.batch.pk])
        else:
            url = reverse("tool_admin:tool_inventory_inventorybatch_add")
        data = {
            "inbound_date": "2026-04-01",
            "supplier": self.second.pk,
            "inventories-TOTAL_FORMS": len(existing) + len(extra),
            "inventories-INITIAL_FORMS": len(existing),
        }
        for index, fields in enumerate(existing + extra):
            if fields:
                fields = {"brand": self.tool.brand_id, "tool": self.tool.pk, **fields}
            data.update({f"inventories-{index}-{key}": value for key, value in fields.items()})
        return self.client.post(url, data)

    def test_duplicate_does_not_commit_header_or_delete_existing_row(self):
        """수정 중 새 행끼리 중복되면 기존 장비 삭제와 입고일·입고처 변경도 취소한다."""
        response = self.submit(
            [{"id": self.original.pk, "serial": "OLD-1", "DELETE": "on"}],
            [{"serial": "NEW-1"}, {"serial": "new-1"}],
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(any("배치 내 중복" in str(msg) for msg in get_messages(response.wsgi_request)))
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.supplier, self.first)
        self.assertEqual(self.batch.inbound_date, date(2026, 1, 1))
        self.assertEqual(self.batch.inventories.get(), self.original)
        self.assertFalse(LogEntry.objects.filter(user=self.worker).exists())

    def test_deleted_new_row_and_blank_extra_are_not_received(self):
        """새 행의 삭제 체크와 입력하지 않은 여분 행은 모두 건너뛴다."""
        response = self.submit([], [{"serial": "NEW-1"}, {"serial": "IGNORED", "DELETE": "on"}, {}])
        self.assertEqual(response.status_code, 302)
        batch = InventoryBatch.objects.get(supplier=self.second)
        self.assertEqual(batch.inventories.get().serial, "NEW-1")

    def test_deleted_only_receipt_does_not_leave_an_empty_batch(self):
        """신규 행 전체를 삭제하면 빈 입고 묶음을 남기지 않는다."""
        response = self.submit([], [{"serial": "IGNORED", "DELETE": "on"}])
        self.assertEqual(response.status_code, 302)
        self.assertFalse(InventoryBatch.objects.filter(supplier=self.second).exists())

    def test_deleted_new_outbound_row_is_ignored(self):
        """출고에서도 새 행의 삭제를 선택하면 나머지 행만 실물과 연결한다."""
        customer = Company.objects.create(name="시험 출고처")
        response = self.client.post(reverse("tool_admin:tool_inventory_outboundbatch_add"), {
            "release_date": "2026-04-02",
            "release_company": customer.pk,
            "tickets-TOTAL_FORMS": 2,
            "tickets-INITIAL_FORMS": 0,
            "tickets-0-brand": self.tool.brand_id,
            "tickets-0-tool": self.tool.pk,
            "tickets-0-quantity": 1,
            "tickets-1-brand": self.tool.brand_id,
            "tickets-1-tool": self.tool.pk,
            "tickets-1-quantity": 1,
            "tickets-1-DELETE": "on",
        })
        self.assertEqual(response.status_code, 302)
        ticket = OutboundBatch.objects.get().tickets.get()
        self.assertEqual(ticket.inventories.get(), self.original)

    def test_unchanged_unnumbered_row_keeps_id_and_inherits_header(self):
        """기존 무시리얼 장비에는 체크박스를 다시 누르지 않아도 새 입고일과 입고처가 반영된다."""
        self.original.serial = None
        self.original.save(update_fields=["serial"])
        response = self.submit([{"id": self.original.pk, "serial": ""}], [])
        self.assertEqual(response.status_code, 302)
        item = self.batch.inventories.get()
        self.assertEqual(item.pk, self.original.pk)
        self.assertIsNone(item.serial)
        self.assertEqual(item.supplier, self.second)
        self.assertEqual(item.date, date(2026, 4, 1))

    def test_new_serial_is_required_unless_explicitly_unnumbered(self):
        """기존 무시리얼 행의 예외가 신규 장비에 적용되지 않는다."""
        response = self.submit([], [{"serial": ""}])
        self.assertContains(response, "시리얼 번호를 입력하거나")
        self.assertFalse(InventoryBatch.objects.filter(supplier=self.second).exists())

    def test_serial_cannot_be_cleared_accidentally(self):
        """시리얼이 있던 장비는 번호를 지우는 것만으로 무시리얼 장비로 바뀌지 않는다."""
        response = self.submit([{"id": self.original.pk, "serial": ""}], [])
        self.assertContains(response, "시리얼 번호를 입력하거나")
        self.assertEqual(self.batch.inventories.get().serial, "OLD-1")

    @patch("tool_inventory.operations.connection")
    def test_only_distinct_normalized_serials_are_locked_in_order(self, database):
        """번호 없는 장비는 잠금을 생략하고 같은 번호는 정규화 후 오름차순으로 한 번만 잠근다."""
        database.vendor = "postgresql"
        database.in_atomic_block = True
        lock_receipt_serials([Inventory(serial=None), Inventory(serial=" ")])
        database.cursor.assert_not_called()
        lock_receipt_serials([Inventory(serial=sn) for sn in (" sn-b, ", None, "SN-A", "SN-B", "")])
        calls = database.cursor.return_value.__enter__.return_value.execute.call_args_list
        self.assertEqual(
            [call.args[1][0] for call in calls],
            ["tool_inventory:receipt:SN-A", "tool_inventory:receipt:SN-B"],
        )
