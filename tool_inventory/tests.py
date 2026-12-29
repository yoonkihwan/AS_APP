"""기준정보 이전 순서와 공통 품목 선택 필드를 회귀 검사한다."""

from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.test import TestCase
from django.urls import reverse

from as_app.forms import ASTicketForm
from master_data.models import Brand, Tool

from .forms import InventoryForm, OutboundTicketForm
from .models import Inventory, ToolStockSummary


class SharedToolTests(TestCase):
    """AS와 재고가 같은 장비를 가리키고 입력 행별 선택이 분리되는지 확인한다."""

    def test_migration_moves_stock_references_before_old_models_are_removed(self):
        """구 재고의 외래키·프록시를 이전한 뒤에만 AS의 이전 모델 정의를 제거한다."""
        graph = MigrationLoader(connection).graph
        removal = ("as_app", "0027_move_master_data")
        plan = graph.forwards_plan(removal)
        self.assertLess(plan.index(("master_data", "0001_initial")),
                        plan.index(("tool_inventory", "0015_update_fk_to_master_data")))
        self.assertLess(plan.index(("tool_inventory", "0015_update_fk_to_master_data")), plan.index(removal))
        self.assertIs(Inventory._meta.get_field("tool").related_model, Tool)
        self.assertIs(ToolStockSummary._meta.concrete_model, Tool)
        self.assertEqual(Tool._meta.db_table, "as_app_tool")

    def test_each_form_uses_its_own_brand(self):
        """여러 행을 재표시할 때 서로 다른 브랜드의 동명 모델이 뒤섞이지 않게 한다."""
        tools = [Tool.objects.create(brand=Brand.objects.create(name=name), model_name="A") for name in ["가", "나"]]
        data = {f"rows-{index}-brand": str(tool.brand_id) for index, tool in enumerate(tools)}
        for form_cls in (ASTicketForm, InventoryForm, OutboundTicketForm):
            with self.subTest(form=form_cls.__name__):
                self.assertFalse(form_cls().fields["tool"].queryset.exists())
                for index, tool in enumerate(tools):
                    form = form_cls(data=data, prefix=f"rows-{index}")
                    self.assertEqual(list(form.fields["tool"].queryset), [tool])

    def test_lookup_only_returns_staff_choices_and_handles_empty_rows(self):
        """품목 선택은 직원에게만 제공하고 잘못된 값으로 조회하면 빈 목록을 돌려준다."""
        tool = Tool.objects.create(brand=Brand.objects.create(name="시험"), model_name="A")
        brands = reverse("api_tools_by_brand")
        inventory = reverse("api_inventory_by_tool")
        self.assertEqual(self.client.get(brands, {"brand_id": tool.brand_id}).json(), {"tools": []})
        self.assertEqual(self.client.get(inventory, {"tool_id": tool.pk}).status_code, 302)
        self.client.force_login(get_user_model().objects.create_user("worker", is_staff=True))
        self.assertEqual(
            self.client.get(brands, {"brand_id": tool.brand_id}).json(),
            {"tools": [{"id": tool.pk, "model_name": tool.model_name}]},
        )
        for value in ("", "undefined", "9" * 80):
            with self.subTest(value=value):
                self.assertEqual(self.client.get(brands, {"brand_id": value}).json(), {"tools": []})
                self.assertEqual(self.client.get(inventory, {"tool_id": value}).json(), {"inventory": []})
