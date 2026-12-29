"""관리 화면의 입고 행을 실물 단위로 나누고 출고·취소 상태를 반영한다."""

from django.db import connection
from django.db.models import QuerySet
from django.db.transaction import TransactionManagementError
from django.forms import BaseInlineFormSet

from .models import Inventory, OutboundTicket


def expand_receipt(formset: BaseInlineFormSet) -> list[Inventory]:
    """시리얼 목록 또는 번호 없는 장비 수량을 실물 한 대당 한 행으로 펼친다."""
    expanded = []
    for form in formset.forms:
        # 신규 행은 삭제를 선택해도 기존 장비 목록인 deleted_objects에 들어가지 않는다.
        if not form.cleaned_data or form.cleaned_data.get("DELETE"):
            continue
        item = form.instance
        if not item.tool_id:
            continue
        if form.cleaned_data.get("no_serial"):
            serials = [None] * (form.cleaned_data.get("quantity") or 1)
        elif not item._state.adding and not item.serial:
            serials = [None]
        else:
            serials = Inventory.split_serials(item.serial)
        if not serials:
            continue
        # 수정 시 첫 장비의 고유번호를 유지하고 추가로 입력한 실물만 새로 만든다.
        item.serial = serials[0]
        expanded.append(item)
        expanded.extend(
            Inventory(batch=formset.instance, tool=item.tool, serial=serial) for serial in serials[1:]
        )
    return expanded


def lock_receipt_serials(items: list[Inventory]) -> None:
    """동시에 입고하는 장비의 번호를 정해진 순서로 잠가 최종 중복 검사를 직렬화한다."""
    if connection.vendor != "postgresql":
        return
    serials = {serial for item in items if (serial := Inventory.normalize_serial(item.serial))}
    if not serials:
        return
    if not connection.in_atomic_block:
        raise TransactionManagementError("입고 시리얼 잠금은 저장 트랜잭션 안에서 실행해야 합니다.")
    # 신규 장비는 잠글 실물 행이 없어 번호를 키로 쓴다. 저장·취소 시 잠금이 자동 해제된다.
    with connection.cursor() as cursor:
        for serial in sorted(serials):
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                [f"tool_inventory:receipt:{serial}"],
            )


def receipt_duplicates(items: list[Inventory]) -> list[str]:
    """저장 전 묶음 내부와 기존 재고에 중복된 시리얼을 모두 찾는다."""
    duplicates = []
    seen = set()
    for item in items:
        if not item.serial:
            continue
        if item.serial in seen:
            duplicates.append(f"{item.serial}(배치 내 중복)")
        seen.add(item.serial)
        existing = Inventory.find_in_stock(item.serial)
        if existing and existing.pk != item.pk:
            duplicates.append(f"{item.serial}({existing.tool.model_name})")
    return duplicates


def save_receipt(formset: BaseInlineFormSet, items: list[Inventory]) -> None:
    """중복 검사에 통과한 장비에 묶음의 입고일과 입고처를 부여해 저장한다."""
    for item in items:
        item.date = formset.instance.inbound_date
        item.supplier = formset.instance.supplier
        item.is_legacy = False
        item.save()
    formset.save_m2m()


def release_ticket(ticket: OutboundTicket) -> list[str]:
    """선택한 실물만 출고 처리하고 이미 출고된 장비를 경고용으로 반환한다."""
    selected = list(ticket.inventories.all())
    # 신규 등록은 폼셋에서 배정한다. 기존 묶음 수정에서 수량만 들어오면 입고일 순으로 채운다.
    if not selected:
        selected = list(
            Inventory.objects.filter(tool=ticket.tool, status="재고")
            .order_by("date")[:ticket.quantity or 1]
        )
        ticket.inventories.add(*selected)

    already_released = []
    for item in selected:
        if item.status == "출고":
            already_released.append(str(item))
            continue
        # 출고한 실물에는 해당 행의 적용 공정과 묶음의 납품처를 기록한다.
        item.release_date = ticket.batch.release_date
        item.release_company = ticket.batch.release_company
        item.status = "출고"
        item.usage_process = ticket.usage_process
        item.save()

    ticket.quantity = len(selected)
    ticket.save()
    return already_released


def cancel_outbound(items: QuerySet) -> int:
    """선택된 출고 건의 상태와 출고일·출고처만 되돌리고 이력 연결은 보존한다."""
    released = items.filter(status="출고")
    for item in released:
        item.status = "재고"
        item.release_date = None
        item.release_company = None
        item.save(update_fields=["status", "release_date", "release_company"])
    return len(released)
