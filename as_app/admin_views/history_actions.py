"""출고·수리·외주 의뢰 취소 및 증빙 여부 정정 작업을 정의한다."""

from django.contrib import messages
from django.db import transaction
from django.utils import timezone
from unfold.decorators import action as unfold_action

from ..models import ASTicket
from .protection import guarded_action


class HistoryActionsMixin:
    """이력에서 이전 상태로 되돌릴 때 상태별 부가 정보도 함께 정정한다."""

    def _validate_status(self, request, queryset, required_status, status_label):
        """선택된 티켓들이 모두 지정된 상태인지 검증. 혼합 선택 시 에러 반환."""
        invalid = queryset.exclude(status=required_status)
        if invalid.exists():
            invalid_items = ", ".join(
                f"{t.tool} (S/N: {t.serial_number}, 현재: {t.get_status_display()})" for t in invalid[:5]
            )
            extra = f" 외 {invalid.count() - 5}건" if invalid.count() > 5 else ""
            messages.error(
                request,
                f"'{status_label}' 상태가 아닌 항목이 포함되어 있습니다: {invalid_items}{extra}. "
                f"'{status_label}' 상태인 항목만 선택해 주세요.",
            )
            return False
        return True

    @unfold_action(description="⏪ 출고 취소 → 수리완료로 되돌리기")
    @guarded_action
    def revert_shipped_to_repaired(self, request, queryset):
        """수리 출고를 취소하고 출고일을 비운다."""
        if not self._validate_status(request, queryset, ASTicket.Status.SHIPPED, "출고"):
            return
        updated = queryset.update(
            status=ASTicket.Status.REPAIRED,
            outbound_date=None,
        )
        messages.success(request, f"{updated}건이 수리완료 상태로 되돌려졌습니다. (출고일 초기화)")

    @unfold_action(description="⏪ 수리완료 취소 → 입고로 되돌리기")
    @transaction.atomic
    @guarded_action
    def revert_repaired_to_inbound(self, request, queryset):
        """수리 취소 시 사용 내역과 비용, 작업 메모를 함께 초기화한다."""
        if not self._validate_status(request, queryset, ASTicket.Status.REPAIRED, "수리완료"):
            return
        # M2M(ticket_used_parts) clear는 개별 처리 필요
        for ticket in queryset:
            ticket.ticket_used_parts.all().delete()
        queryset.update(
            status=ASTicket.Status.INBOUND,
            is_free=False,
            repair_cost=0,
            repair_content="",
        )
        messages.success(
            request,
            f"{queryset.count()}건이 입고 상태로 되돌려졌습니다. (사용 부품/공임 초기화, 수리 비용 0원)",
        )

    @unfold_action(description="⏪ 수리의뢰 취소 → 입고로 되돌리기")
    @guarded_action
    def revert_outsourced_to_inbound(self, request, queryset):
        """의뢰 취소 시 업체 연결과 의뢰일을 초기화한다."""
        if not self._validate_status(request, queryset, ASTicket.Status.OUTSOURCED, "수리의뢰"):
            return
        updated = queryset.update(
            status=ASTicket.Status.INBOUND,
            outsource_company=None,
            outsource_date=None,
        )
        messages.success(request, f"{updated}건이 입고 상태로 되돌려졌습니다. (의뢰업체/날짜 초기화)")

    @unfold_action(description="⏪ 자체폐기 취소 → 입고로 되돌리기")
    @guarded_action
    def revert_disposed_to_inbound(self, request, queryset):
        """폐기 등록을 취소하고 입고 상태로 되돌린다."""
        if not self._validate_status(request, queryset, ASTicket.Status.DISPOSED, "자체폐기"):
            return
        updated = queryset.update(status=ASTicket.Status.INBOUND)
        messages.success(request, f"{updated}건이 입고 상태로 되돌려졌습니다.")

    @unfold_action(description="🔄 견적서 추출 상태 초기화")
    @guarded_action
    def reset_estimate_status(self, request, queryset):
        """견적서 출력 여부만 초기화한다."""
        updated = queryset.update(estimate_status=False)
        messages.success(request, f"{updated}건의 견적서 추출 상태가 초기화되었습니다.")

    @unfold_action(description="🔄 세금계산서 발행 상태 초기화")
    @guarded_action
    def reset_tax_invoice(self, request, queryset):
        """세금계산서 발행 체크만 해제한다."""
        updated = queryset.update(tax_invoice=False)
        messages.success(request, f"{updated}건의 세금계산서 발행 상태가 초기화되었습니다.")

    @unfold_action(description="⏸️ 선택 항목 → 수리보류 처리")
    @guarded_action
    def mark_as_hold(self, request, queryset):
        """선택된 티켓들을 수리보류 상태로 변경 (수리완료/수리의뢰/입고 상태 모두 가능)"""
        valid_statuses = [
            ASTicket.Status.INBOUND,
            ASTicket.Status.OUTSOURCED,
            ASTicket.Status.REPAIRED,
        ]
        invalid = queryset.exclude(status__in=valid_statuses)
        if invalid.exists():
            invalid_items = ", ".join(
                f"{t.tool} (S/N: {t.serial_number}, 현재: {t.get_status_display()})" for t in invalid[:5]
            )
            messages.error(
                request,
                f"수리보류로 변경할 수 없는 상태의 항목이 포함되어 있습니다: {invalid_items}. "
                f"입고/수리의뢰/수리완료 상태인 항목만 선택해 주세요.",
            )
            return
        updated = queryset.filter(status__in=valid_statuses).update(
            status=ASTicket.Status.HOLD,
            hold_date=timezone.localdate(),
        )
        messages.success(request, f"{updated}건이 수리보류 처리되었습니다.")

    @unfold_action(description="▶️ 수리보류 해제 → 수리완료로 변경")
    @guarded_action
    def revert_hold_to_previous(self, request, queryset):
        """수리보류 상태를 수리완료로 전환 (단가 변동 경고 필수)"""
        if not self._validate_status(request, queryset, ASTicket.Status.HOLD, "수리보류"):
            return
        updated = queryset.update(
            status=ASTicket.Status.REPAIRED,
            hold_date=None,
        )
        messages.warning(
            request,
            f"⚠️ {updated}건의 수리보류가 해제되어 수리완료 상태로 변경되었습니다. "
            f"기존 견적 단가가 현재와 다를 수 있으니 반드시 견적서 및 부품 단가를 재확인하시기 바랍니다.",
        )

    @unfold_action(description="🗑️ 입고 → 자체폐기 처리")
    @guarded_action
    def mark_as_disposed(self, request, queryset):
        """입고 상태인 티켓에 한해 폐기 처리한다."""
        if not self._validate_status(request, queryset, ASTicket.Status.INBOUND, "입고"):
            return
        updated = queryset.update(status=ASTicket.Status.DISPOSED)
        messages.success(request, f"{updated}건이 자체폐기 처리되었습니다.")

    @unfold_action(description="⏪ 출고(미수리) 취소 → 입고로 되돌리기")
    @guarded_action
    def revert_shipped_unrepaired_to_inbound(self, request, queryset):
        """미수리 출고는 취소 시 입고로 되돌린다."""
        if not self._validate_status(
            request, queryset, ASTicket.Status.SHIPPED_UNREPAIRED, "출고(미수리)"
        ):
            return
        updated = queryset.update(status=ASTicket.Status.INBOUND, outbound_date=None)
        messages.success(request, f"{updated}건이 입고 상태로 되돌려졌습니다. (출고일 초기화)")

    @unfold_action(description="⏪ 견적완료 취소 → 입고로 되돌리기")
    @guarded_action
    def revert_estimate_done_to_inbound(self, request, queryset):
        """견적완료 상태를 취소하고 입고로 되돌린다."""
        if not self._validate_status(request, queryset, ASTicket.Status.ESTIMATE_DONE, "견적완료"):
            return
        updated = queryset.update(status=ASTicket.Status.INBOUND)
        messages.success(request, f"{updated}건이 입고 상태로 되돌려졌습니다.")
