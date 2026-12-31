"""한 견적의 문서와 입고 이력을 모아 취소, 재작성, 보관본 다운로드를 처리한다."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Exists, OuterRef
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import path
from django.views.decorators.http import require_POST, require_safe

from .common import delivery_view, render_page
from .downloads import _file
from .models import InvoiceEntry, PurchaseOrder, Quote, Receipt
from .revision_service import cancel, cancellation_version, replace_quote, target_for


def _documents(rows):
    """보관 여부와 처리자를 함께 조회하고 파일 본문은 다운로드할 때만 읽는다."""
    return rows.select_related("created_by", "cancelled_by", "document_archive").defer("document_archive__content")


@delivery_view
@require_safe
def revisions(request: HttpRequest, quote_id: int) -> HttpResponse:
    """취소를 포함한 모든 관련 거래와 발행본을 한 곳에서 보여 준다."""
    quotes = _documents(Quote.objects.all()).select_related("replaces", "replacement")
    quote = get_object_or_404(quotes.prefetch_related("lines"), pk=quote_id)
    rows = []
    statements = _documents(quote.statements.all()).annotate(
        billed=Exists(InvoiceEntry.objects.filter(statement_id=OuterRef("pk"), active=True)),
    )
    sources = [
        ("quote", "견적서", [quote]),
        ("order", "발주서", _documents(quote.orders.all()).prefetch_related("lines__quote_line").order_by("pk")),
        ("statement", "거래명세서", statements.prefetch_related("lines__quote_line").order_by("pk")),
    ]
    for kind, label, papers in sources:
        for paper in papers:
            rows.append({"kind": kind, "label": label, "paper": paper})
    receipts = Receipt.objects.filter(line__order__quote=quote).select_related(
        "line__order", "line__quote_line", "created_by", "cancelled_by", "replacement",
    ).order_by("-received_on", "-pk")
    # 취소 전에 처리할 문서를 표에서 미리 안내한다. 입력 후에는 서비스가 잠금 아래에서 다시 확인한다.
    received_orders = {entry.line.order_id for entry in receipts if not entry.cancelled_at}
    for row in rows:
        if row["kind"] == "order":
            row["paper"].received_any = row["paper"].pk in received_orders
    quote.has_dependents = any(row["kind"] != "quote" and not row["paper"].cancelled_at for row in rows)
    return render_page(request, "delivery/revision_list.html", {
        "quote": quote, "rows": rows, "receipts": receipts,
    }, title="문서 이력 · 정정")


@delivery_view
def cancel_view(
    request: HttpRequest, quote_id: int, kind: str, pk: int, *, correct: bool = False,
) -> HttpResponse:
    """취소는 확인 화면을 거치고 이유를 적은 POST 요청에서만 처리한다."""
    if request.method == "POST":
        try:
            cancel(quote_id, kind, pk, request.POST, request.user, correct=correct)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(
                request, "입고 정정 내역을 저장했습니다." if correct else
                "취소 사유를 기록했습니다. 남은 수량과 후속 업무를 확인하세요.",
            )
        return redirect("delivery:revisions", quote_id)

    quote = get_object_or_404(Quote, pk=quote_id, cancelled_at=None)
    target = target_for(quote, kind, pk)
    if target.cancelled_at:
        return redirect("delivery:revisions", quote_id)
    return render_page(request, "delivery/revision_cancel.html", {
        "quote": quote, "target": target, "kind": kind, "revision": cancellation_version(quote, target),
        "correct": correct,
    }, title="입고 정정" if correct else "취소 내역 확인")


@delivery_view
@require_POST
def rewrite(request: HttpRequest, quote_id: int) -> HttpResponse:
    """취소된 견적만 새 번호로 이어서 작성한다."""
    new = replace_quote(quote_id, request.user)
    messages.info(request, "새 견적의 견적일과 등록 단가를 확인하고 저장하세요.")
    return redirect("delivery:edit", new.pk)


@delivery_view
@require_POST
def historical_file(request: HttpRequest, quote_id: int, kind: str, pk: int) -> HttpResponse:
    """취소 문서는 이력에서만 별도 이름으로 내려받고 활성 문서 다운로드와 구분한다."""
    quote = get_object_or_404(Quote, pk=quote_id)
    paper = target_for(quote, kind, pk)
    if isinstance(paper, Receipt) or not paper.cancelled_at or not getattr(paper, "document_archive", None):
        raise Http404
    return _file(
        bytes(paper.document_archive.content), "CANCELLED-" + paper.number,
        "xlsx" if isinstance(paper, PurchaseOrder) else "pdf", historical=True,
    )


urlpatterns = [
    path("<int:quote_id>/revisions/", revisions, name="revisions"),
    path("<int:quote_id>/revisions/<str:kind>/<int:pk>/cancel/", cancel_view, name="cancel"),
    path("<int:quote_id>/revisions/<str:kind>/<int:pk>/archive/", historical_file, name="historical_file"),
    path("<int:quote_id>/revisions/receipt/<int:pk>/correct/", cancel_view, {"kind": "receipt", "correct": True},
         name="correct_receipt"),
    path("<int:quote_id>/revisions/rewrite/", rewrite, name="rewrite"),
]
