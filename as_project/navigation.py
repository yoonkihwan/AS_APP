"""관리 사이트의 제목, 메뉴, 첫 화면 데이터를 요청 경로별로 구성한다."""

from django.urls import reverse_lazy


# 같은 경로 판정을 제목·헤더·아이콘·메뉴에서 공유한다.
SITE_LABELS = {
    "delivery": ("납품 관리", "납품 관리", "local_shipping"),
    "closing": ("완료 대장 · 월마감", "완료 대장 · 월마감", "fact_check"),
    "inventory": ("장비/툴 관리", "툴 입출고 관리", "inventory_2"),
    "sysadmin": ("시스템 관리", "시스템 권한 승인 센터", "admin_panel_settings"),
    "master": ("기준정보 관리", "기준정보 관리 포털", "database"),
    "admin": ("AS 관리", "AS 관리", "build"),
}


def _site(request) -> str:
    """관리 사이트의 첫 경로를 찾고 기존 기본값인 AS 화면을 사용한다."""
    if request.path.startswith(("/delivery/closing/", "/delivery/invoices/")):
        return "closing"
    prefix = request.path.split("/", 2)[1]
    return prefix if prefix in SITE_LABELS else "admin"


def site_title_callback(request) -> str:
    """현재 업무의 브라우저 탭 제목을 반환한다."""
    return SITE_LABELS[_site(request)][0]


def site_header_callback(request) -> str:
    """현재 업무의 상단 제목을 반환한다."""
    return SITE_LABELS[_site(request)][1]


def site_symbol_callback(request) -> str:
    """현재 업무의 아이콘 이름을 반환한다."""
    return SITE_LABELS[_site(request)][2]


def dashboard_callback(request, context):
    """재고와 AS의 집계를 분리하고 계정·기준정보는 별도 집계 없이 연다."""
    site = _site(request)
    if site == "inventory":
        from tool_inventory.dashboard import dashboard_callback as populate
    elif site == "admin":
        from as_app.dashboard import dashboard_callback as populate
    else:
        return context
    return populate(request, context)


# 각 항목은 메뉴명, 아이콘, Django URL 이름 순이다. 사용자별 메뉴 객체는 아래에서 새로 만든다.
QUOTE_MENU = ("견적서 발행", "description", "delivery:quote_issues")
STATEMENT_MENU = ("거래명세서 발행", "receipt", "delivery:statement_issues")
MENUS = {
    "closing": (
        ("매출 마감", (
            ("완료 대장 · 월마감", "fact_check", "delivery:closing"),
            ("계산서 확인 이력", "receipt_long", "delivery:invoices"),
        )),
        ("납품 문서", (QUOTE_MENU, STATEMENT_MENU)),
    ),
    "delivery": (
        ("납품 등록", (
            ("견적등록", "request_quote", "delivery:quotes"),
            ("상태 등록", "swap_horiz", "delivery:status"),
        )),
        ("정산 및 문서", (
            QUOTE_MENU,
            ("발주서 발행", "shopping_cart", "delivery:order_issues"),
            STATEMENT_MENU,
        )),
        ("기준 정보", (
            ("업체관리", "business", "delivery:companies"),
            ("품목 · 단가 관리", "sell", "delivery:prices"),
        )),
    ),
    "inventory": (
        ("대시보드", (
            ("대시보드", "dashboard", "tool_admin:index"),
        )),
        ("툴 입출고 관리", (
            ("통합 입출고 이력", "history", "tool_admin:tool_inventory_inventory_changelist"),
            ("입고 등록", "inbox", "tool_admin:tool_inventory_inventorybatch_add"),
            ("출고 등록", "local_shipping", "tool_admin:tool_inventory_outboundbatch_add"),
        )),
        ("재고", (
            ("재고", "inventory_2", "tool_admin:tool_inventory_toolstocksummary_changelist"),
        )),
        ("툴 입출고 관리(구)", (
            ("통합 입출고 이력(구)", "history_toggle_off", "tool_admin:tool_inventory_legacyinventory_changelist"),
        )),
        ("기준 정보", (
            ("매출처", "local_shipping", "master_data_admin:master_data_company_changelist"),
            ("입고업체", "store", "master_data_admin:master_data_outsourcecompany_changelist"),
            ("브랜드/툴 관리", "category", "master_data_admin:master_data_tool_changelist"),
        )),
    ),
    "sysadmin": (
        ("시스템 계정 관리", (
            ("사용자(회원) 관리", "person", "sysadmin:auth_user_changelist"),
        )),
        ("활동 모니터링", (
            ("전체 활동 기록", "history", "sysadmin:admin_logentry_changelist"),
        )),
    ),
    "master": (
        ("업체 관리", (
            ("매출처", "business", "master_data_admin:master_data_company_changelist"),
            ("의뢰업체", "handshake", "master_data_admin:master_data_outsourcecompany_changelist"),
            ("단가 그룹", "sell", "master_data_admin:master_data_companycategory_changelist"),
        )),
        ("장비 관리", (
            ("브랜드 & 툴", "hardware", "master_data_admin:master_data_tool_changelist"),
        )),
    ),
    "admin": (
        ("대시보드", (
            ("대시보드", "dashboard", "admin:index"),
        )),
        ("AS 관리", (
            ("통합 이력", "history", "admin:as_app_ashistory_changelist"),
        )),
        ("AS 등록", (
            ("입고 등록", "inbox", "admin:as_app_inboundbatch_add"),
            ("견적등록", "request_quote", "admin:as_app_estimateregistration_changelist"),
            ("상태 등록", "swap_horiz", "admin:as_app_statusregistration_changelist"),
        )),
        ("정산 및 문서", (
            ("견적서 발행", "description", "admin:as_app_estimateticket_changelist"),
            ("세금계산서 등록", "receipt_long", "admin:as_app_taxinvoiceticket_changelist"),
        )),
        ("기준 정보", (
            ("업체관리", "business", "admin:master_data_company_changelist"),
            ("수리부품 관리", "settings", "admin:as_app_part_changelist"),
            ("브랜드 & 툴 관리", "hardware", "admin:master_data_tool_changelist"),
        )),
    ),
}


def sidebar_callback(request) -> list[dict]:
    """포털 복귀 링크와 현재 사이트의 메뉴를 Unfold 형식으로 반환한다."""
    groups = [{
        "title": "내비게이션",
        "separator": False,
        "items": [{"title": "업무 현황판", "icon": "home", "link": "/"}],
    }]
    for title, entries in MENUS[_site(request)]:
        groups.append({
            "title": title,
            "separator": True,
            "items": [
                {"title": label, "icon": icon, "link": reverse_lazy(route)}
                for label, icon, route in entries
            ],
        })
    # 납품·AS 통합 금액은 전용 권한을 부여받은 직원에게만 표시한다.
    user = getattr(request, "user", None)
    if _site(request) in ("admin", "delivery") and user and user.is_staff and user.has_perm("delivery.use_delivery"):
        groups.append({
            "title": "매출 마감", "separator": True,
            "items": [{"title": label, "icon": icon, "link": reverse_lazy(route)}
                      for label, icon, route in MENUS["closing"][0][1]],
        })
    return groups
