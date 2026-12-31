"""두 담당자가 동일한 납품·AS 묶음을 동시에 확인해도 한 장만 기록되는지 검사한다."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection, connections
from django.test import TransactionTestCase
from django.utils import timezone

from .billing import record_invoice
from .completed import completed_rows
from .demo_closing import seed_closing_examples
from .demo_data import seed_examples
from .models import InvoiceBatch, InvoiceEntry


@skipUnless(connection.vendor == "postgresql", "독립 연결 잠금은 PostgreSQL에서 검사한다.")
class BillingRaceTests(TransactionTestCase):
    """같은 확인 화면에서 두 명이 승인번호 없이 저장하는 상황을 재현한다."""

    def test_concurrent_entry(self):
        """행 순서가 달라도 견적과 티켓을 같은 순서로 잠가 대기하고 기존 선택을 재검증한다."""
        users = [get_user_model().objects.create_user(f"billing-{i}") for i in range(2)]
        seed_examples(users[0])
        seed_closing_examples(users[0])
        tokens = [row.token for row in completed_rows() if row.billable]
        waiting = Barrier(2, timeout=12)

        def submit(index):
            """스레드마다 자체 연결로 선택한 전체를 저장한다."""
            try:
                connection.ensure_connection()
                waiting.wait()
                record_invoice(tokens if index else tokens[::-1], timezone.localdate(), "", users[index])
                return True
            except ValidationError as error:
                self.assertIn("내역이 변경", error.messages[0])
                return False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(submit, [0, 1]), [True, False])
        self.assertEqual(InvoiceBatch.objects.count(), 1)
        self.assertEqual(InvoiceEntry.objects.filter(active=True).count(), 2)
