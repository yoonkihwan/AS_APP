"""임시 서버의 실제 포털에서 납품·AS 통합 확인과 해제를 검사한다."""

import shutil

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from playwright.sync_api import expect, sync_playwright

from delivery.billing_models import InvoiceBatch
from delivery.demo_closing import seed_closing_examples
from delivery.demo_data import seed_examples


class ClosingBrowserTests(StaticLiveServerTestCase):
    """검토본과 같은 권한으로 유상 두 건과 무상 한 건을 구분한다."""

    host = "127.0.0.1"

    def test_combined_invoice_and_reversal(self):
        """월마감 출력, 같은 업체 전체 선택, 확인, 사유 입력 후 해제까지 연결한다."""
        user = get_user_model().objects.create_user("closing_worker", is_staff=True)
        user.user_permissions.add(Permission.objects.get(content_type__app_label="delivery", codename="use_delivery"))
        seed_examples(user)
        seed_closing_examples(user)
        self.client.force_login(user)
        errors = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
            page = browser.new_page(viewport={"width": 1480, "height": 940}, locale="ko-KR")
            page.set_default_timeout(6500)
            page.context.add_cookies([{
                "name": settings.SESSION_COOKIE_NAME,
                "value": self.client.cookies[settings.SESSION_COOKIE_NAME].value,
                "url": self.live_server_url,
            }])
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/") else r.abort())
            page.on("pageerror", lambda error: errors.append(error))
            page.goto(self.live_server_url)
            page.get_by_role("link", name="완료 대장 · 월마감", exact=True).click()
            page.locator("tbody a").filter(has_text="예시정밀").first.click()
            expect(page.locator(".c-table tbody tr")).to_have_count(3)
            for ext, signature in (("pdf", b"%PDF"), ("xlsx", b"PK")):
                path = page.locator(f'a[href$=".{ext}"]').first.get_attribute("href")
                response = page.request.get(self.live_server_url + path)
                self.assertEqual(response.status, 200)
                self.assertTrue(response.body().startswith(signature))
            page.locator("#billing-all").check()
            expect(page.locator('[name="row"]:checked')).to_have_count(2)
            expect(page.locator("#bill-total")).to_contain_text("122,100원")
            page.locator('[name="reference"]').fill("DEMO-01")
            page.get_by_role("button", name="발행 확인 기록").click()
            expect(page.locator(".d-summary")).to_contain_text("122,100원")
            page.locator("#sub-closing").get_by_role("link", name="계산서 확인 이력", exact=True).click()
            page.locator("tbody a").first.click()
            page.get_by_text("잘못 기록한 발행 확인 해제", exact=True).click()
            page.locator('[name="reason"]').fill("예시 해제")
            page.get_by_role("button", name="확인 해제", exact=True).click()
            expect(page.locator(".d-note")).to_contain_text("확인 해제")
            page.set_viewport_size({"width": 390, "height": 844})
            page.get_by_role("link", name="← 해당 업체 완료 대장").click()
            expect(page.locator('[name="row"]')).to_have_count(2)
            self.assertTrue(page.evaluate("document.body.scrollWidth <= window.innerWidth"))
            browser.close()
        self.assertFalse(errors)
        batch = InvoiceBatch.objects.get()
        self.assertEqual(batch.cancel_reason, "예시 해제")
        self.assertEqual(batch.entries.filter(active=False).count(), 2)
