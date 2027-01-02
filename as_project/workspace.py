"""공통 업무 전환, 개인 즐겨찾기와 작업 탭에서 사용할 수 있는 경로를 구성한다."""

from django.http import HttpRequest
from django.urls import reverse
from django.utils.crypto import salted_hmac

from .favorites import favorite_routes
from .navigation import MENUS, _site

# 상단의 업무와 왼쪽 메뉴는 기존 사이트와 접근 권한을 그대로 사용한다.
AREAS = {
    "inventory": ("툴 입출고", "inventory_2", "tool_admin:index"),
    "admin": ("AS 관리", "build", "admin:index"),
    "delivery": ("납품 관리", "local_shipping", "delivery:status"),
    "closing": ("완료 대장 · 월마감", "fact_check", "delivery:closing"),
    "master": ("기준정보", "database", "master_data_admin:master_data_company_changelist"),
    "sysadmin": ("시스템 관리", "admin_panel_settings", "sysadmin:auth_user_changelist"),
}

# 개별 거래에는 즐겨찾기 대신 해당 거래를 다시 조회하는 작업 탭만 제공한다.
DETAILS = {
    "delivery:edit": "견적 수정",
    "delivery:detail": "견적 상세",
    "delivery:statement": "명세서 작성",
    "delivery:purchase": "발주 수량",
    "delivery:receipts": "발주·입고",
    "delivery:revisions": "문서 이력",
    "delivery:invoice": "계산서 확인",
    "delivery:supplier_edit": "매입처 수정",
    "delivery:price_edit": "단가 변경",
}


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
    for key in areas:
        for _, entries in MENUS[key]:
            for label, icon, route in entries:
                # 입출고의 기준정보 바로가기도 원래 사이트의 이름으로 구분한다.
                owner = "master" if route.startswith("master_data_admin:") else key
                if key == "closing" and route in routes:
                    continue
                routes[route] = dict(label=label, icon=icon, area=areas[owner]["label"], url=reverse(route))
    if "delivery" in areas:
        for name, label, icon in [
            ("new", "새 견적 등록", "post_add"), ("customer_new", "매출처 등록", "domain_add"),
            ("supplier_new", "매입처 등록", "add_business"), ("items", "공용 품목", "category"),
        ]:
            route = f"delivery:{name}"
            routes[route] = dict(label=label, area=areas["delivery"]["label"], icon=icon, url=reverse(route))
    if "admin" in areas:
        history = "admin:as_app_as_documents"
        routes[history] = dict(label="AS 문서 발행 이력", area="AS 관리", icon="history", url=reverse(history))
    return routes


def allowed_routes(request: HttpRequest) -> dict[str, dict]:
    """저장 요청마다 동일한 접근 조건을 다시 적용한다."""
    return _menus(_areas(request))


def _pages(areas: dict, routes: dict) -> dict:
    """변경 양식의 탭은 거래별로 분리하고 계정·암호 양식은 다시 열지 않는다."""
    pages = {key: {"url": item["url"], "label": item["label"], "area": item["area"]}
             for key, item in routes.items()}
    for name, info in routes.items():
        if name.endswith("_changelist") and not name.startswith("sysadmin:"):
            edit = name.removesuffix("_changelist") + "_change"
            pages[edit] = {
                "label": info["label"], "area": info["area"],
                "url": reverse(edit, args=[1]).replace("/1/", "/{id}/"),
            }
    if "delivery" in areas:
        for name, label in DETAILS.items():
            # 숫자 식별자만 치환한다. 저장된 문자열을 이동할 주소로 직접 사용하지 않는다.
            pages[name] = {
                "label": label, "url": reverse(name, args=[1]).replace("/1/", "/{id}/"),
                "area": "매출 마감" if name == "delivery:invoice" else "납품 관리",
            }
    return pages


def work_context(request: HttpRequest) -> dict:
    """탭에는 현재 권한에 맞는 경로 표와 로그인별로 다른 저장 영역만 전달한다."""
    areas = _areas(request)
    if not areas:
        return {}
    route = request.resolver_match.view_name
    current = _site(request)
    routes = _menus(areas)
    favorites = [key for key in favorite_routes(request) if key in routes]
    params = request.resolver_match.kwargs
    # 실제 세션 키나 로그인 ID는 HTML과 브라우저 저장소에 남기지 않는다.
    scope = salted_hmac("work-tabs", f"{request.user.pk}:{request.session.session_key}").hexdigest()
    return {
        "scope": f"as-work:{scope}", "areas": areas, "current": current,
        "route": route, "pages": _pages(areas, routes), "favorites": [routes[name] for name in favorites],
        "pin": routes.get(route), "pinned": route in favorites,
        "reference": params.get("quote_id") or params.get("pk") or params.get("object_id"),
    }
