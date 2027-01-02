"""업무별 관리 사이트와 포털의 진입 경로를 연결한다."""

from django.contrib import admin
from django.contrib.auth.models import Group, User
from django.urls import include, path
from django.views.generic.base import RedirectView
from as_app import views as as_views
from as_project import views as as_project_views
from as_project.favorites import workspace_favorite
from tool_inventory.admin import tool_admin_site
from as_project.sysadmin import sysadmin_site
from tool_inventory import views as tool_views
from master_data.admin import master_data_site

# Django가 자동 등록한 계정·그룹 편집 경로는 AS 사이트 URL을 만들기 전에
# 제거한다. 계정 관리는 별도 등록된 관리자 전용 /sysadmin/에서만 제공한다.
for model in (User, Group):
    if admin.site.is_registered(model):
        admin.site.unregister(model)

urlpatterns = [
    path("", as_project_views.portal_view, name="portal_view"),
    # /admin/as_app/ 클릭 시 대시보드(메인)로 바로 리다이렉트
    path("admin/as_app/", RedirectView.as_view(url="/admin/", permanent=False)),
    path("admin/", admin.site.urls),
    path("inventory/", tool_admin_site.urls),
    path("delivery/", include("delivery.urls")),
    path("master/", master_data_site.urls),
    path("sysadmin/", sysadmin_site.urls),
    path("signup/", as_project_views.signup_view, name="signup_view"),
    path("api/workspace/favorite/", workspace_favorite, name="workspace_favorite"),
    path("api/tools-by-brand/", as_views.get_tools_by_brand, name="api_tools_by_brand"),
    path("api/inventory-by-tool/", tool_views.get_inventory_by_tool, name="api_inventory_by_tool"),
]

admin.site.site_header = "AS 관리"
admin.site.site_title = "AS 관리"
admin.site.index_title = "AS 관리"

