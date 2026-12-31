"""AS 정정과 매출 마감이 동시에 같은 출고 자료를 바꾸지 않도록 티켓을 먼저 잠근다."""

from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseRedirect
from django.urls import reverse

from ..models import ASDocument, ASTicket


def admin_pk(value: str) -> int:
    """변경과 잠금 대상의 해석이 달라지지 않도록 기존 정수 티켓 경로만 받는다."""
    if not value.isdecimal() or len(value) > 18:
        raise PermissionDenied("올바른 티켓 번호가 아닙니다.")
    return int(value)


def lock_tickets(ids) -> list[int]:
    """세금계산서 발행 확인과 같은 순서로 티켓만 잠근 후 연결 내용을 다시 조회한다."""
    return list(ASTicket.objects.filter(pk__in=ids).order_by("pk").select_for_update().values_list("pk", flat=True))


def adjustment_error(ids, *, statement=True, documents=False, estimate=False) -> str:
    """한 건이라도 정정할 수 없으면 선택 전체를 유지하고 필요한 취소 절차를 안내한다."""
    tickets = ASTicket.objects.filter(pk__in=ids)
    if tickets.filter(billing_entries__active=True).exists():
        return "세금계산서 발행 확인에 연결된 AS입니다. 통합 마감에서 해당 기록을 먼저 확인하세요."
    if statement and tickets.filter(status=ASTicket.Status.SHIPPED, tax_invoice=True).exists():
        return "세금계산서 발행 표시가 있습니다. 기존 세금계산서 등록이나 통합 마감에서 먼저 확인하세요."
    if estimate and tickets.filter(documents__kind=ASDocument.Kind.ESTIMATE, documents__voided_at=None).exists():
        return "이미 발행된 AS 견적이 있습니다. 수리 내역 정정 전에 발행 이력에서 견적을 취소하세요."
    if documents and tickets.filter(documents__isnull=False).exists():
        return "발행 문서 이력이 있는 AS는 삭제할 수 없습니다."
    if statement and tickets.filter(documents__kind=ASDocument.Kind.STATEMENT, documents__voided_at=None).exists():
        return "거래명세서를 발행한 AS입니다. AS 발행 이력에서 해당 명세서를 먼저 취소하세요."
    return ""


def guarded_action(action):
    """통합 이력에서 적용 대상과 발행 연결을 확정한 후 한 번에 변경한다."""
    @wraps(action)
    @transaction.atomic
    def guarded(self, request, queryset):
        """Django의 전체 선택도 필터가 적용된 티켓으로 한정한다."""
        selected = lock_tickets(queryset.values("pk"))
        error = adjustment_error(
            selected, statement=action.__name__ != "reset_tax_invoice",
            estimate=action.__name__ in {"reset_estimate_status", "revert_repaired_to_inbound"},
        )
        if error:
            messages.error(request, error)
            return None
        return action(self, request, queryset.filter(pk__in=selected))

    return guarded


class TicketChangeProtection:
    """개별 수리비 변경·배치 수정·이력 삭제를 출고 자료와 동기화한다."""

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        """관리자 폼이 검증되기 전 대상의 최신 발행 상태부터 확인한다."""
        if request.method != "POST" or not object_id:
            return super().changeform_view(request, object_id, form_url, extra_context)
        with transaction.atomic():
            ids = lock_tickets([admin_pk(object_id)])
            adjusting = self.opts.model_name != "taxinvoiceticket"
            error = adjustment_error(ids, statement=adjusting, estimate=adjusting)
            if error:
                messages.error(request, error)
                return HttpResponseRedirect(reverse(f"admin:as_app_{self.opts.model_name}_changelist"))
            return super().changeform_view(request, object_id, form_url, extra_context)

    def get_readonly_fields(self, request, obj=None):
        """검토본에서 이력이나 예전 개별 접수 주소로 직접 비용을 덮어쓰지 못하게 한다."""
        fields = list(super().get_readonly_fields(request, obj))
        if getattr(settings, "DELIVERY_REVIEW", False) and self.opts.model_name in {"ashistory", "inboundticket"}:
            fields.extend(["repair_cost", "estimate_status", "tax_invoice"])
            if obj and obj.ticket_used_parts.exists():
                fields.extend(["company", "tool"])
        return fields

    def has_delete_permission(self, request, obj=None):
        """보관된 문서의 연결과 발행 이력을 유지한다."""
        return super().has_delete_permission(request, obj) and (
            obj is None or not adjustment_error([obj.pk], documents=True)
        )

    @transaction.atomic
    def delete_view(self, request, object_id, extra_context=None):
        """삭제 확인 중 발행된 문서도 관리자 권한 재검사에 반영한다."""
        if request.method == "POST":
            lock_tickets([admin_pk(object_id)])
        return super().delete_view(request, object_id, extra_context)

    @transaction.atomic
    def delete_queryset(self, request, queryset):
        """목록에서 일괄 삭제하는 경우에도 개별 삭제와 동일하게 보호한다."""
        ids = lock_tickets(queryset.values("pk"))
        error = adjustment_error(ids, documents=True)
        if error:
            raise PermissionDenied(error)
        return super().delete_queryset(request, queryset.filter(pk__in=ids))
