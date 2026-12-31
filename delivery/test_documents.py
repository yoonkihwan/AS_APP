"""검토용 납품 문서의 금액·수신처 구분, 한글 출력과 엑셀 입력 처리를 확인한다."""

from datetime import date
from io import BytesIO
from shutil import which
from subprocess import run
from unittest import skipUnless
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.test import TestCase
from openpyxl import load_workbook

from master_data.models import Company, OutsourceCompany

from .documents import order_excel, orders_zip, quote_pdf, statement_pdf
from .models import (
    Item, OrderLine, PurchaseOrder, Quote, QuoteLine, Statement, StatementLine, Supplier,
)


class DocumentTests(TestCase):
    """같은 견적을 두 매입처로 분리하고 고객에게 1차 납품하는 예시를 사용한다."""

    @classmethod
    def setUpTestData(cls):
        """변경된 기준정보와 실제 발행 당시 정보가 다른 문서들을 구성한다."""
        user = get_user_model().objects.create_user("document-test")
        customer = Company.objects.create(name="변경된 상호")
        cls.quote = Quote.objects.create(
            customer=customer, customer_name="고객사 A 주식회사", department="생산기술팀",
            representative="가상대표", address="가상시 테스트로 10", business_number="000-00-00000",
            quoted_on=date(2026, 12, 21), due_on=date(2026, 12, 24), title="필터 및 노즐 공급",
            created_by=user, memo="견적전용문구 <b> & 단가 안내",
        )
        cls.statement = Statement.objects.create(
            quote=cls.quote, created_by=user, department="생산기술팀",
            memo="명세전용문구", issued_on=date(2026, 12, 23),
        )
        for name, code, spec, qty, price in (
            ("필터", "F-10", "10 µm 표준형", 10, 18000),
            ("노즐", "N-20", "Ø 2.0 mm", 2, 30000),
        ):
            line = QuoteLine.objects.create(
                quote=cls.quote, item=Item.objects.create(name="변경된 이름", code=code),
                name=name, code=code, unit="EA", spec=spec, quantity=qty, price=price,
            )
            StatementLine.objects.create(
                statement=cls.statement, quote_line=line, quantity=9 if code == "F-10" else 2,
            )
        for letter in ("B", "C"):
            company = OutsourceCompany.objects.create(name=f"매입처 {letter}")
            order = PurchaseOrder.objects.create(
                quote=cls.quote, supplier=Supplier.objects.create(company=company),
                supplier_name=f"공급사 {letter}", show_price=letter == "C", created_by=user,
                contact="구매 담당자", ordered_on=date(2026, 12, 22), terms="별도 협의",
                expected_on=date(2026, 12, 23), place="본사 자재실", memo="발주전용문구",
            )
            if letter == "B":
                cls.hidden = order
            else:
                cls.priced = order
            for row in cls.quote.lines.all():
                if letter == "C" and row.code == "N-20":
                    continue
                code = "BF-010" if row.code == "F-10" else "BN-020"
                OrderLine.objects.create(
                    order=order, quote_line=row, quantity=2,
                    supplier_code=code if letter == "B" else "CF-10",
                    price={"BF-010": 12000, "BN-020": 21000}[code] if letter == "B" else 12500,
                )

    def test_customer_pdfs(self):
        """여러 품목의 합계 조회가 품목 수만큼 늘어나지 않고 한글 글꼴을 포함한다."""
        with self.assertNumQueries(1):
            quote = quote_pdf(self.quote)
        with self.assertNumQueries(2):
            statement = statement_pdf(self.statement)
        for data in (quote, statement):
            self.assertTrue(data.startswith(b"%PDF-"))
            self.assertIn(b"NanumGothic", data)
            self.assertTrue(data.rstrip().endswith(b"%%EOF"))

    @skipUnless(which("pdftotext"), "PDF 본문 검사는 pdftotext가 있는 환경에서 실행한다.")
    def test_customer_amounts_and_notes(self):
        """견적 금액, 분할 납품 금액 및 문서별 비고를 실제 PDF에서 읽어 확인한다."""
        for data, amount, include, exclude in (
            (quote_pdf(self.quote), "264,000", "견적전용문구", "명세전용문구"),
            (statement_pdf(self.statement), "244,200", "명세전용문구", "견적전용문구"),
        ):
            result = run(["pdftotext", "-", "-"], input=data, capture_output=True, check=True)
            text = result.stdout.decode("utf-8")
            for expected in (amount, include, "검토용", "고객사 A", "필터", "노즐", "18,000"):
                self.assertIn(expected, text)
            for private in (exclude, "BF-010", "CF-10", "12,500", "공급사", "발주전용문구", "변경된"):
                self.assertNotIn(private, text)

    def test_multi_page_and_long_text(self):
        """긴 모델명과 메모가 있어도 표를 나누고 PDF를 완성한다."""
        self.quote.memo = "긴 비고" * 100
        for i in range(25):
            QuoteLine.objects.create(
                quote=self.quote, item=Item.objects.create(code=f"A-{i}", name="품목"),
                name="긴 품목명" * 32, code="X" * 100, spec="가" * 200, unit="EA",
                quantity=100, price=10000,
            )
        self.assertGreater(quote_pdf(self.quote).count(b"/Type /Page"), 2)

    def test_zip_and_supplier_isolation(self):
        """엑셀 묶음은 공급사별로 가격과 품번을 구분하고 숨긴 가격은 파일에서 뺀다."""
        with self.assertNumQueries(3):
            files = ZipFile(BytesIO(orders_zip(self.quote)))
        self.assertSetEqual(set(files.namelist()), {
            f"{self.hidden.number}.xlsx", f"{self.priced.number}.xlsx",
        })
        for order in (self.hidden, self.priced):
            raw = files.read(f"{order.number}.xlsx")
            sheet = load_workbook(BytesIO(raw)).active
            text = " ".join(str(cell.value) for row in sheet for cell in row)
            for unexpected in ("고객사", "18000", "30000", "견적전용문구", "변경된 이름"):
                self.assertNotIn(unexpected, text)
            if order.show_price:
                self.assertIn("CF-10", text)
                self.assertNotIn("공급사 B", text)
                self.assertNotIn("노즐", text)
                self.assertEqual(sheet["F9"].value, 12500)
                self.assertEqual(sheet["G10"].value, 25000)
            else:
                self.assertIn("BF-010", text)
                self.assertIn("BN-020", text)
                self.assertNotIn("공급사 C", text)
                self.assertEqual(sheet["G11"].value, "—")
                xml = ZipFile(BytesIO(raw)).read("xl/worksheets/sheet1.xml")
                for price in (b"12000", b"21000", b"24000", b"42000", b"66000"):
                    self.assertNotIn(price, xml)

    def test_spreadsheet_text_and_unknown_prices(self):
        """발송본의 수식 형태 메모는 문자로 보존하고 미등록 가격을 합산하지 않는다."""
        self.priced.memo = "=1+1"
        self.priced.lines.update(price=None, supplier_code="=2+2")
        sheet = load_workbook(BytesIO(order_excel(self.priced))).active
        self.assertEqual(sheet["B11"].value, "=1+1")
        self.assertEqual(sheet["F9"].value, "—")
        self.assertEqual(sheet["G10"].value, "—")
        self.assertFalse(any(c.data_type == "f" for row in sheet for c in row))

    def test_excel_large_total(self):
        """엑셀 정밀도를 넘는 합계를 반올림하거나 지수 표기로 내보내지 않는다."""
        self.priced.lines.update(price=123456789012345, quantity=13)
        sheet = load_workbook(BytesIO(order_excel(self.priced))).active
        self.assertEqual(sheet["F9"].value, 123456789012345)
        self.assertEqual(sheet["G9"].value, "1604938257160485")
        self.assertEqual(sheet["G10"].value, "1604938257160485")
