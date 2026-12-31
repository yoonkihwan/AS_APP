"""서로 다른 PostgreSQL 연결에서 같은 부분 발주 또는 입고를 동시에 기록한다."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection, connections
from django.http import QueryDict
from django.test import TransactionTestCase
from django.utils import timezone

from master_data.models import Company, OutsourceCompany

from .models import Item, Price, Quote, QuoteLine, Supplier
from .purchasing_service import (
    issue_orders, purchasing_quote, record_dispatch, record_receipts, revision,
)


@skipUnless(connection.vendor == "postgresql", "견적 행 잠금 검사는 PostgreSQL에서 실행합니다.")
class PurchasingConcurrencyTests(TransactionTestCase):
    """첫 저장 뒤에도 잔량이 충분해 단순 초과 검사로는 중복을 막을 수 없는 상황을 재현한다."""

    def setUp(self):
        """서로 다른 두 담당자가 같은 견적을 열어 둔 상태를 준비한다."""
        self.users = [get_user_model().objects.create_user(f"buyer-{n}") for n in range(2)]
        self.day = timezone.localdate()
        self.quote = Quote.objects.create(
            customer=Company.objects.create(name="고객사 A"), customer_name="고객사 A",
            quoted_on=self.day, issued_on=self.day, sent_on=self.day, confirmed_on=self.day,
            created_by=self.users[0],
        )
        item = Item.objects.create(name="필터", code="F-10")
        self.row = QuoteLine.objects.create(
            quote=self.quote, item=item, name=item.name, code=item.code, unit=item.unit,
            quantity=10, price=18000,
        )
        self.price = Price.objects.create(
            supplier=Supplier.objects.create(company=OutsourceCompany.objects.create(name="공급사 B")),
            item=item, amount=12000, effective_on=self.day,
        )

    def _submit_together(self, save, fields):
        """양쪽에서 본 수량은 같으며 제출 직전까지 기다렸다가 독립 연결로 저장한다."""
        data = QueryDict(mutable=True)
        data.update({"revision": revision(purchasing_quote(self.quote.pk)), **fields})
        ready = Barrier(2, timeout=15)

        def submit(user):
            """동시 저장 중 오래된 화면으로 판정한 요청만 정상 거절로 인정한다."""
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    process = cursor.fetchone()[0]
                ready.wait()
                save(self.quote.pk, data, user)
                return process, True
            except ValidationError as exc:
                self.assertIn("내역이 변경됐습니다", exc.messages[0])
                return process, False
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(submit, self.users))
        self.assertNotEqual(results[0][0], results[1][0])
        self.assertEqual(sum(saved for _, saved in results), 1)

    def test_simultaneous_partial_purchase_and_receipt(self):
        """견적 10개 중 발주 3개와 입고 1개를 반복 제출해도 이력은 각각 한 건이다."""
        self._submit_together(issue_orders, {
            "ordered_on": self.day.isoformat(), f"price_{self.row.pk}": str(self.price.pk),
            f"qty_{self.row.pk}": "3",
        })
        order = self.quote.orders.get()
        self.assertEqual(self.row.to_order, 7)
        dispatch = QueryDict(mutable=True)
        dispatch.update({
            "revision": revision(purchasing_quote(self.quote.pk)), "orders": str(order.pk),
            f"sent_{order.pk}": self.day.isoformat(),
        })
        record_dispatch(self.quote.pk, dispatch)
        line = order.lines.get()
        self._submit_together(record_receipts, {
            "received_on": self.day.isoformat(), "lines": str(line.pk), f"qty_{line.pk}": "1",
        })
        self.assertEqual(line.received, 1)
        self.assertEqual(line.receipts.count(), 1)
