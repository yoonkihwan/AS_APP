"""수량·무상·장비별 단가와 AS 출고, 보관 문서, 통합 마감 사이의 정합성을 확인한다."""

import json
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from delivery.billing import record_invoice, undo_invoice
from delivery.completed import completed_rows

from .admin_views.pricing import estimate_price, repair_amounts
from .issuing import issue_statement
from .models import ASDocument, ASTicket, Company
from .test_admin_workflows import AdminWorkflowCase, Status


@override_settings(DELIVERY_REVIEW=True)
class RepairDocumentTests(AdminWorkflowCase):
    """실제 관리자 경로에서 문서를 발행하고 저장 원본을 다시 내려받는다."""

    def setUp(self):
        """가상 거래처 이름과 수리 견적 화면 주소를 준비한다."""
        super().setUp()
        self.company.estimate_company_name = "가상 수리 고객"
        self.company.save()
        self.preview = reverse("admin:as_app_estimateticket_estimate_preview")
        self.documents = reverse("admin:as_app_as_documents")

    def estimate(self, ticket, qty, free=False):
        """가격 미기입 상태에서 매출처 단가로 견적을 등록한다."""
        data = {"selected_parts": [self.part.pk], f"part_qty_{self.part.pk}": qty, "status": Status.INBOUND}
        if free:
            data["is_free"] = "on"
        response = self.client.post(reverse("admin:as_app_estimateregistration_change", args=[ticket.pk]), data)
        ticket.refresh_from_db()
        return response

    def ship(self, serial="S", free=False):
        """견적완료, 수리완료, 수리 출고를 순서대로 기록한다."""
        ticket = self.ticket(serial)
        self.estimate(ticket, 3, free)
        self.action("action_mark_repaired", ticket)
        self.action("action_ship_today", ticket)
        ticket.refresh_from_db()
        return ticket

    def test_price_group_display_and_invalid_edit(self):
        """기본 그룹이 없어도 실제 적용할 수 있는 단가를 보여 주고 잘못된 저장을 막는다."""
        listing = reverse("admin:as_app_part_changelist")
        self.assertContains(self.client.get(listing), "1,234원")
        edit = reverse("admin:as_app_part_change", args=[self.part.pk])
        response = self.client.post(edit, {
            "brand": self.tool.brand_id, "part_type": "part", "name": self.part.name,
            f"price_group_{self.category.pk}": "-1",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.part.group_prices.get().price, 1234)

    def test_quantity_preserves_snapshot(self):
        """단가를 개정해도 기존 적용 단가에 수량과 두 단계 원 단위 절사를 반영한다."""
        ticket = self.ticket()
        ticket.ticket_used_parts.create(part=self.part, applied_price=113, quantity=2)
        url = reverse("admin:as_app_estimateregistration_change", args=[ticket.pk])
        self.assertContains(self.client.get(url), "113원")
        self.assertContains(self.estimate(ticket, 0), "수량은")
        self.assertEqual(ticket.status, Status.INBOUND)
        self.assertEqual(self.estimate(ticket, 3).status_code, 302)
        self.assertEqual(ticket.ticket_used_parts.get().quantity, 3)
        self.assertEqual(repair_amounts(ticket), (305, 30, 335))
        row = json.loads(self.client.get(self.preview, {"ids": ticket.pk}).context["tickets_data_json"])[0]
        self.assertEqual(row["parts"][0]["quantity"], 3)
        self.assertEqual(row["total_price"], 339)
        self.assertEqual(row["nego_price"], 305)

    def test_price_inverse_and_exclusions(self):
        """원 미만 절사 후의 공급가액·세금 합을 보존한다. 미수리 반출은 영수액이 없다."""
        ticket = self.ticket()
        for amount in range(1000):
            base = estimate_price(amount)
            ticket.repair_cost = base + base // 10
            self.assertEqual(repair_amounts(ticket), (base, base // 10, ticket.repair_cost))
        ticket.status = Status.SHIPPED_UNREPAIRED
        self.assertEqual(repair_amounts(ticket), (0, 0, 0))

    def test_free_with_parts(self):
        """부품 수량과 단가는 유지하지만 고객 청구액은 0원으로 통일한다."""
        ticket = self.ship(free=True)
        self.assertEqual(ticket.repair_cost, 0)
        self.assertEqual(ticket.ticket_used_parts.get().quantity, 3)
        row = json.loads(self.client.get(self.preview, {"ids": ticket.pk}).context["tickets_data_json"])[0]
        self.assertEqual((row["total_price"], row["nego_price"]), (3702, 0))
        self.assertFalse(completed_rows()[0].billable)

    def test_free_without_parts(self):
        """사용 부품 없이 처리한 전액 무상 건도 0원 한 줄로 발행한다."""
        ticket = self.ticket()
        self.client.post(reverse("admin:as_app_estimateregistration_change", args=[ticket.pk]),
                         {"status": Status.INBOUND, "is_free": "on"})
        rows = self.client.get(self.preview, {"ids": ticket.pk}).context["tickets_data_json"]
        response = self.client.post(self.preview, {"estimate_data": rows})
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(ASDocument.objects.get().total, 0)

    def test_history_quantity_not_manual_amount(self):
        """이력에서 금액을 변조해도 적용 단가와 변경한 수량 기준으로 다시 계산한다."""
        ticket = self.ticket()
        self.estimate(ticket, 1)
        line = ticket.ticket_used_parts.get()
        url = reverse("admin:as_app_ashistory_change", args=[ticket.pk])
        self.assertNotContains(self.client.get(url), 'name="repair_cost"')
        response = self.client.post(url, {
            "status": ticket.status, "inbound_date": ticket.inbound_date.isoformat(),
            "serial_number": ticket.serial_number, "repair_cost": 50, "tax_invoice": "on",
            "ticket_used_parts-TOTAL_FORMS": "1", "ticket_used_parts-INITIAL_FORMS": "1",
            "ticket_used_parts-0-id": line.pk, "ticket_used_parts-0-ticket": ticket.pk,
            "ticket_used_parts-0-applied_price": "100", "ticket_used_parts-0-quantity": "2",
        })
        self.assertEqual(response.status_code, 302)
        ticket.refresh_from_db()
        self.assertFalse(ticket.tax_invoice)
        self.assertEqual(repair_amounts(ticket), (2221, 222, 2443))

    def test_estimate_storage_reprint_void(self):
        """발행 PDF는 기준정보 변경 후에도 유지되고 취소 이력은 지워지지 않는다."""
        ticket = self.ticket()
        self.estimate(ticket, 2)
        rows = self.client.get(self.preview, {"ids": ticket.pk}).context["tickets_data_json"]
        response = self.client.post(self.preview, {"estimate_data": rows})
        self.assertEqual(response["Content-Type"], "application/pdf")
        original = b"".join(response.streaming_content)
        self.client.post(self.preview, {"estimate_data": rows})
        doc = ASDocument.objects.get()
        self.part.name = "명칭 변경"
        self.part.save()
        self.assertContains(self.client.get(self.documents, {"ticket": ticket.pk}), doc.number)
        download = reverse("admin:as_app_as_pdf", args=[doc.pk])
        self.assertEqual(b"".join(self.client.get(download).streaming_content), original)
        void = reverse("admin:as_app_as_void", args=[doc.pk])
        self.assertEqual(self.client.get(void).status_code, 405)
        self.client.post(void, {"reason": "  "})
        doc.refresh_from_db()
        self.assertIsNone(doc.voided_at)
        self.action("reset_estimate_status", ticket, screen="ashistory")
        ticket.refresh_from_db()
        self.assertTrue(ticket.estimate_status)
        self.client.post(void, {"reason": "수량 정정"})
        ticket.refresh_from_db()
        self.assertFalse(ticket.estimate_status)
        self.assertContains(self.client.get(self.documents), "수량 정정")
        self.client.post(self.preview, {"estimate_data": rows})
        self.assertEqual(ASDocument.objects.count(), 2)
        self.client.logout()
        self.assertEqual(self.client.get(download).status_code, 302)

    def test_estimate_rejects_invalid_or_duplicate(self):
        """합계가 일치하지 않거나 같은 티켓이 반복된 요청은 발행하지 않는다."""
        ticket = self.ticket()
        self.estimate(ticket, 1)
        row = json.loads(self.client.get(self.preview, {"ids": ticket.pk}).context["tickets_data_json"])[0]
        changed = {**row, "parts": [{**row["parts"][0], "unit_price": 100}], "total_price": 100, "nego_price": 90}
        for payload in [[row, row], [{**row, "total_price": 1}], [{**row, "parts": []}],
                        [changed], [{**row, "nego_price": 100}]]:
            self.client.post(self.preview, {"estimate_data": json.dumps(payload)})
            self.assertFalse(ASDocument.objects.exists())

    def test_statement_combines_only_shipped_same_company(self):
        """티켓별 공급가액·세액을 더하고 중복 또는 연관 없는 명세서 발행을 막는다."""
        charged = self.ship()
        free = self.ship("F", True)
        other = self.ship("D")
        other.company = Company.objects.create(name="다른 수리 고객")
        other.save()
        pending = self.ticket("P")
        with self.assertRaises(ValidationError):
            issue_statement([charged.pk, pending.pk], self.user)
        with self.assertRaises(ValidationError):
            issue_statement([charged.pk, other.pk], self.user)
        response = self.action("export_statement", charged, free, screen="ashistory")
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(b"".join(response.streaming_content).startswith(b"%PDF"))
        doc = ASDocument.objects.get()
        self.assertEqual(doc.total, charged.repair_cost)
        self.assertEqual(doc.tickets.count(), 2)
        self.assertEqual(doc.pk, issue_statement([free.pk, charged.pk], self.user).pk)
        with self.assertRaises(ValidationError):
            issue_statement([charged.pk], self.user)
        self.action("revert_shipped_to_repaired", charged, screen="ashistory")
        charged.refresh_from_db()
        self.assertEqual(charged.status, Status.SHIPPED)
        void = reverse("admin:as_app_as_void", args=[doc.pk])
        self.client.post(void, {"reason": "잘못된 출고일"})
        self.action("revert_shipped_to_repaired", charged, screen="ashistory")
        charged.refresh_from_db()
        self.assertEqual(charged.status, Status.REPAIRED)

    def test_failed_pdf_rolls_back(self):
        """생성 과정이 실패하면 PDF가 없는 발행 행을 남기지 않는다."""
        ticket = self.ship()
        with patch("as_app.issuing.repair_statement_pdf", side_effect=ValueError):
            with self.assertRaises(ValueError):
                issue_statement([ticket.pk], self.user)
        self.assertFalse(ASDocument.objects.exists())

    def test_invoice_blocks_history_and_legacy_toggle(self):
        """묶음 확인은 이력과 세금 체크의 혼합 요청에서도 보호한다."""
        ticket = self.ship()
        row = completed_rows()[0]
        batch = record_invoice([row.token], timezone.localdate().isoformat(), "", self.user)
        other = self.ship("Z")
        self.action("revert_shipped_to_repaired", ticket, other, screen="ashistory")
        self.action("reset_tax_invoice", ticket, screen="ashistory")
        self.client.post(reverse("admin:as_app_taxinvoiceticket_change", args=[ticket.pk]), {})
        self.client.post(reverse("admin:as_app_ashistory_change", args=[ticket.pk]), {"repair_cost": 0})
        tax = reverse("admin:as_app_taxinvoiceticket_changelist")
        self.client.post(tax, {
            "_save": "1", "form-TOTAL_FORMS": "2", "form-INITIAL_FORMS": "2",
            "form-0-id": ticket.pk, "form-1-id": other.pk, "form-1-tax_invoice": "on",
        })
        other.refresh_from_db()
        ticket.refresh_from_db()
        self.assertTrue(other.tax_invoice)
        self.assertTrue(ticket.tax_invoice)
        self.assertEqual(ticket.repair_cost, row.total)
        self.assertEqual(ticket.status, Status.SHIPPED)
        self.assertEqual(other.status, Status.SHIPPED)
        undo_invoice(batch.pk, "확인 해제", self.user)
        self.action("revert_shipped_to_repaired", ticket, screen="ashistory")
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, Status.REPAIRED)

    def test_outbound_valid_date(self):
        """한 건이라도 미래나 입고 전 출고라면 상태를 변경하지 않는다."""
        ticket = self.ticket(status=Status.REPAIRED)
        for day in [ticket.inbound_date - timedelta(days=1), timezone.localdate() + timedelta(days=1)]:
            self.action("action_ship_with_date", ticket, confirm="yes", outbound_date=day.isoformat())
            ticket.refresh_from_db()
            self.assertEqual(ticket.status, Status.REPAIRED)
