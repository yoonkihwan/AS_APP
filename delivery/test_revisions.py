"""납품 문서 발행·취소·정정과 수량 복구가 같은 거래 이력으로 이어지는지 검증한다."""

from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .demo_data import seed_examples
from .fulfillment import statement_revision
from .models import DocumentArchive, InvoiceBatch, InvoiceEntry, Price, Quote, Receipt
from .purchasing_service import purchasing_quote, revision


def path(action: str, *args) -> str:
    """납품 전용 주소를 원문서 번호로 찾는다."""
    return reverse("delivery:" + action, args=args)


class RevisionTests(TestCase):
    """서로 다른 입고·발주·납품 단계에서 문서 이력의 전후 수량을 비교한다."""

    @classmethod
    def setUpTestData(cls):
        """동일 고객의 부분 입고 건과 미발주 건, 초안을 준비한다."""
        cls.user = get_user_model().objects.create_user("review-agent", is_staff=True)
        cls.user.user_permissions.add(Permission.objects.get(codename="use_delivery"))
        seed_examples(cls.user)
        cls.today = timezone.localdate()
        cls.quote = Quote.objects.get(title__endswith="부분 입고")
        cls.ready = Quote.objects.get(title__endswith="주문 확정")
        cls.draft = Quote.objects.get(is_draft=True)
        cls.line = cls.quote.lines.get(code="F-10")
        cls.row = cls.line.order_lines.get(supplier_code="CF-10")
        cls.receipt = cls.row.receipts.get()

    def setUp(self):
        """기본 요청은 납품 권한을 부여한 직원으로 처리한다."""
        self.client.force_login(self.user)

    def _cancel_info(self, kind, target, quote=None):
        """취소 확인 화면이 보낸 서명을 별도의 POST 요청에 유지한다."""
        url = path("cancel", (quote or self.quote).pk, kind, target.pk)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return url, {"revision": response.context["revision"], "reason": "수량 확인", "confirmed": "yes"}

    def _statement(self, quantity=9, day=None):
        """필터 한 품목으로 분할 명세를 발행한다."""
        self.quote.refresh_from_db()
        response = self.client.post(path("statement", self.quote.pk), {
            "issued_on": day or self.today, "revision": statement_revision(self.quote),
            f"qty_{self.line.pk}": quantity,
        })
        self.assertEqual(response.status_code, 302)
        return self.quote.statements.order_by("pk").last()

    def test_archive_is_immutable_and_rewrite_is_unique(self):
        """최초 발행한 파일은 재작성·재출력과 무관하게 보존하고 취소 파일은 이름을 구별한다."""
        q = self.draft
        q.is_draft = False
        q.save()
        self.client.post(path("detail", q.pk), {
            "action": "issue", "revision": q.updated_at.isoformat(), "day": self.today,
        })
        archive = DocumentArchive.objects.get(quote=q)
        self.assertTrue(archive.at_issue)
        self.assertTrue(bytes(archive.content).startswith(b"%PDF"))
        pdf = path("quote_pdf", q.pk)
        with patch("delivery.documents.quote_pdf", side_effect=AssertionError("이미 보관함")):
            self.assertEqual(self.client.get(pdf).content, bytes(archive.content))
            self.client.post(*self._cancel_info("quote", q, q))
        q.refresh_from_db()
        self.assertEqual(q.cancelled_by, self.user)
        self.assertEqual(self.client.get(pdf).status_code, 404)
        historical = path("historical_file", q.pk, "quote", q.pk)
        self.assertEqual(self.client.get(historical).status_code, 405)
        old = self.client.post(historical)
        self.assertEqual(old.content, bytes(archive.content))
        self.assertIn("CANCELLED-", old["Content-Disposition"])
        self.assertContains(self.client.get(path("revisions", q.pk)), "수량 확인")
        self.assertNotContains(self.client.get(path("status")), q.number)
        self.assertContains(self.client.get(path("status"), {"state": "cancelled"}), q.number)
        for _ in range(2):
            self.client.post(path("rewrite", q.pk))
        copy = Quote.objects.get(replaces=q)
        self.assertTrue(copy.is_draft)
        self.assertIsNone(copy.issued_on)
        self.assertEqual(copy.lines.count(), q.lines.count())
        self.assertFalse(copy.lines.exclude(on_hand=0).exists())
        self.assertContains(self.client.get(path("edit", copy.pk)), q.number)

    def test_cancelled_statement_restores_quantity_and_can_be_reissued(self):
        """발행분 취소 후 납품 실적과 발행 잔량을 복구하고 재발행하면 새 번호를 쓴다."""
        first = self._statement()
        self.assertTrue(DocumentArchive.objects.get(statement=first).at_issue)
        self.client.post(path("detail", self.quote.pk), {
            "day": self.today, "action": "deliver", "statement": first.pk,
        })
        self.assertEqual(self.line.delivered, 9)
        self.client.post(*self._cancel_info("statement", first))
        self.assertEqual((self.line.delivered, self.line.issuable), (0, 9))
        self.assertEqual(self.client.get(path("statement_pdf", first.pk)).status_code, 404)
        self.assertContains(self.client.get(path("status"), {"state": "prep"}), self.quote.number)
        self.assertNotContains(self.client.get(path("detail", self.quote.pk)), first.number)
        second = self._statement()
        self.assertNotEqual(first.number, second.number)
        self.assertEqual(self.line.issuable, 0)
        self.assertContains(self.client.get(path("revisions", self.quote.pk)), first.number)

    def test_billing_dependency(self):
        """세금계산서 묶음에 속한 명세서는 청구가 해제될 때까지 취소할 수 없다."""
        statement = self._statement()
        statement.delivered_on = self.today
        statement.save()
        batch = InvoiceBatch.objects.create(customer=self.quote.customer, customer_name="고객사 A",
                                            issued_on=self.today, created_by=self.user)
        InvoiceEntry.objects.create(batch=batch, statement=statement, day=self.today, number=statement.number,
                                    description="필터", supply=statement.subtotal, vat=statement.tax)
        self.client.post(*self._cancel_info("statement", statement))
        statement.refresh_from_db()
        self.assertIsNone(statement.cancelled_at)
        self.assertNotContains(self.client.get(path("revisions", self.quote.pk)), "거래명세서 취소")

    def test_order_and_receipt_dependencies_and_zip(self):
        """선행 입고를 지우지 않고 취소한 경우에만 재발주가 가능하며 취소한 주문은 ZIP에서 빠진다."""
        order = self.row.order
        self.client.post(*self._cancel_info("order", order))
        order.refresh_from_db()
        self.assertIsNone(order.cancelled_at)
        self.client.post(*self._cancel_info("quote", self.quote))
        self.quote.refresh_from_db()
        self.assertIsNone(self.quote.cancelled_at)
        self.client.post(*self._cancel_info("receipt", self.receipt))
        self.assertEqual((self.line.received, self.line.to_order), (2, 0))
        self.client.post(*self._cancel_info("order", order))
        self.assertEqual((self.line.received, self.line.to_order), (2, 2))
        self.assertEqual(self.client.get(path("order_excel", order.pk)).status_code, 404)
        other = self.quote.orders.exclude(pk=order.pk).get()
        single = self.client.get(path("order_excel", other.pk)).content
        self.assertFalse(DocumentArchive.objects.get(order=other).at_issue)
        with ZipFile(BytesIO(self.client.get(path("orders_zip", self.quote.pk)).content)) as archive:
            self.assertEqual(archive.namelist(), [other.number + ".xlsx"])
            self.assertEqual(archive.read(archive.namelist()[0]), single)
        rate = Price.objects.get(supplier_code="CF-10")
        post = {"ordered_on": self.today, "revision": revision(purchasing_quote(self.quote.pk)),
                f"price_{self.line.pk}": rate.pk, f"qty_{self.line.pk}": 2}
        self.client.post(path("purchase", self.quote.pk), post)
        replacement = self.quote.orders.exclude(pk=order.pk).get(supplier=order.supplier)
        self.assertTrue(DocumentArchive.objects.get(order=replacement).at_issue)
        self.assertEqual(self.line.to_order, 0)

    def test_receipt_correction_and_balance(self):
        """당시 수량을 유지하는 증량 정정은 허용하고 작성일 기준 부족해지는 이동은 차단한다."""
        self._statement(day=self.receipt.received_on)
        self.client.post(*self._cancel_info("receipt", self.receipt))
        self.receipt.refresh_from_db()
        self.assertIsNone(self.receipt.cancelled_at)
        route = path("correct_receipt", self.quote.pk, self.receipt.pk)
        form = self.client.get(route)
        self.assertContains(form, "입고 정정 저장")
        data = {"reason": "추가 입고 확인", "revision": form.context["revision"], "confirmed": "yes", "quantity": 2}
        for changes in [{"received_on": self.today}, {"received_on": self.receipt.received_on, "quantity": 3}]:
            self.client.post(route, {**data, **changes})
            self.assertEqual(self.row.receipts.count(), 1)
        data["received_on"] = self.receipt.received_on
        self.client.post(route, data)
        self.client.post(route, data)
        self.receipt.refresh_from_db()
        self.assertEqual(self.receipt.cancel_reason, "추가 입고 확인")
        self.assertEqual(self.receipt.replacement.quantity, 2)
        self.assertEqual(self.row.receipts.count(), 2)
        self.assertEqual((self.line.received, self.line.issuable), (4, 1))
        self.assertContains(self.client.get(path("revisions", self.quote.pk)), "정정 후 입고")

    def test_wrong_source_access_and_csrf(self):
        """다른 견적의 번호, 권한 없는 직접 주소와 확인 누락은 처리하지 않는다."""
        url, data = self._cancel_info("receipt", self.receipt)
        for changes in [{"reason": "   "}, {"confirmed": ""}, {"revision": "stale"}]:
            self.client.post(url, {**data, **changes})
        self.receipt.refresh_from_db()
        self.assertIsNone(self.receipt.cancelled_at)
        self.assertEqual(self.client.get(path("cancel", self.ready.pk, "receipt", self.receipt.pk)).status_code, 404)
        checked = Client(enforce_csrf_checks=True)
        checked.force_login(self.user)
        self.assertEqual(checked.post(url, data).status_code, 403)
        self.user.user_permissions.clear()
        self.assertEqual(self.client.post(url, data).status_code, 403)
        self.assertEqual(self.client.get(path("revisions", self.quote.pk)).status_code, 403)

    def test_stale_form_after_document_change(self):
        """이미 다른 담당자가 보냈다면 발송 전 열어둔 취소 요청은 반영하지 않는다."""
        statement = self._statement()
        url, data = self._cancel_info("statement", statement)
        statement.sent_on = self.today
        statement.save()
        self.client.post(url, data)
        statement.refresh_from_db()
        self.assertIsNone(statement.cancelled_at)

    def test_cancellation_invalidates_old_forms_even_if_counts_match(self):
        """입고 수량을 두 번 정정해 원래와 같아져도 오래된 명세와 입고 요청은 재사용할 수 없다."""
        original = revision(purchasing_quote(self.quote.pk)), statement_revision(self.quote)
        for count in (2, 1):
            receipt = self.row.receipts.get(cancelled_at=None)
            route = path("correct_receipt", self.quote.pk, receipt.pk)
            form = self.client.get(route)
            self.client.post(route, {
                "reason": "수량 다시 확인", "confirmed": "yes", "revision": form.context["revision"],
                "quantity": count, "received_on": self.receipt.received_on,
            })
        self.quote.refresh_from_db()
        self.assertEqual((self.row.received, self.line.issuable), (1, 9))
        self.assertNotEqual(original[0], revision(purchasing_quote(self.quote.pk)))
        self.assertNotEqual(original[1], statement_revision(self.quote))

    def test_rejected_legacy_confirmation_and_old_links(self):
        """구 견적 단위 계산서 확인도 보호하며 취소된 문서의 후속 처리를 막는다."""
        target = self.ready
        target.tax_on = self.today
        target.save()
        self.client.post(*self._cancel_info("quote", target, target))
        target.refresh_from_db()
        self.assertIsNone(target.cancelled_at)
        target.tax_on = None
        target.save()
        self.client.post(*self._cancel_info("quote", target, target))
        target.refresh_from_db()
        self.assertIsNotNone(target.cancelled_at)
        for name in ("purchase", "receipts", "statement", "orders_zip"):
            self.assertEqual(self.client.get(path(name, target.pk)).status_code, 404)
        self.assertRedirects(self.client.get(path("edit", target.pk)), path("revisions", target.pk))
