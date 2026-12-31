"""일괄 입고 양식과 개별 품목 등록을 담당한다."""

import uuid

from django.contrib import admin, messages
from django.db import transaction
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils import timezone
from unfold.admin import ModelAdmin, TabularInline

from as_project.admin_mixins import (
    CustomTitleMixin,
    NoRelatedButtonsMixin,
    hide_related_buttons,
)

from ..forms import ASTicketForm
from ..models import ASTicket, InboundBatch
from .common import StatusBadgeMixin
from .protection import TicketChangeProtection, admin_pk, lock_tickets, adjustment_error


def _expand_row(batch: InboundBatch, row: ASTicketForm) -> list[ASTicket]:
    """기존 행에는 첫 번호를 남기고 다건 입력 시 추가 번호마다 입고 티켓을 만든다."""
    item = row.instance
    if row.cleaned_data.get("no_serial_number"):
        quantity = row.cleaned_data.get("quantity") or 1
        serials = [f"없음-{uuid.uuid4().hex[:6]}" for _ in range(quantity)]
    else:
        serials = [value.strip() for value in (item.serial_number or "").split(",") if value.strip()]
        if len(serials) <= 1:
            return [item]
    item.serial_number = serials[0]
    return [item] + [
        ASTicket(inbound_batch=batch, tool=item.tool, serial_number=serial) for serial in serials[1:]
    ]


class ASTicketInline(NoRelatedButtonsMixin, TabularInline):
    """입고 배치에서 개별 품목을 행으로 추가한다."""

    model = ASTicket
    fk_name = "inbound_batch"
    form = ASTicketForm
    fields = [
        "brand",
        "tool",
        "no_serial_number",
        "quantity",
        "serial_number",
    ]
    extra = 0
    min_num = 1

    def get_formset(self, request, obj=None, **kwargs):
        """장비 선택에만 집중하도록 관계 버튼과 자동완성을 비활성화한다."""
        formset = super().get_formset(request, obj, **kwargs)

        hide_related_buttons(formset.form.base_fields)
        for field in formset.form.base_fields.values():
            field.widget.attrs["autocomplete"] = "off"
        # 시리얼번호 안내문을 컬럼 헤더에 직접 표시
        if "serial_number" in formset.form.base_fields:
            formset.form.base_fields["serial_number"].label = "시리얼 번호 (쉼표로 구분 시 다건 등록)"
        return formset

    def get_queryset(self, request):
        """화면에서 표시할 장비와 브랜드를 함께 조회한다."""
        return super().get_queryset(request).select_related("tool", "tool__brand")


class InboundBatchAdmin(CustomTitleMixin, NoRelatedButtonsMixin, ModelAdmin):
    """입고일과 매출처를 한 번 입력해 여러 품목을 입고한다."""

    custom_title = "입고 등록"

    list_display = [
        "inbound_date",
        "company",
        "manager",
        "display_ticket_count",
        "display_tools_summary",
        "created_at",
    ]
    list_filter = ["inbound_date", "company"]
    search_fields = ["company__name", "manager", "memo"]
    autocomplete_fields = ["company"]
    date_hierarchy = "inbound_date"
    list_per_page = 20
    inlines = [ASTicketInline]

    class Media:
        """현재 화면에 필요한 스타일과 스크립트를 연결한다."""

        css = {"all": ("as_app/css/inline_fix.css", "as_app/css/hide_fab.css")}
        js = ("as_app/js/inbound_form.js",)

    def get_changeform_initial_data(self, request):
        """당일 입고는 날짜를 다시 입력하지 않아도 되며 이전 날짜를 선택할 수도 있다."""
        initial = super().get_changeform_initial_data(request)
        initial.setdefault("inbound_date", timezone.localdate())
        return initial

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        """저장 부가 버튼 제거"""
        context["show_save_and_add_another"] = False
        context["show_save_and_continue"] = False
        return super().render_change_form(request, context, add, change, form_url, obj)

    def get_form(self, request, obj=None, **kwargs):
        """등록 양식의 선택 항목과 안내 문구를 설정한다."""
        form = super().get_form(request, obj, **kwargs)
        # 담당자/부서 라벨에 안내문 포함
        if "manager" in form.base_fields:
            form.base_fields["manager"].label = "담당자/부서 (필수 아님 · 내부 구분용)"
        # 브라우저 자동완성 비활성화
        for field in form.base_fields.values():
            if hasattr(field.widget, "attrs"):
                field.widget.attrs["autocomplete"] = "off"
        return form

    fieldsets = (
        (
            "입고 공통 정보",
            {
                "fields": (
                    "inbound_date",
                    "company",
                    "manager",
                ),
                "description": "아래 추가하는 모든 품목에 이 정보가 자동 적용됩니다.",
            },
        ),
    )

    @admin.display(description="품목 수")
    def display_ticket_count(self, obj):
        """한 배치의 개별 장비 수를 표시한다."""
        count = obj.tickets.count()
        return "%d건" % count

    @admin.display(description="입고 장비")
    def display_tools_summary(self, obj):
        """입고 모델이 세 가지보다 많으면 초과 건수를 표시한다."""
        tools = (
            obj.tickets.select_related("tool", "tool__brand")
            .values_list("tool__brand__name", "tool__model_name")
            .distinct()
        )
        if tools:
            items = ["%s > %s" % (b, m) for b, m in tools[:3]]
            suffix = " 외 %d건" % (tools.count() - 3) if tools.count() > 3 else ""
            return ", ".join(items) + suffix
        return "-"

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        """기존 일괄 입고 URL로 출고된 티켓을 다시 입고 상태로 덮어쓰지 못하게 한다."""
        if request.method == "POST" and object_id:
            with transaction.atomic():
                rows = ASTicket.objects.filter(inbound_batch_id=admin_pk(object_id))
                ids = lock_tickets(rows.values("pk"))
                error = adjustment_error(ids, documents=True)
                if error or rows.exclude(status=ASTicket.Status.INBOUND).exists():
                    messages.error(request, error or "이미 처리한 장비가 있습니다. 통합 이력에서 확인하세요.")
                    return HttpResponseRedirect(reverse("admin:as_app_ashistory_changelist"))
                return super().changeform_view(request, object_id, form_url, extra_context)
        return super().changeform_view(request, object_id, form_url, extra_context)

    def response_add(self, request, obj, post_url_continue=None):
        """저장 후 목록 대신 새 입고 등록 폼으로 리다이렉트"""
        if getattr(request, "_formset_validation_failed", False):
            # 검증 실패: 빈 배치 삭제 후 에러 메시지만 표시
            if obj.pk and obj.tickets.count() == 0:
                obj.delete()
            return HttpResponseRedirect(reverse("admin:as_app_inboundbatch_add"))
        messages.success(request, "입고 등록이 완료되었습니다. (%s)" % obj)
        return HttpResponseRedirect(reverse("admin:as_app_inboundbatch_add"))

    def response_change(self, request, obj):
        """수정 저장 후에도 새 입고 등록 폼으로 리다이렉트"""
        if getattr(request, "_formset_validation_failed", False):
            return HttpResponseRedirect(reverse("admin:as_app_inboundbatch_add"))
        messages.success(request, "입고 정보가 수정되었습니다. (%s)" % obj)
        return HttpResponseRedirect(reverse("admin:as_app_inboundbatch_add"))

    def changelist_view(self, request, extra_context=None):
        """목록 화면 접근 시 새 입고 등록 폼으로 리다이렉트"""
        return HttpResponseRedirect(reverse("admin:as_app_inboundbatch_add"))

    def _fail_formset_validation(self, request, form, error_message):
        """중복 오류를 기록하고 신규 묶음은 응답 단계에서 비어 있을 때만 삭제한다."""
        messages.error(request, error_message)
        request._formset_validation_failed = True

    def save_formset(self, request, form, formset, change):
        """같은 배치와 기존 미출고 티켓의 중복을 검증한 뒤 공통 정보를 각 장비에 복사한다."""
        instances = formset.save(commit=False)

        for obj in formset.deleted_objects:
            obj.delete()

        batch = form.instance

        expanded = []
        for row in formset.forms:
            if row.is_valid() and not row.cleaned_data.get("DELETE") and row.instance.tool_id:
                expanded.extend(_expand_row(batch, row))

        # ── 중복 검증 ──
        # 1) 같은 배치 내 중복 체크 (tool + serial_number)
        seen = set()
        duplicates_in_batch = []
        for instance in expanded:
            if instance.tool_id and instance.serial_number:
                key = (instance.tool_id, instance.serial_number.strip())
                if key in seen:
                    duplicates_in_batch.append("%s (S/N: %s)" % (instance.tool, instance.serial_number))
                seen.add(key)

        if duplicates_in_batch:
            self._fail_formset_validation(
                request,
                form,
                "같은 배치 내에 중복된 품목이 있습니다: %s" % ", ".join(duplicates_in_batch),
            )
            return

        # 2) 기존 활성 티켓과 중복 체크
        active_statuses = [
            ASTicket.Status.INBOUND,
            ASTicket.Status.ESTIMATE_DONE,
            ASTicket.Status.OUTSOURCED,
            ASTicket.Status.REPAIRED,
            ASTicket.Status.HOLD,
        ]
        conflicts = []
        for instance in expanded:
            if instance.tool_id and instance.serial_number:
                qs = ASTicket.objects.filter(
                    tool=instance.tool,
                    serial_number=instance.serial_number.strip(),
                    status__in=active_statuses,
                )
                if instance.pk:
                    qs = qs.exclude(pk=instance.pk)
                if qs.exists():
                    conflicts.append("%s (S/N: %s)" % (instance.tool, instance.serial_number))

        if conflicts:
            self._fail_formset_validation(
                request,
                form,
                "이미 입고/수리 중인 장비가 있어 저장할 수 없습니다: %s" % ", ".join(conflicts),
            )
            return

        # ── 검증 통과 → 저장 ──
        saved_count = 0
        for instance in expanded:
            instance.inbound_date = batch.inbound_date
            instance.company = batch.company
            instance.manager = batch.manager
            instance.status = ASTicket.Status.INBOUND
            instance.save()
            saved_count += 1

        formset.save_m2m()

        # 쉼표 분리로 추가 생성된 경우 안내 메시지
        original_count = len(instances)
        if saved_count > original_count:
            messages.info(
                request,
                "시리얼번호 분리로 총 %d건의 티켓이 등록되었습니다. (입력 %d행 → %d건)"
                % (saved_count, original_count, saved_count),
            )


class InboundTicketAdmin(TicketChangeProtection, StatusBadgeMixin, ModelAdmin):
    """개별 입고 티켓 관리 (사이드바 숨김)"""

    list_display = [
        "inbound_date",
        "company",
        "tool",
        "serial_number",
        "display_status",
    ]
    list_filter = ["status", "inbound_date", "company"]
    search_fields = ["serial_number", "company__name", "tool__model_name"]

    def has_module_permission(self, request):
        """별도 메뉴를 숨기고 기존 주소는 유지한다."""
        return False

    class Media:
        """현재 화면에 필요한 스타일과 스크립트를 연결한다."""

        css = {"all": ("as_app/css/status_badge.css",)}
