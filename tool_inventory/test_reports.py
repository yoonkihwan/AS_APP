"""툴 관리자 등록, 자동완성, 목록 선택과 파일 출력 사이의 연결을 검증한다."""

from datetime import date
from io import BytesIO
from unittest.mock import patch
from urllib.parse import unquote

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook
from reportlab.platypus import Table

from master_data.models import Brand, Company, OutsourceCompany, Tool

from .admin import tool_admin_site
from .models import Inventory
from .reports.data import current_stock, stock_lines


class InventoryReportTests(TestCase):
    """가상 출고처와 서로 다른 품목을 사용해 전체 집계와 선택 출력 범위를 구분한다."""

    @classmethod
    def setUpTestData(cls):
        """시리얼이 없는 재고, 출고된 장비와 구 이력이 섞인 자료를 만든다."""
        cls.worker = get_user_model().objects.create_user("stock_viewer", is_staff=True)
        cls.customer = Company.objects.create(name="가상 납품처")
        cls.vendor = OutsourceCompany.objects.create(name="가상 공급처")
        brand = Brand.objects.create(name="검증")
        cls.drill = Tool.objects.create(brand=brand, model_name="A 드릴")
        cls.saw = Tool.objects.create(brand=brand, model_name="B 톱")
        cls.item = Inventory.objects.create(
            tool=cls.drill, supplier=cls.vendor, date=date(2026, 4, 1), serial="TEST-1"
        )
        Inventory.objects.create(tool=cls.drill, supplier=cls.vendor, date=date(2026, 4, 2))
        Inventory.objects.create(
            tool=cls.saw, supplier=cls.vendor, date=date(2026, 4, 2), serial="TEST-2"
        )
        cls.released = Inventory.objects.create(
            tool=cls.drill, supplier=cls.vendor, date=date(2026, 3, 1), serial="TEST-3",
            release_company=cls.customer, release_date=date(2026, 4, 2), status="출고",
        )
        Inventory.all_objects.create(
            tool=cls.drill, supplier=cls.vendor, date=date(2026, 4, 2), serial="OLD", is_legacy=True
        )

    def setUp(self):
        """업무 권한을 가진 작업자로 각 화면을 연다."""
        self.client.force_login(self.worker)

    def export(self, model, action, *items):
        """목록에서 선택한 항목만 관리자 액션으로 제출한다."""
        return self.client.post(
            reverse(f"tool_admin:tool_inventory_{model}_changelist"),
            {"action": action, "index": 0, "_selected_action": [item.pk for item in items]},
        )

    def pdf_tables(self, response, table, filename):
        """실제 PDF 응답과 압축 전 보고서 표의 한글·수량·시리얼을 함께 확인한다."""
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn(filename, unquote(response["Content-Disposition"]))
        self.assertTrue(b"".join(response.streaming_content).startswith(b"%PDF-"))
        return [
            [[cell.getPlainText() if cell else "" for cell in row] for row in call.args[0]]
            for call in table.call_args_list
        ]

    def excel_rows(self, response, filename, sheet):
        """다운로드한 파일의 이름과 시트·머리글 형식을 검사하고 실제 행을 읽는다."""
        self.assertIn(filename, unquote(response["Content-Disposition"]))
        workbook = load_workbook(BytesIO(response.content))
        self.assertEqual(workbook.sheetnames, [sheet])
        self.assertTrue(workbook.active["A1"].font.bold)
        self.assertEqual(workbook.active["A1"].alignment.horizontal, "center")
        return list(workbook.active.values)

    def test_admin_order_and_autocomplete(self):
        """숨긴 기준정보도 등록 시점과 양식의 거래처 검색 동작을 유지한다."""
        self.assertEqual(
            [model.__name__ for model in tool_admin_site._registry],
            [
                "TodoItem", "OutsourceCompany", "Company", "Brand", "Tool", "Inventory",
                "InventoryBatch", "OutboundBatch", "OutboundInventory", "LegacyInventory",
                "ToolStockSummary",
            ],
        )
        for model, field, expected in [
            ("inventorybatch", "supplier", self.vendor),
            ("outboundbatch", "release_company", self.customer),
        ]:
            with self.subTest(field=field):
                response = self.client.get(
                    reverse("tool_admin:autocomplete"),
                    {"app_label": "tool_inventory", "model_name": model, "field_name": field, "term": "가상"},
                )
                self.assertEqual(response.json()["results"], [{"id": str(expected.pk), "text": expected.name}])

    def test_quick_reports_require_staff(self):
        """일반 로그인 계정에는 재고와 입출고 PDF를 내려주지 않는다."""
        self.client.force_login(get_user_model().objects.create_user("not_staff"))
        for name in ("dashboard_stock_pdf", "dashboard_history_pdf"):
            response = self.client.get(reverse(f"tool_admin:{name}"))
            self.assertEqual(response.status_code, 302)
            self.assertIn("/inventory/login/", response.url)

    def test_stock_queries_do_not_grow_with_number_of_tools(self):
        """품목과 실물은 각각 한 번씩만 조회하고 시리얼 없는 장비도 수량에 포함한다."""
        with self.assertNumQueries(2):
            lines = list(stock_lines(current_stock(Tool.objects.all())))
        self.assertEqual([(row.model, row.quantity) for row in lines], [("A 드릴", 2), ("B 톱", 1)])

    def test_history_edit_fields_and_outbound_shortcuts(self):
        """현행 이력의 수정 허용 범위와 이전 출고 등록 주소의 연결을 유지한다."""
        url = reverse("tool_admin:tool_inventory_inventory_change", args=[self.item.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        fields = response.context["adminform"].form.fields
        self.assertCountEqual(fields, ["serial", "release_company", "release_date", "usage_process"])
        self.assertFalse(fields["release_company"].widget.can_add_related)
        for route in ("add", "changelist"):
            self.assertRedirects(
                self.client.get(reverse(f"tool_admin:tool_inventory_outboundinventory_{route}")),
                reverse("tool_admin:tool_inventory_outboundbatch_add"),
                fetch_redirect_response=False,
            )

    def test_selected_stock_and_dashboard_have_different_scope(self):
        """퀵 리포트에는 전 품목이, 목록 출력에는 선택한 품목만 나타난다."""
        with patch("reportlab.platypus.Table", wraps=Table) as table:
            report = self.client.get(reverse("tool_admin:dashboard_stock_pdf"))
        full, = self.pdf_tables(report, table, "재고현황_")
        with patch("reportlab.platypus.Table", wraps=Table) as table:
            report = self.export("toolstocksummary", "export_stock_pdf", self.drill)
        selected, = self.pdf_tables(report, table, "선택_재고내역_")
        self.assertEqual(selected[:3], full[:3])
        self.assertEqual(selected[2], ["A 드릴", "2", "TEST-1 / S/N 없음: 1개"])
        self.assertEqual(selected[3], ["총합계 (Total)", "2", ""])
        self.assertEqual(full[3], ["B 톱", "1", "TEST-2"])
        self.assertEqual(full[4], ["총합계 (Total)", "3", ""])

    def test_selected_stock_workbook(self):
        """재고 엑셀에서 선택한 품목의 시리얼 유무와 합계가 PDF와 일치한다."""
        response = self.export("toolstocksummary", "export_stock_excel", self.drill)
        self.assertEqual(
            self.excel_rows(response, "선택_재고내역_", "재고현황"),
            [
                ("브랜드", "모델명", "수량", "재고 내역(시리얼)"),
                ("검증", "A 드릴", 2, "TEST-1 / S/N 없음: 1개"),
            ],
        )

    def test_selected_history_pdf_and_excel(self):
        """출고만 고르면 업체별 파일명을 쓰고 혼합 선택 시 상태에 맞는 날짜와 업체를 표시한다."""
        with patch("reportlab.platypus.Table", wraps=Table) as table:
            report = self.export("inventory", "export_selected_to_pdf", self.released)
        selected, = self.pdf_tables(report, table, "(가상_납품처)_출고리스트_")
        self.assertEqual(selected[2], ["A 드릴", "1", "TEST-3"])
        response = self.export("inventory", "export_selected_to_excel", self.item, self.released)
        self.assertEqual(
            self.excel_rows(response, "입출고이력내역_", "입출고이력"),
            [
                ("브랜드", "모델명", "시리얼번호", "상태", "처리일자", "거래처"),
                ("검증", "A 드릴", "TEST-3", "출고", "2026-04-02", "가상 납품처"),
                ("검증", "A 드릴", "TEST-1", "재고", "2026-04-01", "가상 공급처"),
            ],
        )

    def test_history_report_uses_each_event_date(self):
        """조회일 당일 입고와 과거에 입고해 조회일에 출고한 장비를 각 표에 나눈다."""
        with patch("reportlab.platypus.Table", wraps=Table) as table:
            response = self.client.get(
                reverse("tool_admin:dashboard_history_pdf"), {"start": "2026-04-02", "end": "2026-04-02"}
            )
        incoming, outgoing = self.pdf_tables(response, table, "기간별_입출고이력_20260402_20260402_")
        self.assertEqual(
            incoming[1:],
            [
                ["2026-04-02", "검증 > A 드릴", "가상 공급처", "-"],
                ["2026-04-02", "검증 > B 톱", "가상 공급처", "TEST-2"],
            ],
        )
        self.assertEqual(outgoing[1:], [["2026-04-02", "검증 > A 드릴", "가상 납품처", "TEST-3"]])
