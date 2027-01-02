"""공통 관리자 설정이 각 사이트의 주소와 화면 구성을 보존하는지 확인한다."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse
from django.utils.html import escape

from master_data.models import Company

from .navigation import MENUS, site_header_callback, site_symbol_callback, site_title_callback


class NavigationTests(TestCase):
    """실제 메뉴에 연결한 주소를 역할별 로그인 상태로 연다."""

    def test_all_sidebar_links(self):
        """업무별 제목과 메뉴의 연결을 확인하고 권한 오류로 로그인 화면이 뜨지 않게 한다."""
        user = get_user_model()
        staff = user.objects.create_user("menu_staff", is_staff=True)
        manager = user.objects.create_superuser("menu_manager")
        for root, title, header, symbol in [
            ("/inventory/", "장비/툴 관리", "툴 입출고 관리", "inventory_2"),
            ("/admin/", "AS 관리", "AS 관리", "build"),
            ("/master/", "기준정보 관리", "기준정보 관리 포털", "database"),
            ("/sysadmin/", "시스템 관리", "시스템 권한 승인 센터", "admin_panel_settings"),
        ]:
            self.client.force_login(manager if root == "/sysadmin/" else staff)
            request = RequestFactory().get(root)
            self.assertEqual(site_title_callback(request), title)
            self.assertEqual(site_header_callback(request), header)
            self.assertEqual(site_symbol_callback(request), symbol)
            key = root.strip("/")
            screen = self.client.get(root, follow=True)
            self.assertContains(screen, 'id="nav-sidebar"', count=1)
            self.assertContains(screen, f'id="sub-{key}"', count=1)
            self.assertContains(screen, 'class="work-home" href="/"')
            self.assertNotContains(screen, 'id="theme-toggle"')
            self.assertNotContains(screen, 'class="work-head"')
            for route, label in MENUS[key].items():
                path = reverse(route)
                with self.subTest(site=root, path=path):
                    self.assertEqual(resolve(path).view_name, route)
                    self.assertContains(screen, f'href="{path}"')
                    self.assertContains(screen, escape(label))
                    page = self.client.get(path, follow=True)
                    self.assertEqual(page.status_code, 200)
                    self.assertNotIn("/login/", page.request["PATH_INFO"])
                    self.assertContains(page, f'href="{path}" aria-current="page"')

    def test_shared_company_has_distinct_forms_and_tabs(self):
        """기준정보와 AS의 업체 메뉴에서 제목과 견적용 이름 노출 차이를 보존한다."""
        self.client.force_login(get_user_model().objects.create_user("master_staff", is_staff=True))
        company = Company.objects.create(name="시험 매출처")
        for site in ("admin", "master_data_admin"):
            with self.subTest(site=site):
                url = reverse(f"{site}:master_data_company_changelist")
                listing = self.client.get(url)
                self.assertEqual(listing.context["active_tab"], "company")
                self.assertEqual(listing.context["title"], "업체관리")
                change = self.client.get(reverse(f"{site}:master_data_company_change", args=[company.pk]))
                fields = change.context["adminform"].form.fields
                self.assertEqual("estimate_company_name" in fields, site == "admin")
                self.assertFalse(fields["price_group"].widget.can_add_related)


class WorkViewTests(TestCase):
    """부분 전환은 같은 직원의 메뉴에만 적용하고 요청마다 권한을 확인한다."""

    def setUp(self):
        """첫 화면의 메뉴와 같은 조건으로 본문을 요청한다."""
        self.staff = get_user_model().objects.create_user("viewer", is_staff=True)
        self.staff.user_permissions.add(Permission.objects.get(
            content_type__app_label="delivery", codename="use_delivery",
        ))
        self.client.force_login(self.staff)
        home = self.client.get("/")
        self.assertContains(home, 'id="nav-sidebar"', count=1)
        self.headers = {"X-Work-View": home.wsgi_request._work_menu["guard"]}

    def test_workspace_responses(self):
        """조회 화면은 최신 본문을 보내고 바코드 등록기는 전체 초기화 절차를 유지한다."""
        for path in ["/", "/inventory/", "/admin/", "/admin/as_app/estimateticket/documents/",
                     "/delivery/", "/delivery/closing/"]:
            with self.subTest(path=path):
                response = self.client.get(path, headers=self.headers)
                self.assertContains(response, 'id="work-resources"', count=1)
                self.assertContains(response, 'id="work-pins"', count=1)
                self.assertContains(response, f'data-screen="{resolve(path).view_name}"')
                self.assertNotContains(response, 'id="nav-sidebar"')
                self.assertIn("no-store", response["Cache-Control"])
        batch = reverse("tool_admin:tool_inventory_inventorybatch_add")
        full = self.client.get(batch, headers=self.headers)
        self.assertContains(full, 'id="nav-sidebar"')
        self.assertContains(full, f'href="{batch}"')
        self.assertNotContains(full, 'id="work-resources"')

    def test_changed_session_and_permissions(self):
        """이전 로그인이나 권한에서 만든 헤더로 거래를 보거나 옛 메뉴를 유지할 수 없다."""
        self.client.logout()
        self.client.force_login(self.staff)
        fresh = self.client.get("/", headers=self.headers)
        self.assertContains(fresh, 'id="nav-sidebar"')
        self.headers = {"X-Work-View": fresh.wsgi_request._work_menu["guard"]}
        self.staff.user_permissions.clear()
        refreshed = self.client.get("/", headers=self.headers)
        self.assertContains(refreshed, 'id="nav-sidebar"')
        self.assertNotContains(refreshed, 'id="sub-delivery"')
        self.assertEqual(self.client.get("/delivery/", headers=self.headers).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.client.get("/delivery/", headers=self.headers), "/")
