"""견적등록과 상태 등록 목록에서 사용할 진행 상황을 조회한다."""

from datetime import date

from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef, Prefetch, Q, Sum, Subquery
from django.db.models.functions import Coalesce

from .common import delivery_view, render_page
from .models import InvoiceEntry, PurchaseOrder, Quote, QuoteLine, Statement, StatementLine

STATES = {"draft": "작성 중", "saved": "견적 저장", "issued": "견적 발행", "sent": "견적 발송",
          "prep": "납품 준비", "partial": "부분 납품", "done": "납품 완료", "cancelled": "취소"}


def quote_set():
    """여러 발주와 명세서가 한 행에 연결돼도 납품 수량을 중복 합산하지 않는다."""
    deliveries = StatementLine.objects.filter(
        quote_line_id=OuterRef("pk"), statement__delivered_on__isnull=False, statement__cancelled_at=None,
    ).values("quote_line_id").annotate(qty=Sum("quantity")).values("qty")
    lines = QuoteLine.objects.filter(quote_id=OuterRef("pk"))
    incomplete = lines.filter(quantity__gt=Coalesce(Subquery(deliveries), 0))
    fulfilled = Statement.objects.filter(quote_id=OuterRef("pk"), delivered_on__isnull=False, cancelled_at=None)
    # 무상 회차의 실납품도 진행률에 포함하지만 미발행 금액으로 집계하지 않는다.
    payable = fulfilled.filter(lines__quote_line__price__gt=0)
    billed = InvoiceEntry.objects.filter(active=True, statement_id=OuterRef("pk"))
    invoice_prefetch = Prefetch("statements__billing_entries",
                                queryset=InvoiceEntry.objects.filter(active=True).select_related("batch"),
                                to_attr="confirmations")
    return Quote.objects.annotate(
        remaining=Exists(incomplete),
        delivered_any=Exists(fulfilled),
        payable_any=Exists(payable),
        billed_any=Exists(payable.filter(Exists(billed))),
        unbilled=Exists(payable.filter(~Exists(billed))),
    ).prefetch_related(
        Prefetch("orders", queryset=PurchaseOrder.objects.filter(cancelled_at=None)),
        Prefetch("statements", queryset=Statement.objects.filter(cancelled_at=None).order_by("pk")),
        invoice_prefetch, "lines__order_lines__order", "lines__order_lines__receipts", "lines__statement_lines__statement",
        "orders__lines__receipts", "orders__lines__quote_line", "statements__lines__quote_line",
    )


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


def summarize(quote):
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
    # 과거 견적 단위 기록과 새 회차별 기록을 합산하지 않는다.
    quote.free_only = quote.delivered_any and not quote.remaining and not quote.payable_any and not quote.tax_on
    quote.tax_complete = bool(quote.tax_on or (quote.billed_any and not quote.remaining and not quote.unbilled))
    quote.billed_date = quote.tax_on or max(
        (entry.batch.issued_on for stmt in quote.statements.all() for entry in stmt.confirmations), default=None
    )
    quote.incoming = sum(all(r.received == r.quantity for r in order.lines.all()) for order in quote.orders.all())
    quote.can_issue = any(row.issuable for row in quote.lines.all())
    quote.need_order = any(row.to_order > 0 for row in quote.lines.all())
    quote.waiting = any(row.ordered > row.received for row in quote.lines.all())
    return quote


@delivery_view
def index(request, drafts=False):
    """견적번호, 업체·품목명, 날짜, 진행 상태와 세금계산서 확인 여부로 찾는다."""
    params = request.GET
    rows = quote_set().order_by("-quoted_on", "-pk")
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
    page.object_list = [summarize(row) for row in page.object_list]
    return render_page(request, "delivery/list.html", {
        "page": page, "drafts": drafts, "states": STATES, "filters": params,
    }, title="견적등록" if drafts else "상태 등록", section="quotes" if drafts else "status")
