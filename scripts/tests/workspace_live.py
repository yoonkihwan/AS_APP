"""실제 Chromium에서 업무 전환 후 같은 납품 견적으로 복귀하는 동작을 검증한다."""

import shutil
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import Page, expect, sync_playwright

from delivery.demo_data import seed_examples
from delivery.models import Price, Quote


class QuoteWorkspaceLiveTests(StaticLiveServerTestCase):
    """계정과 초기 데이터를 임시 DB에 만들고 실제 거래를 보내지 않는다."""

    host = "127.0.0.1"

    def setUp(self):
        """한 매출처에서 판매 단가와 입력 중인 원견적을 함께 준비한다."""
        user = get_user_model().objects.create_user("workspace_worker", is_staff=True)
        user.user_permissions.add(Permission.objects.get(content_type__app_label="delivery", codename="use_delivery"))
        seed_examples(user)
        self.client.force_login(user)
        self.saved = Quote.objects.get(is_draft=True)
        self.rates = dict(Price.objects.filter(customer=self.saved.customer).values_list("item__code", "pk"))
        self.new_url = self.live_server_url + reverse("delivery:new")
        self.edit_url = self.live_server_url + reverse("delivery:edit", args=[self.saved.pk])
        self.on = (timezone.localdate() - timedelta(days=2)).isoformat()

    def _switch(self, page: Page):
        """작성 화면의 상단 메뉴에서 AS로 이동한다."""
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.locator('[data-workspace] a[href="/admin/"]').first.click()
        expect(page).to_have_url(self.live_server_url + "/admin/")
        expect(page.locator("[data-work-tabs]")).to_have_count(0)

    def _back(self, page: Page, *, edit: bool = False):
        """납품 관리 메뉴에서 새 견적이나 같은 번호의 견적을 다시 연다."""
        page.locator('.work-nav a[href="/delivery/"]').click()
        if edit:
            page.locator('#nav-sidebar a[href="/delivery/quotes/"]').first.click()
            path = reverse("delivery:detail", args=[self.saved.pk])
            page.locator(f'.delivery a.d-btn[href="{path}"]').click()
        else:
            page.locator('.delivery a[href="/delivery/quotes/new/"]').first.click()
        expect(page.locator("#quote-draft-notice")).to_be_visible()

    def _prepare(self, page: Page) -> None:
        """날짜·매출처·품목과 수량을 지정한다. 값은 별도로 저장하지 않는다."""
        page.goto(self.new_url)
        page.locator("#id_quoted_on").fill(self.on)
        page.locator("#id_customer").select_option(str(self.saved.customer_id))
        page.locator("#id_due_on").fill(timezone.localdate().isoformat())
        page.locator("#id_department").fill("검토팀")
        page.locator("#id_title").fill("현장 납품 견적")
        page.locator("#id_memo").fill("특이사항 <확인> & 재검토")
        page.get_by_label("필터 수량").fill("3")
        page.get_by_label("노즐 수량").fill("1")
        expect(page.locator("[data-total]")).to_have_text("92,400원")
        self._switch(page)

    def _restore_and_save(self, page: Page) -> None:
        """서버에 기록한 뒤 새 작성 화면을 다시 열어 이전 입력이 반복되지 않는지 확인한다."""
        self._prepare(page)
        state = page.evaluate("""() => {
            const key = document.querySelector('[data-workspace]').dataset.workspace + ':quote:/delivery/quotes/new/';
            return sessionStorage.getItem(key);
        }""")
        self.assertIn("현장 납품 견적", state)
        self.assertNotRegex(state, "submission|csrf|18000|30000|92400")
        self._back(page)
        expect(page).to_have_url(self.new_url)
        expect(page.locator("#id_department")).to_have_value("검토팀")
        expect(page.locator("#id_customer")).to_have_value(str(self.saved.customer_id))
        expect(page.locator("#id_quoted_on")).to_have_value(self.on)
        expect(page.locator("#id_due_on")).to_have_value(timezone.localdate().isoformat())
        expect(page.locator("#id_memo")).to_have_value("특이사항 <확인> & 재검토")
        expect(page.get_by_label("필터 수량")).to_have_value("3")
        expect(page.get_by_label("노즐 수량")).to_have_value("1")
        expect(page.locator("[data-total]")).to_have_text("92,400원")
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.get_by_role("button", name="임시 저장", exact=True).click()
        expect(page).to_have_url(self.live_server_url + reverse("delivery:quotes"))
        page.goto(self.new_url)
        expect(page.locator("#id_customer")).to_have_value("")
        expect(page.locator("#quote-draft-notice")).not_to_be_visible()

    def _changed_prices(self, page: Page, other: Page) -> None:
        """다른 창에서 단가 변경과 사용 중지가 일어나면 복귀 시 최신 금액과 누락을 알린다."""
        self._prepare(page)
        for item, action in [("F-10", "price_edit"), ("N-20", "price_stop")]:
            other.goto(self.live_server_url + reverse("delivery:" + action, args=[self.rates[item]]))
            other.locator("#id_effective_on").fill(self.on)
            other.locator("#id_reason").fill("검토용 단가 수정")
            if action == "price_edit":
                other.locator("#id_amount").fill("19000")
            with other.expect_navigation(wait_until="domcontentloaded"):
                other.locator(".d-actions button").click()
            expect(other.locator(".errorlist")).to_have_count(0)
        self._back(page)
        notice = page.locator("#quote-draft-notice")
        expect(notice).to_contain_text("단가 이력이 바뀐 1개")
        expect(notice).to_contain_text("단가가 없는 품목")
        expect(page.get_by_label("노즐 수량")).to_have_count(0)
        expect(page.locator("[data-total]")).to_have_text("62,700원")
        # 누락된 단가를 확인하러 한 번 더 다녀와도 이전 수량과 경고를 확인할 수 있다.
        self._switch(page)
        self._back(page)
        expect(notice).to_contain_text("단가가 없는 품목")
        notice.locator("summary").click()
        expect(notice).to_contain_text("수량 1")
        # 복원을 유지할 수도 있고 이 견적의 입력만 지우고 새로 작성할 수도 있다.
        discard = page.get_by_role("button", name="새로 작성", exact=True)
        page.once("dialog", lambda dialog: dialog.dismiss())
        discard.click()
        expect(page.get_by_label("필터 수량")).to_have_value("3")
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_navigation(wait_until="domcontentloaded"):
            discard.click()
        expect(page.locator("#id_customer")).to_have_value("")
        expect(notice).not_to_be_visible()
        self.assertFalse(page.evaluate("Object.keys(sessionStorage).some(k => k.startsWith('as-work:'))"))

    def _concurrent_edit(self, page: Page, other: Page) -> None:
        """수정 도중 다른 화면이 먼저 저장하면 현재 견적과 보관했던 입력을 구별한다."""
        page.goto(self.edit_url)
        page.locator("#id_title").fill("이전 작업 <span>입력</span>")
        self._switch(page)
        other.goto(self.edit_url)
        other.locator("#id_title").fill("다른 화면이 저장한 제목")
        with other.expect_navigation(wait_until="domcontentloaded"):
            other.get_by_role("button", name="임시 저장", exact=True).click()
        expect(other).to_have_url(self.live_server_url + reverse("delivery:quotes"))
        self._back(page, edit=True)
        expect(page.locator("#id_title")).to_have_value("다른 화면이 저장한 제목")
        notice = page.locator("#quote-draft-notice")
        expect(notice).to_contain_text("다른 화면에서 견적이 변경")
        notice.locator("summary").click()
        expect(notice).to_contain_text("이전 작업 <span>입력</span>")
        expect(notice.locator("span")).to_have_count(0)
        # 되돌리기는 새로 저장된 서버 원본을 보존해야 한다.
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_navigation(wait_until="domcontentloaded"):
            page.get_by_role("button", name="저장된 견적으로 되돌리기", exact=True).click()
        expect(page.locator("#id_title")).to_have_value("다른 화면이 저장한 제목")
        expect(notice).not_to_be_visible()

    def test_quote_handoff(self):
        """같은 브라우저의 독립된 두 페이지로 미저장 전환, 충돌과 금액 변화를 확인한다."""
        errors = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
            context = browser.new_context(viewport={"width": 1366, "height": 850}, locale="ko-KR")
            context.set_default_timeout(7500)
            context.add_cookies([{
                "name": settings.SESSION_COOKIE_NAME,
                "value": self.client.cookies[settings.SESSION_COOKIE_NAME].value,
                "url": self.live_server_url,
            }])
            context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/")
                          else r.abort())
            page, other = context.new_page(), context.new_page()
            for tab in (page, other):
                tab.on("pageerror", lambda error: errors.append(error))
            self._restore_and_save(page)
            self._concurrent_edit(page, other)
            self._changed_prices(page, other)
            browser.close()
        self.assertFalse(errors)
        self.assertEqual(Quote.objects.count(), 4)
        self.assertEqual(Quote.objects.get(title="현장 납품 견적").total, 92400)
        self.saved.refresh_from_db()
        self.assertEqual(self.saved.title, "다른 화면이 저장한 제목")
