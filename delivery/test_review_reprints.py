"""개인 검토 화면의 새 양식과 발행 당시의 보관 파일을 구분한다."""

from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .demo_data import seed_examples
from .models import DocumentArchive, Quote, Statement, StatementLine


@override_settings(DELIVERY_REVIEW=True, SALES_FORM_DIR="test-private-forms")
class ReviewReprintTests(TestCase):
    """이전 양식으로 발행된 문서의 열기·저장·선택 저장 경로를 검사한다."""

    @classmethod
    def setUpTestData(cls):
        """한 업체의 발행 견적 두 건과 각 납품 회차의 보관본을 준비한다."""
        cls.user = get_user_model().objects.create_superuser("review_print")
        seed_examples(cls.user)
        cls.quotes = list(Quote.objects.filter(issued_on__isnull=False).order_by("pk"))
        cls.statements = []
        for quote in cls.quotes:
            sheet = Statement.objects.create(quote=quote, created_by=cls.user)
            StatementLine.objects.create(statement=sheet, quote_line=quote.lines.first(), quantity=1)
            cls.statements.append(sheet)
            DocumentArchive.objects.create(quote=quote, content=b"old quote")
            DocumentArchive.objects.create(statement=sheet, content=b"old statement")

    def setUp(self):
        """납품 권한을 가진 계정으로 로그인한다."""
        self.client.force_login(self.user)

    def test_active_pdf_and_selected_files(self):
        """발행 내역과 선택 다운로드는 현재 양식을 쓰며 이전 파일을 별도로 보존한다."""
        for kind, rows in (("quote", self.quotes), ("statement", self.statements)):
            previous = f"old {kind}".encode()
            route = reverse(f"delivery:{kind}_pdf", args=[rows[0].pk])
            batch = reverse(f"delivery:selected_{kind}s")
            with self.subTest(kind=kind), patch(f"delivery.documents.{kind}_pdf", return_value=b"review") as render:
                self.assertEqual(self.client.get(route).content, b"review")
                render.assert_called_once_with(rows[0])
                self.assertEqual(self.client.get(route, {"original": 1}).content, previous)
                page = self.client.get(reverse("delivery:revisions", args=[self.quotes[0].pk]))
                self.assertContains(page, f"{route}?original=1")
                single = self.client.post(batch, {"document": rows[0].number})
                self.assertEqual(single.content, b"review")
                response = self.client.post(batch, {"document": [row.number for row in rows]})
                with ZipFile(BytesIO(response.content)) as archive:
                    for row in rows:
                        self.assertEqual(archive.read(f"{row.number}.pdf"), b"review")
                        row.refresh_from_db()
                        self.assertEqual(bytes(row.document_archive.content), previous)
                self.assertEqual(render.call_count, 4)

    def test_no_archive_created_or_cancelled_pdf_served(self):
        """검토 출력으로 이력에 없던 원본을 만들거나 취소 문서의 접근을 허용하지 않는다."""
        quote = self.quotes[0]
        quote.document_archive.delete()
        url = reverse("delivery:quote_pdf", args=[quote.pk])
        with patch("delivery.documents.quote_pdf", return_value=b"review"):
            self.assertEqual(self.client.get(url).content, b"review")
            self.assertEqual(self.client.get(url, {"original": 1}).status_code, 404)
        self.assertFalse(DocumentArchive.objects.filter(quote=quote).exists())
        quote.cancelled_at = timezone.now()
        quote.save(update_fields=["cancelled_at"])
        for endpoint in (url, reverse("delivery:statement_pdf", args=[self.statements[0].pk])):
            self.assertEqual(self.client.get(endpoint).status_code, 404)
            self.assertEqual(self.client.get(endpoint, {"original": 1}).status_code, 404)

    def test_normal_archive_always_uses_original(self):
        """일반 환경과 고정 양식 미지정 검토본은 기존 보관본을 그대로 내려준다."""
        for flags in ({"DELIVERY_REVIEW": False}, {"SALES_FORM_DIR": ""}):
            with self.subTest(flags=flags), self.settings(**flags):
                for kind, row in (("quote", self.quotes[0]), ("statement", self.statements[0])):
                    url = reverse(f"delivery:{kind}_pdf", args=[row.pk])
                    self.assertEqual(self.client.get(url).content, f"old {kind}".encode())
                page = self.client.get(reverse("delivery:revisions", args=[self.quotes[0].pk]))
                self.assertNotContains(page, "?original=1")
