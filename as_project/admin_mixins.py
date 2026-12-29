"""여러 관리 사이트에서 같은 방식으로 제목과 관계 필드를 표시한다."""

from collections.abc import Mapping

from django.forms import Field


def hide_related_buttons(fields: Mapping[str, Field]) -> None:
    """작업 중 기준정보를 실수로 변경하지 않도록 관계 위젯의 바로가기만 숨긴다."""
    for field in fields.values():
        widget = field.widget
        if hasattr(widget, "can_add_related"):
            widget.can_add_related = False
            widget.can_change_related = False
            widget.can_delete_related = False
            widget.can_view_related = False


class NoRelatedButtonsMixin:
    """관리자 등록·수정 폼에 관계 필드 표시 규칙을 적용한다."""

    def get_form(self, request, obj=None, **kwargs):
        """자동완성 기능과 권한은 그대로 두고 관련 버튼을 제거한다."""
        form = super().get_form(request, obj, **kwargs)
        hide_related_buttons(form.base_fields)
        return form


class CustomTitleMixin:
    """목록·등록·수정 화면에 같은 업무 제목을 사용한다."""

    custom_title = None

    def get_custom_title(self):
        """업무별로 지정한 제목이 없으면 모델의 복수 표시명을 사용한다."""
        return self.custom_title or self.model._meta.verbose_name_plural

    def _title_context(self, extra_context):
        """화면 호출자가 넘긴 탭 등 기존 정보를 유지한다."""
        return {**(extra_context or {}), "title": self.get_custom_title()}

    def changelist_view(self, request, extra_context=None):
        """목록 제목을 적용한다."""
        return super().changelist_view(request, extra_context=self._title_context(extra_context))

    def add_view(self, request, form_url="", extra_context=None):
        """신규 등록 제목을 적용한다."""
        return super().add_view(request, form_url, extra_context=self._title_context(extra_context))

    def change_view(self, request, object_id, form_url="", extra_context=None):
        """상세 편집 제목을 적용한다."""
        return super().change_view(request, object_id, form_url, extra_context=self._title_context(extra_context))
