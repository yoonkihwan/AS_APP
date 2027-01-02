"""견적 상세에서 이어지는 매입처별 발주 배정과 발송·입고 화면을 구성한다."""

from collections import defaultdict
from datetime import date

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils import timezone

from .catalog_prices import unpriced_items
from .common import delivery_view, render_page
from .models import Quote, Supplier
from .purchasing_service import (
    create_orders,
    ordered_quantities,
    purchase_prices,
    purchasing_quote,
    read_date,
    record_dispatch,
    record_receipts,
    revision,
)


def _scope_id(request: HttpRequest, key: str) -> int | None:
    """번호가 없을 때만 전체로 연다. 빈 값이나 잘못된 번호를 전체 처리로 확대하지 않는다."""
    values = request.GET.getlist(key)
    if not values:
        return None
    value = values[0]
    if len(values) != 1 or not value.isascii() or not value.isdecimal() or len(value) > 19:
        raise Http404
    pk = int(value)
    if not 0 < pk < 2**63:
        raise Http404
    return pk


def _receipts_url(quote_id: int, order_id: int | None) -> str:
    """발행 직후와 발송·입고 저장 후 해당 발주서를 다시 연다."""
    return reverse("delivery:receipts", args=[quote_id], query={"order": order_id} if order_id else None)


def _purchase_context(
    quote: Quote, ordered_on: date, supplier: Supplier | None, *, suggest: bool,
) -> dict:
    """선택한 발주일과 견적 품목의 단위에 맞춰 매입처 후보와 추가 필요량을 준비한다."""
    offers = defaultdict(list)
    suppliers = {}
    ordered = ordered_quantities(quote)
    selected = supplier.pk if supplier else None
    for price in purchase_prices(quote, ordered_on, supplier_id=selected).values():
        offers[(price.item_id, price.item.unit)].append(price)
    # 과거 발주처를 참고용으로만 표시한다. 실제 수량 배정은 등록된 매입단가만 사용한다.
    pending = defaultdict(list)
    sources = unpriced_items(sales=False).filter(item_id__in=[line.item_id for line in quote.lines.all()])
    if selected:
        sources = sources.filter(supplier_id=selected)
    for source in sources.select_related("item", "supplier__company").order_by("supplier__company__name"):
        pending[(source.item_id, source.item.unit)].append(source)
    stock_locked = quote.orders.exists() or quote.statements.filter(cancelled_at=None).exists()
    rows = []
    for line in quote.lines.all():
        needed = line.quantity - ordered[line.pk] - line.on_hand
        options = offers[(line.item_id, line.unit)] if needed or not stock_locked else []
        for price in options:
            suppliers[price.supplier_id] = price.supplier
        rows.append({
            "line": line, "ordered": ordered[line.pk], "needed": needed, "prices": options,
            "unpriced": pending[(line.item_id, line.unit)] if needed or not stock_locked else [],
            "limit": line.quantity - ordered[line.pk],
            # 오류 후에는 발주를 의도하지 않은 행까지 자동으로 다시 배정하지 않는다.
            "suggested": needed if suggest and selected and options and needed > 0 else None,
        })
    return {
        "quote": quote, "rows": rows, "suppliers": suppliers.values(),
        "stock_locked": stock_locked, "ordered_on": ordered_on,
        "revision": revision(quote, supplier_id=selected), "today": timezone.localdate(),
        "selected_supplier": supplier,
    }


@delivery_view
def purchase(request: HttpRequest, quote_id: int) -> HttpResponse:
    """고객이 주문한 견적의 보유분을 배정하고 필요한 발주서만 생성한다."""
    supplier_id = _scope_id(request, "supplier")
    supplier = None
    if supplier_id:
        supplier = get_object_or_404(Supplier.objects.select_related("company"), pk=supplier_id)
    if request.method == "POST":
        try:
            orders = create_orders(quote_id, request.POST, request.user, supplier_id=supplier_id)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            if orders:
                messages.success(request, f"매입처별 발주서 {len(orders)}건을 발행했습니다. 발송 후 날짜를 기록하세요.")
                return redirect(_receipts_url(quote_id, orders[0].pk if supplier_id else None))
            messages.success(request, "견적 품목의 보유분을 저장했습니다.")
            return redirect("delivery:detail", quote_id)

    quote = purchasing_quote(quote_id)
    if not quote.confirmed_on or quote.is_draft:
        messages.warning(request, "고객 주문을 확정한 뒤 보유분과 발주 수량을 입력하세요.")
        return redirect("delivery:detail", quote_id)
    ordered_on = timezone.localdate()
    date_value = request.POST.get("ordered_on") or request.GET.get("ordered_on")
    suggest = request.method == "GET"
    if date_value:
        try:
            day = read_date(date_value, "발주일")
            if not quote.confirmed_on <= day <= ordered_on:
                raise ValidationError("발주일은 고객 주문 확정일부터 오늘까지 선택하세요.")
            ordered_on = day
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            suggest = False
    return render_page(
        request, "delivery/purchase.html", _purchase_context(quote, ordered_on, supplier, suggest=suggest),
        title="매입처별 발주 수량", section="order_issues" if supplier else "status",
    )


def _receipt_context(quote: Quote, order_id: int | None) -> dict:
    """발주서별 잔량과 실제 입고 기록을 원견적 행에 연결하고 문서별 상태를 구분한다."""
    orders = list(quote.orders.all())
    lines = {line.pk: line for line in quote.lines.all()}
    history, pending = [], []
    amounts = []
    for order in orders:
        rows = list(order.lines.all())
        for row in rows:
            row.quote_line = lines[row.quote_line_id]
            row.remaining = row.quantity - row.received
            records = list(row.receipts.all())
            row.next_date = records[-1].next_on if records and row.remaining else None
            history.extend(records)
        order.waiting = [row for row in rows if row.remaining]
        if not order.sent_on:
            order.progress = "발송 대기"
        elif not order.waiting:
            order.progress = "입고 완료"
        elif any(row.received for row in rows):
            order.progress = "부분 입고"
        else:
            order.progress = "입고 대기"
        if order.sent_on and order.waiting:
            pending.append(order)
        amounts.append(order.total)
    history.sort(key=lambda entry: (entry.received_on, entry.pk), reverse=True)
    return {
        "quote": quote, "orders": orders, "pending": pending, "history": history,
        "total": None if None in amounts else sum(amounts),
        "unsent": any(not order.sent_on for order in orders),
        "revision": revision(quote, order_id=order_id), "today": timezone.localdate(),
        "selected_order": orders[0] if order_id else None,
    }


@delivery_view
def receipts(request: HttpRequest, quote_id: int) -> HttpResponse:
    """발송 확인과 입고를 각각 별도 요청으로 받고, 완료 후 조회 화면으로 돌아온다."""
    order_id = _scope_id(request, "order")
    if request.method == "POST":
        try:
            action = request.POST.get("action")
            if action == "send":
                count = record_dispatch(quote_id, request.POST, order_id=order_id)
                messages.success(request, f"발주서 {count}건의 발송일을 기록했습니다.")
            elif action == "receive":
                count = record_receipts(quote_id, request.POST, request.user, order_id=order_id)
                messages.success(request, f"입고 내역 {count}건을 저장했습니다.")
            else:
                raise ValidationError("발송 기록 또는 입고 내역 저장을 선택하세요.")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        return redirect(_receipts_url(quote_id, order_id))
    quote = purchasing_quote(quote_id, order_id=order_id)
    return render_page(
        request, "delivery/purchase_receipts.html", _receipt_context(quote, order_id),
        title="매입 발주·입고 현황", section="order_issues" if order_id else "status",
    )


urlpatterns = [
    path("<int:quote_id>/purchase/", purchase, name="purchase"),
    path("<int:quote_id>/receipts/", receipts, name="receipts"),
]
