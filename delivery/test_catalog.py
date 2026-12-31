"""격리된 거래처로 판매·매입단가 적용, 권한과 관리 화면의 저장 경계를 검증한다."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from master_data.models import Company, CompanyCategory, OutsourceCompany

from .catalog import active_prices
from .catalog_models import Item, Price, Supplier


def url(name: str, *args, **query) -> str:
    """납품관리 주소와 테스트용 검색 조건을 조합한다."""
    return reverse(f"delivery:{name}", args=args, query=query)


class CatalogTests(TestCase):
    """공용 모델은 재사용하고 납품 단가를 AS 그룹과 구분한다."""

    @classmethod
    def setUpTestData(cls):
        """같은 단가 그룹의 매출처 두 곳과 매입처의 품목으로 가격 혼용을 검사한다."""
        cls.today = timezone.localdate()
        cls.future = cls.today + timedelta(days=1)
        cls.user = get_user_model().objects.create_user(username="catalog", is_staff=True)
        cls.user.user_permissions.add(Permission.objects.get(codename="use_delivery"))
        group = CompanyCategory.objects.create(name="표준")
        cls.customer = Company.objects.create(name="예시 A", price_group=group)
        cls.other = Company.objects.create(name="예시 B", price_group=group)
        cls.outsource = OutsourceCompany.objects.create(name="입고업체", contact="기존 연락처", memo="기존 메모")
        cls.supplier = Supplier.objects.create(company=OutsourceCompany.objects.create(name="공급사"))
        cls.filter = Item.objects.create(code="F-10", name="필터")
        cls.nozzle = Item.objects.create(code="N-20", name="노즐")
        cls.socket = Item.objects.create(code="S-12", name="소켓")
        cls.original = Price.objects.create(item=cls.socket, customer=cls.customer, amount=24000)

    def setUp(self):
        """권한을 받은 일반 직원을 로그인한다."""
        self.client.force_login(self.user)

    def test_permissions(self):
        """관리자 화면에 접근할 수 있는 직원도 납품 전용 권한이 별도로 필요하다."""
        self.user.user_permissions.clear()
        self.assertEqual(self.client.get(url("companies")).status_code, 403)
        self.assertEqual(self.client.post(url("item_new"), {"name": "추가"}).status_code, 403)
        self.assertEqual(self.client.get(url("prices", customer=self.customer.pk)).status_code, 403)

    def test_price_selection(self):
        """업체, 품목, 적용일, 중지와 같은 날의 재등록을 함께 구분한다."""
        before = self.today - timedelta(days=1)
        same_group = Price.objects.create(item=self.socket, customer=self.other, amount=23000)
        first = Price.objects.create(item=self.socket, supplier=self.supplier, amount=12000)
        last = Price.objects.create(item=self.socket, supplier=self.supplier, amount=11500)
        future = Price.objects.create(item=self.socket, customer=self.customer, amount=26000, effective_on=self.future)
        self.assertFalse(active_prices(before, customer=self.customer).exists())
        self.assertEqual(active_prices(self.today, customer=self.customer).get(), self.original)
        self.assertEqual(active_prices(self.future, customer=self.customer.pk).get(), future)
        self.assertEqual(active_prices(self.today, customer=self.other).get(), same_group)
        self.assertEqual(active_prices(self.today).get(), last)
        self.assertEqual(active_prices(self.future, supplier=self.supplier).get(), last)
        self.assertNotEqual(first, last)
        Price.objects.create(item=self.socket, supplier=self.supplier, amount=11500, is_active=False)
        self.assertFalse(active_prices(self.today).exists())
        with self.assertRaises(ValueError):
            active_prices(self.today, customer=self.customer, supplier=self.supplier)

    def test_database_boundary(self):
        """판매와 매입을 한꺼번에 지정하거나 거래처 없이 저장할 수 없다."""
        for owners in ({}, {"customer": self.customer, "supplier": self.supplier}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Price.objects.create(item=self.nozzle, amount=100, **owners)

    def test_customers_and_parties(self):
        """매출처와 품목을 추가하고 중복 코드와 업체의 저장을 막는다."""
        customer = {
            "name": "새 매출처", "business_number": "000-00-00001", "representative": "가상 대표",
            "address": "가상 주소", "estimate_company_name": "새 매출처 상호",
        }
        self.assertEqual(self.client.post(url("customer_new"), customer).status_code, 302)
        self.assertContains(self.client.post(url("customer_new"), customer), "매출처 목록을 확인")
        self.assertEqual(Company.objects.filter(name="새 매출처").count(), 1)
        edit = reverse("admin:master_data_company_change", args=[self.customer.pk])
        self.assertContains(self.client.get(url("companies")), edit)
        item = {"name": "필터", "code": "f-12", "unit": "SET", "spec": "12개입"}
        self.assertEqual(self.client.post(url("item_new"), item).status_code, 302)
        self.assertTrue(Item.objects.filter(code="F-12", unit="SET").exists())
        self.assertEqual(self.client.post(url("item_new"), item).status_code, 200)
        found = self.client.get(url("items", q="12개입"))
        self.assertContains(found, "F-12")
        self.assertNotContains(found, "F-10")

    def test_supplier_link_and_edit(self):
        """입고업체를 매입처로 연결해도 기존 연락처와 메모는 그대로 둔다."""
        data = {"company": self.outsource.pk, "contact": "발주 담당", "email": "supplier@example.com"}
        self.assertEqual(self.client.post(url("supplier_new"), data).status_code, 302)
        supplier = Supplier.objects.get(company=self.outsource)
        self.assertEqual(supplier.contact, "발주 담당")
        self.assertFalse(supplier.show_price)
        self.assertEqual(self.client.post(url("supplier_new"), data).status_code, 200)
        response = self.client.post(
            url("supplier_edit", supplier.pk),
            {"company": self.supplier.company_id, "contact": "신규 담당", "show_price": "on"},
        )
        self.assertEqual(response.status_code, 302)
        supplier.refresh_from_db()
        self.assertEqual(supplier.company_id, self.outsource.pk)
        self.assertTrue(supplier.show_price)
        self.outsource.refresh_from_db()
        self.assertEqual((self.outsource.contact, self.outsource.memo), ("기존 연락처", "기존 메모"))

    def test_supplier_create_and_lookup(self):
        """신규 업체명 등록은 명시한 경우에만 허용하고 공급사 품번으로 검색한다."""
        invalid = {"company": self.outsource.pk, "new_name": "중복"}
        self.assertEqual(self.client.post(url("supplier_new"), invalid).status_code, 200)
        self.assertFalse(OutsourceCompany.objects.filter(name="중복").exists())
        self.assertEqual(self.client.post(url("supplier_new"), {"new_name": "새 공급"}).status_code, 302)
        owner = Supplier.objects.get(company__name="새 공급")
        data = {
            "selected": [self.filter.pk], f"amount_{self.filter.pk}": "12,000",
            f"code_{self.filter.pk}": "BF-010", "effective_on": self.today,
        }
        self.assertEqual(self.client.post(url("price_add", supplier=owner.pk), data).status_code, 302)
        rate = active_prices(self.today, supplier=owner).get()
        self.assertEqual((rate.amount, rate.supplier_code), (12000, "BF-010"))
        Price.objects.create(supplier=owner, amount=500, item=self.nozzle)
        matching = self.client.get(url("companies", tab="supplier", q="BF-010"))
        self.assertContains(matching, "새 공급")
        self.assertContains(matching, "2개")
        self.assertContains(self.client.get(url("prices", supplier=owner.pk)), "BF-010")

    def test_pages(self):
        """각 경로가 기존 관리자 레이아웃에서 렌더링되고 이력이 업체별로 분리된다."""
        for path in [
            url("companies"), url("companies", tab="supplier"), url("companies", tab="outsource"),
            url("supplier_new", company=self.outsource.pk), url("supplier_edit", self.supplier.pk),
            url("items"), url("item_new"), url("customer_new"), url("prices"), url("prices", tab="supplier"),
            url("prices", customer=self.customer.pk), url("price_add", customer=self.customer.pk),
            url("price_edit", self.original.pk), url("price_stop", self.original.pk),
            url("price_history", customer=self.customer.pk), url("price_paste", customer=self.customer.pk),
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
        self.assertNotContains(self.client.get(url("price_history", customer=self.other.pk)), "S-12")

    def test_add_selection(self):
        """체크한 행만 등록하고 누락 단가와 0원을 구분하며 오류가 나면 전체를 재확인한다."""
        path = url("price_add", customer=self.customer.pk)
        data = {
            "effective_on": self.today, "selected": [self.filter.pk, self.nozzle.pk],
            f"amount_{self.filter.pk}": "0", f"amount_{self.nozzle.pk}": "",
        }
        for invalid in ("", "12.5", "1,00", "-1", "1000000000000000000000"):
            data[f"amount_{self.nozzle.pk}"] = invalid
            self.assertEqual(self.client.post(path, data).status_code, 200)
            self.assertEqual(Price.objects.count(), 1)
        data["selected"] = [self.filter.pk]
        self.assertEqual(self.client.post(path, data).status_code, 302)
        self.assertEqual(Price.objects.get(item=self.filter).amount, 0)
        self.assertEqual(self.client.post(path, data).status_code, 200)
        self.assertEqual(Price.objects.count(), 2)

    def test_price_edit_stop_and_stale_change(self):
        """적용일 예약 후 중지하면 예약일이 지나도 중지되며 이전 화면의 재저장을 막는다."""
        path = url("price_edit", self.original.pk)
        change = {"amount": 30000, "effective_on": self.future, "version": self.original.pk, "reason": "가격 인상"}
        self.assertEqual(self.client.post(path, change).status_code, 302)
        self.assertContains(self.client.post(path, change), "다른 작업")
        self.assertContains(self.client.get(url("prices", customer=self.customer.pk)), "적용 예정")
        revised = active_prices(self.future, customer=self.customer).get()
        self.assertEqual(revised.created_by, self.user)
        stop = {"effective_on": self.today, "version": revised.pk, "reason": "품절"}
        self.assertEqual(self.client.post(url("price_stop", self.original.pk), stop).status_code, 302)
        self.assertFalse(active_prices(self.today, customer=self.customer).exists())
        self.assertFalse(active_prices(self.future, customer=self.customer).exists())
        self.assertTrue(Price.objects.filter(pk=self.original.pk, amount=24000).exists())
        # 오늘 사용을 재개하면 중지 전에 예약한 미래 단가가 다시 나타나지 않아야 한다.
        stopped = Price.objects.get(is_active=False)
        restart = {**change, "amount": 25000, "version": stopped.pk, "effective_on": self.today}
        self.assertEqual(self.client.post(url("price_edit", stopped.pk), restart).status_code, 302)
        self.assertEqual(active_prices(self.future, customer=self.customer).get().amount, 25000)
        self.assertNotContains(self.client.get(url("prices", customer=self.customer.pk)), "적용 예정</span>")

    def test_excel_selection(self):
        """미등록·중복·단위 오류를 검토하고 매출처별 신규 행만 선택 저장한다."""
        path = url("price_paste", customer=self.customer.pk)
        sheet = (
            "품목코드\t품목명\t단위\t판매단가\nF-10\t필터\tEA\t18,000\n"
            "N-20\t노즐\tEA\t30,000\nS-12\t소켓\tEA\t24,000\nX\t기타\tEA\t10"
        )
        data = {"sheet": sheet, "effective_on": self.today}
        response = self.client.post(path, data)
        self.assertContains(response, "기존 단가 유지")
        self.assertContains(response, "공용 품목 미등록")
        bad = {"sheet": sheet.replace("노즐\tEA", "노즐\tSET"), "effective_on": self.today}
        self.assertContains(self.client.post(path, bad), "단위 불일치")
        self.assertContains(self.client.post(path, {**data, "sheet": sheet + "\nF-10\t필터\tEA\t1"}), "코드 중복")
        self.assertEqual(Price.objects.count(), 1)
        self.assertEqual(self.client.post(path, {**data, "action": "save", "selected": [1, 3]}).status_code, 200)
        self.assertEqual(Price.objects.count(), 1)
        self.assertEqual(self.client.post(path, {**data, "action": "save", "selected": [1, 2]}).status_code, 302)
        self.assertEqual(Price.objects.get(item=self.filter).amount, 18000)
        self.assertEqual(Price.objects.get(item=self.nozzle).amount, 30000)
