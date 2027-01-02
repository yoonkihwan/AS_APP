"""매입처별 발주서 대장의 검색, 잔량, 실입고 구분과 문서 격리를 검증한다."""

from datetime import timedelta
from io import BytesIO
from shutil import which
from subprocess import run
from unittest import skipUnless
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .demo_data import seed_examples
from .models import DocumentArchive, OrderLine, Price, PurchaseOrder, Quote, Receipt
from .revision_archive import archive_document


class OrderIssuesTests(TestCase):
    """공급사 B는 두 품목 입고 완료, C는 같은 견적의 필터 한 개만 입고한 상태다."""

    @classmethod
    def setUpTestData(cls):
        """등록된 두 업체의 단가와 발주서별 금액 표시 설정을 가져온다."""
        cls.user = get_user_model().objects.create_user("purchaser", is_staff=True)
        cls.user.user_permissions.add(Permission.objects.get(codename="use_delivery"))
        seed_examples(cls.user)
        cls.ready = Quote.objects.get(title__endswith="주문 확정")
        cls.b = PurchaseOrder.objects.get(supplier_name="공급사 B")
        cls.c = PurchaseOrder.objects.get(supplier_name="공급사 C")
        cls.list_url = reverse("delivery:order_issues")
        cls.download = reverse("delivery:selected_orders")
        cls.today = timezone.localdate()

    def setUp(self):
        """개별 납품 권한을 받은 직원으로 로그인한다."""
        self.client.force_login(self.user)

    def _place(self, quantity=3):
        """다른 견적에서 공급사 B에 새로 발행하고 발송하기 전 상태를 만든다."""
        order = PurchaseOrder.objects.create(
            quote=self.ready, supplier=self.b.supplier, supplier_name=self.b.supplier_name, created_by=self.user,
        )
        OrderLine.objects.create(order=order, quote_line=self.ready.lines.get(code="F-10"), quantity=quantity,
                                 supplier_code="BF-010", price=12000)
        archive_document(order)
        return order

    def _rows(self, **params):
        """화면의 발행 목록을 문서번호와 단계로 비교한다."""
        response = self.client.get(self.list_url, params)
        self.assertFalse(response.context["form"].errors)
        return {o.number: o.stage for o in response.context["issued"]}

    def _pending(self, **params):
        """발주 가능한 원견적의 품목과 잔량만 비교한다."""
        response = self.client.get(self.list_url, {"state": "pending", **params})
        return {q.number: {l.code: l.needed for l in q.unallocated} for q in response.context["pending"]}

    def test_pending_excludes_stock_and_all_placed_quantities(self):
        """아직 받지 않은 발주서도 재발주 대상에서 빼고 취소한 수량은 복구한다."""
        self.assertEqual(self._pending(), {self.ready.number: {"F-10": 10, "N-20": 2}})
        self.ready.lines.filter(code="F-10").update(on_hand=6)
        order = self._place()
        self.assertEqual(self._pending(supplier=self.c.supplier_id), {self.ready.number: {"F-10": 1}})
        self.assertEqual(self._pending(q="CF-10", supplier=self.b.supplier_id), {})
        self.assertEqual(self._pending(q="CF-10"), {self.ready.number: {"F-10": 1, "N-20": 2}})
        PurchaseOrder.objects.filter(pk=order.pk).update(cancelled_at=timezone.now())
        self.assertEqual(self._pending(supplier=self.c.supplier_id), {self.ready.number: {"F-10": 4}})
        self.assertNotIn(order.number, self._rows())

    def test_stopped_prices_and_mismatched_units(self):
        """전체 조회에서 설정이 필요한 행을 남기고 특정 매입처에서는 제외한다."""
        Price.objects.filter(supplier_code="CF-10").update(is_active=False)
        self.assertEqual(self._pending(supplier=self.c.supplier_id), {})
        self.ready.lines.filter(code="N-20").update(unit="SET")
        self.assertEqual(self._pending(supplier=self.b.supplier_id), {self.ready.number: {"F-10": 10}})
        self.assertContains(self.client.get(self.list_url), "단가 확인")
        self.assertEqual(self._rows(supplier=self.c.supplier_id), {self.c.number: "partial"})

    def test_search_by_number_supplier_and_dates(self):
        """날짜와 문서 종류까지 일치해야 번호가 같은 다른 문서를 보여 주지 않는다."""
        orders = {self.b.number: "done", self.c.number: "partial"}
        self.assertEqual(self._rows(q=self.b.quote.number), orders)
        self.assertEqual(self._rows(q=self.b.number.lower()), {self.b.number: "done"})
        self.assertEqual(self._pending(q=self.b.number), {})
        self.assertEqual(self._rows(q=self.c.number.replace(self.c.number[3:9], "991332")), {})
        self.assertEqual(self._rows(q="CF-10"), {self.c.number: "partial"})
        self.assertEqual(self._rows(q="노즐"), {self.b.number: "done"})
        self.assertEqual(self._rows(q="공급사 C"), {self.c.number: "partial"})
        self.assertEqual(self._rows(start=self.b.ordered_on, end=self.b.ordered_on), orders)
        self.assertEqual(self._rows(start=self.today), {})
        self.assertEqual(self._pending(end=self.ready.confirmed_on - timedelta(days=1)), {})
        for query in ({"start": self.today, "end": self.b.ordered_on}, {"supplier": "bad"}, {"state": "bad"}):
            response = self.client.get(self.list_url, query)
            self.assertTrue(response.context["form"].errors)
            self.assertNotContains(response, self.b.number)

    def test_stages_recompute_after_corrections(self):
        """입고 한 줄이 취소되면 완료가 부분으로 내려가고 모두 취소하면 입고 대기가 된다."""
        order = self._place()
        self.assertEqual(self._rows(state="unsent"), {order.number: "unsent"})
        response = self.client.get(self.list_url, {"state": "partial"})
        self.assertEqual(response.context["issued_count"], 3)
        self.assertEqual(response.context["issued"].paginator.count, 1)
        self.assertContains(response, "잔량 1")
        receipts = Receipt.objects.filter(line__order=self.b)
        receipts.filter(line__supplier_code="BN-020").update(cancelled_at=timezone.now())
        self.assertEqual(self._rows(state="done"), {})
        self.assertEqual(self._rows(state="partial"), {self.b.number: "partial", self.c.number: "partial"})
        receipts.update(cancelled_at=timezone.now())
        self.assertEqual(self._rows(state="waiting"), {self.b.number: "waiting"})
        self.assertFalse(DocumentArchive.objects.filter(order__in=[self.b, self.c]).exists())

    def test_selected_archives_are_scoped_to_one_supplier(self):
        """단일 저장과 여러 견적 묶음을 원본에 대조하고 혼합 요청을 거부한다."""
        other = self._place()
        original = bytes(archive_document(self.b).content)
        response = self.client.post(self.download, {"document": [self.b.number]})
        self.assertEqual(response.content, original)
        response = self.client.post(self.download, {"document": [self.b.number, other.number]})
        with ZipFile(BytesIO(response.content)) as archive:
            self.assertEqual(archive.namelist(), [f"{self.b.number}.xlsx", f"{other.number}.xlsx"])
            self.assertEqual(archive.read(f"{self.b.number}.xlsx"), original)
            self.assertEqual(archive.read(f"{other.number}.xlsx"), bytes(other.document_archive.content))
        other.refresh_from_db()
        self.assertIsNone(other.sent_on)
        for invalid in (self.c.number, self.b.number, self.ready.number, "PO-001", "invalid"):
            response = self.client.post(self.download, {"document": [self.b.number, invalid]})
            self.assertRedirects(response, self.list_url, fetch_redirect_response=False)
        PurchaseOrder.objects.filter(pk=other.pk).update(supplier_name="이전 상호")
        response = self.client.post(self.download, {"document": [self.b.number, other.number]})
        self.assertRedirects(response, self.list_url, fetch_redirect_response=False)

    @skipUnless(which("pdftotext"), "발주서 본문 검사는 pdftotext가 있는 환경에서 실행한다.")
    def test_print_matches_archived_supplier_and_display_policy(self):
        """발행 후 업체와 금액을 바꾸더라도 인쇄는 당시 외부용 엑셀에 있는 값만 사용한다."""
        for order in (self.b, self.c):
            original = bytes(archive_document(order).content)
            PurchaseOrder.objects.filter(pk=order.pk).update(supplier_name="새 업체명", show_price=not order.show_price)
            order.lines.update(price=123456)
            response = self.client.get(reverse("delivery:order_print", args=[order.pk]))
            self.assertEqual(response["Content-Type"], "application/pdf")
            self.assertIn("inline", response["Content-Disposition"])
            text = run(["pdftotext", "-", "-"], input=response.content, capture_output=True, check=True).stdout.decode()
            self.assertIn(order.number, text)
            self.assertIn(order.supplier_name, text)
            self.assertNotRegex(text, "고객사 A|새 업체명|123,456|66,000|12,000|21,000")
            if order.show_price:
                self.assertIn("25,000", text)
                self.assertIn("12,500", text)
            self.assertEqual(self.client.get(reverse("delivery:order_excel", args=[order.pk])).content, original)

    def test_cancelled_orders_and_missing_permissions(self):
        """발행 메뉴, 직접 출력과 묶음 다운로드에 납품 권한과 유효 문서 검사를 적용한다."""
        print_url = reverse("delivery:order_print", args=[self.b.pk])
        self.assertEqual(self.client.get(self.download).status_code, 405)
        self.assertEqual(self.client.post(self.list_url).status_code, 405)
        self.assertEqual(self.client.post(print_url).status_code, 405)
        Quote.objects.filter(pk=self.b.quote_id).update(cancelled_at=timezone.now())
        self.assertEqual(self._rows(), {})
        self.assertEqual(self.client.get(print_url).status_code, 404)
        data = {"document": [self.b.number]}
        self.assertRedirects(self.client.post(self.download, data), self.list_url, fetch_redirect_response=False)
        self.user.user_permissions.clear()
        self.assertEqual(self.client.get(self.list_url).status_code, 403)
        self.assertEqual(self.client.get(print_url).status_code, 403)
        self.assertEqual(self.client.post(self.download, data).status_code, 403)
