"""납품·AS 월별 증빙 묶음에서 발행 원본, 업체 경계와 완료 건의 집계 단위를 검증한다."""

from datetime import timedelta
from io import BytesIO
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from as_app.issuing import issue_estimate, issue_statement, void_document
from as_app.models import ASTicket
from master_data.models import Company

from .closing_links import documents_for
from .completed import completed_rows
from .demo_closing import seed_closing_examples
from .demo_data import seed_examples
from .models import DocumentArchive, Statement, StatementLine


class ClosingLinksTests(TestCase):
    """분할 납품과 AS 장비 두 대의 묶음 문서를 섞어 조회한다."""

    @classmethod
    def setUpTestData(cls):
        """납품과 유·무상 AS를 완료하고 같은 업체의 AS 견적서와 명세서를 한 장씩 발행한다."""
        cls.user = get_user_model().objects.create_user("papers", is_staff=True)
        cls.user.user_permissions.add(Permission.objects.get(content_type__app_label="delivery", codename="use_delivery"))
        seed_examples(cls.user)
        seed_closing_examples(cls.user)
        cls.today = timezone.localdate()
        cls.month = cls.today.isoformat()[:7]
        cls.prior = cls.today.replace(day=1) - timedelta(days=1)
        cls.sheet = Statement.objects.get()
        cls.quote = cls.sheet.quote
        cls.customer = cls.quote.customer
        cls.tickets = list(ASTicket.objects.filter(status=ASTicket.Status.SHIPPED))
        cls.estimate = issue_estimate([{
            "ticket_id": ticket.pk, "company_name": cls.customer.name,
            "model_name": ticket.tool.model_name, "serial_number": ticket.serial_number,
            "parts": [{"name": item.part.name, "unit_price": item.applied_price, "quantity": item.quantity}
                      for item in ticket.ticket_used_parts.all()],
            "total_price": 50000, "nego_price": 0 if ticket.is_free else 45000,
        } for ticket in cls.tickets], cls.user)
        cls.statement = issue_statement([ticket.pk for ticket in cls.tickets], cls.user)
        cls.ledger = reverse("delivery:closing")
        cls.download = reverse("delivery:monthly_file", args=[cls.customer.pk, cls.month, "zip"])

    def setUp(self):
        """납품 권한을 부여한 담당자 계정을 사용한다."""
        self.client.force_login(self.user)

    def files(self) -> dict[str, bytes]:
        """출력 대상은 화면 검색과 별개다. 파일명 중복, 캐시와 파일 형식도 확인한다."""
        response = self.client.get(self.download, {"kind": "as", "q": "없는 품목"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertEqual(response["Content-Type"], "application/zip")
        with ZipFile(BytesIO(response.content)) as pack:
            self.assertEqual(len(pack.namelist()), len(set(pack.namelist())))
            return {name: pack.read(name) for name in pack.namelist()}

    def test_document_numbers_and_originals(self):
        """AS 발행번호와 납품 원견적 번호로 검색해도 완료 총액과 출력 범위가 유지된다."""
        page = self.client.get(self.ledger, {"customer": self.customer.pk, "q": self.estimate.number.lower()})
        self.assertEqual(page.context["summary"]["total"], 49500)
        self.assertEqual(page.context["month_total"]["total"], 122100)
        self.assertContains(page, self.download)
        for document in [self.estimate, self.statement]:
            self.assertContains(page, reverse("admin:as_app_as_pdf", args=[document.pk]), count=2)
        delivery = self.client.get(self.ledger, {"q": self.quote.number})
        self.assertEqual(delivery.context["summary"]["total"], 72600)
        self.assertContains(delivery, reverse("delivery:quote_pdf", args=[self.quote.pk]))
        self.assertContains(delivery, reverse("delivery:statement_pdf", args=[self.sheet.pk]))
        self.assertNotContains(delivery, self.estimate.number)
        self.assertEqual(self.files(), {
            f"납품/견적서_{self.quote.number}.pdf": bytes(self.quote.document_archive.content),
            f"납품/거래명세서_{self.sheet.number}.pdf": bytes(self.sheet.document_archive.content),
            f"AS/견적서_{self.estimate.number}.pdf": bytes(self.estimate.pdf),
            f"AS/거래명세서_{self.statement.number}.pdf": bytes(self.statement.pdf),
        })

    def test_shared_quote_and_cancelled_copy(self):
        """같은 달의 납품 두 회차와 취소 문서는 견적서를 중복 포함하지 않는다."""
        second = Statement.objects.create(quote=self.quote, issued_on=self.today, delivered_on=self.today,
                                          created_by=self.user)
        line = self.sheet.lines.get(quote_line__code="F-10")
        line.quantity = 1
        line.save()
        StatementLine.objects.create(statement=second, quote_line=line.quote_line, quantity=1)
        page = self.client.get(self.ledger, {"customer": self.customer.pk, "q": self.quote.number})
        self.assertEqual(page.context["summary"]["count"], 2)
        self.assertEqual(page.context["summary"]["total"], 72600)
        self.assertEqual(page.context["pdf_count"], 5)
        self.assertContains(page, "복원본")
        files = self.files()
        self.assertEqual(len(files), 5)
        self.assertTrue(files[f"납품/복원본_거래명세서_{second.number}.pdf"].startswith(b"%PDF"))
        self.assertFalse(DocumentArchive.objects.get(statement=second).at_issue)
        second.cancelled_at = timezone.now()
        second.save()
        self.assertEqual(len(self.files()), 4)

    def test_void_and_old_as_check(self):
        """취소 문서와 과거 추출 체크만 남은 장비에는 PDF를 제공하지 않는다."""
        void_document(self.estimate, "수량 정정", self.user)
        ASTicket.objects.filter(pk=self.tickets[0].pk).update(estimate_status=True)
        page = self.client.get(self.ledger)
        self.assertContains(page, "보관본 없음")
        self.assertNotContains(page, self.estimate.number)
        self.assertContains(page, self.statement.number)
        self.assertEqual(len(self.files()), 3)

    def test_aggregate_month_and_whole_period(self):
        """다른 달 출고분을 포함한 장비 묶음은 개별 열람만 가능하다. 전체 기간에서는 월 출력하지 않는다."""
        ticket = self.tickets[0]
        ticket.outbound_date = self.prior
        ticket.save()
        page = self.client.get(self.ledger, {"customer": self.customer.pk})
        self.assertContains(page, self.estimate.number)
        self.assertContains(page, "ZIP 제외")
        self.assertEqual(len(self.files()), 2)
        prior = self.client.get(self.ledger, {"customer": self.customer.pk, "month": self.prior.isoformat()[:7]})
        self.assertNotContains(prior, "견적서·명세서 ZIP")
        self.assertContains(prior, "월마감 PDF")
        previous_zip = reverse("delivery:monthly_file", args=[self.customer.pk, self.prior.isoformat()[:7], "zip"])
        self.assertEqual(self.client.get(previous_zip).status_code, 302)
        all_dates = self.client.get(self.ledger, {"customer": self.customer.pk, "month": "", "kind": "as"})
        self.assertEqual(all_dates.context["summary"]["count"], 2)
        self.assertEqual(all_dates.context["summary"]["total"], 49500)
        self.assertNotContains(all_dates, self.download)
        self.assertNotContains(all_dates, "월마감 PDF")
        self.assertContains(all_dates, "전체 기간")
        invalid = self.client.get(self.ledger, {"month": "", "through": self.month})
        self.assertEqual(invalid.context["summary"]["count"], 0)

    def test_wrong_company_void_month_and_permissions(self):
        """다른 업체와 얽힌 AS 묶음, 사업자번호 변경, 권한 없는 접근을 차단한다."""
        other = Company.objects.create(name=self.customer.name)
        other_zip = reverse("delivery:monthly_file", args=[other.pk, self.month, "zip"])
        self.assertEqual(self.client.get(other_zip).status_code, 404)
        ASTicket.objects.filter(pk=self.tickets[0].pk).update(company=other)
        self.assertEqual(len(self.files()), 2)
        self.assertEqual(self.client.get(other_zip).status_code, 302)
        self.customer.business_number = "000-00-00009"
        self.customer.save()
        self.assertEqual(self.client.get(self.download).status_code, 302)
        self.assertEqual(self.client.post(self.download).status_code, 405)
        self.user.user_permissions.clear()
        self.assertEqual(self.client.get(self.download).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.client.get(self.download), "/")

    def test_metadata_only(self):
        """목록에서는 문서 개수와 무관하게 한정된 횟수로 연결 정보를 가져온다."""
        rows = completed_rows()
        with self.assertNumQueries(4):
            documents_for(rows)
