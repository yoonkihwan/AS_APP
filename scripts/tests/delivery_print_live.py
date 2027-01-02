"""임시 DB와 Chromium에서 납품 문서 미리보기부터 월마감 재출력까지 검증한다."""

import re
import shutil
from urllib.parse import urljoin, urlsplit
from zipfile import ZipFile

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import Locator, Page, expect, sync_playwright

from delivery.demo_closing import seed_closing_examples
from delivery.demo_data import seed_examples
from delivery.models import Quote, Statement


def _menu(page: Page, route: str) -> None:
    """상세 화면의 업무 버튼과 구분해 실제 사이드바 링크를 연다."""
    path = reverse(f"delivery:{route}")
    group = "closing" if route == "closing" else "delivery"
    page.wait_for_load_state("domcontentloaded")
    disclosure = page.locator(f'[aria-controls="sub-{group}"]')
    if disclosure.get_attribute("aria-expanded") == "false":
        disclosure.click()
    page.locator(f'#sub-{group} a[href="{path}"]').click()
    expect(page).to_have_url(urljoin(page.url, path))


def _open_pdf(page: Page, link: Locator, path: str) -> None:
    """목록의 인쇄 링크를 누르면 새 창에 지정한 문서의 PDF가 열려야 한다."""
    with page.context.expect_event("response", lambda response: urlsplit(response.url).path == path) as result:
        link.click()
    assert result.value.status == 200
    assert result.value.headers["content-type"] == "application/pdf"
    for tab in page.context.pages:
        if tab != page:
            tab.close()


def _preview_and_issue(page: Page, trigger: Locator, path: str) -> None:
    """브라우저에서 PDF 미리보기에 성공한 뒤 명시적으로 발행을 확정한다."""
    with page.expect_response(lambda response: urlsplit(response.url).path == path) as preview:
        trigger.click()
    assert preview.value.status == 200
    assert preview.value.headers["content-type"] == "application/pdf"
    dialog = page.locator("#sales-preview")
    expect(dialog).to_be_visible()
    frame = dialog.locator("iframe")
    expect(frame).to_have_attribute("src", re.compile("^blob:"))
    # PDF 플러그인이 이미 읽어 간 네트워크 응답 대신 화면이 사용하는 실제 파일을 검증한다.
    assert frame.evaluate("async e => (await (await fetch(e.src)).blob()).slice(0,4).text()") == "%PDF"
    confirm = dialog.get_by_role("button", name="확인 후 발행", exact=True)
    expect(confirm).to_be_enabled()
    with page.expect_navigation(wait_until="domcontentloaded"):
        confirm.click()


def _issued_pdf(page: Page, kind: str) -> str:
    """인쇄와 저장 링크에서 문서 종류와 번호가 같은 원본을 참조하는지 확인한다."""
    pdf = page.get_by_role("link", name=f"{kind} PDF", exact=True)
    expect(pdf).to_be_visible()
    path = pdf.get_attribute("href")
    download = page.get_by_role("link", name=re.compile(f"{kind} 다운로드$"))
    expect(download).to_have_attribute("href", path)
    with page.expect_download() as result:
        download.click()
    assert result.value.suggested_filename == download.get_attribute("download")
    assert result.value.path().read_bytes().startswith(b"%PDF")
    return path


class DeliveryPrintLiveTests(StaticLiveServerTestCase):
    """가상 직원의 납품 권한으로만 보관 문서와 실제 납품한 회차를 대조한다."""

    host = "127.0.0.1"

    def setUp(self):
        """미발행 견적, 부분 입고한 견적, 다른 업체의 납품·AS 완료 예시를 준비한다."""
        user = get_user_model().objects.create_user("print_worker", is_staff=True)
        permission = Permission.objects.get(content_type__app_label="delivery", codename="use_delivery")
        user.user_permissions.add(permission)
        seed_examples(user)
        seed_closing_examples(user)
        self.client.force_login(user)
        self.saved = Quote.objects.get(is_draft=True)
        self.saved.is_draft = False
        self.saved.save(update_fields=["is_draft"])
        self.partial = Quote.objects.filter(orders__isnull=False).distinct().get()

    def _quote(self, page: Page) -> None:
        """견적서를 미리 보고 발행한 뒤 같은 업체의 두 원본을 모아 받는다."""
        _menu(page, "quote_issues")
        row = page.locator(".issue-pending tbody tr").filter(has_text=self.saved.number)
        path = reverse("delivery:quote_preview", args=[self.saved.pk])
        _open_pdf(page, row.get_by_role("link", name="미리보기", exact=True), path)
        row.get_by_role("link", name="견적서 발행", exact=True).click()
        _preview_and_issue(page, page.get_by_role("link", name="견적서 미리보기", exact=True), path)
        pdf_path = _issued_pdf(page, "견적서")
        self.assertEqual(pdf_path, reverse("delivery:quote_pdf", args=[self.saved.pk]))
        _menu(page, "quote_issues")
        expect(row).to_have_count(0)
        issued = page.locator(".issue-issued tbody tr")
        link = issued.filter(has_text=self.saved.number).get_by_role("link", name="PDF 열기", exact=True)
        _open_pdf(page, link, pdf_path)
        for quote in (self.saved, self.partial):
            issued.filter(has_text=quote.number).get_by_role("checkbox").check()
        expect(issued.filter(has_text="예시정밀").get_by_role("checkbox")).to_be_disabled()
        with page.expect_download() as download:
            page.get_by_role("button", name="선택 다운로드").click()
        with ZipFile(download.value.path()) as files:
            self.assertEqual(len(files.namelist()), 2)
            for quote in (self.saved, self.partial):
                original = page.request.get(self.live_server_url + reverse("delivery:quote_pdf", args=[quote.pk]))
                self.assertEqual(files.read(f"{quote.number}.pdf"), original.body())

    def _statement(self, page: Page) -> str:
        """입고된 수량 중 필터 두 개만 요청해 이번 회차 발행과 납품을 분리한다."""
        _menu(page, "statement_issues")
        row = page.locator(".issue-pending tbody tr").filter(has_text=self.partial.number)
        row.get_by_role("link", name="명세서 작성", exact=True).click()
        expect(page.locator("[data-total]")).to_have_text("244,200원")
        page.get_by_label("필터 이번 납품 수량").fill("2")
        page.get_by_label("노즐 이번 납품 수량").fill("0")
        expect(page.locator("[data-total]")).to_have_text("39,600원")
        path = reverse("delivery:statement_preview", args=[self.partial.pk])
        _preview_and_issue(page, page.get_by_role("button", name="거래명세서 미리보기", exact=True), path)
        statement_path = _issued_pdf(page, "거래명세서")
        _menu(page, "statement_issues")
        issued = page.locator(".issue-issued tbody tr").filter(has_text=self.partial.number)
        _open_pdf(page, issued.get_by_role("link", name="PDF 열기", exact=True), statement_path)
        expect(row).to_contain_text("204,600원")
        _menu(page, "closing")
        expect(page.locator(f'.c-table a[href="{statement_path}"]')).to_have_count(0)
        _menu(page, "statement_issues")
        issued.get_by_role("link", name="납품 대기", exact=True).click()
        page.get_by_role("button", name="물품 납품 완료", exact=True).click()
        return statement_path

    def _completed(self, page: Page, statement_path: str) -> None:
        """납품 완료된 회차만 대장에 표시하고 해당 업체 월별 묶음에 같은 원본을 담는다."""
        _menu(page, "closing")
        completed = page.locator(".c-table tbody tr").filter(has_text=self.partial.customer_name)
        expect(completed).to_have_count(1)
        expect(completed).to_contain_text("39,600원")
        quote_path = reverse("delivery:quote_pdf", args=[self.partial.pk])
        for path in (quote_path, statement_path):
            _open_pdf(page, completed.locator(f'a[href="{path}"]'), path)
        completed.get_by_role("link", name=self.partial.customer_name, exact=True).click()
        month = timezone.localdate().isoformat()[:7]
        archive = reverse("delivery:monthly_file", args=[self.partial.customer_id, month, "zip"])
        with page.expect_download() as download:
            page.locator(f'a[href="{archive}"]').click()
        with ZipFile(download.value.path()) as files:
            originals = [
                page.request.get(self.live_server_url + path).body() for path in (quote_path, statement_path)
            ]
            self.assertCountEqual([files.read(name) for name in files.namelist()], originals)

    def test_print_and_close(self):
        """브라우저로 저장한 발행분 외에 미리보기·다운로드로 추가 발행된 문서가 없는지 점검한다."""
        errors = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
            page = browser.new_page(viewport={"width": 1480, "height": 940}, locale="ko-KR")
            page.context.set_default_timeout(7500)
            page.context.add_cookies([{
                "name": settings.SESSION_COOKIE_NAME,
                "value": self.client.cookies[settings.SESSION_COOKIE_NAME].value,
                "url": self.live_server_url,
            }])
            # PDF 뷰어 내부 리소스는 허용하고 새 창의 HTTP 요청도 가상 서버로만 제한한다.
            page.context.route(
                re.compile("^https?://"),
                lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/") else r.abort(),
            )
            page.on("pageerror", lambda error: errors.append(error))
            page.goto(self.live_server_url)
            page.get_by_role("link", name="납품 관리", exact=True).click()
            self._quote(page)
            statement_path = self._statement(page)
            self._completed(page, statement_path)
            browser.close()
        self.assertFalse(errors)
        self.saved.refresh_from_db()
        self.assertEqual(self.saved.issued_on, timezone.localdate())
        self.assertIsNone(self.saved.sent_on)
        statement = Statement.objects.get(quote=self.partial)
        self.assertEqual(reverse("delivery:statement_pdf", args=[statement.pk]), statement_path)
        self.assertEqual((statement.total, statement.delivered_on), (39600, timezone.localdate()))
        self.assertIsNone(statement.sent_on)
