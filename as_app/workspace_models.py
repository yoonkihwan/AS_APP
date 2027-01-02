"""직원의 업무 화면 설정을 계정별로 보관한다."""

from django.conf import settings
from django.db import models


class WorkspaceFavorite(models.Model):
    """고객 정보와 조회 조건이 섞인 주소 대신 공통 메뉴의 Django 경로 이름만 보관한다."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    route = models.CharField("메뉴 이름", max_length=128)

    class Meta:
        """한 사용자가 여러 기기에서 같은 메뉴를 추가해도 한 건만 유지한다."""

        default_permissions = ()
        constraints = [
            models.UniqueConstraint(fields=["user", "route"], name="unique_workspace_favorite"),
        ]
