"""견적등록과 상태 등록 목록에서 사용할 진행 상황을 조회한다."""

from datetime import date

from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef, Prefetch, Q, QuerySet, Sum, Subquery
from django.db.models.functions import Coalesce

from .common import delivery_view, render_page
from .models import InvoiceEntry, OrderLine, PurchaseOrder, Quote, QuoteLine, Receipt, Statement, StatementLine

STATES = {"draft": "작성 중", "saved": "견적 저장", "issued": "견적 발행", "sent": "견적 발송",
          "prep": "납품 준비", "partial": "부분 납품", "done": "납품 완료", "cancelled": "취소"}


def _progress(*, with_billing: bool = True) -> QuerySet[Quote]:
    """여러 발주와 명세서가 한 행에 연결돼도 납품 수량을 중복 합산하지 않는다."""
    deliveries = StatementLine.objects.filter(
        quote_line_id=OuterRef("pk"), statement__delivered_on__isnull=False, statement__cancelled_at=None,
    ).values("quote_line_id").annotate(qty=Sum("quantity")).values("qty")
    lines = QuoteLine.objects.filter(quote_id=OuterRef("pk"))
    incomplete = lines.filter(quantity__gt=Coalesce(Subquery(deliveries), 0))
    fulfilled = Statement.objects.filter(quote_id=OuterRef("pk"), delivered_on__isnull=False, cancelled_at=None)
    quotes = Quote.objects.annotate(remaining=Exists(incomplete), delivered_any=Exists(fulfilled))
    if not with_billing:
        return quotes
    # 무상 회차의 실납품도 진행률에 포함하지만 미발행 금액으로 집계하지 않는다.
    payable = fulfilled.filter(lines__quote_line__price__gt=0)
    billed = InvoiceEntry.objects.filter(active=True, statement_id=OuterRef("pk"))
    return quotes.annotate(
        payable_any=Exists(payable),
        billed_any=Exists(payable.filter(Exists(billed))),
        unbilled=Exists(payable.filter(~Exists(billed))),
    )


def _documents(*, compact: bool) -> tuple[Prefetch, ...]:
    """상태 표에는 유효 발주서·명세서의 식별자와 세금계산서 확인일만 전달한다."""
    orders = PurchaseOrder.objects.filter(cancelled_at=None)
    statements = Statement.objects.filter(cancelled_at=None).order_by("pk")
    confirmed = InvoiceEntry.objects.filter(active=True).select_related("batch")
    if compact:
        orders = orders.only("quote")
        statements = statements.only("quote")
        confirmed = confirmed.only("statement", "batch__issued_on")
    return (
        Prefetch("orders", queryset=orders),
        Prefetch("statements", queryset=statements),
        Prefetch("statements__billing_entries", queryset=confirmed, to_attr="confirmations"),
    )


def quote_set() -> QuerySet[Quote]:
    """개별 상세·발행·정산은 원문서의 전체 행과 등록 내용을 대조한다."""
    return _progress().prefetch_related(
        *_documents(compact=False),
        "lines__order_lines__order", "lines__order_lines__receipts", "lines__statement_lines__statement",
        "orders__lines__receipts", "orders__lines__quote_line", "statements__lines__quote_line",
    )


def _list_quotes(*, drafts: bool, tax: str | None) -> QuerySet[Quote]:
    """한 페이지의 품목을 한 번만 불러오고 견적등록에서는 수량 배정·입고 이력을 생략한다."""
    rows = _progress(with_billing=not drafts or tax in ("free", "yes", "no", "partial"))
    lines = QuoteLine.objects.only("quote", "name", "unit", "price", "quantity", "on_hand")
    if drafts:
        return rows.prefetch_related(Prefetch("lines", queryset=lines))

    # 상세와 같은 수량 계산 메서드에 필요한 항목만 모은다. 매입단가·연락처와 메모는 읽지 않는다.
    purchases = OrderLine.objects.select_related("order").only(
        "quote_line", "quantity", "order__cancelled_at",
    ).prefetch_related(Prefetch("receipts", queryset=Receipt.objects.only("line", "quantity", "cancelled_at")))
    issues = StatementLine.objects.select_related("statement").only("quote_line", "quantity", "statement__cancelled_at")
    lines = lines.prefetch_related(Prefetch("order_lines", queryset=purchases),
                                  Prefetch("statement_lines", queryset=issues))
    return rows.prefetch_related(Prefetch("lines", queryset=lines), *_documents(compact=True))


def state_filters():
    """상태 필터와 표의 진행 표시가 같은 조건을 사용한다."""
    pending = Q(is_draft=False, confirmed_on=None)
    confirmed = Q(confirmed_on__isnull=False)
    return {
        "cancelled": Q(cancelled_at__isnull=False), "draft": Q(is_draft=True), "saved": pending & Q(issued_on=None),
        "issued": pending & Q(issued_on__isnull=False, sent_on=None),
        "sent": pending & Q(sent_on__isnull=False),
        "prep": confirmed & Q(delivered_any=False), "partial": confirmed & Q(remaining=True, delivered_any=True),
        "done": confirmed & Q(remaining=False, delivered_any=True),
    }


def summarize(quote: Quote, *, drafts: bool = False) -> Quote:
    """견적 한 건의 현재 단계, 발주 진행과 남은 작업을 표시한다."""
    if quote.cancelled_at:
        key = "cancelled"
    elif quote.confirmed_on:
        key = ("partial" if quote.remaining else "done") if quote.delivered_any else "prep"
    elif quote.is_draft:
        key = "draft"
    else:
        key = "sent" if quote.sent_on else ("issued" if quote.issued_on else "saved")
    quote.state = STATES[key]
    quote.tone = {"draft": "gray", "done": "green", "partial": "orange", "sent": "green"}.get(key, "")
    if drafts:
        return quote
    # 과거 견적 단위 기록과 새 회차별 기록을 합산하지 않는다.
    quote.free_only = quote.delivered_any and not quote.remaining and not quote.payable_any and not quote.tax_on
    quote.tax_complete = bool(quote.tax_on or (quote.billed_any and not quote.remaining and not quote.unbilled))
    quote.billed_date = quote.tax_on or max(
        (entry.batch.issued_on for stmt in quote.statements.all() for entry in stmt.confirmations), default=None
    )
    # 견적 품목 쪽에 이미 있는 행을 사용한다. 공급사별 모든 품목의 수량이 맞아야 입고 완료다.
    pending = {r.order_id for line in quote.lines.all() for r in line.order_lines.all() if r.received != r.quantity}
    quote.incoming = sum(order.pk not in pending for order in quote.orders.all())
    quote.can_issue = any(row.issuable for row in quote.lines.all())
    quote.need_order = any(row.to_order > 0 for row in quote.lines.all())
    quote.waiting = any(row.ordered > row.received for row in quote.lines.all())
    return quote


@delivery_view
def index(request, drafts=False):
    """견적번호, 업체·품목명, 날짜, 진행 상태와 세금계산서 확인 여부로 찾는다."""
    params = request.GET
    rows = _list_quotes(drafts=drafts, tax=params.get("tax")).order_by("-quoted_on", "-pk")
    if params.get("state") != "cancelled":
        rows = rows.filter(cancelled_at=None)
    if not drafts:
        rows = rows.filter(is_draft=False)
    text = params.get("q", "").strip()
    if text:
        query = Q(customer_name__icontains=text) | Q(customer__name__icontains=text) | Q(department__icontains=text)
        query |= Q(lines__name__icontains=text) | Q(lines__code__icontains=text)
        tail = text.split("-")[-1]
        if tail.isdecimal() and len(tail) < 18:
            query |= Q(pk=int(tail))
        rows = rows.filter(query).distinct()
    if params.get("state") in STATES:
        rows = rows.filter(state_filters()[params["state"]])
    complete = Q(tax_on__isnull=False) | Q(billed_any=True, remaining=False, unbilled=False)
    free = Q(tax_on=None, delivered_any=True, remaining=False, payable_any=False)
    if params.get("tax") == "free":
        rows = rows.filter(free)
    if params.get("tax") in ("yes", "no", "partial"):
        rows = rows.filter(complete if params["tax"] == "yes" else ~complete & ~free)
        if params["tax"] == "partial":
            rows = rows.filter(billed_any=True)
    for field, key in [("quoted_on__gte", "start"), ("quoted_on__lte", "end")]:
        try:
            rows = rows.filter(**{field: date.fromisoformat(params.get(key, ""))})
        except ValueError:
            continue
    page = Paginator(rows, 30).get_page(params.get("page"))
    page.object_list = [summarize(row, drafts=drafts) for row in page.object_list]
    return render_page(request, "delivery/list.html", {
        "page": page, "drafts": drafts, "states": STATES, "filters": params,
    }, title="견적등록" if drafts else "상태 등록", section="quotes" if drafts else "status")
