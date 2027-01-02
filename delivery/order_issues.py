"""견적별 미배정 수량과 매입처별 발주·입고 현황을 조회한다."""

import re
from collections import defaultdict
from datetime import date

from django import forms
from django.core.paginator import Paginator
from django.db.models import Case, Count, Exists, F, OuterRef, Prefetch, Q, Subquery, Sum, Value, When
from django.db.models.functions import Coalesce
from django.http import HttpRequest, HttpResponse
from django.utils import timezone
from django.views.decorators.http import require_safe

from .catalog_prices import active_prices
from .common import delivery_view, render_page
from .document_filters import DocumentFilters, period
from .models import OrderLine, PurchaseOrder, Quote, QuoteLine, Receipt, Supplier


STAGES = {"unsent": "발송 대기", "waiting": "입고 대기", "partial": "부분 입고", "done": "입고 완료"}


class OrderFilters(DocumentFilters):
    """업체명을 입력하는 대신 매입처의 고유 식별자로 범위를 선택한다."""

    supplier = forms.ModelChoiceField(
        Supplier.objects.select_related("company"), empty_label="전체 매입처", required=False, label="매입처",
    )
    state = forms.ChoiceField(required=False, choices=[
        ("", "전체"), ("pending", "발주 전"), ("issued", "발행 내역"), *STAGES.items(),
    ])


def _number(term: str) -> tuple | None:
    """숫자만 우연히 같은 견적과 발주서를 구별한다."""
    match = re.fullmatch(r"(PO|Q)-([0-9]{6})-([0-9]{4,18})", term.upper())
    if not match:
        return None
    kind, day, pk = match.groups()
    try:
        written = date.fromisoformat("20" + day)
    except ValueError:
        written = None
    return kind, written, int(pk)


def _pending(filters: dict, today: date, page: str | None):
    """미입고도 기발주에 포함한다. 보유분과 유효한 발주서의 수량을 뺀 뒤 업체를 찾는다."""
    placed = OrderLine.objects.filter(
        quote_line_id=OuterRef("pk"), order__cancelled_at=None,
    ).values("quote_line_id").annotate(qty=Sum("quantity")).values("qty")
    lines = QuoteLine.objects.annotate(
        needed=F("quantity") - F("on_hand") - Coalesce(Subquery(placed), 0),
    ).filter(needed__gt=0)
    offers = active_prices(today, supplier=filters["supplier"])
    matching = offers.filter(item_id=OuterRef("item_id"), item__unit=OuterRef("unit"))
    if filters["supplier"]:
        lines = lines.filter(Exists(matching))
    quotes = Quote.objects.filter(is_draft=False, confirmed_on__isnull=False, cancelled_at=None)
    quotes = period(quotes, "confirmed_on", filters)
    term = filters["q"]
    if number := _number(term):
        kind, day, pk = number
        quotes = quotes.filter(quoted_on=day, pk=pk) if kind == "Q" else quotes.none()
    elif term:
        by_supplier = matching.filter(
            Q(supplier__company__name__icontains=term) | Q(supplier__order_name__icontains=term)
            | Q(supplier_code__icontains=term)
        )
        by_item = lines.filter(Q(name__icontains=term) | Q(code__icontains=term) | Q(spec__icontains=term)
                               | Exists(by_supplier))
        quotes = quotes.filter(Q(customer_name__icontains=term) | Q(customer__name__icontains=term)
                               | Exists(by_item.filter(quote_id=OuterRef("pk"))))
    quotes = quotes.filter(Exists(lines.filter(quote_id=OuterRef("pk")))).prefetch_related(
        Prefetch("lines", queryset=lines, to_attr="unallocated"),
    ).order_by("due_on", "pk")
    pending = Paginator(quotes, 12).get_page(page)
    # 한 견적을 매입처 수만큼 반복하거나 여러 번 합산하지 않고 가능한 공급사를 연결한다.
    item_ids = {line.item_id for quote in pending for line in quote.unallocated}
    choices = defaultdict(list)
    for price in offers.filter(item_id__in=item_ids).select_related("supplier__company").order_by("supplier__company__name"):
        choices[price.item_id, price.item.unit].append(price.supplier)
    for quote in pending:
        suppliers = {}
        for line in quote.unallocated:
            line.offers = choices[line.item_id, line.unit]
            suppliers.update({supplier.pk: supplier for supplier in line.offers})
        quote.candidates = suppliers.values()
    return pending


def _orders(filters: dict | None = None):
    """한 줄에 발주서 하나만 표시한다. 품목마다 남은 수량을 검사해 단위가 달라도 정확히 구분한다."""
    received = Receipt.objects.filter(cancelled_at=None)
    sums = received.filter(line_id=OuterRef("pk")).values("line_id").annotate(qty=Sum("quantity")).values("qty")
    lines = OrderLine.objects.filter(order_id=OuterRef("pk"))
    waiting = lines.filter(quantity__gt=Coalesce(Subquery(sums), 0))
    rows = PurchaseOrder.objects.filter(
        cancelled_at=None, quote__cancelled_at=None, quote__is_draft=False, quote__confirmed_on__isnull=False,
    ).annotate(stage=Case(
        When(sent_on=None, then=Value("unsent")),
        When(~Exists(waiting), then=Value("done")),
        When(Exists(received.filter(line__order_id=OuterRef("pk"))), then=Value("partial")),
        default=Value("waiting"),
    ))
    if not filters:
        return rows
    if filters["supplier"]:
        rows = rows.filter(supplier=filters["supplier"])
    rows = period(rows, "ordered_on", filters)
    term = filters["q"]
    if number := _number(term):
        kind, day, pk = number
        if kind == "PO":
            rows = rows.filter(ordered_on=day, pk=pk)
        else:
            rows = rows.filter(quote__quoted_on=day, quote_id=pk)
    elif term:
        items = lines.filter(Q(supplier_code__icontains=term) | Q(quote_line__name__icontains=term)
                             | Q(quote_line__code__icontains=term) | Q(quote_line__spec__icontains=term))
        rows = rows.filter(Q(supplier_name__icontains=term) | Q(supplier__company__name__icontains=term)
                           | Q(quote__customer_name__icontains=term) | Q(contact__icontains=term) | Exists(items))
    return rows


def order_stage_counts(rows=None) -> dict[str, int]:
    """발주서 목록에서는 조회 조건을 지키고 포털에서는 전체 유효 발주서를 한 번만 집계한다."""
    if rows is None:
        rows = _orders()
    return {item["stage"]: item["count"] for item in rows.values("stage").annotate(count=Count("pk"))}


def _issued(rows, page: str | None, today: date):
    """현재 페이지의 발주 품목과 입고 이력을 모아 잔량과 최근 일정을 표시한다."""
    receipts = Receipt.objects.filter(cancelled_at=None).order_by("received_on", "pk")
    lines = OrderLine.objects.select_related("quote_line").prefetch_related(
        Prefetch("receipts", queryset=receipts),
    ).order_by("pk")
    orders = rows.select_related("quote", "document_archive").defer("document_archive__content").prefetch_related(
        Prefetch("lines", queryset=lines),
    ).order_by("-ordered_on", "-pk")
    issued = Paginator(orders, 30).get_page(page)
    for order in issued:
        order.progress = STAGES[order.stage]
        for row in order.lines.all():
            row.remaining = row.quantity - row.received
            history = list(row.receipts.all())
            row.next_date = history[-1].next_on if history and row.remaining else None
            due = row.next_date or order.expected_on
            row.overdue = bool(row.remaining and due and due < today)
    return issued


@delivery_view
@require_safe
def order_issues(request: HttpRequest) -> HttpResponse:
    """주문 확정 후의 발주 작업과 발주서별 입고 현황을 매입처 기준으로 조회한다."""
    form = OrderFilters(request.GET)
    today = timezone.localdate()
    pending = issued = None
    counts = {}
    if form.is_valid():
        filters = form.cleaned_data
        state = filters["state"]
        if state in ("", "pending"):
            pending = _pending(filters, today, request.GET.get("pending_page"))
        if state != "pending":
            rows = _orders(filters)
            counts = order_stage_counts(rows)
            issued = _issued(rows.filter(stage=state) if state in STAGES else rows, request.GET.get("page"), today)
    return render_page(request, "delivery/order_issues.html", {
        "form": form, "pending": pending, "issued": issued, "supplier": form.cleaned_data.get("supplier"),
        "state": form.cleaned_data.get("state"), "filters": request.GET,
        "counts": [(code, label, counts.get(code, 0)) for code, label in STAGES.items()],
        "issued_count": sum(counts.values()),
    }, title="발주서 발행", section="order_issues")
