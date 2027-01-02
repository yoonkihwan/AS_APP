"""납품 화면과 문서 다운로드에 같은 접근 권한 및 관리자 레이아웃을 적용한다."""

from functools import wraps

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from as_app.utils.sales_form import review_forms_enabled


def delivery_view(view):
    """활성 직원의 납품 전용 권한을 확인하고 단가와 문서의 브라우저 캐시를 막는다."""
    @wraps(view)
    @never_cache
    @require_http_methods(["GET", "HEAD", "POST"])
    def guarded(request, *args, **kwargs):
        """메뉴를 거치지 않은 직접 요청도 검사한다."""
        if not request.user.is_authenticated:
            return redirect("portal_view")
        if not request.user.is_active or not request.user.is_staff or not request.user.has_perm("delivery.use_delivery"):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return guarded


def render_page(request, template, context, *, title, section="status"):
    """공통 사이드바가 현재 업무를 표시하도록 목록 이름을 전달한다."""
    base = admin.site.each_context(request)
    return render(request, template, {
        **base, "today": timezone.localdate(), "section": section, "title": title,
        "environment": ("납품 검토용", "info"), "review_forms": review_forms_enabled(), **context,
    })
