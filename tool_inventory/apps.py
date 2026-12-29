"""툴 입출고와 바코드 앱의 등록 설정이다."""

from django.apps import AppConfig


class ToolInventoryConfig(AppConfig):
    """툴 입출고와 바코드 모델의 앱 이름과 기본키 형식을 지정한다."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "tool_inventory"
    verbose_name = "대시보드"
