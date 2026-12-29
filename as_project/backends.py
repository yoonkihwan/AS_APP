"""업무 화면과 시스템 관리 화면의 권한 경계를 적용한다."""

from django.contrib.auth.backends import ModelBackend


class StaffFullAccessBackend(ModelBackend):
    """활성 작업자의 업무 권한과 최고관리자의 계정·로그 권한을 구분한다."""

    # 앞으로 추가될 업무에 작업자 전원이 자동으로 접근하지 않도록 범위를 명시한다.
    business_apps = frozenset({"as_app", "master_data", "tool_inventory"})
    system_apps = frozenset({"auth", "admin"})

    # 동일한 AS 티켓을 보여주는 구 화면과 입고 묶음 편집에서도 삭제 권한을 통일한다.
    ticket_deletes = frozenset({
        "as_app.delete_asticket", "as_app.delete_ashistory",
        "as_app.delete_inboundticket", "as_app.delete_outboundticket",
    })

    def has_perm(self, user_obj, perm, obj=None):
        """업무 모델에는 작업자 권한을, 시스템 모델에는 관리자 제한을 적용한다."""
        if not user_obj.is_active:
            return False
        app_label = perm.partition(".")[0]
        # 과거에 저장한 개별·그룹 권한으로 계정 관리 제한이 풀리지 않게 한다.
        if app_label in self.system_apps or perm in self.ticket_deletes:
            return user_obj.is_superuser
        if user_obj.is_staff and app_label in self.business_apps:
            return True
        return super().has_perm(user_obj, perm, obj)

    def has_module_perms(self, user_obj, app_label):
        """업무 메뉴 노출에도 모델 권한과 같은 역할 구분을 사용한다."""
        if not user_obj.is_active:
            return False
        if app_label in self.system_apps:
            return user_obj.is_superuser
        if user_obj.is_staff and app_label in self.business_apps:
            return True
        return super().has_module_perms(user_obj, app_label)
