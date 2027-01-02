"""포털·대시보드에서 입출고 등록과 품목 인쇄까지 오프라인으로 검증한다.

Django 의존성과 Playwright가 설치된 Python 및 Chromium이 필요하다.
Cloud에서는 저장소 루트에서 다음 두 줄을 실행한다.
    packages=$(venv/bin/python -c 'import site; print(site.getsitepackages()[0])')
    PYTHONPATH="$packages" python3 -B -m scripts.tests.inventory_browser

에이전트의 URL 분기만 실행하며 Windows 키보드 훅·실기기·재고 저장은 검사하지 않는다.
인쇄 검사에서는 외부 인코더에 전달하는 값과 용지에 표시될 항목을 확인한다.
"""

import io
import os
import re
import secrets
import shutil
import sys
from configparser import ConfigParser
from datetime import date, datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

BASE = "http://testserver"
AS_INBOUND = "/admin/as_app/inboundbatch/add/"
INBOUND = "/inventory/tool_inventory/inventorybatch/add/"
OUTBOUND = "/inventory/tool_inventory/outboundbatch/add/"
LOOKUP = "/inventory/barcode-api/lookup/?serial="
TOOLS = "/api/tools-by-brand/?brand_id="


def agent_entry(serial):
    """Windows 입출력과 웹 요청만 대체해 기존 에이전트가 여는 실제 주소를 얻는다."""
    from django.test import Client

    # 외부 통신 대신 쿠키 없는 요청을 Django에서 처리한다. 에이전트와 브라우저의 세션은 별개다.
    def lookup(request, timeout):
        """로그인 전 응답에 품목·재고 정보가 들어가면 테스트를 실패시킨다."""
        response = Client().get(request.full_url, headers=request.headers)
        if response.status_code != 200 or response.json() != {"success": False, "requires_login": True}:
            raise AssertionError("비로그인 에이전트 응답이 변경되었습니다.")
        return io.BytesIO(response.content)

    # 실제 ini와 Windows 설정을 읽거나 변경하지 않고 웹 주소 분기만 호출한다.
    config = ConfigParser()
    config["SETTINGS"] = {"SERVER_URL": BASE, "BEEP_ON_SCAN": "False"}
    # 설정 파일이 없는 소스 복구본에서도 가상 설정을 쓰고 실제 파일을 만들지 않는다.
    exists = os.path.exists
    with (
        patch("os.path.exists", side_effect=lambda path: str(path).endswith("agent_config.ini") or exists(path)),
        patch.dict(sys.modules, winsound=MagicMock()),
        patch("ctypes.windll", create=True),
        patch("ctypes.WINFUNCTYPE", create=True),
        patch("configparser.ConfigParser", return_value=config),
        patch.object(config, "read"),
        patch("urllib.request.urlopen", side_effect=lookup) as request,
        patch("webbrowser.open") as launch,
    ):
        from scripts import barcode_agent

        with patch.object(barcode_agent, "is_inventory_web_active", return_value=False), patch.object(
            barcode_agent, "_bring_browser_to_front"
        ):
            barcode_agent.open_quick_scan(serial)
        request.assert_called_once()
        launch.assert_called_once_with(BASE + INBOUND + "?serial=" + serial, new=2)
        return launch.call_args.args[0].removeprefix(BASE)


def login_after_scan(client):
    """모델명 스캔 후 직원 로그인 화면을 거쳐 원래 스캔 주소를 복원한다."""
    from django.contrib.auth import get_user_model

    entry = agent_entry("MODEL1")
    login = client.get(entry)
    if login.status_code != 302 or parse_qs(urlsplit(login.url).query).get("next") != [entry]:
        raise AssertionError("로그인 후 돌아갈 스캔 주소가 누락되었습니다.")
    # 테스트 DB에만 일회용 계정을 만들고 실제 로그인 폼의 세션을 사용한다.
    password = secrets.token_urlsafe()
    worker = get_user_model().objects.create_user(username="scanner", is_staff=True, password=password)
    client.get(login.url)
    result = client.post(login.url, {
        "username": worker.username, "password": password, "next": entry,
        "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
    })
    if result.status_code != 302 or result.url != entry:
        raise AssertionError("로그인 후 스캔한 품목으로 돌아오지 못했습니다.")
    return result.url


def fixtures():
    """임시 DB의 두 브랜드와 재고로 실제 Django 화면 및 조회 응답을 준비한다."""
    import django

    # 실행 셸에 운영 DB 주소가 있어도 디스크와 외부 DB에 연결하지 않는다.
    os.environ.update(
        DJANGO_SETTINGS_MODULE="as_project.settings",
        DATABASE_URL="sqlite:///:memory:",
        SECURE_SSL_REDIRECT="False", TRUST_PROXY_HTTPS="False", SECURE_HSTS_SECONDS="0",
        ALLOWED_HOSTS="testserver", CSRF_TRUSTED_ORIGINS="",
        DEBUG="True",
    )
    django.setup()
    from django.apps import apps
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connection
    from django.test import Client
    from master_data.models import Brand, OutsourceCompany, Tool
    from tool_inventory.models import Inventory

    if connection.vendor != "sqlite" or connection.settings_dict["NAME"] != ":memory:":
        raise RuntimeError("메모리 SQLite 전용 검사입니다.")

    # 화면 동작만 검증하므로 현재 모델에서 빈 스키마를 만든다.
    settings.MIGRATION_MODULES = {app.label: None for app in apps.get_app_configs()}
    call_command("migrate", run_syncdb=True, verbosity=0)
    client = Client(enforce_csrf_checks=True)
    supplier = OutsourceCompany.objects.create(name="시험 입고처")
    paths = [
        INBOUND, OUTBOUND + "?serial=A001", "/inventory/jsi18n/",
        "/", "/admin/", AS_INBOUND, "/admin/jsi18n/", "/inventory/", "/inventory/barcode-sheet/",
    ]
    for ident, serials in [(1, ["A001", "A002"]), (2, ["B001"])]:
        brand = Brand.objects.create(pk=ident, name=f"시험 브랜드 {ident}")
        tool = Tool.objects.create(pk=10 * ident, brand=brand, model_name=f"MODEL{ident}")
        paths.extend([TOOLS + str(brand.pk), f"/api/inventory-by-tool/?tool_id={tool.pk}"])
        for serial in serials:
            Inventory.objects.create(tool=tool, supplier=supplier, date=date.today(), serial=serial)
            paths.append(LOOKUP + serial)
    paths.extend(LOOKUP + value for value in ["MODEL1", "NEW1", "NEW2", "NEW3"])
    entry = login_after_scan(client)
    redirect = client.get(entry)
    if redirect.status_code != 302 or redirect.url != INBOUND + "?initial_master=TOOL-1-10":
        raise AssertionError("모델명에 해당하는 입고 품목을 선택하지 못했습니다.")
    paths.append(redirect.url)
    responses = {}
    for path in paths:
        response = client.get(path)
        if response.status_code != 200:
            raise RuntimeError(f"{path} 응답 오류 {response.status_code}")
        responses[path] = dict(body=response.content, content_type=response["Content-Type"])
    return responses, redirect.url


def scan(page, code):
    """스캐너처럼 문자열 뒤에 엔터를 눌러 키 이벤트를 발생시킨다."""
    page.keyboard.type(code)
    page.keyboard.press("Enter")


def dashboards(page, master_url):
    """포털과 두 대시보드에서 업무 연결, 할 일 입력란, 재고 화면 진입을 검사한다."""
    page.goto(BASE + "/")
    # 기존 기기의 어두운 테마 설정과 운영체제 설정 모두 무시한다.
    page.emulate_media(color_scheme="dark")
    page.evaluate("localStorage.setItem('adminTheme', JSON.stringify('dark'))")
    page.reload()
    expect(page.locator("#theme-toggle, html.dark")).to_have_count(0)
    page.locator("#board-toggle").click()
    expect(page.locator("#board-panel.open")).to_be_visible()
    page.locator('.work-landing[href="/admin/"]').click()
    expect(page.locator("html.dark")).to_have_count(0)
    expect(page.locator(".dash-grid-3 .dash-panel")).to_have_count(3)
    # AS 입고는 장비 입고와 스크립트 로딩 순서가 다르다. 한글 입력도 영문으로 복원해야 한다.
    page.goto(BASE + AS_INBOUND)
    serial = page.locator('input[name$="-serial_number"]').first
    serial.focus()
    scan(page, "ㅜㄷㅈ1")
    expect(serial).to_have_value("NEW1, ")
    page.goto(BASE + "/inventory/")
    expect(page.locator("#history-start")).not_to_have_value("")
    expect(page.locator("#todo-panel")).to_have_attribute("data-csrf-token", re.compile(r"^[a-zA-Z0-9]{64}$"))
    # 대시보드의 50ms 입력 간격이 CPU 부하에 영향을 받지 않도록 한 번에 키를 보낸다.
    page.evaluate("""() => {
        for (const key of [...'MODEL1', 'Enter']) {
            window.dispatchEvent(new KeyboardEvent('keydown', {key}));
        }
    }""")
    expect(page).to_have_url(BASE + master_url)
    expect(page.locator("#id_inventories-0-tool")).to_have_value("10")


def barcode_sheet(page):
    """외부 인코더의 입력 계약과 브랜드·검색 조합, 인쇄 시 보이는 항목을 검사한다."""
    # CDN 접속 없이 인코더에 실제 전달된 값과 형식만 기록한다. 인쇄물 인식은 실기기에서 확인한다.
    page.route("https://cdn.jsdelivr.net/npm/jsbarcode@*/dist/JsBarcode.all.min.js", lambda route: route.fulfill(
        content_type="application/javascript",
        body="window.JsBarcode = (svg, code, options) => svg.dataset.printed = options.format + ':' + code;",
    ))
    page.goto(BASE + "/inventory/")
    page.get_by_text("품목 바코드 출력", exact=True).click()
    expect(page.locator("svg[data-printed='CODE128:TOOL-1-10']")).to_be_visible()
    page.locator("#tool-search-input").fill("model2")
    expect(page.locator(".tool-item:visible")).to_have_count(1)
    page.get_by_role("button", name="시험 브랜드 1").click()
    expect(page.locator(".tool-item:visible")).to_have_count(0)
    page.locator("#tool-search-input").clear()
    page.emulate_media(media="print")
    expect(page.locator("#control-panel")).to_be_hidden()
    expect(page.locator(".tool-code:visible")).to_have_text("TOOL-1-10")
    page.emulate_media(media="screen")


def agent_inbound(page, responses, master_url):
    """모델명으로 연 입고 양식에서 느린 응답 뒤에도 시리얼이 날짜에 섞이지 않아야 한다."""
    from django.contrib.staticfiles import finders

    # 조회와 기본 관리자 자동 포커스가 뒤늦게 도착하는 순서를 재현한다.
    # 신규 등록에서 자동 포커스 스크립트를 제거한 경우에는 지연된 품목 조회만 발생한다.
    tools, autofocus = [], []
    page.route(BASE + TOOLS + "1", lambda route: tools.append(route), times=1)
    page.route(BASE + "/static/admin/js/change_form.js", lambda route: autofocus.append(route), times=1)
    with page.expect_request(BASE + TOOLS + "1"):
        page.goto(BASE + master_url, wait_until="domcontentloaded")
    first = page.locator("#id_inventories-0-serial")
    expect(first).to_be_focused()
    expect(first).to_have_value("")
    tools.pop().fulfill(**responses[TOOLS + "1"])
    expect(page.locator("#id_inventories-0-brand")).to_have_value("1")
    expect(page.locator("#id_inventories-0-tool")).to_have_value("10")
    if autofocus:
        autofocus.pop().fulfill(path=finders.find("admin/js/change_form.js"))
    page.wait_for_load_state()
    expect(first).to_be_focused()
    day = page.locator("#id_inbound_date")
    original = day.input_value()
    scan(page, "NEW1")
    expect(first).to_have_value("NEW1, ")
    expect(day).to_have_value(original)


def delayed_scans(page, responses):
    """이전 조회가 늦게 도착해도 마지막 품목과 뒤이어 스캔한 번호·포커스를 보존한다."""
    page.goto(BASE + INBOUND)
    first = page.locator("#id_inventories-0-serial")
    tool = page.locator("#id_inventories-0-tool")
    first.focus()
    held = []

    def delay(code, url):
        """지정한 한 번의 조회만 보류하고 브라우저에서 다음 스캔을 허용한다."""
        page.route(BASE + url, lambda route: held.append(route), times=1)
        with page.expect_request(BASE + url):
            scan(page, code)

    def release(url):
        """보류했던 조회를 완료하고 해당 응답 처리까지 마친 화면을 검사한다."""
        with page.expect_event("requestfinished", predicate=lambda req: req.url == BASE + url):
            held.pop().fulfill(**responses[url])
        page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")

    # 시리얼이 없는 행에서 먼저 찍은 품목의 조회가 늦게 끝나는 경우.
    delay("TOOL-2-20", TOOLS + "2")
    scan(page, "TOOL-1-10")
    expect(tool).to_have_value("10")
    release(TOOLS + "2")
    expect(tool).to_have_value("10")

    # 구분자는 첫 엔터 시점에 입력되어야 한다. 두 번째 번호가 붙거나 사라지면 실패한다.
    delay("NEW1", LOOKUP + "NEW1")
    scan(page, "NEW2")
    release(LOOKUP + "NEW1")
    expect(first).to_have_value("NEW1, NEW2, ")

    # 늦게 확인된 품목명만 제외하고 다음 번호와 다른 행의 포커스는 그대로 둔다.
    delay("MODEL1", LOOKUP + "MODEL1")
    scan(page, "NEW3")
    scan(page, "TOOL-2-20")
    second = page.locator("#id_inventories-1-serial")
    expect(second).to_be_focused()
    release(LOOKUP + "MODEL1")
    expect(first).to_have_value("NEW1, NEW2, NEW3, ")
    expect(second).to_be_focused()

    # 재고 응답보다 다음 번호를 먼저 입력했다면 기존 재고만 제외하고 입고를 계속한다.
    delay("A001", LOOKUP + "A001")
    scan(page, "NEW2")
    expect(page.locator("#barcode-toast")).to_contain_text("다른 행")
    release(LOOKUP + "A001")
    expect(second).to_have_value("")
    expect(page.locator("#barcode-toast")).to_contain_text("입고에서 제외")


def inbound(page, responses):
    """목록 조회가 느려도 시리얼이 정확한 행에만 들어가는지 검사한다."""
    page.goto(BASE + INBOUND)
    first = page.locator("#id_inventories-0-serial")
    second = page.locator("#id_inventories-1-serial")
    first.focus()
    scan(page, "TOOL-1-10")
    expect(page.locator("#id_inventories-0-tool")).to_have_value("10")
    scan(page, "NEW1")
    expect(first).to_have_value("NEW1, ")
    scan(page, "MODEL1")
    expect(page.locator("#barcode-toast")).to_contain_text("품목명 바코드 제외")
    expect(first).to_have_value("NEW1, ")

    # 두 번째 품목 응답을 지연해 새 행이 생긴 직후의 포커스를 검증한다.
    held = []
    page.route(BASE + TOOLS + "2", lambda route: held.append(route), times=1)
    scan(page, "TOOL-2-20")
    expect(second).to_be_focused()
    page.keyboard.type("NEW2")
    expect(second).to_have_value("NEW2")
    held.pop().fulfill(**responses[TOOLS + "2"])
    expect(page.locator("#id_inventories-1-tool")).to_have_value("20")
    page.keyboard.press("Enter")
    expect(second).to_have_value("NEW2, ")
    scan(page, "NEW1")
    expect(page.locator("#barcode-toast")).to_contain_text("다른 행")
    expect(second).to_have_value("NEW2, ")

    # 첫 품목을 다시 찍으면 기존 행에 이어 쓰며 품목 코드가 남지 않아야 한다.
    scan(page, "TOOL-1-10")
    expect(first).to_be_focused()
    scan(page, "NEW3")
    expect(first).to_have_value("NEW1, NEW3, ")
    expect(page.locator("#id_inventories-TOTAL_FORMS")).to_have_value("2")


def outbound(page):
    """재고가 있는 시리얼의 화면 전환, 여러 품목 선택 및 오스캔 방지를 검사한다."""
    dialogs = []

    def unexpected_prompt(dialog):
        """입고에서 출고로 자동 전환할 때 작업 이탈 경고가 스캔을 가로막는지 기록한다."""
        dialogs.append(dialog.type)
        dialog.accept()

    page.on("dialog", unexpected_prompt)
    scan(page, "A001")
    expect(page).to_have_url(BASE + OUTBOUND + "?serial=A001")
    page.remove_listener("dialog", unexpected_prompt)
    assert not dialogs, f"바코드 자동 전환 중 확인창이 열렸습니다. {dialogs}"
    expect(page.locator('[name="tickets-0-inventories"][data-serial="A001"]')).to_be_checked()
    day = page.locator("#id_release_date")
    original = day.input_value()
    expect(day).not_to_be_focused()
    # 출고 화면은 글자 사이가 70ms를 넘으면 새 코드로 간주한다. 테스트 서버의
    # CPU 부하와 관계없이 기기 입력 간격을 재현하고 느린 수동 입력과 구분한다.
    now = datetime.now(timezone.utc)
    page.clock.install(time=now)
    page.clock.pause_at(now + timedelta(seconds=10))

    def scan_outbound(code, interval=10):
        """Chromium 키보드로 각 글자 사이의 시간을 지정해 출고 스캔을 재현한다."""
        for key in code:
            page.clock.run_for(interval)
            page.keyboard.type(key)
        page.keyboard.press("Enter")

    # 70ms를 넘긴 일반 입력은 스캔으로 처리하지 않는다.
    scan_outbound("A002", interval=100)
    expect(page.locator('[name="tickets-0-inventories"][data-serial="A002"]')).not_to_be_checked()
    scan_outbound("B001")
    expect(page.locator('[name="tickets-1-inventories"][data-serial="B001"]')).to_be_checked()
    scan_outbound("A002")
    expect(page.locator('[name="tickets-0-inventories"][data-serial="A002"]')).to_be_checked()
    toast = page.locator("#outbound-barcode-toast")
    for code, message in [
        ("A001", "이미 선택된"),
        ("TOOL-1-10", "품목 바코드입니다"),
        ("MODEL1", "품목명 바코드 제외"),
    ]:
        scan_outbound(code)
        expect(toast).to_contain_text(message)
    expect(page.locator("#id_tickets-TOTAL_FORMS")).to_have_value("2")
    expect(day).to_have_value(original)
    for row, (tool, count) in enumerate([("10", "2"), ("20", "1")]):
        expect(page.locator(f"#id_tickets-{row}-tool")).to_have_value(tool)
        expect(page.locator(f"#id_tickets-{row}-quantity")).to_have_value(count)
        expect(page.locator(f'[name="tickets-{row}-inventories"]:checked')).to_have_count(int(count))


def main():
    """외부 요청을 차단하고 저장소의 실제 양식·스크립트로 스캔 관련 화면을 검사한다."""
    responses, master_url = fixtures()
    from django.contrib.staticfiles import finders

    def serve(route):
        """조회 요청과 로컬 정적 파일만 허용하고 나머지 요청은 차단한다."""
        url = urlsplit(route.request.url)
        if route.request.method != "GET" or url.netloc != "testserver":
            return route.abort()
        if url.path.startswith("/static/"):
            file = finders.find(url.path.removeprefix("/static/"))
            if file:
                return route.fulfill(path=file)
        key = url.path + ("?" + url.query if url.query else "")
        if key in responses:
            return route.fulfill(**responses[key])
        return route.abort()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(offline=True, service_workers="block", color_scheme="light")
        errors = []
        page.on("pageerror", lambda error: errors.append(error))
        page.route("**/*", serve)
        dashboards(page, master_url)
        barcode_sheet(page)
        agent_inbound(page, responses, master_url)
        delayed_scans(page, responses)
        inbound(page, responses)
        outbound(page)
        if errors:
            raise RuntimeError(errors)
        browser.close()
    print("포털·대시보드·품목 인쇄 필터·에이전트 로그인 연계·입출고 연속 스캔 검사 통과")


if __name__ == "__main__":
    main()
