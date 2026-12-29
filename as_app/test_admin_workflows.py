"""기존 AS 관리자 주소를 통해 입고·견적·출고·이력 처리 결과를 검증한다."""

import json
from datetime import date

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from . import admin as as_admin
from .models import (
    ASTicket,
    Brand,
    Company,
    CompanyCategory,
    InboundBatch,
    Part,
    PartPrice,
    RepairPreset,
    Tool,
)

Status = ASTicket.Status


class AdminWorkflowCase(TestCase):
    """AS 업무별 회귀 검증에 필요한 작업자와 입고 자료를 준비한다."""

    @classmethod
    def setUpTestData(cls):
        """업체별 단가와 장비가 있는 가상 사업장을 구성한다."""
        cls.user = get_user_model().objects.create_user("repair_worker", is_staff=True)
        cls.category = CompanyCategory.objects.create(name="테스트 단가")
        cls.company = Company.objects.create(name="테스트 매출처", price_group=cls.category)
        cls.tool = Tool.objects.create(
            brand=Brand.objects.create(name="테스트 브랜드"), model_name="TEST-100"
        )
        cls.part = Part.objects.create(brand=cls.tool.brand, name="일반 부품")
        cls.price = PartPrice.objects.create(part=cls.part, category=cls.category, price=1234)

    def setUp(self):
        """각 요청은 일반 작업자의 권한으로 수행한다."""
        self.client.force_login(self.user)

    def ticket(self, serial="001", status=Status.INBOUND):
        """일정한 입고 정보로 시리얼과 상태가 다른 티켓을 생성한다."""
        return ASTicket.objects.create(
            company=self.company,
            tool=self.tool,
            serial_number=serial,
            inbound_date=date(2026, 2, 1),
            status=status,
        )

    def action(self, action, *tickets, screen="statusregistration", **fields):
        """실제 관리 목록의 선택 항목과 확인 화면 입력을 함께 전송한다."""
        return self.client.post(
            reverse(f"admin:as_app_{screen}_changelist"),
            {
                "action": action,
                "_selected_action": [t.pk for t in tickets],
                **fields,
            },
        )


class AdminWorkflowTests(AdminWorkflowCase):
    """입고와 수리, 견적등록을 기존 관리자 주소에서 처리해 본다."""

    def test_registration_order_and_import_paths(self):
        """관리 화면을 분리해도 기존 등록 순서와 관리자 클래스 이름을 유지한다."""
        screens = [
            "CompanyCategory",
            "Company",
            "Brand",
            "Tool",
            "Part",
            "RepairPreset",
            "OutsourceCompany",
            "InboundBatch",
            "InboundTicket",
            "RepairTicket",
            "HoldTicket",
            "OutsourcedTicket",
            "OutboundTicket",
            "ASHistory",
            "EstimateTicket",
            "TaxInvoiceTicket",
            "ImprovementRequest",
            "EstimateRegistration",
            "StatusRegistration",
        ]
        models = [getattr(as_admin, name) for name in screens]
        self.assertEqual([model for model in admin.site._registry if model in models], models)
        for model in models:
            self.assertIs(
                type(admin.site.get_model_admin(model)), getattr(as_admin, f"{model.__name__}Admin")
            )

    def test_as_company_admin_keeps_estimate_name_and_brand_lookup(self):
        """AS 전용 견적서 업체명과 수리세트 장비 검색 경로를 보존한다."""
        url = reverse("admin:master_data_company_change", args=[self.company.pk])
        self.assertContains(self.client.get(url), 'name="estimate_company_name"')
        lookup = reverse("admin:api_tools_for_brand", args=[self.tool.brand_id])
        self.assertEqual(
            self.client.get(lookup).json()["tools"],
            [
                {"id": self.tool.pk, "model_name": self.tool.model_name},
            ],
        )

    def test_bulk_inbound_and_duplicate_rejection(self):
        """쉼표와 번호 없는 수량 입력을 풀고 활성 시리얼이 겹치는 두 번째 묶음은 막는다."""
        url = reverse("admin:as_app_inboundbatch_add")
        form = {
            "inbound_date": "2026-02-01",
            "company": self.company.pk,
            "manager": "담당",
            "tickets-TOTAL_FORMS": "2",
            "tickets-INITIAL_FORMS": "0",
            "tickets-0-brand": self.tool.brand_id,
            "tickets-0-tool": self.tool.pk,
            "tickets-0-serial_number": "B01, B02",
            "tickets-1-brand": self.tool.brand_id,
            "tickets-1-tool": self.tool.pk,
            "tickets-1-no_serial_number": "on",
            "tickets-1-quantity": 2,
        }
        self.assertRedirects(self.client.post(url, form), url)
        tickets = InboundBatch.objects.get().tickets.filter(manager="담당")
        self.assertEqual(tickets.count(), 4)
        self.assertEqual(tickets.filter(serial_number__in=["B01", "B02"]).count(), 2)
        self.assertEqual(tickets.filter(serial_number__startswith="없음-").count(), 2)
        self.client.post(url, form)
        self.assertEqual(InboundBatch.objects.count(), 1)
        self.assertEqual(ASTicket.objects.count(), 4)

    def test_estimate_form_uses_company_prices_and_common_parts(self):
        """공용 및 같은 장비용 부품만 선택할 수 있고 세트 금액에는 매출처 단가를 쓴다."""
        item = self.ticket()
        other_tool = Tool.objects.create(brand=self.tool.brand, model_name="OTHER")
        other = Part.objects.create(brand=self.tool.brand, name="타 모델 부품")
        other.tools.add(other_tool)
        labor = Part.objects.create(brand=self.tool.brand, name="작업", part_type="labor")
        labor.tools.add(self.tool)
        PartPrice.objects.create(part=labor, category=self.category, price=500)
        preset = RepairPreset.objects.create(brand=self.tool.brand, name="수리세트")
        preset.parts.add(self.part, labor)
        url = reverse("admin:as_app_estimateregistration_change", args=[item.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertCountEqual(
            [p["id"] for p in response.context["parts_meta"]], [self.part.pk, labor.pk]
        )
        self.assertEqual(response.context["repair_presets"][0]["total_price"], 1734)
        form = response.context["adminform"].form
        self.assertNotIn(Status.SHIPPED, dict(form.fields["status"].choices))
        self.assertNotIn(Status.OUTSOURCED, dict(form.fields["status"].choices))

    def test_repair_screens_preserve_prices_and_distinct_status_rules(self):
        """기존 사용 단가를 보존하며 견적등록에서만 입고 건을 견적완료로 바꾼다."""
        for screen in ("repairticket", "holdticket", "estimateregistration"):
            with self.subTest(screen=screen):
                item = self.ticket(screen)
                item.ticket_used_parts.create(part=self.part, applied_price=123)
                url = reverse(f"admin:as_app_{screen}_change", args=[item.pk])
                response = self.client.post(
                    url,
                    {
                        "status": Status.INBOUND,
                        "selected_parts": [self.part.pk],
                        "repair_content": "기록",
                    },
                )
                self.assertRedirects(response, reverse(f"admin:as_app_{screen}_changelist"))
                item.refresh_from_db()
                self.assertEqual(item.ticket_used_parts.get().applied_price, 123)
                self.assertEqual(item.repair_cost, 121)
                expected = Status.ESTIMATE_DONE if screen == "estimateregistration" else Status.INBOUND
                self.assertEqual(item.status, expected)

    def test_new_price_missing_price_and_preview(self):
        """신규 단가와 단가 미설정 항목을 구분하고 미리보기에는 할인 전후 금액을 제공한다."""
        item = self.ticket()
        no_price = Part.objects.create(brand=self.tool.brand, name="단가 없음")
        url = reverse("admin:as_app_estimateregistration_change", args=[item.pk])
        response = self.client.post(
            url,
            {
                "status": Status.HOLD,
                "selected_parts": [self.part.pk, no_price.pk],
            },
        )
        self.assertEqual(response.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, Status.HOLD)
        self.assertEqual(item.ticket_used_parts.get().applied_price, 1234)
        self.assertEqual(item.repair_cost, 1221)
        preview = reverse("admin:as_app_estimateticket_estimate_preview")
        data = json.loads(self.client.get(preview, {"ids": item.pk}).context["tickets_data_json"])[0]
        self.assertEqual((data["total_price"], data["nego_price"]), (1234, 1110))

    def test_price_group_is_required(self):
        """단가 그룹이 빠진 매출처의 수리 내역을 변경하지 않는다."""
        self.company.price_group = None
        self.company.save()
        item = self.ticket()
        url = reverse("admin:as_app_estimateregistration_change", args=[item.pk])
        response = self.client.post(url, {"status": Status.HOLD, "selected_parts": [self.part.pk]})
        self.assertContains(response, "단가 그룹이 설정되어 있지 않습니다")
        item.refresh_from_db()
        self.assertEqual(item.status, Status.INBOUND)
        self.assertFalse(item.ticket_used_parts.exists())

    def test_zero_price_and_unselected_parts(self):
        """미설정과 0원을 구분하고 해제한 부품의 금액을 비용에서 뺀다."""
        ticket = self.ticket()
        labor = Part.objects.create(brand=self.tool.brand, name="무상 공임", part_type="labor")
        PartPrice.objects.create(part=labor, category=self.category, price=0)
        ticket.ticket_used_parts.create(part=self.part, applied_price=123)
        url = reverse("admin:as_app_repairticket_change", args=[ticket.pk])
        self.client.post(url, {"selected_parts": [labor.pk]})
        ticket.refresh_from_db()
        row = ticket.ticket_used_parts.get()
        self.assertEqual((row.part, row.applied_price, ticket.repair_cost), (labor, 0, 0))

    def test_part_price_editor_keeps_zero_and_removes_blank(self):
        """단가 그룹마다 별도의 입력값을 받고 다른 그룹의 단가에는 영향을 주지 않는다."""
        other = CompanyCategory.objects.create(name="별도 단가")
        url = reverse("admin:as_app_part_change", args=[self.part.pk])
        self.assertContains(self.client.get(url), f'name="price_group_{other.pk}"')
        response = self.client.post(
            url,
            {
                "brand": self.tool.brand_id,
                "part_type": "part",
                "name": self.part.name,
                f"price_group_{other.pk}": "0",
                f"price_group_{self.category.pk}": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        current = self.part.group_prices.get()
        self.assertEqual((current.category, current.price), (other, 0))

    def test_summary_escapes_input_and_orders_labor_first(self):
        """공임을 우선 표시하고 여러 줄 비고와 부품명을 HTML로 실행하지 않는다."""
        ticket = self.ticket()
        ticket.repair_content = "<b>점검</b>\n완료"
        ticket.save()
        labor = Part.objects.create(brand=self.tool.brand, name="<작업>", part_type="labor")
        ticket.ticket_used_parts.create(part=self.part, applied_price=2500)
        ticket.ticket_used_parts.create(part=labor, applied_price=10)
        history = admin.site.get_model_admin(as_admin.ASHistory)
        text = history.display_repair_summary(ticket)
        self.assertIn("<strong>[공임] &lt;작업&gt;</strong> 외 1건", text)
        self.assertIn("&lt;b&gt;점검&lt;/b&gt;<br>완료", text)
        self.assertIn("2,500원", text)
        self.assertNotIn("<b>점검</b>", text)
