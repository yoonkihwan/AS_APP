"""견적부터 최종 납품까지 문서·수량·권한 경계를 검증한다."""

from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .demo_data import seed_examples
from .models import Price, Quote, Receipt, Statement
from .fulfillment import statement_revision


def url(name, *args):
    """납품 화면과 문서 경로를 가져온다."""
    return reverse(f"delivery:{name}", args=args)


class SalesTests(TestCase):
    """Windows 검토본과 동일한 가상 업체와 단가표로 업무를 수행한다."""

    @classmethod
    def setUpTestData(cls):
        """권한을 명시적으로 받은 직원과 발주·부분 입고 예시를 준비한다."""
        cls.today = timezone.localdate()
        cls.user = get_user_model().objects.create_user("reviewer", is_staff=True)
        cls.user.user_permissions.add(Permission.objects.get(codename="use_delivery"))
        seed_examples(cls.user)
        cls.partial = Quote.objects.order_by("-pk").first()
        cls.customer = cls.partial.customer
        cls.rate = Price.objects.get(customer=cls.customer, item__code="F-10")

    def setUp(self):
        """같은 견적 작성 요청을 반복해도 같은 번호를 돌려줄 수 있게 식별자를 지정한다."""
        self.client.force_login(self.user)
        self.data = {
            "submission": uuid4(), "customer": self.customer.pk, "quoted_on": self.today,
            "title": "테스트", "terms": "별도 협의", "validity": "30일", "rate": self.rate.pk,
            f"qty_{self.rate.pk}": 10, "action": "save",
        }

    def test_access_control(self):
        """로그인만 한 직원은 조회, 단가표, 발행, 파일 다운로드에 접근할 수 없다."""
        signed_out = Client()
        self.assertRedirects(signed_out.get(url("status")), "/")
        self.user.user_permissions.clear()
        pk = self.partial.pk
        for name, args in [
            ("status", []), ("new", []), ("detail", [pk]), ("quote_pdf", [pk]),
            ("statement_pdf", [1]), ("order_excel", [1]), ("orders_zip", [pk]),
            ("purchase", [pk]), ("receipts", [pk]), ("statement", [pk]),
        ]:
            self.assertEqual(self.client.get(url(name, *args)).status_code, 403)
        self.assertEqual(self.client.post(url("new"), self.data).status_code, 403)
        self.assertNotContains(self.client.get("/"), 'href="/delivery/"')

    def test_csrf_and_method(self):
        """작업자 권한만으로 CSRF 보호와 읽기 전용 파일 경로를 우회할 수 없다."""
        verified = Client(enforce_csrf_checks=True)
        verified.force_login(self.user)
        self.assertEqual(verified.post(url("new"), self.data).status_code, 403)
        self.assertEqual(self.client.post(url("quote_pdf", self.partial.pk)).status_code, 405)

    def test_save_price_and_repeat(self):
        """클라이언트가 보낸 금액을 무시하고 한 작성 화면에서 하나의 견적만 발행한다."""
        self.data["price"] = 1
        for _ in range(2):
            self.assertEqual(self.client.post(url("new"), self.data).status_code, 302)
        quote = Quote.objects.get(submission=self.data["submission"])
        self.assertEqual(quote.total, 198000)
        self.assertEqual(self.client.get(url("quote_pdf", quote.pk)).status_code, 404)
        path = url("detail", quote.pk)
        self.client.post(path, {"action": "issue", "day": self.today, "revision": quote.updated_at.isoformat()})
        self.assertTrue(self.client.get(url("quote_pdf", quote.pk)).content.startswith(b"%PDF"))
        quote.refresh_from_db()
        self.assertIsNone(quote.sent_on)
        self.data[f"qty_{self.rate.pk}"] = 8
        self.client.post(url("edit", quote.pk), self.data)
        self.assertEqual(quote.total, 198000)

    def test_mismatched_or_invalid_price(self):
        """다른 업체 단가, 중복 행과 음수 수량은 저장하지 않는다."""
        other = Price.objects.exclude(customer=self.customer).filter(customer__isnull=False).first()
        for changes in ({"rate": other.pk, f"qty_{other.pk}": 1},
                        {"rate": [self.rate.pk, self.rate.pk]}, {f"qty_{self.rate.pk}": -1}):
            self.assertEqual(self.client.post(url("new"), {**self.data, **changes}).status_code, 200)
            self.assertFalse(Quote.objects.filter(submission=self.data["submission"]).exists())

    def test_draft_and_issue_order(self):
        """견적의 발행 전 수정과 발행·발송·주문 확정의 순서를 검증한다."""
        self.client.post(url("new"), {**self.data, "action": "draft"})
        q = Quote.objects.get(submission=self.data["submission"])
        self.assertTrue(q.is_draft)
        self.assertNotContains(self.client.get(url("status")), q.number)
        self.assertContains(self.client.get(url("quotes")), q.number)
        self.data.update(revision=q.updated_at.isoformat())
        self.client.post(url("edit", q.pk), self.data)
        q.refresh_from_db()
        self.assertFalse(q.is_draft)
        path = url("detail", q.pk)
        self.client.post(path, {"day": self.today, "action": "confirm"})
        q.refresh_from_db()
        self.assertIsNone(q.confirmed_on)
        for action in ["issue", "send", "confirm"]:
            self.client.post(path, {"day": self.today, "action": action, "revision": q.updated_at.isoformat()})
        q.refresh_from_db()
        self.assertEqual(q.confirmed_on, self.today)
        self.assertEqual(self.client.get(url("purchase", q.pk)).status_code, 200)

    def test_partial_then_remaining(self):
        """일부 입고한 물량과 나머지 입고분의 명세 합계가 견적 금액과 같다."""
        q = self.partial
        detail = url("detail", q.pk)
        path = url("statement", q.pk)
        first = {"issued_on": self.today, "revision": statement_revision(q)}
        first.update({f"qty_{row.pk}": row.issuable for row in q.lines.all()})
        self.client.post(path, first)
        self.client.post(path, first)
        stmt = Statement.objects.get(quote=q)
        self.assertEqual(stmt.total, 244200)
        self.assertFalse(any(row.issuable for row in q.lines.all()))
        self.assertTrue(self.client.get(url("statement_pdf", stmt.pk)).content.startswith(b"%PDF"))
        self.assertIsNone(stmt.sent_on)
        self.assertIsNone(stmt.delivered_on)
        self.client.post(detail, {"day": self.today, "action": "deliver", "statement": stmt.pk})
        self.assertContains(self.client.get(url("status"), {"state": "partial"}), q.number)
        original = q.lines.get(code="F-10")
        self.assertEqual(original.to_order, 0)
        order_line = original.order_lines.get(supplier_code="CF-10")
        Receipt.objects.create(line=order_line, quantity=1, received_on=self.today, created_by=self.user)
        self.client.post(path, {"issued_on": self.today, "revision": statement_revision(q), f"qty_{original.pk}": 1})
        last = q.statements.last()
        self.assertEqual(last.total, 19800)
        self.assertEqual(stmt.total + last.total, q.total)
        self.client.post(detail, {"day": self.today, "action": "deliver", "statement": last.pk})
        self.assertContains(self.client.get(url("status"), {"state": "done", "tax": "no"}), q.number)
        revision = self.client.get(detail).context["billing_revision"]
        self.client.post(detail, {"day": self.today, "action": "tax", "billing_revision": revision})
        self.assertContains(self.client.get(url("status"), {"state": "done", "tax": "yes"}), q.number)

    def test_statement_limits(self):
        """미입고분과 이전 날짜의 입고분을 소급 발행하지 않는다."""
        q = self.partial
        key = f"qty_{q.lines.get(code='F-10').pk}"
        for qty, day in [(10, self.today), (9, self.today - timedelta(days=2)), (0, self.today)]:
            self.client.post(url("statement", q.pk), {
                key: qty, "issued_on": day, "revision": statement_revision(q),
            })
            self.assertFalse(q.statements.exists())

    def test_unchanged_available_after_receipt_does_not_allow_replay(self):
        """발행 직후 같은 수량을 입고해도 이전 화면으로 다시 발행할 수 없다."""
        q = self.partial
        line = q.lines.get(code="F-10")
        post = {f"qty_{line.pk}": 1, "issued_on": self.today, "revision": statement_revision(q)}
        self.client.post(url("statement", q.pk), post)
        Receipt.objects.create(line=line.order_lines.get(supplier_code="CF-10"), quantity=1,
                               received_on=self.today, created_by=self.user)
        self.assertEqual(line.issuable, 9)
        self.client.post(url("statement", q.pk), post)
        self.assertEqual(q.statements.count(), 1)

    def test_backdated_statement_checks_each_day(self):
        """늦게 기록한 보유분은 다음 날 입고분으로 발행한 명세서와 별도로 처리한다."""
        q = self.partial
        line = q.lines.get(code="F-10")
        key = f"qty_{line.pk}"
        for ago, qty in [(1, 3), (2, 6)]:
            self.client.post(url("statement", q.pk), {
                key: qty, "issued_on": self.today - timedelta(days=ago), "revision": statement_revision(q),
            })
        self.assertEqual(q.statements.count(), 2)
        self.assertEqual(line.issuable, 0)
