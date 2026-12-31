"""기존 수리의뢰와 출고 메뉴의 단건 주소 및 일괄 처리 기능을 유지한다."""

from django.contrib import admin, messages
from django.db import transaction
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from unfold.admin import ModelAdmin
from unfold.decorators import action as unfold_action

from as_project.admin_mixins import CustomTitleMixin, NoRelatedButtonsMixin

from ..models import ASTicket, OutsourceCompany
from .common import CompositeDisplayMixin, StatusBadgeMixin, ticket_button
from .dispatch import (
    OUTSOURCE_FIELDS,
    assign_outsource,
    bulk_outsource,
    outsource_input,
    selected_date,
    shipping_page,
    valid_shipping_day,
)
from .protection import TicketChangeProtection, lock_tickets


class OutsourcedTicketAdmin(
    CompositeDisplayMixin, StatusBadgeMixin, CustomTitleMixin, NoRelatedButtonsMixin, ModelAdmin
):
    """수리 의뢰 등록 - 입고 목록에서 선택하여 수리의뢰 처리"""

    custom_title = "수리 의뢰 등록"

    list_display = [
        "display_status",
        "inbound_date",
        "display_company_info",
        "display_tool_info",
        "display_outsource_button",
    ]
    list_display_links = None  # 행 클릭 시 상세 페이지 이동 안 함 (체크만)
    list_filter = ["company", "tool__brand"]
    search_fields = ["serial_number", "company__name", "tool__model_name", "tool__brand__name"]
    list_per_page = 30
    actions = ["mark_as_outsourced"]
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

    @admin.display(description="수리 의뢰")
    def display_outsource_button(self, obj):
        """목록에서 개별 수리 의뢰 버튼 표시"""

        return ticket_button(
            obj,
            "admin:as_app_outsourcedticket_outsource_single",
            "📦 수리 의뢰 등록",
            color="#f59e0b",
            hover="#d97706",
        )

    def get_urls(self):
        """관리자 권한 검사를 거치는 전용 경로를 기본 주소보다 먼저 등록한다."""
        custom_urls = [
            path(
                "outsource-single/<int:pk>/",
                self.admin_site.admin_view(self.outsource_single_view),
                name="as_app_outsourcedticket_outsource_single",
            ),
        ]
        return custom_urls + super().get_urls()

    @transaction.atomic
    def outsource_single_view(self, request, pk):
        """개별 티켓 수리의뢰 처리 (의뢰업체 선택 페이지)"""

        if request.method == "POST":
            lock_tickets([pk])
        try:
            ticket = ASTicket.objects.select_related("company", "tool", "tool__brand").get(
                pk=pk, status=ASTicket.Status.INBOUND
            )
        except ASTicket.DoesNotExist:
            messages.error(request, "해당 티켓을 찾을 수 없거나 입고 상태가 아닙니다.")
            return HttpResponseRedirect(reverse("admin:as_app_outsourcedticket_changelist"))

        if request.method == "POST":
            selection = outsource_input(request)
            if not selection:
                return HttpResponseRedirect(request.get_full_path())
            company, outsource_date = selection
            assign_outsource(ticket, company, outsource_date)
            ticket.save(update_fields=OUTSOURCE_FIELDS)
            messages.success(
                request,
                "%s (S/N: %s) → 수리의뢰 처리되었습니다. (의뢰업체: %s)"
                % (ticket.tool, ticket.serial_number, company.name),
            )
            return HttpResponseRedirect(reverse("admin:as_app_outsourcedticket_changelist"))

        # GET: 의뢰업체 선택 페이지 렌더링
        companies = OutsourceCompany.objects.all().order_by("name")
        context = dict(
            self.admin_site.each_context(request),
            title="수리의뢰 처리 (의뢰업체 선택)",
            ticket=ticket,
            companies=companies,
            default_date=timezone.localdate().strftime("%Y-%m-%d"),
        )
        return TemplateResponse(request, "admin/as_app/action_outsource_single.html", context)

    def get_queryset(self, request):
        """입고 상태인 티켓만 표시"""
        return (
            super()
            .get_queryset(request)
            .filter(status=ASTicket.Status.INBOUND)
            .select_related("company", "tool", "tool__brand")
        )

    def has_add_permission(self, request):
        """등록된 티켓만 처리하며 신규 입고는 입고 등록에서만 허용한다."""
        return False

    def has_change_permission(self, request, obj=None):
        """원본 티켓의 개별 수정은 통합 이력에서 처리한다."""
        if obj is None:
            return True  # changelist 접근 허용
        return False

    def has_delete_permission(self, request, obj=None):
        """원본 티켓을 이 화면에서 삭제하지 못하게 한다."""
        return False

    @unfold_action(description="📦 선택 항목 수리의뢰 처리")
    def mark_as_outsourced(self, request, queryset):
        """외주업체 선택 중간 페이지를 통해 수리의뢰 처리 (일괄)"""

        return bulk_outsource(self, request, queryset)


class OutboundTicketAdmin(
    TicketChangeProtection, CompositeDisplayMixin, StatusBadgeMixin, CustomTitleMixin, NoRelatedButtonsMixin, ModelAdmin
):
    """출고 등록 - 수리완료 목록에서 선택하여 출고 처리"""

    custom_title = "출고 등록"

    list_display = [
        "display_status",
        "inbound_date",
        "display_company_info",
        "display_tool_info",
        "display_repair_summary",
        "formatted_repair_cost",
        "display_outbound_button",
    ]
    list_display_links = None  # 행 클릭 시 상세 페이지 이동 안 함 (체크만)
    list_filter = ["company", "tool__brand"]
    search_fields = ["serial_number", "company__name", "tool__model_name", "tool__brand__name"]
    list_per_page = 30
    actions = ["mark_as_shipped_today", "mark_as_shipped_with_date"]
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
        js = ("as_app/js/outbound_row_click.js",)

    @admin.display(description="출고 등록")
    def display_outbound_button(self, obj):
        """목록에서 개별 출고 처리 버튼 표시"""

        return ticket_button(obj, "admin:as_app_outboundticket_outbound_single", "📤 출고 등록")

    def get_urls(self):
        """관리자 권한 검사를 거치는 전용 경로를 기본 주소보다 먼저 등록한다."""
        custom_urls = [
            path(
                "outbound-single/<int:pk>/",
                self.admin_site.admin_view(self.outbound_single_view),
                name="as_app_outboundticket_outbound_single",
            ),
        ]
        return custom_urls + super().get_urls()

    @transaction.atomic
    def outbound_single_view(self, request, pk):
        """개별 티켓 출고 처리 (날짜 선택 페이지)"""

        if request.method == "POST":
            lock_tickets([pk])
        try:
            ticket = ASTicket.objects.select_related("company", "tool", "tool__brand").get(
                pk=pk, status=ASTicket.Status.REPAIRED
            )
        except ASTicket.DoesNotExist:
            messages.error(request, "해당 티켓을 찾을 수 없거나 수리완료 상태가 아닙니다.")
            return HttpResponseRedirect(reverse("admin:as_app_outboundticket_changelist"))

        if request.method == "POST":
            outbound_date = selected_date(request, "outbound_date")
            if outbound_date is None or not valid_shipping_day(request, ASTicket.objects.filter(pk=pk), outbound_date):
                return HttpResponseRedirect(request.get_full_path())
            ticket.status = ASTicket.Status.SHIPPED
            ticket.outbound_date = outbound_date
            ticket.save(update_fields=["status", "outbound_date"])

            messages.success(
                request,
                "%s (S/N: %s) → 출고 처리되었습니다. (출고일: %s)"
                % (ticket.tool, ticket.serial_number, outbound_date.strftime("%Y-%m-%d")),
            )
            return HttpResponseRedirect(reverse("admin:as_app_outboundticket_changelist"))

        # GET: 날짜 선택 페이지 렌더링
        context = dict(
            self.admin_site.each_context(request),
            title="출고 날짜 선택",
            ticket=ticket,
            today=timezone.localdate().strftime("%Y-%m-%d"),
        )
        return TemplateResponse(request, "admin/as_app/outbound_single.html", context)

    def get_queryset(self, request):
        """수리완료 상태인 티켓만 표시"""
        return (
            super()
            .get_queryset(request)
            .filter(status=ASTicket.Status.REPAIRED)
            .select_related("company", "tool", "tool__brand")
            .prefetch_related("ticket_used_parts", "ticket_used_parts__part")
        )

    def has_add_permission(self, request):
        """출고는 '신규 추가'가 아니라 기존 티켓의 상태 변경"""
        return False

    def has_change_permission(self, request, obj=None):
        """목록 전용 (개별 편집 불필요)"""
        if obj is None:
            return True  # changelist 접근 허용
        return False

    @unfold_action(description="✅ 선택 항목 출고 처리 (오늘 날짜)")
    def mark_as_shipped_today(self, request, queryset):
        """기존 출고 화면에서는 서버 시각의 날짜를 기준으로 한다."""
        self._ship(request, queryset, timezone.now().date())

    @unfold_action(description="📅 선택 항목 출고 처리 (날짜 선택)")
    def mark_as_shipped_with_date(self, request, queryset):
        """날짜 선택 중간 페이지를 통해 출고 처리"""

        if request.POST.get("confirm") == "yes":
            outbound_date = selected_date(request, "outbound_date", required=True)
            if outbound_date is not None:
                self._ship(request, queryset, outbound_date)
            return None

        # 공용 양식은 상태 등록 목록으로 제출하므로 해당 목록의 액션 이름을 사용한다.
        return shipping_page(
            self,
            request,
            queryset,
            title="출고 날짜 선택",
            today=timezone.now().date(),
            action="action_ship_with_date",
        )

    def _ship(self, request, queryset, outbound_date):
        """이 목록의 조회 조건을 유지한 채 수리완료 건을 출고한다."""
        if not valid_shipping_day(request, queryset, outbound_date):
            return
        updated = queryset.update(status=ASTicket.Status.SHIPPED, outbound_date=outbound_date)
        messages.success(request, f"{updated}건이 출고 처리되었습니다. (출고일: {outbound_date})")
