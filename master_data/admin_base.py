"""AS와 기준정보 사이트에서 함께 쓰는 업체·브랜드·품목 목록의 설정이다."""

from unfold.admin import ModelAdmin

from as_project.admin_mixins import CustomTitleMixin, NoRelatedButtonsMixin


class TabAdmin(ModelAdmin):
    """같은 기준정보를 여러 관리 사이트의 탭에서 열 수 있게 한다."""

    active_tab = ""

    def changelist_view(self, request, extra_context=None):
        """현재 사이트의 템플릿에서 해당 메뉴를 활성화한다."""
        context = {**(extra_context or {}), "active_tab": self.active_tab}
        return super().changelist_view(request, extra_context=context)


class CompanyCategoryAdminBase(CustomTitleMixin, TabAdmin):
    """업체별 단가 그룹을 이름으로 검색한다."""

    active_tab = "category"
    custom_title = "단가그룹 관리"
    list_display = ["name"]
    search_fields = ["name"]


class CompanyAdminBase(CustomTitleMixin, NoRelatedButtonsMixin, TabAdmin):
    """매출처 목록과 검색을 공유하며 입력 항목은 사이트별로 지정한다."""

    active_tab = "company"
    custom_title = "업체관리"
    list_display = ["name", "business_number", "representative", "address", "price_group"]
    list_filter = ["price_group"]
    search_fields = ["name", "business_number", "representative"]
    list_per_page = 20


class OutsourceCompanyAdminBase(TabAdmin):
    """의뢰업체 연락처와 메모를 표시한다."""

    active_tab = "outsource"
    list_display = ["name", "contact", "memo"]
    search_fields = ["name"]
    list_per_page = 20


class BrandAdminBase(CustomTitleMixin, TabAdmin):
    """브랜드 검색과 장비 관리 탭을 연결한다."""

    active_tab = "brand"
    custom_title = "브랜드 관리"
    list_display = ["name"]
    search_fields = ["name"]

    def has_module_permission(self, request):
        """별도 사이드바 항목을 숨기고 장비 관리 탭에서 접근하게 한다."""
        return False


class ToolAdminBase(CustomTitleMixin, NoRelatedButtonsMixin, TabAdmin):
    """브랜드별 모델명 검색과 브랜드 자동완성을 제공한다."""

    active_tab = "tool"
    custom_title = "장비/툴 관리"
    list_display = ["brand", "model_name"]
    list_filter = ["brand"]
    search_fields = ["model_name", "brand__name"]
    autocomplete_fields = ["brand"]
    list_per_page = 20
