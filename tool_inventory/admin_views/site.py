"""툴 관리자 사이트의 화면 진입점과 기준정보 자동완성을 관리한다."""

from django.db.models import Prefetch
from django.http import FileResponse, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import path, reverse
from unfold.admin import ModelAdmin
from unfold.sites import UnfoldAdminSite

from master_data.models import Brand, Tool
from tool_inventory import barcode
from tool_inventory.reports.pdf import period_pdf, stock_pdf


class ToolInventoryAdminSite(UnfoldAdminSite):
    """툴 전용 대시보드·보고서와 바코드 경로를 제공한다."""

    site_title = "장비/툴 관리 시스템"
    site_header = "장비/툴 관리 대시보드"
    site_url = None
    index_title = "대시보드"
    index_template = "tool_inventory/index.html"

    def app_index(self, request, app_label, extra_context=None):
        """개별 앱 목록 대신 툴 대시보드를 연다."""
        return HttpResponseRedirect(reverse("tool_admin:index"))

    def get_urls(self):
        """인쇄 경로에는 관리자 인증을 적용하고 스캔 API는 자체 직원 검사를 유지한다."""
        return [
            path("dashboard/stock-pdf/", self.admin_view(self.dashboard_stock_pdf), name="dashboard_stock_pdf"),
            path("dashboard/history-pdf/", self.admin_view(self.dashboard_history_pdf), name="dashboard_history_pdf"),
            path("barcode-sheet/", self.admin_view(self.barcode_sheet_view), name="barcode_sheet"),
            path("barcode-api/lookup/", barcode.lookup, name="barcode_api_lookup"),
            path("barcode-api/tool-info/", barcode.tool_info, name="barcode_api_tool_info"),
        ] + super().get_urls()

    def dashboard_stock_pdf(self, request: HttpRequest) -> FileResponse:
        """전체 현행 재고를 내려받는다."""
        return stock_pdf()

    def dashboard_history_pdf(self, request: HttpRequest) -> FileResponse:
        """조회 기간의 입고·출고 보고서를 내려받는다."""
        return period_pdf(request.GET.get("start", ""), request.GET.get("end", ""))

    def barcode_sheet_view(self, request: HttpRequest) -> HttpResponse:
        """품목이 있는 브랜드만 모아 작업대 비치용 A4 바코드 시트를 만든다."""
        brands = Brand.objects.order_by("name").prefetch_related(
            Prefetch("tools", queryset=Tool.objects.order_by("model_name"), to_attr="print_tools")
        )
        groups = [
            {"brand": brand, "tools": brand.print_tools, "count": len(brand.print_tools)}
            for brand in brands if brand.print_tools
        ]
        return render(request, "tool_inventory/barcode_sheet.html", {
            **self.each_context(request),
            "title": "품목 바코드 출력",
            "brand_tools": groups,
            "total_tools": sum(group["count"] for group in groups),
            "total_brands": len(groups),
        })


class AutocompleteAdmin(ModelAdmin):
    """기준정보 이름을 조회하되 툴 메뉴에 중복 표시하지 않는다."""

    search_fields = ["name"]

    def has_module_permission(self, request) -> bool:
        """자동완성에 필요한 등록은 유지하고 사이드바만 숨긴다."""
        return False


class ToolBrandAdmin(AutocompleteAdmin):
    """입출고 등록 시 브랜드 이름으로 검색한다."""


class ToolToolAdmin(AutocompleteAdmin):
    """품목명과 브랜드명으로 장비를 자동완성한다."""

    search_fields = ["model_name", "brand__name"]
    autocomplete_fields = ["brand"]


class ToolCompanyAdmin(AutocompleteAdmin):
    """매출처 자동완성을 제공하고 툴 사이트의 거래처 편집 화면 진입을 막는다."""

    def changelist_view(self, request, extra_context=None):
        """다른 사이트의 거래처 탭 대신 툴 대시보드로 보낸다."""
        return HttpResponseRedirect(reverse("tool_admin:index"))

    def change_view(self, request, object_id, form_url="", extra_context=None):
        """거래처 수정 링크도 목록과 같은 경로로 보낸다."""
        return HttpResponseRedirect(reverse("tool_admin:index"))


class ToolOutsourceCompanyAdmin(ToolCompanyAdmin):
    """매출처와 동일한 검색 규칙을 사용하는 입고처 자동완성이다."""
