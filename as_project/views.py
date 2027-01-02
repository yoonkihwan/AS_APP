"""직원 로그인과 가입, 포털 업무 현황과 개선사항 게시판의 요청을 처리한다."""

from django.conf import settings
from django.shortcuts import render, redirect
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth import login as auth_login, logout as auth_logout
from django.utils import timezone
from django.views.decorators.cache import never_cache

from .portal_status import portal_movements, portal_status


def signup_view(request):
    """회원가입 뷰 - 가입 승인을 위해 is_active 플래그를 False로 저장"""
    if request.method == "POST":
        form = UserCreationForm(request.POST)
        if form.is_valid():
            user = form.save(commit=False)
            user.is_active = False # 관리자 승인 전까지 로그인 불가
            user.save()
            return redirect('/?signup=ok')
    else:
        form = UserCreationForm()
    
    return render(request, 'signup.html', {'form': form})


@never_cache
def portal_view(request):
    """로그인, 직원 업무 현황과 개선사항을 각 요청의 사용자 권한으로 다시 조회한다."""
    if request.method == "POST":
        if "logout" in request.POST:
            auth_logout(request)
            return redirect('/')
        
        # 개선사항 요청 작성 처리
        if "improvement_title" in request.POST and request.user.is_authenticated:
            from as_app.models import ImprovementRequest
            title = request.POST.get("improvement_title", "").strip()
            content = request.POST.get("improvement_content", "").strip()
            if title and content:
                ImprovementRequest.objects.create(
                    title=title,
                    content=content,
                    author=request.user,
                )
            return redirect('/')

        # 개선사항 삭제 처리 (작성자 본인 또는 관리자만)
        if "delete_request_id" in request.POST and request.user.is_authenticated:
            from as_app.models import ImprovementRequest
            try:
                req_id = int(request.POST.get("delete_request_id"))
                req_obj = ImprovementRequest.objects.get(pk=req_id)
                if req_obj.author == request.user or request.user.is_superuser:
                    req_obj.delete()
            except (ValueError, ImprovementRequest.DoesNotExist):
                pass
            return redirect('/')

        # 개선사항 완료 처리 (관리자만)
        if "complete_request_id" in request.POST and request.user.is_superuser:
            from as_app.models import ImprovementRequest
            try:
                req_id = int(request.POST.get("complete_request_id"))
                ImprovementRequest.objects.filter(pk=req_id).update(
                    status=ImprovementRequest.Status.COMPLETED
                )
            except (ValueError, ImprovementRequest.DoesNotExist):
                pass
            return redirect('/')

        form = AuthenticationForm(request, data=request.POST)
        if form.is_valid():
            auth_login(request, form.get_user())
            return redirect('/')
    else:
        form = AuthenticationForm(request)

    # 개선사항 요청 목록 (최근 10건)
    recent_requests = []
    if request.user.is_authenticated:
        from as_app.models import ImprovementRequest
        recent_requests = list(
            ImprovementRequest.objects.all()
            .select_related("author")
            .order_by("-created_at")[:10]
        )

    today = timezone.localdate()
    staff = request.user.is_active and request.user.is_staff
    return render(request, "portal/staff.html" if staff else "portal.html", {
        "title": "업무 현황판",
        'form': form,
        'recent_requests': recent_requests,
        'work_items': portal_status(request.user, today),
        'movements': portal_movements(request.user, today, request.GET.get('activity')),
        'today': today,
        'delivery_review': getattr(settings, "DELIVERY_REVIEW", False),
        'private_catalog': getattr(settings, "PRIVATE_CATALOG_REVIEW", False),
    })
