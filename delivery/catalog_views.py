"""납품 품목별 단가표, 신규 등록, 변경·중지와 업체별 이력 화면이다."""

from datetime import date

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone

from .catalog_forms import AmountField, ChangePriceForm, InitialPriceForm
from .catalog_models import Item, Price
from .catalog_parties import item_search, page_context, party_context
from .catalog_prices import add_prices, latest_prices, owner_filter, revise_price, unpriced_items
from .common import delivery_view, render_page
from .source_models import CustomerItem, SupplierItem


def _as_of(request: HttpRequest) -> date:
    """조회 기준일이 없으면 서버 현지 날짜로 조회한다."""
    try:
        return date.fromisoformat(request.GET["on"]) if request.GET.get("on") else timezone.localdate()
    except ValueError:
        raise Http404 from None


@delivery_view
def prices(request: HttpRequest) -> HttpResponse:
    """기준일에 유효한 단가와 중지 상태를 조회하고 이후 예약도 표시한다."""
    ctx = party_context(request)
    on = _as_of(request)
    ctx.update(on=on, state=request.GET.get("state", ""))
    if ctx["owner"]:
        filters = owner_filter(ctx["owner"])
        current = latest_prices(on, sales=ctx["sales"]).filter(**filters)
        future = latest_prices(None, sales=ctx["sales"], per_date=True).filter(
            **filters, effective_on__gt=on,
        )
        rows = Price.objects.select_related("item").filter(
            Q(pk__in=current.values("pk")) | Q(pk__in=future.values("pk"))
        )
        if ctx["state"] == "scheduled":
            rows = rows.filter(effective_on__gt=on)
        elif ctx["state"] == "unpriced":
            rows = rows.none()
        elif ctx["state"] in ("active", "stopped"):
            rows = rows.filter(effective_on__lte=on, is_active=ctx["state"] == "active")
        # 같은 검색 조건을 가격표와 과거 문서 품목 양쪽에 적용한다.
        match = Q()
        if query := request.GET.get("q", "").strip():
            match = Q(item__in=item_search(request))
            if not ctx["sales"]:
                match |= Q(supplier_code__icontains=query)
            rows = rows.filter(match)
        if ctx["state"] in ("", "unpriced"):
            pending = unpriced_items(sales=ctx["sales"]).filter(match, **filters).select_related("item")
            ctx["unpriced"] = Paginator(
                pending.order_by("item__name", "item__code"), 30,
            ).get_page(request.GET.get("unpriced_page"))
        ctx.update(page_context(request, rows.order_by("item__name", "item__code", "effective_on")))
    return render_page(request, "delivery/catalog_prices.html", ctx, title="품목 · 단가 관리", section="prices")


@delivery_view
def price_history(request: HttpRequest) -> HttpResponse:
    """가격·적용일·사유와 등록자를 보여주며 재등록된 같은 날의 기록도 모두 보존한다."""
    ctx = party_context(request, required=True)
    rows = Price.objects.filter(**owner_filter(ctx["owner"])).select_related("item", "created_by")
    if item := request.GET.get("item"):
        if not item.isdecimal() or len(item) > 18:
            raise Http404
        ctx["item"] = get_object_or_404(Item, pk=item)
        rows = rows.filter(item=ctx["item"])
    ctx.update(page_context(request, rows.order_by("-effective_on", "-pk")))
    return render_page(
        request, "delivery/catalog_history.html", {**ctx, "tab": "history"},
        title="단가 변경 이력", section="prices",
    )


@delivery_view
def price_add(request: HttpRequest) -> HttpResponse:
    """현재 목록에서 체크한 공용 품목의 신규 단가를 일괄 등록한다."""
    ctx = party_context(request, required=True)
    owner = ctx["owner"]
    source = None
    items = item_search(request)
    if "source" in request.GET:
        # 과거 문서에서 등록할 때는 해당 거래처·거래 방향의 한 품목만 허용한다.
        key = request.GET.get("source")
        if not key.isascii() or not key.isdecimal() or len(key) > 18 or len(request.GET.getlist("source")) != 1:
            raise Http404
        model = CustomerItem if ctx["sales"] else SupplierItem
        source = get_object_or_404(model, pk=key, **owner_filter(owner))
        items = items.filter(pk=source.item_id)
    ctx.update(page_context(request, items))
    rows = list(ctx["page"])
    latest = latest_prices(None, sales=ctx["sales"]).filter(**owner_filter(owner), item__in=rows)
    registered = {price.item_id: price for price in latest}
    data = request.POST
    form = InitialPriceForm(data if request.method == "POST" else None)
    selected = data.getlist("selected")
    entries = {}
    for item in rows:
        item.registered = registered.get(item.pk)
        item.checked = str(item.pk) in selected
        item.raw_price = data.get(f"amount_{item.pk}", "")
        item.raw_code = data.get(f"code_{item.pk}", "").strip() if not ctx["sales"] else ""
        if source and not ctx["sales"] and request.method == "GET":
            item.raw_code = source.supplier_code
        if item.checked and not item.registered:
            try:
                amount = AmountField().clean(item.raw_price)
                if len(item.raw_code) > 100 or "\x00" in item.raw_code:
                    raise ValidationError("공급사 품번을 확인하세요.")
                entries[item.pk] = amount, item.raw_code
            except ValidationError as error:
                item.error = error.messages[0]
    if request.method == "POST" and form.is_valid():
        if not selected or len(entries) != len(selected):
            form.add_error(None, "선택한 신규 품목과 입력한 단가를 확인하세요.")
        else:
            try:
                add_prices(owner, entries, form.cleaned_data["effective_on"], request.user, form.cleaned_data["reason"])
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, f"{owner} 단가 {len(entries)}건을 저장했습니다.")
                return redirect(reverse("delivery:prices") + "?" + ctx["party_query"])
    return render_page(
        request, "delivery/catalog_add.html", {**ctx, "rows": rows, "form": form},
        title="단가표에 품목 추가", section="prices",
    )


@delivery_view
def price_edit(request: HttpRequest, pk: int, stop: bool = False) -> HttpResponse:
    """이력 한 건을 바탕으로 해당 업체와 품목의 적용 가격 또는 중지일을 등록한다."""
    source = get_object_or_404(Price.objects.select_related("item", "customer", "supplier__company"), pk=pk)
    owner = source.customer or source.supplier
    rows = Price.objects.filter(**owner_filter(owner), item=source.item)
    sales = bool(source.customer_id)
    today = timezone.localdate()
    initial = {
        "version": rows.order_by("-pk").first().pk, "effective_on": max(today, source.effective_on),
        "amount": source.amount, "original_amount": source.original_amount, "supplier_code": source.supplier_code,
    }
    form = ChangePriceForm(
        request.POST if request.method == "POST" else None, initial=initial, sales=sales, stop=stop,
    )
    key = "customer" if sales else "supplier"
    party_query = f"{key}={owner.pk}"
    if request.method == "POST" and form.is_valid():
        try:
            revise_price(owner, source.item, request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"{source.item} {'사용 중지' if stop else '단가 변경'}를 기록했습니다.")
            return redirect(reverse("delivery:prices") + "?" + party_query)
    context = {
        "owner": owner, "source": source, "stop": stop, "sales": sales,
        "party_query": party_query, "form": form,
        "history": rows.select_related("item", "created_by").order_by("-effective_on", "-pk")[:5],
    }
    return render_page(
        request, "delivery/catalog_edit.html", context,
        title="사용 중지" if stop else "단가 변경", section="prices",
    )
