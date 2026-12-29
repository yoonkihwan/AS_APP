"""공통 관리자 설정이 각 사이트의 주소와 화면 구성을 보존하는지 확인한다."""

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import resolve, reverse

from master_data.models import Company

from .navigation import sidebar_callback, site_header_callback, site_symbol_callback, site_title_callback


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
            groups = sidebar_callback(request)
            self.assertEqual(groups[0]["items"][0]["link"], "/")
            for group in groups:
                for item in group["items"]:
                    path = str(item["link"])
                    with self.subTest(site=root, path=path):
                        self.assertTrue(resolve(path).url_name)
                        page = self.client.get(path, follow=True)
                        self.assertEqual(page.status_code, 200)
                        self.assertNotIn("/login/", page.request["PATH_INFO"])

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
