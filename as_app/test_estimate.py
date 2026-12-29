"""재사용할 AS 견적서의 발행 표시와 이력 보호를 검사한다."""

import json
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import ASTicket, Brand, Company, Tool


class EstimateTests(TestCase):
    """미리보기에서 보내는 입력으로 PDF와 DB의 발행 상태를 확인한다."""

    def setUp(self):
        """견적 대상 한 건과 일반 작업자 세션을 준비한다."""
        self.client.force_login(get_user_model().objects.create_user("as_worker", is_staff=True))
        self.ticket = ASTicket.objects.create(
            inbound_date=date(2026, 1, 1), company=Company.objects.create(name="시험 거래처"),
            tool=Tool.objects.create(brand=Brand.objects.create(name="시험 브랜드"), model_name="A-1"),
            serial_number="AS-1", status=ASTicket.Status.ESTIMATE_DONE,
        )
        self.url = reverse("admin:as_app_estimateticket_estimate_preview")
        self.form = {"estimate_data": json.dumps([{
            "ticket_id": self.ticket.pk, "company_name": "시험 & 거래처", "model_name": "A-1",
            "serial_number": "AS-1", "total_price": 30000, "nego_price": 27000,
            "parts": [{"name": "공임 <조립>", "code": "A1", "quantity": 2, "unit_price": 15000,
                       "amount": 30000, "remark": "기호 <b> 그대로 인쇄"}],
        }])}

    def test_estimate_generated_without_changing_invoice(self):
        """견적서에 포함된 기호는 일반 문자로 처리하고 세금계산서 상태는 유지한다."""
        response = self.client.post(self.url, self.form)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(b"".join(response.streaming_content).startswith(b"%PDF-"))
        self.ticket.refresh_from_db()
        self.assertTrue(self.ticket.estimate_status)
        self.assertFalse(self.ticket.tax_invoice)

    def test_generation_error_does_not_mark_estimate(self):
        """인쇄 준비에 실패한 견적을 발행 완료로 기록하지 않는다."""
        with patch("as_app.utils.pdf_export.generate_custom_pdf_estimate", side_effect=ValueError):
            response = self.client.post(self.url, self.form)
        self.assertRedirects(response, reverse("admin:as_app_estimateticket_changelist"))
        self.ticket.refresh_from_db()
        self.assertFalse(self.ticket.estimate_status)

    def test_worker_cannot_delete_history(self):
        """작업자가 통합 이력에서 티켓을 직접 또는 일괄 삭제할 수 없다."""
        url = reverse("admin:as_app_ashistory_delete", args=[self.ticket.pk])
        for model in ["ashistory", "inboundticket", "outboundticket"]:
            with self.subTest(model=model):
                delete = reverse(f"admin:as_app_{model}_delete", args=[self.ticket.pk])
                self.assertIn(self.client.post(delete, {"post": "yes"}).status_code, (403, 302))
                self.assertTrue(ASTicket.objects.filter(pk=self.ticket.pk).exists())
        self.client.post(reverse("admin:as_app_ashistory_changelist"), {
            "action": "delete_selected", "_selected_action": [self.ticket.pk], "post": "yes",
        })
        self.assertTrue(ASTicket.objects.filter(pk=self.ticket.pk).exists())
        self.client.force_login(get_user_model().objects.create_superuser("as_manager"))
        self.assertEqual(self.client.get(url).status_code, 200)
