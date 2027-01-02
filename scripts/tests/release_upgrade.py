"""가상 자료로 납품 도입 전 스키마에서 최신 버전까지 이관하고 운영용 정적 파일을 검증한다."""

import os
import secrets
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import Client
from django.urls import reverse
from django.utils import timezone

HOST = "release.example.org"


def _require(ok: bool, reason: str) -> None:
    """최적화 옵션으로 실행하더라도 검증 실패를 놓치지 않는다."""
    if not ok:
        raise RuntimeError(reason)


def _previous_schema() -> None:
    """297898d 시점의 앱별 최종 스키마에 재고·구 이력과 유상 AS 기록을 하나씩 넣는다."""
    _require(not connection.introspection.table_names(), "빈 검증 DB만 사용할 수 있습니다.")
    migrations = MigrationExecutor(connection)
    # 업무 앱은 기준 버전에 고정한다. Django 기본 앱만 설치된 버전의 이력을 사용한다.
    targets = [
        node for node in migrations.loader.graph.leaf_nodes()
        if node[0] in {"admin", "auth", "contenttypes", "sessions"}
    ]
    targets += [
        ("as_app", "0035_add_estimate_done_and_shipped_unrepaired_status"),
        ("master_data", "0002_company_estimate_company_name"),
        ("hr_app", "0001_initial"),
        ("tool_inventory", "0017_add_is_legacy_flag"),
    ]
    models = migrations.migrate(targets).apps
    date = timezone.localdate()
    brand = models.get_model("master_data", "Brand").objects.create(name="가상 브랜드")
    tool = models.get_model("master_data", "Tool").objects.create(brand=brand, model_name="모의 장비")
    customer = models.get_model("master_data", "Company").objects.create(name="가상 매출처")
    supplier = models.get_model("master_data", "OutsourceCompany").objects.create(name="가상 매입처")
    for serial, legacy in (("QA-1", False), ("QA-2", True)):
        models.get_model("tool_inventory", "Inventory").objects.create(
            tool=tool, serial=serial, supplier=supplier, date=date, is_legacy=legacy,
        )
    part = models.get_model("as_app", "Part").objects.create(brand=brand, name="가상 부품")
    ticket = models.get_model("as_app", "ASTicket").objects.create(
        tool=tool, serial_number="AS-1", company=customer, inbound_date=date,
        status="shipped", outbound_date=date, repair_cost=9900, tax_invoice=True,
    )
    models.get_model("as_app", "TicketUsedPart").objects.create(
        ticket_id=ticket.pk, part_id=part.pk, applied_price=10000,
    )


def _check_data() -> None:
    """기존 청구액과 세금계산서 확인, 사용 단가가 유지되고 신규 필드만 기본값인지 대조한다."""
    from as_app.models import ASTicket, TicketUsedPart, WorkspaceFavorite
    from delivery.models import Quote
    from tool_inventory.models import Inventory

    ticket = ASTicket.objects.get(serial_number="AS-1")
    part = TicketUsedPart.objects.get(ticket=ticket)
    history = (ticket.status, ticket.repair_cost, ticket.tax_invoice, ticket.is_free)
    _require(history == ("shipped", 9900, True, False), "기존 AS 출고·청구 내역이 일치하지 않습니다.")
    _require((part.quantity, part.applied_price) == (1, 10000), "기존 부품 수량·단가를 확인하세요.")
    _require(Inventory.objects.get().serial == "QA-1" and Inventory.legacy_objects.get().serial == "QA-2",
             "현행 재고와 구 이력을 구분할 수 없습니다.")
    _require(not Quote.objects.exists(), "마이그레이션 중 예시 견적이 생성되었습니다.")
    _require(not WorkspaceFavorite.objects.exists(), "새 즐겨찾기 목록이 비어 있지 않습니다.")


def _check_access() -> None:
    """발주 권한에 따라 화면과 즐겨찾기 접근이 바뀌고 재고 접근은 유지되는지 확인한다."""
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission

    # 실제 로그인 계정을 사용하지 않고 임시 직원의 다음 요청에 권한 변경이 반영되는지 확인한다.
    user = get_user_model().objects.create_user("release-worker", is_staff=True)
    client = Client(HTTP_HOST=HOST)
    client.force_login(user)
    orders = reverse("delivery:order_issues")
    _require(orders == "/delivery/documents/orders/", "발주서 메뉴의 주소가 배포 안내와 다릅니다.")
    permission = Permission.objects.get(content_type__app_label="delivery", codename="use_delivery")
    _require(client.get(orders, secure=True).status_code == 403, "일반 직원이 발주서를 열 수 있습니다.")
    user.user_permissions.add(permission)
    for target in ["order_issues", "quote_issues", "statement_issues", "closing"]:
        page = client.get(reverse(f"delivery:{target}"), secure=True)
        _require(page.status_code == 200, f"납품 담당자가 {target} 화면을 열 수 없습니다.")
    favorite = reverse("workspace_favorite")
    menu = {"route": "delivery:order_issues", "pinned": "1"}
    _require(client.post(favorite, menu, secure=True).status_code == 200, "발주서 즐겨찾기 등록 실패")
    portal = reverse("portal_view")
    _require(f'href="{orders}"'.encode() in client.get(portal, secure=True).content, "포털 즐겨찾기 누락")
    user.user_permissions.remove(permission)
    _require(client.get(orders, secure=True).status_code == 403, "권한 회수 후 발주서가 노출됩니다.")
    _require(client.post(favorite, menu, secure=True).status_code == 403, "권한 회수 후 발주서 즐겨찾기 변경 허용")
    _require(orders.encode() not in client.get(portal, secure=True).content, "권한 회수 후 포털에 발주서 노출")
    _require(client.get("/inventory/", secure=True).status_code == 200, "직원의 툴 입출고 접근 실패")


def _check_assets() -> None:
    """WhiteNoise의 HTTPS 응답과 수집한 화면·바코드 정적 파일의 내용이 같은지 대조한다."""
    from django.contrib.staticfiles.storage import staticfiles_storage

    client = Client(HTTP_HOST=HOST)
    for asset in (
        "delivery/base.css", "delivery/order_issues.css", "delivery/issues.js", "delivery/purchase.js",
        "delivery/purchase_receipts.js", "delivery/quote_draft.js", "as_app/js/scanner.js",
        "as_app/css/portal_status.css", "as_app/css/workspace.css", "as_app/css/admin_light.css",
        "as_app/css/section_links.css", "as_app/js/sidebar.js",
        "as_app/js/workspace.js", "as_app/js/work_favorites.js", "as_app/js/work_navigation.js",
        "unfold/fonts/material-symbols/styles.css", "unfold/fonts/material-symbols/Material-Symbols-Outlined.woff2",
    ):
        url = staticfiles_storage.url(asset)
        with closing(client.get(url, secure=True)) as response:
            _require(asset not in url and response.status_code == 200, f"운영용 정적 파일 전달 실패 · {asset}")
            _require("immutable" in response.get("Cache-Control", ""), f"버전별 정적 파일 캐시 누락 · {asset}")
            data = b"".join(response.streaming_content) if response.streaming else response.content
            if asset == "unfold/fonts/material-symbols/styles.css":
                # CSS에서 사용하는 글꼴도 문서의 미리 읽기와 같은 수집 파일이어야 중복 다운로드가 없다.
                font = staticfiles_storage.url("unfold/fonts/material-symbols/Material-Symbols-Outlined.woff2")
                _require(Path(font).name.encode() in data, "메뉴 글꼴 주소가 CSS와 다릅니다.")
            with staticfiles_storage.open(staticfiles_storage.stored_name(asset)) as collected:
                _require(bool(data) and data == collected.read(), f"수집한 정적 파일과 응답 불일치 · {asset}")


def main() -> None:
    """운영 설정을 상속하지 않고 일회용 SQLite와 별도 정적 파일 경로로만 실행한다."""
    import django

    _require(not settings.configured, "독립된 Python 프로세스에서 실행하세요.")
    os.environ.update(
        DJANGO_SETTINGS_MODULE="as_project.settings", DATABASE_URL="sqlite:///:memory:",
        ALLOWED_HOSTS=HOST, SECRET_KEY=secrets.token_urlsafe(64), DEBUG="False",
        CSRF_TRUSTED_ORIGINS=f"https://{HOST}", TRUST_PROXY_HTTPS="False", SECURE_SSL_REDIRECT="True",
        SECURE_HSTS_SECONDS="300", SECURE_HSTS_INCLUDE_SUBDOMAINS="False", SECURE_HSTS_PRELOAD="False",
    )
    with TemporaryDirectory(prefix="as-app-release-") as folder:
        settings.STATIC_ROOT = Path(folder) / "static"
        django.setup()
        from tool_inventory.management.commands.inventory_checkup import collect_counts

        _require(connection.vendor == "sqlite" and connection.settings_dict["NAME"] == ":memory:",
                 "메모리 SQLite 구성 오류")
        _previous_schema()
        before = collect_counts()
        call_command("migrate", interactive=False, verbosity=0)
        _require(collect_counts() == before, "이관 전후 재고 집계가 다릅니다.")
        _check_data()
        call_command("collectstatic", interactive=False, verbosity=0)
        _check_assets()
        _check_access()
        connection.close()
    print("기존 AS·재고 이전, 납품 권한 부여·회수 및 운영용 정적 파일 검사 통과")


if __name__ == "__main__":
    main()
