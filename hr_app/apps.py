"""과거 근태 기록 보존 앱의 등록 설정이다."""

from django.apps import AppConfig


class HrAppConfig(AppConfig):
    """과거 근태 기록 보존 모델의 앱 이름과 기본키 형식을 지정한다."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "hr_app"
