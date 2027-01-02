"""납품 견적·명세 미리보기와 발행본의 금액, 문서 접근 권한과 상태 변경 경계를 검사한다."""

from datetime import timedelta
from shutil import which
from subprocess import run
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .demo_data import seed_examples
from .fulfillment import statement_revision
from .models import DocumentArchive, Quote, Statement


def url(name: str, pk: int) -> str:
    """견적 상세, 미리보기와 발행본의 경로를 가져온다."""
    return reverse(f"delivery:{name}", args=(pk,))


def pdf_text(data: bytes) -> str:
    """PDF에서 글꼴에 포함된 한국어와 실제 표시 금액을 읽는다."""
    return run(["pdftotext", "-", "-"], input=data, capture_output=True, check=True).stdout.decode()


class PreviewTests(TestCase):
    """저장한 견적과 매입처 두 곳에서 부분 입고한 거래로 확인한다."""

    @classmethod
    def setUpTestData(cls):
        """발행 전 견적과 입고가 끝난 품목의 일부만 선택한 명세를 준비한다."""
        cls.user = get_user_model().objects.create_user("review", is_staff=True)
        cls.user.user_permissions.add(Permission.objects.get(codename="use_delivery"))
        seed_examples(cls.user)
        cls.today = timezone.localdate()
        cls.quote = Quote.objects.get(is_draft=True)
        cls.quote.is_draft = False
        cls.quote.save()
        cls.partial = Quote.objects.last()
        cls.partial.memo = "견적전용문구"
        cls.partial.save()
        cls.qty_field = f"qty_{cls.partial.lines.get(code='F-10').pk}"
        cls.data = {
            cls.qty_field: "3", "revision": statement_revision(cls.partial),
            "issued_on": cls.today, "department": "검수팀", "memo": "명세전용문구",
            "amount": "1", "price": "1",
        }

    def setUp(self):
        """납품 권한이 있는 작업자의 세션을 만든다."""
        self.client.force_login(self.user)

    def test_quote_preview_then_issue(self):
        """화면에서 미리보기를 반복해도 원본 보관과 발행일 기록은 명시적 발행 시 한 번만 한다."""
        quote = self.quote
        detail = url("detail", quote.pk)
        preview = url("quote_preview", quote.pk)
        self.assertContains(self.client.get(detail), preview)
        revision = quote.updated_at.isoformat()
        self.assertEqual(self.client.get(preview, {"revision": "old"}).status_code, 409)
        for _ in range(2):
            response = self.client.get(preview, {"revision": revision})
            self.assertEqual(response["Content-Type"], "application/pdf")
            self.assertIn("preview-", response["Content-Disposition"])
            self.assertIn("no-store", response["Cache-Control"])
        self.assertFalse(DocumentArchive.objects.exists())
        quote.refresh_from_db()
        self.assertIsNone(quote.issued_on)
        self.assertEqual(self.client.get(url("quote_pdf", quote.pk)).status_code, 404)
        self.client.post(detail, {"action": "issue", "day": self.today, "revision": revision})
        self.assertEqual(self.client.get(preview).status_code, 404)
        self.assertContains(self.client.get(detail), f'download="{quote.number}.pdf"')
        self.assertEqual(self.client.get(url("quote_pdf", quote.pk)).content, bytes(DocumentArchive.objects.get().content))
        quote.refresh_from_db()
        self.assertEqual(quote.issued_on, self.today)
        self.assertIsNone(quote.sent_on)

    def test_statement_preview_then_issue(self):
        """미리보기는 수량을 소진하지 않으며 선택한 수량만 발행하고 새 회차로 이동한다."""
        quote = self.partial
        preview = url("statement_preview", quote.pk)
        issue = url("statement", quote.pk)
        self.assertContains(self.client.get(issue), preview)
        before = statement_revision(quote)
        for _ in range(2):
            response = self.client.post(preview, self.data)
            self.assertEqual(response["Content-Type"], "application/pdf")
            self.assertTrue(response.content.startswith(b"%PDF"))
            self.assertIn("preview-", response["Content-Disposition"])
            self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(statement_revision(quote), before)
        self.assertFalse(DocumentArchive.objects.exists())
        self.assertFalse(Statement.objects.exists())
        created = self.client.post(issue, self.data)
        row = Statement.objects.get()
        detail = url("detail", quote.pk)
        self.assertEqual(created.url, f"{detail}#statement-{row.pk}")
        self.assertContains(self.client.get(detail), f'download="{row.number}.pdf"')
        self.assertEqual(row.total, 59400)
        self.assertEqual(row.department, "검수팀")
        self.assertIsNone(row.sent_on)
        self.assertIsNone(row.delivered_on)
        self.assertEqual(self.client.post(preview, self.data).status_code, 400)
        self.assertEqual(DocumentArchive.objects.count(), 1)

    @skipUnless(which("pdftotext"), "PDF 본문 검사는 pdftotext가 있는 환경에서 실행한다.")
    def test_preview_text(self):
        """문서별 비고와 부분 납품 총액을 검산하고 매입 정보가 출력되지 않게 한다."""
        quote = pdf_text(self.client.get(url("quote_preview", self.quote.pk)).content)
        self.assertIn("264,000", quote)
        self.assertIn("미리보기", quote)
        statement = pdf_text(self.client.post(url("statement_preview", self.partial.pk), self.data).content)
        for label in ("미발행", "검수팀", "명세전용문구", "필터", "18,000", "54,000", "5,400", "59,400"):
            self.assertIn(label, statement)
        for hidden in ("공급사", "CF-10", "12,500", "견적전용문구", "노즐"):
            self.assertNotIn(hidden, statement)
        self.client.post(url("statement", self.partial.pk), self.data)
        original = pdf_text(self.client.get(url("statement_pdf", Statement.objects.get().pk)).content)
        self.assertNotIn("미리보기", original)
        self.assertIn("59,400", original)

    def test_invalid_or_cancelled(self):
        """과다 수량, 소급 작성, 초안, 취소와 미확정 거래를 차단한다."""
        preview = url("statement_preview", self.partial.pk)
        for change in ({self.qty_field: 0}, {self.qty_field: 10}, {"issued_on": self.today - timedelta(days=4)}):
            self.assertEqual(self.client.post(preview, {**self.data, **change}).status_code, 400)
        self.assertEqual(self.client.post(url("statement_preview", self.quote.pk), self.data).status_code, 404)
        for change in ({"is_draft": True}, {"is_draft": False, "cancelled_at": timezone.now()}):
            Quote.objects.update(**change)
            self.assertEqual(self.client.get(url("quote_preview", self.quote.pk)).status_code, 404)
            self.assertEqual(self.client.post(preview, self.data).status_code, 404)
        self.assertFalse(DocumentArchive.objects.exists())
        self.assertFalse(Statement.objects.exists())

    def test_access_and_method(self):
        """PDF 본문을 직접 요청해도 권한과 작성 요청의 CSRF 검사를 적용한다."""
        quote = url("quote_preview", self.quote.pk)
        statement = url("statement_preview", self.partial.pk)
        self.assertEqual(self.client.post(quote).status_code, 405)
        self.assertEqual(self.client.get(statement).status_code, 405)
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.user)
        self.assertEqual(secure.post(statement, self.data).status_code, 403)
        self.user.user_permissions.clear()
        self.assertEqual(self.client.get(quote).status_code, 403)
        self.assertEqual(self.client.post(statement, self.data).status_code, 403)
