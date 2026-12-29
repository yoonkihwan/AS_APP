"""포털 가입·게시판과 시스템 관리의 권한 경계를 검증한다."""

from secrets import token_urlsafe

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import NoReverseMatch, reverse

from as_app.models import ImprovementRequest


User = get_user_model()


class PortalAccountTests(TestCase):
    """작업자와 관리자에게 허용된 화면과 실제 저장 결과를 함께 확인한다."""

    @classmethod
    def setUpTestData(cls):
        """역할별로 분리한 테스트 전용 계정을 만든다."""
        cls.worker = User.objects.create_user(username="worker", is_staff=True)
        cls.manager = User.objects.create_superuser(username="manager")
        cls.pending = User.objects.create_user(username="pending", is_active=False)

    def test_worker_permissions_exclude_accounts_and_logs(self):
        """개별 계정 권한이 남아 있어도 작업자는 계정·로그를 관리할 수 없다."""
        self.worker.user_permissions.add(Permission.objects.get(codename="change_user"))
        for permission in ("auth.change_user", "auth.add_group", "admin.view_logentry"):
            with self.subTest(permission=permission):
                app = permission.split(".")[0]
                self.assertFalse(self.worker.has_perm(permission))
                self.assertFalse(self.worker.has_module_perms(app))
                self.assertTrue(self.manager.has_perm(permission))
        for permission in (
            "as_app.view_asticket",
            "master_data.add_tool",
            "tool_inventory.change_inventory",
        ):
            with self.subTest(permission=permission):
                self.assertTrue(self.worker.has_perm(permission))
                self.assertTrue(self.worker.has_module_perms(permission.split(".")[0]))
                self.assertFalse(self.pending.has_perm(permission))
        self.worker.is_active = False
        self.assertFalse(self.worker.has_module_perms("as_app"))
        self.assertFalse(self.worker.has_perm("as_app.view_asticket"))

    def test_as_site_has_no_account_or_group_routes(self):
        """기본 관리 사이트에는 계정·그룹 목록과 편집 경로가 존재하지 않는다."""
        for model in ("user", "group"):
            with self.assertRaises(NoReverseMatch):
                reverse(f"admin:auth_{model}_changelist")
        for account in (self.worker, self.manager):
            self.client.force_login(account)
            for path in ("", "user/", "group/", "user/add/", f"user/{self.pending.pk}/change/"):
                with self.subTest(account=account.username, path=path):
                    self.assertEqual(self.client.get(f"/admin/auth/{path}").status_code, 404)

    def test_only_manager_can_open_sysadmin_or_change_roles(self):
        """포털 메뉴 노출 여부와 별개로 직원의 직접 접근과 승인 요청을 막는다."""
        users = reverse("sysadmin:auth_user_changelist")
        logs = reverse("sysadmin:admin_logentry_changelist")
        login = reverse("sysadmin:login")
        self.client.force_login(self.worker)
        for url in (users, logs, reverse("sysadmin:auth_user_add")):
            response = self.client.get(url)
            self.assertRedirects(response, f"{login}?next={url}", fetch_redirect_response=False)
        response = self.client.post(
            users, {"action": "promote_to_admin", "_selected_action": self.pending.pk}
        )
        self.assertRedirects(response, f"{login}?next={users}", fetch_redirect_response=False)
        self.pending.refresh_from_db()
        self.assertFalse(self.pending.is_active)
        self.assertFalse(self.pending.is_superuser)
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(users).status_code, 200)
        self.assertEqual(self.client.get(logs).status_code, 200)

    def test_signup_requires_worker_approval(self):
        """직접 가입한 직원은 승인 후부터 로그인할 수 있고 다른 계정에는 영향이 없다."""
        password = token_urlsafe(24)
        signup = self.client.post(
            reverse("signup_view"),
            {"username": "applicant", "password1": password, "password2": password},
        )
        self.assertRedirects(signup, "/?signup=ok")
        applicant = User.objects.get(username="applicant")
        self.assertFalse(applicant.is_active)
        self.assertFalse(self.client.login(username="applicant", password=password))

        self.client.force_login(self.manager)
        users = reverse("sysadmin:auth_user_changelist")
        response = self.client.post(
            users, {"action": "approve_as_worker", "_selected_action": applicant.pk}
        )
        self.assertRedirects(response, users)
        applicant.refresh_from_db()
        self.pending.refresh_from_db()
        self.assertTrue(applicant.is_active and applicant.is_staff)
        self.assertFalse(applicant.is_superuser)
        self.assertFalse(self.pending.is_active)
        self.assertTrue(
            LogEntry.objects.filter(
                user=self.manager, action_flag=CHANGE, object_id=str(applicant.pk),
                change_message="작업자 승인",
            ).exists()
        )
        self.client.logout()
        login = self.client.post("/", {"username": "applicant", "password": password})
        self.assertRedirects(login, "/")
        self.assertEqual(self.client.session["_auth_user_id"], str(applicant.pk))

    def test_direct_creation_and_promotion(self):
        """관리자가 계정을 직접 생성한 후 지정한 사용자만 승격할 수 있다."""
        password = token_urlsafe(24)
        self.client.force_login(self.manager)
        add = reverse("sysadmin:auth_user_add")
        self.assertEqual(self.client.get(add).status_code, 200)
        response = self.client.post(
            add, {"username": "newuser", "password1": password, "password2": password, "_save": "1"}
        )
        created = User.objects.get(username="newuser")
        self.assertRedirects(response, reverse("sysadmin:auth_user_change", args=[created.pk]))
        self.assertFalse(created.is_superuser)
        self.assertTrue(created.check_password(password))
        users = reverse("sysadmin:auth_user_changelist")
        response = self.client.post(
            users, {"action": "promote_to_admin", "_selected_action": created.pk}
        )
        self.assertRedirects(response, users)
        created.refresh_from_db()
        self.assertTrue(created.is_active and created.is_staff and created.is_superuser)
        self.assertTrue(
            LogEntry.objects.filter(
                user=self.manager, action_flag=CHANGE, object_id=str(created.pk),
                change_message="관리자 승격",
            ).exists()
        )

    def test_suggestions_allow_author_deletion_and_admin_completion(self):
        """포털에서 직원은 개선사항을 쓰고 본인 글만 삭제하며 관리자가 완료한다."""
        data = {"improvement_title": "업무 화면 개선", "improvement_content": "목록 정렬 요청"}
        self.client.post("/", data)
        self.assertFalse(ImprovementRequest.objects.exists())
        self.client.force_login(self.worker)
        self.assertRedirects(self.client.post("/", data), "/")
        request = ImprovementRequest.objects.get(author=self.worker)
        self.assertContains(self.client.get("/"), request.title)
        self.client.post("/", {"complete_request_id": request.pk})
        request.refresh_from_db()
        self.assertEqual(request.status, ImprovementRequest.Status.PENDING)
        other = User.objects.create_user(username="other", is_staff=True)
        self.client.force_login(other)
        self.client.post("/", {"delete_request_id": request.pk})
        self.client.force_login(self.manager)
        self.client.post("/", {"complete_request_id": request.pk})
        request.refresh_from_db()
        self.assertEqual(request.status, ImprovementRequest.Status.COMPLETED)
        self.client.force_login(self.worker)
        self.client.post("/", {"delete_request_id": request.pk})
        self.assertFalse(ImprovementRequest.objects.exists())

    def test_suggestion_admin_checks_author_and_protects_admin_fields(self):
        """숨은 관리 화면에서도 작성자는 본문만, 관리자는 답변과 상태까지 수정한다."""
        item = ImprovementRequest.objects.create(
            author=self.worker, title="개선 요청", content="초안"
        )
        edit = reverse("admin:as_app_improvementrequest_change", args=[item.pk])
        delete = reverse("admin:as_app_improvementrequest_delete", args=[item.pk])
        fields = {
            "title": item.title,
            "content": "요청 내용 추가",
            "status": ImprovementRequest.Status.IN_PROGRESS,
            "admin_reply": "확인 중",
            "_save": "1",
        }

        other = User.objects.create_user(username="coworker", is_staff=True)
        self.client.force_login(other)
        self.assertEqual(self.client.post(edit, fields).status_code, 403)
        self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 403)
        item.refresh_from_db()
        self.assertEqual(item.content, "초안")

        self.client.force_login(self.worker)
        self.assertEqual(self.client.post(edit, fields).status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.content, fields["content"])
        self.assertEqual(item.status, ImprovementRequest.Status.PENDING)
        self.assertEqual(item.admin_reply, "")

        self.client.force_login(self.manager)
        self.assertEqual(self.client.post(edit, fields).status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, ImprovementRequest.Status.IN_PROGRESS)
        self.assertEqual(item.admin_reply, fields["admin_reply"])
        self.client.force_login(self.worker)
        self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 302)
        self.assertFalse(ImprovementRequest.objects.filter(pk=item.pk).exists())

    def test_suggestion_bulk_delete_is_admin_only(self):
        """본인과 타인 글이 섞인 일괄 삭제는 최고관리자에게만 허용한다."""
        own = ImprovementRequest.objects.create(author=self.worker, title="개선 요청", content="작업자")
        other = ImprovementRequest.objects.create(author=self.manager, title="개선 요청", content="관리자")
        listing = reverse("admin:as_app_improvementrequest_changelist")
        data = {
            "action": "delete_selected",
            "_selected_action": [own.pk, other.pk],
            "post": "yes",
        }
        self.client.force_login(self.worker)
        self.client.post(listing, data)
        self.assertEqual(ImprovementRequest.objects.count(), 2)
        self.client.force_login(self.manager)
        self.assertRedirects(self.client.post(listing, data), listing)
        self.assertFalse(ImprovementRequest.objects.exists())
