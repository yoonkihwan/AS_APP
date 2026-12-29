"""임시 Django 서버와 실제 브라우저에서 연속 입고·부분 출고 후 선택 취소까지 검증한다."""

import shutil

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from playwright.sync_api import expect, sync_playwright

from master_data.models import Brand, Company, OutsourceCompany, Tool
from scripts.tests.inventory_browser import INBOUND, OUTBOUND, scan
from tool_inventory.models import Inventory, InventoryBatch, OutboundTicket


def fill_header(page, date_field, party_field, party):
    """거래처 자동완성에서 항목을 선택한 상태로 입고·출고 양식을 준비한다."""
    day = page.locator("#id_" + date_field)
    if not day.input_value():
        day.fill("2026-04-02")
    page.locator("#id_" + party_field).evaluate(
        """(element, values) => {
            element.add(new Option(values[0], values[1], true, true));
            element.dispatchEvent(new Event("change", {bubbles: true}));
        }""",
        [party.name, str(party.pk)],
    )


def save_batch(page):
    """저장 버튼으로 실제 인라인 양식을 제출하고 오류 없이 목록 또는 새 양식으로 이동한다."""
    with page.expect_navigation(wait_until="domcontentloaded"):
        page.locator('[name="_save"]').first.click()
    expect(page.locator(".errorlist, .errornote")).to_have_count(0)


class InventoryLiveTests(StaticLiveServerTestCase):
    """Django 테스트 DB에서 스캐너 키 입력이 실물 재고와 출고 연결로 저장되는지 확인한다."""

    host = "127.0.0.1"

    def test_inbound_outbound_and_cancel(self):
        """두 품목 세 대를 입고하고 두 대를 출고한 뒤 첫 장비만 취소한다."""
        self.client.force_login(get_user_model().objects.create_user("scan_worker", is_staff=True))
        supplier = OutsourceCompany.objects.create(name="시험 입고처")
        customer = Company.objects.create(name="시험 매출처")
        tools = [Tool.objects.create(brand=Brand.objects.create(name=f"B{i}"), model_name=f"M{i}") for i in (1, 2)]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
            page = browser.new_page()
            # 테스트 계정의 세션만 전달하고 외부 서버와의 통신을 차단한다.
            page.context.add_cookies([{
                "name": settings.SESSION_COOKIE_NAME,
                "value": self.client.cookies[settings.SESSION_COOKIE_NAME].value,
                "url": self.live_server_url,
            }])
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/") else r.abort())
            errors = []
            page.on("pageerror", lambda error: errors.append(error))

            page.goto(self.live_server_url + INBOUND)
            fill_header(page, "inbound_date", "supplier", supplier)
            page.locator("#id_inventories-0-serial").focus()
            for idx, (tool, serials) in enumerate(zip(tools, [["QA11", "QA12"], ["QA21"]])):
                scan(page, f"TOOL-{tool.brand_id}-{tool.pk}")
                expect(page.locator(f"#id_inventories-{idx}-tool")).to_have_value(str(tool.pk))
                for serial in serials:
                    scan(page, serial)
                expect(page.locator(f"#id_inventories-{idx}-serial")).to_have_value(", ".join(serials) + ", ")
            save_batch(page)

            # 에이전트가 방금 입고된 번호를 넘기면 첫 장비가 선택된 출고 화면이 열린다.
            page.goto(self.live_server_url + INBOUND + "?serial=QA11")
            expect(page).to_have_url(self.live_server_url + OUTBOUND + "?serial=QA11")
            expect(page.locator('[data-serial="QA11"]')).to_be_checked()
            scan(page, "QA21")
            expect(page.locator('[data-serial="QA21"]')).to_be_checked()
            fill_header(page, "release_date", "release_company", customer)
            save_batch(page)
            browser.close()
            self.assertFalse(errors)

        self.assertEqual(InventoryBatch.objects.get().inventories.count(), 3)
        self.assertEqual(OutboundTicket.objects.count(), 2)
        self.assertEqual(Inventory.objects.get(status="재고").serial, "QA12")
        released = Inventory.objects.filter(status="출고", release_company=customer)
        self.assertCountEqual(released.values_list("serial", flat=True), ["QA11", "QA21"])

        # 통합 이력에서 한 건만 취소해 두 번째 장비의 출고가 유지되는지 확인한다.
        response = self.client.post(
            reverse("tool_admin:tool_inventory_inventory_changelist"),
            {"action": "cancel_outbound", "_selected_action": released.get(serial="QA11").pk, "index": 0},
        )
        self.assertEqual(response.status_code, 302)
        self.assertCountEqual(Inventory.objects.filter(status="재고").values_list("serial", flat=True), ["QA11", "QA12"])
        self.assertEqual(Inventory.objects.get(status="출고").serial, "QA21")
