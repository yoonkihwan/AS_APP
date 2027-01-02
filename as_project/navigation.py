"""관리 사이트의 제목, 메뉴, 첫 화면 데이터를 요청 경로별로 구성한다."""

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


# 메뉴를 펼치지 않고 업무 이름을 눌렀을 때 열리는 기본 페이지다.
AREAS = {
    "inventory": ("툴 입출고", "inventory_2", "tool_admin:index"),
    "admin": ("AS 관리", "build", "admin:index"),
    "delivery": ("납품 관리", "local_shipping", "delivery:status"),
    "closing": ("완료 대장 · 월마감", "fact_check", "delivery:closing"),
    "master": ("기준정보", "database", "master_data_admin:master_data_company_changelist"),
    "sysadmin": ("시스템 관리", "admin_panel_settings", "sysadmin:auth_user_changelist"),
}


# 하위 메뉴는 업무별로 한 곳에만 둔다. 각 경로는 즐겨찾기에서도 같은 이름을 쓴다.
MENUS = {
    "inventory": {
        "tool_admin:index": "대시보드",
        "tool_admin:tool_inventory_inventory_changelist": "통합 입출고 이력",
        "tool_admin:tool_inventory_inventorybatch_add": "입고 등록",
        "tool_admin:tool_inventory_outboundbatch_add": "출고 등록",
        "tool_admin:tool_inventory_toolstocksummary_changelist": "재고",
        "tool_admin:tool_inventory_legacyinventory_changelist": "통합 입출고 이력(구)",
    },
    "admin": {
        "admin:index": "대시보드",
        "admin:as_app_ashistory_changelist": "통합 이력",
        "admin:as_app_inboundbatch_add": "입고 등록",
        "admin:as_app_estimateregistration_changelist": "견적등록",
        "admin:as_app_statusregistration_changelist": "상태 등록",
        "admin:as_app_estimateticket_changelist": "견적서 발행",
        "admin:as_app_as_documents": "AS 문서 발행 이력",
        "admin:as_app_taxinvoiceticket_changelist": "세금계산서 등록",
        "admin:master_data_company_changelist": "업체관리",
        "admin:as_app_part_changelist": "수리부품 관리",
        "admin:master_data_tool_changelist": "브랜드 & 툴 관리",
    },
    "delivery": {
        "delivery:quotes": "견적등록",
        "delivery:status": "상태 등록",
        "delivery:quote_issues": "견적서 발행",
        "delivery:order_issues": "발주서 발행",
        "delivery:statement_issues": "거래명세서 발행",
        "delivery:companies": "업체관리",
        "delivery:prices": "품목 · 단가 관리",
    },
    "closing": {
        "delivery:closing": "완료 대장 · 월마감",
        "delivery:invoices": "계산서 확인 이력",
    },
    "master": {
        "master_data_admin:master_data_company_changelist": "매출처",
        "master_data_admin:master_data_outsourcecompany_changelist": "의뢰업체",
        "master_data_admin:master_data_companycategory_changelist": "단가 그룹",
        "master_data_admin:master_data_tool_changelist": "장비/툴 관리",
        "master_data_admin:master_data_brand_changelist": "브랜드 관리",
    },
    "sysadmin": {
        "sysadmin:auth_user_changelist": "사용자(회원) 관리",
        "sysadmin:admin_logentry_changelist": "전체 활동 기록",
    },
}
