"""조회 전용 목록과 원거래의 합계, 실제 입고와 마감 상태가 일치하는지 검증한다."""

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .billing import record_invoice
from .completed import completed_rows
from .demo_closing import seed_closing_examples
from .demo_data import seed_examples
from .models import PurchaseOrder, Quote, Receipt, Statement, StatementLine


class ListingTests(TestCase):
    """두 매입처의 부분 입고와 다른 업체의 납품 완료 건을 같은 페이지에 놓는다."""

    @classmethod
    def setUpTestData(cls):
        """실제 거래가 없는 임시 DB에서 가상 내역만 사용한다."""
        cls.user = get_user_model().objects.create_superuser("listing_user")
        seed_examples(cls.user)
        seed_closing_examples(cls.user)
        cls.complete = Statement.objects.get().quote
        cls.partial = Quote.objects.filter(orders__isnull=False).distinct().get()

    def setUp(self):
        """테스트마다 새 세션에서 메뉴를 연다."""
        self.client.force_login(self.user)

    def _load(self, name: str, **params) -> dict[int, Quote]:
        """세션·사이드바와 별도로 실제 목록 렌더링에 쓴 납품 SQL만 센다."""
        with CaptureQueriesContext(connection) as queries:
            page = self.client.get(reverse("delivery:" + name), params)
        self.assertEqual(page.status_code, 200)
        sql = [q["sql"] for q in queries if 'FROM "delivery_' in q["sql"]]
        # 페이지 수·견적·품목 각 1회. 상태 등록도 발주·입고·명세·확인 내역을 각각 한 번만 읽는다.
        self.assertLessEqual(len(sql), 3 if name == "quotes" else 9)
        return {q.pk: q for q in page.context["page"]}

    def test_list_totals_and_filters(self):
        """금액과 상태 표시가 동일하고 등록 화면의 기존 검색 링크도 동작한다."""
        day = timezone.localdate()
        tokens = [row.token for row in completed_rows() if row.billable]
        record_invoice(tokens, day.isoformat(), "", self.user)
        drafts = self._load("quotes")
        status = self._load("status")
        self.assertEqual(len(drafts), len(status) + 1)
        for pk, row in status.items():
            self.assertEqual((row.total, row.state), (drafts[pk].total, drafts[pk].state))
        self.assertTrue(status[self.complete.pk].tax_complete)
        self.assertEqual(status[self.complete.pk].billed_date, day)
        self.assertEqual(set(self._load("quotes", tax="yes")), {self.complete.pk})
        self.assertEqual(set(self._load("status", q=self.partial.number)), {self.partial.pk})

    def test_remaining_after_cancellations(self):
        """한 발주 안에서 한 품목의 입고만 취소해도 그 발주는 미완료로 표시한다."""
        pk = self.partial.pk
        first = self._load("status")[pk]
        self.assertEqual((first.incoming, first.waiting, first.can_issue), (1, True, True))
        issued = Statement.objects.create(quote=self.partial, created_by=self.user)
        for line in self.partial.lines.all():
            StatementLine.objects.create(statement=issued, quote_line=line, quantity=line.issuable)
        self.assertFalse(self._load("status")[pk].can_issue)
        issued.cancelled_at = timezone.now()
        issued.save()
        receipt = Receipt.objects.filter(line__order__supplier_name="공급사 B").first()
        receipt.cancelled_at = timezone.now()
        receipt.save()
        changed = self._load("status")[pk]
        self.assertEqual((changed.incoming, changed.can_issue), (0, True))
        PurchaseOrder.objects.filter(supplier_name="공급사 C").update(cancelled_at=timezone.now())
        remaining = self._load("status")[pk]
        self.assertEqual(remaining.orders.count(), 1)
        self.assertTrue(remaining.need_order)
