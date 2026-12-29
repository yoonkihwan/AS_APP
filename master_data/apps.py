"""거래처와 공용 품목 앱의 등록 설정이다."""

from django.apps import AppConfig


class MasterDataConfig(AppConfig):
    """거래처와 공용 품목 모델의 앱 이름과 기본키 형식을 지정한다."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "master_data"
    verbose_name = "기준정보"
