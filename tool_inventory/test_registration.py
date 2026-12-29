"""작업자가 사용하는 툴 입출고 관리 화면과 재고 변동을 함께 검증한다."""

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.templatetags.static import static
from django.test import TestCase
from django.urls import reverse
from reportlab.platypus import Table

from master_data.models import Brand, Company, OutsourceCompany, Tool
from tool_inventory.models import Inventory, InventoryBatch, OutboundBatch, TodoItem


class InventoryRegistrationTests(TestCase):
    """실제 관리 화면에서 받은 입력이 재고와 출고 이력에 반영되는지 확인한다."""

    @classmethod
    def setUpTestData(cls):
        """두 브랜드의 장비와 입고처·출고처를 테스트 DB에 준비한다."""
        cls.worker = get_user_model().objects.create_user("inventory_worker", is_staff=True)
        cls.supplier = OutsourceCompany.objects.create(name="테스트 공급사")
        cls.customer = Company.objects.create(
            name="테스트 납품처",
            business_number="000-00-00000",
            representative="테스트 대표",
            address="테스트 주소",
        )
        cls.drill = Tool.objects.create(brand=Brand.objects.create(name="가"), model_name="DRILL")
        cls.saw = Tool.objects.create(brand=Brand.objects.create(name="나"), model_name="SAW")

    def setUp(self):
        """관리자 전용 권한에 의존하지 않도록 일반 작업자로 로그인한다."""
        self.client.force_login(self.worker)

    def inline_data(self, prefix, rows):
        """여러 장비의 입력값을 Django 인라인 등록 양식에 맞춰 묶는다."""
        data = {f"{prefix}-TOTAL_FORMS": len(rows), f"{prefix}-INITIAL_FORMS": 0}
        for index, (tool, fields) in enumerate(rows):
            values = {"brand": tool.brand_id, "tool": tool.pk, **fields}
            data.update({f"{prefix}-{index}-{key}": value for key, value in values.items()})
        return data

    def receive(self, *rows, day="2026-04-01"):
        """같은 날짜·입고처의 일괄 입고를 요청한다."""
        return self.client.post(
            reverse("tool_admin:tool_inventory_inventorybatch_add"),
            {
                "inbound_date": day,
                "supplier": self.supplier.pk,
                **self.inline_data("inventories", rows),
            },
        )

    def ship(self, *rows):
        """출고 등록에서 시리얼을 선택하거나 수량만 지정한다."""
        return self.client.post(
            reverse("tool_admin:tool_inventory_outboundbatch_add"),
            {
                "release_date": "2026-04-10",
                "release_company": self.customer.pk,
                **self.inline_data("tickets", rows),
            },
        )

    def test_registration_pages_load_scan_scripts(self):
        """입고와 출고 화면을 열면 각각의 연속 스캔 스크립트가 포함된다."""
        for model, script in (("inventorybatch", "inbound_form"), ("outboundbatch", "outbound_form")):
            with self.subTest(model=model):
                page = self.client.get(reverse(f"tool_admin:tool_inventory_{model}_add"))
                # 개발 원본과 배포용 파일명 모두 공통 스캔 처리가 양식보다 먼저 로드되어야 한다.
                common = static("as_app/js/scanner.js")
                form = static(f"as_app/js/{script}.js")
                self.assertContains(page, common)
                self.assertContains(page, form)
                self.assertLess(page.content.index(common.encode()), page.content.index(form.encode()))

    def test_multi_tool_serial_receipt_and_partial_shipment(self):
        """시리얼을 정규화하고 선택한 장비만 품목별 출고 내역에 연결한다."""
        response = self.receive(
            (self.drill, {"serial": "sn-a, SN-B, sn-c, "}),
            (self.saw, {"serial": "sn-d"}),
        )
        self.assertEqual(response.status_code, 302)
        batch = InventoryBatch.objects.get()
        self.assertEqual(batch.supplier, self.supplier)
        stock = {inv.serial: inv.pk for inv in batch.inventories.all()}
        self.assertCountEqual(stock, ["SN-A", "SN-B", "SN-C", "SN-D"])

        # 품목마다 다른 장비를 선택하고 미선택 장비는 다음 출고 때까지 남긴다.
        response = self.ship(
            (self.drill, {"quantity": 2, "inventories": [stock["SN-A"], stock["SN-C"]]}),
            (self.saw, {"quantity": 1, "inventories": [stock["SN-D"]], "usage_process": "조립"}),
        )
        self.assertEqual(response.status_code, 302)
        shipment = OutboundBatch.objects.get()
        self.assertEqual(shipment.tickets.count(), 2)
        for tool, serials in ((self.drill, ["SN-A", "SN-C"]), (self.saw, ["SN-D"])):
            ticket = shipment.tickets.get(tool=tool)
            self.assertEqual(ticket.quantity, len(serials))
            self.assertCountEqual(ticket.inventories.values_list("serial", flat=True), serials)
        self.assertEqual(Inventory.objects.get(serial="SN-D").usage_process, "조립")
        self.assertEqual(
            Inventory.objects.filter(
                status="출고", release_company=self.customer, release_date=date(2026, 4, 10)
            ).count(),
            3,
        )
        available = self.client.get(reverse("api_inventory_by_tool"), {"tool_id": self.drill.pk})
        self.assertEqual(available.json()["inventory"], [{"id": stock["SN-B"], "serial": "SN-B"}])

    def test_existing_serial_rejects_entire_receipt_across_tools(self):
        """다른 품목의 재고 시리얼도 중복으로 검출하며 같은 요청의 신규 장비를 저장하지 않는다."""
        self.assertEqual(self.receive((self.drill, {"serial": "SN-1"})).status_code, 302)
        response = self.receive((self.saw, {"serial": "SN-2, sn-1"}))
        self.assertEqual(response.status_code, 200)
        formset = response.context["inline_admin_formsets"][0].formset
        self.assertFormSetError(
            formset, 0, "serial", "이미 '재고' 상태인 시리얼입니다 — 출고 등록 대상: SN-1(DRILL)"
        )
        self.assertEqual(InventoryBatch.objects.count(), 1)
        self.assertEqual(Inventory.objects.get().serial, "SN-1")

    def test_duplicate_between_inline_rows_leaves_no_empty_batch(self):
        """한 번에 등록한 서로 다른 품목에서 중복이 발견되면 빈 입고 묶음도 남기지 않는다."""
        response = self.receive((self.drill, {"serial": "SN-1"}), (self.saw, {"serial": "sn-1"}))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Inventory.objects.exists())
        self.assertFalse(InventoryBatch.objects.exists())

    def test_model_code_is_not_a_serial(self):
        """품목 바코드를 일련번호 자리에 입력하면 저장을 거부한다."""
        response = self.receive((self.drill, {"serial": self.drill.model_name}))
        self.assertContains(response, "시리얼 번호가 아니라 품목명")
        self.assertFalse(InventoryBatch.objects.exists())

    def test_unnumbered_inventory_is_shipped_oldest_first(self):
        """시리얼 없는 장비를 수량만큼 만들고 등록 순서와 무관하게 입고일 순으로 출고한다."""
        row = (self.drill, {"no_serial": "on", "quantity": 2})
        for day in ("2026-04-05", "2026-04-01"):
            self.assertEqual(self.receive(row, day=day).status_code, 302)
        self.assertEqual(Inventory.objects.filter(serial__isnull=True).count(), 4)
        self.assertEqual(self.ship((self.drill, {"quantity": 2})).status_code, 302)
        ticket = OutboundBatch.objects.get().tickets.get()
        self.assertEqual(ticket.quantity, 2)
        self.assertEqual(ticket.inventories.filter(date="2026-04-01", status="출고").count(), 2)
        self.assertEqual(Inventory.objects.filter(date="2026-04-05", status="재고").count(), 2)

    def test_quantity_over_stock_rejects_outbound_batch(self):
        """재고가 부족할 때 출고 이력과 재고를 변경하지 않는다."""
        self.assertEqual(self.receive((self.drill, {"serial": "SN-1"})).status_code, 302)
        response = self.ship((self.drill, {"quantity": 2}))
        self.assertContains(response, "현재 재고(1개)보다 많습니다")
        self.assertFalse(OutboundBatch.objects.exists())
        self.assertEqual(Inventory.objects.get().status, "재고")

    def test_same_inventory_selected_on_two_rows_rejects_entire_batch(self):
        """한 대를 두 출고 행에서 선택하면 다른 품목의 출고도 저장하지 않는다."""
        self.receive((self.drill, {"serial": "SN-1"}), (self.saw, {"serial": "SN-2"}))
        item = Inventory.objects.get(serial="SN-1")
        row = (self.drill, {"quantity": 1, "inventories": [item.pk]})
        response = self.ship(row, (self.saw, {"quantity": 1}), row)
        self.assertContains(response, "여러 행에 중복 선택")
        self.assertFalse(OutboundBatch.objects.exists())
        self.assertEqual(Inventory.objects.filter(status="재고").count(), 2)

    def test_resubmitted_selection_does_not_fall_back_to_fifo(self):
        """출고한 장비를 다시 제출해도 남아 있는 다른 장비가 대신 출고되지 않는다."""
        self.receive((self.drill, {"serial": "SN-1, SN-2"}))
        item = Inventory.objects.get(serial="SN-1")
        row = (self.drill, {"quantity": 1, "inventories": [item.pk]})
        self.assertEqual(self.ship(row).status_code, 302)
        self.assertEqual(self.ship(row).status_code, 200)
        self.assertEqual(OutboundBatch.objects.count(), 1)
        self.assertEqual(Inventory.objects.get(serial="SN-2").status, "재고")

    def test_fifo_skips_explicit_selection_even_when_selected_on_later_row(self):
        """나중 행에 지정한 장비는 앞 행의 자동 배정에서 빼고 나머지는 입고일 순서로 배정한다."""
        for day in (1, 2, 3):
            self.receive((self.drill, {"serial": f"SN-{day}"}), day=f"2026-04-0{day}")
        oldest = Inventory.objects.get(serial="SN-1")
        response = self.ship(
            (self.drill, {"quantity": 1, "usage_process": "자동1"}),
            (self.drill, {"quantity": 1, "usage_process": "자동2"}),
            (self.drill, {"quantity": 1, "inventories": [oldest.pk], "usage_process": "지정"}),
        )
        self.assertEqual(response.status_code, 302)
        tickets = OutboundBatch.objects.get().tickets.all()
        self.assertCountEqual(
            tickets.values_list("usage_process", "quantity", "inventories__serial"),
            [("지정", 1, "SN-1"), ("자동1", 1, "SN-2"), ("자동2", 1, "SN-3")],
        )
        self.assertEqual(Inventory.objects.filter(status="출고").count(), 3)

    def test_fifo_cannot_exceed_stock_across_rows(self):
        """각 행의 수량이 재고 이내라도 자동 배정 합계가 재고를 넘으면 전부 거부한다."""
        self.receive((self.drill, {"no_serial": "on", "quantity": 2}))
        response = self.ship((self.drill, {"quantity": 1}), (self.drill, {"quantity": 2}))
        self.assertContains(response, "자동 배정할 재고가 부족합니다")
        self.assertFalse(OutboundBatch.objects.exists())
        self.assertEqual(Inventory.objects.filter(status="재고").count(), 2)

    def test_zero_quantity_does_not_ship_one_by_default(self):
        """수량 0을 기본값 1로 바꿔 출고하지 않는다."""
        self.receive((self.drill, {"no_serial": "on", "quantity": 1}))
        response = self.ship((self.drill, {"quantity": 0}))
        self.assertContains(response, "출고 수량은 1개 이상")
        self.assertFalse(OutboundBatch.objects.exists())
        self.assertEqual(Inventory.objects.get().status, "재고")

    def test_fifo_and_manual_selection_share_stock_limit(self):
        """직접 지정한 장비를 제외한 수량으로 자동 배정 가능 여부를 검증한다."""
        self.receive((self.drill, {"serial": "SN-1, SN-2"}))
        selected = Inventory.objects.get(serial="SN-2")
        response = self.ship(
            (self.drill, {"quantity": 1, "inventories": [selected.pk]}),
            (self.drill, {"quantity": 2}),
        )
        self.assertContains(response, "자동 배정할 재고가 부족합니다")
        self.assertFalse(OutboundBatch.objects.exists())
        self.assertEqual(Inventory.objects.filter(status="재고").count(), 2)

    def test_cancel_only_selected_shipment(self):
        """통합 이력에서 일부 출고를 취소하면 해당 장비의 출고일과 출고처만 초기화된다."""
        self.assertEqual(self.receive((self.drill, {"serial": "SN-1, SN-2"})).status_code, 302)
        self.assertEqual(self.ship((self.drill, {"quantity": 2})).status_code, 302)
        item = Inventory.objects.get(serial="SN-1", status="출고")
        response = self.client.post(
            reverse("tool_admin:tool_inventory_inventory_changelist"),
            {"action": "cancel_outbound", "_selected_action": item.pk, "index": 0},
        )
        self.assertEqual(response.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, "재고")
        self.assertIsNone(item.release_date)
        self.assertIsNone(item.release_company)
        self.assertEqual(Inventory.objects.get(serial="SN-2").status, "출고")

    def test_legacy_history_is_separate_and_read_only(self):
        """과거 재고는 구 이력에서만 조회하고 직접 등록·수정·삭제 요청도 차단한다."""
        legacy = Inventory.all_objects.create(
            date="2025-01-01", tool=self.drill, supplier=self.supplier, serial="OLD-1", is_legacy=True
        )
        self.assertEqual(self.receive((self.drill, {"serial": "NEW-1"})).status_code, 302)
        old_list = self.client.get(reverse("tool_admin:tool_inventory_legacyinventory_changelist"))
        self.assertContains(old_list, "OLD-1")
        self.assertNotContains(old_list, "NEW-1")
        current = self.client.get(reverse("tool_admin:tool_inventory_inventory_changelist"))
        self.assertContains(current, "NEW-1")
        self.assertNotContains(current, "OLD-1")
        for action, args in (("add", []), ("change", [legacy.pk]), ("delete", [legacy.pk])):
            with self.subTest(action=action):
                url = reverse(f"tool_admin:tool_inventory_legacyinventory_{action}", args=args)
                self.assertEqual(self.client.post(url, {"post": "yes"}).status_code, 403)
        self.assertEqual(Inventory.legacy_objects.get().serial, "OLD-1")

    def test_stock_list_and_quick_pdf_exclude_legacy_stock(self):
        """구 재고만 남은 품목을 숨기고 신·구 재고가 섞이면 현행 장비만 집계한다."""
        for tool in (self.drill, self.saw):
            Inventory.all_objects.create(
                date="2025-01-01", tool=tool, supplier=self.supplier,
                serial=f"OLD-{tool.pk}", is_legacy=True,
            )
        # 같은 품목의 과거 재고와 현행 출고가 서로 다른 행에서 조건을 만족하면 안 된다.
        self.receive((self.drill, {"serial": "NEW-1"}), (self.saw, {"serial": "NEW-2"}))
        self.assertEqual(self.ship((self.saw, {"quantity": 1})).status_code, 302)

        with self.subTest(output="재고 목록"):
            page = self.client.get(reverse("tool_admin:tool_inventory_toolstocksummary_changelist"))
            self.assertEqual(list(page.context["cl"].result_list.values_list("pk", flat=True)), [self.drill.pk])
            self.assertContains(page, "NEW-1")
            self.assertNotContains(page, "OLD-")

        with self.subTest(output="재고현황 PDF"):
            # 실제 PDF를 만들면서 표에 넘기는 원문을 확인해 글꼴과 압축 방식에 의존하지 않는다.
            with patch("reportlab.platypus.Table", wraps=Table) as table:
                report = self.client.get(reverse("tool_admin:dashboard_stock_pdf"))
            self.assertTrue(b"".join(report.streaming_content).startswith(b"%PDF-"))
            rows = table.call_args.args[0]
            items = [tuple(cell.getPlainText() for cell in row) for row in rows[1:-1] if row[1]]
            self.assertEqual(items, [("DRILL", "1", "NEW-1")])

    def test_todo_invalid_input_never_returns_internal_errors(self):
        """빈 값과 형식 오류, 저장 한도를 넘는 제목은 DB에 저장하지 않는다."""
        url = reverse("tool_admin:todoitem_api_add")
        for body in ("{", "[]", {"title": None}, {"title": " "}, {"title": "가" * 301}):
            result = self.client.post(url, body, content_type="application/json")
            self.assertEqual(result.status_code, 400)
            self.assertFalse(result.json()["ok"])
        self.assertFalse(TodoItem.objects.exists())

    def test_dashboard_todo_lifecycle(self):
        """대시보드의 할 일 추가·조회·완료 전환·삭제 결과를 확인한다."""
        response = self.client.post(
            reverse("tool_admin:todoitem_api_add"), {"title": "재고 대조"}, content_type="application/json"
        )
        item = TodoItem.objects.get(pk=response.json()["id"])
        self.assertFalse(item.is_done)
        self.assertContains(self.client.get(reverse("tool_admin:index")), "재고 대조")
        toggle = reverse("tool_admin:todoitem_api_toggle", args=[item.pk])
        for done in (True, False):
            self.assertEqual(self.client.post(toggle).json(), {"ok": True, "is_done": done})
            item.refresh_from_db()
            self.assertEqual(item.is_done, done)
        delete = reverse("tool_admin:todoitem_api_delete", args=[item.pk])
        self.assertEqual(self.client.post(delete).json(), {"ok": True})
        self.assertFalse(TodoItem.objects.filter(pk=item.pk).exists())
