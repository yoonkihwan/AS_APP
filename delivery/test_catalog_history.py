"""과거 품목의 거래처별 단가 선정과 검토 DB 경계, 네고 전후의 문서 보존을 확인한다."""

from datetime import date
from shutil import which
from subprocess import run
from unittest import skipUnless
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from as_app.utils.estimate_form import repair_estimate
from master_data.models import Company
from scripts.intake.catalog_selection import prepare, select_price
from scripts.intake.review_catalog import apply_history

from .documents import quote_pdf, statement_pdf
from .models import CustomerItem, Item, Price, Quote, Statement, StatementLine, SupplierItem


def sample(kind="statement", day="2024-04-13", price=650, **extra):
    """검증 대상과 겹치지 않는 가상 매출처·품목을 준비한다."""
    row = {
        "kind": kind, "date": day, "source": "P010", "customer": "시험회사", "name": "가상 소켓",
        "business_number": "000-00-00001" if kind == "statement" else "", "representative": "대표",
        "address": "예시 주소", "spec": "Q-100", "unit": "EA", "amount": price, "qty": 2,
        "row_total": 2 * price if price else None, "original_amount": 980,
        "phase": "negotiated_pair" if kind == "quote" else "statement",
    }
    return {**row, **extra}


class SelectionTests(SimpleTestCase):
    """품목의 물리 단위와 단가 근거가 다른 기록은 합치지 않는다."""

    def test_priority_date_and_ties(self):
        """후속 견적보다 최근 유효 명세를 우선하되 같은 날 서로 다른 단가는 보류한다."""
        quote = sample("quote", "2025-03-01", 800)
        statement = sample()
        chosen = select_price([sample(day="2023-04-13", price=550), quote, statement])
        self.assertEqual(chosen.row, statement)
        self.assertIsNone(chosen.original)
        self.assertEqual(chosen.observed_on, date(2025, 3, 1))
        self.assertTrue(select_price([quote, statement, sample(price=615)]).conflict)
        self.assertTrue(select_price([quote, {**quote, "amount": 620, "row_total": 1240}]).conflict)

    def test_no_inference_from_missing_totals(self):
        """공란과 반올림 불일치 또는 품목별 네고 여부가 불명확한 행을 대신 계산하지 않는다."""
        invalid = [sample(price=None), sample(row_total=500), sample("quote", phase="unconfirmed")]
        self.assertIsNone(select_price(invalid).row)
        fallback = select_price([*invalid, sample("quote", price=730)])
        self.assertEqual((fallback.original, fallback.row["amount"]), (980, 730))

    def test_spec_unit_and_business_number(self):
        """공백과 영문 대소문자를 제외하고 품명·규격·단위를 모두 대조한다."""
        rows = [sample(), sample(name="가상소켓", spec="q-100"), sample(unit="SET"), sample(spec="Q-100A")]
        products, _, decisions = prepare(rows, date.today())
        self.assertEqual((len(products), len(decisions)), (3, 3))
        with self.assertRaises(ValueError):
            prepare([*rows, sample(business_number="000-00-00002")], date.today())


class ReviewCatalogTests(TestCase):
    """실제 업무 테이블에는 예시 등록이 실행되지 않도록 별도 설정을 검증한다."""

    def test_separation_and_retry(self):
        """중복 실행·권한 오류 및 검토 환경 이외의 실행은 전체 작업을 막는다."""
        user = get_user_model().objects.create_superuser("fixture_user")
        rows = [sample(), sample(price=None, spec="Q-102"),
                sample(kind="order", supplier="가상공급", price=None, code="")]
        with self.assertRaises(ValueError):
            apply_history(rows, user, date.today())
        with self.settings(DELIVERY_REVIEW=True):
            if connection.vendor != "sqlite":
                with self.assertRaises(ValueError):
                    apply_history(rows, user, date.today())
                return
            self.assertEqual(apply_history(rows, user, date.today())["items"], 2)
            with self.assertRaises(ValueError):
                apply_history(rows, user, date.today())
        self.assertEqual((CustomerItem.objects.count(), SupplierItem.objects.count()), (2, 1))
        self.assertEqual(Price.objects.count(), 1)
        self.assertFalse(Quote.objects.exists())


@override_settings(SALES_FORM_DIR="", DELIVERY_REVIEW=True)
class FormTests(TestCase):
    """고객용 PDF에서 매입 단가와 이전 서류가 섞이지 않도록 실제 저장 경로를 확인한다."""

    def test_registered_prices_and_terms(self):
        """원단가도 서버 등록값으로 고정하고 최종 금액만 정산한다."""
        user = get_user_model().objects.create_superuser("paper_staff")
        self.client.force_login(user)
        company = Company.objects.create(name="가상", estimate_company_name="가상 매출처")
        item = Item.objects.create(name="가상 공구", code="REF-00300", spec="N-432")
        rate = Price.objects.create(customer=company, item=item, amount=7800, original_amount=8500)
        action = reverse("delivery:new")
        form = dict(customer=company.pk, quoted_on=timezone.localdate(), title="납품", terms="협의",
                    lead_time="발주 후 60일", submission=uuid4(), rate=rate.pk, original_amount=1,
                    validity="30일", **{f"qty_{rate.pk}": 3})
        invalid = self.client.post(action, {**form, "due_on": timezone.localdate()})
        self.assertContains(invalid, "하나만 입력")
        self.assertEqual(self.client.post(action, form).status_code, 302)
        original = Quote.objects.get()
        line = original.lines.get()
        rate.original_amount = 1
        rate.save()
        self.assertEqual((line.original_price, line.price, original.subtotal), (8500, 7800, 23400))
        document = Statement.objects.create(quote=original, created_by=user)
        StatementLine.objects.create(statement=document, quote_line=line, quantity=2)
        self.assertEqual(document.total, 17160)
        if which("pdftotext"):
            text = run(["pdftotext", "-", "-"], input=quote_pdf(original), capture_output=True, check=True).stdout.decode()
            for word in ("25,500", "23,400", "최종네고가", "60일", "N-432"):
                self.assertIn(word, text)
            self.assertNotIn("REF-00300", text)
            sheet = run(["pdftotext", "-", "-"], input=statement_pdf(document), capture_output=True, check=True)
            self.assertIn("17,160", sheet.stdout.decode())
            self.assertNotIn("8,500", sheet.stdout.decode())

    @skipUnless(which("pdftotext"), "PDF 본문 검사에 pdftotext가 필요합니다.")
    def test_repair_form(self):
        """수리장비와 부품, 공임 및 장비별 최종 금액을 확인한다."""
        output = repair_estimate([{
            "number": "X-1", "company_name": "시험", "model_name": "Q-23", "serial_number": "A876",
            "parts": [dict(name="공임", code="P11", quantity=2, unit_price=1250, amount=2500)],
            "total_price": 2500, "nego_price": 2250,
        }])
        text = run(["pdftotext", "-", "-"], input=output.read(), capture_output=True, check=True).stdout.decode()
        for word in ("검토용", "Q-23", "A876", "공임", "2,500", "2,250", "최종네고가"):
            self.assertIn(word, text)
