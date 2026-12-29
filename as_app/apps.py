"""AS 접수와 수리·정산 앱의 등록 설정이다."""

from django.apps import AppConfig


class AsAppConfig(AppConfig):
    """AS 접수와 수리·정산 모델의 앱 이름과 기본키 형식을 지정한다."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "as_app"
    verbose_name = "대시보드"
