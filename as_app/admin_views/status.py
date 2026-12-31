"""상태 등록 화면에서 처리 가능한 입고 건과 상태별 일괄 작업을 관리한다."""

from django.contrib import admin, messages
from django.db import transaction
from django.utils import timezone
from unfold.admin import ModelAdmin
from unfold.decorators import action as unfold_action

from as_project.admin_mixins import CustomTitleMixin, NoRelatedButtonsMixin

from ..filters import MultiSelectFilterMixin
from ..models import ASTicket
from .common import (
    CompositeDisplayMixin,
    StatusBadgeMixin,
    repair_summary,
    ticket_filters,
)
from .dispatch import bulk_outsource, selected_date, shipping_page, valid_shipping_day
from .protection import lock_tickets

Status = ASTicket.Status


class StatusRegistrationAdmin(
    MultiSelectFilterMixin,
    CompositeDisplayMixin,
    StatusBadgeMixin,
    CustomTitleMixin,
    NoRelatedButtonsMixin,
    ModelAdmin,
):
    """선택한 티켓의 수리·출고·의뢰·보류·견적 상태를 일괄 변경한다."""

    custom_title = "상태 등록"

    list_display = [
        "display_status",
        "inbound_date",
        "display_company_info",
        "display_tool_info",
        "display_repair_summary",
        "formatted_repair_cost",
    ]
    list_display_links = None
    list_filter = []
    multi_select_filters = ticket_filters(outbound=False)
    change_list_template = "admin/as_app/change_list_with_filters.html"
    search_fields = ["serial_number", "company__name", "tool__model_name", "tool__brand__name"]
    list_per_page = 30
    actions = [
        "action_ship_today",
        "action_ship_with_date",
        "action_ship_unrepaired_today",
        "action_ship_unrepaired_with_date",
        "action_outsource",
        "action_mark_hold",
        "action_mark_repaired",
        "action_mark_estimate_done",
    ]
    ordering = ["-inbound_date", "-created_at"]

    class Media:
        """현재 화면에 필요한 스타일과 스크립트를 연결한다."""

        css = {
            "all": (
                "as_app/css/hide_fab.css",
                "as_app/css/status_badge.css",
                "as_app/css/multiline_cell.css",
            )
        }
        js = ("as_app/js/action_auto_submit.js",)

    @admin.display(description="수리 내역")
    def display_repair_summary(self, obj):
        """작업 목록에서는 부품 내역을 한 줄로 요약한다."""
        return repair_summary(obj, compact=True)

    def get_queryset(self, request):
        """출고/폐기 상태가 아닌 모든 활성 티켓을 표시"""
        return (
            super()
            .get_queryset(request)
            .exclude(
                status__in=[
                    Status.SHIPPED,
                    Status.SHIPPED_UNREPAIRED,
                    Status.DISPOSED,
                ]
            )
            .select_related("company", "tool", "tool__brand")
            .prefetch_related("ticket_used_parts", "ticket_used_parts__part")
        )

    def has_add_permission(self, request):
        """등록된 티켓만 처리하며 신규 입고는 입고 등록에서만 허용한다."""
        return False

    def has_change_permission(self, request, obj=None):
        """원본 티켓의 개별 수정은 통합 이력에서 처리한다."""
        if obj is None:
            return True
        return False

    def has_delete_permission(self, request, obj=None):
        """원본 티켓을 이 화면에서 삭제하지 못하게 한다."""
        return False

    @transaction.atomic
    def _ship(self, request, queryset, *, repaired: bool, choose_date: bool):
        """수리 여부를 먼저 검증하고 날짜 선택과 최종 제출 때 같은 검사를 실행한다."""
        if repaired:
            allowed = (Status.REPAIRED,)
            target = Status.SHIPPED
            label = "출고(수리완료)"
            action = "action_ship_with_date"
            error = (
                "수리완료 상태가 아닌 항목이 포함되어 있습니다. 수리완료 상태인 항목만 선택해 주세요."
            )
        else:
            allowed = (Status.INBOUND, Status.ESTIMATE_DONE, Status.HOLD, Status.OUTSOURCED)
            target = Status.SHIPPED_UNREPAIRED
            label = "출고(미수리)"
            action = "action_ship_unrepaired_with_date"
            error = "이미 출고되었거나 수리완료된 항목이 포함되어 있습니다."

        selected = lock_tickets(queryset.values("pk"))
        queryset = queryset.filter(pk__in=selected)
        if queryset.exclude(status__in=allowed).exists():
            messages.error(request, error)
            return None
        if choose_date and request.POST.get("confirm") != "yes":
            return shipping_page(
                self,
                request,
                queryset,
                title=f"{label} 날짜 선택",
                today=timezone.localdate(),
                action=action,
            )

        outbound_date = selected_date(request, "outbound_date") if choose_date else timezone.localdate()
        if outbound_date is not None and valid_shipping_day(request, queryset, outbound_date):
            updated = queryset.filter(status__in=allowed).update(
                status=target, outbound_date=outbound_date
            )
            messages.success(request, f"{updated}건이 {label} 처리되었습니다. (출고일: {outbound_date})")
        return None

    @unfold_action(description="📤 선택 항목 출고(수리완료) — 오늘 날짜")
    def action_ship_today(self, request, queryset):
        """수리완료 장비를 오늘 출고한다."""
        return self._ship(request, queryset, repaired=True, choose_date=False)

    @unfold_action(description="📅 선택 항목 출고(수리완료) — 날짜 선택")
    def action_ship_with_date(self, request, queryset):
        """수리완료 장비를 지정한 날짜에 출고한다."""
        return self._ship(request, queryset, repaired=True, choose_date=True)

    @unfold_action(description="🔙 선택 항목 출고(미수리) — 오늘 날짜")
    def action_ship_unrepaired_today(self, request, queryset):
        """미수리 장비를 오늘 출고한다."""
        return self._ship(request, queryset, repaired=False, choose_date=False)

    @unfold_action(description="📅 선택 항목 출고(미수리) — 날짜 선택")
    def action_ship_unrepaired_with_date(self, request, queryset):
        """미수리 장비를 지정한 날짜에 출고한다."""
        return self._ship(request, queryset, repaired=False, choose_date=True)

    @unfold_action(description="📦 선택 항목 수리의뢰 처리")
    def action_outsource(self, request, queryset):
        """입고된 장비에 외주업체와 작업 시작일을 기록한다."""
        return bulk_outsource(self, request, queryset)

    def _change_status(self, request, queryset, *, allowed, target, error, label, **fields):
        """선택한 티켓 중 허용되지 않는 상태가 하나라도 있으면 일괄 변경을 중단한다."""
        if queryset.exclude(status__in=allowed).exists():
            messages.error(request, error)
            return
        updated = queryset.filter(status__in=allowed).update(status=target, **fields)
        messages.success(request, f"{updated}건이 {label} 처리되었습니다.")

    @unfold_action(description="⏸️ 선택 항목 → 수리보류 처리")
    def action_mark_hold(self, request, queryset):
        """통합 이력과 달리 견적완료 상태에서도 보류할 수 있다."""
        self._change_status(
            request,
            queryset,
            allowed=(Status.INBOUND, Status.ESTIMATE_DONE, Status.OUTSOURCED, Status.REPAIRED),
            target=Status.HOLD,
            label="수리보류",
            hold_date=timezone.localdate(),
            error="수리보류 불가한 상태의 항목이 포함되어 있습니다.",
        )

    @unfold_action(description="✅ 선택 항목 → 수리완료 처리")
    def action_mark_repaired(self, request, queryset):
        """진행 중인 장비를 수리완료로 전환한다."""
        self._change_status(
            request,
            queryset,
            allowed=(Status.INBOUND, Status.ESTIMATE_DONE, Status.OUTSOURCED, Status.HOLD),
            target=Status.REPAIRED,
            label="수리완료",
            error="수리완료로 변경할 수 없는 상태의 항목이 포함되어 있습니다.",
        )

    @unfold_action(description="📋 선택 항목 → 견적완료 처리")
    def action_mark_estimate_done(self, request, queryset):
        """입고 또는 보류 상태만 견적완료로 전환한다."""
        self._change_status(
            request,
            queryset,
            allowed=(Status.INBOUND, Status.HOLD),
            target=Status.ESTIMATE_DONE,
            label="견적완료",
            error="입고 또는 수리보류 상태인 항목만 견적완료로 변경할 수 있습니다.",
        )
