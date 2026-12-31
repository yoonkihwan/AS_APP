"""납품·AS 통합 발행 확인과 월마감 자료의 금액·권한·완료일 경계를 검증한다."""

import json
from datetime import timedelta
from io import BytesIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from as_app.models import ASTicket
from master_data.models import Company
from .billing import record_invoice, undo_invoice
from .completed import amounts, completed_rows
from .demo_closing import seed_closing_examples
from .demo_data import seed_examples
from .models import InvoiceBatch, InvoiceEntry, Quote, Statement, StatementLine


def url(name: str, *args) -> str:
    """납품 앱의 경로를 조회한다."""
    return reverse("delivery:" + name, args=args)


class ClosingTests(TestCase):
    """1개 유상 납품과 유상·무상·미출고 장비를 함께 준비한다."""

    @classmethod
    def setUpTestData(cls):
        """운영 자료와 무관한 검토용 사례를 사용한다."""
        cls.user = get_user_model().objects.create_user("clerk", is_staff=True)
        cls.user.user_permissions.add(Permission.objects.get(codename="use_delivery"))
        seed_examples(cls.user)
        seed_closing_examples(cls.user)
        cls.today = timezone.localdate()
        cls.month = cls.today.isoformat()[:7]
        cls.ticket = ASTicket.objects.get(serial_number="DEMO-101")
        cls.customer = cls.ticket.company
        cls.statement = Statement.objects.get()
        cls.quote = cls.statement.quote
        cls.tokens = [r.token for r in completed_rows() if r.billable]

    def setUp(self):
        """권한을 부여한 담당자로 로그인한다."""
        self.client.force_login(self.user)

    def test_only_completed_and_excludes_internal_data(self):
        """출고 대기와 납품 미완료를 제외하고 무상은 0원으로 한 번만 센다."""
        self.ticket.repair_content = "공급사 내부 비고"
        self.ticket.save()
        rows = completed_rows()
        self.assertEqual(amounts(rows), {"count": 3, "supply": 111000, "vat": 11100, "total": 122100})
        self.assertEqual(len(self.tokens), 2)
        self.assertNotIn("공급사 내부", str(rows))
        self.assertNotIn("DEMO-103", str(rows))
        self.assertContains(self.client.get(url("closing")), reverse("admin:as_app_ashistory_change", args=[self.ticket.pk]))
        self.assertEqual(len(completed_rows(ticket_ids=[], statement_ids=[])), 0)
        self.statement.delivered_on = None
        self.statement.save()
        self.ticket.status = ASTicket.Status.REPAIRED
        self.ticket.save()
        self.assertEqual(amounts(completed_rows())["total"], 0)
        self.assertEqual(len(completed_rows()), 1)

    def test_record_and_undo(self):
        """한 장의 확인이 양쪽 화면에 반영되고, 해제 후에도 원금액과 담당자가 남는다."""
        self.client.post(url("closing"), {
            "selection": json.dumps(self.tokens), "issued_on": self.today, "reference": "DEMO-01",
        })
        batch = InvoiceBatch.objects.get()
        self.assertEqual(amounts(batch.entries.all())["total"], 122100)
        self.ticket.refresh_from_db()
        self.assertTrue(self.ticket.tax_invoice)
        self.assertContains(self.client.get(url("invoice", batch.pk)), self.statement.number)
        self.assertContains(self.client.get(url("invoices"), {"reference": "DEMO-01"}), batch.number)
        self.assertContains(self.client.get(url("status"), {"tax": "yes"}), self.quote.number)
        self.assertContains(self.client.get(url("detail", self.quote.pk)), batch.number)
        self.assertEqual(len([r for r in completed_rows() if r.invoiced]), 2)
        self.client.post(url("invoice", batch.pk), {"action": "undo", "reason": " "})
        self.assertEqual(InvoiceEntry.objects.filter(active=True).count(), 2)
        self.client.post(url("invoice", batch.pk), {"action": "undo", "reason": "거래 선택 오류"})
        batch.refresh_from_db()
        self.ticket.refresh_from_db()
        self.assertFalse(self.ticket.tax_invoice)
        self.assertEqual(batch.cancelled_by, self.user)
        self.assertEqual(batch.cancel_reason, "거래 선택 오류")
        self.assertEqual(batch.entries.filter(active=True).count(), 0)
        self.assertNotContains(self.client.get(url("status"), {"tax": "yes"}), self.quote.number)
        self.assertEqual(batch.entries.count(), 2)
        with self.assertRaises(ValidationError):
            record_invoice(self.tokens, self.today, "", self.user)
        with self.assertRaises(ValidationError):
            undo_invoice(batch.pk, "재전송", self.user)
        new = record_invoice([r.token for r in completed_rows() if r.billable], self.today, "DEMO-01", self.user)
        self.assertNotEqual(new.pk, batch.pk)

    def test_different_customer_and_stale_data(self):
        """업체명이 같아도 다른 업체를 섞거나 출고 금액이 바뀐 경우 전체를 거절한다."""
        self.ticket.company = Company.objects.create(name=self.customer.name)
        self.ticket.save()
        split = [r.token for r in completed_rows() if r.billable]
        with self.assertRaises(ValidationError):
            record_invoice(split, self.today, "", self.user)
        self.ticket.company = self.customer
        self.ticket.repair_cost += 100
        self.ticket.save()
        with self.assertRaises(ValidationError):
            record_invoice(self.tokens, self.today, "", self.user)
        self.assertFalse(InvoiceBatch.objects.exists())

    def test_bad_or_repeated_request(self):
        """조작된 선택값, 미완료, 0원, 중복 및 기간 밖 발행일을 검증한다."""
        for selection in ["{}", "null", '["bad"]', '["as::bad"]', "[]"]:
            self.client.post(url("closing"), {"selection": selection, "issued_on": self.today})
        free = next(r.token for r in completed_rows() if not r.total)
        for rows in [self.tokens + [free], self.tokens * 2, self.tokens + ["delivery:999:invalid"]]:
            with self.assertRaises(ValidationError):
                record_invoice(rows, self.today, "", self.user)
        for days in [1, -1]:
            with self.assertRaises(ValidationError):
                record_invoice(self.tokens, self.today + timedelta(days=days), "", self.user)
        self.assertFalse(InvoiceBatch.objects.exists())
        record_invoice(self.tokens[:1], self.today, "A", self.user)
        with self.assertRaises(ValidationError):
            record_invoice(self.tokens, self.today, "", self.user)
        with self.assertRaises(ValidationError):
            record_invoice(self.tokens[1:], self.today, "A", self.user)
        self.assertEqual(InvoiceBatch.objects.count(), 1)
        self.assertEqual(InvoiceEntry.objects.count(), 1)

    def test_legacy_checks_and_unrepaired(self):
        """과거 체크 날짜는 추측하지 않으며 미수리 반출은 금액을 청구하지 않는다."""
        self.ticket.tax_invoice = True
        self.ticket.save()
        self.quote.tax_on = self.today
        self.quote.save()
        billed = [r for r in completed_rows() if r.invoiced]
        self.assertEqual(len(billed), 2)
        self.assertIsNone(next(r.invoice_day for r in billed if r.kind == "as"))
        self.assertFalse(any(r.billable for r in completed_rows()))
        self.ticket.tax_invoice = False
        self.ticket.status = ASTicket.Status.SHIPPED_UNREPAIRED
        self.ticket.save()
        row = next(r for r in completed_rows() if r.kind == "as" and r.pk == self.ticket.pk)
        self.assertFalse(row.billable)
        self.assertEqual(row.total, 0)
        self.assertTrue(row.warning)
        filtered = self.client.get(url("closing"), {"customer": self.customer.pk, "kind": "delivery"})
        self.assertContains(filtered, "경고가 표시된 건")
        self.assertNotContains(filtered, "월마감 PDF")
        self.assertEqual(self.client.get(url("monthly_file", self.customer.pk, self.month, "pdf")).status_code, 302)

    def test_split_delivery_and_month_boundary(self):
        """한 견적이 두 달에 걸쳐 납품될 때 각 달과 발행 확인 대상을 분리한다."""
        prior = self.today.replace(day=1) - timedelta(days=1)
        line = self.statement.lines.get(quote_line__code="F-10")
        line.quantity = 1
        line.save()
        first = Statement.objects.create(quote=self.quote, delivered_on=prior, issued_on=prior, created_by=self.user)
        StatementLine.objects.create(statement=first, quote_line=line.quote_line, quantity=1)
        response = self.client.get(url("closing"), {"customer": self.customer.pk, "month": prior.isoformat()[:7]})
        self.assertEqual(response.context["summary"]["total"], 19800)
        self.assertEqual(len(completed_rows(start=self.today)), 3)
        for stmt, state in [(first, "partial"), (self.statement, "yes")]:
            token = completed_rows(statement_ids=[stmt.pk], ticket_ids=[])[0].token
            record_invoice([token], self.today, "", self.user)
            self.assertContains(self.client.get(url("status"), {"tax": state}), self.quote.number)
            self.client.post(url("detail", self.quote.pk), {"action": "tax", "day": self.today})
            self.assertEqual(InvoiceBatch.objects.count(), 1 if state == "partial" else 2)
        self.assertEqual(len(completed_rows(start=prior, end=self.today)), 4)

    def test_month_export_scope(self):
        """발행 여부나 화면 필터와 무관하게 한 업체의 실제 월 전체만 출력한다."""
        response = self.client.get(url("closing"), {"kind": "delivery", "customer": self.customer.pk})
        self.assertEqual(response.context["summary"]["total"], 72600)
        self.assertEqual(response.context["month_total"]["total"], 122100)
        self.assertContains(response, "월마감 PDF")
        xlsx = self.client.get(url("monthly_file", self.customer.pk, self.month, "xlsx"))
        book = load_workbook(BytesIO(xlsx.content))
        cells = [c.value for line in book.active for c in line]
        self.assertIn(122100, cells)
        self.assertNotIn("DEMO-103", str(cells))
        pdf = self.client.get(url("monthly_file", self.customer.pk, self.month, "pdf"))
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        self.assertIn("no-store", pdf["Cache-Control"])
        for pk, period in [(self.customer.pk, "bad"), (Company.objects.get(name="고객사 A").pk, self.month)]:
            self.assertEqual(self.client.get(url("monthly_file", pk, period, "pdf")).status_code, 404)

    def test_quote_confirmation_after_undo_requires_refresh(self):
        """마감 묶음을 해제하면 그 전에 열린 단독 확인 화면도 무효가 된다."""
        path = url("detail", self.quote.pk)
        old = self.client.get(path).context["billing_revision"]
        batch = record_invoice(self.tokens, self.today, "", self.user)
        undo_invoice(batch.pk, "잘못된 대상", self.user)
        self.client.post(path, {"day": self.today, "action": "tax", "billing_revision": old})
        self.assertFalse(InvoiceEntry.objects.filter(active=True).exists())

    def test_invoiced_repair_snapshot_and_customer_change(self):
        """장비명 변경 뒤에도 발행 당시 표기를 유지하고 다른 사업자로 출력하지 않는다."""
        row = next(r for r in completed_rows() if r.kind == "as" and r.billable)
        record_invoice([row.token], self.today, "", self.user)
        tool = self.ticket.tool
        tool.model_name = "신규 장비명"
        tool.save()
        self.customer.business_number = "000-00-00009"
        self.customer.save()
        updated = next(r for r in completed_rows() if r.kind == "as" and r.pk == self.ticket.pk)
        self.assertEqual(updated.description, row.description)
        self.assertTrue(updated.warning)
        self.assertEqual(self.client.get(url("monthly_file", self.customer.pk, self.month, "xlsx")).status_code, 302)

    def test_free_statement_does_not_keep_quote_outstanding(self):
        """유상분과 따로 보낸 무상분은 세금계산서에 포함하지 않아도 전체 확인으로 기록한다."""
        free = self.statement.lines.get(quote_line__code="F-10")
        free.quote_line.price = 0
        free.quote_line.save()
        free.statement = Statement.objects.create(quote=self.quote, delivered_on=self.today,
                                                  issued_on=self.today, created_by=self.user)
        free.save()
        path = url("detail", self.quote.pk)
        revision = self.client.get(path).context["billing_revision"]
        self.assertTrue(revision)
        self.client.post(path, {"day": self.today, "action": "tax", "billing_revision": revision})
        self.assertEqual(InvoiceEntry.objects.get().statement_id, self.statement.pk)
        self.assertContains(self.client.get(url("status"), {"tax": "yes"}), self.quote.number)

    def test_permissions(self):
        """미승인 접근, 일반 직원의 직접 파일 요청, CSRF 없는 확인을 차단한다."""
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post(url("closing"), {"row": self.tokens}).status_code, 403)
        batch = record_invoice(self.tokens, self.today, "", self.user)
        self.user.user_permissions.clear()
        for path in [url("closing"), url("invoice", batch.pk), url("invoices"),
                     url("monthly_file", self.customer.pk, self.month, "xlsx")]:
            self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.post(url("invoice", batch.pk), {"action": "undo", "reason": "무권한"}).status_code, 403)
        self.assertTrue(InvoiceEntry.objects.filter(active=True).exists())
        self.assertNotContains(self.client.get("/"), url("closing"))
        self.client.logout()
        self.assertRedirects(self.client.get(url("closing")), "/")
