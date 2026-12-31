"""권한과 발행 상태를 확인한 뒤 보관한 문서 내용으로 파일을 만든다."""

from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_safe

from . import documents
from .common import delivery_view
from .models import PurchaseOrder, Quote, Statement


def _file(content, name, extension="pdf"):
    """PDF는 인쇄용으로 열고 매입 발주 파일은 내려받는다."""
    types = {"pdf": "application/pdf", "zip": "application/zip",
             "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    response = HttpResponse(content, content_type=types[extension])
    method = "inline" if extension == "pdf" else "attachment"
    response["Content-Disposition"] = f'{method}; filename="{name}.{extension}"'
    return response


@delivery_view
@require_safe
def quote_file(request, pk):
    """발행한 견적서를 다시 열어도 발송 여부가 바뀌지 않는다."""
    quote = get_object_or_404(Quote.objects.prefetch_related("lines"), pk=pk, issued_on__isnull=False)
    return _file(documents.quote_pdf(quote), quote.number)


@delivery_view
@require_safe
def statement_file(request, pk):
    """이번 회차의 명세서 품목만 출력한다."""
    rows = Statement.objects.select_related("quote").prefetch_related("lines__quote_line")
    statement = get_object_or_404(rows, pk=pk)
    return _file(documents.statement_pdf(statement), statement.number)


@delivery_view
@require_safe
def order_file(request, pk):
    """개별 공급사용 엑셀 한 개를 반환한다."""
    order = get_object_or_404(PurchaseOrder.objects.prefetch_related("lines__quote_line"), pk=pk)
    return _file(documents.order_excel(order), order.number, "xlsx")


@delivery_view
@require_safe
def order_files(request, pk):
    """해당 견적의 발주서만 묶는다."""
    quote = get_object_or_404(Quote, pk=pk)
    if not quote.orders.exists():
        raise Http404
    return _file(documents.orders_zip(quote), quote.number + "-orders", "zip")
