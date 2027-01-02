"""거래처별 유효 단가를 조회하고 견적서의 품목과 발행 정보를 보관한다."""

from datetime import date
from uuid import uuid4

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_safe

from master_data.models import Company

from .catalog_prices import active_prices
from .common import delivery_view, render_page
from .models import Quote, QuoteLine


class QuoteForm(forms.ModelForm):
    """날짜와 출력할 문서의 기본 정보를 검증한다."""

    submission = forms.UUIDField(widget=forms.HiddenInput, initial=uuid4)

    class Meta:
        """담당자가 바꿀 수 있는 필드만 노출한다."""

        model = Quote
        fields = ("customer", "quoted_on", "due_on", "department", "title", "terms", "validity", "lead_time", "memo")
        widgets = {
            name: forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
            for name in ("quoted_on", "due_on")
        }
        labels = {
            "customer": "매출처", "quoted_on": "견적일", "due_on": "납품 예정일", "department": "담당자 / 부서",
            "title": "견적서 제목", "terms": "지불조건", "validity": "유효기간", "memo": "견적서 비고",
        }

    def clean(self):
        """잘못된 납기와 견적서용 상호 누락을 안내한다."""
        data = super().clean()
        company = data.get("customer")
        if company and not (company.estimate_company_name or "").strip():
            self.add_error("customer", "업체관리에서 견적서용 업체명을 먼저 등록하세요.")
        if data.get("due_on") and data.get("quoted_on") and data["due_on"] < data["quoted_on"]:
            self.add_error("due_on", "납품 예정일은 견적일 이후로 지정하세요.")
        if data.get("due_on") and data.get("lead_time"):
            self.add_error("lead_time", "예정일과 납품기일 문구 중 하나만 입력하세요.")
        return data


def _catalog(customer, on, quantities=None):
    """단가가 있는 선택지와 편집 중인 품목의 입력 수량을 함께 전달한다."""
    prices = active_prices(on, customer=customer).order_by("item__name", "item__code") if customer else []
    rows = []
    for rate in prices:
        # 검토용 과거 단가의 근거만 표시하고 내부 메모를 고객용 문서에 넘기지 않는다.
        origin = rate.reason.split(" · ")[1] if rate.reason.startswith("과거 자료 · ") else ""
        rows.append({"rate": rate, "qty": (quantities or {}).get(rate.item_id, ""), "origin": origin})
    return {"rows": rows, "customer": customer, "price_date": on, "has_history": any(r["origin"] for r in rows)}


def selected_customer(value):
    """화면의 업체 선택값이 정상적인 번호일 때만 업체를 찾는다."""
    if value and value.isdecimal() and len(value) <= 18:
        return Company.objects.filter(pk=int(value)).first()
    return None


@delivery_view
@require_safe
def quote_items(request):
    """거래처 또는 견적일이 바뀌면 해당 표만 교체한다."""
    customer = selected_customer(request.GET.get("customer"))
    try:
        on = date.fromisoformat(request.GET.get("on", ""))
    except ValueError:
        customer, on = None, timezone.localdate()
    return render(request, "delivery/quote_items.html", _catalog(customer, on))


def read_rows(data, customer, on):
    """보낸 금액은 사용하지 않고 선택한 단가 이력이 여전히 유효한지 재조회한다."""
    chosen = data.getlist("rate")
    if not chosen or len(chosen) != len(set(chosen)):
        raise ValidationError("서로 다른 견적 품목을 한 개 이상 선택하세요.")
    rates = {str(r.pk): r for r in active_prices(on, customer=customer)}
    lines = []
    for key in chosen:
        if key not in rates:
            raise ValidationError("단가표가 변경됐습니다. 매출처와 견적일을 다시 확인하세요.")
        rate = rates[key]
        item = rate.item
        quantity = forms.IntegerField(min_value=1, max_value=99999999).clean(data.get(f"qty_{key}"))
        lines.append(QuoteLine(
            item=item, name=item.name, code=item.code, unit=item.unit, spec=item.spec,
            quantity=quantity, price=rate.amount, original_price=rate.original_amount,
        ))
    return lines


@transaction.atomic
def _save(form, request, quote_id):
    """같은 작성 화면 재제출을 막고 발행 전까지만 품목을 교체한다."""
    quote = form.save(commit=False)
    customer = Company.objects.select_for_update().get(pk=quote.customer_id)
    if quote_id:
        current = Quote.objects.select_for_update().get(pk=quote_id)
        if current.cancelled_at or current.issued_on or current.updated_at.isoformat() != request.POST.get("revision"):
            raise ValidationError("다른 화면에서 변경하거나 발행한 견적입니다. 목록에서 다시 확인하세요.")
    else:
        duplicate = Quote.objects.filter(submission=form.cleaned_data["submission"]).first()
        if duplicate:
            return duplicate
        quote.submission = form.cleaned_data["submission"]
        quote.created_by = request.user
    rows = read_rows(request.POST, customer, quote.quoted_on)
    quote.customer_name = customer.estimate_company_name or customer.name
    quote.business_number = customer.business_number
    quote.address = customer.address
    quote.representative = customer.representative
    quote.is_draft = request.POST.get("action") == "draft"
    quote.save()
    if quote_id:
        quote.lines.all().delete()
    for row in rows:
        row.quote = quote
    QuoteLine.objects.bulk_create(rows)
    return quote


@delivery_view
def edit_quote(request, quote_id=None):
    """새 견적을 시작하거나 발행 전 저장한 견적을 이어 쓴다."""
    quote = get_object_or_404(Quote, pk=quote_id) if quote_id else None
    if quote and quote.cancelled_at:
        return redirect("delivery:revisions", quote.pk)
    if quote and quote.issued_on:
        return redirect("delivery:detail", quote_id)
    customer = quote.customer if quote else selected_customer(request.GET.get("customer"))
    on = quote.quoted_on if quote else timezone.localdate()
    quantities = {row.item_id: row.quantity for row in quote.lines.all()} if quote else {}
    form = QuoteForm(request.POST if request.method == "POST" else None,
                     instance=quote, initial={"customer": customer, "quoted_on": on})
    if request.method == "POST":
        if form.is_valid():
            try:
                saved = _save(form, request, quote_id)
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                # 저장 성공을 돌려받은 탭만 보관 중인 입력을 지우도록 원래 작성 경로를 알린다.
                messages.success(
                    request, "견적을 임시 저장했습니다." if saved.is_draft else "견적을 저장했습니다.",
                    extra_tags=f"saved-quote-{quote_id or 'new'}",
                )
                return redirect("delivery:quotes") if saved.is_draft else redirect("delivery:detail", saved.pk)
        customer = selected_customer(request.POST.get("customer"))
        on = form.cleaned_data.get("quoted_on", on)
        if customer:
            quantities = {r.item_id: request.POST.get(f"qty_{r.pk}", "")
                          for r in active_prices(on, customer=customer) if str(r.pk) in request.POST.getlist("rate")}
    context = _catalog(customer, on, quantities)
    if quote and request.method == "GET":
        before = {line.item_id: (line.price, line.original_price) for line in quote.lines.all()}
        now = {row["rate"].item_id: (row["rate"].amount, row["rate"].original_amount) for row in context["rows"]}
        if any(now.get(pk) != old for pk, old in before.items()):
            messages.warning(request, "단가 변경 또는 사용 중지된 품목이 있습니다. 저장 전 목록과 금액을 확인하세요.")
    return render_page(request, "delivery/quote_form.html", {
        **context, "form": form, "quote": quote, "revision": request.POST.get("revision", quote.updated_at.isoformat() if quote else ""),
    }, title="견적 수정" if quote else "새 견적 등록", section="quotes")
