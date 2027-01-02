"""과거 매출·매입 품목은 단가 확인 후에만 견적 및 발주에 사용하도록 검증한다."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from master_data.models import Company

from .demo_data import seed_examples
from .models import CustomerItem, Item, Price, Quote, Supplier, SupplierItem


class DocumentItemsTests(TestCase):
    """단가가 있는 공급사와 품목만 확인한 공급사가 같은 견적에 있는 경우를 검증한다."""

    @classmethod
    def setUpTestData(cls):
        """가상 견적의 노즐과 판매단가 미등록 어댑터를 사용한다."""
        cls.staff = get_user_model().objects.create_user(username="source_staff", is_staff=True)
        cls.staff.user_permissions.add(Permission.objects.get(codename="use_delivery"))
        seed_examples(cls.staff)
        cls.day = timezone.localdate()
        cls.quote = Quote.objects.get(title__endswith="주문 확정")
        cls.line = cls.quote.lines.get(code="N-20")
        cls.purchase = reverse("delivery:purchase", args=(cls.quote.pk,))
        cls.b, cls.c = Supplier.objects.all()
        cls.vendor = SupplierItem.objects.create(
            supplier=cls.c, item=cls.line.item, observed_on=cls.day, supplier_code="CX-030",
        )
        cls.item = Item.objects.get(code="AD-30")
        cls.customer = cls.quote.customer
        cls.sale = CustomerItem.objects.create(customer=cls.customer, item=cls.item, observed_on=cls.day)
        cls.prices = reverse("delivery:prices")
        cls.add = reverse("delivery:price_add")

    def setUp(self):
        """등록·구매 권한은 기존 납품 권한을 사용한다."""
        self.client.force_login(self.staff)

    def test_supplier_assignment_and_registration(self):
        """단가 등록 전에는 후보 링크만 표시하고 발주일에 유효한 등록가만 선택지에 올린다."""
        params = {"supplier": self.c.pk}
        response = self.client.get(self.purchase, params)
        self.assertContains(response, "매입단가 등록")
        self.assertNotContains(response, f'name="price_{self.line.pk}"')
        self.assertNotContains(self.client.get(self.purchase, {"supplier": self.b.pk}), "매입단가 등록")
        self.assertContains(self.client.get(self.prices, {**params, "q": "CX-030"}), "매입단가 미등록 1개")
        self.assertNotContains(self.client.get(self.prices, {**params, "q": "NOT-FOUND"}), "CX-030")
        self.assertNotContains(self.client.get(self.prices, {**params, "state": "active"}), "CX-030")
        path = f"{self.add}?supplier={self.c.pk}&source={self.vendor.pk}"
        self.assertContains(self.client.get(path), 'value="CX-030"')
        form = {
            "effective_on": self.day, "selected": [self.line.item_id], f"code_{self.line.item_id}": "CX-030",
            f"amount_{self.line.item_id}": "",
        }
        self.assertEqual(self.client.post(path, form).status_code, 200)
        self.assertFalse(Price.objects.filter(supplier=self.c, item=self.line.item).exists())
        form[f"amount_{self.line.item_id}"] = "2,300"
        self.assertEqual(self.client.post(path, form).status_code, 302)
        self.assertNotContains(self.client.get(self.prices, params), "매입단가 미등록")
        order = self.client.get(self.purchase, params)
        self.assertNotContains(order, "매입단가 등록")
        self.assertContains(order, f'name="price_{self.line.pk}"')
        self.assertContains(order, "CX-030")
        self.assertContains(order, "2,300원")

    def test_sales_require_price_even_when_supplier_has_price(self):
        """매입단가나 타 매출처 단가를 판매단가로 적용하지 않는다."""
        params = {"customer": self.customer.pk}
        Price.objects.create(item=self.item, supplier=self.c, amount=200)
        Price.objects.create(item=self.item, customer=Company.objects.exclude(pk=self.customer.pk).get(), amount=500)
        menu = reverse("delivery:quote_items")
        self.assertNotContains(self.client.get(menu, {**params, "on": self.day}), "AD-30")
        self.assertContains(self.client.get(self.prices, params), "판매단가 미등록 1개")
        path = f"{self.add}?customer={self.customer.pk}&source={self.sale.pk}"
        self.assertNotContains(self.client.get(path), "공급사 품번")
        data = {"effective_on": self.day, "selected": [self.item.pk], f"amount_{self.item.pk}": "800"}
        self.assertEqual(self.client.post(path, data).status_code, 302)
        self.assertNotContains(self.client.get(self.prices, params), "판매단가 미등록")
        quote = self.client.get(menu, {**params, "on": self.day})
        self.assertContains(quote, "AD-30")
        self.assertContains(quote, "800원")

    def test_search_and_stopped_or_scheduled_prices(self):
        """등록 예정이거나 사용 중지한 단가는 기존 이력에서 관리하며 미등록 후보로 중복하지 않는다."""
        firms = reverse("delivery:companies")
        self.assertContains(self.client.get(firms, {"tab": "supplier", "q": "CX-030"}), "단가 미등록 1개")
        self.assertContains(self.client.get(firms), "단가 미등록 1개")
        Price.objects.create(item=self.line.item, supplier=self.c, effective_on=self.day + timedelta(days=1), amount=30)
        Price.objects.create(item=self.item, customer=self.customer, amount=50, is_active=False)
        self.assertNotContains(self.client.get(self.prices, {"supplier": self.c.pk}), "매입단가 미등록")
        self.assertNotContains(self.client.get(self.prices, {"customer": self.customer.pk}), "판매단가 미등록")
        self.assertNotContains(self.client.get(self.purchase), "매입단가 등록")

    def test_unpriced_search_and_pagination(self):
        """미등록 필터와 다음 쪽에서도 선택한 업체만 유지하고 등록된 행을 섞지 않는다."""
        items = Item.objects.bulk_create([Item(code=f"R-{n}", name="예시 품목") for n in range(30)])
        CustomerItem.objects.bulk_create([
            CustomerItem(item=item, customer=self.customer, observed_on=self.day) for item in items
        ])
        params = {"customer": self.customer.pk, "state": "unpriced"}
        page = self.client.get(self.prices, params)
        self.assertContains(page, "판매단가 미등록 31개")
        self.assertContains(page, "unpriced_page=2")
        self.assertNotContains(page, "F-10")
        self.assertEqual(len(page.context["unpriced"]), 30)
        self.assertEqual(len(self.client.get(self.prices, {**params, "unpriced_page": 2}).context["unpriced"]), 1)
        self.assertContains(self.client.get(self.prices, {**params, "q": "AD-30"}), "판매단가 미등록 1개")
        self.assertContains(self.client.get(self.prices, {**params, "q": "F-10"}), "미등록 품목이 없습니다.")

    def test_scope_uniqueness_and_permissions(self):
        """업체가 다른 연결·미승인 사용자·위조한 다른 품목 등록을 거절한다."""
        with self.assertRaises(IntegrityError), transaction.atomic():
            SupplierItem.objects.create(supplier=self.c, item=self.line.item, observed_on=self.day)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomerItem.objects.create(customer=self.customer, item=self.item, observed_on=self.day)
        path = f"{self.add}?supplier={self.c.pk}&source={self.vendor.pk}"
        self.assertEqual(self.client.get(self.add, {"supplier": self.b.pk, "source": self.vendor.pk}).status_code, 404)
        self.assertEqual(self.client.get(path + "&source=1").status_code, 404)
        data = {"effective_on": self.day, "selected": [self.item.pk], f"amount_{self.item.pk}": "100"}
        self.assertEqual(self.client.post(path, data).status_code, 200)
        self.assertFalse(Price.objects.filter(item=self.item, supplier=self.c).exists())
        self.staff.user_permissions.clear()
        self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.get(self.prices, {"customer": self.customer.pk}).status_code, 403)
        self.assertEqual(self.client.get(self.purchase).status_code, 403)
