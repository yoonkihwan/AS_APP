"""납품 견적과 명세를 발행·보관하거나 수량을 예약하지 않고 PDF로 검토한다."""

from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import path
from django.views.decorators.http import require_POST, require_safe

from .common import delivery_view
from .documents import quote_pdf, statement_preview_pdf
from .downloads import _file
from .fulfillment import prepare_statement
from .listing import quote_set
from .models import Quote


@delivery_view
@require_safe
def quote_preview(request: HttpRequest, quote_id: int) -> HttpResponse:
    """미발행 견적만 현재 저장값으로 출력하고 발행 후에는 보관본을 사용한다."""
    quote = get_object_or_404(
        Quote.objects.prefetch_related("lines"), pk=quote_id, is_draft=False, issued_on=None, cancelled_at=None,
    )
    revision = request.GET.get("revision")
    if revision is not None and quote.updated_at.isoformat() != revision:
        return HttpResponse("견적이 변경됐습니다. 새로고침 후 다시 확인하세요.", status=409, content_type="text/plain")
    return _file(quote_pdf(quote, preview=True), f"preview-{quote.number}")


@delivery_view
@require_POST
def statement_preview(request: HttpRequest, quote_id: int) -> HttpResponse:
    """작성 중인 수령 부서·수량·비고를 검증하되 제출한 판매단가나 계산값은 사용하지 않는다."""
    quote = get_object_or_404(quote_set(), pk=quote_id, confirmed_on__isnull=False, cancelled_at=None, is_draft=False)
    try:
        candidate, rows = prepare_statement(quote, request)
    except ValidationError as exc:
        return HttpResponse(" ".join(exc.messages), status=400, content_type="text/plain")
    return _file(statement_preview_pdf(candidate, rows), f"preview-statement-{quote.number}")


urlpatterns = [
    path("<int:quote_id>/preview/quote.pdf", quote_preview, name="quote_preview"),
    path("<int:quote_id>/preview/statement.pdf", statement_preview, name="statement_preview"),
]
