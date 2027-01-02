"""AS 티켓의 발행 문서 검색, 원본 재출력, 거래명세서 생성 및 정정 기록 화면이다."""

from io import BytesIO

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from unfold.decorators import action as unfold_action

from ..issuing import issue_statement, void_document
from ..models import ASDocument
from ..utils.sales_form import review_forms_enabled


def document_file(document: ASDocument, *, original: bool = False) -> HttpResponse:
    """검토 사이트에서는 같은 견적을 다시 요청해도 당시 내역을 현재 양식으로 보여 준다."""
    if (not original and not document.voided_at and document.kind == ASDocument.Kind.ESTIMATE
            and review_forms_enabled()):
        try:
            current = document.current_estimate_pdf
        except OSError:
            # 직인이나 양식 파일이 없을 때 과거 서식을 현재 양식으로 잘못 내려주지 않는다.
            return HttpResponse("검토 양식을 읽을 수 없습니다. 발행 이력에서 원본을 받으세요.",
                                status=503, content_type="text/plain; charset=utf-8")
        return FileResponse(BytesIO(current), as_attachment=True, filename=f"{document.number}-review.pdf",
                            content_type="application/pdf")
    # 취소한 문서 및 발행 원본은 인쇄 양식의 변경과 관계없이 그대로 보존한다.
    prefix = "cancelled-" if document.voided_at else ""
    return FileResponse(BytesIO(document.pdf), as_attachment=True, filename=f"{prefix}{document.number}.pdf",
                        content_type="application/pdf")


class TicketDocumentMixin:
    """통합 이력과 견적서 목록에 출고 명세서 발행과 개별 이력 링크를 함께 표시한다."""

    @admin.display(description="발행 내역")
    def display_documents(self, obj):
        """특정 장비의 문서 이력만 바로 열 수 있게 한다."""
        url = reverse("admin:as_app_as_documents")
        return format_html('<a class="as-doc-link" href="{}?ticket={}">이력 · 재출력</a>', url, obj.pk)

    @unfold_action(description="선택한 수리 출고분 거래명세서 PDF")
    def export_statement(self, request, queryset):
        """같은 업체의 출고 장비를 묶어 발행하고 재요청은 기존 파일로 응답한다."""
        try:
            ids = list(queryset.values_list("pk", flat=True))
            return document_file(issue_statement(ids, request.user))
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return HttpResponseRedirect(request.get_full_path())


class DocumentArchiveMixin:
    """발행 이후 부품·단가·거래처 마스터가 바뀌어도 저장 당시 그대로 재출력한다."""

    def get_urls(self):
        """관리자 권한 검사와 캐시 방지가 적용되는 경로를 등록한다."""
        protected = self.admin_site.admin_view
        return [
            path("documents/", protected(self.document_list), name="as_app_as_documents"),
            path("documents/<int:pk>/pdf/", protected(self.document_pdf), name="as_app_as_pdf"),
            path("documents/<int:pk>/void/", protected(self.document_void), name="as_app_as_void"),
        ] + super().get_urls()

    def document_list(self, request):
        """문서번호, 업체, 출고 장비, 구분으로 선택한 발행·취소 내역을 조회한다."""
        if not self.has_view_permission(request):
            raise PermissionDenied
        params = request.GET
        records = ASDocument.objects.defer("pdf").select_related("created_by", "voided_by").order_by("-pk")
        if params.get("ticket"):
            ticket = params["ticket"]
            records = records.filter(tickets__pk=int(ticket)) if ticket.isdecimal() and len(ticket) < 19 else records.none()
        if params.get("kind") in ASDocument.Kind.values:
            records = records.filter(kind=params["kind"])
        query = params.get("q", "").strip()
        if query:
            where = Q(company_name__icontains=query) | Q(tickets__serial_number__icontains=query)
            number = query.upper().split("-")[-1]
            if number.isdecimal() and len(number) < 19:
                where |= Q(pk=int(number))
            records = records.filter(where).distinct()
        context = {
            **self.admin_site.each_context(request), "title": "AS 문서 발행 이력",
            "page": Paginator(records, 30).get_page(params.get("page")),
            "review_forms": review_forms_enabled(),
            "query": query, "kinds": ASDocument.Kind.choices, "filters": params,
        }
        return TemplateResponse(request, "admin/as_app/documents.html", context)

    def document_pdf(self, request, pk):
        """현재 양식과 발행 당시 보관한 PDF에 같은 문서 조회 권한을 적용한다."""
        if not self.has_view_permission(request):
            raise PermissionDenied
        return document_file(get_object_or_404(ASDocument, pk=pk), original=request.GET.get("original") == "1")

    def document_void(self, request, pk):
        """관리 화면의 확인 요청에서만 취소 사유를 받는다."""
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not request.user.has_perm("as_app.change_estimateticket"):
            raise PermissionDenied
        document = get_object_or_404(ASDocument.objects.defer("pdf"), pk=pk)
        try:
            void_document(document, request.POST.get("reason", ""), request.user)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, f"{document.number} 취소를 기록했습니다. 원본은 이력에 보관합니다.")
        return HttpResponseRedirect(reverse("admin:as_app_as_documents"))
