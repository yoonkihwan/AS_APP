"""납품 문서 메뉴가 발행 전 주문과 보관본을 섞지 않는지 확인한다."""

from datetime import timedelta
from io import BytesIO
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .demo_closing import seed_closing_examples
from .demo_data import seed_examples
from .models import DocumentArchive, Quote, Statement, StatementLine


def url(name: str, *args) -> str:
    """납품 앱의 목록 또는 발행본 주소를 얻는다."""
    return reverse("delivery:" + name, args=args)


class IssueListTests(TestCase):
    """두 업체, 임시 저장, 발행 대기, 부분 입고와 완료 사례를 사용한다."""

    @classmethod
    def setUpTestData(cls):
        """검토용 기록에 아직 발행하지 않은 견적 한 건을 더한다."""
        cls.user = get_user_model().objects.create_user("sales_print", is_staff=True)
        cls.user.user_permissions.add(Permission.objects.get(codename="use_delivery"))
        seed_examples(cls.user)
        seed_closing_examples(cls.user)
        cls.today = timezone.localdate()
        cls.draft = Quote.objects.get(is_draft=True)
        cls.order, cls.partial = Quote.objects.filter(customer=cls.draft.customer, is_draft=False).order_by("pk")
        cls.done = Statement.objects.get()
        cls.saved = Quote.objects.create(customer=cls.draft.customer, customer_name="발행 전 매출처",
                                         quoted_on=cls.today, created_by=cls.user)

    def setUp(self):
        """직원 개인에게만 납품 권한을 부여한다."""
        self.client.force_login(self.user)

    def _statement(self, code="F-10", qty=1) -> Statement:
        """한 견적에서 납품 완료 전 한 회차만 발행한다."""
        statement = Statement.objects.create(quote=self.partial, issued_on=self.today, created_by=self.user)
        StatementLine.objects.create(statement=statement, quote_line=self.partial.lines.get(code=code), quantity=qty)
        return statement

    def test_navigation_and_pending(self):
        """견적서 메뉴에 임시본·취소본이 없고, 주문 미확정은 명세서 발행 전에서 빠진다."""
        index = self.client.get(url("status"))
        self.assertContains(index, url("quote_issues"))
        self.assertContains(index, url("statement_issues"))
        self.assertContains(index, url("statement_pdf", self.done.pk))
        page = self.client.get(url("quote_issues"))
        self.assertNotContains(page, self.draft.number)
        self.assertContains(page, url("quote_preview", self.saved.pk))
        self.assertNotContains(page, url("quote_pdf", self.saved.pk))
        self.assertEqual(page.context["issued"].paginator.count, 3)
        self.assertEqual(page.context["pending"].paginator.count, 1)
        rows = self.client.get(url("statement_issues"))
        self.assertNotContains(rows, self.saved.number)
        self.assertContains(rows, "244,200원")
        self.assertContains(rows, url("purchase", self.order.pk))
        self.assertContains(rows, url("statement", self.partial.pk))
        self.assertContains(rows, url("statement_pdf", self.done.pk))
        self.assertEqual(rows.context["pending"].paginator.count, 2)
        self.assertEqual(DocumentArchive.objects.count(), 2)

    def test_split_and_cancellation(self):
        """이미 발행한 수량은 미납품인 동안에도 잔량에서 빠지고 취소하면 다시 발행 가능하다."""
        first = self._statement(qty=9)
        second = self._statement("N-20", 2)
        params = {"q": self.partial.number, "customer": self.partial.customer_id}
        page = self.client.get(url("statement_issues"), params)
        self.assertEqual(page.context["issued"].paginator.count, 2)
        self.assertContains(page, url("receipts", self.partial.pk))
        self.assertNotContains(page, url("statement", self.partial.pk))
        self.assertContains(page, "납품 대기")
        results = self.client.get(url("statement_issues"), {"q": "노즐", "state": "waiting"})
        self.assertContains(results, second.number)
        self.assertNotContains(results, first.number)
        first.cancelled_at = timezone.now()
        first.save(update_fields=["cancelled_at"])
        page = self.client.get(url("statement_issues"), params)
        self.assertNotContains(page, first.number)
        self.assertContains(page, "178,200원")
        self.assertContains(page, url("statement", self.partial.pk))
        second.delivered_on = self.today
        second.save(update_fields=["delivered_on"])
        closed = self.client.get(url("statement_issues"), {"q": second.number.lower(), "state": "done"})
        self.assertEqual(list(closed.context["issued"]), [second])
        self.assertContains(closed, url("closing") + "?customer=")

    def test_filters(self):
        """발행일, 진행 상태, 품목 코드, 매출처와 문서번호로 범위를 좁힌다."""
        qs = url("quote_issues")
        self.assertEqual(list(self.client.get(qs, {"state": "pending"}).context["pending"]), [self.saved])
        params = {"q": "F-10", "start": self.done.quote.issued_on}
        self.assertEqual(list(self.client.get(qs, params).context["issued"]), [self.done.quote, self.order])
        self.assertEqual(list(self.client.get(qs, {"start": self.today}).context["issued"]), [])
        self.assertEqual(list(self.client.get(qs, {"state": "unsent"}).context["issued"]), [])
        self.assertEqual(list(self.client.get(qs, {"q": self.done.number}).context["issued"]), [])
        self.assertEqual(list(self.client.get(qs, {"q": self.partial.number}).context["issued"]), [self.partial])
        for invalid in ({"start": self.today, "end": self.today - timedelta(days=2)}, {"start": "?"},
                        {"customer": "9999999"}, {"state": "done"}):
            response = self.client.get(qs, invalid)
            self.assertTrue(response.context["form"].errors)
            self.assertNotContains(response, self.partial.number)

    def test_only_active_documents_from_one_customer(self):
        """테이블 밖에서 취소되거나 다른 업체를 섞은 요청은 일부 파일도 내주지 않는다."""
        route = url("selected_quotes")
        num = self.order.number
        for selection in [[], [num, num], [self.saved.number], [self.draft.number], [self.done.number],
                          [num, self.done.quote.number], ["Q-000000-9999"], ["bad"], ["9" * 60]]:
            response = self.client.post(route, {"document": selection})
            self.assertRedirects(response, url("quote_issues"), fetch_redirect_response=False)
        Quote.objects.filter(pk=self.partial.pk).update(business_number="000-00-00999")
        self.assertEqual(self.client.post(route, {"document": [num, self.partial.number]}).status_code, 302)
        Quote.objects.filter(pk=self.order.pk).update(cancelled_at=timezone.now())
        self.assertEqual(self.client.post(route, {"document": [num]}).status_code, 302)
        self.assertEqual(DocumentArchive.objects.count(), 2)
        self.assertNotContains(self.client.get(url("quote_issues")), num)

    def test_preserved_files_and_status(self):
        """단건과 묶음은 발행한 PDF와 같고, 재출력해도 납품이나 발송이 기록되지 않는다."""
        single = self.client.post(url("selected_quotes"), {"document": self.done.quote.number})
        self.assertEqual(single.content, bytes(self.done.quote.document_archive.content))
        self.assertIn("attachment", single["Content-Disposition"])
        first, second = self._statement(), self._statement("N-20")
        refs = [first.number, second.number]
        route = url("selected_statements")
        response = self.client.post(route, {"document": refs})
        with ZipFile(BytesIO(response.content)) as files:
            self.assertEqual(files.namelist(), [f"{ref}.pdf" for ref in refs])
            for sheet in (first, second):
                original = self.client.get(url("statement_pdf", sheet.pk))
                self.assertEqual(files.read(sheet.number + ".pdf"), original.content)
                sheet.refresh_from_db()
                self.assertIsNone(sheet.delivered_on)
                self.assertIsNone(sheet.sent_on)
        Statement.objects.filter(pk=first.pk).update(cancelled_at=timezone.now())
        self.assertEqual(self.client.post(route, {"document": refs}).status_code, 302)

    def test_permissions(self):
        """직접 입력한 주소나 파일 요청에도 직원 권한과 CSRF가 적용된다."""
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        for name in ("selected_quotes", "selected_statements"):
            self.assertEqual(csrf.post(url(name)).status_code, 403)
            self.assertEqual(self.client.get(url(name)).status_code, 405)
        self.user.user_permissions.clear()
        for name in ("quote_issues", "statement_issues", "selected_quotes", "selected_statements"):
            self.assertEqual(self.client.get(url(name)).status_code, 403)
            self.assertEqual(self.client.post(url(name)).status_code, 403)

    def test_query_budget(self):
        """목록에서 PDF 바이너리를 읽거나 거래별로 추가 조회하지 않는다."""
        route = url("statement_issues")
        self.client.get(route)
        with CaptureQueriesContext(connection) as before:
            self.client.get(route)
        for _ in range(5):
            self._statement()
        with CaptureQueriesContext(connection) as after:
            self.client.get(route)
        self.assertLessEqual(len(after), len(before) + 1)
        self.assertFalse(any('."content"' in query["sql"] for query in after if "documentarchive" in query["sql"]))
