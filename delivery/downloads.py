"""납품 권한과 문서 유효 여부를 확인하고 검토용 출력과 발행 원본을 구분한다."""

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from django.contrib import messages
from django.db.models import Prefetch, prefetch_related_objects
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST, require_safe

from as_app.utils.sales_form import review_forms_enabled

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


def _print_bytes(document: Quote | Statement | PurchaseOrder, *, original: bool = False) -> bytes:
    """개인 검토용 매출 PDF만 발행 당시 저장한 거래처·품목·단가로 다시 그린다."""
    if review_forms_enabled() and not isinstance(document, PurchaseOrder):
        if not original:
            render = documents.quote_pdf if isinstance(document, Quote) else documents.statement_pdf
            return render(document)
        # 발행 파일이 없는 과거 건을 원본 요청으로 새로 만들어 보관하지 않는다.
        if not getattr(document, "document_archive", None):
            raise Http404
    return archived_bytes(document)


@delivery_view
@require_safe
def quote_file(request, pk):
    """발행한 견적서를 다시 열어도 발송 여부가 바뀌지 않는다."""
    quote = get_object_or_404(
        Quote.objects.select_related("document_archive"), pk=pk, issued_on__isnull=False, is_draft=False, cancelled_at=None,
    )
    return _file(_print_bytes(quote, original=request.GET.get("original") == "1"), quote.number)


@delivery_view
@require_safe
def statement_file(request, pk):
    """이번 회차의 명세서 품목만 출력한다."""
    rows = Statement.objects.select_related("quote", "document_archive")
    statement = get_object_or_404(rows, pk=pk, cancelled_at=None, quote__cancelled_at=None, quote__is_draft=False)
    return _file(_print_bytes(statement, original=request.GET.get("original") == "1"), statement.number)


def _selected_papers(numbers: list[str], kind: str) -> list[Quote | Statement | PurchaseOrder]:
    """선택한 원본의 종류·번호·업체를 전부 확인한 뒤에만 묶음 파일을 만든다."""
    if not 1 <= len(numbers) <= 30 or len(set(numbers)) != len(numbers):
        return []
    keys = [value.rsplit("-", 1)[-1] for value in numbers]
    if not all(key.isascii() and key.isdecimal() and len(key) <= 18 for key in keys):
        return []
    active = Quote.objects.filter(is_draft=False, cancelled_at=None)
    if kind == "orders":
        rows = PurchaseOrder.objects.filter(pk__in=keys, cancelled_at=None, quote__in=active)
    elif kind == "statements":
        rows = Statement.objects.filter(pk__in=keys, cancelled_at=None, quote__in=active).select_related("quote")
    else:
        rows = active.filter(pk__in=keys, issued_on__isnull=False)
    documents = {doc.number: doc for doc in rows.select_related("document_archive")}
    if set(documents) != set(numbers):
        return []
    # 거래 방향별로 수신처를 검사해 다른 공급사에 보낼 파일이 섞이지 않게 한다.
    if kind == "orders":
        owners = {(doc.supplier_id, doc.supplier_name) for doc in documents.values()}
    else:
        quotes = [doc.quote if kind == "statements" else doc for doc in documents.values()]
        owners = {(q.customer_id, q.business_number.strip().replace("-", "")) for q in quotes}
    if len(owners) != 1:
        return []
    return [documents[number] for number in numbers]


@delivery_view
@require_POST
def selected_files(request, kind: str = "quotes") -> HttpResponse:
    """한 건은 개별 출력과 같은 양식으로, 여러 건은 문서번호별 파일을 담은 ZIP으로 내려준다."""
    papers = _selected_papers(request.POST.getlist("document"), kind)
    if not papers:
        if kind == "orders":
            messages.error(request, "같은 매입처와 수신처명의 유효한 발주서만 선택하세요.")
            return redirect("delivery:order_issues")
        messages.error(request, "같은 매출처와 사업자번호의 유효한 발행본만 선택하세요. 선택 내역을 다시 확인하세요.")
        return redirect("delivery:statement_issues" if kind == "statements" else "delivery:quote_issues")
    extension = "xlsx" if kind == "orders" else "pdf"
    if len(papers) == 1:
        doc = papers[0]
        return _file(_print_bytes(doc), doc.number, extension, download=True)
    if review_forms_enabled() and kind != "orders":
        prefetch_related_objects(papers, "lines__quote_line" if kind == "statements" else "lines")
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as files:
        for doc in papers:
            files.writestr(f"{doc.number}.{extension}", _print_bytes(doc))
    return _file(buffer.getvalue(), kind, "zip")


@delivery_view
@require_safe
def order_file(request, pk, *, printing=False):
    """매입처 한 곳의 발주서 엑셀 또는 그 파일의 인쇄용 PDF를 내려준다."""
    rows = PurchaseOrder.objects.select_related("document_archive")
    order = get_object_or_404(rows, pk=pk, cancelled_at=None, quote__cancelled_at=None, quote__is_draft=False)
    content = archived_bytes(order)
    if printing:
        from .order_paper import order_pdf

        try:
            return _file(order_pdf(order, content), order.number)
        except ValueError as exc:
            return HttpResponse(str(exc), status=422, content_type="text/plain; charset=utf-8")
    return _file(content, order.number, "xlsx")


@delivery_view
@require_safe
def order_files(request, pk):
    """해당 견적에 유효한 발주서만 묶고 거래처별 파일은 개별 엑셀과 같게 유지한다."""
    orders = PurchaseOrder.objects.filter(cancelled_at=None).select_related("document_archive")
    rows = Quote.objects.prefetch_related(Prefetch("orders", queryset=orders.order_by("pk")))
    quote = get_object_or_404(rows, pk=pk, cancelled_at=None, is_draft=False)
    if not quote.orders.exists():
        raise Http404
    return _file(documents.orders_zip(quote, render=archived_bytes), quote.number + "-orders", "zip")
