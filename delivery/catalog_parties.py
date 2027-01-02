"""기존 거래처를 찾아 납품 단가표에 연결하고 공용 품목을 등록하는 화면이다."""

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, QuerySet
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone

from master_data.models import Company, OutsourceCompany

from .catalog_forms import CustomerForm, ItemForm, SupplierForm
from .catalog_models import Item, Price, Supplier
from .catalog_prices import latest_prices, unpriced_items
from .common import delivery_view, render_page


def page_context(request: HttpRequest, rows: QuerySet) -> dict:
    """검색 조건과 목록을 유지하며 한 번에 30개씩 표시한다."""
    return {
        "q": request.GET.get("q", "").strip(),
        "page": Paginator(rows, 30).get_page(request.GET.get("page")),
    }


def item_search(request: HttpRequest) -> QuerySet[Item]:
    """코드, 품명, 규격, 단위에서 공용 품목을 검색한다."""
    query = request.GET.get("q", "").strip()
    return Item.objects.filter(
        Q(name__icontains=query) | Q(code__icontains=query) |
        Q(spec__icontains=query) | Q(unit__icontains=query)
    )


def party_context(request: HttpRequest, *, required: bool = False) -> dict:
    """URL에 지정한 거래 방향과 실제 업체를 함께 검증한다."""
    if request.GET.get("supplier") and request.GET.get("customer"):
        raise Http404
    sales = not (request.GET.get("supplier") or request.GET.get("tab") == "supplier")
    key = "customer" if sales else "supplier"
    rows = Company.objects.all() if sales else Supplier.objects.select_related("company")
    pk = request.GET.get(key)
    owner = None
    if pk:
        if not pk.isdecimal() or len(pk) > 18:
            raise Http404
        owner = get_object_or_404(rows, pk=pk)
    elif required:
        raise Http404
    return {
        "owner": owner, "owners": rows, "owner_key": key, "sales": sales,
        "party_query": f"{key}={pk}" if owner else f"tab={key}",
    }


@delivery_view
def companies(request: HttpRequest) -> HttpResponse:
    """기존 매출처·의뢰업체와 구매하는 매입처를 구분해 검색한다."""
    tab = request.GET.get("tab", "customer")
    if tab not in {"customer", "supplier", "outsource"}:
        raise Http404
    query = request.GET.get("q", "").strip()
    if tab == "outsource":
        rows = OutsourceCompany.objects.select_related("delivery_supplier").filter(
            Q(name__icontains=query) | Q(contact__icontains=query)
        )
    else:
        sales = tab != "supplier"
        if sales:
            rows = Company.objects.select_related("price_group")
            if query:
                rows = rows.filter(
                    Q(name__icontains=query) | Q(estimate_company_name__icontains=query)
                    | Q(business_number__icontains=query) | Q(representative__icontains=query)
                )
        else:
            rows = Supplier.objects.select_related("company")
            if query:
                # 검색한 품목 때문에 해당 업체의 다른 등록 품목 수가 줄어들지 않게 한다.
                match = Q(item__in=item_search(request)) | Q(supplier_code__icontains=query)
                matched = Price.objects.filter(match).values("supplier_id")
                observed = unpriced_items(sales=False).filter(match).values("supplier_id")
                rows = rows.filter(
                    Q(company__name__icontains=query) | Q(contact__icontains=query)
                    | Q(order_name__icontains=query) | Q(pk__in=matched) | Q(pk__in=observed)
                )
        # 1개 품목에 예약·변경 이력이 많아도 오늘 사용할 단가만 집계한다.
        current = latest_prices(timezone.localdate(), sales=sales).filter(is_active=True)
        rel = "delivery_prices" if sales else "prices"
        rows = rows.annotate(price_count=Count(
            rel, filter=Q(**{f"{rel}__pk__in": current.values("pk")}), distinct=True,
        )).order_by("name" if sales else "company__name", "pk")
    ctx = page_context(request, rows)
    if tab != "outsource":
        # 현재 페이지의 거래처만 한 번에 집계해 이미 등록한 품목과 중복 표시하지 않는다.
        firms = ctx["page"].object_list
        field = f"{tab}_id"
        pending = unpriced_items(sales=sales).filter(**{f"{field}__in": [firm.pk for firm in firms]})
        counts = dict(pending.values(field).annotate(total=Count("pk")).values_list(field, "total"))
        for firm in firms:
            firm.unpriced_count = counts.get(firm.pk, 0)
    return render_page(
        request, "delivery/catalog_companies.html", {"tab": tab, **ctx},
        title="업체관리", section="companies",
    )


@delivery_view
def customer_new(request: HttpRequest) -> HttpResponse:
    """새 매출처를 공용 업체 목록에 저장한 후 해당 업체의 판매단가표로 이동한다."""
    form = CustomerForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        customer = form.save()
        messages.success(request, f"{customer.name} 매출처를 등록했습니다.")
        return redirect(reverse("delivery:prices") + f"?customer={customer.pk}")
    return render_page(
        request, "delivery/catalog_form.html",
        {"form": form, "tab": "customer", "cancel_url": reverse("delivery:companies"),
         "note": "먼저 기존 매출처를 확인하세요. 새 업체는 AS와 툴 입출고에서도 함께 사용합니다."},
        title="매출처 등록", section="companies",
    )


@delivery_view
def supplier_form(request: HttpRequest, pk: int | None = None) -> HttpResponse:
    """연결 실패 시 신규 업체 생성까지 함께 취소해 고아 레코드를 방지한다."""
    supplier = get_object_or_404(Supplier, pk=pk) if pk else None
    form = SupplierForm(
        request.POST if request.method == "POST" else None, instance=supplier,
        initial={"company": request.GET.get("company")},
    )
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                saved = form.save(commit=False)
                if not pk and form.cleaned_data["new_name"]:
                    saved.company = OutsourceCompany.objects.create(name=form.cleaned_data["new_name"])
                saved.save()
        except IntegrityError:
            form.add_error(None, "이미 등록한 업체입니다. 매입처 목록을 다시 확인하세요.")
        else:
            messages.success(request, f"{saved} 매입처 정보를 저장했습니다.")
            return redirect(reverse("delivery:prices") + f"?supplier={saved.pk}")
    return render_page(
        request, "delivery/catalog_form.html",
        {"form": form, "tab": "supplier", "cancel_url": reverse("delivery:companies") + "?tab=supplier",
         "note": "기존 의뢰업체의 연락처와 메모는 유지됩니다. 새 업체는 의뢰업체 목록에도 추가됩니다."},
        title=f"{supplier} · 발주 정보 수정" if pk else "매입처 등록", section="companies",
    )


@delivery_view
def items(request: HttpRequest) -> HttpResponse:
    """판매와 매입에 공통으로 쓰는 납품 품목을 조회한다."""
    ctx = {**party_context(request), **page_context(request, item_search(request)), "tab": "items"}
    return render_page(request, "delivery/catalog_items.html", ctx, title="공용 품목", section="prices")


@delivery_view
def item_new(request: HttpRequest) -> HttpResponse:
    """품목을 추가한 후 선택한 업체가 있다면 해당 단가표의 추가 화면으로 돌아간다."""
    ctx = party_context(request)
    back = "delivery:price_add" if ctx["owner"] else "delivery:items"
    url = reverse(back) + "?" + ctx["party_query"]
    form = ItemForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                item = form.save()
        except IntegrityError:
            form.add_error("code", "이미 등록된 품목코드입니다.")
        else:
            messages.success(request, f"{item} 공용 품목을 등록했습니다.")
            return redirect(url)
    return render_page(
        request, "delivery/catalog_form.html",
        {**ctx, "tab": "items", "form": form, "cancel_url": url,
         "note": "등록 전 공용 품목에서 같은 규격과 단위가 있는지 확인하세요. 툴 재고에는 반영되지 않습니다."},
        title="새 품목 등록", section="prices",
    )
