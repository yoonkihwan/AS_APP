"""취소 시 원본과 취소 근거를 보존하고 후속 입고·납품·청구가 깨지지 않도록 검증한다."""

from django import forms
from django.core.exceptions import ValidationError
from django.core.signing import Signer
from django.db import transaction
from django.http import Http404, QueryDict
from django.shortcuts import get_object_or_404
from django.utils import timezone

from .fulfillment import _validate_balance
from .models import PurchaseOrder, Quote, QuoteLine, Receipt, Statement
from .revision_archive import Paper, archive_document


def target_for(quote: Quote, kind: str, pk: int) -> Paper | Receipt:
    """URL에 다른 견적의 문서나 입고 번호가 있어도 이번 견적에서만 찾는다."""
    if kind == "quote" and pk == quote.pk:
        return quote
    if kind == "order":
        return get_object_or_404(quote.orders.all(), pk=pk)
    if kind == "statement":
        return get_object_or_404(quote.statements.all(), pk=pk)
    if kind == "receipt":
        return get_object_or_404(
            Receipt.objects.select_related("line__quote_line", "line__order"), line__order__quote=quote, pk=pk,
        )
    raise Http404


def cancellation_version(quote: Quote, target: Paper | Receipt) -> str:
    """화면을 본 뒤 문서를 수정·발행·발송·납품한 경우 취소 전에 다시 확인하게 한다."""
    state = (
        quote.pk, quote.updated_at, quote.issued_on, quote.sent_on, quote.confirmed_on, quote.tax_on,
        target._meta.model_name, target.pk, getattr(target, "sent_on", None), getattr(target, "delivered_on", None),
    )
    return Signer(salt="delivery.cancel").signature(str(state))


def _check_dependencies(quote: Quote, target: Paper | Receipt) -> None:
    """이미 사용한 거래를 취소하려면 이를 참조하는 후속 기록부터 정리해야 한다."""
    if quote.tax_on:
        raise ValidationError("세금계산서 발행을 확인한 견적입니다. 발행 확인 내역부터 점검하세요.")
    if isinstance(target, Quote):
        if quote.statements.filter(cancelled_at=None).exists() or quote.orders.filter(cancelled_at=None).exists():
            raise ValidationError("유효한 명세서 또는 발주서가 남아 있습니다. 후속 문서부터 확인하세요.")
    elif isinstance(target, Statement):
        if target.billing_entries.filter(active=True).exists():
            raise ValidationError("세금계산서에 포함된 명세서입니다. 발행 확인 내역부터 점검하세요.")
    elif isinstance(target, PurchaseOrder):
        if Receipt.objects.filter(line__order=target, cancelled_at=None).exists():
            raise ValidationError("이 발주서의 입고가 남아 있습니다. 해당 입고를 먼저 정정하세요.")
    else:
        # 당일 입고를 뺐을 때 이후 명세서의 일자별 누계 잔량도 음수가 되면 안 된다.
        try:
            _validate_balance(target.line.quote_line, target.received_on, target.quantity)
        except ValidationError as exc:
            raise ValidationError("명세서에 사용한 입고입니다. 해당 거래명세서부터 점검하세요.") from exc


def _correct_receipt(old: Receipt, data: QueryDict, user) -> None:
    """원래 발주 행에만 정정분을 더한다. 정정 후 잔량과 이전 날짜의 명세서는 다시 살핀다."""
    line, order = old.line, old.line.order
    if order.cancelled_at or not order.sent_on:
        raise ValidationError("취소했거나 발송하지 않은 발주서는 입고 정정이 불가능합니다.")
    limit = line.quantity - line.received + old.quantity
    count = forms.IntegerField(min_value=1, max_value=limit).clean(data.get("quantity"))
    day = forms.DateField().clean(data.get("received_on"))
    if not order.sent_on <= day <= timezone.localdate():
        raise ValidationError("발주서 발송일부터 오늘까지의 실제 입고일을 선택하세요.")
    next_on = forms.DateField(required=False).clean(data.get("next_on")) if count < limit else None
    if next_on and next_on < day:
        raise ValidationError("다음 입고 예정일은 입고일보다 빠를 수 없습니다.")
    fields = {
        "quantity": count, "received_on": day, "next_on": next_on,
        "location": forms.CharField(max_length=200, required=False).clean(data.get("location")),
        "memo": forms.CharField(max_length=500, required=False).clean(data.get("memo")),
    }
    if all(getattr(old, key) == value for key, value in fields.items()):
        raise ValidationError("정정할 내용이 없습니다.")
    Receipt.objects.create(line=line, replaces=old, created_by=user, **fields)


@transaction.atomic
def cancel(quote_id: int, kind: str, pk: int, data: QueryDict, user, *, correct: bool = False) -> None:
    """납품 발행과 동일한 견적 잠금 아래에서 사유와 취소자, 처리 시각을 저장한다."""
    quote = get_object_or_404(Quote.objects.select_for_update(), pk=quote_id)
    target = target_for(quote, kind, pk)
    if quote.cancelled_at or target.cancelled_at:
        raise ValidationError("이미 취소된 건입니다.")
    if data.get("revision") != cancellation_version(quote, target):
        raise ValidationError("거래가 변경됐습니다. 최신 내역을 확인한 후 다시 시도하세요.")
    if data.get("confirmed") != "yes":
        raise ValidationError("취소할 내역과 후속 처리를 확인하세요.")
    reason = forms.CharField(max_length=300, error_messages={"required": "사유를 입력하세요."}).clean(data.get("reason"))
    if correct:
        if not isinstance(target, Receipt):
            raise Http404
        # 정정 행을 더한 뒤 원래 입고를 뺐을 때 각 날짜의 잔량이 안전한지 확인한다.
        # 검증에 실패하면 새 입고와 원본 취소 모두 같은 트랜잭션에서 되돌아간다.
        _correct_receipt(target, data, user)
    _check_dependencies(quote, target)
    if isinstance(target, (Statement, PurchaseOrder)) or (isinstance(target, Quote) and target.issued_on):
        # 도입 전 발행본이 아직 보관되지 않았다면 취소 처리 전 마지막 저장 정보로 복원한다.
        archive_document(target, at_issue=False)
    target.cancelled_at = timezone.now()
    target.cancelled_by = user
    target.cancel_reason = reason
    target.save(update_fields=["cancelled_at", "cancelled_by", "cancel_reason"])
    # 수량이 이전과 같아져도 오래된 발주·입고·명세서 화면으로 재처리할 수 없도록 갱신한다.
    quote.save(update_fields=["updated_at"])


@transaction.atomic
def replace_quote(quote_id: int, user) -> Quote:
    """취소 건당 하나의 새 초안에 품목·수량만 이어 쓰고 모든 실적과 발송·세금 기록은 비운다."""
    old = get_object_or_404(Quote.objects.select_for_update(), pk=quote_id, cancelled_at__isnull=False)
    prior = Quote.objects.filter(replaces=old).first()
    if prior:
        return prior
    today = timezone.localdate()
    new = Quote.objects.create(
        replaces=old, customer_id=old.customer_id, created_by=user, is_draft=True, quoted_on=today,
        due_on=old.due_on if old.due_on and old.due_on >= today else None,
        **{field: getattr(old, field) for field in (
            "customer_name", "representative", "address", "business_number", "department",
            "title", "terms", "validity", "lead_time", "memo",
        )},
    )
    # 기존 단가는 초안에서 변경 경고를 표시할 때만 참조한다. 저장 시 최신 단가를 재검증한다.
    QuoteLine.objects.bulk_create([
        QuoteLine(
            quote=new, item_id=row.item_id, name=row.name, code=row.code, unit=row.unit, spec=row.spec,
            quantity=row.quantity, price=row.price, original_price=row.original_price,
        )
        for row in old.lines.all()
    ])
    return new
