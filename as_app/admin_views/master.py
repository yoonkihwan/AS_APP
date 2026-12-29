"""AS 전용 템플릿과 견적용 업체명을 공용 기준정보 화면에 적용한다."""

from master_data.admin_base import (
    BrandAdminBase,
    CompanyAdminBase,
    CompanyCategoryAdminBase,
    OutsourceCompanyAdminBase,
    ToolAdminBase,
)


class CompanyCategoryAdmin(CompanyCategoryAdminBase):
    """AS 업체 탭에서 단가 그룹을 관리한다."""

    change_list_template = "admin/as_app/companycategory/change_list.html"


class CompanyAdmin(CompanyAdminBase):
    """견적서 출력에 필요한 별도 업체명을 포함해 매출처를 편집한다."""

    change_list_template = "admin/as_app/company/change_list.html"
    fieldsets = (
        (
            "매출처 기본 정보",
            {"fields": ("name", "estimate_company_name", "business_number", "representative")},
        ),
        ("주소 및 기타", {"fields": ("address", "price_group")}),
    )


class BrandAdmin(BrandAdminBase):
    """AS 장비 탭과 자동완성에서 브랜드를 제공한다."""

    change_list_template = "admin/as_app/brand/change_list.html"


class ToolAdmin(ToolAdminBase):
    """AS 장비 탭에서 브랜드별 모델을 관리한다."""

    change_list_template = "admin/as_app/tool/change_list.html"


class OutsourceCompanyAdmin(OutsourceCompanyAdminBase):
    """수리의뢰에 필요한 외주 업체를 관리한다."""

    change_list_template = "admin/as_app/outsourcecompany/change_list.html"

    def has_module_permission(self, request):
        """별도 메뉴를 숨기고 업체 탭과 검색 연결은 유지한다."""
        return False
