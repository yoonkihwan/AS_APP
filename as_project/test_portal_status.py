"""업무 포털의 건수와 각 업무 목록의 필터가 권한 및 거래 상태에 따라 일치하는지 검증한다."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Permission
from django.test import TestCase
from django.utils import timezone

from as_app.models import ASTicket
from delivery.billing import record_invoice, undo_invoice
from delivery.completed import billable_count, completed_rows
from delivery.demo_closing import seed_closing_examples
from delivery.demo_data import seed_examples
from delivery.models import PurchaseOrder, Receipt, Statement
from master_data.models import Brand, Company, OutsourceCompany, Tool
from tool_inventory.models import Inventory, TodoItem

from .portal_status import portal_movements, portal_status


class PortalStatusTests(TestCase):
    """상태가 다른 발주·납품·수리와 완료한 재고 할 일이 섞인 상황을 사용한다."""

    @classmethod
    def setUpTestData(cls):
        """일반 직원과 납품 권한이 있는 담당자를 분리한다."""
        users = get_user_model().objects
        cls.worker = users.create_user("portal_worker", is_staff=True)
        cls.manager = users.create_user("portal_delivery", is_staff=True)
        cls.visitor = users.create_user("portal_visitor")
        cls.permission = Permission.objects.get(content_type__app_label="delivery", codename="use_delivery")
        cls.manager.user_permissions.add(cls.permission)
        cls.today = timezone.localdate()
        seed_examples(cls.manager)
        seed_closing_examples(cls.manager)
        TodoItem.objects.create(title="완료한 일", is_done=True)
        TodoItem.objects.create(title="미완료한 일")

    def _items(self):
        """화면에 실제 출력된 링크와 현재 요청의 값을 함께 읽는다."""
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        items = response.context["work_items"]
        for item in items:
            self.assertContains(response, f'data-work="{item.key}"')
        return {item.key: item for item in items}

    def test_permission_boundary_and_revocation(self):
        """비직원에게 집계가 노출되지 않고 납품 권한 회수 즉시 통합 집계도 사라진다."""
        self.assertEqual(self._items(), {})
        self.client.force_login(self.visitor)
        self.assertEqual(self._items(), {})
        self.client.force_login(self.manager)
        self.assertIn("tax", self._items())
        self.manager.user_permissions.remove(self.permission)
        with patch("as_project.portal_status._delivery_status") as load:
            self.assertEqual(set(self._items()), {"todo", "repair"})
            self.client.force_login(self.worker)
            self.assertEqual(set(self._items()), {"todo", "repair"})
            load.assert_not_called()

    def test_shared_tasks_and_as_history(self):
        """재고 대시보드의 미완료 건수와 AS 통합 이력의 활성 필터를 비교한다."""
        self.client.force_login(self.worker)
        items = self._items()
        self.assertEqual(items["todo"].count, 1)
        self.assertTrue(items["todo"].url.endswith("#todo-panel"))
        dashboard = self.client.get(items["todo"].url)
        self.assertEqual(dashboard.context["todo_pending_count"], items["todo"].count)
        listing = self.client.get(items["repair"].url)
        self.assertEqual(listing.context["cl"].result_count, items["repair"].count)
        self.assertEqual([r.serial_number for r in listing.context["cl"].result_list], ["DEMO-103"])
        TodoItem.objects.update(is_done=True)
        ASTicket.objects.filter(serial_number="DEMO-103").update(status=ASTicket.Status.REPAIRED)
        self.assertFalse(any(item.count for item in self._items().values()))

    def test_order_and_delivery_counts(self):
        """수량 대신 발주서별 상태와 명세서별 미납품 회차를 세며 취소한 행을 제외한다."""
        self.client.force_login(self.manager)
        self.assertEqual(self._items()["partial"].count, 1)
        receipts = Receipt.objects.filter(line__order__supplier_name="공급사 B")
        receipts.update(cancelled_at=timezone.now())
        Statement.objects.update(delivered_on=None)
        items = self._items()
        for key in ("waiting", "partial", "statement"):
            row = items[key]
            self.assertEqual(row.count, 1)
            self.assertEqual(self.client.get(row.url).context["issued"].paginator.count, row.count)
        PurchaseOrder.objects.filter(supplier_name="공급사 B").update(sent_on=None)
        PurchaseOrder.objects.filter(supplier_name="공급사 C").update(cancelled_at=timezone.now())
        Statement.objects.update(cancelled_at=timezone.now())
        items = self._items()
        self.assertEqual([items[k].count for k in ("waiting", "partial", "statement")], [0, 0, 0])

    def test_tax_count_follows_monthly_ledger(self):
        """이번 달 완료 유상분만 세고 발행 확인과 해제를 원거래 단위로 반영한다."""
        self.client.force_login(self.manager)
        row = self._items()["tax"]
        self.assertEqual(row.count, 2)
        self.assertEqual(self.client.get(row.url).context["summary"]["count"], row.count)
        tokens = [r.token for r in completed_rows() if r.billable]
        batch = record_invoice(tokens, self.today.isoformat(), "", self.manager)
        self.assertEqual(self._items()["tax"].count, 0)
        undo_invoice(batch.pk, "검토", self.manager)
        self.assertEqual(self._items()["tax"].count, 2)
        Statement.objects.update(delivered_on=self.today.replace(day=1) - timedelta(days=1))
        self.assertEqual(self._items()["tax"].count, 1)

    def test_grouped_queries(self):
        """목록 수나 입고 행 수와 관계없이 동일한 수의 쿼리로 집계한다."""
        self.worker.has_perm("delivery.use_delivery")
        self.manager.has_perm("delivery.use_delivery")
        with self.assertNumQueries(2):
            portal_status(self.worker, self.today)
        # 할 일·수리·발주·명세와 완료 대장의 납품·AS 원장을 각각 한 번씩 조회한다.
        with self.assertNumQueries(6):
            portal_status(self.manager, self.today)

    def test_confirmation_count_matches_ledger_exceptions(self):
        """과거의 발행 확인, 번호 변경과 무상·미수리의 예외를 완료 대장과 대조한다."""
        period = {"start": self.today.replace(day=1), "end": self.today}

        def compare(expected: int) -> None:
            """한 명세서에 유상 품목이 여러 개 있어도 확인은 한 건으로 센다."""
            self.assertEqual(sum(row.billable for row in completed_rows(**period)), expected)
            self.assertEqual(billable_count(**period), expected)

        statement = Statement.objects.get()
        customer = statement.quote.customer
        repair = ASTicket.objects.filter(serial_number="DEMO-101")
        customer.business_number = " " + customer.business_number.replace("-", "") + "\t"
        customer.save()
        compare(2)
        customer.business_number = "변경됨"
        customer.save()
        compare(1)
        repair.update(status=ASTicket.Status.SHIPPED_UNREPAIRED)
        compare(0)
        repair.update(status=ASTicket.Status.SHIPPED, tax_invoice=True)
        statement.quote.business_number = ""
        statement.quote.save()
        compare(1)
        statement.quote.tax_on = self.today
        statement.quote.save()
        compare(0)
        statement.quote.tax_on = None
        statement.quote.save()
        statement.quote.lines.update(price=0)
        compare(0)


class PortalMovementTests(TestCase):
    """현황판의 주간 입출고 수량과 최근 이력이 원장의 입출고일을 기준으로 맞는지 확인한다."""

    @classmethod
    def setUpTestData(cls):
        """입고와 출고의 거래처가 다른 장비로 조회 범위를 구분한다."""
        cls.worker = get_user_model().objects.create_user("warehouse", is_staff=True)
        cls.today = timezone.localdate()
        cls.supplier = OutsourceCompany.objects.create(name="입고처")
        cls.company = Company.objects.create(name="매출처")
        cls.tool = Tool.objects.create(brand=Brand.objects.create(name="조립"), model_name="TW & 1")

    def test_inbound_and_outbound_days(self):
        """출고해도 실제 입고일에 집계하고 조회 기간 전의 입고와 구버전 이력은 제외한다."""
        first = self.today - timedelta(days=6)
        values = dict(supplier=self.supplier, tool=self.tool, status="출고",
                      release_date=self.today, release_company=self.company)
        Inventory.objects.create(date=first, **values)
        Inventory.objects.create(date=first - timedelta(days=1), **values)
        Inventory.all_objects.create(date=first, is_legacy=True, **values)
        Inventory.objects.create(date=self.today + timedelta(days=1), supplier=self.supplier, tool=self.tool)
        with self.assertNumQueries(2):
            result = portal_movements(self.worker, self.today)
        self.assertEqual((result["source"], result["received"], result["released"]), ("tool", 1, 2))
        days = dict(result["days"])
        self.assertEqual(len(days), 7)
        self.assertEqual(days[first], {"received": 1, "released": 0})
        self.assertEqual(days[self.today], {"received": 0, "released": 2})
        self.assertEqual([(r["partner"], r["amount"]) for r in result["recent"]], [("매출처", 2), ("입고처", 1)])
        Inventory.objects.update(status="재고", release_date=None, release_company=None)
        self.assertEqual(portal_movements(self.worker, self.today)["released"], 0)

    def test_activity_switch_and_as_fallback(self):
        """툴 내역이 비면 AS를 표시하고 사용자가 직접 선택한 원장은 빈 상태도 유지한다."""
        for index, status in enumerate((ASTicket.Status.SHIPPED, ASTicket.Status.SHIPPED_UNREPAIRED,
                                        ASTicket.Status.INBOUND)):
            ASTicket.objects.create(
                tool=self.tool, company=self.company, serial_number=f"SERIAL-{index}", status=status,
                inbound_date=self.today, outbound_date=self.today if index < 2 else None,
            )
        self.client.force_login(self.worker)
        response = self.client.get("/")
        data = response.context["movements"]
        self.assertEqual((data["source"], data["received"], data["released"]), ("as", 3, 2))
        self.assertContains(response, "TW &amp; 1")
        self.assertNotContains(response, "SERIAL-")
        empty = self.client.get("/?activity=tool")
        self.assertContains(empty, "최근 7일간 입출고가 없습니다.")
        self.assertEqual(empty.context["movements"]["recent"], [])
        for n in range(7):
            Inventory.objects.create(date=self.today - timedelta(days=n), tool=self.tool, supplier=self.supplier)
        self.assertEqual(len(portal_movements(self.worker, self.today)["recent"]), 5)
        self.assertEqual(self.client.get("/?activity=as").context["movements"]["received"], 3)

    def test_approval_required(self):
        """비직원·비활성 계정·비로그인 요청은 거래처와 품목명을 조회하지 않는다."""
        for user in (AnonymousUser(), get_user_model()(), get_user_model()(is_active=False, is_staff=True)):
            with self.assertNumQueries(0):
                self.assertEqual(portal_movements(user, self.today), {})
