"""납품 견적·거래명세서의 발행 전 작업과 발행 원본을 같은 메뉴에서 찾는다."""

import re
from datetime import date

from django import forms
from django.core.paginator import Paginator
from django.db.models import Exists, OuterRef, Prefetch, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.http import HttpRequest, HttpResponse
from django.urls import path
from django.views.decorators.http import require_safe

from master_data.models import Company

from .common import delivery_view, render_page
from .document_filters import DocumentFilters, period
from .downloads import selected_files
from .models import OrderLine, Quote, QuoteLine, Statement, StatementLine


class IssueFilters(DocumentFilters):
    """공통 검색 조건과 명세서에만 있는 실납품 조건을 검증한다."""

    customer = forms.ModelChoiceField(Company.objects.only("name", "business_number"), required=False)
    state = forms.ChoiceField(required=False, choices=(
        ("", "전체"), ("pending", "발행 전"), ("issued", "발행 내역"), ("unsent", "발송 대기"),
    ))

    def __init__(self, data, *, statements: bool):
        """실제 납품일로 확인할 수 있는 조건만 추가한다."""
        super().__init__(data)
        if statements:
            self.fields["state"].choices += [("waiting", "납품 대기"), ("done", "납품 완료")]


def _search(rows, term: str, *, statement: bool = False):
    """분할 명세서에서는 그 회차에 포함된 품목만 검색한다."""
    if not term:
        return rows
    parent = "quote__" if statement else ""
    number = re.fullmatch(r"([QS])-([0-9]{6})-([0-9]{4,18})", term.upper())
    if number:
        kind, day, pk = number.groups()
        if kind == "S" and not statement:
            return rows.none()
        try:
            written = date.fromisoformat("20" + day)
        except ValueError:
            return rows.none()
        if kind == "S":
            return rows.filter(pk=int(pk), issued_on=written)
        return rows.filter(**{parent + "pk": int(pk), parent + "quoted_on": written})

    fields = [parent + key for key in ("customer_name", "customer__name")]
    # 견적 제목에 여러 품목이 적혀 있어도 이번 회차에 없는 품목은 검색 결과에서 뺀다.
    if not statement:
        fields.append("title")
    fields.append("department")
    line = "lines__quote_line__" if statement else "lines__"
    fields.extend(line + key for key in ("name", "code", "spec"))
    match = Q()
    for field in fields:
        match |= Q(**{field + "__icontains": term})
    if term.isascii() and term.isdecimal() and len(term) <= 18:
        match |= Q(pk=int(term))
    return rows.filter(match).distinct()


def _outstanding(quotes):
    """누적 발행 수량이 견적 수량에 못 미친 행이 있는 확정 주문만 남긴다."""
    issued = StatementLine.objects.filter(
        quote_line_id=OuterRef("pk"), statement__cancelled_at=None,
    ).values("quote_line_id").annotate(quantity_sum=Sum("quantity")).values("quantity_sum")
    lines = QuoteLine.objects.filter(
        quote_id=OuterRef("pk"), quantity__gt=Coalesce(Subquery(issued), 0),
    )
    orders = OrderLine.objects.select_related("order").prefetch_related("receipts")
    return quotes.filter(Exists(lines), confirmed_on__isnull=False).prefetch_related(
        "lines", Prefetch("lines__order_lines", queryset=orders),
        Prefetch("lines__statement_lines", queryset=StatementLine.objects.select_related("statement")),
    )


def _pending(quotes, filters: dict, statements: bool, page: str):
    """준비한 수량의 예상 금액은 실제 발행액 또는 납품 실적과 구분한다."""
    rows = period(_search(quotes, filters["q"]), "quoted_on", filters)
    rows = _outstanding(rows) if statements else rows.filter(issued_on=None).prefetch_related("lines")
    pending = Paginator(rows.order_by("-quoted_on", "-pk"), 12).get_page(page)
    if statements:
        for quote in pending:
            # 발행 가능한 수량은 작성 화면과 같은 견적 행의 규칙으로 계산한다.
            quote.ready = [(line, line.issuable) for line in quote.lines.all() if line.unissued > 0]
            supply = sum(line.price * count for line, count in quote.ready)
            quote.ready_total = supply + supply // 10
            quote.can_issue = any(count for _, count in quote.ready)
            quote.needs_stock = any(line.to_order for line, _ in quote.ready)
    return pending


def issued_statements(state: str, quotes=None):
    """유효 명세서를 납품 여부로 나눈다. 포털과 목록 모두 명세서 한 회차를 한 건으로 센다."""
    if quotes is None:
        quotes = Quote.objects.filter(is_draft=False, cancelled_at=None)
    rows = Statement.objects.filter(quote__in=quotes, cancelled_at=None)
    if state in ("done", "waiting"):
        rows = rows.filter(delivered_on__isnull=state == "waiting")
    return rows


def _issued(quotes, filters: dict, statements: bool, page: str):
    """이미 발행한 명세서는 회차별로 나타내며 PDF 본문은 다운로드 때만 읽는다."""
    if statements:
        rows = issued_statements(filters["state"], quotes).select_related("quote")
        rows = rows.prefetch_related(Prefetch("lines", queryset=StatementLine.objects.select_related("quote_line")))
    else:
        rows = quotes.filter(issued_on__isnull=False).prefetch_related("lines")
    if filters["state"] == "unsent":
        rows = rows.filter(sent_on=None)
    rows = _search(period(rows, "issued_on", filters), filters["q"], statement=statements)
    rows = rows.select_related("document_archive").defer("document_archive__content")
    return Paginator(rows.order_by("-issued_on", "-pk"), 30).get_page(page)


@delivery_view
@require_safe
def issue_list(request: HttpRequest, statements: bool = False) -> HttpResponse:
    """어느 메뉴에서든 발행 전에 확인하고 보관된 고객용 문서는 즉시 재출력한다."""
    form = IssueFilters(request.GET, statements=statements)
    pending = issued = None
    if form.is_valid():
        filters = form.cleaned_data
        quotes = Quote.objects.filter(is_draft=False, cancelled_at=None)
        if filters["customer"]:
            quotes = quotes.filter(customer=filters["customer"])
        if filters["state"] in ("", "pending"):
            pending = _pending(quotes, filters, statements, request.GET.get("pending_page"))
        if filters["state"] != "pending":
            issued = _issued(quotes, filters, statements, request.GET.get("page"))
    return render_page(request, "delivery/issue_list.html", {
        "form": form, "statements": statements, "pending": pending, "issued": issued,
        "customers": form.fields["customer"].queryset, "customer": form.cleaned_data.get("customer"),
        "filters": request.GET,
    }, title="거래명세서 발행" if statements else "견적서 발행",
       section="statement_issues" if statements else "quote_issues")


urlpatterns = [
    path("documents/quotes/", issue_list, name="quote_issues"),
    path("documents/statements/", issue_list, {"statements": True}, name="statement_issues"),
    path("documents/quotes/download/", selected_files, name="selected_quotes"),
    path("documents/statements/download/", selected_files, {"kind": "statements"}, name="selected_statements"),
]
