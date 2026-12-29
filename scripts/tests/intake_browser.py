"""업무 자료 집계 페이지가 파일을 열거나 외부로 보내지 않고 요약만 저장하는지 확인한다."""

import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

TEST_PAGE = "https://testserver/folder_summary.html"
SOURCE = Path(__file__).resolve().parents[1] / "intake" / "folder_summary.html"


def make_files(root: Path) -> None:
    """거래처명·식별번호가 섞인 가상 폴더와 열면 안 되는 임시 파일을 만든다."""
    for name in (
        "견적서/가상회사_314159_양식.XLSX",
        "거래 명세표/임원비밀_314159.xls",
        "거래 명세표/거래명세표_314159.PDF",
        "견적서/임원비밀_314159_견적.xlsm",
        "견적서/~$임시_314159.xls",
        "견적서/비밀_314159_견적.zip",
        "자료/중요_314159.xlsb",
        "거래명세서/빈파일.xlsx",
        "견적서/가격표 및 발주서.xlsx",
        "자료/사내_314159_파일.lnk",
    ):
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b"" if "빈파일" in name else b"secret-content-314159")
        os.utime(path, (1535443200, 1535443200))


def snapshot(folder: Path) -> dict:
    """처리 전후의 가상 원본 경로와 내용 및 수정일을 비교한다."""
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.rglob("*") if p.is_file()}


def folder_check(page, folder: Path) -> None:
    """브라우저 폴더 선택, 후보 목록, 공유 파일, 결과 삭제를 처음부터 끝까지 검사한다."""
    before = snapshot(folder)
    with page.expect_file_chooser() as event:
        page.locator("#pick").click()
    event.value.set_files(str(folder))
    expect(page.locator("#save")).to_be_visible()
    expect(page.locator("#total")).to_have_text("9개")
    expect(page.locator("#books")).to_have_text("6개")
    page.locator("#local summary").click()
    expect(page.locator("#candidates")).to_contain_text("가상회사_314159")
    with page.expect_download() as event:
        page.locator("#save").click()
    file = event.value
    assert file.suggested_filename == "ERP_summary.txt"
    text = file.path().read_text(encoding="utf-8-sig")
    assert text == page.locator("#contents").text_content().replace("\r\n", "\n")
    assert not any(term in text for term in ("사내", "임원비밀", "가상회사", "314159", "secret", str(folder)))
    for line in (
        "견적서 / 2 / 2 / 0", "거래명세서 / 3 / 2 / 1", "여러 종류 / 1 / 1 / 0",
        "2018 / 6 / 1", "빈 파일 수 1", "임시·시스템 파일 제외 수 1", "엑셀 매크로 지원 1",
    ):
        assert line in text, line
    assert before == snapshot(folder)
    page.locator("#reset").click()
    assert "314159" not in page.locator("body").text_content()
    assert page.evaluate("sharedText === '' && !document.getElementById('folder').files.length")


def large_check(page) -> None:
    """메타데이터 10만 건과 10GiB 이상 합계, 중단 후 이전 결과가 사라지는지 검사한다."""
    page.evaluate("""async () => {
        const item = {name:'견적서.xlsx', size:131072, lastModified:1535443200000};
        await summarize(Array(100000).fill(item));
    }""")
    expect(page.locator("#books")).to_have_text("100,000개")
    expect(page.locator("#volume")).to_have_text("12.21 GiB")
    page.evaluate("""async () => {
        const run = summarize(Array(5000).fill({name:'거래명세서.xls', size:5000, lastModified:1535443200000}));
        clearResult();
        await run;
    }""")
    expect(page.locator("#result")).to_be_hidden()
    assert page.evaluate("!sharedText")


def main() -> None:
    """외부 네트워크와 파일 본문 읽기를 막은 Chromium에서 일반 화면과 좁은 화면을 확인한다."""
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        folder = Path(temp) / "가상회사_314159"
        make_files(folder)
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(offline=True, accept_downloads=True)
        errors, requests = [], []
        page.on("pageerror", lambda err: errors.append(err))
        page.on("request", lambda request: requests.append(request.url))
        page.add_init_script("""(() => {
            for (const fn of ['text','arrayBuffer','stream','slice','bytes']) {
                File.prototype[fn] = () => {throw Error("파일 본문 접근")};
            }
            window.FileReader = class { constructor() {throw Error("파일 읽기")} };
        })()""")
        # 관리형 브라우저의 file URL 정책에 기대지 않고 테스트 응답으로 원본 HTML을 제공한다.
        page.route(TEST_PAGE, lambda route: route.fulfill(path=SOURCE, content_type="text/html; charset=utf-8"))
        page.goto(TEST_PAGE)
        page.locator("#sample").click()
        expect(page.locator("#heading")).to_contain_text("가상 자료")
        expect(page.locator("#save")).to_be_hidden()
        for width in (390, 1280):
            page.set_viewport_size({"width": width, "height": 850})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        folder_check(page, folder)
        large_check(page)
        assert not errors, errors
        assert all(url == TEST_PAGE or url.startswith("blob:") for url in requests)
        browser.close()
    print("폴더 선택, 원본 보존, 요약 비식별 검사, 오프라인 검사, 10만 건 집계와 취소 통과")


if __name__ == "__main__":
    main()
