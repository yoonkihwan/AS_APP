"""기존 화면과 상태 등록에서 출고·의뢰 및 상태 정정의 처리 조건을 확인한다."""

from datetime import date

from django.urls import reverse
from django.utils import timezone

from .models import ASTicket, OutsourceCompany
from .test_admin_workflows import AdminWorkflowCase

Status = ASTicket.Status


class DispatchTests(AdminWorkflowCase):
    """현행 메뉴와 숨겨진 구 화면에서 같은 입고 자료를 처리해 본다."""

    def test_shipping_actions_reject_mixed_states_and_revert_by_origin(self):
        """수리 여부가 섞인 선택은 거부하고 두 출고 종류를 서로 다른 상태로 되돌린다."""
        repaired = self.ticket("R", Status.REPAIRED)
        pending = self.ticket("P", Status.HOLD)
        for action in ("action_ship_today", "action_ship_unrepaired_today"):
            self.action(action, repaired, pending)
            self.assertFalse(ASTicket.objects.exclude(outbound_date=None).exists())
        for item, action, shipped, rollback, previous in [
            (
                repaired,
                "action_ship_with_date",
                Status.SHIPPED,
                "revert_shipped_to_repaired",
                Status.REPAIRED,
            ),
            (
                pending,
                "action_ship_unrepaired_with_date",
                Status.SHIPPED_UNREPAIRED,
                "revert_shipped_unrepaired_to_inbound",
                Status.INBOUND,
            ),
        ]:
            page = self.action(action, item)
            self.assertTemplateUsed(page, "admin/as_app/outbound_date_select.html")
            self.assertEqual(page.context["action_name"], action)
            self.action(action, item, confirm="yes", outbound_date="2026-02-11")
            item.refresh_from_db()
            self.assertEqual((item.status, item.outbound_date), (shipped, date(2026, 2, 11)))
            self.action(rollback, item, screen="ashistory")
            item.refresh_from_db()
            self.assertEqual((item.status, item.outbound_date), (previous, None))

    def test_outsource_and_revert(self):
        """일괄 의뢰 시 메모를 보존하고 의뢰 취소 시 업체와 날짜 연결을 해제한다."""
        company = OutsourceCompany.objects.create(name="테스트 외주사")
        item = self.ticket()
        item.repair_content = "이전 메모"
        item.save()
        page = self.action("action_outsource", item)
        self.assertTemplateUsed(page, "admin/as_app/action_outsource.html")
        self.action(
            "action_outsource",
            item,
            confirm="yes",
            outsource_company=company.pk,
            outsource_date="2026-02-05",
        )
        item.refresh_from_db()
        self.assertEqual(item.status, Status.OUTSOURCED)
        self.assertEqual(item.outsource_company, company)
        self.assertEqual(item.repair_content, "이전 메모\n테스트 외주사 수리의뢰 (2026-02-05~)")
        self.action("revert_outsourced_to_inbound", item, screen="ashistory")
        item.refresh_from_db()
        self.assertEqual(
            (item.status, item.outsource_company, item.outsource_date), (Status.INBOUND, None, None)
        )

    def test_legacy_single_urls(self):
        """이전 의뢰·출고 양식의 링크와 날짜 지정 제출을 검증한다."""
        company = OutsourceCompany.objects.create(name="테스트 외주사")
        item = self.ticket()
        url = reverse("admin:as_app_outsourcedticket_outsource_single", args=[item.pk])
        self.assertTemplateUsed(self.client.get(url), "admin/as_app/action_outsource_single.html")
        self.client.post(url, {"outsource_company": company.pk})
        item.refresh_from_db()
        self.assertEqual((item.status, item.outsource_date), (Status.OUTSOURCED, timezone.localdate()))
        repaired = self.ticket("OUT", Status.REPAIRED)
        url = reverse("admin:as_app_outboundticket_outbound_single", args=[repaired.pk])
        self.assertTemplateUsed(self.client.get(url), "admin/as_app/outbound_single.html")
        self.client.post(url, {"outbound_date": "2026-02-09"})
        repaired.refresh_from_db()
        self.assertEqual((repaired.status, repaired.outbound_date), (Status.SHIPPED, date(2026, 2, 9)))

    def test_legacy_date_form_posts_back_to_status_registration(self):
        """구 화면에서 고른 수리완료 티켓을 현행 공용 출고 양식으로 전달한다."""
        repaired = self.ticket("R", Status.REPAIRED)
        pending = self.ticket("P", Status.INBOUND)
        page = self.action("mark_as_shipped_with_date", repaired, pending, screen="outboundticket")
        self.assertTemplateUsed(page, "admin/as_app/outbound_date_select.html")
        self.assertEqual(page.context["selected_pks"], [repaired.pk])
        self.assertContains(page, 'name="action" value="action_ship_with_date"')
        self.assertContains(page, f'name="_selected_action" value="{repaired.pk}"')
        target = reverse("admin:as_app_statusregistration_changelist")
        self.assertContains(page, f'action="{target}"')
        self.client.post(
            target,
            {
                "action": page.context["action_name"],
                "confirm": "yes",
                page.context["action_checkbox_name"]: page.context["selected_pks"],
                "outbound_date": "2026-02-03",
            },
        )
        repaired.refresh_from_db()
        pending.refresh_from_db()
        self.assertEqual((repaired.status, repaired.outbound_date), (Status.SHIPPED, date(2026, 2, 3)))
        self.assertEqual((pending.status, pending.outbound_date), (Status.INBOUND, None))

    def test_direct_legacy_date_and_today_rules(self):
        """구 출고 직접 제출은 유효한 날짜가 필요하고 상태 등록에서만 빈 날짜를 오늘로 채운다."""
        item = self.ticket("R", Status.REPAIRED)
        for value in ("", "2026-02-30"):
            self.action(
                "mark_as_shipped_with_date",
                item,
                screen="outboundticket",
                confirm="yes",
                outbound_date=value,
            )
            item.refresh_from_db()
            self.assertEqual((item.status, item.outbound_date), (Status.REPAIRED, None))
        self.action("action_ship_with_date", item, confirm="yes", outbound_date="")
        item.refresh_from_db()
        self.assertEqual((item.status, item.outbound_date), (Status.SHIPPED, timezone.localdate()))

    def test_legacy_single_requires_staff_and_matching_state(self):
        """직원 인증과 대상 상태 검사를 통과해야 단건 처리가 가능하다."""
        pending = self.ticket()
        repaired = self.ticket("R", Status.REPAIRED)
        company = OutsourceCompany.objects.create(name="외주")
        for name, valid, invalid in [
            ("outboundticket_outbound_single", repaired, pending),
            ("outsourcedticket_outsource_single", pending, repaired),
        ]:
            self.client.logout()
            url = reverse(f"admin:as_app_{name}", args=[valid.pk])
            response = self.client.post(url, {"outsource_company": company.pk})
            self.assertEqual(response.status_code, 302)
            self.assertIn(reverse("admin:login"), response.url)
            self.client.force_login(self.user)
            url = reverse(f"admin:as_app_{name}", args=[invalid.pk])
            self.client.post(url, {"outsource_company": company.pk})
        pending.refresh_from_db()
        repaired.refresh_from_db()
        self.assertEqual((pending.status, repaired.status), (Status.INBOUND, Status.REPAIRED))

    def test_outsource_errors_and_legacy_action(self):
        """의뢰업체와 날짜가 유효하고 선택 건이 입고 상태일 때만 의뢰를 저장한다."""
        item = self.ticket()
        other = self.ticket("R", Status.REPAIRED)
        company = OutsourceCompany.objects.create(name="외주")
        self.action("action_outsource", item, other, confirm="yes", outsource_company=company.pk)
        for pk, value in [("", ""), (company.pk, "2026-02-30"), ("invalid", "")]:
            self.action(
                "action_outsource", item, confirm="yes", outsource_company=pk, outsource_date=value
            )
        item.refresh_from_db()
        self.assertEqual(item.status, Status.INBOUND)
        self.action(
            "mark_as_outsourced",
            item,
            other,
            screen="outsourcedticket",
            confirm="yes",
            outsource_company=company.pk,
        )
        item.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((item.status, item.outsource_company), (Status.OUTSOURCED, company))
        self.assertEqual(other.status, Status.REPAIRED)

    def test_hold_eligibility_depends_on_screen(self):
        """견적완료 건은 상태 등록에서만 보류 가능하고 이력에서 해제하면 수리완료가 된다."""
        item = self.ticket()
        self.action("action_mark_estimate_done", item)
        self.action("mark_as_hold", item, screen="ashistory")
        item.refresh_from_db()
        self.assertEqual(item.status, Status.ESTIMATE_DONE)
        self.action("action_mark_hold", item)
        item.refresh_from_db()
        self.assertEqual((item.status, item.hold_date), (Status.HOLD, timezone.localdate()))
        self.action("revert_hold_to_previous", item, screen="ashistory")
        item.refresh_from_db()
        self.assertEqual((item.status, item.hold_date), (Status.REPAIRED, None))

    def test_repair_cancel_and_document_reset(self):
        """수리 취소는 수리 내역만 초기화하고 증빙 상태는 각 초기화 작업에서 따로 처리한다."""
        item = self.ticket()
        item.repair_content = "작업"
        item.repair_cost = 1500
        item.tax_invoice = item.estimate_status = True
        item.save()
        item.ticket_used_parts.create(part=self.part, applied_price=1500)
        self.action("action_mark_repaired", item)
        self.action("revert_repaired_to_inbound", item, screen="ashistory")
        item.refresh_from_db()
        self.assertEqual((item.status, item.repair_cost, item.repair_content), (Status.INBOUND, 0, ""))
        self.assertFalse(item.ticket_used_parts.exists())
        self.assertTrue(item.estimate_status and item.tax_invoice)
        self.action("reset_estimate_status", item, screen="ashistory")
        item.refresh_from_db()
        self.assertFalse(item.estimate_status)
        self.assertTrue(item.tax_invoice)
        self.action("reset_tax_invoice", item, screen="ashistory")
        item.refresh_from_db()
        self.assertFalse(item.tax_invoice)
