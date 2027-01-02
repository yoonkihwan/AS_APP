"""직원이 자신의 업무 메뉴 즐겨찾기를 추가하거나 해제한다."""

from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from as_app.workspace_models import WorkspaceFavorite


def _is_staff(request: HttpRequest) -> bool:
    """미승인·비활성 계정과 익명 사용자는 즐겨찾기를 읽거나 바꿀 수 없다."""
    user = request.user
    return user.is_authenticated and user.is_active and user.is_staff


def favorite_routes(request: HttpRequest) -> list[str]:
    """저장 순으로 경로 이름을 읽는다. 화면에는 현재 허용되는 메뉴만 연결한다."""
    if not _is_staff(request):
        return []
    return list(WorkspaceFavorite.objects.filter(user=request.user).order_by("pk").values_list("route", flat=True))


@never_cache
@require_POST
@csrf_protect
def workspace_favorite(request: HttpRequest) -> JsonResponse:
    """현재 직원에게 허용된 메뉴의 즐겨찾기 상태를 요청한 값으로 맞춘다."""
    if not _is_staff(request):
        return JsonResponse({"error": "직원 로그인이 필요합니다."}, status=403)

    from .workspace import allowed_routes

    # 사용자는 로그인 정보로만 결정한다. 중복 입력과 임의 URL·사용자 지정도 거부한다.
    data = request.POST
    if (
        set(data) - {"route", "pinned", "csrfmiddlewaretoken"}
        or len(data.getlist("route")) != 1 or not data["route"]
        or data.getlist("pinned") not in (["0"], ["1"])
    ):
        return JsonResponse({"error": "메뉴와 즐겨찾기 상태를 확인하세요."}, status=400)
    route = data["route"]
    if route not in allowed_routes(request):
        return JsonResponse({"error": "이용할 수 없는 메뉴입니다."}, status=403)

    # 같은 요청이 다시 도착해도 상태를 뒤집지 않는다.
    pinned = data["pinned"] == "1"
    if pinned:
        WorkspaceFavorite.objects.get_or_create(user=request.user, route=route)
    else:
        WorkspaceFavorite.objects.filter(user=request.user, route=route).delete()
    return JsonResponse({"route": route, "pinned": pinned})
