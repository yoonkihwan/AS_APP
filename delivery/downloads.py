"""납품 권한과 문서의 유효 여부를 확인하고 발행 당시 보관한 파일만 제공한다."""

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from django.contrib import messages
from django.db.models import Prefetch
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST, require_safe

from . import documents
from .common import delivery_view
from .models import PurchaseOrder, Quote, Statement
from .revision_archive import archived_bytes


def _file(content, name, extension="pdf", *, download=False):
    """인쇄용 PDF는 새 창에서 열고 선택 저장과 취소 이력 파일은 내려받는다."""
    types = {"pdf": "application/pdf", "zip": "application/zip",
             "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    response = HttpResponse(content, content_type=types[extension])
    method = "inline" if extension == "pdf" and not download else "attachment"
    response["Content-Disposition"] = f'{method}; filename="{name}.{extension}"'
    return response


@delivery_view
@require_safe
def quote_file(request, pk):
    """발행한 견적서를 다시 열어도 발송 여부가 바뀌지 않는다."""
    quote = get_object_or_404(
        Quote.objects.select_related("document_archive"), pk=pk, issued_on__isnull=False, is_draft=False, cancelled_at=None,
    )
    return _file(archived_bytes(quote), quote.number)


@delivery_view
@require_safe
def statement_file(request, pk):
    """이번 회차의 명세서 품목만 출력한다."""
    rows = Statement.objects.select_related("quote", "document_archive")
    statement = get_object_or_404(rows, pk=pk, cancelled_at=None, quote__cancelled_at=None, quote__is_draft=False)
    return _file(archived_bytes(statement), statement.number)


def _selected_papers(numbers: list[str], statements: bool) -> list[Quote | Statement]:
    """선택한 원본의 종류·번호·업체를 전부 확인한 뒤에만 묶음 파일을 만든다."""
    if not 1 <= len(numbers) <= 30 or len(set(numbers)) != len(numbers):
        return []
    keys = [value.rsplit("-", 1)[-1] for value in numbers]
    if not all(key.isascii() and key.isdecimal() and len(key) <= 18 for key in keys):
        return []
    active = Quote.objects.filter(is_draft=False, cancelled_at=None)
    if statements:
        rows = Statement.objects.filter(pk__in=keys, cancelled_at=None, quote__in=active).select_related("quote")
    else:
        rows = active.filter(pk__in=keys, issued_on__isnull=False)
    documents = {doc.number: doc for doc in rows.select_related("document_archive")}
    if set(documents) != set(numbers):
        return []
    # 같은 업체라도 과거 사업자번호가 다른 PDF는 별도로 검토하게 한다.
    quotes = [doc.quote if statements else doc for doc in documents.values()]
    if len({(q.customer_id, q.business_number.strip().replace("-", "")) for q in quotes}) != 1:
        return []
    return [documents[number] for number in numbers]


@delivery_view
@require_POST
def selected_files(request, statements: bool = False) -> HttpResponse:
    """발행·발송·납품 이력을 건드리지 않고 선택한 고객용 PDF를 원래 번호로 내려준다."""
    papers = _selected_papers(request.POST.getlist("document"), statements)
    if not papers:
        messages.error(request, "같은 매출처와 사업자번호의 유효한 발행본만 선택하세요. 선택 내역을 다시 확인하세요.")
        return redirect("delivery:statement_issues" if statements else "delivery:quote_issues")
    if len(papers) == 1:
        doc = papers[0]
        return _file(archived_bytes(doc), doc.number, download=True)
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as files:
        for doc in papers:
            files.writestr(f"{doc.number}.pdf", archived_bytes(doc))
    return _file(buffer.getvalue(), "statements" if statements else "quotes", "zip")


@delivery_view
@require_safe
def order_file(request, pk):
    """개별 공급사용 엑셀 한 개를 반환한다."""
    rows = PurchaseOrder.objects.select_related("document_archive")
    order = get_object_or_404(rows, pk=pk, cancelled_at=None, quote__cancelled_at=None)
    return _file(archived_bytes(order), order.number, "xlsx")


@delivery_view
@require_safe
def order_files(request, pk):
    """해당 견적에 유효한 발주서만 묶고 거래처별 파일은 개별 엑셀과 같게 유지한다."""
    orders = PurchaseOrder.objects.filter(cancelled_at=None).select_related("document_archive")
    rows = Quote.objects.prefetch_related(Prefetch("orders", queryset=orders.order_by("pk")))
    quote = get_object_or_404(rows, pk=pk, cancelled_at=None)
    if not quote.orders.exists():
        raise Http404
    return _file(documents.orders_zip(quote, render=archived_bytes), quote.number + "-orders", "zip")
