"""임시 Chromium 계정으로 업무 이동, 현황판 필터와 계정별 즐겨찾기를 확인한다."""

import re
import shutil

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import Page, expect, sync_playwright

from as_app.models import WorkspaceFavorite
from delivery.demo_closing import seed_closing_examples
from delivery.demo_data import seed_examples
from delivery.models import PurchaseOrder, Quote, Receipt


class NavigationLiveTests(StaticLiveServerTestCase):
    """저장 전 입력, 화면 전환과 로그인 해제를 같은 브라우저에서 순서대로 검증한다."""

    host = "127.0.0.1"

    def setUp(self):
        """서로 다른 공급사 발주, AS와 납품이 있는 가상 거래만 준비한다."""
        self.user = get_user_model().objects.create_user("nav_staff", is_staff=True)
        self.permission = Permission.objects.get(content_type__app_label="delivery", codename="use_delivery")
        self.user.user_permissions.add(self.permission)
        seed_examples(self.user)
        seed_closing_examples(self.user)
        self.client.force_login(self.user)
        other = get_user_model().objects.create_user("nav_other", is_staff=True)
        other.user_permissions.add(self.permission)
        self.second = Client()
        self.second.force_login(other)
        self.supplier = PurchaseOrder.objects.get(supplier_name="공급사 B")
        # B의 발송을 대기 중으로 두어 C의 입고와 동시에 수정할 수 있는 화면을 만든다.
        Receipt.objects.filter(line__order=self.supplier).update(cancelled_at=timezone.now())
        PurchaseOrder.objects.filter(pk=self.supplier.pk).update(sent_on=None)

    def _check_partial(self, page: Page):
        """느린 글꼴, 조회, 이력 이동과 연속 클릭에서 메뉴와 본문이 일치하는지 확인한다."""
        held = []
        page.route("**/*Material-Symbols-Outlined.woff2", lambda route: held.append(route), times=1)
        page.goto(self.live_server_url + "/", wait_until="domcontentloaded")
        self.assertTrue(held)
        # 글꼴을 받기 전 실제 한글 텍스트 영역의 줄 수와 메뉴 넘침을 확인한다.
        measure = """() => {
            const nav = document.querySelector('.work-scroll');
            const rows = [...nav.querySelectorAll('.work-home,.work-landing,.work-stars summary')];
            return [nav.scrollWidth - nav.clientWidth, Math.max(...rows.map(row => {
                const text = [...row.childNodes].find(node => node.nodeType === 3 && node.textContent.trim());
                const range = document.createRange();
                range.selectNodeContents(text);
                return range.getClientRects().length;
            }))];
        }"""
        before = page.evaluate(measure)
        held[0].continue_()
        page.evaluate("document.fonts.ready")
        self.assertEqual(before, [0, 1])
        self.assertEqual(page.evaluate(measure), before)
        page.evaluate("""() => {
            window.originalMenu = document.getElementById('nav-sidebar');
            window.originalMain = document.getElementById('main');
        }""")
        page.locator('.work-landing[href="/delivery/"]').click()
        expect(page.locator("#main")).to_have_attribute("data-screen", "delivery:status")
        self.assertTrue(page.evaluate("window.originalMain !== document.getElementById('main')"))
        search = page.locator('.d-filters input[name=q]')
        search.fill("test-filter")
        search.press("Enter")
        page.wait_for_function("location.search.includes('q=test-filter')")
        page.go_back()
        expect(search).to_have_value("")
        page.go_forward()
        expect(search).to_have_value("test-filter")
        # 뒤로 가는 중에 이전 양식의 입력·저장이 새 주소로 전송되는 일을 막는다.
        page.locator('.delivery a[href="/delivery/quotes/new/"]').first.click()
        expect(page.locator("#sales-form")).to_be_visible()
        pending = []
        page.route(re.compile(r"/delivery/\?q=test-filter"), lambda route: pending.append(route), times=1)
        page.go_back()
        page.wait_for_function("document.getElementById('main').inert")
        self.assertFalse(page.evaluate("""() => document.querySelector('#sales-form').dispatchEvent(
            new SubmitEvent('submit', {bubbles: true, cancelable: true}))"""))
        pending[0].continue_()
        expect(search).to_have_value("test-filter")
        # 먼저 누른 메뉴의 응답이 나중 선택을 덮지 않아야 한다.
        page.evaluate("""() => {
            document.querySelector('.work-landing[href="/inventory/"]').click();
            document.querySelector('.work-landing[href="/admin/"]').click();
        }""")
        expect(page.locator("#main")).to_have_attribute("data-screen", "admin:index")
        self.assertTrue(page.evaluate("window.originalMenu === document.getElementById('nav-sidebar')"))
        # 다른 세션으로 전환되면 이전 메뉴까지 교체한다.
        self._set_session(page, self.second)
        page.locator(".work-home").click()
        expect(page.locator("#main")).to_have_attribute("data-screen", "portal_view")
        self.assertTrue(page.evaluate("window.originalMenu === undefined"))
        self._set_session(page, self.client)

    def _switch_and_pin(self, page: Page):
        """현황판의 입고 필터가 즐겨찾기에 섞이지 않고 화면 이동 이력도 남기지 않는다."""
        page.goto(self.live_server_url + "/")
        expect(page.locator(".work-head, #theme-toggle")).to_have_count(0)
        page.locator(".work-fold").click()
        expect(page.locator(".work-aside")).not_to_be_visible()
        page.reload()
        expect(page.locator(".work-open")).to_be_visible()
        page.locator(".work-open").click()
        expect(page.locator(".work-aside")).to_be_visible()
        # 이전 버전의 조회 조건과 다른 계정의 입력은 첫 화면 전환 때 지워야 한다.
        page.evaluate("""() => {
            const scope = document.querySelector('[data-workspace]').dataset.workspace;
            sessionStorage.setItem(scope + ':tabs', '과거 조회 조건');
            sessionStorage.setItem('as-work:previous:quote:/delivery/quotes/new/', '이전 계정');
        }""")
        page.locator('[data-work="partial"]').click()
        expect(page.locator('.is-current .work-landing')).to_have_attribute("href", reverse("delivery:status"))
        expect(page.locator('#sub-delivery a[aria-current]')).to_have_attribute("href", reverse("delivery:order_issues"))
        expect(page.locator('.work-nav a[href^="/sysadmin/"]')).to_have_count(0)
        expect(page.locator("select[name=state]")).to_have_value("partial")
        expect(page.locator(".order-issued tbody tr")).to_have_count(1)
        expect(page.locator("[data-work-tabs]")).to_have_count(0)
        pin = page.locator("[data-pin]")
        pin.click()
        expect(pin).to_have_attribute("aria-pressed", "true")
        expect(page.locator("[data-pins] a")).to_have_attribute("href", reverse("delivery:order_issues"))
        expect(page.locator("[data-pins] a")).to_contain_text("발주서 발행")
        page.locator('.work-landing[href="/inventory/"]').click()
        expect(page.locator("#todo-panel")).to_be_visible()
        self.assertFalse(page.evaluate("Object.keys(sessionStorage).some(k => k.startsWith('as-work:'))"))
        page.locator('.work-landing[href="/admin/"]').click()
        expect(page.locator("#main")).to_have_attribute("data-screen", "admin:index")
        # 툴 현황판을 떠나면 바코드에 해당하는 연속 키 입력을 가로채지 않는다.
        self.assertTrue(page.evaluate("""() => {
            for (const key of 'TOOL-1-10') window.dispatchEvent(new KeyboardEvent('keydown', {key}));
            return window.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter', cancelable: true}));
        }"""))
        page.locator("[data-pins] a").click()
        expect(page.locator("select[name=state]")).to_have_value("")
        expect(page.locator("[data-work-tabs]")).to_have_count(0)
        expect(pin).to_have_attribute("aria-pressed", "true")
        page.locator('.work-landing[href="/delivery/closing/"]').click()
        expect(page.locator("#sub-closing")).to_contain_text("계산서 확인 이력")
        expect(page.locator("#sub-closing")).not_to_contain_text("발주서 발행")
        expect(page.locator("#sub-delivery")).not_to_be_visible()
        page.locator('[aria-controls="sub-delivery"]').click()
        expect(page.locator("#sub-delivery")).to_be_visible()
        expect(page).to_have_url(self.live_server_url + reverse("delivery:closing"))
        expect(page.locator("[data-work-tabs]")).to_have_count(0)

    def _set_session(self, page: Page, client: Client):
        """같은 컴퓨터에서 다른 계정으로 로그인했을 때처럼 현재 세션 쿠키만 전환한다."""
        name = settings.SESSION_COOKIE_NAME
        page.context.add_cookies([{"name": name, "value": client.cookies[name].value, "url": self.live_server_url}])

    def _switch_user(self, page: Page):
        """다른 창에서 로그인 계정이 바뀐 후에는 이전 견적이나 즐겨찾기를 복원하지 않는다."""
        page.goto(self.live_server_url + reverse("delivery:new"))
        page.locator("#id_title").fill("이전 직원의 입력")
        page.locator(".work-home").click()
        expect(page.locator(".work-shortcuts")).to_be_visible()
        self.assertTrue(page.evaluate("Object.keys(sessionStorage).some(k => k.includes(':quote:'))"))
        self._set_session(page, self.second)
        page.goto(self.live_server_url + reverse("delivery:new"))
        expect(page.locator("#id_title")).not_to_have_value("이전 직원의 입력")
        expect(page.locator("#quote-draft-notice")).not_to_be_visible()
        expect(page.locator("[data-pins] a")).to_have_count(0)
        self.assertFalse(page.evaluate("Object.keys(sessionStorage).some(k => k.startsWith('as-work:'))"))
        self._set_session(page, self.client)

    def _draft_and_logout(self, page: Page):
        """포털에서도 작성 중인 견적을 보호하고 로그아웃 시 다른 계정에 입력을 남기지 않는다."""
        page.goto(self.live_server_url + reverse("delivery:new"))
        page.locator("#id_title").fill("지우지 않을 작성 중인 견적")
        page.locator(".work-home").click()
        expect(page.locator(".work-shortcuts")).to_contain_text("발주서 발행")
        expect(page.locator("[data-work-tabs]")).to_have_count(0)
        page.once("dialog", lambda dialog: dialog.dismiss())
        page.locator(".logout-btn").click()
        expect(page.locator(".work-shortcuts")).to_be_visible()
        page.locator('.work-landing[href="/delivery/"]').click()
        page.locator('.delivery a[href="/delivery/quotes/new/"]').first.click()
        expect(page.locator("#id_title")).to_have_value("지우지 않을 작성 중인 견적")
        expect(page.locator("#quote-draft-notice")).to_be_visible()
        page.locator(".work-home").click()
        expect(page.locator(".work-shortcuts")).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        self.assertTrue(page.evaluate("document.body.scrollWidth <= innerWidth"))
        expect(page.locator(".work-aside")).not_to_be_visible()
        page.locator(".work-open").click()
        expect(page.locator(".work-aside")).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.locator(".work-open")).to_be_focused()
        page.locator(".work-open").click()
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator(".logout-btn").click()
        expect(page.locator('[name="username"]')).to_be_visible()
        self.assertFalse(page.evaluate("Object.keys(sessionStorage).some(k => k.startsWith('as-work:'))"))

    def _unsaved(self, page: Page):
        """한 발주서의 입고를 입력하고 다른 발주서를 발송할 때 첫 번째 입력을 지키는지 확인한다."""
        path = reverse("delivery:receipts", args=[self.supplier.quote_id])
        page.goto(self.live_server_url + path)
        page.locator('#p-dispatch [name="orders"]').check()
        field = page.get_by_label("공급사 C 필터 이번 입고", exact=True)
        field.fill("1")
        dialogs = []

        def cancel(dialog):
            """다른 양식의 입력을 버리는 결정을 취소한다."""
            dialogs.append(dialog.type)
            dialog.dismiss()

        page.once("dialog", cancel)
        page.get_by_role("button", name="발송 기록 저장").click()
        self.assertEqual(dialogs, ["confirm"])
        expect(field).to_have_value("1")
        # 브라우저가 새 문서로 떠나는 것도 사용자가 취소할 수 있어야 한다.
        page.once("dialog", cancel)
        page.locator('.work-landing[href="/admin/"]').click(no_wait_after=True)
        expect(page.locator('#receiving')).to_be_visible()
        self.assertEqual(dialogs, ["confirm", "beforeunload"])
        expect(field).to_have_value("1")
        page.once("dialog", lambda dialog: dialog.accept())
        page.goto(self.live_server_url + "/admin/")

    def test_work_navigation(self):
        """저장하지 않은 거래가 실제로 만들어지지 않음을 브라우저와 DB에서 대조한다."""
        count = Quote.objects.count()
        errors = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
            context = browser.new_context(viewport={"width": 1366, "height": 840}, locale="ko-KR")
            context.set_default_timeout(7000)
            context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/")
                          else r.abort())
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(error))
            self._set_session(page, self.client)
            self._check_partial(page)
            self._switch_and_pin(page)
            self._unsaved(page)
            self._switch_user(page)
            self._draft_and_logout(page)
            browser.close()
        self.assertFalse(errors)
        self.assertEqual(Quote.objects.count(), count)
        self.assertEqual(WorkspaceFavorite.objects.get(user=self.user).route, "delivery:order_issues")
        self.supplier.refresh_from_db()
        self.assertIsNone(self.supplier.sent_on)
