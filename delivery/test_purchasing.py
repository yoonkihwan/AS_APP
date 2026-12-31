"""견적별 발주 잔량과 매입처별 발송·입고가 서로 섞이지 않는지 검증한다."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from master_data.models import Company, OutsourceCompany

from .models import (
    Item, OrderLine, Price, PurchaseOrder, Quote, QuoteLine, Receipt, Statement, Supplier,
)


class PurchasingTests(TestCase):
    """한 품목을 복수 공급사에 나누고 한 공급사에는 두 품목을 함께 발주한다."""

    @classmethod
    def setUpTestData(cls):
        """당일 기준 검증이 연도를 넘겨 실행해도 같은 가상 영업일을 구성한다."""
        cls.today = timezone.localdate()
        cls.day = cls.today - timedelta(days=2)
        cls.user = get_user_model().objects.create_user("buy-test", is_staff=True, is_superuser=True)
        cls.quote = Quote.objects.create(
            customer=Company.objects.create(name="고객사 A"), customer_name="고객사 A",
            quoted_on=cls.day, issued_on=cls.day, sent_on=cls.day, confirmed_on=cls.day,
            created_by=cls.user,
        )
        cls.purchase = reverse("delivery:purchase", args=[cls.quote.pk])
        cls.receipts = reverse("delivery:receipts", args=[cls.quote.pk])
        cls.b = Supplier.objects.create(
            company=OutsourceCompany.objects.create(name="공급사 B"), email="b@example.com",
            order_name="발주서용 B", contact="구매 담당자", terms="별도 협의",
        )
        cls.c = Supplier.objects.create(company=OutsourceCompany.objects.create(name="공급사 C"))
        cls.f = QuoteLine.objects.create(
            quote=cls.quote, item=Item.objects.create(name="필터", code="F-10"), name="필터",
            code="F-10", unit="EA", quantity=10, price=18000,
        )
        cls.n = QuoteLine.objects.create(
            quote=cls.quote, item=Item.objects.create(name="노즐", code="N-20"), name="노즐",
            code="N-20", unit="EA", quantity=2, price=30000,
        )
        cls.bf = Price.objects.create(
            item=cls.f.item, supplier=cls.b, supplier_code="BF-010", amount=12000, effective_on=cls.day,
        )
        cls.cf = Price.objects.create(
            item=cls.f.item, supplier=cls.c, supplier_code="CF-10", amount=12500, effective_on=cls.day,
        )
        cls.bn = Price.objects.create(
            item=cls.n.item, supplier=cls.b, supplier_code="BN-020", amount=21000, effective_on=cls.day,
        )

    def setUp(self):
        """권한이 있는 담당자로 각 화면을 연다."""
        self.client.force_login(self.user)

    def _revision(self, url):
        """실제 양식의 상태값으로 재전송과 최신 상태의 추가 입력을 구분한다."""
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.context["revision"]

    def _payload(self):
        """필터 6개는 보유하고 B에 필터와 노즐, C에 필터를 추가 발주한다."""
        return {
            "revision": self._revision(self.purchase), "ordered_on": self.day,
            "expected_on": self.today, "place": "본사 자재실",
            f"stock_{self.f.pk}": 6, f"price_{self.f.pk}": [self.bf.pk, self.cf.pk],
            f"qty_{self.f.pk}": [2, 2], f"price_{self.n.pk}": self.bn.pk, f"qty_{self.n.pk}": 2,
            f"show_{self.c.pk}": "on", f"memo_{self.b.pk}": "B에게만 전달",
        }

    def _orders(self):
        """매입처마다 별도 발주가 생성되는지 확인한다."""
        response = self.client.post(self.purchase, self._payload())
        self.assertRedirects(response, self.receipts)
        return self.quote.orders.get(supplier=self.b), self.quote.orders.get(supplier=self.c)

    def _send(self, *orders):
        """실제로 발송한 주문만 선택한다."""
        data = {
            "action": "send", "revision": self._revision(self.receipts),
            "orders": [order.pk for order in orders],
            **{f"sent_{order.pk}": self.day for order in orders},
        }
        self.assertRedirects(self.client.post(self.receipts, data), self.receipts)

    def _receive(self, *rows):
        """부분 입고 행을 선택하고 다음 입고일을 기록하는 양식을 만든다."""
        return {
            "action": "receive", "revision": self._revision(self.receipts),
            "lines": [row.pk for row in rows], **{f"qty_{row.pk}": 1 for row in rows},
            "received_on": self.today - timedelta(days=1), "next_on": self.today,
            "location": "본사 자재실", "memo": "입고 확인",
        }

    def test_split_purchase_and_partial_receipt(self):
        """B와 C에 나눈 91,000원 발주와 C의 미입고 한 개를 재발주 없이 처리한다."""
        b, c = self._orders()
        self.assertEqual((b.total, c.total), (66000, 25000))
        self.assertEqual((b.supplier_name, b.email, b.terms), ("발주서용 B", "b@example.com", "별도 협의"))
        self.assertEqual((b.show_price, c.show_price), (False, True))
        self.assertEqual((b.memo, c.memo), ("B에게만 전달", ""))
        self.assertEqual(b.lines.get(quote_line=self.f).supplier_code, "BF-010")
        self.assertEqual(OrderLine.objects.count(), 3)
        self.assertIsNone(b.sent_on)
        self._send(b, c)
        row = c.lines.get()
        data = self._receive(*b.lines.all(), row)
        for line in b.lines.all():
            data[f"qty_{line.pk}"] = 2
        response = self.client.post(self.receipts, data, follow=True)
        self.assertContains(response, "부분 입고")
        self.assertContains(response, "입고 완료")
        self.assertEqual(row.receipts.get().next_on, self.today)
        self.assertEqual(Receipt.objects.filter(next_on__isnull=False).count(), 1)
        self.f.refresh_from_db()
        self.assertEqual((self.f.available, self.f.to_order, self.n.available), (9, 0, 2))
        # 같은 전송의 반복으로 미입고 한 개가 자동 처리되면 안 된다.
        self.client.post(self.receipts, data)
        self.assertEqual(row.received, 1)
        data.update(revision=self._revision(self.receipts), lines=[row.pk], received_on=self.today)
        self.client.post(self.receipts, data)
        self.assertEqual(row.receipts.count(), 2)
        self.assertEqual(self.f.available, 10)

    def test_stock_only_and_lock_after_statement(self):
        """기존 보유분을 저장해도 빈 발주서를 만들지 않고 명세서 발행 후에는 변경하지 않는다."""
        data = {
            "revision": self._revision(self.purchase), "ordered_on": self.day,
            f"stock_{self.f.pk}": 10, f"stock_{self.n.pk}": 2,
        }
        self.client.post(self.purchase, data)
        Statement.objects.create(quote=self.quote, created_by=self.user)
        data.update({"revision": self._revision(self.purchase), f"stock_{self.f.pk}": 0})
        self.client.post(self.purchase, data)
        self.f.refresh_from_db()
        self.assertEqual(self.f.on_hand, 10)
        self.assertFalse(PurchaseOrder.objects.exists())

    def test_partial_purchase_and_resubmission(self):
        """발주 일부만 배정한 뒤 최초 요청을 반복해도 새 주문이 중복 생성되지 않는다."""
        data = {
            "revision": self._revision(self.purchase), "ordered_on": self.day,
            f"price_{self.f.pk}": self.cf.pk, f"qty_{self.f.pk}": 2,
        }
        self.client.post(self.purchase, data)
        self.client.post(self.purchase, data)
        self.assertEqual(self.f.to_order, 8)
        data["revision"] = self._revision(self.purchase)
        self.client.post(self.purchase, {**data, f"stock_{self.f.pk}": 3})
        self.client.post(self.purchase, {**data, f"qty_{self.f.pk}": 9})
        self.assertEqual(self.f.to_order, 8)
        self.client.post(self.purchase, {**data, f"qty_{self.f.pk}": 8})
        self.assertEqual(self.f.to_order, 0)

    def test_reject_invalid_orders_without_partial_changes(self):
        """발주일·수량·매입단가·연결 품목이 잘못되면 보유분과 다른 업체 발주까지 취소한다."""
        base = self._payload()
        sale = Price.objects.create(
            item=self.f.item, customer=self.quote.customer, amount=1, effective_on=self.day,
        )
        for changes in [
            {"ordered_on": self.day - timedelta(days=1)}, {"ordered_on": self.today + timedelta(days=1)},
            {"expected_on": self.day - timedelta(days=1)}, {f"qty_{self.f.pk}": [3, 2]},
            {f"stock_{self.n.pk}": -1}, {f"qty_{self.n.pk}": "2.5"},
            {f"price_{self.f.pk}": [self.bf.pk, sale.pk]},
            {f"price_{self.f.pk}": [self.cf.pk, self.cf.pk]},
            {f"price_{self.f.pk}": [self.cf.pk, self.bn.pk]}, {f"memo_{self.c.pk}": "가" * 501},
            {"stock_999999": 1}, {"revision": "stale"},
        ]:
            with self.subTest(changes=changes):
                self.client.post(self.purchase, {**base, **changes})
                self.f.refresh_from_db()
                self.assertEqual(self.f.on_hand, 0)
                self.assertFalse(PurchaseOrder.objects.exists())

    def test_discontinued_price_and_changed_unit(self):
        """가격표를 연 뒤 적용이 중지되거나 단위가 달라진 매입단가는 쓸 수 없다."""
        data = self._payload()
        self.f.item.unit = "SET"
        self.f.item.save()
        self.client.post(self.purchase, data)
        self.f.item.unit = "EA"
        self.f.item.save()
        Price.objects.create(
            item=self.f.item, supplier=self.b, is_active=False, amount=12000, effective_on=self.day,
        )
        self.client.post(self.purchase, data)
        self.assertFalse(PurchaseOrder.objects.exists())

    def test_partial_send_and_invalid_receipt(self):
        """미발송·선택 중복·초과·처리일 오류의 경우 다른 정상 행까지 함께 되돌린다."""
        b, c = self._orders()
        self._send(b)
        row = c.lines.get()
        self.client.post(self.receipts, self._receive(*b.lines.all(), row))
        self.assertFalse(Receipt.objects.exists())
        self._send(c)
        data = self._receive(*b.lines.all(), row)
        for changes in [
            {"lines": [row.pk, row.pk]}, {"lines": [999999]}, {f"qty_{row.pk}": 3},
            {f"qty_{row.pk}": -1}, {"received_on": self.day - timedelta(days=1)},
            {"received_on": self.today + timedelta(days=1)}, {"next_on": self.day},
        ]:
            with self.subTest(changes=changes):
                self.client.post(self.receipts, {**data, **changes})
                self.assertFalse(Receipt.objects.exists())

    def test_dispatch_dates_and_duplicates(self):
        """잘못된 발송일을 포함한 일괄 기록과 중복 발송 처리를 거절한다."""
        b, c = self._orders()
        data = {
            "revision": self._revision(self.receipts), "action": "send", "orders": [b.pk, c.pk],
            f"sent_{b.pk}": self.day,
        }
        for day in [self.day - timedelta(days=1), self.today + timedelta(days=1)]:
            self.client.post(self.receipts, {**data, f"sent_{c.pk}": day})
        self.assertFalse(self.quote.orders.filter(sent_on__isnull=False).exists())
        self._send(b)
        self.client.post(self.receipts, {
            **data, "revision": self._revision(self.receipts),
            f"sent_{b.pk}": self.today, f"sent_{c.pk}": self.today,
        })
        b.refresh_from_db()
        c.refresh_from_db()
        self.assertEqual(b.sent_on, self.day)
        self.assertIsNone(c.sent_on)

    def test_unconfirmed_or_unauthorized(self):
        """미확정 견적, 권한이 없는 로그인과 CSRF 누락 요청을 검증한다."""
        data = self._payload()
        secured = Client(enforce_csrf_checks=True)
        secured.force_login(self.user)
        self.assertEqual(secured.post(self.purchase, data).status_code, 403)
        self.quote.confirmed_on = None
        self.quote.save()
        self.client.post(self.purchase, data)
        self.client.force_login(get_user_model().objects.create_user("other-buyer"))
        self.assertEqual(self.client.post(self.purchase, data).status_code, 403)
        self.assertEqual(self.client.get(self.receipts).status_code, 403)
        self.assertFalse(self.quote.orders.exists())
