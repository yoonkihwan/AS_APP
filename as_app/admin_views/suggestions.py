"""포털의 개선사항 요청 게시판 관리 권한과 표시를 정의한다."""

from django.contrib import admin
from django.utils.html import format_html
from unfold.admin import ModelAdmin

from as_project.admin_mixins import CustomTitleMixin, NoRelatedButtonsMixin


class ImprovementRequestAdmin(CustomTitleMixin, NoRelatedButtonsMixin, ModelAdmin):
    """포탈 개선사항 요청 게시판"""

    custom_title = "개선사항 요청"

    list_display = [
        "status_badge",
        "title",
        "author",
        "created_at",
        "has_reply",
    ]
    list_filter = ["status"]
    search_fields = ["title", "content", "author__username"]
    list_per_page = 20
    ordering = ["-created_at"]

    def has_change_permission(self, request, obj=None):
        """일반 직원은 본인이 작성한 요청만 수정할 수 있다."""
        return super().has_change_permission(request, obj) and (
            obj is None or request.user.is_superuser or obj.author_id == request.user.pk
        )

    def has_delete_permission(self, request, obj=None):
        """본인 글의 단건 삭제를 허용하고 일괄 삭제는 관리자에게만 허용한다."""
        return super().has_delete_permission(request, obj) and (
            request.user.is_superuser or (obj is not None and obj.author_id == request.user.pk)
        )

    def get_fieldsets(self, request, obj=None):
        """권한과 등록 여부에 따라 편집할 필드를 구분한다."""
        if obj is None:
            # 새 글 작성 시: 제목, 내용만
            return (
                (
                    "요청 내용",
                    {
                        "fields": ("title", "content"),
                    },
                ),
            )
        # 기존 글 수정 시
        fieldsets = [
            (
                "요청 내용",
                {
                    "fields": ("title", "content", "author", "created_at"),
                },
            ),
        ]
        if request.user.is_superuser:
            fieldsets.append(
                (
                    "관리자 처리",
                    {
                        "fields": ("status", "admin_reply"),
                    },
                )
            )
        return fieldsets

    def get_readonly_fields(self, request, obj=None):
        """기존 자료 중 이 화면에서 수정할 수 없는 필드를 지정한다."""
        if obj is None:
            return []
        readonly = ["author", "created_at"]
        # 일반 사용자는 자기 글만 수정 가능 (제목/내용), 상태/답변은 관리자만
        if not request.user.is_superuser:
            readonly += ["status", "admin_reply"]
        return readonly

    def save_model(self, request, obj, form, change):
        """새 글 작성 시 자동으로 작성자 설정"""
        if not change:
            obj.author = request.user
        super().save_model(request, obj, form, change)

    @admin.display(description="상태", ordering="status")
    def status_badge(self, obj):
        """개선 요청의 처리 단계별로 다른 색상을 적용한다."""
        color_map = {
            "PENDING": "#f59e0b",
            "IN_PROGRESS": "#3b82f6",
            "COMPLETED": "#10b981",
            "REJECTED": "#ef4444",
        }
        color = color_map.get(obj.status, "#6b7280")
        return format_html(
            '<span style="display:inline-block;padding:3px 10px;border-radius:999px;'
            'font-size:0.75rem;font-weight:600;color:#fff;background:{};">{}</span>',
            color,
            obj.get_status_display(),
        )

    @admin.display(description="답변", boolean=True)
    def has_reply(self, obj):
        """관리자 답변의 존재 여부를 표시한다."""
        return bool(obj.admin_reply)

    class Media:
        """현재 화면에 필요한 스타일과 스크립트를 연결한다."""

        css = {"all": ("as_app/css/hide_fab.css",)}

    # 사이드바에 표시하지 않음 (포탈에서 직접 관리)
    def has_module_permission(self, request):
        """별도 메뉴를 숨기고 기존 주소는 유지한다."""
        return False
