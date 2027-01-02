"""발주서 목록에서 선택한 매입처 또는 문서 한 건에만 발주·발송·입고 처리를 적용한다."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .demo_data import seed_examples
from .models import Price, Quote


class PurchaseScopeTests(TestCase):
    """전체 견적과 매입처별 화면을 함께 열어도 다른 발주서에 입력이 섞이지 않는지 확인한다."""

    @classmethod
    def setUpTestData(cls):
        """등록 단가가 다른 두 공급사와 발주 전 견적, 부분 입고한 견적을 준비한다."""
        cls.user = get_user_model().objects.create_user("order-scope", is_staff=True)
        cls.user.user_permissions.add(Permission.objects.get(codename="use_delivery"))
        seed_examples(cls.user)
        cls.today = timezone.localdate()
        cls.quote = Quote.objects.get(title__endswith="주문 확정")
        cls.partial = Quote.objects.get(title__endswith="부분 입고")
        cls.line = cls.quote.lines.get(code="F-10")
        cls.b = Price.objects.get(supplier_code="BF-010")
        cls.c = Price.objects.get(supplier_code="CF-10")
        cls.purchase = reverse("delivery:purchase", args=[cls.quote.pk])
        cls.receipts = reverse("delivery:receipts", args=[cls.quote.pk])

    def setUp(self):
        """납품 업무를 허용한 직원으로 접속한다."""
        self.client.force_login(self.user)

    def _allocation(self, price, quantity=2):
        """해당 매입처에 필터를 일부만 발주하는 양식을 만든다."""
        url = f"{self.purchase}?supplier={price.supplier_id}"
        return url, {
            "revision": self.client.get(url).context["revision"], "ordered_on": self.today,
            f"price_{self.line.pk}": price.pk, f"qty_{self.line.pk}": quantity,
        }

    def _order(self, price):
        """한 업체에 발주하고 즉시 그 발주서의 발송 화면이 열리는지 확인한다."""
        response = self.client.post(*self._allocation(price))
        order = self.quote.orders.get(supplier=price.supplier)
        self.assertRedirects(response, f"{self.receipts}?order={order.pk}")
        return order

    def test_suggests_only_supplier_prices_on_remaining_quantity(self):
        """보유분과 타 업체 기발주분을 제외하고 등록가가 있는 품목만 제안한다."""
        self.line.on_hand = 3
        self.line.save(update_fields=["on_hand"])
        self._order(self.b)
        url = f"{self.purchase}?supplier={self.c.supplier_id}"
        response = self.client.get(f"{url}&ordered_on={self.today}")
        self.assertEqual(response.context["section"], "order_issues")
        self.assertContains(response, f'name="supplier" value="{self.c.supplier_id}"')
        self.assertContains(response, f'data-supplier="{self.c.supplier_id}"', count=1)
        self.assertContains(response, 'value="5" data-suggested', count=1)
        self.assertContains(response, "매입단가 확인")
        self.assertNotContains(response, self.b.supplier_code)
        self.assertNotContains(self.client.get(self.purchase), "data-suggested")
        self.assertNotContains(self.client.get(url + "&ordered_on=x"), "data-suggested")
        self._order(self.c)
        self.line.refresh_from_db()
        self.assertEqual((self.line.on_hand, self.line.to_order), (3, 3))

    def test_supplier_and_price_must_match_the_reviewed_form(self):
        """검토한 업체·가격을 바꾸거나 범위를 해제하면 보유분까지 원래대로 둔다."""
        url, data = self._allocation(self.c)
        data[f"stock_{self.line.pk}"] = 2
        for wrong in (self.purchase, f"{self.purchase}?supplier={self.b.supplier_id}"):
            self.assertContains(self.client.post(wrong, data), "내역이 변경됐습니다")
        response = self.client.post(url, {**data, f"price_{self.line.pk}": self.b.pk})
        self.assertContains(response, "매입단가와 단위")
        self.assertNotContains(response, "data-suggested")
        self.line.refresh_from_db()
        self.assertEqual(self.line.on_hand, 0)
        self.assertFalse(self.quote.orders.exists())
        self.client.post(url, data)
        self.assertContains(self.client.post(url, data), "내역이 변경됐습니다")
        self.assertEqual(self.quote.orders.count(), 1)

    def test_second_order_to_same_supplier_opens_only_the_new_document(self):
        """같은 업체에 추가 발주해도 한 견적의 이전 발주서에는 발송 처리를 하지 않는다."""
        earlier = self._order(self.c)
        result = self.client.post(*self._allocation(self.c, quantity=3))
        newer = self.quote.orders.exclude(pk=earlier.pk).get()
        url = f"{self.receipts}?order={newer.pk}"
        self.assertRedirects(result, url)
        response = self.client.get(url)
        self.assertNotContains(response, earlier.number)
        self.assertContains(response, newer.number)
        self.assertEqual(response.context["total"], 3 * self.c.amount)
        self.client.post(url, {
            "action": "send", "revision": response.context["revision"],
            "orders": [earlier.pk], f"sent_{earlier.pk}": self.today,
        })
        self.assertFalse(self.quote.orders.filter(sent_on__isnull=False).exists())

    def test_receipt_context_excludes_other_suppliers_and_files(self):
        """하나의 발주서만 보이면 다른 문서의 이력·합계·전체 파일 다운로드도 제외한다."""
        b, c = self.partial.orders.order_by("pk")
        all_orders = reverse("delivery:receipts", args=[self.partial.pk])
        response = self.client.get(all_orders, {"order": c.pk})
        self.assertEqual(response.context["section"], "order_issues")
        self.assertEqual(response.context["total"], c.total)
        self.assertEqual(len(response.context["history"]), 1)
        self.assertContains(response, c.number)
        self.assertNotContains(response, b.number)
        self.assertNotContains(response, reverse("delivery:orders_zip", args=[self.partial.pk]))
        self.assertContains(response, reverse("delivery:order_print", args=[c.pk]))
        self.assertContains(response, reverse("delivery:order_excel", args=[c.pk]))
        self.assertContains(response, reverse("delivery:order_issues") + f"?supplier={c.supplier_id}")
        self.assertContains(response, f'href="{all_orders}"')

    def test_dispatch_and_receipts_are_limited_to_one_order(self):
        """다른 발주서, 중복 체크, 이전 화면의 부분 입고는 거절하고 현재 문서만 저장한다."""
        b, c = self._order(self.b), self._order(self.c)
        url = f"{self.receipts}?order={c.pk}"
        send = {
            "action": "send", "revision": self.client.get(url).context["revision"],
            "orders": [c.pk], f"sent_{c.pk}": self.today, f"sent_{b.pk}": self.today,
        }
        for ids in ([b.pk], [c.pk, b.pk], [c.pk, c.pk]):
            self.client.post(url, {**send, "orders": ids})
        self.client.post(self.receipts, send)
        self.assertFalse(self.quote.orders.filter(sent_on__isnull=False).exists())
        self.assertRedirects(self.client.post(url, send), url)
        self.assertEqual(self.quote.orders.get(sent_on=self.today), c)
        b.sent_on = self.today
        b.save(update_fields=["sent_on"])
        other, row = b.lines.get(), c.lines.get()
        receive = {
            "action": "receive", "revision": self.client.get(url).context["revision"],
            "lines": [row.pk], f"qty_{other.pk}": 1, f"qty_{row.pk}": 1, "received_on": self.today,
        }
        for ids in ([other.pk], [row.pk, other.pk], [row.pk, row.pk]):
            self.client.post(url, {**receive, "lines": ids})
        self.client.post(self.receipts, receive)
        self.assertEqual((other.received, row.received), (0, 0))
        self.assertRedirects(self.client.post(url, receive), url)
        self.client.post(url, receive)
        self.assertEqual((other.received, row.received), (0, 1))
        self.assertContains(self.client.get(url), "부분 입고")

    def test_bad_scopes_and_cancelled_orders_never_fall_back_to_all(self):
        """빈 값, 중복 인수, 다른 견적 또는 취소된 발주서를 일반 화면으로 처리하지 않는다."""
        for url, key in ((self.purchase, "supplier"), (self.receipts, "order")):
            for value in ("", "0", "x", "9" * 19, f"1&{key}=2"):
                self.assertEqual(self.client.get(f"{url}?{key}={value}").status_code, 404)
        order = self._order(self.b)
        url = f"{self.receipts}?order={order.pk}"
        data = {
            "action": "send", "revision": self.client.get(url).context["revision"],
            "orders": [order.pk], f"sent_{order.pk}": self.today,
        }
        wrong = reverse("delivery:receipts", args=[self.partial.pk], query={"order": order.pk})
        self.assertEqual(self.client.get(wrong).status_code, 404)
        self.assertEqual(self.client.post(wrong, data).status_code, 404)
        order.cancelled_at = timezone.now()
        order.save(update_fields=["cancelled_at"])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url, data).status_code, 404)
        order.refresh_from_db()
        self.assertIsNone(order.sent_on)
