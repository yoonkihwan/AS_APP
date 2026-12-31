"""견적서 미리보기와 PDF 생성, 세금계산서 발행 여부 등록 화면이다."""

import json

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db import transaction, models
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from unfold.admin import ModelAdmin
from unfold.decorators import action as unfold_action

from as_project.admin_mixins import CustomTitleMixin, NoRelatedButtonsMixin

from ..filters import MultiSelectFilterMixin
from ..models import ASTicket
from .common import (
    CompositeDisplayMixin,
    StatusBadgeMixin,
    cost_documents,
    ticket_filters,
)
from ..issuing import ESTIMATE_STATES, issue_estimate
from .documents import DocumentArchiveMixin, TicketDocumentMixin, document_file
from .pricing import estimate_price, repair_amounts
from .protection import TicketChangeProtection, lock_tickets


def _estimate_row(ticket: ASTicket) -> dict:
    """견적서용 업체명을 우선 사용하고 현재 단가가 아닌 작업 당시 금액을 제시한다."""
    company = ticket.company
    company_name = (company.estimate_company_name or company.name) if company else "업체미정"
    parts = [
        {
            "name": row.part.name,
            "code": row.part.code or "",
            "quantity": row.quantity,
            "unit_price": row.applied_price,
            "amount": row.applied_price * row.quantity,
            "remark": "",
        }
        for row in ticket.ticket_used_parts.all()
    ]
    if ticket.is_free and not parts:
        parts.append({"name": "전액 무상 수리", "code": "", "quantity": 1, "unit_price": 0, "amount": 0, "remark": ""})
    total = sum(part["amount"] for part in parts)
    return {
        "ticket_id": ticket.id,
        "company_name": company_name,
        "model_name": ticket.tool.model_name if ticket.tool else "품목미정",
        "serial_number": ticket.serial_number or "",
        "parts": parts,
        "total_price": total,
        "is_free": ticket.is_free,
        "billing_supply": repair_amounts(ticket)[0],
        "nego_price": 0 if ticket.is_free else estimate_price(total),
    }


class SettlementAdmin(
    MultiSelectFilterMixin,
    CompositeDisplayMixin,
    StatusBadgeMixin,
    CustomTitleMixin,
    NoRelatedButtonsMixin,
    ModelAdmin,
):
    """공통 검색·표시와 원본 티켓의 등록 및 삭제 제한을 관리한다."""

    list_filter = []
    change_list_template = "admin/as_app/change_list_with_filters.html"
    search_fields = [
        "serial_number",
        "company__name",
        "tool__model_name",
        "tool__brand__name",
        "repair_content",
    ]
    list_per_page = 30

    class Media:
        """문서 관리 화면에 상태 배지와 여러 줄 표시 규칙을 적용한다."""

        css = {
            "all": (
                "as_app/css/hide_fab.css",
                "as_app/css/status_badge.css",
                "as_app/css/multiline_cell.css",
            )
        }

    def has_add_permission(self, request):
        """등록된 티켓만 처리하며 신규 입고는 입고 등록에서만 허용한다."""
        return False

    def has_delete_permission(self, request, obj=None):
        """원본 티켓을 이 화면에서 삭제하지 못하게 한다."""
        return False


class EstimateTicketAdmin(DocumentArchiveMixin, TicketDocumentMixin, SettlementAdmin):
    """견적서 출력 대상을 선별하고 PDF를 생성한다."""

    custom_title = "견적서 발행"

    list_display = [
        "display_status",
        "display_dates",
        "display_company_info",
        "display_tool_info",
        "display_repair_summary",
        "display_cost_estimate",
        "display_documents",
    ]
    multi_select_filters = ticket_filters()
    actions = ["export_estimate", "export_statement"]

    @admin.display(description="비용 · 견적")
    def display_cost_estimate(self, obj):
        """수리 비용과 견적서 발행 여부를 함께 표시한다."""
        return cost_documents(obj, include_tax=False)

    def get_queryset(self, request):
        """견적완료·수리완료·보류·출고(미수리 포함) 티켓만 발행 대상으로 인정한다."""
        return (
            super()
            .get_queryset(request)
            .filter(status__in=ESTIMATE_STATES)
            .select_related("company", "tool", "tool__brand")
            .prefetch_related("ticket_used_parts", "ticket_used_parts__part")
        )

    def get_urls(self):
        """관리자 권한 검사를 거치는 전용 경로를 기본 주소보다 먼저 등록한다."""
        urls = super().get_urls()
        custom_urls = [
            path(
                "estimate-preview/",
                self.admin_site.admin_view(self.estimate_preview_view),
                name="as_app_estimateticket_estimate_preview",
            ),
        ]
        return custom_urls + urls

    @unfold_action(description="📄 선택 항목 견적서 출력 (미리보기)")
    def export_estimate(self, request, queryset):
        """선택된 티켓들을 미리보기 페이지로 넘깁니다."""

        # 견적서용 업체명이 누락된 업체가 있는지 검사
        missing_estimate_names = [
            obj.company.name for obj in queryset if obj.company and not obj.company.estimate_company_name
        ]

        if missing_estimate_names:
            company_names = ", ".join(set(missing_estimate_names))
            messages.error(
                request,
                f"⚠️ 다음 업체의 '견적서용 업체명'이 설정되지 않아 견적서를 발행할 수 없습니다: {company_names}. "
                f"업체관리에서 이름을 먼저 설정해주세요.",
            )
            return HttpResponseRedirect(request.get_full_path())

        selected_ids = ",".join(str(obj.pk) for obj in queryset)
        url = reverse("admin:as_app_estimateticket_estimate_preview")
        return HttpResponseRedirect(f"{url}?ids={selected_ids}")

    def estimate_preview_view(self, request):
        """선택한 견적을 수정할 수 있게 보여 주고 제출된 내용으로 PDF를 만든다."""

        if request.method == "POST":
            data_json = request.POST.get("estimate_data")
            if not data_json:
                messages.error(request, "전송된 견적서 데이터가 없습니다.")
                return HttpResponseRedirect(reverse("admin:as_app_estimateticket_changelist"))

            try:
                return document_file(issue_estimate(json.loads(data_json), request.user))
            except ValidationError as exc:
                messages.error(request, " ".join(exc.messages))
                return HttpResponseRedirect(reverse("admin:as_app_estimateticket_changelist"))
            except Exception:
                # 고객 입력이나 서버 경로가 들어갈 수 있는 예외 내용은 화면에 표시하지 않는다.
                messages.error(
                    request, "견적서 생성에 실패했습니다. 견적 대상과 입력 내용을 확인하세요."
                )
                return HttpResponseRedirect(reverse("admin:as_app_estimateticket_changelist"))

        ids_str = request.GET.get("ids", "")
        if not ids_str:
            messages.warning(request, "선택된 항목이 없습니다.")
            return HttpResponseRedirect(reverse("admin:as_app_estimateticket_changelist"))

        parts = ids_str.split(",")
        ticket_ids = [int(pk) for pk in parts if pk.isdecimal() and len(pk) < 19]
        tickets = list(self.get_queryset(request).filter(pk__in=ticket_ids))
        if len(tickets) != len(parts) or len({obj.company_id for obj in tickets}) != 1:
            messages.warning(request, "견적 대상이 변경됐거나 다른 업체가 포함돼 있습니다. 같은 매출처만 선택하세요.")
            return HttpResponseRedirect(reverse("admin:as_app_estimateticket_changelist"))

        tickets_data = [_estimate_row(ticket) for ticket in tickets]
        context = {
            **self.admin_site.each_context(request),
            "title": "견적서 미리보기 및 수정",
            "opts": self.model._meta,
            "tickets_data_json": json.dumps(tickets_data),
            "review": getattr(settings, "DELIVERY_REVIEW", False),
        }

        return TemplateResponse(
            request,
            "admin/as_app/estimate_preview.html",
            context,
        )

    def has_change_permission(self, request, obj=None):
        """원본 티켓의 개별 수정은 통합 이력에서 처리한다."""
        return False


class TaxRecordForm(forms.ModelForm):
    """묶음에 포함된 행은 목록에서도 읽기 전용으로 유지한다."""

    def __init__(self, *args, **kwargs):
        """기존 체크박스 해제로 통합 마감의 발행 확인이 풀리지 않게 한다."""
        super().__init__(*args, **kwargs)
        if getattr(self.instance, "grouped", False):
            self.fields["tax_invoice"].disabled = True


class TaxInvoiceTicketAdmin(TicketChangeProtection, SettlementAdmin):
    """수리 출고 건의 세금계산서 발행 여부만 기록한다."""

    custom_title = "세금계산서 등록"

    list_display = [
        "display_status",
        "display_dates",
        "display_company_info",
        "display_tool_info",
        "formatted_repair_cost",
        "tax_invoice",
    ]
    list_editable = ["tax_invoice"]
    multi_select_filters = ticket_filters(invoice=True)

    def get_changelist_form(self, request, **kwargs):
        """묶음 발행 티켓을 구별하는 전용 양식이다."""
        return super().get_changelist_form(request, form=TaxRecordForm, **kwargs)

    def changelist_view(self, request, extra_context=None):
        """기존 목록의 세금 체크와 통합 마감에서 발행 확인 저장 시 같은 티켓을 잠근다."""
        if request.method == "POST" and "_save" in request.POST:
            with transaction.atomic():
                rows = self._get_list_editable_queryset(request, self.get_changelist_formset(request).get_default_prefix())
                lock_tickets(rows.values("pk"))
                return super().changelist_view(request, extra_context)
        return super().changelist_view(request, extra_context)

    def get_queryset(self, request):
        """이미 발행된 행을 목록 한 번의 조회로 표시한다."""
        return (
            super()
            .get_queryset(request)
            .filter(status=ASTicket.Status.SHIPPED)
            .annotate(grouped=models.Exists(
                ASTicket.objects.filter(pk=models.OuterRef("pk"), billing_entries__active=True)
            ))
            .select_related("company", "tool", "tool__brand")
        )

    def get_readonly_fields(self, request, obj=None):
        """기존 자료 중 이 화면에서 수정할 수 없는 필드를 지정한다."""
        if obj:
            fields = [f.name for f in self.model._meta.fields]
            if "tax_invoice" in fields and not getattr(obj, "grouped", False):
                fields.remove("tax_invoice")
            return fields
        return []
