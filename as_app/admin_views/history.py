"""AS 통합 이력의 검색, 수리 내역 확인 및 수정 화면을 제공한다."""

from django.conf import settings
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.forms import BaseInlineFormSet
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from unfold.admin import ModelAdmin, TabularInline

from as_project.admin_mixins import CustomTitleMixin, NoRelatedButtonsMixin

from ..filters import MultiSelectFilterMixin
from ..models import TicketUsedPart
from .common import (
    CompositeDisplayMixin,
    StatusBadgeMixin,
    cost_documents,
    repair_summary,
    ticket_filters,
)
from .history_actions import HistoryActionsMixin
from .documents import TicketDocumentMixin
from .pricing import estimate_price, update_cost
from .protection import TicketChangeProtection


def _remarks(content: str) -> str:
    """입력한 문자를 안전하게 표시하고 긴 비고는 줄바꿈을 보존해 접어 둔다."""
    if not content:
        return ""
    lines = content.replace("\r\n", "\n").split("\n")
    if len(content) > 50 or len(lines) > 1:
        return format_html(
            '<div style="margin-top:6px;"><details style="cursor:pointer;">'
            '<summary style="color:#a78bfa; outline:none; font-size:0.82rem;">'
            '<strong>비고</strong> <span style="font-size:0.75rem;">▼</span></summary>'
            '<div style="margin-top:4px; padding:6px 8px; background-color:rgba(167,139,250,0.08); '
            'border-radius:6px; font-size:0.82rem; line-height:1.5;">{}</div></details></div>',
            format_html_join(mark_safe("<br>"), "{}", ((line,) for line in lines)),
        )
    return format_html(
        '<div style="margin-top:6px; padding:4px 8px; background-color:rgba(167,139,250,0.08); '
        'border-radius:6px; font-size:0.82rem; line-height:1.5;"><strong>비고</strong>: {}</div>',
        content,
    )


class UsageFormSet(BaseInlineFormSet):
    """통합 이력에서 정정한 수량과 비용도 견적등록과 같은 범위인지 검사한다."""

    def clean(self):
        """입력 단가를 직접 수정할 수 없는 경우에는 보관 중인 적용 단가를 사용한다."""
        super().clean()
        if any(self.errors):
            return
        total = 0
        for form in self.forms:
            data = form.cleaned_data
            if not data or data.get("DELETE"):
                continue
            if data["quantity"] > 99999:
                raise ValidationError("품목별 수량을 99,999개 이하로 입력하세요.")
            total += data.get("applied_price", form.instance.applied_price) * data["quantity"]
        if estimate_price(total) * 11 // 10 > 2_147_483_647 and not self.instance.is_free:
            raise ValidationError("수리 비용이 저장 가능한 범위를 넘었습니다. 수량을 확인하세요.")


class TicketUsedPartInline(TabularInline):
    """수리 시점에 기록한 사용 부품과 실제 적용 단가를 표시한다."""

    model = TicketUsedPart
    formset = UsageFormSet
    extra = 0
    autocomplete_fields = ["part"]
    fields = ["part", "applied_price", "quantity"]
    verbose_name = "사용 부품/공임 (스냅샷)"
    verbose_name_plural = "수리 사용 부품/공임 (스냅샷)"

    def get_readonly_fields(self, request, obj=None):
        """검토본에서는 이미 적용된 단가를 보존하고 수량만 정정할 수 있다."""
        if getattr(settings, "DELIVERY_REVIEW", False):
            return ["part", "applied_price"]
        return super().get_readonly_fields(request, obj)

    def has_add_permission(self, request, obj):
        """검토 시 신규 부품은 거래처별 단가 검증을 거치는 견적등록에서만 받는다."""
        return not getattr(settings, "DELIVERY_REVIEW", False) and super().has_add_permission(request, obj)


class ASHistoryAdmin(
    TicketChangeProtection,
    HistoryActionsMixin,
    TicketDocumentMixin,
    MultiSelectFilterMixin,
    CompositeDisplayMixin,
    StatusBadgeMixin,
    CustomTitleMixin,
    NoRelatedButtonsMixin,
    ModelAdmin,
):
    """AS 통합 이력 조회 + 상태 정정 액션"""

    custom_title = "통합 이력"

    list_display = [
        "display_status",
        "display_dates",
        "display_company_info",
        "display_tool_info",
        "display_repair_summary",
        "display_cost_and_docs",
        "display_documents",
        "display_edit_button",
    ]
    list_filter = []
    multi_select_filters = ticket_filters()
    change_list_template = "admin/as_app/change_list_with_filters.html"
    search_fields = [
        "serial_number",
        "company__name",
        "tool__model_name",
        "tool__brand__name",
        "symptom",
        "repair_content",
    ]
    search_help_text = "시리얼 번호, 매출처, 장비명, 브랜드, 증상, 수리 내용을 검색"
    autocomplete_fields = ["company", "tool"]
    list_per_page = 30
    inlines = [TicketUsedPartInline]
    actions = [
        "export_statement",
        "revert_shipped_to_repaired",
        "revert_shipped_unrepaired_to_inbound",
        "revert_repaired_to_inbound",
        "revert_outsourced_to_inbound",
        "revert_disposed_to_inbound",
        "mark_as_hold",
        "revert_hold_to_previous",
        "revert_estimate_done_to_inbound",
        "reset_estimate_status",
        "reset_tax_invoice",
        "mark_as_disposed",
    ]

    fieldsets = (
        (
            "입고 정보",
            {
                "fields": (
                    "inbound_date",
                    "company",
                    "manager",
                    "tool",
                    "serial_number",
                    "symptom",
                ),
            },
        ),
        (
            "수리 정보",
            {
                "fields": (
                    "repair_content",
                    "is_free",
                    "repair_cost",
                    "status",
                ),
            },
        ),
        (
            "의뢰 정보",
            {
                "fields": (
                    "outsource_company",
                    "outsource_date",
                ),
            },
        ),
        (
            "출고 및 정산",
            {
                "fields": (
                    "outbound_date",
                    "estimate_status",
                    "tax_invoice",
                ),
            },
        ),
    )

    class Media:
        """현재 화면에 필요한 스타일과 스크립트를 연결한다."""

        css = {
            "all": (
                "as_app/css/hide_fab.css",
                "as_app/css/status_badge.css",
                "as_app/css/text_truncate.css",
                "as_app/css/multiline_cell.css",
            )
        }

    def get_queryset(self, request):
        """N+1 방지: FK/M2M 최적화"""
        return (
            super()
            .get_queryset(request)
            .select_related("company", "tool", "tool__brand", "outsource_company")
            .prefetch_related("ticket_used_parts", "ticket_used_parts__part")
        )

    def save_related(self, request, form, formsets, change):
        """이력에서 사용 부품을 고쳐도 단가·수량 합계와 청구액이 일치해야 한다."""
        super().save_related(request, form, formsets, change)
        if form.instance.is_free or "is_free" in form.changed_data or any(fs.has_changed() for fs in formsets):
            update_cost(form.instance)

    def has_add_permission(self, request):
        """등록된 티켓만 처리하며 신규 입고는 입고 등록에서만 허용한다."""
        return False

    @admin.display(description="수리 내역 · 비고")
    def display_repair_summary(self, obj):
        """이력에만 수리 내용 비고를 덧붙인다."""
        return repair_summary(obj, remarks=_remarks((obj.repair_content or "").strip()))

    @admin.display(description="비용 · 증빙")
    def display_cost_and_docs(self, obj):
        """수리 비용과 견적서·계산서 처리 여부를 나란히 표시한다."""
        return cost_documents(obj, include_tax=True)

    @admin.display(description="수정")
    def display_edit_button(self, obj):
        """통합 이력에서 티켓을 수정하는 주소를 제공한다."""
        url = reverse("admin:as_app_ashistory_change", args=[obj.pk])
        return format_html(
            '<a href="{}" style="'
            "display:inline-flex; align-items:center; gap:4px; "
            "padding:5px 12px; border-radius:6px; font-size:0.75rem; "
            "font-weight:600; text-decoration:none; "
            "background:#fff; color:#374151; border:1px solid #d1d5db; "
            "transition:all .15s ease;"
            '" '
            "onmouseover=\"this.style.background='#f3f4f6'\" "
            "onmouseout=\"this.style.background='#fff'\">"
            "✏️ 상세/수정</a>",
            url,
        )
