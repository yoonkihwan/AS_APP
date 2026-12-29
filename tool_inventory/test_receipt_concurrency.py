"""PostgreSQL에서 서로 다른 작업자의 동시 입고를 실제 DB 연결 두 개로 재현한다."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.db import connection, connections
from django.test import Client, TransactionTestCase
from django.urls import reverse

from master_data.models import Brand, OutsourceCompany, Tool

from . import operations
from .models import Inventory, InventoryBatch


@skipUnless(connection.vendor == "postgresql", "실제 트랜잭션 잠금 검사는 PostgreSQL에서 실행합니다.")
class ReceiptConcurrencyTests(TransactionTestCase):
    """동일한 장비 두 대를 순서만 바꿔 동시에 등록할 때 한 묶음만 저장해야 한다."""

    def test_concurrent_submissions_keep_one_batch(self):
        """두 요청이 모두 양식 검사를 마친 뒤 잠금과 최종 중복 검사부터 경쟁하게 한다."""
        supplier = OutsourceCompany.objects.create(name="시험 입고처")
        tool = Tool.objects.create(brand=Brand.objects.create(name="시험"), model_name="드릴")
        url = reverse("tool_admin:tool_inventory_inventorybatch_add")
        data = {
            "inbound_date": "2026-04-01",
            "supplier": supplier.pk,
            "inventories-TOTAL_FORMS": 1,
            "inventories-INITIAL_FORMS": 0,
            "inventories-0-brand": tool.brand_id,
            "inventories-0-tool": tool.pk,
        }
        clients = [Client(), Client()]
        for index, client in enumerate(clients):
            client.force_login(get_user_model().objects.create_user(f"worker_{index}", is_staff=True))
        ready = Barrier(2, timeout=15)
        lock = operations.lock_receipt_serials

        def lock_together(items):
            """트랜잭션 두 개가 함께 도착할 때까지 기다린 다음 실제 잠금을 획득한다."""
            ready.wait()
            lock(items)
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) FROM pg_locks "
                    "WHERE pid = pg_backend_pid() AND locktype = 'advisory' AND granted"
                )
                self.assertEqual(cursor.fetchone()[0], 2)

        def submit(client, serials):
            """작업자별 연결로 등록 양식을 제출한 다음 해당 스레드의 연결을 정리한다."""
            try:
                response = client.post(url, {**data, "inventories-0-serial": serials})
                self.assertEqual(response.status_code, 302)
                return [str(msg) for msg in get_messages(response.wsgi_request)]
            finally:
                connections.close_all()

        with patch.object(operations, "lock_receipt_serials", lock_together):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(submit, clients, ["SN-A, SN-B", "sn-b, sn-a"]))
        messages = [msg for result in results for msg in result]
        self.assertEqual(sum("입고 등록이 완료" in msg for msg in messages), 1)
        self.assertEqual(sum("입고 등록 실패" in msg for msg in messages), 1)
        self.assertEqual(InventoryBatch.objects.count(), 1)
        self.assertEqual(
            list(Inventory.objects.order_by("serial").values_list("serial", flat=True)),
            ["SN-A", "SN-B"],
        )
