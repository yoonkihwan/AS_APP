"""임시 DB와 Chromium에서 한 견적의 매입처별 발주·발송·입고를 확인한다."""

import shutil
from io import BytesIO
from urllib.parse import urljoin
from zipfile import ZipFile

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from playwright.sync_api import Locator, Page, expect, sync_playwright

from delivery.demo_data import seed_examples
from delivery.models import PurchaseOrder, Quote, Receipt, Supplier


def _menu(page: Page) -> None:
    """사이드바의 발주서 발행 메뉴에서 조회 조건을 초기화한다."""
    path = reverse("delivery:order_issues")
    link = page.locator(f'#sub-delivery a[href="{path}"]')
    expect(link).to_contain_text("발주서 발행")
    link.click()
    expect(page).to_have_url(urljoin(page.url, path))


def _submit(page: Page, name: str) -> None:
    """같은 경로에서 조회하거나 저장할 때 이전 표를 검사하지 않도록 기다린다."""
    with page.expect_navigation(wait_until="domcontentloaded"):
        page.get_by_role("button", name=name, exact=True).click()
    expect(page.locator(".errorlist, .errornote")).to_have_count(0)


def _issue(page: Page, supplier: str, amount: str) -> str:
    """발행 직후 해당 매입처 발주서 한 건만 열리며 입고를 아직 할 수 없는지 확인한다."""
    expect(page.locator("#p-total")).to_contain_text(amount)
    _submit(page, "발주서 1건 발행")
    row = page.locator("#p-dispatch tbody tr")
    expect(row).to_have_count(1)
    expect(row).to_contain_text(supplier)
    expect(page.locator("#receiving")).to_have_count(0)
    return row.locator("td").first.locator("small").inner_text()


def _print_order(page: Page, row: Locator, number: str) -> str:
    """대장에서 인쇄할 때 선택한 발주번호의 PDF가 새 창에 전달되는지 확인한다."""
    link = row.get_by_role("link", name="PDF 열기", exact=True)
    path = link.get_attribute("href")
    url = urljoin(page.url, path)
    with page.context.expect_event("response", lambda response: response.url == url) as result:
        link.click()
    assert result.value.status == 200
    assert result.value.headers["content-type"] == "application/pdf"
    assert f"{number}.pdf" in result.value.headers["content-disposition"]
    for tab in page.context.pages:
        if tab != page:
            tab.close()
    return path


class OrderIssuesLiveTests(StaticLiveServerTestCase):
    """납품 권한만 있는 직원이 같은 품목을 두 공급사에 나누어 발주한다."""

    host = "127.0.0.1"

    def setUp(self) -> None:
        """주문 확정 견적 외에 이미 입고 이력이 있는 다른 견적도 함께 둔다."""
        user = get_user_model().objects.create_user("orders_worker", is_staff=True)
        permission = Permission.objects.get(content_type__app_label="delivery", codename="use_delivery")
        user.user_permissions.add(permission)
        seed_examples(user)
        self.client.force_login(user)
        self.quote = Quote.objects.get(confirmed_on__isnull=False, orders__isnull=True)
        vendors = Supplier.objects.select_related("company")
        self.vendor_b = vendors.get(company__name="공급사 B")
        self.vendor_c = vendors.get(company__name="공급사 C")
        self.earlier = PurchaseOrder.objects.get(supplier=self.vendor_b)

    def _pending(self, page: Page, supplier: Supplier) -> None:
        """매입처 필터가 기존 발주 목록과 미배정 견적의 발주서 작성에 함께 적용된다."""
        _menu(page)
        page.locator('select[name="supplier"]').select_option(str(supplier.pk))
        _submit(page, "조회")
        issued = page.locator(".order-issued tbody tr")
        expect(issued).to_have_count(1)
        expect(issued).to_contain_text(supplier.company.name)
        row = page.locator(".order-pending tbody tr").filter(has_text=self.quote.number)
        row.get_by_role("link", name="발주서 작성", exact=True).click()

    def _split(self, page: Page) -> tuple[str, str]:
        """필터 10개를 보유분 6개와 B·C 각 2개로 나누고 노즐은 B에만 배정한다."""
        self._pending(page, self.vendor_b)
        quantity = page.get_by_label("필터 발주 수량", exact=True)
        expect(quantity).to_have_value("10")
        expect(page.get_by_label("노즐 발주 수량", exact=True)).to_have_value("2")
        expect(page.locator("#p-allocations td[data-code]")).to_have_text(["BF-010", "BN-020"])
        stock = page.get_by_label("필터 보유분 사용", exact=True)
        stock.fill("6")
        expect(quantity).to_have_value("4")
        quantity.fill("2")
        stock.fill("5")
        expect(quantity).to_have_value("2")
        stock.fill("6")
        first = _issue(page, "공급사 B", "66,000원")

        self._pending(page, self.vendor_c)
        expect(quantity).to_have_value("2")
        expect(page.locator("#p-allocations td[data-code]")).to_have_text(["CF-10"])
        second = _issue(page, "공급사 C", "25,000원")
        self.assertNotEqual(first, second)
        _menu(page)
        page.locator('select[name="state"]').select_option(label="발송 대기")
        _submit(page, "조회")
        rows = page.locator(".order-issued tbody tr")
        expect(rows).to_have_count(2)
        for number in (first, second):
            expect(rows.filter(has_text=number)).to_have_count(1)
        return first, second

    def _lookup(self, page: Page, number: str, state: str) -> Locator:
        """문서번호와 입고 상태로 다시 찾아 해당 발주서의 작업만 선택한다."""
        _menu(page)
        page.locator('input[name="q"]').fill(number)
        page.locator('select[name="state"]').select_option(label=state)
        _submit(page, "조회")
        rows = page.locator(".order-issued tbody tr")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text(number)
        expect(rows).to_contain_text(state)
        return rows

    def _send(self, page: Page, number: str) -> bytes:
        """B 전용 금액 미표시 원본을 내려받은 뒤 실제 발송일을 따로 기록한다."""
        row = self._lookup(page, number, "발송 대기")
        path = _print_order(page, row, number)
        with page.expect_download() as download:
            row.get_by_role("link", name="엑셀 저장", exact=True).click()
        self.assertEqual(download.value.suggested_filename, f"{number}.xlsx")
        content = download.value.path().read_bytes()
        sheet = load_workbook(BytesIO(content), data_only=True).active
        self.assertEqual((sheet["C3"].value, sheet["G3"].value), ("공급사 B 귀중", number))
        for index, code in enumerate(("BF-010", "BN-020"), 9):
            self.assertTrue(sheet[f"C{index}"].value.startswith(code))
            self.assertEqual(sheet[f"D{index}"].value, 2)
            self.assertEqual((sheet[f"F{index}"].value, sheet[f"G{index}"].value), ("—", "—"))
        self.assertEqual(sheet["G11"].value, "—")
        self.assertNotRegex(str(list(sheet.values)), "공급사 C|CF-10|고객사 A")

        row.get_by_role("link", name="발송 확인", exact=True).click()
        expect(page.locator("#p-dispatch tbody tr")).to_have_count(1)
        expect(page.get_by_role("link", name="인쇄 보기", exact=True)).to_have_attribute("href", path)
        expect(page.locator("#receiving")).to_have_count(0)
        expect(page.get_by_label("공급사 B 발송일")).to_have_value(timezone.localdate().isoformat())
        page.locator('#p-dispatch input[name="orders"]').check()
        _submit(page, "발송 기록 저장")
        return content

    def _bundle(self, page: Page, number: str, other: str, content: bytes) -> None:
        """다른 견적의 B 발주서와 묶어도 C의 발주서는 선택하거나 저장할 수 없어야 한다."""
        _menu(page)
        page.get_by_label(f"{number} 선택", exact=True).check()
        expect(page.get_by_label(f"{other} 선택", exact=True)).to_be_disabled()
        page.get_by_label(f"{self.earlier.number} 선택", exact=True).check()
        expect(page.locator("[data-selection]")).to_contain_text("2건 선택 (ZIP)")
        with page.expect_download() as download:
            page.get_by_role("button", name="선택 다운로드", exact=True).click()
        with ZipFile(download.value.path()) as files:
            self.assertCountEqual(files.namelist(), [f"{number}.xlsx", f"{self.earlier.number}.xlsx"])
            self.assertEqual(files.read(f"{number}.xlsx"), content)
            earlier = load_workbook(BytesIO(files.read(f"{self.earlier.number}.xlsx"))).active
            self.assertEqual(earlier["G3"].value, self.earlier.number)

    def _receive(self, page: Page, number: str, other: str) -> None:
        """1차로 필터 1개를 받고 잔량과 노즐을 다음 회차에 모두 입고한다."""
        row = self._lookup(page, number, "입고 대기")
        row.get_by_role("link", name="입고 등록", exact=True).click()
        expect(page.locator("#receiving")).not_to_contain_text("공급사 C")
        quantity = page.get_by_label("공급사 B 필터 이번 입고", exact=True)
        quantity.fill("1")
        expect(page.get_by_label("공급사 B 필터 입고 확인", exact=True)).to_be_checked()
        _submit(page, "입고 내역 저장")

        row = self._lookup(page, number, "부분 입고")
        expect(row.locator(".po-item").filter(has_text="BF-010")).to_contain_text("잔량 1")
        expect(row.locator(".po-item").filter(has_text="BN-020")).to_contain_text("잔량 2")
        row.get_by_role("link", name="입고 등록", exact=True).click()
        page.get_by_label("공급사 B 필터 입고 확인", exact=True).check()
        page.get_by_label("공급사 B 노즐 입고 확인", exact=True).check()
        expect(quantity).to_have_value("1")
        expect(page.get_by_label("공급사 B 노즐 이번 입고", exact=True)).to_have_value("2")
        _submit(page, "입고 내역 저장")

        row = self._lookup(page, number, "입고 완료")
        row.get_by_role("link", name="입고 이력", exact=True).click()
        expect(page.locator("#receiving")).to_have_count(0)
        expect(page.locator("#history + div tbody tr")).to_have_count(3)
        expect(page.locator("#p-dispatch")).not_to_contain_text(other)
        page.get_by_role("link", name="전체 발주·입고 현황", exact=True).click()
        expect(page.locator("#p-dispatch tbody tr")).to_have_count(2)
        expect(self._lookup(page, other, "발송 대기")).to_contain_text("공급사 C")

    def test_order_issues(self) -> None:
        """메뉴에서 발행한 원본·발송일·실제 입고 내역을 저장된 발주서별로 대조한다."""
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
            # 발송 확인은 테스트 DB에만 기록하며 모든 외부 요청을 막는다.
            page.context.route(
                "**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/") else r.abort(),
            )
            page.on("pageerror", lambda error: errors.append(error))
            page.goto(self.live_server_url)
            page.get_by_role("link", name="납품 관리", exact=True).click()
            first, second = self._split(page)
            content = self._send(page, first)
            self._bundle(page, first, second, content)
            self._receive(page, first, second)
            browser.close()
        self.assertFalse(errors)
        self.assertEqual(self.quote.orders.count(), 2)
        sent = self.quote.orders.get(supplier=self.vendor_b)
        self.assertEqual((sent.number, sent.total, sent.sent_on), (first, 66000, timezone.localdate()))
        self.assertEqual(bytes(sent.document_archive.content), content)
        self.assertCountEqual([line.received for line in sent.lines.all()], [2, 2])
        self.assertEqual(Receipt.objects.filter(line__order=sent).count(), 3)
        pending = self.quote.orders.get(supplier=self.vendor_c)
        self.assertEqual((pending.number, pending.total, pending.sent_on), (second, 25000, None))
        self.assertFalse(Receipt.objects.filter(line__order=pending).exists())
