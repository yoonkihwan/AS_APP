"""고객별 월마감 PDF와 엑셀에서 한 장에 묶어 발행한 납품·AS 내역을 대조한다."""

from dataclasses import replace
from datetime import date
from io import BytesIO
from shutil import which
from subprocess import run
from unittest import skipUnless
from zipfile import ZipFile

from django.test import SimpleTestCase
from openpyxl import load_workbook

from .closing_documents import month_excel, month_pdf
from .completed import CompletedRow


class ClosingDocumentTests(SimpleTestCase):
    """데이터를 다시 조회하지 않고 완료 대장에서 받은 거래만 출력한다."""

    def setUp(self):
        """납품 두 회차와 유상·무상 출고 두 건을 준비한다."""
        self.month = date(2024, 2, 1)
        self.customer = "가상 고객사 주식회사"
        delivery = CompletedRow(
            kind="delivery", pk=1, customer_id=5, customer_name=self.customer,
            business_number="내부확인전용", day=date(2024, 2, 23), number="S-240223-0001",
            description="필터 F-10 9 EA · 노즐 N-20 2 EA", manager="생산기술팀",
            supply=222000, vat=22200, invoiced=True, invoice_day=date(2024, 3, 4),
            batch_id=5, version=1,
        )
        repair = replace(
            delivery, kind="as", number="AS-00001", description="모터 점검\n베어링 교체",
            day=date(2024, 2, 24), manager="설비보전팀", supply=90000, vat=9000,
        )
        self.rows = [
            delivery, repair,
            replace(delivery, pk=2, number="S-240226-0002", day=date(2024, 2, 26), description="필터 F-10 1 EA",
                    supply=18000, vat=1800, invoiced=False, invoice_day=None, batch_id=None),
            replace(repair, pk=3, number="AS-00003", day=date(2024, 2, 29), description="무상 점검",
                    supply=0, vat=0, invoiced=False, invoice_day=None, batch_id=None),
        ]

    def test_excel_amounts_and_status(self):
        """발행일이 다음 달인 건도 원래 납품일·출고일에 집계하고 무상 건은 0원으로 표시한다."""
        book = load_workbook(BytesIO(month_excel(self.customer, self.month, self.rows)))
        self.assertEqual(book.sheetnames, ["월마감 내역서"])
        sheet = book.active
        self.assertEqual(sheet["C2"].value, self.customer)
        self.assertIn("2024.02.29", sheet["G2"].value)
        self.assertIn("검토용", sheet["A3"].value)
        self.assertEqual(sheet.print_title_rows, "$1:$10")
        self.assertEqual(sheet.freeze_panes, "D11")
        self.assertEqual(sheet.auto_filter.ref, "A10:I14")
        for idx, expected in enumerate([
            ("납품", 2, 240000, 24000, 264000), ("AS", 2, 90000, 9000, 99000),
            ("월 합계", 4, 330000, 33000, 363000),
        ], 6):
            self.assertEqual(tuple(sheet[f"{letter}{idx}"].value for letter in "ACDFH"), expected)
        self.assertEqual(sheet["A12"].value.date(), self.rows[1].day)
        self.assertEqual(sheet["D12"].value, self.rows[1].description)
        self.assertEqual(sheet["H14"].value, 0)
        self.assertEqual(sheet["I11"].value, "발행 확인\n2024.03.04")
        self.assertEqual(sheet["I12"].value, sheet["I11"].value)
        self.assertEqual(sheet["I13"].value, "미확인")
        self.assertEqual(sheet["I14"].value, "금액 없음")
        self.assertNotIn("내부확인전용", str(list(sheet.values)))

    def test_statement_rounding_and_legacy_confirmation(self):
        """원 단위 절사한 세액을 건별 합산한다. 날짜가 없는 확인 기록은 날짜 없이 표시한다."""
        rows = [replace(r, supply=105, vat=10, invoice_day=None) for r in self.rows[:2]]
        sheet = load_workbook(BytesIO(month_excel(self.customer, self.month, rows))).active
        self.assertEqual(sheet["H8"].value, 230)
        self.assertEqual(sheet["F8"].value, 20)
        self.assertEqual(sheet["I12"].value, "발행 확인")

    def test_formula_like_text_and_large_amounts(self):
        """수식처럼 보이는 문자열은 실행하지 않고 15자리를 넘긴 금액도 그대로 둔다."""
        row = replace(self.rows[0], description="=1+1\x01", manager="+123", number="@확인",
                      supply=1234567890123456, vat=123456789012345)
        data = month_excel("=고객", self.month, [row])
        sheet = load_workbook(BytesIO(data)).active
        self.assertEqual(sheet["C2"].value, "=고객")
        self.assertEqual(sheet["D11"].value, "=1+1")
        self.assertEqual(sheet["F11"].value, str(row.supply))
        self.assertEqual(sheet["H8"].value, str(row.total))
        self.assertFalse(any(c.data_type == "f" for r in sheet for c in r))
        xml = ZipFile(BytesIO(data)).read("xl/worksheets/sheet1.xml")
        self.assertNotIn(b"<f>", xml)

    def test_long_text_and_multi_page(self):
        """긴 수리 설명은 끝까지 분할하고 금액은 이어쓰기 행에 중복하지 않는다."""
        long_row = replace(self.rows[1], description="부품 코드와 규격\n" * 80 + "최종 점검 완료")
        sheet = load_workbook(BytesIO(month_excel(self.customer, self.month, [long_row]))).active
        self.assertGreater(sheet.max_row, 11)
        self.assertEqual("".join(c.value for c in sheet["D"][10:]), long_row.description)
        self.assertEqual(sum(c.value or 0 for c in sheet["H"][10:]), 99000)
        self.assertLess(max(r.height for r in sheet.row_dimensions.values()), 409)
        data = month_pdf("가" * 200, self.month, [long_row] + self.rows * 8)
        self.assertIn(b"NanumGothic", data)
        self.assertGreater(data.count(b"/Type /Page"), 3)

    def test_empty_period(self):
        """거래가 없는 달에도 유효한 파일과 합계를 만든다."""
        sheet = load_workbook(BytesIO(month_excel(self.customer, self.month, []))).active
        self.assertEqual(sheet["C8"].value, 0)
        self.assertEqual(sheet["H8"].value, 0)
        self.assertIn("거래가 없습니다", sheet["A11"].value)
        self.assertTrue(month_pdf(self.customer, self.month, []).startswith(b"%PDF"))

    @skipUnless(which("pdftotext"), "PDF 본문 검사는 pdftotext가 있는 환경에서 실행한다.")
    def test_pdf_customer_copy(self):
        """한국어, 소계·총액, 확인 여부를 PDF 본문에서 확인하고 내부 정보가 없는지 살핀다."""
        data = month_pdf(self.customer, self.month, self.rows)
        text = run(["pdftotext", "-", "-"], input=data, capture_output=True, check=True).stdout.decode()
        for expected in ("검토용", self.customer, "2024.02.29", "264,000", "99,000", "363,000", "33,000",
                         "필터", "모터 점검", "베어링 교체", "2024.03.04", "미확인", "금액 없음"):
            self.assertIn(expected, text)
        self.assertNotIn("내부확인전용", text)
