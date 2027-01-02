"""납품·AS 완료 대장, 업체별 월마감 자료, 외부 세금계산서 확인 이력 화면이다."""

import calendar
import json
from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import path, reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_safe

from master_data.models import Company

from .billing import record_invoice, undo_invoice
from .closing_links import documents_for, month_files, month_zip
from .common import delivery_view, render_page
from .completed import amounts, completed_rows
from .models import InvoiceBatch


def _month(value: str) -> date:
    """잘못된 기간을 현재 달로 바꿔서 엉뚱한 마감 파일이 생성되지 않게 한다."""
    try:
        result = date.fromisoformat(value + "-01")
        if result.isoformat()[:7] != value:
            raise ValueError
        return result
    except ValueError:
        raise ValidationError("기준월을 연도와 월로 입력하세요.") from None


def _last(day: date) -> date:
    """윤년과 12월에도 같은 달의 마지막 날짜를 구한다."""
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _customer(value: str) -> Company | None:
    """빈 값일 때만 모든 업체를 조회한다."""
    if not value:
        return None
    pk = forms.IntegerField(min_value=1, max_value=2**63-1).clean(value)
    return get_object_or_404(Company, pk=pk)


def _selection(data) -> list[str]:
    """대량 선택도 하나의 폼 필드에 담아 보낸다. 서버에서 각 행을 다시 검증한다."""
    if "selection" not in data:
        return data.getlist("row")
    try:
        tokens = json.loads(data["selection"])
        if isinstance(tokens, list) and all(isinstance(token, str) for token in tokens):
            return tokens
    except (ValueError, RecursionError):
        pass
    raise ValidationError("완료 건을 다시 선택하세요.")


def _filtered(rows, params, links) -> list:
    """화면의 검색과 상태 필터는 업체 전체를 출력하는 월마감 자료와 구분한다."""
    kind, tax = params.get("kind"), params.get("tax")
    term = params.get("q", "").strip().casefold()
    if kind in ("delivery", "as"):
        rows = [r for r in rows if r.kind == kind]
    if tax == "no":
        rows = [r for r in rows if r.billable]
    elif tax == "yes":
        rows = [r for r in rows if r.invoiced]
    elif tax == "free":
        rows = [r for r in rows if not r.total]
    if term:
        rows = [r for r in rows if term in " ".join(
            [r.customer_name, r.number, r.manager, r.description, *(d.number for d in links[r.kind, r.pk].issued)]
        ).casefold()]
    return rows


@delivery_view
def closing(request: HttpRequest) -> HttpResponse:
    """등록은 별도 권한이 있는 담당자의 명시적인 POST 요청으로만 처리한다."""
    params = request.GET
    if request.method == "POST":
        try:
            batch = record_invoice(_selection(request.POST), request.POST.get("issued_on", ""),
                                   request.POST.get("reference", ""), request.user)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "외부 세금계산서 발행을 확인했습니다.")
            return redirect("delivery:invoice", batch.pk)
        return redirect(reverse("delivery:closing", query=params))

    today = timezone.localdate()
    this_month = today.replace(day=1)
    month = params.get("month", this_month.isoformat()[:7])
    customer = None
    rows, period_rows = [], []
    single_month = False
    links = {}
    try:
        customer = _customer(params.get("customer", ""))
        # 기준월을 명시적으로 비우면 전체 기간이다. 잘못된 월은 전체 조회로 넓히지 않는다.
        start = _month(month) if month else None
        end = _month(params["through"]) if params.get("through") else start
        if end and not start:
            raise ValidationError("마지막 달을 지정하려면 기준월을 입력하세요.")
        if end and end < start:
            raise ValidationError("마지막 달은 기준월보다 빠를 수 없습니다.")
        period_rows = completed_rows(start=start, end=_last(end) if end else None,
                                     customer_id=customer.pk if customer else None)
        links = documents_for(period_rows)
        rows = _filtered(period_rows, params, links)
        single_month = customer is not None and start is not None and start == end
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    # 월마감은 화면에서 필터로 감춘 건까지 포함하므로 전체 기간에서 검토 필요 건을 찾는다.
    needs_review = single_month and any(row.warning for row in period_rows)
    files = month_files(links) if single_month and not needs_review else {}
    return render_page(request, "delivery/closing.html", {
        "rows": [(r, links[r.kind, r.pk]) for r in reversed(rows)],
        "summary": amounts(rows), "params": params, "customer": customer,
        "customers": Company.objects.only("name", "business_number"), "month": month,
        "this_month": this_month.isoformat()[:7], "last_month": (this_month - timedelta(days=1)).isoformat()[:7],
        "pdf_count": len(files), "restored": any(doc.restored for doc in files.values()),
        "outside_period": single_month and any(doc.outside_period for p in links.values() for doc in p.issued),
        "sales": amounts(r for r in rows if r.kind == "delivery"),
        "repairs": amounts(r for r in rows if r.kind == "as"),
        "outstanding": amounts(r for r in rows if r.billable),
        "can_export": single_month and bool(period_rows) and not needs_review,
        "needs_review": needs_review, "month_total": amounts(period_rows) if single_month else None,
    }, title="완료 대장 · 월마감", section="closing")


@delivery_view
@require_safe
def monthly_file(request: HttpRequest, company_id: int, month: str, extension: str) -> HttpResponse:
    """고객용 파일은 필터나 선택 행에 관계없이 매출처 한 곳의 해당 월 전체만 내보낸다."""
    from .closing_documents import month_excel, month_pdf

    try:
        start = _month(month)
        company = _customer(str(company_id))
    except ValidationError as error:
        raise Http404 from error
    if extension not in ("pdf", "xlsx", "zip"):
        raise Http404
    rows = completed_rows(customer_id=company.pk, start=start, end=_last(start))
    if not rows:
        raise Http404
    if any(row.warning for row in rows):
        messages.error(request, "완료 대장에 표시된 검토 필요 내역을 먼저 점검하세요.")
        return redirect(reverse("delivery:closing", query={"customer": company.pk, "month": month}))
    name = company.estimate_company_name or company.name
    if extension == "zip":
        try:
            data = month_zip(rows)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect(reverse("delivery:closing", query={"customer": company.pk, "month": month}))
        mime = "application/zip"
    elif extension == "xlsx":
        data = month_excel(name, start, rows)
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        data = month_pdf(name, start, rows)
        mime = "application/pdf"
    response = HttpResponse(data, content_type=mime)
    safe_name = "".join(c for c in name if c.isalnum() or c in " -_")[:50]
    label = "견적서_거래명세서" if extension == "zip" else "월마감"
    filename = f"{month}_{safe_name}_{label}.{extension}"
    response["Content-Disposition"] = content_disposition_header(extension != "pdf", filename)
    return response


@delivery_view
@require_safe
def history(request: HttpRequest) -> HttpResponse:
    """발행일·업체·외부 승인번호로 보존된 확인 기록과 해제 기록을 함께 찾는다."""
    rows = InvoiceBatch.objects.select_related("created_by").prefetch_related("entries")
    params = request.GET
    customer = None
    try:
        customer = _customer(params.get("customer", ""))
        if customer:
            rows = rows.filter(customer=customer)
        if params.get("month"):
            start = _month(params["month"])
            rows = rows.filter(issued_on__range=(start, _last(start)))
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        rows = rows.none()
    if params.get("reference"):
        rows = rows.filter(reference__icontains=params["reference"].strip())
    page = Paginator(rows, 40).get_page(params.get("page"))
    for batch in page:
        batch.totals = amounts(batch.entries.all())
    return render_page(request, "delivery/invoices.html", {
        "page": page, "params": params, "customer": customer,
        "customers": Company.objects.only("name", "business_number"),
    }, title="계산서 확인 이력", section="invoices")


@delivery_view
def invoice(request: HttpRequest, pk: int) -> HttpResponse:
    """외부 발행을 확인한 내역과 해제 사유를 원래 금액으로 보여 준다."""
    batch = get_object_or_404(
        InvoiceBatch.objects.select_related("created_by", "cancelled_by").prefetch_related("entries"), pk=pk,
    )
    if request.method == "POST":
        try:
            if request.POST.get("action") != "undo":
                raise ValidationError("처리할 작업을 확인하세요.")
            undo_invoice(batch.pk, request.POST.get("reason", ""), request.user)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, "확인 기록을 해제했습니다. 실제 세금계산서에는 영향이 없습니다.")
        return redirect("delivery:invoice", batch.pk)
    return render_page(request, "delivery/invoice.html", {
        "batch": batch, "totals": amounts(batch.entries.all()),
        "return_month": min(row.day for row in batch.entries.all()),
        "last_month": max(row.day for row in batch.entries.all()),
    }, title=f"세금계산서 확인 · {batch.number}", section="invoices")


urlpatterns = [
    path("closing/", closing, name="closing"),
    path("closing/<int:company_id>/<str:month>.<str:extension>", monthly_file, name="monthly_file"),
    path("invoices/", history, name="invoices"),
    path("invoices/<int:pk>/", invoice, name="invoice"),
]
