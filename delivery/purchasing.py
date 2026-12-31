"""견적 상세에서 이어지는 매입처별 발주 배정과 발송·입고 화면을 구성한다."""

from collections import defaultdict
from datetime import date

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import path
from django.utils import timezone

from .common import delivery_view, render_page
from .models import Quote
from .purchasing_service import (
    issue_orders,
    ordered_quantities,
    purchase_prices,
    purchasing_quote,
    read_date,
    record_dispatch,
    record_receipts,
    revision,
)


def _purchase_context(quote: Quote, ordered_on: date) -> dict:
    """선택한 발주일과 견적 품목의 단위에 맞춰 매입처 후보와 추가 필요량을 준비한다."""
    offers = defaultdict(list)
    suppliers = {}
    ordered = ordered_quantities(quote)
    for price in purchase_prices(quote, ordered_on).values():
        offers[(price.item_id, price.item.unit)].append(price)
    stock_locked = quote.orders.exists() or quote.statements.filter(cancelled_at=None).exists()
    rows = []
    for line in quote.lines.all():
        needed = line.quantity - ordered[line.pk] - line.on_hand
        options = offers[(line.item_id, line.unit)] if needed or not stock_locked else []
        for price in options:
            suppliers[price.supplier_id] = price.supplier
        rows.append({
            "line": line, "ordered": ordered[line.pk], "needed": needed, "prices": options,
            "limit": line.quantity - ordered[line.pk],
        })
    return {
        "quote": quote, "rows": rows, "suppliers": suppliers.values(),
        "stock_locked": stock_locked, "ordered_on": ordered_on,
        "revision": revision(quote), "today": timezone.localdate(),
    }


@delivery_view
def purchase(request: HttpRequest, quote_id: int) -> HttpResponse:
    """고객이 주문한 견적의 보유분을 배정하고 필요한 발주서만 생성한다."""
    if request.method == "POST":
        try:
            count = issue_orders(quote_id, request.POST, request.user)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            if count:
                messages.success(request, f"매입처별 발주서 {count}건을 발행했습니다. 발송 후 날짜를 기록하세요.")
                return redirect("delivery:receipts", quote_id)
            messages.success(request, "견적 품목의 보유분을 저장했습니다.")
            return redirect("delivery:detail", quote_id)

    quote = purchasing_quote(quote_id)
    if not quote.confirmed_on or quote.is_draft:
        messages.warning(request, "고객 주문을 확정한 뒤 보유분과 발주 수량을 입력하세요.")
        return redirect("delivery:detail", quote_id)
    ordered_on = timezone.localdate()
    date_value = request.GET.get("ordered_on") or request.POST.get("ordered_on")
    if date_value:
        try:
            day = read_date(date_value, "발주일")
            if not quote.confirmed_on <= day <= ordered_on:
                raise ValidationError("발주일은 고객 주문 확정일부터 오늘까지 선택하세요.")
            ordered_on = day
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
    return render_page(
        request, "delivery/purchase.html", _purchase_context(quote, ordered_on),
        title="매입처별 발주 수량", section="status",
    )


def _receipt_context(quote: Quote) -> dict:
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
        if not order.waiting:
            order.progress = "입고 완료"
        elif any(row.received for row in rows):
            order.progress = "부분 입고"
        else:
            order.progress = "입고 대기" if order.sent_on else "발송 대기"
        if order.sent_on and order.waiting:
            pending.append(order)
        amounts.append(order.total)
    history.sort(key=lambda entry: (entry.received_on, entry.pk), reverse=True)
    return {
        "quote": quote, "orders": orders, "pending": pending, "history": history,
        "total": None if None in amounts else sum(amounts),
        "unsent": any(not order.sent_on for order in orders),
        "revision": revision(quote), "today": timezone.localdate(),
    }


@delivery_view
def receipts(request: HttpRequest, quote_id: int) -> HttpResponse:
    """발송 확인과 입고를 각각 별도 요청으로 받고, 완료 후 조회 화면으로 돌아온다."""
    if request.method == "POST":
        try:
            action = request.POST.get("action")
            if action == "send":
                count = record_dispatch(quote_id, request.POST)
                messages.success(request, f"발주서 {count}건의 발송일을 기록했습니다.")
            elif action == "receive":
                count = record_receipts(quote_id, request.POST, request.user)
                messages.success(request, f"입고 내역 {count}건을 저장했습니다.")
            else:
                raise ValidationError("발송 기록 또는 입고 내역 저장을 선택하세요.")
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        return redirect("delivery:receipts", quote_id)
    quote = purchasing_quote(quote_id)
    return render_page(
        request, "delivery/purchase_receipts.html", _receipt_context(quote),
        title="매입 발주·입고 현황", section="status",
    )


urlpatterns = [
    path("<int:quote_id>/purchase/", purchase, name="purchase"),
    path("<int:quote_id>/receipts/", receipts, name="receipts"),
]
