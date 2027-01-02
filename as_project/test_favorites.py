"""업무 메뉴 즐겨찾기의 기기 간 유지와 사용자·권한 경계를 검사한다."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Permission
from django.db import IntegrityError, transaction
from django.test import Client, RequestFactory, TestCase
from django.urls import reverse

from as_app.models import WorkspaceFavorite

from .favorites import favorite_routes


class WorkspaceFavoriteTests(TestCase):
    """메뉴 표시 여부와 별개로 서버에 직접 제출한 즐겨찾기 변경을 검증한다."""

    @classmethod
    def setUpTestData(cls):
        """역할과 권한이 다른 시험 계정을 준비한다."""
        users = get_user_model().objects
        cls.worker = users.create_user("favorites_worker", is_staff=True)
        cls.other = users.create_user("favorites_other", is_staff=True)
        cls.manager = users.create_superuser("favorites_manager")
        cls.visitor = users.create_user("favorites_visitor")
        cls.pending = users.create_user("favorites_pending", is_staff=True, is_active=False)
        cls.permission = Permission.objects.get(content_type__app_label="delivery", codename="use_delivery")
        cls.endpoint = reverse("workspace_favorite")
        cls.inbound = "tool_admin:tool_inventory_inventorybatch_add"
        cls.orders = "delivery:order_issues"
        cls.accounts = "sysadmin:auth_user_changelist"

    def _set(self, route: str, pinned: bool, *, status: int = 200) -> None:
        """메뉴 저장 응답에 사용자 정보나 주소가 담기지 않는지 확인한다."""
        response = self.client.post(self.endpoint, {"route": route, "pinned": "1" if pinned else "0"})
        self.assertEqual(response.status_code, status)
        if status == 200:
            self.assertEqual(response.json(), {"route": route, "pinned": pinned})
            self.assertIn("no-store", response["Cache-Control"])

    def test_two_devices_and_different_users(self):
        """동일 계정은 다른 기기에서도 추가한 순서로 읽고 다른 직원의 즐겨찾기는 변경하지 않는다."""
        self.client.force_login(self.worker)
        self._set(self.inbound, True)
        self.worker.user_permissions.add(self.permission)
        self._set(self.orders, True)
        self._set(self.inbound, True)
        second = Client()
        second.force_login(self.worker)
        request = second.get("/inventory/").wsgi_request
        with self.assertNumQueries(1):
            self.assertEqual(favorite_routes(request), [self.inbound, self.orders])
        self.client.force_login(self.other)
        self.assertEqual(favorite_routes(self.client.get("/inventory/").wsgi_request), [])
        self._set(self.inbound, True)
        for _ in range(2):
            response = second.post(self.endpoint, {"route": self.inbound, "pinned": "0"})
            self.assertEqual(response.json(), {"route": self.inbound, "pinned": False})
        self.assertEqual(favorite_routes(request), [self.orders])
        self.assertEqual(favorite_routes(self.client.get("/inventory/").wsgi_request), [self.inbound])

    def test_sidebar_follows_permissions(self):
        """현재 계정에 허용된 업무만 표시하고 상세 거래의 경로 목록은 보내지 않는다."""
        self.client.force_login(self.worker)
        basic = self.client.get("/inventory/")
        self.assertContains(basic, 'aria-label="업무 전환"')
        self.assertContains(basic, 'data-workspace=""')
        self.assertNotContains(basic, f'href="{reverse("delivery:closing")}"')
        self.assertNotContains(basic, f'href="{reverse(self.accounts)}"')
        self.worker.user_permissions.add(self.permission)
        staff = self.client.get("/inventory/")
        self.assertContains(staff, 'data-workspace="as-work:')
        self.assertContains(staff, f'href="{reverse("delivery:closing")}"')
        self.assertNotContains(staff, f'href="{reverse(self.accounts)}"')
        self.client.force_login(self.manager)
        admin = self.client.get("/inventory/")
        self.assertContains(admin, f'href="{reverse(self.accounts)}"')
        for response in (basic, staff, admin, self.client.get("/")):
            self.assertNotContains(response, "data-work-tabs")
            self.assertNotContains(response, 'id="work-pages"')
            self.assertNotContains(response, "delivery:receipts")

    def test_database_uniqueness_and_user_removal(self):
        """계정과 메뉴 조합의 중복 저장을 DB가 막고 계정 삭제 시 개인 설정도 삭제한다."""
        WorkspaceFavorite.objects.create(user=self.worker, route=self.inbound)
        with self.assertRaises(IntegrityError), transaction.atomic():
            WorkspaceFavorite.objects.create(user=self.worker, route=self.inbound)
        self.worker.delete()
        self.assertFalse(WorkspaceFavorite.objects.exists())

    def test_current_role_required(self):
        """비직원과 익명은 읽기·쓰기를 차단하고 직원은 현재 허용된 메뉴만 변경한다."""
        for user in (AnonymousUser(), self.pending, self.visitor):
            self.client.logout()
            if user.is_authenticated:
                self.client.force_login(user)
            self._set(self.inbound, True, status=403)
            request = RequestFactory().get("/")
            request.user = user
            with self.assertNumQueries(0):
                self.assertEqual(favorite_routes(request), [])
        self.client.force_login(self.worker)
        self._set(self.accounts, True, status=403)
        self._set(self.orders, True, status=403)
        self.assertFalse(WorkspaceFavorite.objects.exists())
        self.worker.user_permissions.add(self.permission)
        self._set(self.orders, True)
        self.assertContains(self.client.get("/"), f'href="{reverse(self.orders)}"')
        self.worker.user_permissions.remove(self.permission)
        self._set(self.orders, False, status=403)
        # 이전에 저장한 메뉴도 권한을 회수하면 포털·툴 관리의 바로가기에 표시하지 않는다.
        for page in ("/", "/inventory/"):
            self.assertNotContains(self.client.get(page), reverse(self.orders))
        self.client.force_login(self.manager)
        self._set(self.accounts, True)

    def test_rejects_non_menu_and_invalid_data(self):
        """주소·조회 조건·다른 계정 번호나 중복 지시가 개인 설정으로 기록되지 않게 한다."""
        self.client.force_login(self.manager)
        for route in ("/inventory/", "https://example.org/", "delivery:quotes?q=A", "delivery:detail"):
            self._set(route, True, status=403)
        for invalid in (
            {}, {"route": ""}, {"pinned": "1"}, {"route": self.inbound},
            {"route": self.inbound, "pinned": "yes"},
            {"route": self.inbound, "pinned": ["0", "1"]},
            {"route": [self.inbound, self.orders], "pinned": "1"},
            {"route": self.inbound, "pinned": "1", "user": self.worker.pk},
        ):
            self.assertEqual(self.client.post(self.endpoint, invalid).status_code, 400)
        self.assertFalse(WorkspaceFavorite.objects.exists())

    def test_post_requires_csrf(self):
        """인증된 브라우저에서도 GET 또는 CSRF 토큰 없는 요청은 상태를 바꾸지 않는다."""
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.worker)
        action = {"route": self.inbound, "pinned": "1"}
        self.assertEqual(client.get(self.endpoint, action).status_code, 405)
        self.assertEqual(client.post(self.endpoint, action).status_code, 403)
        self.assertFalse(WorkspaceFavorite.objects.exists())
        client.get("/inventory/")
        token = client.cookies[settings.CSRF_COOKIE_NAME].value
        self.assertEqual(client.post(self.endpoint, action, HTTP_X_CSRFTOKEN=token).status_code, 200)
        self.assertTrue(WorkspaceFavorite.objects.filter(user=self.worker, route=self.inbound).exists())
