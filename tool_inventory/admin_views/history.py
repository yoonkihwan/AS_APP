"""현행·과거 이력과 재고 현황의 조회, 출력 및 권한을 관리한다."""

from django.contrib import messages
from django.db.models import QuerySet
from django.http import FileResponse, HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.utils.html import format_html
from unfold.admin import ModelAdmin
from unfold.decorators import action, display

from as_project.admin_mixins import NoRelatedButtonsMixin
from tool_inventory import operations
from tool_inventory.models import Inventory
from tool_inventory.reports import excel, pdf
from tool_inventory.reports.data import current_stock, serial_text

PDF_BUTTON = {"style": "background-color: #9333ea; color: white; border: none;"}
EXCEL_BUTTON = {"style": "background-color: #10b981; color: white; border: none;"}


class ReadOnlyAdmin(ModelAdmin):
    """조회·출력 외에 직접 입력과 변경을 허용하지 않는 목록이다."""

    def has_add_permission(self, request) -> bool:
        """조회 화면을 통한 신규 생성은 금지한다."""
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        """직접 수정 주소로 접근해도 기록을 변경할 수 없다."""
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        """조회 전용 자료의 개별·일괄 삭제를 막는다."""
        return False


class HistoryFields:
    """현행·구 이력에서 검색할 항목과 상태 표시 형식을 공유한다."""

    list_display = (
        "display_status", "date", "supplier_text", "release_date", "release_company",
        "tool_text", "serial", "usage_process",
    )
    list_display_links = None
    list_filter = ("status", "supplier", "release_company")
    list_select_related = ("tool__brand", "supplier", "release_company")
    search_fields = ("tool__model_name", "tool__brand__name", "serial", "supplier__name", "release_company__name")
    list_per_page = 50

    @display(description="입고처")
    def supplier_text(self, obj: Inventory) -> str:
        """입고처 편집 링크 대신 명칭을 표시한다."""
        return str(obj.supplier) if obj.supplier else "-"

    @display(description="품목명")
    def tool_text(self, obj: Inventory) -> str:
        """브랜드와 품목명을 함께 표시한다."""
        return str(obj.tool) if obj.tool else "-"

    @display(description="상태")
    def display_status(self, obj: Inventory) -> str:
        """출고한 행만 색상 표시용 표식을 붙인다."""
        if obj.status == "재고":
            return obj.get_status_display()
        return format_html(
            '<span class="status-marker" data-status="repaired">{}</span>',
            obj.get_status_display(),
        )


class InventoryAdmin(HistoryFields, NoRelatedButtonsMixin, ModelAdmin):
    """현행 이력에서 선택한 장비의 출고를 취소하거나 내역을 출력한다."""

    list_display = HistoryFields.list_display + ("display_edit_button",)
    actions = ["cancel_outbound", "export_selected_to_pdf", "export_selected_to_excel"]
    search_fields = HistoryFields.search_fields + ("usage_process",)
    autocomplete_fields = ("tool", "supplier", "release_company")
    exclude = ("is_legacy",)

    class Media:
        """현행 이력에서 행 색상과 수정 필드 동작을 설정한다."""

        css = {"all": ("as_app/css/row_colors.css",)}
        js = ("as_app/js/inventory_change.js",)

    def get_ordering(self, request):
        """출고 상태나 매출처로 필터링할 때는 출고일, 그 외에는 입고일이 최신인 순서다."""
        if request.GET.get("release_company__id__exact") or request.GET.get("status__exact") == "출고":
            return ["-release_date", "tool__model_name"]
        return ["-date", "tool__model_name"]

    @action(description="↩️ 선택한 장비 출고 취소 (재고로 원복)")
    def cancel_outbound(self, request, queryset: QuerySet) -> None:
        """선택한 장비 중 출고 취소가 실제로 적용된 수량을 알린다."""
        count = operations.cancel_outbound(queryset)
        if count:
            messages.success(request, f"총 {count}개의 장비가 성공적으로 재고로 원복되었습니다.")
        else:
            messages.warning(request, "선택한 항목 중 '출고' 상태인 장비가 없습니다.")

    @action(description="📄 선택한 내역 PDF 다운로드", url_path="export-selected-pdf", attrs=PDF_BUTTON)
    def export_selected_to_pdf(self, request, queryset: QuerySet) -> FileResponse:
        """표시한 이력에서 선택한 행만 품목별로 묶어 인쇄한다."""
        return pdf.history_pdf(queryset)

    @action(description="📊 선택한 내역 엑셀 다운로드", url_path="export-selected-excel", attrs=EXCEL_BUTTON)
    def export_selected_to_excel(self, request, queryset: QuerySet) -> HttpResponse:
        """선택 장비별 상태와 거래처를 엑셀 파일로 내려받는다."""
        return excel.history_excel(queryset)

    def has_add_permission(self, request) -> bool:
        """신규 장비는 입고 등록에서만 추가한다."""
        return False

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        """수정 후 같은 화면을 계속 여는 버튼을 숨긴다."""
        context["show_save_and_continue"] = False
        return super().render_change_form(request, context, add, change, form_url, obj)

    def get_fields(self, request, obj=None):
        """기존 이력 수정 시 입고 묶음과 구 이력 구분은 양식에 노출하지 않는다."""
        if obj:
            return (
                "id", "date", "supplier_text", "tool_text", "serial", "release_date",
                "release_company", "usage_process", "status",
            )
        return ("date", "supplier", "tool", "serial", "usage_process", "status")

    def get_readonly_fields(self, request, obj=None):
        """입고 정보와 재고 상태를 보호하고 시리얼·출고일·출고처·공정만 수정하게 한다."""
        if obj:
            return ["id", "date", "supplier_text", "tool_text", "status"]
        return super().get_readonly_fields(request, obj)

    @display(description="수정")
    def display_edit_button(self, obj: Inventory) -> str:
        """선택한 개별 장비의 수정 화면으로 연결한다."""
        url = reverse("tool_admin:tool_inventory_inventory_change", args=[obj.pk])
        return format_html(
            '<a href="{}" style="'
            'display:inline-flex; align-items:center; gap:4px; '
            'padding:6px 12px; border-radius:6px; font-size:0.8rem; '
            'font-weight:600; text-decoration:none; '
            'background:#8b5cf6; color:#fff; '
            'transition:all .15s ease;" '
            'onmouseover="this.style.background=\'#7c3aed\'" '
            'onmouseout="this.style.background=\'#8b5cf6\'">'
            '📝 수정</a>',
            url,
        )


class OutboundInventoryAdmin(HistoryFields, ModelAdmin):
    """이전 출고 등록 주소와 새 일괄 출고 등록 화면을 연결한다."""

    list_display = ("display_status", "date", "supplier", "tool", "serial")
    list_filter = ["supplier", "tool__brand", "tool"]
    search_fields = ["serial", "supplier__name", "tool__model_name", "tool__brand__name"]
    list_per_page = 30

    class Media:
        """기존 상태 표시용 행 색상 서식을 유지한다."""

        css = {"all": ("as_app/css/row_colors.css",)}

    def changelist_view(self, request, extra_context=None):
        """기존 목록 주소로 들어온 경우 일괄 출고 화면을 연다."""
        return HttpResponseRedirect(reverse("tool_admin:tool_inventory_outboundbatch_add"))

    def get_queryset(self, request) -> QuerySet:
        """출고 가능한 현행 재고로 조회 대상을 제한한다."""
        return super().get_queryset(request).filter(status="재고")

    def add_view(self, request, form_url="", extra_context=None):
        """기존 추가 주소도 일괄 출고 화면으로 보낸다."""
        return HttpResponseRedirect(reverse("tool_admin:tool_inventory_outboundbatch_add"))


class LegacyInventoryAdmin(HistoryFields, ReadOnlyAdmin):
    """과거 입출고 이력만 읽기 전용으로 제공한다."""

    date_hierarchy = "date"

    class Media:
        """과거 이력 목록에도 상태별 행 색상을 적용한다."""

        css = {"all": ("as_app/css/row_colors.css",)}

    def get_queryset(self, request) -> QuerySet:
        """현행 기록이 섞이지 않도록 구 이력 전용 매니저를 사용한다."""
        return Inventory.legacy_objects.all()


class ToolStockSummaryAdmin(ReadOnlyAdmin):
    """브랜드와 품목별 현재 재고를 조회하고 선택한 품목만 출력한다."""

    list_display = ("brand", "model_name", "stock_count", "serial_list")
    search_fields = ("brand__name", "model_name")
    list_filter = ("brand",)
    list_per_page = 50
    actions = ["export_stock_pdf", "export_stock_excel"]

    def get_queryset(self, request) -> QuerySet:
        """목록의 수량과 시리얼을 같은 현행 재고 조회 결과로 표시한다."""
        return current_stock(super().get_queryset(request))

    @display(description="현재 재고 수량")
    def stock_count(self, obj) -> str:
        """번호 없는 장비까지 수량에 포함한다."""
        count = len(obj.stock_items)
        return format_html(
            '<span style="font-weight: bold; color: {};">{}개</span>',
            "#10b981" if count > 0 else "#ef4444", count,
        )

    @display(description="보유 시리얼 목록")
    def serial_list(self, obj) -> str:
        """실물 시리얼과 번호 없는 장비 수를 같이 표시한다."""
        return serial_text(obj.stock_items, for_screen=True)

    @action(description="재고 내역 출력 (PDF)", attrs=PDF_BUTTON)
    def export_stock_pdf(self, request, queryset: QuerySet) -> FileResponse:
        """선택한 품목의 재고를 인쇄한다."""
        return pdf.stock_pdf(queryset)

    @action(description="재고 내역 출력 (Excel)", attrs=EXCEL_BUTTON)
    def export_stock_excel(self, request, queryset: QuerySet) -> HttpResponse:
        """선택한 품목의 재고를 엑셀로 내려받는다."""
        return excel.stock_excel(queryset)
