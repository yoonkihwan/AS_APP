"""전용 테스트 DB에서 단가 등록·예약·중지와 견적·발주 연결을 실제 브라우저로 확인한다.

Cloud에서는 저장소 루트에서 다음 두 줄로 실행한다.
    packages=$(venv/bin/python -c 'import site; print(site.getsitepackages()[0])')
    PYTHONPATH="$packages" python3 -B manage.py test scripts.tests.delivery_catalog_live --settings=as_project.isolated_settings
"""

import shutil
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse
from django.utils import timezone
from playwright.sync_api import Page, expect, sync_playwright

from delivery.models import Item, Price, PurchaseOrder, Quote, Supplier


def _open(page: Page, name: str) -> None:
    """목록이나 관리 화면에서 실제 링크를 따라간다."""
    page.get_by_role("link", name=name, exact=True).click()


def _save(page: Page, name: str = "저장") -> None:
    """검토 또는 저장 요청 후 다음 화면의 오류를 먼저 확인한다."""
    with page.expect_navigation(wait_until="domcontentloaded"):
        page.get_by_role("button", name=name, exact=True).click()
    expect(page.locator(".errorlist, .errornote")).to_have_count(0)


def _customer(page: Page, code: int) -> None:
    """매출처 등록 직후의 단가표가 해당 업체를 가리키는지 확인한다."""
    page.locator(f'a[href="{reverse("delivery:companies")}"]').first.click()
    _open(page, "＋ 매출처 등록")
    name = f"시험고객 {code}"
    page.locator("#id_name").fill(name)
    page.locator("#id_estimate_company_name").fill(f"{name} 주식회사")
    page.locator("#id_business_number").fill(f"000-00-{code:05d}")
    page.locator("#id_representative").fill("가상대표")
    page.locator("#id_address").fill("가상시 테스트로")
    _save(page)
    expect(page.locator("select[data-owner] option:checked")).to_contain_text(name)


def _register_prices(page: Page, yesterday: str, tomorrow: str) -> None:
    """공용 품목에 과거와 오늘의 판매단가를 입력하고 내일 사용 중지를 예약한다."""
    _customer(page, 1)
    _open(page, "＋ 품목 추가")
    for name, code in [("필터", "F-10"), ("노즐", "N-20")]:
        _open(page, "＋ 새 품목 등록")
        page.locator("#id_name").fill(name)
        page.locator("#id_code").fill(code.lower())
        page.locator("#id_spec").fill("시험 규격")
        _save(page)
        expect(page.get_by_label(f"{code} 선택")).not_to_be_checked()

    page.locator("#id_effective_on").fill(yesterday)
    page.get_by_label("F-10 단가").fill("18,000")
    expect(page.get_by_label("F-10 선택")).to_be_checked()
    expect(page.locator("[data-count]")).to_contain_text("선택 1개")
    _save(page, "선택 품목 저장")
    expect(page.locator(".d-table tbody")).to_contain_text("18,000원")
    _open(page, "단가 변경")
    page.locator("#id_amount").fill("19,000")
    page.locator("#id_reason").fill("계약 갱신")
    _save(page, "변경 저장")
    expect(page.locator(".d-table tbody")).to_contain_text("19,000원")
    _open(page, "사용 중지")
    page.locator("#id_effective_on").fill(tomorrow)
    page.locator("#id_reason").fill("단종 예정")
    _save(page, "사용 중지")
    expect(page.locator(".d-table tbody")).to_contain_text("중지 예정")
    _open(page, "변경 이력")
    expect(page.locator(".d-table tbody tr")).to_have_count(3)
    expect(page.locator(".d-table tbody")).to_contain_text("계약 갱신")
    _open(page, "단가표로 돌아가기")


def _paste(page: Page, yesterday: str) -> None:
    """기존과 미등록 코드를 제외하고 붙여넣기 재검토 후 선택한 단가만 저장한다."""
    _open(page, "엑셀 붙여넣기")
    text = ("품목코드\t품목명\t단위\t판매단가\nF-10\t필터\tEA\t99,000\n"
            "N-20\t노즐\tEA\t30,000\nX-01\t미등록\tEA\t1")
    page.locator("#id_effective_on").fill(yesterday)
    page.locator("#id_sheet").fill(text)
    _save(page, "입력 내용 검토")
    for code in ("F-10", "X-01"):
        expect(page.get_by_label(f"{code} 선택")).to_be_disabled()
    expect(page.get_by_label("N-20 선택")).to_be_checked()
    page.locator("#id_sheet").fill(text.replace("30,000", "31,000"))
    expect(page.locator("[data-preview]")).to_be_hidden()
    expect(page.get_by_role("button", name="선택 품목 저장")).to_be_disabled()
    _save(page, "입력 내용 검토")
    _save(page, "선택 품목 저장")
    expect(page.locator(".d-table tbody")).to_contain_text("31,000원")
    expect(page.locator(".d-table tbody")).not_to_contain_text("99,000원")


def _other_prices(page: Page) -> None:
    """같은 필터를 두 번째 매출처와 매입처에 서로 다른 단가로 등록한다."""
    _customer(page, 2)
    _open(page, "＋ 품목 추가")
    page.get_by_label("F-10 단가").fill("21,000")
    _save(page, "선택 품목 저장")
    page.locator(f'a[href="{reverse("delivery:companies")}"]').first.click()
    _open(page, "매입처")
    _open(page, "＋ 매입처 등록")
    page.locator("#id_new_name").fill("시험공급")
    page.locator("#id_contact").fill("시험담당")
    page.locator("#id_email").fill("test@example.com")
    _save(page)
    _open(page, "＋ 품목 추가")
    page.get_by_label("F-10 공급사 품번").fill("BF-010")
    page.get_by_label("F-10 단가").fill("12,000")
    _save(page, "선택 품목 저장")
    expect(page.locator(".d-table tbody")).to_contain_text("12,000원")
    expect(page.locator(".d-table tbody")).to_contain_text("BF-010")
    # 업체 선택을 해제한 뒤 직전 공급사 가격과 수정 링크가 남아 있으면 안 된다.
    page.locator("select[data-owner]").select_option(value="")
    expect(page.locator(".d-empty")).to_contain_text("매입처를 선택해")
    expect(page.locator(".d-table")).to_have_count(0)


def _quote(page: Page, dates: tuple[str, str, str]) -> None:
    """견적일을 바꾸면 수량이 복원되고 매출처를 바꾸면 이전 선택과 단가가 지워져야 한다."""
    yesterday, today, tomorrow = dates
    page.locator(f'a[href="{reverse("delivery:quotes")}"]').first.click()
    page.locator(f'a.d-btn.primary[href="{reverse("delivery:new")}"]').click()
    owner = page.locator("#id_customer")
    day = page.locator("#id_quoted_on")
    total = page.locator("[data-total]")
    filters = page.get_by_label("필터 수량", exact=True)
    nozzle = page.get_by_label("노즐 수량", exact=True)
    owner.select_option(label="시험고객 1")
    filters.fill("2")
    nozzle.fill("1")
    expect(total).to_have_text("75,900원")
    day.fill(yesterday)
    expect(total).to_have_text("73,700원")
    expect(filters).to_have_value("2")
    day.fill(tomorrow)
    expect(total).to_have_text("34,100원")
    expect(filters).to_have_count(0)
    expect(page.locator("#sales-items")).to_contain_text("1개 품목이 제외")
    day.fill(today)
    expect(total).to_have_text("75,900원")
    expect(filters).to_have_value("2")
    expect(nozzle).to_have_value("1")
    owner.select_option(label="시험고객 2")
    expect(page.locator("#sales-items")).to_contain_text("21,000원")
    expect(total).to_have_text("0원")
    expect(filters).to_have_value("")
    expect(nozzle).to_have_count(0)
    filters.fill("3")
    expect(total).to_have_text("69,300원")
    owner.select_option(label="시험고객 1")
    expect(page.locator("#sales-items")).to_contain_text("19,000원")
    expect(filters).to_have_value("")
    expect(page.locator("#sales-items")).not_to_contain_text("12,000원")
    filters.fill("2")
    _save(page, "견적 저장")
    _save(page, "견적서 발행")
    _save(page, "견적서 발송 확인")
    _save(page, "고객 주문 확정")
    _open(page, "보유분 입력 · 발주서 작성")
    page.get_by_label("필터 매입처", exact=True).select_option(index=1)
    page.get_by_label("필터 발주 수량", exact=True).fill("2")
    expect(page.locator("#p-allocations td[data-code]")).to_have_text("BF-010")
    expect(page.locator("#p-total")).to_contain_text("24,000원")
    _save(page, "발주서 1건 발행")


class DeliveryCatalogLiveTests(StaticLiveServerTestCase):
    """매출처·품목·매입처와 견적·발주 간의 연결을 테스트 DB에서만 검증한다."""

    host = "127.0.0.1"

    def test_catalog_to_quote_and_order(self):
        """권한 있는 직원이 직접 입력한 단가가 올바른 문서의 같은 품목으로 이어지는지 대조한다."""
        user = get_user_model().objects.create_user("catalog_worker", is_staff=True)
        user.user_permissions.add(Permission.objects.get(content_type__app_label="delivery", codename="use_delivery"))
        self.client.force_login(user)
        today = timezone.localdate()
        dates = tuple((today + timedelta(days=n)).isoformat() for n in (-1, 0, 1))
        errors = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=shutil.which("chromium"))
            page = browser.new_page(viewport={"width": 1480, "height": 940}, locale="ko-KR")
            page.set_default_timeout(6000)
            # 실제 거래처와 외부 서비스에 접속하지 않고 임시 서버에서만 인증 쿠키를 전달한다.
            page.context.add_cookies([{
                "name": settings.SESSION_COOKIE_NAME,
                "value": self.client.cookies[settings.SESSION_COOKIE_NAME].value,
                "url": self.live_server_url,
            }])
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(self.live_server_url + "/") else r.abort())
            page.on("pageerror", lambda error: errors.append(error))
            page.goto(self.live_server_url)
            _open(page, "납품 관리")
            _register_prices(page, dates[0], dates[2])
            _paste(page, dates[0])
            _other_prices(page)
            _quote(page, dates)
            browser.close()

        self.assertFalse(errors)
        self.assertEqual(Item.objects.count(), 2)
        self.assertEqual(Price.objects.filter(customer__name="시험고객 1").count(), 4)
        self.assertFalse(Supplier.objects.get().show_price)
        quote = Quote.objects.get()
        self.assertEqual((quote.customer.name, quote.total), ("시험고객 1", 41800))
        order = PurchaseOrder.objects.get()
        self.assertEqual((order.quote, order.supplier_name, order.total), (quote, "시험공급", 24000))
        line = order.lines.get()
        self.assertEqual((line.supplier_code, line.quote_line.price, line.price), ("BF-010", 19000, 12000))
