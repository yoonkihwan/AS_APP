"""견적에 연결된 매입 발주와 발송·입고 기록의 수량 및 단가를 검증한다."""

from collections import defaultdict
from datetime import date

from django import forms
from django.core.exceptions import ValidationError
from django.core.signing import Signer
from django.db import transaction
from django.db.models import Prefetch
from django.http import Http404, QueryDict
from django.shortcuts import get_object_or_404
from django.utils import timezone

from .catalog_prices import active_prices
from .models import OrderLine, Price, PurchaseOrder, Quote, QuoteLine, Receipt
from .revision_archive import archive_document


def purchasing_quote(quote_id: int, *, lock: bool = False, order_id: int | None = None) -> Quote:
    """같은 견적의 발주·입고·명세 처리는 견적 행을 먼저 잠근 뒤 최신 수량을 읽는다."""
    quotes = Quote.objects.select_for_update() if lock else Quote.objects.all()
    # 발주서 한 장의 발송·입고 화면은 같은 견적의 다른 발주와 섞지 않는다.
    orders = PurchaseOrder.objects.filter(cancelled_at=None).order_by("pk")
    if order_id is not None:
        orders = orders.filter(pk=order_id)
    quote = get_object_or_404(
        quotes.prefetch_related(
            "lines",
            Prefetch("orders", queryset=orders),
            Prefetch("orders__lines", queryset=OrderLine.objects.order_by("pk")),
            Prefetch(
                "orders__lines__receipts",
                queryset=Receipt.objects.filter(cancelled_at=None).select_related("created_by").order_by(
                    "received_on", "pk",
                ),
            ),
        ),
        pk=quote_id, cancelled_at=None,
    )
    if order_id is not None and (not quote.orders.exists() or quote.is_draft or not quote.confirmed_on):
        raise Http404
    return quote


def revision(quote: Quote, *, supplier_id: int | None = None, order_id: int | None = None) -> str:
    """동일 화면에서 두 번 제출한 부분 발주·입고가 잔량보다 작아도 중복 저장을 막는다."""
    stock = [(row.pk, row.quantity, row.on_hand) for row in quote.lines.all()]
    orders = [
        (order.pk, order.sent_on, [(row.pk, row.quantity, row.received) for row in order.lines.all()])
        for order in quote.orders.all()
    ]
    state = (quote.pk, quote.updated_at.isoformat(), quote.confirmed_on, stock, orders)
    # 선택한 매입처 또는 발주서가 바뀐 화면에서 기존 요청을 재사용하지 못하게 한다.
    if supplier_id is not None or order_id is not None:
        state += (supplier_id, order_id)
    return Signer(salt="delivery.purchasing").signature(str(state))


def _locked_quote(
    quote_id: int, data: QueryDict, *, supplier_id: int | None = None, order_id: int | None = None,
) -> Quote:
    """주문 확정 여부와 화면에 표시했던 수량을 트랜잭션 안에서 다시 확인한다."""
    quote = purchasing_quote(quote_id, lock=True, order_id=order_id)
    if quote.is_draft or not quote.confirmed_on:
        raise ValidationError("고객 주문을 확정한 견적만 발주와 입고를 처리할 수 있습니다.")
    if data.get("revision") != revision(quote, supplier_id=supplier_id, order_id=order_id):
        raise ValidationError("발주·입고 내역이 변경됐습니다. 현재 수량을 확인한 뒤 다시 입력하세요.")
    return quote


def read_date(value: str, label: str, *, optional: bool = False) -> date | None:
    """화면에 입력한 연월일을 실제 달력의 날짜로 변환한다."""
    if optional and not value:
        return None
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValidationError(f"{label}에 올바른 날짜를 입력하세요.") from None


def ordered_quantities(quote: Quote) -> dict[int, int]:
    """원견적 행별로 미입고 물량을 포함한 전체 발주 수량을 집계한다."""
    ordered = defaultdict(int)
    for order in quote.orders.all():
        for row in order.lines.all():
            ordered[row.quote_line_id] += row.quantity
    return ordered


def _text(value: str | None) -> str:
    """발주서 비고와 입고 메모에서 DB에 넣을 수 없는 널 문자를 검사한다."""
    return forms.CharField(required=False).clean(value)


def _quantity(value: str, *, minimum: int = 1) -> int:
    """수량에 음수, 소수 또는 DB에서 허용하는 범위를 벗어나는 값이 섞이지 않게 한다."""
    if (
        not value or len(value) > 10 or not value.isdecimal()
        or not minimum <= int(value) <= 2_147_483_647
    ):
        raise ValidationError(f"수량은 {minimum} 이상의 정수로 입력하세요.")
    return int(value)


def purchase_prices(quote: Quote, ordered_on: date, *, supplier_id: int | None = None) -> dict[str, Price]:
    """발주일에 유효한 매입단가만 골라 판매가와 다른 견적 품목의 가격을 배제한다."""
    prices = (
        active_prices(ordered_on, supplier=supplier_id)
        .filter(supplier__isnull=False, item_id__in=[line.item_id for line in quote.lines.all()])
        .select_related("supplier__company", "item")
        .order_by("supplier__company__name", "pk")
    )
    return {str(price.pk): price for price in prices}


def _allocation_rows(data: QueryDict, line: QuoteLine, prices: dict[str, Price]) -> list:
    """한 견적 행에서 매입처별로 따로 입력한 품번과 가격을 서버 등록값으로 확정한다."""
    choices = data.getlist(f"price_{line.pk}")
    quantities = data.getlist(f"qty_{line.pk}")
    if len(choices) != len(quantities):
        raise ValidationError(f"{line.name}의 매입처와 발주 수량을 함께 선택하세요.")
    allocations = []
    suppliers = set()
    for choice, quantity in zip(choices, quantities):
        if not choice and not quantity:
            continue
        if not choice or not quantity:
            raise ValidationError(f"{line.name}의 매입처와 발주 수량을 함께 선택하세요.")
        price = prices.get(choice)
        if not price or price.item_id != line.item_id or price.item.unit != line.unit:
            raise ValidationError(f"{line.name}의 발주일 기준 매입단가와 단위를 다시 확인하세요.")
        if price.supplier_id in suppliers:
            raise ValidationError(f"{line.name}의 같은 매입처는 한 행에 수량을 합쳐 주세요.")
        suppliers.add(price.supplier_id)
        allocations.append((price, _quantity(quantity)))
    return allocations


def _group_orders(quote: Quote, data: QueryDict, ordered_on: date, supplier_id: int | None) -> dict:
    """보유분과 기발주분을 각각 빼고 이번에 필요한 수량만 업체별로 모은다."""
    prices = purchase_prices(quote, ordered_on, supplier_id=supplier_id)
    stock_locked = quote.orders.exists() or quote.statements.filter(cancelled_at=None).exists()
    grouped = defaultdict(list)
    stock_changes = []
    ordered = ordered_quantities(quote)
    expected_keys = {
        f"{prefix}_{line.pk}" for line in quote.lines.all() for prefix in ("stock", "price", "qty")
    }
    if any(key not in expected_keys for key in data if key.startswith(("stock_", "price_", "qty_"))):
        raise ValidationError("이 견적에 포함된 품목만 발주할 수 있습니다.")
    for line in quote.lines.all():
        stock = _quantity(data.get(f"stock_{line.pk}", str(line.on_hand)), minimum=0)
        if stock != line.on_hand:
            if stock_locked:
                raise ValidationError("발주서나 거래명세서를 작성한 뒤에는 보유분을 변경할 수 없습니다.")
            line.on_hand = stock
            stock_changes.append(line)
        rows = _allocation_rows(data, line, prices)
        if sum(qty for _, qty in rows) + stock + ordered[line.pk] > line.quantity:
            raise ValidationError(f"{line.name}의 보유분과 발주 수량 합계가 견적 수량을 초과합니다.")
        for price, quantity in rows:
            grouped[price.supplier_id].append((line, price, quantity))
    if not grouped and not stock_changes:
        raise ValidationError("보유분을 입력하거나 발주할 매입처와 수량을 선택하세요.")
    if stock_changes:
        QuoteLine.objects.bulk_update(stock_changes, ["on_hand"])
    return grouped


def issue_orders(quote_id: int, data: QueryDict, user) -> int:
    """기존 발주 호출에는 이전과 같이 생성된 발주서 수를 돌려준다."""
    return len(create_orders(quote_id, data, user))


@transaction.atomic
def create_orders(
    quote_id: int, data: QueryDict, user, *, supplier_id: int | None = None,
) -> list[PurchaseOrder]:
    """이번 배정에서 한 매입처에 속한 모든 견적 행을 발주서 한 장에 보관한다."""
    quote = _locked_quote(quote_id, data, supplier_id=supplier_id)
    ordered_on = read_date(data.get("ordered_on"), "발주일")
    grouped = _group_orders(quote, data, ordered_on, supplier_id)
    if not grouped:
        return []
    if not quote.confirmed_on <= ordered_on <= timezone.localdate():
        raise ValidationError("발주일은 고객 주문 확정일부터 오늘까지로 입력하세요.")
    expected_on = read_date(data.get("expected_on"), "입고 요청일", optional=True)
    if expected_on and expected_on < ordered_on:
        raise ValidationError("입고 요청일은 발주일보다 빠를 수 없습니다.")
    orders = []
    for key, rows in grouped.items():
        supplier = rows[0][1].supplier
        # 수신처와 단가를 발행 시점 값으로 저장해 단가표 변경 후에도 같은 발주서를 제공한다.
        order = PurchaseOrder(
            quote=quote, supplier=supplier, supplier_name=supplier.order_name or supplier.company.name,
            contact=supplier.contact, email=supplier.email, terms=supplier.terms,
            show_price=f"show_{key}" in data, ordered_on=ordered_on,
            expected_on=expected_on, place=_text(data.get("place")),
            memo=_text(data.get(f"memo_{key}")), created_by=user,
        )
        order.full_clean(exclude=["supplier", "quote", "created_by"])
        order.save()
        OrderLine.objects.bulk_create([
            OrderLine(
                order=order, quote_line=line, supplier_code=price.supplier_code,
                quantity=quantity, price=price.amount,
            )
            for line, price, quantity in rows
        ])
        archive_document(order)
        orders.append(order)
    return orders


def _selected(data: QueryDict, key: str, choices: dict) -> list:
    """현재 견적에 속한 발주서나 품목만 허용하며 같은 식별자의 중복 제출도 거절한다."""
    ids = data.getlist(key)
    if not ids:
        raise ValidationError("처리할 항목을 선택하세요.")
    if len(ids) != len(set(ids)) or any(pk not in choices for pk in ids):
        raise ValidationError("선택한 항목이 중복되거나 이 견적에 속하지 않습니다.")
    return [choices[pk] for pk in ids]


@transaction.atomic
def record_dispatch(quote_id: int, data: QueryDict, *, order_id: int | None = None) -> int:
    """실제 발송한 주문만 날짜를 남기고, 이미 기록한 발송일을 덮어쓰지 않는다."""
    quote = _locked_quote(quote_id, data, order_id=order_id)
    orders = _selected(data, "orders", {str(order.pk): order for order in quote.orders.all()})
    for order in orders:
        if order.sent_on:
            raise ValidationError("이미 발송 기록이 있는 발주서입니다.")
        sent_on = read_date(data.get(f"sent_{order.pk}"), "발송일")
        if not order.ordered_on <= sent_on <= timezone.localdate():
            raise ValidationError("발송일은 발주일부터 오늘까지로 입력하세요.")
        order.sent_on = sent_on
        order.save(update_fields=["sent_on"])
    return len(orders)


@transaction.atomic
def record_receipts(quote_id: int, data: QueryDict, user, *, order_id: int | None = None) -> int:
    """선택한 실물만 입고 이력에 추가한다. 툴 재고·기존 입고 기록은 변경하지 않는다."""
    quote = _locked_quote(quote_id, data, order_id=order_id)
    choices = {str(row.pk): row for order in quote.orders.all() for row in order.lines.all()}
    rows = _selected(data, "lines", choices)
    received_on = read_date(data.get("received_on"), "입고일")
    next_on = read_date(data.get("next_on"), "남은 물량 입고 예정일", optional=True)
    if next_on and next_on < received_on:
        raise ValidationError("남은 물량 입고 예정일은 입고일보다 빠를 수 없습니다.")
    for row in rows:
        if not row.order.sent_on:
            raise ValidationError("발주서 발송일을 먼저 기록하세요.")
        if not row.order.sent_on <= received_on <= timezone.localdate():
            raise ValidationError("입고일은 발주서 발송일부터 오늘까지로 입력하세요.")
        quantity = _quantity(data.get(f"qty_{row.pk}"))
        remaining = row.quantity - row.received - quantity
        if remaining < 0:
            raise ValidationError("이번 입고 수량이 해당 발주 품목의 미입고 수량을 초과합니다.")
        receipt = Receipt(
            line=row, quantity=quantity, received_on=received_on,
            location=_text(data.get("location")), memo=_text(data.get("memo")),
            next_on=next_on if remaining else None, created_by=user,
        )
        receipt.full_clean(exclude=["line", "created_by"])
        receipt.save()
    return len(rows)
