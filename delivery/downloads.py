"""납품 권한과 문서의 유효 여부를 확인하고 발행 당시 보관한 파일만 제공한다."""

from django.db.models import Prefetch
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_safe

from . import documents
from .common import delivery_view
from .models import PurchaseOrder, Quote, Statement
from .revision_archive import archived_bytes


def _file(content, name, extension="pdf", *, historical=False):
    """PDF는 인쇄용으로 열고 엑셀과 취소 이력 파일은 내려받는다."""
    types = {"pdf": "application/pdf", "zip": "application/zip",
             "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    response = HttpResponse(content, content_type=types[extension])
    method = "inline" if extension == "pdf" and not historical else "attachment"
    response["Content-Disposition"] = f'{method}; filename="{name}.{extension}"'
    return response


@delivery_view
@require_safe
def quote_file(request, pk):
    """발행한 견적서를 다시 열어도 발송 여부가 바뀌지 않는다."""
    quote = get_object_or_404(
        Quote.objects.select_related("document_archive"), pk=pk, issued_on__isnull=False, cancelled_at=None,
    )
    return _file(archived_bytes(quote), quote.number)


@delivery_view
@require_safe
def statement_file(request, pk):
    """이번 회차의 명세서 품목만 출력한다."""
    rows = Statement.objects.select_related("quote", "document_archive")
    statement = get_object_or_404(rows, pk=pk, cancelled_at=None, quote__cancelled_at=None)
    return _file(archived_bytes(statement), statement.number)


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
