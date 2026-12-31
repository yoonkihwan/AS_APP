"""완료 대장에서 선택한 여러 거래를 한 외부 발행 기록으로 묶거나 입력 오류를 되돌린다."""

from datetime import date

from django import forms
from django.core.exceptions import ValidationError
from django.core.signing import Signer
from django.db import IntegrityError, transaction
from django.utils import timezone

from as_app.models import ASTicket
from master_data.models import Company

from .completed import CompletedRow, completed_rows
from .models import InvoiceBatch, InvoiceEntry, Quote, Statement


def _identifiers(tokens: list[str]) -> tuple[list[int], list[int]]:
    """화면의 식별자와 서명은 잠금 후 원거래를 다시 읽어 최종 확인한다."""
    parsed = {"delivery": [], "as": []}
    if not tokens:
        raise ValidationError("발행을 확인할 완료 건을 선택하세요.")
    for item in tokens:
        parts = item.split(":")
        if len(parts) != 3 or parts[0] not in parsed or not parts[1].isdecimal() or len(parts[1]) > 18:
            raise ValidationError("선택한 내역을 다시 확인하세요.")
        parsed[parts[0]].append(int(parts[1]))
    return parsed["delivery"], parsed["as"]


def _lock_sources(statement_ids: list[int], ticket_ids: list[int]) -> None:
    """견적·명세서·티켓 순서로 잠가 동시 발행 및 출고 정정과 충돌하지 않게 한다."""
    statements = Statement.objects.filter(pk__in=statement_ids)
    quote_ids = statements.values("quote_id")
    for rows in (Quote.objects.filter(pk__in=quote_ids), statements, ASTicket.objects.filter(pk__in=ticket_ids)):
        list(rows.order_by("pk").select_for_update().values_list("pk", flat=True))


def _insert(rows: list[CompletedRow], day: date, reference: str, user) -> InvoiceBatch:
    """선택 내역 전체가 한 매출처의 미확인 유상분일 때만 기록한다."""
    if not rows or len({row.customer_id for row in rows}) != 1:
        raise ValidationError("한 번에 같은 매출처의 완료 건만 선택하세요.")
    if any(not row.billable for row in rows):
        raise ValidationError("이미 발행을 확인했거나 금액 확인이 필요한 건이 있습니다.")
    if any(row.supply > 2**63 - 1 for row in rows):
        raise ValidationError("공급가액이 입력할 수 있는 최대 금액을 넘었습니다. 단가와 수량을 확인하세요.")
    if not max(row.day for row in rows) <= day <= timezone.localdate():
        raise ValidationError("선택한 건의 마지막 완료일부터 오늘까지의 발행일을 입력하세요.")
    customer = Company.objects.get(pk=rows[0].customer_id)
    batch = InvoiceBatch.objects.create(
        customer=customer, customer_name=rows[0].customer_name, business_number=rows[0].business_number,
        issued_on=day, reference=reference, created_by=user,
    )
    InvoiceEntry.objects.bulk_create([
        InvoiceEntry(
            batch=batch, statement_id=row.pk if row.kind == "delivery" else None,
            ticket_id=row.pk if row.kind == "as" else None, number=row.number, day=row.day,
            description=row.description, manager=row.manager, supply=row.supply, vat=row.vat,
        ) for row in rows
    ])
    # 기존 AS 정산 화면도 같은 결과를 보도록 갱신한다. 과거의 단독 체크는 여기서 수정하지 않는다.
    ASTicket.objects.filter(pk__in=[r.pk for r in rows if r.kind == "as"]).update(tax_invoice=True)
    return batch


def record_invoice(tokens: list[str], issued_on: str, reference: str, user) -> InvoiceBatch:
    """두 사용자가 같은 건을 선택해도 최종 한 번만 반영한다. 한 행이라도 실패하면 모두 되돌린다."""
    day = forms.DateField().clean(issued_on)
    reference = forms.CharField(max_length=80, required=False).clean(reference)
    statements, tickets = _identifiers(tokens)
    try:
        with transaction.atomic():
            _lock_sources(statements, tickets)
            rows = completed_rows(statement_ids=statements, ticket_ids=tickets)
            if len(rows) != len(tokens) or {r.token for r in rows} != set(tokens):
                raise ValidationError("선택한 내역이 변경됐거나 중복됐습니다. 새로 조회한 뒤 다시 선택하세요.")
            return _insert(rows, day, reference, user)
    except IntegrityError as error:
        raise ValidationError("이미 기록한 건 또는 승인번호입니다. 발행 이력을 확인하세요.") from error


def quote_billing_state(quote: Quote) -> tuple[list[CompletedRow], str]:
    """단독 확인도 조회 시점의 모든 납품 회차를 한 묶음으로 서명한다."""
    if quote.cancelled_at or quote.remaining or not quote.delivered_any or quote.tax_on or quote.billed_any:
        return [], ""
    ids = [s.pk for s in quote.statements.all()]
    rows = completed_rows(statement_ids=ids, ticket_ids=[])
    if len(rows) != len(ids):
        return [], ""
    rows = [r for r in rows if r.total]
    if not rows or any(not row.billable for row in rows):
        return [], ""
    key = (quote.pk, quote.updated_at.isoformat(), [r.token for r in rows])
    return rows, Signer(salt="delivery.quote.billing").signature(str(key))


@transaction.atomic
def record_quote_invoice(pk: int, day: date, user, revision: str) -> InvoiceBatch:
    """기존 견적 상세의 단독 체크도 전체 납품이 끝나고 다른 묶음이 없을 때만 같은 대장에 쓴다."""
    from .listing import quote_set

    quote = quote_set().select_for_update().get(pk=pk)
    rows, current = quote_billing_state(quote)
    if not current or revision != current:
        raise ValidationError("완료 또는 확인 내역이 변경됐습니다. 완료 대장에서 해당 건을 확인하세요.")
    return _insert(rows, day, "", user)


@transaction.atomic
def undo_invoice(batch_id: int, reason: str, user) -> None:
    """잘못 입력한 확인을 한 묶음 단위로 해제한다. 외부 전자세금계산서는 변경하지 않는다."""
    reason = forms.CharField(max_length=250, error_messages={"required": "해제 사유를 입력하세요."}).clean(reason)
    batch = InvoiceBatch.objects.select_for_update().get(pk=batch_id)
    if batch.cancelled_at:
        raise ValidationError("이미 해제한 발행 기록입니다.")
    entries = list(batch.entries.filter(active=True))
    tickets = [entry.ticket_id for entry in entries if entry.ticket_id]
    _lock_sources([entry.statement_id for entry in entries if entry.statement_id], tickets)
    batch.entries.update(active=False)
    ASTicket.objects.filter(pk__in=tickets).update(tax_invoice=False)
    batch.cancelled_at, batch.cancelled_by, batch.cancel_reason = timezone.now(), user, reason
    batch.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason"])
