"""공통 업무 전환과 개인 즐겨찾기에 표시할 메뉴를 구성한다."""

from django.http import HttpRequest
from django.urls import reverse
from django.utils.crypto import salted_hmac

from .favorites import favorite_routes
from .navigation import AREAS, MENUS, _site


def _areas(request: HttpRequest) -> dict:
    """포털과 관리 사이트 모두 승인된 직원에게만 개인 작업 공간을 보여 준다."""
    user = request.user
    if not (user.is_authenticated and user.is_active and user.is_staff):
        return {}
    sites = {}
    for key, (label, icon, route) in AREAS.items():
        if key in ("delivery", "closing") and not user.has_perm("delivery.use_delivery"):
            continue
        if key == "sysadmin" and not user.is_superuser:
            continue
        sites[key] = {"label": label, "url": reverse(route), "icon": icon}
    return sites


def _menus(areas: dict) -> dict[str, dict]:
    """메뉴 이름은 서버에서 해석한다. 검색어나 문서 주소는 즐겨찾기에 넣지 않는다."""
    routes = {}
    for key, area in areas.items():
        labels = MENUS[key]
        if key == "delivery":
            # 업무 흐름 안에서 여는 등록 화면은 개인 바로가기에만 추가할 수 있다.
            labels = {**labels, "delivery:new": "새 견적 등록", "delivery:customer_new": "매출처 등록",
                      "delivery:supplier_new": "매입처 등록", "delivery:items": "공용 품목"}
        for route, label in labels.items():
            routes[route] = {"label": label, "area": area["label"], "url": reverse(route)}
    return routes


def allowed_routes(request: HttpRequest) -> dict[str, dict]:
    """저장 요청마다 동일한 접근 조건을 다시 적용한다."""
    return _menus(_areas(request))


def _active_menu(route: str, section: str, current: str) -> str:
    """상세·편집 화면에서는 돌아갈 업무 목록의 위치를 표시한다."""
    if current in ("delivery", "closing") and section:
        return f"delivery:{section}"
    if route.endswith(("_change", "_history", "_delete", "_add")):
        route = route.rsplit("_", 1)[0] + "_changelist"
    # AS의 세부 분류를 편집하는 동안에도 해당 업무가 선택된 상태를 유지한다.
    return {
        "admin:as_app_estimateticket_estimate_preview": "admin:as_app_estimateticket_changelist",
        "admin:master_data_brand_changelist": "admin:master_data_tool_changelist",
        "admin:master_data_outsourcecompany_changelist": "admin:master_data_company_changelist",
        "admin:master_data_companycategory_changelist": "admin:master_data_company_changelist",
        "admin:as_app_repairpreset_changelist": "admin:as_app_part_changelist",
    }.get(route, route)


def _tree(areas: dict, routes: dict, current: str, route: str, section: str) -> None:
    """각 업무의 세부 목록을 한 번만 표시하고 바로가기는 원래 업무 아래에 둔다."""
    parent = _active_menu(route, section, current)
    for key, area in areas.items():
        area["expanded"] = key == current or (current == "portal" and key == "inventory")
        area["items_list"] = [
            {"route": target, **routes[target], "active": target in (route, parent)} for target in MENUS[key]
        ]


def work_context(request: HttpRequest, section: str = "") -> dict:
    """허용된 업무와 즐겨찾기, 로그인별로 분리한 견적 보관 영역만 전달한다."""
    areas = _areas(request)
    if not areas:
        return {}
    route = request.resolver_match.view_name
    current = "portal" if route == "portal_view" else _site(request)
    routes = _menus(areas)
    active = _active_menu(route, section, current)
    favorites = [key for key in favorite_routes(request) if key in routes]
    # 화면 조각은 같은 로그인과 권한 구성이 유지된 상태에서만 반환한다.
    # 업무 권한 자체는 각 화면의 서버 검증을 그대로 거친다.
    identity = salted_hmac("work-tabs", f"{request.user.pk}:{request.session.session_key}").hexdigest()
    guard = salted_hmac("work-view", f"{identity}:{','.join(areas)}:{request.user.get_full_name()}").hexdigest()
    fragment = request.method == "GET" and request.headers.get("X-Work-View") == guard
    # 일반 관리자 화면은 부분 조회 헤더가 있어도 전체 메뉴를 직접 그린다.
    _tree(areas, routes, current, route, section)
    scope = ""
    if "delivery" in areas:
        # 이전 버전에서 작성하던 견적도 같은 로그인에서 복원되도록 기존 식별자 계산식을 유지한다.
        scope = f"as-work:{identity}"
    return {
        "guard": guard, "fragment": fragment, "active": route if route in MENUS.get(current, {}) else active,
        "scope": scope, "areas": areas, "current": current,
        "dashboard_title": {"tool_admin:index": "툴 입출고 현황", "admin:index": "AS 현황"}.get(route),
        "route": route, "favorites": [routes[name] for name in favorites],
        "pin": routes.get(route), "pinned": route in favorites,
    }
