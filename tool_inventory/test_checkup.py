"""복원 DB 점검의 집계 범위, 읽기 전용 동작과 출력 정보 제한을 검증한다."""

import json
from datetime import date
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext

from master_data.models import Brand, Company, OutsourceCompany, Tool

from .management.commands import inventory_checkup
from .models import Inventory, InventoryBatch, OutboundBatch, OutboundTicket, TodoItem
from .operations import cancel_outbound


class InventoryCheckupTests(TransactionTestCase):
    """관리 명령이 자체 읽기 전용 트랜잭션을 열도록 최상위에서 실행한다."""

    def setUp(self):
        """출력에 노출되면 안 되는 가상의 이름·품목·거래처를 준비한다."""
        self.supplier = OutsourceCompany.objects.create(name="가상입고처")
        self.customer = Company.objects.create(name="가상출고처")
        self.tool = Tool.objects.create(brand=Brand.objects.create(name="가상브랜드"), model_name="가상품목")
        self.day = date(2026, 4, 1)

    def run_check(self, *args) -> str:
        """표준 출력만 반환하고 별도 경로로 원본 정보가 출력되지 않는지 확인한다."""
        output, errors = StringIO(), StringIO()
        call_command("inventory_checkup", *args, stdout=output, stderr=errors)
        self.assertEqual(errors.getvalue(), "")
        return output.getvalue()

    def add_item(self, serial, **fields) -> Inventory:
        """현재와 과거 재고 대조용 실물을 한 대씩 만든다."""
        return Inventory.all_objects.create(
            date=self.day, supplier=self.supplier, tool=self.tool, serial=serial, **fields
        )

    def test_distinct_scopes_and_cancellation_history(self):
        """같은 번호가 구 이력·출고 이력에 있어도 현행 재고의 중복으로 세지 않는다."""
        batch = InventoryBatch.objects.create(inbound_date=self.day, supplier=self.supplier)
        old_batch = InventoryBatch.objects.create(
            inbound_date=self.day, supplier=self.supplier, is_legacy=True
        )
        self.add_item("HIDDEN-123", batch=old_batch, is_legacy=True)
        self.add_item("HIDDEN-123", is_legacy=True, status="출고")
        self.add_item(None, batch=batch)
        self.add_item("", batch=batch)
        released = {
            "batch": batch, "status": "출고", "release_date": self.day, "release_company": self.customer,
        }
        current = self.add_item("HIDDEN-123", **released)
        canceled = self.add_item("RETURN-1", **released)
        shipment = OutboundBatch.objects.create(release_date=self.day, release_company=self.customer)
        ticket = OutboundTicket.objects.create(batch=shipment, tool=self.tool, quantity=2)
        ticket.inventories.add(current, canceled)
        cancel_outbound(Inventory.objects.filter(pk=canceled.pk))
        self.add_item("HIDDEN-123", batch=batch)
        TodoItem.objects.create(title="표시금지할일")
        TodoItem.objects.create(title="표시금지완료", is_done=True)

        text = self.run_check()
        encoded = self.run_check("--json")
        for value in ["가상", "표시금지", "HIDDEN-123", "RETURN-1", str(current.pk), str(self.day)]:
            self.assertNotIn(value, text + encoded)
        self.assertIn("[현행]", text)
        self.assertIn("[구 이력]", text)
        report = json.loads(encoded)
        self.assertEqual(report["현행"]["전체 이력"], 5)
        self.assertEqual(report["현행"]["재고 수량"], 4)
        self.assertEqual(report["현행"]["재고 품목 수"], 1)
        self.assertEqual(report["현행"]["시리얼 없는 재고"], 2)
        self.assertEqual(report["현행"]["출고 수량"], 1)
        self.assertEqual(report["현행"]["출고 행"], 1)
        self.assertEqual(report["구 이력"]["전체 이력"], 2)
        self.assertEqual(report["구 이력"]["입고 묶음"], 1)
        self.assertEqual(report["구 이력"]["재고 수량"], 1)
        self.assertEqual(report["구 이력"]["출고 수량"], 1)
        self.assertEqual(report["공유 할 일"], {"전체": 2, "미완료": 1})
        self.assertEqual(report["현행 확인 필요"], {})

    def test_warnings_only_count_and_never_repair_data(self):
        """중복 번호와 누락된 이력을 집계하되 비정상 상태를 그대로 보존한다."""
        self.add_item("PRIVATE-1")
        second = self.add_item(None)
        # 과거 자료에 대소문자·여백이 남은 상황을 모델의 신규 저장 정규화 없이 재현한다.
        Inventory.objects.filter(pk=second.pk).update(serial=" private-1, ")
        self.add_item("PRIVATE-1", release_date=self.day)
        self.add_item("MISSING-1", status="출고")
        self.add_item("MISSING-2", status="임시상태")
        batch = OutboundBatch.objects.create(release_date=self.day, release_company=self.customer)
        OutboundTicket.objects.create(batch=batch, tool=self.tool, quantity=2)
        InventoryBatch.objects.create(inbound_date=self.day, supplier=self.supplier)
        with CaptureQueriesContext(connection) as queries:
            output = self.run_check("--json")
        for query in queries:
            self.assertNotRegex(query["sql"].upper(), r"\b(INSERT|DELETE|UPDATE|ALTER|DROP|TRUNCATE)\b")
        for value in ["PRIVATE", "private", "MISSING", "임시상태"]:
            self.assertNotIn(value, output)
        self.assertEqual(json.loads(output)["현행 확인 필요"], {
            "알 수 없는 상태": 1,
            "재고 중복 시리얼 종류": 1,
            "출고일 누락": 1,
            "출고처 누락": 1,
            "출고 정보가 남은 재고": 1,
            "출고 행 미연결 장비": 1,
            "수량과 연결 장비 수가 다른 출고 행": 1,
            "장비가 없는 입고 묶음": 1,
        })
        self.assertEqual(Inventory.objects.get(pk=second.pk).serial, " private-1, ")
        self.assertEqual(Inventory.objects.count(), 5)

    def test_read_only_and_failure_do_not_disclose_database_details(self):
        """조회 실패 시에도 읽기 제한이 복원되며 예외 원문이나 부분 합계가 출력되지 않는다."""
        def fail_during_read():
            """실제 DB에서 읽기 전용 상태를 확인한 직후 임의의 접속 오류를 낸다."""
            with connection.cursor() as cursor:
                if connection.vendor == "postgresql":
                    cursor.execute("SHOW transaction_read_only")
                    self.assertEqual(cursor.fetchone()[0], "on")
                    cursor.execute("SHOW transaction_isolation")
                    self.assertEqual(cursor.fetchone()[0], "repeatable read")
                else:
                    cursor.execute("PRAGMA query_only")
                    self.assertEqual(cursor.fetchone()[0], 1)
            raise DatabaseError("가상경로/표시금지")

        output, errors = StringIO(), StringIO()
        with patch.object(inventory_checkup, "collect_counts", fail_during_read):
            with self.assertRaisesMessage(CommandError, "재고 조회 실패") as caught:
                call_command("inventory_checkup", stdout=output, stderr=errors)
        self.assertNotIn("표시금지", str(caught.exception))
        self.assertEqual(output.getvalue() + errors.getvalue(), "")
        self.add_item(None)
