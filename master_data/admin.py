"""공용 기준정보 관리 사이트의 진입점과 전용 화면을 등록한다."""

from django.http import HttpResponseRedirect
from django.urls import reverse
from unfold.sites import UnfoldAdminSite

from .admin_base import (
    BrandAdminBase, CompanyAdminBase, CompanyCategoryAdminBase, OutsourceCompanyAdminBase, ToolAdminBase,
)
from .models import Brand, Company, CompanyCategory, OutsourceCompany, Tool


class MasterDataAdminSite(UnfoldAdminSite):
    """AS와 재고 업무에서 공유하는 업체와 품목 정보를 관리한다."""

    site_title = "기준정보 관리"
    site_header = "기준정보 관리"
    site_url = None
    index_title = "기준정보 관리"

    def index(self, request, extra_context=None):
        """첫 화면으로 매출처 목록을 열어 준다."""
        return HttpResponseRedirect(reverse("master_data_admin:master_data_company_changelist"))


class MasterCompanyAdmin(CompanyAdminBase):
    """매출처 기본정보를 편집한다. 견적서용 업체명은 AS 화면에서 관리한다."""

    fieldsets = (
        ("매출처 기본 정보", {"fields": ("name", "business_number", "representative")}),
        ("주소 및 기타", {"fields": ("address", "price_group")}),
    )


master_data_site = MasterDataAdminSite(name="master_data_admin")
master_data_site.register(CompanyCategory, CompanyCategoryAdminBase)
master_data_site.register(Company, MasterCompanyAdmin)
master_data_site.register(OutsourceCompany, OutsourceCompanyAdminBase)
master_data_site.register(Brand, BrandAdminBase)
master_data_site.register(Tool, ToolAdminBase)
