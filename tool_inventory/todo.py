"""툴 대시보드에서 직원들이 공유하는 할 일 목록을 관리한다."""

import json

from django.db import transaction
from django.http import JsonResponse
from django.urls import path
from django.views.decorators.http import require_POST
from unfold.admin import ModelAdmin

from .models import TodoItem


class TodoItemAdmin(ModelAdmin):
    """직원 로그인과 CSRF 검사를 거친 요청만 할 일 변경에 사용한다."""

    list_display = ["title", "is_done", "created_at"]
    list_filter = ["is_done"]
    search_fields = ["title"]

    def has_module_permission(self, request):
        """사이드바에서 숨기고 대시보드에서 관리한다."""
        return False

    def get_urls(self):
        """기존 대시보드가 호출하는 경로와 URL 이름을 유지한다."""
        endpoints = [
            ("add/", self.api_add, "todoitem_api_add"),
            ("toggle/<int:pk>/", self.api_toggle, "todoitem_api_toggle"),
            ("delete/<int:pk>/", self.api_delete, "todoitem_api_delete"),
        ]
        return [
            path("api/" + url, self.admin_site.admin_view(require_POST(view)), name=name)
            for url, view, name in endpoints
        ] + super().get_urls()

    def api_add(self, request):
        """제목의 형식과 길이를 검증하고 내부 오류 정보는 응답에 포함하지 않는다."""
        try:
            data = json.loads(request.body)
        except (ValueError, UnicodeError):
            return JsonResponse({"ok": False, "error": "잘못된 요청입니다."}, status=400)
        title = data.get("title") if isinstance(data, dict) else None
        title = title.strip() if isinstance(title, str) else ""
        if not title or len(title) > TodoItem._meta.get_field("title").max_length or "\x00" in title:
            return JsonResponse({"ok": False, "error": "할 일 제목을 확인하세요."}, status=400)
        todo = TodoItem.objects.create(title=title)
        return JsonResponse({"ok": True, "id": todo.pk, "title": todo.title})

    @transaction.atomic
    def api_toggle(self, request, pk):
        """여러 작업자가 동시에 바꾸면 직전 완료 상태를 읽고 순차적으로 전환한다."""
        try:
            todo = TodoItem.objects.select_for_update().get(pk=pk)
        except TodoItem.DoesNotExist:
            return JsonResponse({"ok": False}, status=404)
        todo.is_done = not todo.is_done
        todo.save(update_fields=["is_done"])
        return JsonResponse({"ok": True, "is_done": todo.is_done})

    def api_delete(self, request, pk):
        """요청한 한 건만 지우고 이미 없는 경우에도 삭제 완료로 응답한다."""
        TodoItem.objects.filter(pk=pk).delete()
        return JsonResponse({"ok": True})
