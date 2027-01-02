"""견적의 확정, 명세서 발행과 실납품·세금계산서 확인을 분리해 저장한다."""

from collections import Counter
from datetime import date

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.signing import Signer
from django.db import transaction
from django.http import HttpRequest
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone

from .billing import quote_billing_state, record_quote_invoice
from .revision_archive import archive_document
from .common import delivery_view, render_page
from .listing import quote_set, summarize
from .models import Quote, QuoteLine, Statement, StatementLine


def _record(obj, field, day, minimum):
    """기록된 사실을 뒤늦게 덮어쓰거나 미래의 처리 일자를 미리 기입하지 않는다."""
    if getattr(obj, field):
        raise ValidationError("이미 기록한 항목입니다. 기존 내역을 확인하세요.")
    if not minimum or not minimum <= day <= timezone.localdate():
        raise ValidationError("선행 작업의 날짜부터 오늘까지의 실제 처리일을 입력하세요.")
    setattr(obj, field, day)
    obj.save(update_fields=[field])


@transaction.atomic
def record_action(pk: int, data, user) -> None:
    """발행과 전달, 주문 확정, 납품, 외부 세금계산서 확인은 각각 별도 동작이다."""
    quote = get_object_or_404(Quote.objects.select_for_update(), pk=pk, is_draft=False, cancelled_at=None)
    day = forms.DateField().clean(data.get("day"))
    action = data.get("action")
    if action == "issue":
        if quote.updated_at.isoformat() != data.get("revision"):
            raise ValidationError("수정한 견적 내용을 다시 확인하세요.")
        _record(quote, "issued_on", day, quote.quoted_on)
        archive_document(quote)
    elif action == "send":
        _record(quote, "sent_on", day, quote.issued_on)
    elif action == "confirm":
        _record(quote, "confirmed_on", day, quote.sent_on)
    elif action == "tax":
        record_quote_invoice(quote.pk, day, user, data.get("billing_revision", ""))
    elif action in ("send_statement", "deliver"):
        stmt_id = forms.IntegerField(min_value=1, max_value=2**63-1).clean(data.get("statement"))
        statement = get_object_or_404(quote.statements.all(), pk=stmt_id, cancelled_at=None)
        field = "sent_on" if action == "send_statement" else "delivered_on"
        _record(statement, field, day, statement.issued_on)
    else:
        raise ValidationError("실행할 작업을 다시 선택하세요.")


@delivery_view
def detail(request, quote_id):
    """상태 등록에서 선택한 한 건의 품목별 수량과 문서별 진행 내역을 펼친다."""
    if request.method == "POST":
        try:
            record_action(quote_id, request.POST, request.user)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "처리 일자를 기록했습니다.")
        return redirect("delivery:detail", quote_id)
    quote = get_object_or_404(quote_set(), pk=quote_id)
    if quote.cancelled_at:
        return redirect("delivery:revisions", quote.pk)
    if quote.is_draft:
        return redirect("delivery:edit", quote_id)
    _, revision = quote_billing_state(quote)
    return render_page(request, "delivery/detail.html", {
        "quote": summarize(quote), "billing_revision": revision,
        "last_delivery": max((s.delivered_on for s in quote.statements.all() if s.delivered_on), default=None),
    }, title=f"{quote.customer_name} · {quote.number}")


def statement_revision(quote: Quote) -> str:
    """같은 화면을 두 번 보내도 두 장의 명세서로 발행되지 않게 한다."""
    # 새 입고분과 직전 발행분이 서로 상쇄돼 발행 가능량이 같아지는 경우를 구분한다.
    key = [(line.pk, line.on_hand, line.received, line.unissued, line.delivered) for line in quote.lines.all()]
    return Signer(salt="delivery.statement").signature(str((quote.pk, quote.updated_at.isoformat(), key)))


def _validate_balance(line: QuoteLine, day: date, count: int) -> None:
    """소급 발행해도 작성일과 이후 어느 날에도 입고 전 물량을 쓰지 않도록 한다."""
    changes = Counter({day: -count})
    for order in line.order_lines.all():
        if order.order.cancelled_at:
            continue
        for receipt in order.receipts.all():
            if receipt.cancelled_at:
                continue
            changes[receipt.received_on] += receipt.quantity
    for row in line.statement_lines.all():
        if row.statement.cancelled_at:
            continue
        changes[row.statement.issued_on] -= row.quantity
    balance = line.on_hand
    for when in sorted(changes):
        balance += changes[when]
        if balance < 0:
            raise ValidationError(f"{line.name}의 {when} 기준 입고 수량을 확인하세요.")


def prepare_statement(quote: Quote, request: HttpRequest) -> tuple[Statement, list[StatementLine]]:
    """미리보기와 발행에 같은 수량·날짜 검사를 적용한다. 이 단계에서는 문서 번호를 발급하지 않는다."""
    data = request.POST
    if data.get("revision") != statement_revision(quote):
        raise ValidationError("입고 또는 발행 내역이 변경됐습니다. 남은 수량을 다시 확인하세요.")
    day = forms.DateField().clean(data.get("issued_on"))
    if not quote.confirmed_on <= day <= timezone.localdate():
        raise ValidationError("주문 확정일부터 오늘까지의 날짜를 입력하세요.")
    rows = []
    for line in quote.lines.all():
        value = data.get(f"qty_{line.pk}")
        if value in (None, "", "0"):
            continue
        count = forms.IntegerField(min_value=1, max_value=line.issuable).clean(value)
        _validate_balance(line, day, count)
        rows.append(StatementLine(quote_line=line, quantity=count))
    if not rows:
        raise ValidationError("이번에 납품할 수량을 한 개 이상 입력하세요.")
    statement = Statement(
        quote=quote, issued_on=day, created_by=request.user,
        department=data.get("department", "").strip(), memo=data.get("memo", "").strip(),
    )
    statement.full_clean()
    return statement, rows


@transaction.atomic
def _save_statement(pk: int, request: HttpRequest) -> Statement:
    """발행할 때 견적을 잠그고 현재 입고와 발행 이력을 다시 검사한다."""
    quote = get_object_or_404(
        quote_set().select_for_update(), pk=pk, confirmed_on__isnull=False, cancelled_at=None, is_draft=False,
    )
    statement, rows = prepare_statement(quote, request)
    statement.save()
    for row in rows:
        row.statement = statement
    StatementLine.objects.bulk_create(rows)
    archive_document(statement)
    return statement


@delivery_view
def issue_statement(request, quote_id):
    """납품할 수량을 선택해 한 회차의 거래명세서를 발행한다."""
    if request.method == "POST":
        try:
            saved = _save_statement(quote_id, request)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, f"{saved.number} 거래명세서를 발행했습니다.")
            # 여러 회차 중 막 발행한 건의 인쇄·다운로드 버튼으로 이동한다.
            return redirect(reverse("delivery:detail", args=[quote_id], fragment=f"statement-{saved.pk}"))
    quote = get_object_or_404(quote_set(), pk=quote_id, confirmed_on__isnull=False, cancelled_at=None, is_draft=False)
    return render_page(request, "delivery/statement.html", {
        "quote": quote, "revision": statement_revision(quote),
    }, title=f"{quote.customer_name} · 거래명세서 작성")
